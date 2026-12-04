/**
 * G-50: a completion dispatch that should emit an agent_handoff is verified,
 * and a suppressed emit is retried exactly once behind the persisted-context
 * guard. The vendored emitter (#917) suppresses without retry when the session
 * context is not persisted; this closes that gap without a loop and without a
 * duplicate (the vendor content-keyed marker suppresses identical re-fires).
 */
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

import * as events from '../lib/events.js';
import * as handoff from '../lib/handoff.js';
import { HarnessWorker } from '../lib/worker.js';

const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, '../../..');
const pluginRoot = path.join(repoRoot, 'vendor', 'pact-plugin', 'pact-plugin');
const pythonRoot = path.join(repoRoot, 'python', 'src');
const TEAM = 'session-g50test';
const TASK_ID = 'task-g50';

/** The vendored tree plus the importable Python package, or the engine test skips. */
function engineAvailable() {
  if (!fs.existsSync(pluginRoot)) return false;
  const probe = spawnSync(process.env.PACT_TEST_PYTHON ?? 'python3', ['-c', 'import pact_harness'], {
    encoding: 'utf8',
    env: { ...process.env, PYTHONPATH: pythonRoot },
  });
  return probe.status === 0;
}

/** Worker env: inherited PACT_* overrides dropped, dispatch-variety pinned to deny (G-43). */
function workerEnv() {
  const env = Object.fromEntries(
    Object.entries(process.env).filter(([key]) => !key.startsWith('PACT_')),
  );
  env.PYTHONPATH = pythonRoot;
  env.PACT_DISPATCH_VARIETY_MODE = 'deny';
  return env;
}

function taskSnapshot() {
  return {
    id: TASK_ID,
    subject: 'G-50 emit verification',
    status: 'completed',
    owner: 'coder-x',
    revision: 4,
    metadata: { handoff: { produced: 'the handoff body' } },
  };
}

function sessionFor(projectDir, sessionId) {
  return { id: sessionId, header: { cwd: projectDir } };
}

function seedTask(stateRoot) {
  const dir = path.join(stateRoot, 'tasks', TEAM);
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(path.join(dir, TASK_ID + '.json'), JSON.stringify(taskSnapshot(), null, 2));
}

