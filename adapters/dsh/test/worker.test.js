import assert from 'node:assert/strict';
import { execSync, spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';

import { normalizeConfig } from '../index.js';
import * as events from '../lib/events.js';
import {
  HarnessWorker,
  SUPPORTED_ENVELOPE_VERSIONS,
  REQUIRED_DIRECTIVES,
  WORKER_CAPABILITY_MISSING,
  WORKER_CAPABILITY_MALFORMED,
  WorkerCapabilityError,
  WorkerSpawnError,
  requestOverSocket,
  socketPathFor,
} from '../lib/worker.js';

const REPO_ROOT = path.resolve(import.meta.dirname, '..', '..', '..');
const SRC = path.join(REPO_ROOT, 'python', 'src');
const PLUGIN = path.join(REPO_ROOT, 'vendor', 'pact-plugin', 'pact-plugin');

function pythonAvailable() {
  if (!fs.existsSync(PLUGIN)) return false;
  try {
    execSync(
      'python3 -c "import sys; raise SystemExit(0 if sys.version_info[:2] >= (3, 12) else 1)"',
      { stdio: 'ignore' },
    );
    execSync('python3 -c "import pact_harness"', {
      stdio: 'ignore',
      env: { ...process.env, PYTHONPATH: SRC },
    });
    return true;
  } catch {
    return false;
  }
}

test('socket paths stay short and are per process', () => {
  const first = socketPathFor('/tmp/state', 1234);
  const second = socketPathFor(undefined, 1234);
  assert.match(first, /pact-harness\/dsh-1234-\d+\.sock$/);
  assert.ok(second.startsWith(os.tmpdir()));
  assert.ok(first.length < 100);
});

test('config resolves interpreter and roots from the environment', () => {
  const config = normalizeConfig({}, { PACT_DSH_PYTHON: '/opt/py', PACT_PLUGIN_ROOT: '/p', PACT_HOME: '/s' });
  assert.equal(config.python, '/opt/py');
  assert.equal(config.pluginRoot, '/p');
  assert.equal(config.stateRoot, '/s');
});

test('the state root defaults to the same place the Python side uses', () => {
  const config = normalizeConfig({}, {});
  assert.equal(config.stateRoot, path.join(os.homedir(), '.pact'));
});

test('the worker evaluates a DSH event end to end', { skip: !pythonAvailable() }, async (t) => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-test-'));
  const worker = new HarnessWorker({
    python: 'python3',
    pluginRoot: PLUGIN,
    stateRoot,
    env: { ...process.env, PYTHONPATH: SRC },
    timeoutMs: 60000,
  });
  t.after(() => worker.stop());

  const envelope = await worker.evaluate({
    v: 1,
    id: 'evt_node_1',
    kind: 'tool.pre',
    at: new Date().toISOString(),
    adapter: 'dsh',
    session: { id: 'sess-node', cwd: REPO_ROOT, project_dir: REPO_ROOT },
    actor: { role: 'lead', name: 'lead', type: 'pact-orchestrator' },
    tool: {
      canonical: 'Edit',
      native: 'edit',
      input: { file_path: path.join(REPO_ROOT, 'README.md') },
    },
  });

  assert.equal(envelope.v, 1);
  assert.equal(envelope.meta.adapter, 'dsh');
  assert.equal(envelope.meta.event, 'tool.pre');
  assert.ok(Array.isArray(envelope.directives));
  assert.ok(envelope.directives.length > 0);
  assert.ok(envelope.meta.elapsed_ms >= 0);
});

