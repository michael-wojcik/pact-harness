/**
 * U4 (D-04, D-05, D-06, D-07): the v4.9.9 wait-filler gate driven through the
 * real DSH HarnessWorker and the real vendored hooks.
 *
 * - A live vendored pact_wait.py process holds a lock named with the canonical
 *   lead session id under {stateRoot}/pact-filler-state/. A lead PreToolUse
 *   Bash inert call (`echo ok`) then becomes the pinned END-W outcome: a v2
 *   envelope carrying one deny plus exactly one attributed turn_stop
 *   (continue:false, stopReason PACT-WAIT-END...). The raw pinned hook's own
 *   JSON is checked through the real adapter frame as well.
 * - Without a lock the same call is a plain v1 deny with no turn_stop, and a
 *   second consecutive filler stays plain (D-05 END-R is inert on DSH because
 *   the session frame carries no transcript_path).
 * - D-07: inert filler is denied for the lead and for a teammate frame; a live
 *   lock owned by the lead session never turns a teammate's filler into a
 *   turn_stop.
 *
 * All state lives under isolated temp roots; the operator's ~/.pact is never
 * addressed. Watcher processes are reaped in t.after.
 */
import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { HarnessWorker } from '../lib/worker.js';
import * as events from '../lib/events.js';
import * as handoff from '../lib/handoff.js';
import { readLockRecord, waitForStableLocks } from './v499_wait_lock_helper.js';

const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, '..', '..', '..');
const pluginRoot = path.join(repoRoot, 'vendor', 'pact-plugin', 'pact-plugin');
const hooksDir = path.join(pluginRoot, 'hooks');
const pactWaitScript = path.join(hooksDir, 'pact_wait.py');
const waitFillerGateScript = path.join(hooksDir, 'wait_filler_gate.py');
const pythonRoot = path.join(repoRoot, 'python', 'src');
const TEST_PYTHON = process.env.PACT_TEST_PYTHON ?? 'python3';

const LEAD_UUID = '9e8b24c7-a5c7-4472-be0d-9425427509d7';
const CHILD_UUID = 'c0de0000-1111-2222-3333-444444444444';
const RAW_LEAD_ID = 'session-' + LEAD_UUID;
const RAW_CHILD_ID = 'session-' + CHILD_UUID;
const TEAM = events.teamNameForSession(LEAD_UUID);

// First-denial text produced by the pinned v4.9.9 wait_filler_gate.
const PASSIVE_REASON =
  'Passive waiting is the protocol — end the turn with no tool call; teammate messages arrive as their own turns. ' +
  'A no-op command (echo or printf of fixed text, :, true, or a python3 heredoc that only prints constants) ' +
  'manufactures the next turn without producing new information; compose it with real work or end the turn.';

function shortTempDir(prefix) {
  const candidates = process.platform === 'darwin' ? ['/private/tmp', '/tmp'] : ['/tmp', '/private/tmp'];
  for (const base of candidates) {
    try {
      if (fs.statSync(base).isDirectory()) return fs.mkdtempSync(path.join(base, prefix));
    } catch { /* try the next candidate */ }
  }
  return fs.mkdtempSync(path.join(os.tmpdir(), prefix));
}

function leadAgent(projectDir) {
  return {
    session: { id: RAW_LEAD_ID, header: { cwd: projectDir } },
    name: 'lead',
    inject() {},
  };
}

