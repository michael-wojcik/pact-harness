// Private worker socket/state guarantees exercised through real JS->Python children (A21 / F-10).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { once } from 'node:events';
import fs from 'node:fs';
import path from 'node:path';

import { HarnessWorker, preparePrivateSocketPath } from '../lib/worker.js';

const REPO_ROOT = path.resolve(import.meta.dirname, '..', '..', '..');
const SRC = path.join(REPO_ROOT, 'python', 'src');

function pythonAvailable() {
  const probe = spawnSync('python3', ['-c', 'import pact_harness'], {
    env: { ...process.env, PYTHONPATH: SRC },
    stdio: 'ignore',
  });
  return probe.status === 0;
}

const HOOK = [
  'import os',
  'from shared.version import MARKER',
  'root = os.environ.get("CLAUDE_CONFIG_DIR", ".")',
  'os.makedirs(root, exist_ok=True)',
  'with open(os.path.join(root, "marker.txt"), "a", encoding="utf-8") as handle:',
  '    handle.write(MARKER + "\\n")',
  'print("{}")',
].join('\n');

function writeTree(root) {
  const hooks = path.join(root, 'hooks');
  fs.mkdirSync(path.join(hooks, 'shared'), { recursive: true });
  fs.writeFileSync(path.join(hooks, 'hooks.json'), JSON.stringify({
    hooks: {
      PreToolUse: [{ hooks: [{ type: 'command', command: 'python3 "${CLAUDE_PLUGIN_ROOT}/hooks/marker_gate.py"', timeout: 30 }] }],
    },
  }));
  fs.writeFileSync(path.join(hooks, 'shared', '__init__.py'), '');
  fs.writeFileSync(path.join(hooks, 'shared', 'version.py'), 'MARKER = "A"\n');
  fs.writeFileSync(path.join(hooks, 'marker_gate.py'), HOOK);
}

function mode(target) {
  return fs.lstatSync(target).mode & 0o777;
}

function identityPath(worker) {
  return worker.socketPath + '.identity.json';
}

function makeWorker(stateRoot, pluginRoot, extra = {}) {
  return new HarnessWorker({
    python: 'python3',
    pluginRoot,
    stateRoot,
    env: { ...process.env, PYTHONPATH: SRC },
    timeoutMs: 60000,
    startTimeoutMs: 20000,
    ...extra,
  });
}

async function waitForExit(child, timeoutMs = 8000) {
  if (!child || child.exitCode !== null || child.signalCode !== null) return;
  let timer;
  try {
    await Promise.race([
      once(child, 'exit'),
      new Promise((_, reject) => { timer = setTimeout(() => reject(new Error('worker child did not exit')), timeoutMs); }),
    ]);
  } finally {
    clearTimeout(timer);
  }
}

function assertWorkerPrivate(worker, stateRoot, pid) {
  assert.equal(mode(stateRoot), 0o700, 'adapter state root must be private');
  const parent = path.dirname(worker.socketPath);
  assert.equal(mode(parent), 0o700, 'socket parent must be 0700');
  const socket = fs.lstatSync(worker.socketPath);
  assert.equal(socket.isSocket(), true);
  assert.equal(socket.mode & 0o777, 0o600, 'socket must be 0600');
  const record = identityPath(worker);
  assert.equal(mode(record), 0o600, 'identity record must be 0600');
  const payload = JSON.parse(fs.readFileSync(record, 'utf8'));
  assert.equal(payload.pid, pid);
  assert.equal(payload.socket, worker.socketPath);
  assert.deepEqual(fs.readdirSync(parent).filter((name) => name.includes('.tmp-')), []);
}

function scratch(t) {
  const base = fs.mkdtempSync(path.join('/tmp', 'pwp-'));
  t.after(() => fs.rmSync(base, { recursive: true, force: true }));
  return base;
}

test('js_harness_worker_socket_parent_0700', { skip: !pythonAvailable() }, async (t) => {
  const base = scratch(t);
  const treeRoot = path.join(base, 'tree');
  writeTree(treeRoot);
  for (const mask of [0o022, 0o000]) {
    const stateRoot = path.join(base, `state-${mask.toString(8)}`);
    const worker = makeWorker(stateRoot, treeRoot);
    let child;
    const previous = process.umask(mask);
    try {
      await worker.start();
      child = worker.child;
    } finally {
      process.umask(previous);
    }
    try {
      assert.ok(child && child.pid > 0);
      assert.equal(worker.child, child);
      assertWorkerPrivate(worker, stateRoot, child.pid);
    } finally {
      worker.stop();
      await waitForExit(child);
    }
    assert.equal(fs.existsSync(worker.socketPath), false, 'socket cleaned up');
    assert.equal(fs.existsSync(identityPath(worker)), false, 'identity record cleaned up');
  }
});