test('a real gate refuses a real force-push through the worker', { skip: !pythonAvailable() }, async (t) => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-deny-'));
  const worker = new HarnessWorker({
    python: 'python3',
    pluginRoot: PLUGIN,
    stateRoot,
    env: { ...process.env, PYTHONPATH: SRC },
    timeoutMs: 60000,
  });
  t.after(() => worker.stop());

  const envelope = await worker.evaluate({
    v: 1,
    id: 'evt_node_deny',
    kind: 'tool.pre',
    at: new Date().toISOString(),
    adapter: 'dsh',
    session: { id: 'sess-deny', cwd: REPO_ROOT, project_dir: REPO_ROOT },
    actor: { role: 'lead', name: 'lead', type: 'pact-orchestrator' },
    tool: {
      canonical: 'Bash',
      native: 'bash',
      input: { command: 'git push --force origin main' },
    },
  });

  const refusal = envelope.directives.find((directive) => directive.kind === 'deny');
  assert.ok(refusal, 'merge_guard_pre should refuse a force-push');
  assert.equal(refusal.rule, 'merge_guard_pre');
  assert.match(refusal.reason, /approval/i);
});
test('a real gate refuses a staged secret through the worker', { skip: !pythonAvailable() }, async (t) => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-git-'));
  const repo = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-git-repo-'));
  execSync('git init -q', { cwd: repo });
  fs.writeFileSync(path.join(repo, '.env'), 'API_KEY=sk-live-secret\n');
  // -f: a user-level global excludesfile commonly ignores .env; this repo must
  // stage it deliberately so the real hook has a secret to refuse.
  execSync('git add -f .env', { cwd: repo });
  // G-43: an inherited PACT_* knob can change a gate's OWN mode, and this
  // witness drives the real hook; clear them rather than inherit the shell.
  const env = { ...process.env, PYTHONPATH: SRC };
  for (const key of Object.keys(env)) {
    if (key.startsWith('PACT_')) delete env[key];
  }
  const worker = new HarnessWorker({
    python: 'python3',
    pluginRoot: PLUGIN,
    stateRoot,
    env,
    timeoutMs: 60000,
  });
  t.after(() => {
    worker.stop();
    fs.rmSync(stateRoot, { recursive: true, force: true });
    fs.rmSync(repo, { recursive: true, force: true });
  });

  const envelope = await worker.evaluate({
    v: 1,
    id: 'evt_node_git_commit',
    kind: 'tool.pre',
    at: new Date().toISOString(),
    adapter: 'dsh',
    session: { id: 'sess-git', cwd: repo, project_dir: repo },
    actor: { role: 'lead', name: 'lead', type: 'pact-orchestrator' },
    tool: {
      canonical: 'Bash',
      native: 'bash',
      input: { command: 'git commit -m "test"' },
    },
  });

  const refusal = envelope.directives.find((directive) => directive.kind === 'deny');
  assert.ok(refusal, 'git_commit_check should refuse a staged .env');
  assert.equal(refusal.rule, 'git_commit_check');
  assert.match(refusal.reason, /\.env|secret/i);
});
test('a real gate refuses a staged terminal force-push through the worker (B2)', { skip: !pythonAvailable() }, async (t) => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-terminal-'));
  const env = { ...process.env, PYTHONPATH: SRC };
  for (const key of Object.keys(env)) {
    if (key.startsWith('PACT_')) delete env[key];
  }
  const worker = new HarnessWorker({
    python: 'python3',
    pluginRoot: PLUGIN,
    stateRoot,
    env,
    timeoutMs: 60000,
  });
  t.after(() => {
    worker.stop();
    fs.rmSync(stateRoot, { recursive: true, force: true });
  });

  // The bridge synthesises `command` from terminal_send's text (B2), so the
  // staged force-push reaches the real merge_guard_pre exactly like a Bash call.
  const agent = { session: { id: 'sess-terminal', header: { cwd: REPO_ROOT } } };
  const event = events.toolEvent('tool.pre', {
    callId: 'call-staged-terminal',
    name: 'terminal_send',
    arguments: { sessionId: 't1', text: 'git push --force origin main', submit: false },
    agent,
  }, {});
  assert.equal(event.tool.canonical, 'Bash');
  assert.equal(event.tool.input.command, 'git push --force origin main');

  const envelope = await worker.evaluate(event);
  const refusal = envelope.directives.find((directive) => directive.kind === 'deny');
  assert.ok(refusal, 'merge_guard_pre should refuse the staged force-push');
  assert.equal(refusal.rule, 'merge_guard_pre');
});

// ── A04 capability negotiation and four-way skew matrix ────────────────────

function capabilityEvent(command = 'stop-now') {
  return {
    v: 1,
    id: 'evt_cap_' + command,
    kind: 'tool.pre',
    at: new Date().toISOString(),
    adapter: 'dsh',
    session: { id: 'sess-cap', cwd: REPO_ROOT, project_dir: REPO_ROOT },
    actor: { role: 'lead', name: 'lead', type: 'pact-orchestrator' },
    tool: {
      canonical: 'Bash',
      native: 'bash',
      input: { command },
    },
  };
}

