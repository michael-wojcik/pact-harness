/**
 * U2 / C2 (D-06): the bridge publishes the canonical lead session id as
 * CLAUDE_CODE_SESSION_ID into the host process environment, so a pact_wait
 * watcher launched from an agent-run bash child names its lock
 * wait-<lead-session>-<64hex>.lock where wait_filler_gate looks for it.
 *
 * The witness is deterministic: pure helper behaviour, the real wire()
 * lifecycle, and a real vendored pact_wait.py process launched with the
 * exported environment, checked by the real vendored
 * shared.turn_scope.live_session_watcher naming predicate.
 */
import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

import {
  exportHarvestRoot,
  exportSessionIdentity,
  normalizeConfig,
  wire,
} from '../index.js';
import * as events from '../lib/events.js';
import { waitForStableLocks } from './v499_wait_lock_helper.js';

const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, '..', '..', '..');
const pluginRoot = path.join(repoRoot, 'vendor', 'pact-plugin', 'pact-plugin');
const hooksDir = path.join(pluginRoot, 'hooks');
const sharedDir = path.join(hooksDir, 'shared');
const pactWaitScript = path.join(hooksDir, 'pact_wait.py');
const TEST_PYTHON = process.env.PACT_TEST_PYTHON ?? 'python3';

const LEAD_UUID = '9e8b24c7-a5c7-4472-be0d-9425427509d7';
const CHILD_UUID = 'c0de0000-1111-2222-3333-444444444444';
const RAW_LEAD_ID = 'session-' + LEAD_UUID;
const RAW_CHILD_ID = 'session-' + CHILD_UUID;

function recordingLogger() {
  const messages = [];
  return {
    messages,
    info: (text) => messages.push(['info', text]),
    warn: (text) => messages.push(['warn', text]),
  };
}

function leadAgent(projectDir) {
  return {
    session: { id: RAW_LEAD_ID, header: { cwd: projectDir } },
    name: 'lead',
    inject() {},
  };
}

function childAgent(projectDir) {
  return {
    session: { id: RAW_CHILD_ID, header: { cwd: projectDir, origin: 'subagent' } },
    name: 'coder',
    inject() {},
  };
}

/** A minimal cordis-shaped context for wire(). */
function fakeCtx(services = {}) {
  const listeners = new Map();
  const warnings = [];
  const infos = [];
  return {
    warnings,
    infos,
    logger: {
      info(message) {
        infos.push(String(message));
      },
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
      const results = [];
      for (const listener of this.listenersFor(event)) results.push(await listener(...args));
      return results;
    },
  };
}

/**
 * One wired bridge with a throwaway state root and an evaluator that records
 * every event the bridge dispatches. The project-memory ownership RPC uses a
 * pass-through fixture (as event_coverage.test.js does) because project memory
 * is not the subject here.
 */
function wireRig(t, { evaluate } = {}) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-v499-session-'));
  const projectDir = path.join(root, 'project');
  fs.mkdirSync(projectDir, { recursive: true });
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const ctx = fakeCtx();
  const calls = [];
  const worker = {
    resolveProjectMemory: async ({ stateRoot: st }) => {
      const base = path.join(st ?? root, 'resolved-project');
      return {
        type: 'resolve_project_memory',
        status: 'ok',
        ok: true,
        target: {
          path: path.join(base, 'CLAUDE.md'),
          base,
          realpath: base,
          exists: false,
          canonicalProjectRoot: base,
        },
        baselinePath: path.join(base, 'pact-sessions', 'resolved-project', 'claude-md-baseline.json'),
        resolverSource: {},
      };
    },
  };
  const projectMemoryGuard = {
    ensureSafeTarget: ({ target }) => ({
      ok: true,
      safe: true,
      path: target.path,
      base: target.base,
      canonicalBaselinePath: path.join(target.base, 'pact-sessions', 'resolved-project', 'claude-md-baseline.json'),
    }),
    acquireOwnershipLock: () => ({ ok: true, release() {} }),
    parseManagedOwnership: () => ({ ok: false, state: 'absent' }),
    verifyLiveForeignOwner: () => ({ ok: false, reason: 'no managed block in this fixture' }),
    mergeOwnership: () => ({ ok: false, reason: 'not expected' }),
    readBaseline: () => null,
  };
  const deps = {
    logger: ctx.logger,
    worker,
    projectMemoryGuard,
    evaluate:
      evaluate ??
      (async (event) => {
        calls.push(event);
        return { v: 1, directives: [], meta: { hook: 'test', event: event.kind, adapter: 'dsh' } };
      }),
    makeMessage: (text) => ({ role: 'user', content: [{ type: 'text', text }], source: { kind: 'pact-dsh' } }),
  };
  wire(
    ctx,
    normalizeConfig({ mode: 'shadow', enforceGates: [], stateRoot: path.join(root, 'state'), teamTasks: false }),
    deps,
  );
  return { ctx, deps, calls, projectDir, root };
}

