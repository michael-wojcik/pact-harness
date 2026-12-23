/**
 * U4 (D-08): v4.9.9 filler-state hygiene driven through the real DSH
 * HarnessWorker and the real vendored hooks.
 *
 * - A real wait_filler_gate denial and a live vendored pact_wait.py watcher
 *   keep their state under {stateRoot}/pact-filler-state/: the gate counter
 *   `<lead-session>.json` (plus its state-writer `.lock` sidecar) and the
 *   watcher's `wait-<lead-session>-<64hex>.lock` record. The directory is
 *   private (0700), every state file is a regular 0600 file owned by this
 *   process's uid, and the isolated HOME stays empty.
 * - The real vendored session_end reader/reaper runs under the DSH hook env
 *   (envelope meta.hook=session_end) and reaps only stale filler state:
 *   an old counter, an old unheld lock whose watch deadline passed, and a
 *   young unheld lock whose deadline passed are removed; the fresh counter,
 *   the young lock with a future deadline, both live watcher-held locks, a
 *   directory, a planted symlink and unrelated old files outside the filler
 *   root are left untouched (a symlink target is never followed).
 *
 * All state lives under isolated temp roots; the operator's ~/.pact is never
 * addressed. The watcher process is reaped in t.after.
 */
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { HarnessWorker } from '../lib/worker.js';
import * as events from '../lib/events.js';
import * as handoff from '../lib/handoff.js';

const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, '..', '..', '..');
const pluginRoot = path.join(repoRoot, 'vendor', 'pact-plugin', 'pact-plugin');
const hooksDir = path.join(pluginRoot, 'hooks');
const pactWaitScript = path.join(hooksDir, 'pact_wait.py');
const pythonRoot = path.join(repoRoot, 'python', 'src');
const TEST_PYTHON = process.env.PACT_TEST_PYTHON ?? 'python3';

const LEAD_UUID = '9e8b24c7-a5c7-4472-be0d-9425427509d7';
const RAW_LEAD_ID = 'session-' + LEAD_UUID;
const TEAM = events.teamNameForSession(LEAD_UUID);
const LOCK_NAME = new RegExp('^wait-' + LEAD_UUID + '-[0-9a-f]{64}\\.lock$');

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

function modeOf(target) {
  return fs.lstatSync(target).mode & 0o777;
}

function assertPrivateRegularFile(target) {
  const stat = fs.lstatSync(target);
  assert.equal(stat.isSymbolicLink(), false, target + ' is not a symlink');
  assert.equal(stat.isFile(), true, target + ' is a regular file');
  assert.equal(modeOf(target), 0o600, target + ' mode is 0600');
  assert.equal(stat.uid, process.getuid(), target + ' is owned by this user');
  assert.equal(stat.nlink, 1, target + ' has a single link');
}

function readJournalTypes(sessionDir) {
  const file = path.join(sessionDir, 'session-journal.jsonl');
  if (!fs.existsSync(file)) return [];
  return fs.readFileSync(file, 'utf8').split('\n').filter(Boolean).map((line) => JSON.parse(line).type);
}