// A minimal real plugin root whose PreToolUse hook requests a turn stop when
// the Bash command is 'stop-now', and emits an ordinary inject otherwise.
// This drives the REAL Python worker + registry + engine + fold end to end.
function makeTurnStopPlugin(t) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-turnstop-plugin-'));
  fs.mkdirSync(path.join(root, 'hooks'), { recursive: true });
  // warm_import imports shared, whose __init__ adds the hooks dir to sys.path
  // and imports top-level hook modules (pin_caps etc.). Expose the pinned
  // hooks tree, except the real manifest/hooks which this fixture replaces.
  for (const entry of fs.readdirSync(path.join(PLUGIN, 'hooks'))) {
    if (entry === 'hooks.json') continue;
    const source = path.join(PLUGIN, 'hooks', entry);
    fs.symlinkSync(source, path.join(root, 'hooks', entry), fs.statSync(source).isDirectory() ? 'dir' : 'file');
  }
  fs.writeFileSync(
    path.join(root, 'hooks', 'hooks.json'),
    JSON.stringify({
      hooks: {
        PreToolUse: [
          {
            hooks: [
              { type: 'command', command: 'python3 "${CLAUDE_PLUGIN_ROOT}/hooks/turn_stop_fixture.py"' },
            ],
          },
        ],
      },
    }),
  );
  fs.writeFileSync(
    path.join(root, 'hooks', 'turn_stop_fixture.py'),
    [
      'import json',
      'import sys',
      'try:',
      '    payload = json.load(sys.stdin)',
      'except Exception:',
      '    payload = {}',
      'command = (payload.get("tool_input") or {}).get("command", "")',
      'if command == "stop-now":',
      '    print(json.dumps({"continue": False, "stopReason": "fixture requested stop"}))',
      'else:',
      '    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "ordinary advice"}}))',
    ].join('\n') + '\n',
  );
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  return root;
}

async function startRawNewPythonWorker(t, pluginRoot) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-cap-raw-'));
  const stateRoot = path.join(root, 'state');
  fs.mkdirSync(stateRoot, { mode: 0o700 });
  const socketPath = path.join(stateRoot, 'worker.sock');
  const child = spawn(
    'python3',
    ['-m', 'pact_harness', 'serve', '--socket', socketPath, '--plugin-root', pluginRoot],
    { env: { ...process.env, PYTHONPATH: SRC }, stdio: ['ignore', 'ignore', 'pipe'] },
  );
  let stderr = '';
  child.stderr.setEncoding('utf8');
  child.stderr.on('data', (chunk) => { stderr += chunk; });
  t.after(() => {
    try { child.kill('SIGKILL'); } catch { /* already gone */ }
    fs.rmSync(root, { recursive: true, force: true });
  });
  const deadline = Date.now() + 20000;
  while (Date.now() < deadline) {
    if (child.exitCode !== null) throw new Error('raw worker exited early: ' + stderr);
    try {
      const pong = await requestOverSocket(socketPath, { type: 'ping' }, 300);
      if (pong?.status === 'ok') return { stateRoot, socketPath };
    } catch {
      await new Promise((resolve) => setTimeout(resolve, 50));
    }
  }
  throw new Error('raw worker never answered ping: ' + stderr);
}

test('test_new_pair_negotiates_v2', { skip: !pythonAvailable() }, async (t) => {
  const pluginRoot = makeTurnStopPlugin(t);
  const raw = await startRawNewPythonWorker(t, pluginRoot);
  const request = (event, extra = {}) => ({
    type: 'evaluate',
    adapter: 'dsh',
    event,
    state_root: raw.stateRoot,
    ...extra,
  });

  // New JS + new Python over the real worker: v2 turn_stop is delivered.
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-newpair-'));
  fs.chmodSync(stateRoot, 0o700);
  const worker = new HarnessWorker({
    python: 'python3',
    pluginRoot,
    stateRoot,
    env: { ...process.env, PYTHONPATH: SRC },
    timeoutMs: 60000,
  });
  t.after(() => {
    worker.stop();
    fs.rmSync(stateRoot, { recursive: true, force: true });
  });
  const envelope = await worker.evaluate(capabilityEvent('stop-now'));
  assert.equal(envelope.v, 2);
  const stop = envelope.directives.find((d) => d.kind === 'turn_stop');
  assert.ok(stop, 'the new pair must receive turn_stop');
  assert.equal(stop.continue, false);
  assert.equal(stop.stop_reason, 'fixture requested stop');
  assert.equal(stop.gate, 'turn_stop_fixture');

  // The raw new-pair request sees the protocol banner and v2 opt-in.
  const wire = await requestOverSocket(
    raw.socketPath,
    request(capabilityEvent('stop-now'), {
      supported_envelope_versions: [1, 2],
      required_capabilities: ['turn_stop'],
    }),
    15000,
  );
  assert.equal(wire.status, 'ok');
  assert.deepEqual(wire.protocol, { envelopeVersions: [1, 2], directives: ['turn_stop'] });
  assert.equal(wire.envelope.v, 2);
  assert.deepEqual(wire.envelope.directives.map((d) => d.kind), ['turn_stop']);
  assert.deepEqual(wire.envelope.directives[0], {
    kind: 'turn_stop',
    continue: false,
    stop_reason: 'fixture requested stop',
    gate: 'turn_stop_fixture',
  });

  // Ordinary output stays v1 even for a new pair, and still carries the banner.
  const ordinary = await requestOverSocket(
    raw.socketPath,
    request(capabilityEvent('ordinary'), {
      supported_envelope_versions: [1, 2],
      required_capabilities: ['turn_stop'],
    }),
    15000,
  );
  assert.equal(ordinary.status, 'ok');
  assert.deepEqual(ordinary.protocol, { envelopeVersions: [1, 2], directives: ['turn_stop'] });
  assert.equal(ordinary.envelope.v, 1);
  assert.deepEqual(ordinary.envelope.directives.map((d) => d.kind), ['inject']);
});