/** Run code with process.env restored afterwards, whatever it does. */
function preserveProcessEnv(t, names) {
  const saved = new Map();
  for (const name of names) {
    saved.set(name, {
      present: Object.prototype.hasOwnProperty.call(process.env, name),
      value: process.env[name],
    });
    delete process.env[name];
  }
  t.after(() => {
    for (const [name, prior] of saved) {
      if (prior.present) process.env[name] = prior.value;
      else delete process.env[name];
    }
  });
}

function shortTempDir(prefix) {
  const candidates = process.platform === 'darwin' ? ['/private/tmp', '/tmp'] : ['/tmp', '/private/tmp'];
  for (const base of candidates) {
    try {
      if (fs.statSync(base).isDirectory()) return fs.mkdtempSync(path.join(base, prefix));
    } catch { /* try the next candidate */ }
  }
  return fs.mkdtempSync(path.join(os.tmpdir(), prefix));
}

// --- Pure helper -----------------------------------------------------------

test('exportSessionIdentity sets the canonical lead id when the env has none', () => {
  const env = {};
  const logger = recordingLogger();
  const result = exportSessionIdentity(RAW_LEAD_ID, env, logger);
  assert.deepEqual(result, { set: true, value: LEAD_UUID });
  assert.equal(env.CLAUDE_CODE_SESSION_ID, LEAD_UUID);
  assert.deepEqual(Object.keys(env), ['CLAUDE_CODE_SESSION_ID'], 'only the session variable is exported');
  assert.equal('CLAUDE_PID' in env, false, 'C2 deliberately does not export CLAUDE_PID');
  assert.deepEqual(logger.messages, [['info', 'pact-dsh: exported CLAUDE_CODE_SESSION_ID=' + LEAD_UUID]]);

  // The exported value is exactly what a lead hook frame carries as session_id:
  // the raw DSH `session-<uuid>` spelling is stripped, never exported.
  const frame = events.toolEvent(
    'tool.pre',
    {
      callId: 'call-canonical',
      name: 'Bash',
      arguments: { command: 'echo ok' },
      agent: { session: { id: RAW_LEAD_ID, header: { cwd: '/tmp/project' } }, name: 'lead' },
    },
    {},
  );
  assert.equal(frame.session.id, LEAD_UUID);
  assert.equal(frame.session.id, env.CLAUDE_CODE_SESSION_ID);
  assert.equal(env.CLAUDE_CODE_SESSION_ID.startsWith('session-'), false);

  // An already-canonical id is accepted unchanged.
  const canonicalEnv = {};
  assert.deepEqual(exportSessionIdentity(LEAD_UUID, canonicalEnv), { set: true, value: LEAD_UUID });
  assert.equal(canonicalEnv.CLAUDE_CODE_SESSION_ID, LEAD_UUID);
});

test('exportSessionIdentity canonicalises the input the way frame session ids are', () => {
  const raw = 'session-abc.def/ghi';
  const agent = { session: { id: raw, header: { cwd: '/tmp/project' } }, name: 'lead' };
  const frame = events.toolEvent(
    'tool.pre',
    { callId: 'call-transform', name: 'Bash', arguments: { command: 'echo ok' }, agent },
    {},
  );
  const env = {};
  const result = exportSessionIdentity(raw, env);
  assert.equal(result.set, true);
  assert.equal(result.value, 'abc_def_ghi');
  assert.equal(env.CLAUDE_CODE_SESSION_ID, frame.session.id, 'helper output equals the frame session id');
  assert.equal(events.sessionIdOf(agent, ''), env.CLAUDE_CODE_SESSION_ID);

  // Surrounding whitespace is trimmed before canonicalisation.
  const padded = {};
  assert.deepEqual(exportSessionIdentity('  ' + RAW_LEAD_ID + '  ', padded), { set: true, value: LEAD_UUID });
  assert.equal(padded.CLAUDE_CODE_SESSION_ID, LEAD_UUID);
});