/** Isolated team/session state for one real worker. */
function fixture(t) {
  const root = shortTempDir('pact-v499-hyg-');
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
      { name: 'backend', agentType: 'pact-backend-coder' },
    ],
  }));

  const storeDir = path.join(stateRoot, 'tasks', TEAM);
  fs.mkdirSync(storeDir, { recursive: true });
  fs.writeFileSync(path.join(storeDir, '11.json'), JSON.stringify({
    id: '11', subject: 'watcher target', status: 'in_progress', owner: 'coder', metadata: {},
  }));

  const sessionDir = handoff.sessionDirFor({ stateRoot, projectDir, sessionId: LEAD_UUID });
  fs.mkdirSync(sessionDir, { recursive: true });
  fs.writeFileSync(path.join(sessionDir, 'pact-session-context.json'), JSON.stringify({
    team_name: TEAM, session_id: LEAD_UUID, project_dir: projectDir, plugin_root: pluginRoot,
  }));

  const env = baseEnv(home);
  const fx = {
    root, stateRoot, projectDir, home, env, teamDir, sessionDir,
    fillerRoot: path.join(stateRoot, 'pact-filler-state'),
    watcher: null, watcherStderr: '',
  };
  fx.worker = new HarnessWorker({
    python: TEST_PYTHON, pluginRoot, stateRoot, env, timeoutMs: 60000,
  });
  fx.leadAgent = {
    session: { id: RAW_LEAD_ID, header: { cwd: projectDir } },
    name: 'lead',
    inject() {},
  };
  fx.session = { id: RAW_LEAD_ID, header: { cwd: projectDir } };

  t.after(async () => {
    if (fx.watcher && fx.watcher.exitCode === null && fx.watcher.signalCode === null) {
      fx.watcher.kill('SIGTERM');
      await new Promise((resolve) => {
        const timer = setTimeout(() => {
          try { fx.watcher.kill('SIGKILL'); } catch { /* already gone */ }
          resolve();
        }, 5000);
        fx.watcher.once('exit', () => {
          clearTimeout(timer);
          resolve();
        });
      });
    }
    try { await fx.worker.stop(); } catch { /* already stopped */ }
    fs.rmSync(root, { recursive: true, force: true });
  });
  return fx;
}

function fillerEvent(fx) {
  return events.toolEvent('tool.pre', {
    name: 'bash',
    arguments: { command: 'echo ok' },
    callId: 'call-hyg-1',
    agent: fx.leadAgent,
  }, {}, undefined);
}

/** Spawn the real vendored pact_wait.py as a lead-owned watcher. */
async function armWatcher(fx) {
  const env = {
    ...fx.env,
    CLAUDE_CONFIG_DIR: fx.stateRoot,
    CLAUDE_CODE_SESSION_ID: LEAD_UUID,
    PYTHONDONTWRITEBYTECODE: '1',
  };
  const watcher = spawn(
    TEST_PYTHON,
    [pactWaitScript, '--team', TEAM, '--task', '11', '--predicate', 'handoff', '--deadline', '60'],
    { env, stdio: ['ignore', 'pipe', 'pipe'] },
  );
  fx.watcher = watcher;
  watcher.stderr.setEncoding('utf8');
  watcher.stderr.on('data', (chunk) => {
    fx.watcherStderr += chunk;
  });
  let exited = null;
  watcher.once('exit', (code, signal) => {
    exited = { code, signal };
  });

  // pact_wait takes its path-keyed lock and its inode-keyed lock as two
  // separate files created back to back. Wait until the set of matching locks
  // and their holder records has been stable for a quiet window so the snapshot
  // never returns between the two creations (which flakes under full-suite load).
  const giveUp = Date.now() + 20000;
  let matching = [];
  let lastKey = null;
  let stableSince = 0;
  const QUITE_MS = 200;
  while (Date.now() < giveUp) {
    if (exited) {
      throw new Error('pact_wait exited before holding a lock: ' + JSON.stringify(exited) +
        ' stderr=' + fx.watcherStderr);
    }
    if (fs.existsSync(fx.fillerRoot)) {
      const names = fs.readdirSync(fx.fillerRoot).filter((name) => LOCK_NAME.test(name)).sort();
      let key = null;
      if (names.length > 0) {
        try {
          const records = names.map((name) => JSON.parse(fs.readFileSync(path.join(fx.fillerRoot, name), 'utf8')));
          if (records.every((record) => record.pid === watcher.pid && record.session === LEAD_UUID && typeof record.until === 'number')) {
            key = names.map((name, index) => name + '=' + JSON.stringify(records[index])).join('|');
          }
        } catch { /* a record is mid-write; retry */ }
      }
      if (key !== null && key === lastKey) {
        if (Date.now() - stableSince >= QUITE_MS) {
          matching = names;
          break;
        }
      } else if (key !== null) {
        lastKey = key;
        stableSince = Date.now();
      } else {
        lastKey = null;
        stableSince = 0;
      }
    }
    await new Promise((resolve) => setTimeout(resolve, 20));
  }
  assert.ok(matching.length > 0, 'expected wait-<lead-session>-<64hex>.lock record(s) for the live watcher under pact-filler-state; saw ' +
    (fs.existsSync(fx.fillerRoot) ? JSON.stringify(fs.readdirSync(fx.fillerRoot)) : 'no directory') +
    ' stderr=' + fx.watcherStderr);
  return { watcher, lockNames: matching };
}