test('test_legacy_client_gets_error_not_v2', { skip: !pythonAvailable() }, async (t) => {
  const pluginRoot = makeTurnStopPlugin(t);
  const raw = await startRawNewPythonWorker(t, pluginRoot);
  const legacyRequest = (event) => ({
    type: 'evaluate',
    adapter: 'dsh',
    event,
    state_root: raw.stateRoot,
  });

  // Legacy JS request (no capability fields) + new Python that would emit v2:
  // explicit structured error, no v2 envelope ever reaches the legacy client.
  const stopped = await requestOverSocket(raw.socketPath, legacyRequest(capabilityEvent('stop-now')), 15000);
  assert.equal(stopped.type, 'evaluate');
  assert.equal(stopped.status, 'error');
  assert.equal(stopped.code, 'envelope_capability_required');
  assert.equal(Object.hasOwn(stopped, 'envelope'), false);
  assert.match(stopped.error, /turn_stop|v2|envelope/i);

  // Legacy request on an ordinary event still yields v1 unchanged.
  const ordinary = await requestOverSocket(raw.socketPath, legacyRequest(capabilityEvent('ordinary')), 15000);
  assert.equal(ordinary.status, 'ok');
  assert.deepEqual(ordinary.protocol, { envelopeVersions: [1, 2], directives: ['turn_stop'] });
  assert.equal(ordinary.envelope.v, 1);
  assert.deepEqual(ordinary.envelope.directives.map((d) => d.kind), ['inject']);

  // The negotiation constants the new client advertises are exact.
  assert.deepEqual(SUPPORTED_ENVELOPE_VERSIONS, [1, 2]);
  assert.deepEqual(REQUIRED_DIRECTIVES, ['turn_stop']);
});

const CAP_FIXTURE = path.join(import.meta.dirname, '..', 'fixtures', 'fake_worker.mjs');

function capScratch() {
  // The fake worker derives its socket from stateRoot/pact-harness/dsh-*.sock;
  // macOS AF_UNIX sun_path is short, so keep this scratch path short (/tmp is
  // resolved to /private/tmp by resolveStateRoot, still well under the limit).
  const stateRoot = fs.mkdtempSync(path.join('/tmp', 'pcap-'));
  const root = path.join(stateRoot, 'root');
  fs.mkdirSync(root, { recursive: true });
  return { root, stateRoot };
}

function capStubWorker(mode, root, stateRoot, extraEnv = {}) {
  const stub = path.join(stateRoot, 'fake-worker-' + mode + '.mjs');
  fs.copyFileSync(CAP_FIXTURE, stub);
  fs.chmodSync(stub, 0o755);
  return new HarnessWorker({
    python: stub,
    pluginRoot: root,
    stateRoot,
    env: { ...process.env, STUB_MODE: mode, STUB_STATE: stateRoot, ...extraEnv },
    timeoutMs: 2000,
    startTimeoutMs: 5000,
  });
}

test('test_old_js_banner_missing_explicit_failure', { skip: !pythonAvailable() }, async (t) => {
  const { root, stateRoot } = capScratch();
  const worker = capStubWorker('legacy_response', root, stateRoot);
  t.after(() => {
    worker.stop();
    fs.rmSync(root, { recursive: true, force: true });
    fs.rmSync(stateRoot, { recursive: true, force: true });
  });
  await assert.rejects(
    () => worker.evaluate(capabilityEvent('stop-now')),
    (error) => {
      assert.ok(error instanceof WorkerCapabilityError);
      assert.equal(error.code, WORKER_CAPABILITY_MISSING);
      assert.match(error.message, /protocol|capabilit/i);
      return true;
    },
  );
});