test('js_harness_broad_parent_and_identity_repaired', { skip: !pythonAvailable() }, async (t) => {
  const base = scratch(t);
  const treeRoot = path.join(base, 'tree');
  writeTree(treeRoot);
  const stateRoot = path.join(base, 'state');
  const worker = makeWorker(stateRoot, treeRoot);
  const parent = path.dirname(worker.socketPath);
  fs.mkdirSync(parent, { recursive: true });
  fs.chmodSync(stateRoot, 0o700);
  fs.chmodSync(parent, 0o777);
  const record = identityPath(worker);
  fs.writeFileSync(record, '{"old":true}\n');
  fs.chmodSync(record, 0o644);
  const oldInode = fs.lstatSync(record).ino;
  let child;
  try {
    await worker.start();
    child = worker.child;
    assert.equal(mode(parent), 0o700, 'existing broad socket parent repaired');
    assert.equal(mode(record), 0o600, 'existing broad identity record replaced 0600');
    assert.notEqual(fs.lstatSync(record).ino, oldInode);
    const payload = JSON.parse(fs.readFileSync(record, 'utf8'));
    assert.equal(payload.pid, child.pid);
    assert.equal(payload.old, undefined);
    assertWorkerPrivate(worker, stateRoot, child.pid);
  } finally {
    worker.stop();
    await waitForExit(child);
  }
  assert.equal(fs.existsSync(worker.socketPath), false);
  assert.equal(fs.existsSync(record), false);
});

test('js_harness_symlink_or_non_dir_parent_rejected', { skip: !pythonAvailable() }, async (t) => {
  const base = scratch(t);
  const treeRoot = path.join(base, 'tree');
  writeTree(treeRoot);

  const state = path.join(base, 'state-symlink');
  fs.mkdirSync(state, { mode: 0o700 });
  const victim = path.join(base, 'victim');
  fs.mkdirSync(victim, { mode: 0o755 });
  fs.symlinkSync(victim, path.join(state, 'pact-harness'), 'dir');
  assert.throws(
    () => preparePrivateSocketPath(path.join(state, 'pact-harness', 'worker.sock'), state),
    (error) => error.code === 'MIRROR_SYMLINKED_COMPONENT',
  );
  const linkedWorker = makeWorker(state, treeRoot);
  try {
    await assert.rejects(linkedWorker.start(), (error) => error.code === 'MIRROR_SYMLINKED_COMPONENT');
    assert.equal(linkedWorker.child, null, 'no child is spawned for a symlinked parent');
    assert.deepEqual(fs.readdirSync(victim), []);
    assert.equal(mode(victim), 0o755);
  } finally {
    linkedWorker.stop();
  }

  const stateFile = path.join(base, 'state-file');
  fs.mkdirSync(stateFile, { mode: 0o700 });
  const parentFile = path.join(stateFile, 'pact-harness');
  fs.writeFileSync(parentFile, 'not a directory', { mode: 0o600 });
  fs.chmodSync(parentFile, 0o600);
  assert.throws(
    () => preparePrivateSocketPath(path.join(parentFile, 'worker.sock'), stateFile),
    (error) => error.code === 'STATE_PATH_UNSAFE',
  );
  const fileWorker = makeWorker(stateFile, treeRoot);
  try {
    await assert.rejects(fileWorker.start(), (error) => error.code === 'STATE_PATH_UNSAFE');
    assert.equal(fileWorker.child, null, 'no child is spawned for a non-directory parent');
    assert.equal(fs.readFileSync(parentFile, 'utf8'), 'not a directory');
    assert.equal(mode(parentFile), 0o600);
  } finally {
    fileWorker.stop();
  }
});

test('js_harness_concurrent_starts_preserve_modes', { skip: !pythonAvailable() }, async (t) => {
  const base = scratch(t);
  const treeRoot = path.join(base, 'tree');
  writeTree(treeRoot);
  const stateRoot = path.join(base, 'shared-state');
  const workers = Array.from({ length: 4 }, () => makeWorker(stateRoot, treeRoot));
  t.after(() => { for (const worker of workers) worker.stop(); });
  const previous = process.umask(0o000);
  try {
    await Promise.all(workers.map((worker) => worker.start()));
  } finally {
    process.umask(previous);
  }
  const children = workers.map((worker) => worker.child);
  try {
    assert.equal(new Set(workers.map((worker) => worker.socketPath)).size, 4);
    assert.equal(new Set(children.map((child) => child.pid)).size, 4);
    for (const worker of workers) {
      assert.ok(worker.child && worker.child.pid > 0);
      assertWorkerPrivate(worker, stateRoot, worker.child.pid);
    }
    const parent = path.dirname(workers[0].socketPath);
    assert.equal(mode(parent), 0o700);
    assert.equal(fs.readdirSync(parent).length, workers.length * 2, 'only sockets and records exist, no temp leaks');
    assert.equal(
      new Set(workers.map((worker) => JSON.parse(fs.readFileSync(identityPath(worker), 'utf8')).pid)).size,
      4,
    );
  } finally {
    for (const worker of workers) worker.stop();
    await Promise.all(children.map((child) => waitForExit(child)));
  }
  for (const worker of workers) {
    assert.equal(fs.existsSync(worker.socketPath), false);
    assert.equal(fs.existsSync(identityPath(worker)), false);
  }
  assert.equal(mode(path.dirname(workers[0].socketPath)), 0o700);
});