function readLock(fx, name) {
  return JSON.parse(fs.readFileSync(path.join(fx.fillerRoot, name), 'utf8'));
}

test('gate state and live watcher locks live under {stateRoot}/pact-filler-state as private 0600 files, HOME untouched (D-08)', async (t) => {
  const fx = fixture(t);
  const uid = process.getuid();

  const envelope = await fx.worker.evaluate(fillerEvent(fx));
  assert.equal(envelope.v, 1);
  assert.equal(envelope.meta.event, 'tool.pre');
  assert.equal(envelope.meta.hook.split(',').includes('wait_filler_gate'), true);
  assert.deepEqual(envelope.directives.map((directive) => directive.kind), ['deny']);
  assert.equal(envelope.directives[0].rule, 'wait_filler_gate');

  // The filler root is private and owned by this user.
  assert.equal(fs.statSync(fx.fillerRoot).isDirectory(), true);
  assert.equal(modeOf(fx.fillerRoot), 0o700, 'pact-filler-state is 0700');
  assert.equal(fs.statSync(fx.fillerRoot).uid, uid);

  // Gate counter file: private regular 0600 file with the measured shape.
  const gateFile = path.join(fx.fillerRoot, LEAD_UUID + '.json');
  assertPrivateRegularFile(gateFile);
  const gateState = JSON.parse(fs.readFileSync(gateFile, 'utf8'));
  assert.deepEqual(Object.keys(gateState), ['pact-orchestrator']);
  assert.deepEqual(Object.keys(gateState['pact-orchestrator']).sort(), ['pairs', 'total', 'valve_budget']);
  assert.equal(gateState['pact-orchestrator'].total, 1);
  assert.equal(gateState['pact-orchestrator'].valve_budget, 0);
  assert.equal(Object.keys(gateState['pact-orchestrator'].pairs).length, 1);
  assert.equal(Object.values(gateState['pact-orchestrator'].pairs)[0], 1);

  // The state writer's sidecar lock sits beside it, also private.
  assertPrivateRegularFile(gateFile + '.lock');

  // Arm the real watcher; it writes its holder record(s) into the same root.
  const { watcher, lockNames } = await armWatcher(fx);
  assert.equal(watcher.exitCode, null, 'the watcher is alive');
  for (const name of lockNames) {
    const lockPath = path.join(fx.fillerRoot, name);
    assertPrivateRegularFile(lockPath);
    const record = readLock(fx, name);
    assert.deepEqual(Object.keys(record).sort(), ['locked_at', 'pid', 'session', 'until']);
    assert.equal(record.session, LEAD_UUID);
    assert.equal(record.pid, watcher.pid);
    assert.equal(typeof record.until, 'number');
    assert.ok(record.until > Date.now() / 1000, 'watch deadline is still ahead');
    assert.match(record.locked_at, /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$/);
  }
  assert.ok(lockNames.some((name) => readLock(fx, name).pid === watcher.pid),
    'at least one held lock record names the live watcher pid');

  // Everything in the filler root is a private regular file owned by us;
  // nothing leaks into HOME or beside the state root.
  for (const name of fs.readdirSync(fx.fillerRoot)) {
    assertPrivateRegularFile(path.join(fx.fillerRoot, name));
  }
  assert.deepEqual(fs.readdirSync(fx.home), [], 'isolated HOME stays empty');
  assert.equal(fs.existsSync(path.join(fx.stateRoot, 'pact-filler-state')), true);
  const strays = fs.readdirSync(fx.stateRoot).filter((name) => /^wait-|\.lock$/.test(name));
  assert.deepEqual(strays, [], 'no filler or watcher lock files are written directly under the state root');
});