test('test_old_worker_with_new_js_fails_closed', { skip: !pythonAvailable() }, async (t) => {
  const { root, stateRoot } = capScratch();
  const requestLog = path.join(stateRoot, 'requests.jsonl');
  const worker = capStubWorker('old_worker', root, stateRoot, { STUB_REQUEST_LOG: requestLog });
  t.after(() => {
    worker.stop();
    fs.rmSync(root, { recursive: true, force: true });
    fs.rmSync(stateRoot, { recursive: true, force: true });
  });
  await assert.rejects(
    () => worker.evaluate(capabilityEvent('stop-now')),
    (error) => {
      assert.ok(error instanceof WorkerCapabilityError);
      assert.equal(error.code, WORKER_CAPABILITY_MISSING);
      return true;
    },
  );
  const sent = fs
    .readFileSync(requestLog, 'utf8')
    .trim()
    .split('\n')
    .map((line) => JSON.parse(line))
    .find((request) => request.type === 'evaluate');
  assert.ok(sent, 'new JS must have sent an evaluate request');
  assert.deepEqual(sent.supported_envelope_versions, [1, 2]);
  assert.deepEqual(sent.required_capabilities, ['turn_stop']);
});

test('test_malformed_banner_fails_explicitly', { skip: !pythonAvailable() }, async (t) => {
  const { root, stateRoot } = capScratch();
  const worker = capStubWorker('malformed_banner', root, stateRoot);
  t.after(() => {
    worker.stop();
    fs.rmSync(root, { recursive: true, force: true });
    fs.rmSync(stateRoot, { recursive: true, force: true });
  });
  await assert.rejects(
    () => worker.evaluate(capabilityEvent('ordinary')),
    (error) => {
      assert.ok(error instanceof WorkerCapabilityError);
  assert.equal(error.code, WORKER_CAPABILITY_MALFORMED);
  assert.match(error.message, /malformed|protocol/i);
  return true;
    },
  );
});

test('worker_start_rejection_is_cleared_and_repaired_retry_spawns', { skip: !pythonAvailable() }, async (t) => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-retry-'));
  const env = { ...process.env, PYTHONPATH: SRC };
  for (const key of Object.keys(env)) {
    if (key.startsWith('PACT_')) delete env[key];
  }
  const worker = new HarnessWorker({
    python: 'python3',
    pluginRoot: PLUGIN,
    stateRoot,
    env,
    timeoutMs: 60000,
    // Shared temp root is refused synchronously inside the async start attempt.
    socketPath: path.join(os.tmpdir(), 'pact-dsh-shared-retry-' + process.pid + '.sock'),
  });
  t.after(() => {
    worker.stop();
    fs.rmSync(stateRoot, { recursive: true, force: true });
  });
  const failed = worker.start();
  await assert.rejects(failed, /refusing a shared or root worker socket directory/);
  await Promise.resolve();
  assert.equal(worker.starting, null, 'the rejected attempt is not cached forever');
  assert.equal(worker.child, null);
  assert.equal(worker.generation, 1, 'the failed attempt consumed one generation');
  worker.optionsSocketPath = path.join(stateRoot, 'worker.sock');
  const retry = worker.start();
  assert.notEqual(retry, failed, 'a repaired client gets a fresh attempt');
  assert.equal(await retry, worker);
  assert.equal(worker.generation, 2);
  assert.ok(worker.child && worker.child.exitCode === null && worker.child.signalCode === null, 'the repaired retry spawned a live worker');
  assert.equal(worker.socketPath, path.join(stateRoot, 'worker.sock'));
  const pong = await requestOverSocket(worker.socketPath, { type: 'ping' }, 5000);
  assert.equal(pong.status, 'ok');
});

function shortTempDir(prefix) {
  const candidates = process.platform === 'darwin' ? ['/private/tmp', '/tmp'] : ['/tmp', '/private/tmp'];
  for (const base of candidates) {
    try {
      fs.accessSync(base, fs.constants.W_OK | fs.constants.X_OK);
      if (fs.statSync(base).isDirectory()) return fs.mkdtempSync(path.join(base, prefix));
    } catch { /* try the next short root */ }
  }
  return fs.mkdtempSync(path.join(os.tmpdir(), prefix));
}