function teammateAgent(projectDir) {
  return {
    session: { id: RAW_CHILD_ID, header: { cwd: projectDir, origin: 'subagent' } },
    name: 'backend',
    inject() {},
  };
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

async function stopWatcher(watcher) {
  if (!watcher || watcher.exitCode !== null || watcher.signalCode !== null) return;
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

/**
 * Isolated team/session/task-store state for one real worker. Mirrors what the
 * DSH bridge persists at session start: the team config, the lead and teammate
 * session contexts, and a live task store so shared.task_utils.resolve_task_dir
 * names a real team to the pinned hooks.
 */
async function fixture(t) {
  const root = shortTempDir('pact-v499-wait-');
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

  for (const sessionId of [LEAD_UUID, CHILD_UUID]) {
    const contextDir = handoff.sessionDirFor({ stateRoot, projectDir, sessionId });
    fs.mkdirSync(contextDir, { recursive: true });
    fs.writeFileSync(path.join(contextDir, 'pact-session-context.json'), JSON.stringify({
      team_name: TEAM, session_id: sessionId, project_dir: projectDir, plugin_root: pluginRoot,
    }));
  }

  const fx = { root, stateRoot, projectDir, home, env: baseEnv(home), watcher: null, watcherStderr: '' };
  const workers = [];
  fx.worker = new HarnessWorker({
    python: TEST_PYTHON, pluginRoot, stateRoot, env: fx.env, timeoutMs: 60000,
  });
  workers.push(fx.worker);

  t.after(async () => {
    await stopWatcher(fx.watcher);
    for (const worker of workers) {
      try { await worker.stop(); } catch { /* already stopped */ }
    }
    fs.rmSync(root, { recursive: true, force: true });
  });
  return fx;
}

/**
 * Spawn the real vendored pact_wait.py as a lead-owned watcher and wait until
 * it holds its canonical lock. Returns the lock record it wrote.
 */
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
  watcher.on('exit', (code, signal) => {
    exited = { code, signal };
  });

  const fillerRoot = path.join(fx.stateRoot, 'pact-filler-state');
  fx.fillerRoot = fillerRoot;
  // pact_wait creates each lock file before writing its holder JSON, and takes
  // its path-keyed and inode-keyed locks back to back. Act only on a snapshot
  // whose matching lock set and parseable records held still across a quiet
  // window, never on the first filename appearance.
  const snapshot = await waitForStableLocks({
    fillerRoot,
    sessionId: LEAD_UUID,
    pid: watcher.pid,
    exited: () => exited,
  });
  if (snapshot.exited) {
    throw new Error('pact_wait exited before holding a lock: ' + JSON.stringify(snapshot.exited) +
      ' stderr=' + fx.watcherStderr);
  }
  assert.ok(snapshot.lockNames.length > 0, 'expected a wait-<lead-session>-<64hex>.lock under pact-filler-state; saw ' +
    (fs.existsSync(fillerRoot) ? JSON.stringify(fs.readdirSync(fillerRoot)) : 'no directory') +
    ' stderr=' + fx.watcherStderr);
  const { lockNames, records } = snapshot;
  const lockName = lockNames[0];
  const record = records[0];
  assert.equal(record.session, LEAD_UUID);
  assert.equal(record.pid, watcher.pid);
  assert.equal(typeof record.until, 'number');
  assert.ok(record.until > Date.now() / 1000, 'the watch deadline is still ahead');
  return { watcher, lockName, lockNames, records, record, fillerRoot };
}

function fillerEvent(fx, { name = 'lead', callId }) {
  const agent = name === 'lead' ? leadAgent(fx.projectDir) : teammateAgent(fx.projectDir);
  return events.toolEvent('tool.pre', {
    name: 'bash',
    arguments: { command: 'echo ok' },
    callId,
    agent,
  }, {}, undefined);
}

/** Translate one emitted event through the real Python adapter to the legacy hook frame. */
function adapterFrame(fx, event) {
  const script = [
    'import json, sys',
    'from pact_harness.adapters.dsh import DshAdapter',
    'adapter = DshAdapter()',
    'parsed = adapter.normalize(json.load(sys.stdin))',
    'print(adapter.legacy_stdin(parsed).data.decode())',
  ].join('\n');
  const child = spawnSync(TEST_PYTHON, ['-c', script], {
    input: JSON.stringify(event),
    encoding: 'utf8',
    env: fx.env,
  });
  assert.equal(child.status, 0, 'adapter subprocess failed: ' + String(child.stderr));
  return JSON.parse(child.stdout);
}

/**
 * Run the pinned wait_filler_gate.py directly on the adapter frame under the
 * same hook environment the worker derives, and return its raw stdout JSON.
 */
function rawWaitFillerOutput(fx, frame, sessionId) {
  const env = {
    ...fx.env,
    CLAUDE_CONFIG_DIR: fx.stateRoot,
    CLAUDE_PLUGIN_ROOT: pluginRoot,
    CLAUDE_PID: String(process.pid),
    CLAUDE_PROJECT_DIR: fx.projectDir,
    CLAUDE_CODE_SESSION_ID: sessionId,
    PYTHONDONTWRITEBYTECODE: '1',
  };
  const hook = spawnSync(TEST_PYTHON, [waitFillerGateScript], {
    input: JSON.stringify(frame),
    encoding: 'utf8',
    env,
    cwd: fx.projectDir,
  });
  let json = null;
  try {
    json = JSON.parse(hook.stdout);
  } catch { /* asserted by the caller */ }
  return { status: hook.status, stdout: hook.stdout, stderr: hook.stderr, json };
}

function assertPlainEnvelope(envelope) {
  assert.equal(envelope.v, 1, 'plain filler deny is a v1 envelope');
  assert.equal(Array.isArray(envelope.directives), true);
}

test('a live pact_wait lock turns a lead inert filler into END-W deny plus exactly one turn_stop (D-04/D-05/D-06)', async (t) => {
  const fx = await fixture(t);
  const { record, lockName } = await armWatcher(fx);
  assert.equal(fx.watcher.exitCode, null, 'the watcher is alive while the filler is evaluated');

  const event = fillerEvent(fx, { callId: 'call-endw-1' });
  assert.equal(event.kind, 'tool.pre');
  assert.equal(event.tool.canonical, 'Bash');
  assert.deepEqual(event.tool.input, { command: 'echo ok' });
  assert.equal(event.actor.role, 'lead');
  assert.equal(event.session.id, LEAD_UUID);
  assert.equal('transcript_path' in event.session, false, 'the DSH session frame carries no transcript_path');

  const envelope = await fx.worker.evaluate(event);
  assert.equal(envelope.v, 2, 'a turn-ending END-W deny is decoded as a v2 envelope');
  assert.equal(envelope.meta.event, 'tool.pre');
  assert.equal(envelope.meta.adapter, 'dsh');
  assert.ok(envelope.meta.hook.split(',').includes('wait_filler_gate'), 'meta.hook names wait_filler_gate: ' + envelope.meta.hook);

  const directives = envelope.directives;
  assert.equal(directives.length, 2, 'exactly one deny plus one turn_stop: ' + JSON.stringify(directives));
  const denies = directives.filter((d) => d.kind === 'deny');
  const stops = directives.filter((d) => d.kind === 'turn_stop');
  assert.equal(denies.length, 1);
  assert.equal(stops.length, 1, 'exactly one turn_stop is decoded');
  const deny = denies[0];
  assert.equal(deny.rule, 'wait_filler_gate');
  assert.ok(deny.reason.startsWith('PACT-WAIT-END: '), 'deny reason carries END-W: ' + deny.reason);
  assert.match(deny.reason, /A watcher in this session is still running/);

  const stop = stops[0];
  assert.deepEqual(stop, {
    kind: 'turn_stop',
    gate: 'wait_filler_gate',
    stop_reason: deny.reason,
    continue: false,
  }, 'the turn_stop is attributed to wait_filler_gate and mirrors the deny reason');

  // The real pinned hook's own JSON for the same frame: deny + continue:false
  // + stopReason carrying END-W.
  const frame = adapterFrame(fx, event);
  assert.equal(frame.hook_event_name, 'PreToolUse');
  assert.equal(frame.tool_name, 'Bash');
  assert.equal(frame.session_id, LEAD_UUID);
  assert.equal(frame.cwd, fx.projectDir);
  assert.equal(fx.watcher.exitCode, null, 'the watcher is still alive for the raw hook invocation');
  const raw = rawWaitFillerOutput(fx, frame, LEAD_UUID);
  assert.equal(raw.status, 0, 'END-W is a graceful stop, not a hard-deny exit; stderr=' + raw.stderr);
  assert.ok(raw.json, 'raw hook stdout was JSON: ' + raw.stdout);
  assert.equal(raw.json.continue, false);
  assert.equal(raw.json.stopReason, deny.reason, 'raw stopReason is the END-W text the worker decoded');
  assert.equal(raw.json.hookSpecificOutput.hookEventName, 'PreToolUse');
  assert.equal(raw.json.hookSpecificOutput.permissionDecision, 'deny');
  assert.equal(raw.json.hookSpecificOutput.permissionDecisionReason, raw.json.stopReason);

  // The watcher's own lock records are still on disk and still belong to the
  // live watcher process — the gate only read them, never replaced them.
  // (pinned pact_wait.py holds both its path-keyed and inode-keyed locks,
  // both named wait-<lead-session>-<64hex>.lock under the same pid.)
  const stillHeld = fs.readdirSync(fx.fillerRoot).filter((name) => name.startsWith('wait-' + LEAD_UUID + '-') && name.endsWith('.lock'));
  assert.ok(stillHeld.length >= 1, 'the watcher lock is still on disk; saw ' + JSON.stringify(fs.readdirSync(fx.fillerRoot)));
  assert.ok(stillHeld.includes(lockName), 'the lock observed before the filler call is still held');
  for (const name of stillHeld) {
    const stillRecord = await readLockRecord(fx.fillerRoot, name);
    assert.equal(stillRecord.pid, record.pid);
    assert.equal(stillRecord.session, LEAD_UUID);
    assert.equal(stillRecord.until, record.until);
  }
});

test('without a live lock a lead filler is a plain deny with no turn_stop, and a second consecutive filler stays plain (D-05 END-R inert on DSH)', async (t) => {
  const fx = await fixture(t);

  const first = await fx.worker.evaluate(fillerEvent(fx, { callId: 'call-plain-1' }));
  assertPlainEnvelope(first);
  assert.equal(first.meta.event, 'tool.pre');
  assert.equal(first.meta.adapter, 'dsh');
  assert.equal(first.directives.length, 1, 'a plain deny carries one directive: ' + JSON.stringify(first.directives));
  const firstDeny = first.directives[0];
  assert.equal(firstDeny.kind, 'deny');
  assert.equal(firstDeny.rule, 'wait_filler_gate');
  assert.equal(firstDeny.reason, PASSIVE_REASON, 'first plain denial is the pinned passive-waiting text');
  assert.equal(firstDeny.reason.startsWith('PACT-WAIT-END'), false, 'no END-W without a live watcher lock');
  assert.equal(first.directives.some((d) => d.kind === 'turn_stop'), false, 'plain deny does not end the turn');
  assert.equal('continue' in firstDeny, false);

  const second = await fx.worker.evaluate(fillerEvent(fx, { callId: 'call-plain-2' }));
  assertPlainEnvelope(second);
  assert.equal(second.directives.length, 1, 'second consecutive filler is still one directive: ' + JSON.stringify(second.directives));
  const secondDeny = second.directives[0];
  assert.equal(secondDeny.kind, 'deny');
  assert.equal(secondDeny.rule, 'wait_filler_gate');
  assert.equal(secondDeny.reason,
    PASSIVE_REASON + ' This exact call has now been denied 2 times this session (2 filler calls in total).',
    'the gradient counts consecutive denials; it does not end the turn');
  assert.equal(secondDeny.reason.startsWith('PACT-WAIT-END'), false);
  assert.equal(second.directives.some((d) => d.kind === 'turn_stop'), false,
    'D-05 END-R needs a turn from transcript_path; DSH has none so it stays inert');
  assert.equal('continue' in secondDeny, false);
  assert.equal('stop_reason' in secondDeny, false);
  // The emitted DSH frame the worker normalized proves the absence.
  const emitted = fillerEvent(fx, { callId: 'call-plain-3' });
  assert.equal('transcript_path' in emitted.session, false);
  assert.equal('turn' in emitted, false);

  // The raw pinned hook on a real adapter frame agrees: exit 2 hard-deny,
  // stdout carries only hookSpecificOutput (no continue / stopReason keys).
  const frame = adapterFrame(fx, emitted);
  assert.equal('transcript_path' in frame, false, 'the adapter frame carries no transcript_path either');
  const raw = rawWaitFillerOutput(fx, frame, LEAD_UUID);
  assert.equal(raw.status, 2, 'plain wait_filler_gate deny exits 2; stderr=' + raw.stderr);
  assert.ok(raw.json, 'raw hook stdout was JSON: ' + raw.stdout);
  assert.equal(raw.json.hookSpecificOutput.hookEventName, 'PreToolUse');
  assert.equal(raw.json.hookSpecificOutput.permissionDecision, 'deny');
  // Third consecutive denial without a lock escalates to the pinned
  // FILLER-LOCK outlet text, still a plain hard deny with no turn end.
  const rawReason = raw.json.hookSpecificOutput.permissionDecisionReason;
  assert.ok(rawReason.startsWith('FILLER-LOCK: this exact call has been denied 3 times this session (3 filler calls in total).'), rawReason);
  assert.ok(rawReason.includes('PACT-WAIT-OUTLET:'), 'third denial names the structural wait outlet');
  assert.equal('continue' in raw.json, false, 'no END-W continue:false on the plain-deny path');
  assert.equal('stopReason' in raw.json, false);
  assert.equal(rawReason.startsWith('PACT-WAIT-END'), false);
  assert.deepEqual(Object.keys(raw.json), ['hookSpecificOutput']);
});

test('inert filler is denied for a teammate frame, and the lead session\'s live watcher never turns it into END-W (D-07)', async (t) => {
  const fx = await fixture(t);
  await armWatcher(fx);

  // Contrast: the lead frame in this same state root IS ended (END-W)...
  const leadEnvelope = await fx.worker.evaluate(fillerEvent(fx, { name: 'lead', callId: 'call-lead-in-lock' }));
  assert.equal(leadEnvelope.v, 2);
  assert.equal(leadEnvelope.directives.filter((d) => d.kind === 'turn_stop').length, 1);

  // ...while the teammate frame remains a plain deny with no turn_stop.
  const event = fillerEvent(fx, { name: 'backend', callId: 'call-teammate-in-lock' });
  assert.equal(event.actor.role, 'teammate');
  assert.equal(event.actor.name, 'backend');
  assert.equal(event.session.id, CHILD_UUID);
  const envelope = await fx.worker.evaluate(event);
  assertPlainEnvelope(envelope);
  assert.equal(envelope.meta.event, 'tool.pre');
  assert.equal(envelope.meta.adapter, 'dsh');
  assert.equal(envelope.directives.length, 1, 'teammate filler is denied once: ' + JSON.stringify(envelope.directives));
  const deny = envelope.directives[0];
  assert.equal(deny.kind, 'deny');
  assert.equal(deny.rule, 'wait_filler_gate');
  assert.equal(deny.reason, PASSIVE_REASON,
    'teammate plain denial uses the pinned text and names no END-W');
  assert.equal(deny.reason.startsWith('PACT-WAIT-END'), false);
  assert.equal(envelope.directives.some((d) => d.kind === 'turn_stop'), false,
    'the lead session\'s lock must not end a teammate turn');

  // The teammate got its own gradient state file; the lead's stays separate.
  const stateFiles = fs.readdirSync(path.join(fx.stateRoot, 'pact-filler-state'))
    .filter((name) => name.endsWith('.json') && !name.endsWith('.lock'))
    .sort();
  assert.deepEqual(stateFiles, [LEAD_UUID + '.json', CHILD_UUID + '.json'].sort(),
    'per-agent filler state is keyed by canonical session id');
});