test('an explicit CLAUDE_CODE_SESSION_ID is never overwritten; a mismatch warns loudly', () => {
  const mismatch = recordingLogger();
  const env = { CLAUDE_CODE_SESSION_ID: 'operator-session' };
  const kept = exportSessionIdentity(RAW_LEAD_ID, env, mismatch);
  assert.deepEqual(kept, { set: false, value: 'operator-session' });
  assert.equal(env.CLAUDE_CODE_SESSION_ID, 'operator-session');
  assert.deepEqual(mismatch.messages, [[
    'warn',
    'pact-dsh: CLAUDE_CODE_SESSION_ID is operator-session, not the lead session id ' +
      LEAD_UUID + '; leaving it alone',
  ]]);

  // A raw-prefixed ambient value differs from the canonical frame id: it is
  // reported and left alone, never silently rewritten.
  const rawKeptLogger = recordingLogger();
  const rawEnv = { CLAUDE_CODE_SESSION_ID: RAW_LEAD_ID };
  const rawKept = exportSessionIdentity(RAW_LEAD_ID, rawEnv, rawKeptLogger);
  assert.deepEqual(rawKept, { set: false, value: RAW_LEAD_ID });
  assert.equal(rawEnv.CLAUDE_CODE_SESSION_ID, RAW_LEAD_ID);
  assert.deepEqual(rawKeptLogger.messages, [[
    'warn',
    'pact-dsh: CLAUDE_CODE_SESSION_ID is ' + RAW_LEAD_ID + ', not the lead session id ' +
      LEAD_UUID + '; leaving it alone',
  ]]);

  // An already-correct value is preserved silently.
  const equal = recordingLogger();
  const equalEnv = { CLAUDE_CODE_SESSION_ID: LEAD_UUID };
  const same = exportSessionIdentity(RAW_LEAD_ID, equalEnv, equal);
  assert.deepEqual(same, { set: false, value: LEAD_UUID });
  assert.equal(equalEnv.CLAUDE_CODE_SESSION_ID, LEAD_UUID);
  assert.deepEqual(equal.messages, [], 'an already-correct value needs no warning or info');
});

test('empty or unusable input is a no-op and leaves the environment untouched', () => {
  for (const input of ['', '   ', undefined, null, 42, {}, []]) {
    const env = {};
    const logger = recordingLogger();
    assert.deepEqual(exportSessionIdentity(input, env, logger), { set: false, value: undefined });
    assert.deepEqual(env, {});
    assert.deepEqual(logger.messages, [['warn', 'pact-dsh: no lead session id to export as CLAUDE_CODE_SESSION_ID']]);
  }
  // "session-" alone strips to nothing and is likewise not exported.
  const stripped = {};
  assert.deepEqual(exportSessionIdentity('session-', stripped), { set: false, value: undefined });
  assert.deepEqual(stripped, {});

  // An existing value survives an empty input unchanged.
  const preset = { CLAUDE_CODE_SESSION_ID: 'existing' };
  assert.deepEqual(exportSessionIdentity('', preset), { set: false, value: 'existing' });
  assert.equal(preset.CLAUDE_CODE_SESSION_ID, 'existing');

  // A non-object env is tolerated without throwing.
  assert.deepEqual(exportSessionIdentity(RAW_LEAD_ID, null), { set: false, value: undefined });
});

// --- Wiring through the real bridge ----------------------------------------

test('wire publishes the canonical lead id at agent/created, before any lead tool call', async (t) => {
  preserveProcessEnv(t, ['CLAUDE_CODE_SESSION_ID', 'CLAUDE_PID']);
  const rig = wireRig(t);
  await rig.ctx.emit('agent/created', { agent: leadAgent(rig.projectDir), source: 'startup' });

  assert.equal(process.env.CLAUDE_CODE_SESSION_ID, LEAD_UUID, 'canonical id exported at agent/created');
  assert.equal(process.env.CLAUDE_PID, undefined, 'CLAUDE_PID is not exported');
  assert.ok(
    rig.ctx.infos.includes('pact-dsh: exported CLAUDE_CODE_SESSION_ID=' + LEAD_UUID),
    'the export is logged',
  );

  // A child process spawned the way an agent bash child is (inheriting the
  // host process environment) observes the canonical lead id.
  const observed = spawnSync(
    process.execPath,
    ['-e', 'process.stdout.write(String(process.env.CLAUDE_CODE_SESSION_ID ?? ""))'],
    { env: process.env, encoding: 'utf8' },
  );
  assert.equal(observed.status, 0, String(observed.stderr));
  assert.equal(observed.stdout, LEAD_UUID);

  const frame = rig.calls.find((event) => event.kind === 'session.start');
  assert.ok(frame, 'session.start was evaluated');
  assert.equal(frame.session.id, process.env.CLAUDE_CODE_SESSION_ID);
});