function cleanWorkerEnv() {
  const env = { ...process.env, PYTHONPATH: SRC };
  for (const key of Object.keys(env)) {
    if (key.startsWith('PACT_')) delete env[key];
  }
  return env;
}

function collectProcessErrors(t) {
  const errors = [];
  const onUnhandled = (reason) => { errors.push({ type: 'unhandledRejection', detail: String(reason?.stack ?? reason) }); };
  const onUncaught = (error) => { errors.push({ type: 'uncaughtException', detail: String(error?.stack ?? error) }); };
  process.on('unhandledRejection', onUnhandled);
  process.on('uncaughtException', onUncaught);
  t.after(() => {
    process.off('unhandledRejection', onUnhandled);
    process.off('uncaughtException', onUncaught);
  });
  return errors;
}

function writeExecutableScript(root, name, content) {
  const script = path.join(root, name);
  fs.writeFileSync(script, content, { mode: 0o700 });
  fs.chmodSync(script, 0o700);
  return script;
}

async function flushProcessEvents() {
  await new Promise((resolve) => setImmediate(resolve));
  await new Promise((resolve) => setTimeout(resolve, 35));
}

test('worker_spawn_error_rejects_cleanly_without_unhandled_and_retry_recovers', { skip: !pythonAvailable() }, async (t) => {
  const root = shortTempDir('pact-dsh-spawn-');
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const processErrors = collectProcessErrors(t);
  const nonExecutable = path.join(root, 'not-executable-python');
  fs.writeFileSync(nonExecutable, '#!/bin/sh\nexit 0\n', { mode: 0o600 });
  fs.chmodSync(nonExecutable, 0o600);
  const cases = [
    ['missing executable', path.join(root, 'missing-python'), 'ENOENT'],
    ['existing non-executable file', nonExecutable, 'EACCES'],
  ];
  for (const [label, badPython, expectedCode] of cases) {
    const stateRoot = fs.mkdtempSync(path.join(root, 's-'));
    const worker = new HarnessWorker({
      python: badPython, pluginRoot: PLUGIN, stateRoot, env: cleanWorkerEnv(),
      timeoutMs: 5000, startTimeoutMs: 10000,
    });
    t.after(() => worker.stop());
    const started = Date.now();
    const first = worker.start();
    const second = worker.start();
    assert.strictEqual(first, second, label + ': concurrent callers share the failing attempt');
    const settled = await Promise.allSettled([first, second]);
    assert.equal(settled[0].status, 'rejected', label + ': start rejects');
    assert.equal(settled[1].reason, settled[0].reason, label + ': both callers see the same stable failure');
    const failure = settled[0].reason;
    assert.ok(failure instanceof WorkerSpawnError, label + ': stable WorkerSpawnError, got ' + (failure?.stack ?? failure));
    assert.equal(failure.code, expectedCode, label + ': preserves the OS spawn error code');
    assert.equal(failure.cause?.code, expectedCode, label + ': retains the original spawn error as cause');
    assert.match(failure.message, /failed to spawn/i);
    assert.equal(failure.staleTree, undefined, label + ': a spawn failure is not a stale-tree retry error');
    assert.ok(Date.now() - started < 5000, label + ': rejects on error instead of waiting for the start timeout');
    await flushProcessEvents();
    assert.equal(worker.starting, null, label + ': rejected attempt is not cached');
    assert.equal(worker.child, null, label + ': no failed child remains attached');
    assert.equal(worker.stopping, false);
    assert.equal(worker.generation, 1);
    assert.deepEqual(processErrors, [], label + ': the unhandled error event never reaches the process');
    // Correcting the configured executable retries on the same client.
    worker.python = 'python3';
    const retry = await worker.start();
    assert.equal(retry, worker, label + ': repaired retry starts');
    assert.equal(worker.generation, 2);
    assert.equal(worker.respawns, 0);
    assert.ok(worker.child && worker.child.exitCode === null && worker.child.signalCode === null);
    const pong = await requestOverSocket(worker.socketPath, { type: 'ping' }, 5000);
    assert.equal(pong.status, 'ok');
    worker.stop();
  }
  await flushProcessEvents();
  assert.deepEqual(processErrors, [], 'no unhandled rejection or uncaught process error');
});

