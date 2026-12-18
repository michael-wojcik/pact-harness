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