function writeContext(stateRoot, projectDir, sessionId) {
  const dir = handoff.sessionDirFor({ stateRoot, projectDir, sessionId });
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(
    path.join(dir, 'pact-session-context.json'),
    JSON.stringify({
      team_name: TEAM,
      session_id: sessionId,
      project_dir: projectDir,
      plugin_root: pluginRoot,
    }),
  );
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

function handoffRows(stateRoot, projectDir, sessionId) {
  return readJournal(stateRoot, projectDir, sessionId).filter(
    (row) => row.type === 'agent_handoff' && row.task_id === TASK_ID,
  );
}

function markerCount(stateRoot) {
  const dir = path.join(stateRoot, 'teams', TEAM, '.agent_handoff_emitted');
  return fs.existsSync(dir) ? fs.readdirSync(dir).length : 0;
}

function tempPaths(prefix) {
  return {
    stateRoot: fs.mkdtempSync(path.join(os.tmpdir(), prefix + '-s-')),
    projectDir: fs.mkdtempSync(path.join(os.tmpdir(), prefix + '-p-')),
  };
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

test('a suppressed completion is retried once and emits exactly one handoff (G-50)', { skip: !engineAvailable() }, async (t) => {
  const { stateRoot, projectDir } = tempPaths('pact-g50a');
  const sessionId = 'sess-g50a';
  t.after(() => {
    fs.rmSync(stateRoot, { recursive: true, force: true });
    fs.rmSync(projectDir, { recursive: true, force: true });
  });
  seedTask(stateRoot);
  const worker = makeWorker(stateRoot);
  t.after(() => worker.stop());

  const event = events.taskEvent(taskSnapshot(), sessionFor(projectDir, sessionId), TEAM);
  let calls = 0;
  const dispatch = async (payload) => {
    calls += 1;
    const envelope = await worker.evaluate(payload);
    if (calls === 1) {
      // The first fire lands before SessionStart persisted the context, so the
      // vendored writability gate suppresses it. Simulation of that ordering:
      // the context appears after the suppressed fire and before the retry.
      writeContext(stateRoot, projectDir, sessionId);
    }
    return envelope;
  };

  const result = await handoff.dispatchVerified({
    dispatch,
    stateRoot,
    event,
    taskId: TASK_ID,
    waitMs: 0,
  });

  assert.equal(calls, 2, 'the dispatch plus exactly one retry');
  assert.equal(result.retried, true);
  assert.equal(result.declared, null);
  assert.equal(handoffRows(stateRoot, projectDir, sessionId).length, 1, 'exactly one handoff event');
  assert.equal(markerCount(stateRoot), 1, 'the vendor marker records one emission');
});

test('an emitted completion is not retried (G-50)', { skip: !engineAvailable() }, async (t) => {
  const { stateRoot, projectDir } = tempPaths('pact-g50b');
  const sessionId = 'sess-g50b';
  t.after(() => {
    fs.rmSync(stateRoot, { recursive: true, force: true });
    fs.rmSync(projectDir, { recursive: true, force: true });
  });
  seedTask(stateRoot);
  writeContext(stateRoot, projectDir, sessionId);
  const worker = makeWorker(stateRoot);
  t.after(() => worker.stop());

  const event = events.taskEvent(taskSnapshot(), sessionFor(projectDir, sessionId), TEAM);
  let calls = 0;
  const dispatch = async (payload) => {
    calls += 1;
    return worker.evaluate(payload);
  };

  const result = await handoff.dispatchVerified({
    dispatch,
    stateRoot,
    event,
    taskId: TASK_ID,
    waitMs: 0,
  });

  assert.equal(calls, 1, 'a verified emit is never re-dispatched');
  assert.equal(result.retried, false);
  assert.equal(result.emitted, true);
  assert.equal(handoffRows(stateRoot, projectDir, sessionId).length, 1);
});

test('a retry that also suppresses is declared and never loops (G-50)', async (t) => {
  const { stateRoot, projectDir } = tempPaths('pact-g50c');
  const sessionId = 'sess-g50c';
  t.after(() => {
    fs.rmSync(stateRoot, { recursive: true, force: true });
    fs.rmSync(projectDir, { recursive: true, force: true });
  });
  writeContext(stateRoot, projectDir, sessionId);
  const event = events.taskEvent(taskSnapshot(), sessionFor(projectDir, sessionId), TEAM);
  const warnings = [];
  const logger = { warn: (message) => warnings.push(String(message)) };
  let calls = 0;
  const dispatch = async () => {
    calls += 1;
    return { v: 1, directives: [] };
  };

  const twice = await handoff.dispatchVerified({
    dispatch,
    stateRoot,
    event,
    taskId: TASK_ID,
    logger,
    waitMs: 200,
    stepMs: 50,
    sleep: async () => {},
  });
  assert.equal(calls, 2, 'exactly one retry, never a loop');
  assert.equal(twice.declared, 'retry-suppressed');
  assert.equal(twice.retried, true);
  assert.ok(
    warnings.some((message) => /retry-suppressed/.test(message)),
    'the declared failure names its reason',
  );

  // The other declared path: no persisted context, so a retry cannot succeed
  // and the guard refuses to fire one.
  const warnings2 = [];
  let blind = 0;
  const noContext = await handoff.dispatchVerified({
    dispatch: async () => {
      blind += 1;
      return { v: 1, directives: [] };
    },
    stateRoot,
    event: events.taskEvent(
      { ...taskSnapshot(), id: 'task-g50b' },
      sessionFor(path.join(projectDir, 'other'), 'sess-g50c2'),
      TEAM,
    ),
    taskId: 'task-g50b',
    logger: { warn: (message) => warnings2.push(String(message)) },
    waitMs: 0,
  });
  assert.equal(blind, 1, 'the guard refuses the futile retry');
  assert.equal(noContext.declared, 'context-unpersisted');
  assert.ok(warnings2.some((message) => /context-unpersisted/.test(message)));
});

test('a forced retry cannot write a second handoff (G-50)', { skip: !engineAvailable() }, async (t) => {
  const { stateRoot, projectDir } = tempPaths('pact-g50d');
  const sessionId = 'sess-g50d';
  t.after(() => {
    fs.rmSync(stateRoot, { recursive: true, force: true });
    fs.rmSync(projectDir, { recursive: true, force: true });
  });
  seedTask(stateRoot);
  writeContext(stateRoot, projectDir, sessionId);
  const worker = makeWorker(stateRoot);
  t.after(() => worker.stop());

  const event = events.taskEvent(taskSnapshot(), sessionFor(projectDir, sessionId), TEAM);
  let calls = 0;
  const dispatch = async (payload) => {
    calls += 1;
    return worker.evaluate(payload);
  };

  // False-negative verification: the emit landed but the reader misses it. The
  // retry must be refused by the vendor's content-keyed marker, not by the
  // bridge's belief -- so the journal still holds exactly one handoff event.
  const result = await handoff.dispatchVerified({
    dispatch,
    stateRoot,
    event,
    taskId: TASK_ID,
    verify: () => false,
    waitMs: 0,
  });

  assert.equal(calls, 2, 'the forced retry fires once');
  assert.equal(result.declared, 'retry-suppressed');
  assert.equal(handoffRows(stateRoot, projectDir, sessionId).length, 1, 'the vendor marker prevents a duplicate');
  assert.equal(markerCount(stateRoot), 1);
});