test('worker_evaluate_spawn_failure_is_typed_non_retryable_and_recovers_after_repair', { skip: !pythonAvailable() }, async (t) => {
  const root = shortTempDir('pact-dsh-eval-spawn-');
  const stateRoot = fs.mkdtempSync(path.join(root, 's-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const processErrors = collectProcessErrors(t);
  const worker = new HarnessWorker({
    python: path.join(root, 'missing-python-for-evaluate'), pluginRoot: PLUGIN, stateRoot,
    env: cleanWorkerEnv(), timeoutMs: 5000, startTimeoutMs: 10000,
  });
  t.after(() => worker.stop());
  const event = {
    v: 1, id: 'evt_spawn_1', kind: 'tool.pre', at: new Date().toISOString(), adapter: 'dsh',
    session: { id: 'sess-spawn-repair', cwd: REPO_ROOT, project_dir: REPO_ROOT },
    actor: { role: 'lead', name: 'lead', type: 'pact-orchestrator' },
    tool: { canonical: 'Edit', native: 'edit', input: { file_path: path.join(REPO_ROOT, 'README.md') } },
  };
  const started = Date.now();
  let failure;
  try {
    await worker.evaluate(event);
  } catch (error) {
    failure = error;
  }
  assert.ok(failure instanceof WorkerSpawnError, 'evaluate surfaces a stable spawn failure: ' + (failure?.stack ?? failure));
  assert.equal(failure.code, 'ENOENT');
  assert.equal(failure.cause?.code, 'ENOENT');
  assert.ok(Date.now() - started < 5000, 'a spawn error fails immediately, not after retry backoff or request timeout');
  assert.equal(worker.generation, 1);
  assert.equal(worker.respawns, 0, 'a missing executable is not retried as a stale worker tree');
  assert.equal(worker.starting, null);
  assert.equal(worker.child, null);
  assert.equal(worker.stopping, false);
  await flushProcessEvents();
  assert.deepEqual(processErrors, []);
  worker.python = 'python3';
  const envelope = await worker.evaluate(event);
  assert.equal(envelope.v, 1);
  assert.ok(Array.isArray(envelope.directives));
  assert.equal(worker.generation, 2, 'the repaired evaluation starts one new worker');
  assert.equal(worker.respawns, 0);
  assert.ok(worker.child && worker.child.exitCode === null);
  await flushProcessEvents();
  assert.deepEqual(processErrors, [], 'no unhandled rejection escaped either attempt');
});

test('worker_start_exit_race_rejects_quickly_clears_state_and_retry_recovers', { skip: !pythonAvailable() }, async (t) => {
  const root = shortTempDir('pact-dsh-exit-');
  const stateRoot = fs.mkdtempSync(path.join(root, 's-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const processErrors = collectProcessErrors(t);
  const exitsEarly = writeExecutableScript(root, 'exits-early', '#!/bin/sh\necho "boom exit marker" >&2\nexit 7\n');
  const worker = new HarnessWorker({
    python: exitsEarly, pluginRoot: PLUGIN, stateRoot, env: cleanWorkerEnv(),
    timeoutMs: 5000, startTimeoutMs: 10000,
  });
  t.after(() => worker.stop());
  const started = Date.now();
  let failure;
  try {
    await worker.start();
  } catch (error) {
    failure = error;
  }
  assert.ok(failure, 'a child exiting before handshake rejects start');
  assert.equal(failure.staleTree, true, 'startup exit remains a retryable stale-tree condition');
  assert.match(failure.message, /worker exited during startup/);
  assert.match(failure.message, /boom exit marker/);
  assert.ok(Date.now() - started < 5000, 'exit is observed without waiting for the configured start timeout');
  await flushProcessEvents();
  assert.equal(worker.starting, null);
  assert.equal(worker.child, null);
  assert.equal(worker.stopping, false);
  assert.equal(worker.generation, 1);
  assert.deepEqual(processErrors, [], 'exit during startup produces no unhandled rejection');
  worker.python = 'python3';
  assert.equal(await worker.start(), worker);
  assert.equal(worker.generation, 2);
  assert.equal(worker.respawns, 0);
  assert.ok(worker.child && worker.child.exitCode === null);
  const pong = await requestOverSocket(worker.socketPath, { type: 'ping' }, 5000);
  assert.equal(pong.status, 'ok');
  await flushProcessEvents();
  assert.deepEqual(processErrors, []);
});

test('worker_start_timeout_race_is_bounded_clears_state_and_retry_recovers', { skip: !pythonAvailable() }, async (t) => {
  const root = shortTempDir('pact-dsh-timeout-');
  const stateRoot = fs.mkdtempSync(path.join(root, 's-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const processErrors = collectProcessErrors(t);
  const hangs = writeExecutableScript(root, 'hangs-without-socket', '#!/bin/sh\nexec sleep 30\n');
  const worker = new HarnessWorker({
    python: hangs, pluginRoot: PLUGIN, stateRoot, env: cleanWorkerEnv(),
    timeoutMs: 5000, startTimeoutMs: 180,
  });
  t.after(() => worker.stop());
  const started = Date.now();
  let failure;
  try {
    await worker.start();
  } catch (error) {
    failure = error;
  }
  const elapsed = Date.now() - started;
  assert.ok(failure, 'a child that never opens the socket rejects at the deadline');
  assert.match(failure.message, /did not accept a connection in time/);
  assert.notEqual(failure.staleTree, true, 'a timeout stays distinct from the stale-tree retry class');
  assert.ok(elapsed < 3000, 'the timeout rejection is bounded and the hung child was stopped, elapsed=' + elapsed);
  await flushProcessEvents();
  assert.equal(worker.starting, null, 'the timed-out attempt is cleared');
  assert.equal(worker.child, null, 'the stopped child is detached');
  assert.equal(worker.stopping, false);
  assert.equal(worker.generation, 1);
  assert.deepEqual(processErrors, [], 'the startup timeout race produces no unhandled rejection');
  worker.python = 'python3';
  worker.startTimeoutMs = 10000;
  assert.equal(await worker.start(), worker, 'repairing the executable recovers on the next generation');
  assert.equal(worker.generation, 2);
  assert.equal(worker.respawns, 0);
  assert.ok(worker.child && worker.child.exitCode === null && worker.child.signalCode === null);
  const pong = await requestOverSocket(worker.socketPath, { type: 'ping' }, 5000);
  assert.equal(pong.status, 'ok');
  await flushProcessEvents();
  assert.deepEqual(processErrors, []);
});

test('warm_worker_keeps_error_listener_and_diagnoses_process_errors_without_poisoning', { skip: !pythonAvailable() }, async (t) => {
  const root = shortTempDir('pact-dsh-warm-error-');
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const processErrors = collectProcessErrors(t);
  const warnings = [];
  const worker = new HarnessWorker({
    python: 'python3', pluginRoot: PLUGIN, stateRoot: root, env: cleanWorkerEnv(),
    timeoutMs: 5000, logger: { warn(message) { warnings.push(String(message)); }, info() {}, error() {} },
  });
  t.after(() => worker.stop());
  assert.equal(await worker.start(), worker);
  const generation = worker.generation;
  const child = worker.child;
  assert.ok(child && child.exitCode === null);
  child.emit('error', new Error('synthetic runtime error'));
  await flushProcessEvents();
  assert.ok(warnings.some((line) => line === 'pact-dsh: worker process error: synthetic runtime error'), warnings.join(' | '));
  assert.equal(worker.child, child, 'a concurrent process error does not discard the warm child');
  assert.equal(worker.generation, generation);
  const pong = await requestOverSocket(worker.socketPath, { type: 'ping' }, 5000);
  assert.equal(pong.status, 'ok', 'the worker still serves after the diagnosed process error');
  child.emit('error', new Error('second synthetic runtime error'));
  await flushProcessEvents();
  assert.equal(warnings.filter((line) => line === 'pact-dsh: worker process error: second synthetic runtime error').length, 1);
  assert.deepEqual(processErrors, [], 'the permanent error listener prevents uncaught process errors');
});

test('worker_start_concurrent_callers_share_and_success_is_cached', { skip: !pythonAvailable() }, async (t) => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-cache-'));
  const env = { ...process.env, PYTHONPATH: SRC };
  for (const key of Object.keys(env)) {
    if (key.startsWith('PACT_')) delete env[key];
  }
  const worker = new HarnessWorker({ python: 'python3', pluginRoot: PLUGIN, stateRoot, env, timeoutMs: 60000 });
  t.after(() => {
    worker.stop();
    fs.rmSync(stateRoot, { recursive: true, force: true });
  });
  const first = worker.start();
  const second = worker.start();
  assert.strictEqual(first, second, 'concurrent callers share the in-flight start promise');
  assert.equal(await first, worker);
  const generation = worker.generation;
  const childPid = worker.child.pid;
  assert.ok(Number.isInteger(childPid) && childPid > 0);
  const third = worker.start();
  assert.strictEqual(third, first, 'a successful start remains cached for later callers');
  assert.equal(await third, worker);
  assert.equal(worker.generation, generation, 'no second spawn');
  assert.equal(worker.child.pid, childPid, 'the same child serves the cached start');
  const pong = await requestOverSocket(worker.socketPath, { type: 'ping' }, 5000);
  assert.equal(pong.status, 'ok');
});
