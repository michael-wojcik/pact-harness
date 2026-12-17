import assert from 'node:assert/strict';
import { execSync, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';

import {
  HarnessWorker,
  WORKER_SOCKET_PATH_TOO_LONG,
  WorkerSocketPathError,
  preparePrivateSocketPath,
  retryStale,
  socketPathFor,
  staleTreeError,
} from '../lib/worker.js';

const REPO_ROOT = path.resolve(import.meta.dirname, '..', '..', '..');
const SRC = path.join(REPO_ROOT, 'python', 'src');
const PLUGIN = path.join(REPO_ROOT, 'vendor', 'pact-plugin', 'pact-plugin');

// Independent OS contract for the usable AF_UNIX sun_path bytes on supported
// platforms. The kernel arrays include a terminating NUL (Darwin 104 total =>
// 103 usable; Linux 108 total => 107 usable). These values are deliberately not
// read from worker.js or from its errors; a real bind probe cross-checks them.
const INDEPENDENT_AF_UNIX_MAX_PATH_BYTES = Object.freeze({ darwin: 103, linux: 107 });

function independentAfUnixMaxPathBytes() {
  const expected = Object.hasOwn(INDEPENDENT_AF_UNIX_MAX_PATH_BYTES, process.platform)
    ? INDEPENDENT_AF_UNIX_MAX_PATH_BYTES[process.platform]
    : undefined;
  assert.ok(
    Number.isInteger(expected) && expected > 0,
    `no independent AF_UNIX boundary expectation for platform ${process.platform}`,
  );
  return expected;
}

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

function shortTempDir(t) {
  let base = '/tmp';
  try {
    if (fs.existsSync(base)) base = fs.realpathSync(base);
    else base = fs.realpathSync(os.tmpdir());
  } catch {
    base = os.tmpdir();
  }
  const dir = fs.mkdtempSync(path.join(base, 'pact-n01-'));
  fs.chmodSync(dir, 0o700);
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  return dir;
}

function pathBytes(value) {
  return Buffer.byteLength(value, 'utf8');
}

function assertTypedSocketPathError(error, expectedPath, expectedMaxPathBytes = independentAfUnixMaxPathBytes()) {
  assert.ok(error instanceof WorkerSocketPathError, 'expected WorkerSocketPathError');
  assert.equal(error.name, 'WorkerSocketPathError');
  assert.equal(error.code, WORKER_SOCKET_PATH_TOO_LONG);
  assert.equal(error.staleTree, undefined, 'socket-length refusal is not retryable');
  assert.equal(error.path, expectedPath);
  assert.equal(error.actualBytes, pathBytes(expectedPath));
  assert.equal(error.maxPathBytes, error.limitBytes - 1);
  assert.equal(error.maxPathBytes, expectedMaxPathBytes, 'production maximum must match the independent OS boundary');
  assert.equal(error.limitBytes, expectedMaxPathBytes + 1, 'production sun_path size includes the terminating NUL');
  assert.ok(error.actualBytes > error.maxPathBytes);
  assert.ok(Number.isInteger(error.limitBytes) && error.limitBytes > 1);
  assert.match(error.message, /worker socket path/);
  assert.match(error.message, /AF_UNIX sun_path limit/);
  assert.match(error.message, /terminating NUL/);
  assert.match(error.message, new RegExp(String(error.actualBytes)));
  assert.match(error.message, new RegExp(String(error.maxPathBytes)));
}

function pythonBindProbeAvailable() {
  const probe = spawnSync('python3', ['-c', 'import socket; assert hasattr(socket, "AF_UNIX")'], {
    stdio: 'ignore',
  });
  return probe.status === 0;
}

function probeRealAfUnixBindBoundary(t, expectedMaxPathBytes) {
  const scratch = shortTempDir(t);
  const candidates = [
    expectedMaxPathBytes - 1,
    expectedMaxPathBytes,
    expectedMaxPathBytes + 1,
    expectedMaxPathBytes + 2,
  ];
  const script = [
    'import json, os, socket, sys',
    'root = sys.argv[1]',
    'candidates = json.loads(sys.argv[2])',
    'results = {}',
    'for length in candidates:',
    '    padding = length - len(root) - 1',
    '    if padding <= 0:',
    '        raise SystemExit("scratch root too long for requested boundary")',
    '    socket_path = os.path.join(root, "s" * padding)',
    '    if len(socket_path.encode("utf-8")) != length:',
    '        raise SystemExit("unexpected probe path byte length")',
    '    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)',
    '    try:',
    '        sock.bind(socket_path)',
    '        results[str(length)] = {"ok": True}',
    '    except OSError as exc:',
    '        results[str(length)] = {"ok": False, "error": str(exc)}',
    '    finally:',
    '        sock.close()',
    '        try:',
    '            os.unlink(socket_path)',
    '        except FileNotFoundError:',
    '            pass',
    'print(json.dumps(results, sort_keys=True))',
  ].join('\n');
  const result = spawnSync('python3', ['-I', '-c', script, scratch, JSON.stringify(candidates)], {
    encoding: 'utf8',
    env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1' },
  });
  assert.equal(result.error, undefined, `could not run independent AF_UNIX bind probe: ${result.error}`);
  assert.equal(result.status, 0, `independent AF_UNIX bind probe failed: ${result.stderr}`);
  return JSON.parse(result.stdout);
}

test('overlong derived and configured sockets are refused before filesystem changes', (t) => {
  const scratch = shortTempDir(t);
  const maxPathBytes = independentAfUnixMaxPathBytes();
  const initialStateBytes = pathBytes(path.join(scratch, 'state'));
  const longStateRoot = path.join(scratch, `state-${'s'.repeat(maxPathBytes)}`);
  assert.ok(pathBytes(longStateRoot) > initialStateBytes && maxPathBytes >= 103);
  const derived = socketPathFor(longStateRoot, 4242);
  assert.ok(pathBytes(derived) > maxPathBytes);
  assert.deepEqual(fs.readdirSync(scratch), []);

  assert.throws(
    () => preparePrivateSocketPath(derived, longStateRoot),
    (error) => {
      assertTypedSocketPathError(error, path.resolve(derived));
      return true;
    },
  );
  assert.equal(fs.existsSync(longStateRoot), false, 'a refused socket path must not create state directories');
  assert.deepEqual(fs.readdirSync(scratch), []);

  const modeBefore = fs.statSync(scratch).mode & 0o777;
  const configured = path.join(scratch, `${'c'.repeat(maxPathBytes)}.sock`);
  assert.ok(pathBytes(configured) > maxPathBytes);
  assert.throws(
    () => preparePrivateSocketPath(configured, undefined, { configured: true }),
    (error) => {
      assertTypedSocketPathError(error, path.resolve(configured));
      return true;
    },
  );
  assert.equal(fs.statSync(scratch).mode & 0o777, modeBefore);
  assert.deepEqual(fs.readdirSync(scratch), []);

  const missingParent = path.join(scratch, `p-${'p'.repeat(maxPathBytes)}`);
  const customSocket = path.join(missingParent, 'worker.sock');
  assert.throws(
    () => preparePrivateSocketPath(customSocket, undefined, { configured: true }),
    (error) => {
      assertTypedSocketPathError(error, path.resolve(customSocket));
      return true;
    },
  );
  assert.equal(fs.existsSync(missingParent), false, 'a refused configured parent must not be created or chmodded');
  assert.deepEqual(fs.readdirSync(scratch), []);
});

test('socket path limit counts UTF-8 bytes including the NUL terminator', (t) => {
  const scratch = shortTempDir(t);
  const maxPathBytes = independentAfUnixMaxPathBytes();
  const prefix = scratch + path.sep;
  const prefixBytes = pathBytes(prefix);
  assert.ok(prefixBytes < maxPathBytes - 1);

  const exactName = 's'.repeat(maxPathBytes - prefixBytes);
  const exactSocket = path.join(scratch, exactName);
  assert.equal(pathBytes(exactSocket), maxPathBytes);
  assert.equal(preparePrivateSocketPath(exactSocket, undefined, { configured: true }), exactSocket);
  assert.deepEqual(fs.readdirSync(scratch), []);

  const needed = maxPathBytes - prefixBytes;
  const multibyteExactName = `${'é'.repeat(Math.floor(needed / 2))}${needed % 2 === 1 ? 's' : ''}`;
  const multibyteExact = path.join(scratch, multibyteExactName);
  assert.equal(pathBytes(multibyteExact), maxPathBytes);
  assert.ok(multibyteExact.length < maxPathBytes, 'UTF-16 code units undercount this path');
  assert.equal(preparePrivateSocketPath(multibyteExact, undefined, { configured: true }), multibyteExact);
  assert.deepEqual(fs.readdirSync(scratch), []);

  const overNeeded = maxPathBytes + 1 - prefixBytes;
  const multibyteOverName = `${'é'.repeat(Math.floor(overNeeded / 2))}${overNeeded % 2 === 1 ? 's' : ''}`;
  const multibyteOver = path.join(scratch, multibyteOverName);
  assert.equal(pathBytes(multibyteOver), maxPathBytes + 1);
  assert.ok(multibyteOver.length <= maxPathBytes, 'string length alone would have admitted this UTF-8 path');
  assert.throws(
    () => preparePrivateSocketPath(multibyteOver, undefined, { configured: true }),
    (error) => {
      assertTypedSocketPathError(error, path.resolve(multibyteOver));
      assert.equal(error.actualBytes, maxPathBytes + 1);
      return true;
    },
  );
  assert.deepEqual(fs.readdirSync(scratch), []);
});

test('HarnessWorker reports an overlong stateRoot once as a typed non-retryable failure', async (t) => {
  const scratch = shortTempDir(t);
  const maxPathBytes = independentAfUnixMaxPathBytes();
  const longStateRoot = path.join(scratch, `long-${'r'.repeat(maxPathBytes)}`);
  const worker = new HarnessWorker({
    python: process.execPath,
    stateRoot: longStateRoot,
    env: { ...process.env },
    startTimeoutMs: 5000,
    timeoutMs: 5000,
  });
  t.after(() => worker.stop());

  let failure;
  try {
    await worker.evaluate({
      v: 1,
      id: 'evt_n01_socket_path',
      kind: 'tool.pre',
      at: new Date().toISOString(),
      adapter: 'dsh',
      session: { id: 'sess-n01', cwd: REPO_ROOT, project_dir: REPO_ROOT },
      actor: { role: 'lead', name: 'lead', type: 'pact-orchestrator' },
      tool: { canonical: 'Read', native: 'read', input: { file_path: path.join(REPO_ROOT, 'README.md') } },
    });
  } catch (error) {
    failure = error;
  }
  assert.ok(failure, 'the overlong stateRoot must be refused');
  assertTypedSocketPathError(failure, path.resolve(worker.socketPath));
  assert.match(failure.message, /^worker failed to start: pact-dsh: worker socket path requires /);
  assert.ok(failure.cause instanceof WorkerSocketPathError);
  assert.equal(failure.cause.code, WORKER_SOCKET_PATH_TOO_LONG);
  assert.equal(failure.cause.staleTree, undefined);
  assert.equal(worker.generation, 1, 'the refusal must happen before a retry generation is started');
  assert.equal(worker.respawns, 0, 'a socket-length refusal must never respawn');
  assert.equal(worker.child, null, 'no Python child was spawned');
  assert.equal(worker.starting, null);
  assert.equal(fs.existsSync(longStateRoot), false);
  assert.deepEqual(fs.readdirSync(scratch), []);
});

test('independent real AF_UNIX bind probe confirms the platform boundary', { skip: !pythonBindProbeAvailable() }, (t) => {
  const maxPathBytes = independentAfUnixMaxPathBytes();
  assert.equal(maxPathBytes, process.platform === 'darwin' ? 103 : 107);
  const observed = probeRealAfUnixBindBoundary(t, maxPathBytes);
  for (const acceptedBytes of [maxPathBytes - 1, maxPathBytes]) {
    assert.deepEqual(
      observed[String(acceptedBytes)],
      { ok: true },
      `kernel AF_UNIX bind should accept a ${acceptedBytes}-byte path`,
    );
  }
  for (const rejectedBytes of [maxPathBytes + 1, maxPathBytes + 2]) {
    assert.equal(
      observed[String(rejectedBytes)]?.ok,
      false,
      `kernel AF_UNIX bind should reject a ${rejectedBytes}-byte path`,
    );
    assert.ok(
      typeof observed[String(rejectedBytes)]?.error === 'string' && observed[String(rejectedBytes)].error.length > 0,
      'kernel refusal should report an OS error',
    );
  }
});

test('retryStale keeps genuine stale-tree retries but never retries a socket path refusal', async () => {
  let staleAttempts = 0;
  let staleRetries = 0;
  const recovered = await retryStale(
    async (attempt) => {
      staleAttempts += 1;
      if (attempt < 2) throw staleTreeError('worker tree changed during startup');
      return 'recovered';
    },
    {
      onRetry: async () => {
        staleRetries += 1;
      },
    },
  );
  assert.equal(recovered, 'recovered');
  assert.equal(staleAttempts, 3);
  assert.equal(staleRetries, 2);

  const refusal = new WorkerSocketPathError('pact-dsh: worker socket path exceeds AF_UNIX limit', {
    path: '/overlong.sock',
    actualBytes: 200,
    limitBytes: 104,
    maxPathBytes: 103,
  });
  let refusalAttempts = 0;
  let refusalRetries = 0;
  await assert.rejects(
    retryStale(
      async () => {
        refusalAttempts += 1;
        throw refusal;
      },
      {
        onRetry: async () => {
          refusalRetries += 1;
        },
      },
    ),
    (error) => error === refusal,
  );
  assert.equal(refusalAttempts, 1);
  assert.equal(refusalRetries, 0);
});

test('a short state root still starts and evaluates through the real worker', { skip: !pythonAvailable() }, async (t) => {
  const stateRoot = shortTempDir(t);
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
    id: 'evt_n01_short_root_control',
    kind: 'tool.pre',
    at: new Date().toISOString(),
    adapter: 'dsh',
    session: { id: 'sess-n01-short', cwd: REPO_ROOT, project_dir: REPO_ROOT },
    actor: { role: 'lead', name: 'lead', type: 'pact-orchestrator' },
    tool: { canonical: 'Edit', native: 'edit', input: { file_path: path.join(REPO_ROOT, 'README.md') } },
  });
  assert.ok(pathBytes(worker.socketPath) <= independentAfUnixMaxPathBytes());
  assert.equal(envelope.v, 1);
  assert.equal(envelope.meta.adapter, 'dsh');
  assert.equal(envelope.meta.event, 'tool.pre');
  assert.ok(Array.isArray(envelope.directives));
  assert.equal(worker.generation, 1);
  assert.equal(worker.respawns, 0);
});