test('teammate creation does not seed the lead id; the first lead tool call publishes it', async (t) => {
  preserveProcessEnv(t, ['CLAUDE_CODE_SESSION_ID', 'CLAUDE_PID']);
  const rig = wireRig(t);
  await rig.ctx.emit('agent/created', { agent: childAgent(rig.projectDir), source: 'startup' });
  assert.equal(process.env.CLAUDE_CODE_SESSION_ID, undefined, 'a teammate frame must not seed the lead session id');

  // No lead agent/created reached this listener (resumed/reloaded bridge): the
  // lead's first tool pre-execute still publishes the identity before the tool
  // or any bash child it launches can run.
  const exec = {
    callId: 'call-lead-bash',
    name: 'Bash',
    arguments: { command: 'echo ok' },
    agent: { session: { id: RAW_LEAD_ID, header: { cwd: rig.projectDir } }, name: 'lead' },
  };
  const next = async () => ({ kind: 'allow-from-next' });
  await rig.ctx.emit('tools/pre-execute', exec, next);
  assert.equal(process.env.CLAUDE_CODE_SESSION_ID, LEAD_UUID);
  const pre = rig.calls.find((event) => event.kind === 'tool.pre');
  assert.ok(pre, 'the lead tool.pre frame was evaluated');
  assert.equal(pre.session.id, process.env.CLAUDE_CODE_SESSION_ID);
});

test('a team/task append as the first lead-bearing event publishes the canonical lead id before any lead tool or child runs', async (t) => {
  preserveProcessEnv(t, ['CLAUDE_CODE_SESSION_ID', 'CLAUDE_PID']);
  const rig = wireRig(t);

  // No lead agent/created reached this listener (resumed/reloaded bridge). A
  // teammate creating is not lead identity and must not seed the variable.
  await rig.ctx.emit('agent/created', { agent: childAgent(rig.projectDir), source: 'startup' });
  assert.equal(process.env.CLAUDE_CODE_SESSION_ID, undefined, 'teammate creation does not seed the lead session id');

  // The host's team/task append lands in the lead session, so its raw
  // session-<uuid> teamId is the second reliable lead capture. This is the
  // first lead-bearing event the bridge sees.
  const task = {
    id: 'task-77',
    revision: 2,
    subject: 'in-flight task mirrored from a team/task append',
    description: 'task mirror witness for the AR-02 lead identity capture',
    status: 'in_progress',
    ownerName: 'architect',
    blockedBy: [],
    writeScopes: [],
  };
  await rig.ctx.emit(
    'session/event',
    { id: RAW_LEAD_ID, header: { cwd: rig.projectDir } },
    { type: 'team/task', data: { version: 2, teamId: RAW_LEAD_ID, task } },
  );

  // The canonical (prefix-stripped) uuid is exported at the team/task append.
  assert.equal(process.env.CLAUDE_CODE_SESSION_ID, LEAD_UUID, 'team/task capture publishes the canonical lead id');
  assert.equal(process.env.CLAUDE_CODE_SESSION_ID.startsWith('session-'), false, 'the raw spelling is never exported');
  assert.equal(process.env.CLAUDE_PID, undefined, 'CLAUDE_PID is not exported');
  const exportLine = 'pact-dsh: exported CLAUDE_CODE_SESSION_ID=' + LEAD_UUID;
  assert.equal(
    rig.ctx.infos.filter((line) => line === exportLine).length,
    1,
    'the team/task capture logs its export once: ' + JSON.stringify(rig.ctx.infos),
  );

  // A child process spawned the way an agent bash child is (inheriting the
  // host process environment) observes the canonical lead id.
  const observed = spawnSync(
    process.execPath,
    ['-e', 'process.stdout.write(String(process.env.CLAUDE_CODE_SESSION_ID ?? ""))'],
    { env: process.env, encoding: 'utf8' },
  );
  assert.equal(observed.status, 0, String(observed.stderr));
  assert.equal(observed.stdout, LEAD_UUID, 'the child sees the canonical lead id');

  // The task mirror proves the team/task branch really ran to completion; an
  // in-flight revision is mirrored without dispatching a completion.
  const mirror = path.join(
    rig.root, 'state', 'tasks', events.teamNameForSession(RAW_LEAD_ID), task.id + '.json',
  );
  const mirrored = JSON.parse(fs.readFileSync(mirror, 'utf8'));
  assert.equal(mirrored.id, task.id);
  assert.equal(mirrored.status, 'in_progress');
  assert.equal(mirrored.owner, 'architect');
  assert.equal(
    rig.calls.filter((event) => event.kind === 'task.completed').length,
    0,
    'an in-flight task revision dispatches no completion',
  );

  // The lead's first tool pre-execute then evaluates with the same canonical
  // session id the environment already carries; it neither overwrites nor
  // re-exports the identity the team/task branch published.
  const exec = {
    callId: 'call-lead-after-team-task',
    name: 'Bash',
    arguments: { command: 'echo ok' },
    agent: { session: { id: RAW_LEAD_ID, header: { cwd: rig.projectDir } }, name: 'lead' },
  };
  await rig.ctx.emit('tools/pre-execute', exec, async () => ({ kind: 'allow-from-next' }));
  const pre = rig.calls.find((event) => event.kind === 'tool.pre');
  assert.ok(pre, 'the lead tool.pre frame was evaluated');
  assert.equal(pre.session.id, LEAD_UUID);
  assert.equal(pre.session.id, process.env.CLAUDE_CODE_SESSION_ID, 'tool frames and the exported env agree');
  assert.equal(
    rig.ctx.infos.filter((line) => line === exportLine).length,
    1,
    'the lead tool call does not overwrite or re-export the already-published identity',
  );
  assert.deepEqual(
    rig.ctx.warnings.filter((line) => /CLAUDE_CODE_SESSION_ID|session\/event listener failed|could not mirror task/.test(line)),
    [],
    'the capture and mirror complete without mismatch warnings: ' + JSON.stringify(rig.ctx.warnings),
  );
});