test('real session_end reader/reaper under DSH hook env reaps only expired filler state and never follows a symlink or touches unrelated files (D-08)', async (t) => {
  const fx = fixture(t);

  // Produce real state first: gate counter + live watcher-held locks.
  const fillEnvelope = await fx.worker.evaluate(fillerEvent(fx));
  assert.deepEqual(fillEnvelope.directives.map((directive) => directive.kind), ['deny']);
  const { watcher } = await armWatcher(fx);
  const liveBefore = new Map(
    fs.readdirSync(fx.fillerRoot).filter((name) => LOCK_NAME.test(name)).sort()
      .map((name) => [name, fs.readFileSync(path.join(fx.fillerRoot, name), 'utf8')]),
  );
  assert.ok(liveBefore.size > 0, 'the live watcher holds at least one canonical lock');
  const lockNames = [...liveBefore.keys()];

  const now = Date.now();
  const old = new Date(now - 40 * 86400 * 1000);

  // 1. Old gate/acceptance counter (past the 30-day TTL) — must be reaped.
  const oldCounter = path.join(fx.fillerRoot, 'old-session.json');
  fs.writeFileSync(oldCounter, '{}');
  fs.utimesSync(oldCounter, old, old);

  // 2. Old unheld lock whose mtime is past the 1-day TTL — must be reaped.
  const oldLock = path.join(fx.fillerRoot, 'wait-' + LEAD_UUID + '-' + 'a'.repeat(64) + '.lock');
  fs.writeFileSync(oldLock, JSON.stringify({
    pid: 999999, session: LEAD_UUID, until: Math.floor(now / 1000) - 100,
    locked_at: '2026-01-01T00:00:00+00:00',
  }));
  fs.utimesSync(oldLock, old, old);

  // 3. Young unheld lock whose recorded watch deadline already passed — reaped at any age.
  const pastLock = path.join(fx.fillerRoot, 'wait-stale-past.lock');
  fs.writeFileSync(pastLock, JSON.stringify({ pid: 999999, session: 'stale', until: now / 1000 - 100 }));

  // 4. Fresh counter, young future lock: live state — must stay.
  const freshCounter = path.join(fx.fillerRoot, 'fresh-session.json');
  fs.writeFileSync(freshCounter, '{"keep":true}');
  const youngLock = path.join(fx.fillerRoot, 'wait-young.lock');
  fs.writeFileSync(youngLock, JSON.stringify({ pid: 999999, session: 'young', until: now / 1000 + 86400 }));

  // 5. Things the reaper does not own — all must stay untouched.
  const unrelatedDir = path.join(fx.fillerRoot, 'unrelated-dir');
  fs.mkdirSync(unrelatedDir);
  const outsideVictim = path.join(fx.projectDir, 'outside-victim.txt');
  fs.writeFileSync(outsideVictim, 'do not follow or delete');
  fs.utimesSync(outsideVictim, old, old);
  const plantedLink = path.join(fx.fillerRoot, 'wait-planted.lock');
  fs.symlinkSync(outsideVictim, plantedLink);
  const rootVictim = path.join(fx.stateRoot, 'unrelated-root.txt');
  fs.writeFileSync(rootVictim, 'keep root');
  fs.utimesSync(rootVictim, old, old);
  const sessionVictim = path.join(fx.sessionDir, 'unrelated-session-file.txt');
  fs.writeFileSync(sessionVictim, 'keep session');
  fs.utimesSync(sessionVictim, old, old);

  const beforeNames = fs.readdirSync(fx.fillerRoot).sort();
  assert.equal(beforeNames.includes('old-session.json'), true);
  assert.equal(beforeNames.includes('wait-stale-past.lock'), true);

  // Real SessionEnd dispatch through the worker.
  const endEvent = events.sessionEndEvent(fx.session, {});
  assert.equal(endEvent.kind, 'session.end');
  const endEnvelope = await fx.worker.evaluate(endEvent);
  assert.equal(endEnvelope.v, 1);
  assert.deepEqual(endEnvelope.directives, [{ kind: 'silent' }]);
  assert.equal(endEnvelope.meta.hook, 'session_end', 'the vendored session_end hook ran under the DSH hook env');
  assert.equal(endEnvelope.meta.event, 'session.end');
  assert.equal(endEnvelope.meta.adapter, 'dsh');
  assert.equal(watcher.exitCode, null, 'the live watcher stayed alive while the reaper ran');

  const afterNames = fs.readdirSync(fx.fillerRoot).sort();
  const expected = [
    LEAD_UUID + '.json',
    LEAD_UUID + '.json.lock',
    'fresh-session.json',
    'unrelated-dir',
    'wait-planted.lock',
    'wait-young.lock',
    ...lockNames,
  ].sort();
  assert.deepEqual(afterNames, expected,
    'reaped: old counter, old unheld lock, past-deadline young lock; kept: live locks, fresh state, non-owned entries');

  for (const reaped of ['old-session.json', 'wait-' + LEAD_UUID + '-' + 'a'.repeat(64) + '.lock', 'wait-stale-past.lock']) {
    assert.equal(fs.existsSync(path.join(fx.fillerRoot, reaped)), false, reaped + ' was reaped');
  }

  // Live watcher-held locks keep their exact bytes.
  for (const [name, bytes] of liveBefore) {
    assert.equal(fs.readFileSync(path.join(fx.fillerRoot, name), 'utf8'), bytes, name + ' held by a live watcher is untouched');
    assertPrivateRegularFile(path.join(fx.fillerRoot, name));
  }
  // Fresh state untouched.
  assert.equal(fs.readFileSync(freshCounter, 'utf8'), '{"keep":true}');
  assert.equal(fs.readFileSync(youngLock, 'utf8'), JSON.stringify({ pid: 999999, session: 'young', until: now / 1000 + 86400 }));
  assert.equal(modeOf(fx.fillerRoot), 0o700, 'the filler root keeps its private mode after the reaper ran');
  // Non-owned entries untouched.
  assert.equal(fs.statSync(unrelatedDir).isDirectory(), true);
  assert.equal(fs.lstatSync(plantedLink).isSymbolicLink(), true, 'the planted symlink is left in place');
  assert.equal(fs.readFileSync(outsideVictim, 'utf8'), 'do not follow or delete', 'the symlink target was never followed or truncated');
  assert.equal(Math.abs(fs.statSync(outsideVictim).mtimeMs - old.getTime()) < 1000, true, 'the symlink target mtime is untouched');
  assert.equal(fs.readFileSync(rootVictim, 'utf8'), 'keep root');
  assert.equal(Math.abs(fs.statSync(rootVictim).mtimeMs - old.getTime()) < 1000, true);
  assert.equal(fs.readFileSync(sessionVictim, 'utf8'), 'keep session');
  assert.equal(Math.abs(fs.statSync(sessionVictim).mtimeMs - old.getTime()) < 1000, true);

  // The reaper ran from the real session_end hook: the hook's own journal
  // events landed in the lead session journal.
  const types = readJournalTypes(fx.sessionDir);
  assert.equal(types.includes('session_end'), true, 'session_end journal row landed: ' + JSON.stringify(types));
  assert.equal(types[0], 'session_end');
});