test('an operator-provided CLAUDE_CODE_SESSION_ID survives the lead lifecycle with a warning', async (t) => {
  preserveProcessEnv(t, ['CLAUDE_CODE_SESSION_ID', 'CLAUDE_PID']);
  process.env.CLAUDE_CODE_SESSION_ID = 'operator-provided-session';
  const rig = wireRig(t);
  await rig.ctx.emit('agent/created', { agent: leadAgent(rig.projectDir), source: 'startup' });
  assert.equal(process.env.CLAUDE_CODE_SESSION_ID, 'operator-provided-session');
  assert.ok(
    rig.ctx.warnings.some((line) =>
      line.includes('CLAUDE_CODE_SESSION_ID is operator-provided-session, not the lead session id ' + LEAD_UUID)),
    'the mismatch is warned, not silently corrected',
  );
});

// --- Real pact_wait lock and live_session_watcher naming --------------------

test('a real pact_wait armed from the exported env creates the lock live_session_watcher opens', async (t) => {
  assert.equal(fs.existsSync(pactWaitScript), true, 'expected the vendored pact_wait.py at ' + pactWaitScript);
  const root = shortTempDir('pact-v499-session-');
  const stateRoot = path.join(root, 'state');
  const teamDir = path.join(stateRoot, 'tasks', 'team-a');
  fs.mkdirSync(teamDir, { recursive: true });
  // A pending target with no deliverable keeps the watcher polling and holding
  // its lock; absent files are terminal on the second read.
  fs.writeFileSync(
    path.join(teamDir, '11.json'),
    JSON.stringify({ id: '11', subject: 'wait target', status: 'in_progress', owner: 'coder', metadata: {} }),
  );

  const env = { ...process.env };
  delete env.CLAUDE_CONFIG_DIR;
  delete env.CLAUDE_CODE_SESSION_ID;
  delete env.CLAUDE_PID;
  env.PYTHONDONTWRITEBYTECODE = '1';

  const harvest = exportHarvestRoot({ stateRoot }, env);
  const identity = exportSessionIdentity(RAW_LEAD_ID, env);
  assert.deepEqual(harvest, { set: true, value: stateRoot });
  assert.deepEqual(identity, { set: true, value: LEAD_UUID });

  let watcher = null;
  let stderr = '';
  try {
    // 1) A spawned child sees the canonical id and the state root, and no pid.
    const observed = spawnSync(
      process.execPath,
      ['-e', 'process.stdout.write(JSON.stringify({sid: process.env.CLAUDE_CODE_SESSION_ID ?? null, cfg: process.env.CLAUDE_CONFIG_DIR ?? null, pid: process.env.CLAUDE_PID ?? null}))'],
      { env, encoding: 'utf8' },
    );
    assert.equal(observed.status, 0, String(observed.stderr));
    assert.deepEqual(JSON.parse(observed.stdout), { sid: LEAD_UUID, cfg: stateRoot, pid: null });

    // 2) Launch the real vendored watcher with exactly that environment, no
    //    env prefix and no --tasks-base-dir: CLAUDE_CONFIG_DIR resolves tasks/.
    watcher = spawn(
      TEST_PYTHON,
      [pactWaitScript, '--team', 'team-a', '--task', '11', '--predicate', 'handoff', '--deadline', '60'],
      { env, stdio: ['ignore', 'pipe', 'pipe'] },
    );
    watcher.stderr.setEncoding('utf8');
    watcher.stderr.on('data', (chunk) => {
      stderr += chunk;
    });
    let exited = null;
    watcher.on('exit', (code, signal) => {
      exited = { code, signal };
    });

    const fillerRoot = path.join(stateRoot, 'pact-filler-state');
    // pact_wait creates each lock file before writing its holder JSON, and it
    // takes its path-keyed and inode-keyed locks back to back. Read only a
    // snapshot whose matching lock set and parseable records held still across
    // a quiet window, never the first filename appearance.
    const snapshot = await waitForStableLocks({
      fillerRoot,
      sessionId: LEAD_UUID,
      pid: watcher.pid,
      exited: () => exited,
    });
    if (snapshot.exited) {
      throw new Error('pact_wait exited before holding a lock: ' + JSON.stringify(snapshot.exited) + ' stderr=' + stderr);
    }
    assert.ok(snapshot.lockNames.length > 0, 'expected a wait-<lead-session>-<64hex>.lock under pact-filler-state; saw ' +
      (fs.existsSync(fillerRoot) ? JSON.stringify(fs.readdirSync(fillerRoot)) : 'no directory') +
      ' stderr=' + stderr);
    const lockName = snapshot.lockNames[0];
    assert.equal(lockName.startsWith('wait-' + LEAD_UUID + '-'), true);
    assert.equal(lockName.startsWith('wait-' + RAW_LEAD_ID + '-'), false, 'the raw session-<uuid> spelling is never the lock prefix');

    // 3) The holder record names the canonical session and a future deadline.
    const record = snapshot.records[0];
    assert.equal(record.session, LEAD_UUID);
    assert.equal(typeof record.until, 'number');
    assert.ok(record.until > Date.now() / 1000, 'the watch deadline is still ahead');
    assert.equal(record.pid, watcher.pid);

    // 4) The real vendored gate predicate opens this lock name for the lead
    //    frame's canonical session_id, and not for the raw spelling.
    const probe = (sessionId) => spawnSync(
      TEST_PYTHON,
      [
        '-c',
        [
          'import sys',
          'sys.path.insert(0, sys.argv[1])',
          'import turn_scope',
          'sys.stdout.write("true" if turn_scope.live_session_watcher(sys.argv[2], sys.argv[3]) else "false")',
        ].join('\n'),
        sharedDir,
        fillerRoot,
        sessionId,
      ],
      { encoding: 'utf8', env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1' } },
    );
    const live = probe(LEAD_UUID);
    assert.equal(live.status, 0, 'live_session_watcher probe failed: ' + String(live.stderr));
    assert.equal(live.stdout, 'true', 'live_session_watcher must find the exported-env watcher lock');
    const rawPrefix = probe(RAW_LEAD_ID);
    assert.equal(rawPrefix.status, 0, 'live_session_watcher raw probe failed: ' + String(rawPrefix.stderr));
    assert.equal(rawPrefix.stdout, 'false', 'a raw session-<uuid> spelling would never match the lock name');
  } finally {
    if (watcher && watcher.exitCode === null && watcher.signalCode === null) {
      watcher.kill('SIGTERM');
      await new Promise((resolve) => {
        const timer = setTimeout(() => {
          try { watcher.kill('SIGKILL'); } catch { /* already gone */ }
          resolve();
        }, 5000);
        watcher.once('exit', () => {
          clearTimeout(timer);
          resolve();
        });
      });
    }
    fs.rmSync(root, { recursive: true, force: true });
  }
});
