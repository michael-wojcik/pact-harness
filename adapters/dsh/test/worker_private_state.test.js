// Private worker socket/state guarantees exercised through real JS->Python children (A21 / F-10).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { once } from 'node:events';
import fs from 'node:fs';
import path from 'node:path';

import { HarnessWorker, preparePrivateSocketPath } from '../lib/worker.js';
import { StatePathError, STATE_PATH_UNSAFE } from '../lib/state_paths.js';
import { normalizeConfig, recordActivation } from '../index.js';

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

test('js_harness_worker_starts_after_bridge_activation_record', { skip: !pythonAvailable() }, async (t) => {
  // Regression: the bridge records activation before the first worker starts.
  // Its directory is the worker's socket parent, so writing that record first
  // must leave the leaf private rather than poisoning startup with mode 0755.
  const base = scratch(t);
  const treeRoot = path.join(base, 'tree');
  writeTree(treeRoot);
  const stateRoot = path.join(base, 'state');
  const previous = process.umask(0o022);
  let worker;
  let child;
  try {
    recordActivation(normalizeConfig({ stateRoot }), {});
    worker = makeWorker(stateRoot, treeRoot);
    await worker.start();
    child = worker.child;
  } finally {
    process.umask(previous);
  }
  try {
    assert.ok(child && child.pid > 0, 'worker started after activation was recorded');
    assertWorkerPrivate(worker, stateRoot, child.pid);
    assert.equal(
      mode(path.join(stateRoot, 'pact-harness', 'dsh-activation.json')),
      0o600,
      'activation record stays owner-only',
    );
  } finally {
    worker?.stop();
    await waitForExit(child);
  }
});

test('js_harness_broad_parent_refused_untouched_and_private_identity_record_replaced', { skip: !pythonAvailable() }, async (t) => {
  const base = scratch(t);
  const treeRoot = path.join(base, 'tree');
  writeTree(treeRoot);
  // Round-21: an existing broad physical pact-harness leaf is not repaired.
  const stateRoot = path.join(base, 'state');
  const refusedWorker = makeWorker(stateRoot, treeRoot);
  const refusedParent = path.dirname(refusedWorker.socketPath);
  fs.mkdirSync(refusedParent, { recursive: true });
  fs.chmodSync(stateRoot, 0o700);
  fs.chmodSync(refusedParent, 0o777);
  const refusedRecord = identityPath(refusedWorker);
  fs.writeFileSync(refusedRecord, '{"old":true}\n');
  fs.chmodSync(refusedRecord, 0o644);
  const beforeParent = fs.lstatSync(refusedParent);
  const beforeRecord = fs.lstatSync(refusedRecord);
  try {
    await assert.rejects(refusedWorker.start(), (error) => {
      assert.equal(error.code, STATE_PATH_UNSAFE);
      assert.equal(error.path, fs.realpathSync(refusedParent));
      assert.match(error.message, /existing directory is not private \(mode 0777, expected 0700\)/);
      assert.match(error.message, /refusing to chmod it/);
      return true;
    });
    assert.equal(refusedWorker.child, null, 'no child is spawned for a broad physical leaf');
    assert.equal(refusedWorker.generation, 1);
    const afterParent = fs.lstatSync(refusedParent);
    assert.equal(afterParent.mode & 0o777, 0o777, 'broad leaf was not chmodded');
    assert.equal(afterParent.ino, beforeParent.ino);
    assert.equal(afterParent.ctimeMs, beforeParent.ctimeMs, 'broad leaf was not touched');
    assert.equal(fs.lstatSync(refusedRecord).ino, beforeRecord.ino);
    assert.equal(mode(refusedRecord), 0o644);
    assert.equal(fs.readFileSync(refusedRecord, 'utf8'), '{"old":true}\n');
    assert.deepEqual(fs.readdirSync(refusedParent).sort(), [path.basename(refusedRecord)]);
  } finally {
    refusedWorker.stop();
  }

  // With the already-private parent intact, the worker's owned-fd identity
  // publication still replaces its own pre-existing broad record with 0600.
  const privateState = path.join(base, 'private-state');
  const worker = makeWorker(privateState, treeRoot);
  const parent = path.dirname(worker.socketPath);
  fs.mkdirSync(parent, { recursive: true, mode: 0o700 });
  fs.chmodSync(privateState, 0o700);
  fs.chmodSync(parent, 0o700);
  const record = identityPath(worker);
  fs.writeFileSync(record, '{"old":true}\n');
  fs.chmodSync(record, 0o644);
  const oldInode = fs.lstatSync(record).ino;
  let child;
  try {
    await worker.start();
    child = worker.child;
    assert.equal(mode(record), 0o600, 'existing broad identity record replaced 0600');
    assert.notEqual(fs.lstatSync(record).ino, oldInode);
    const payload = JSON.parse(fs.readFileSync(record, 'utf8'));
    assert.equal(payload.pid, child.pid);
    assert.equal(payload.old, undefined);
    assertWorkerPrivate(worker, privateState, child.pid);
  } finally {
    worker.stop();
    await waitForExit(child);
  }
  assert.equal(fs.existsSync(worker.socketPath), false);
  assert.equal(fs.existsSync(record), false);
  assert.equal(mode(parent), 0o700);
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


test('js_harness_configured_private_parents_accepted_without_repair', { skip: !pythonAvailable() }, async (t) => {
  const base = scratch(t);
  const treeRoot = path.join(base, 'tree');
  writeTree(treeRoot);
  const stateRoot = path.join(base, 'state');
  fs.mkdirSync(stateRoot, { mode: 0o700 });
  fs.chmodSync(stateRoot, 0o700);

  const configured = [
    { socket: path.join(base, 'configured-custom', 'worker.sock'), parent: path.join(base, 'configured-custom') },
    { socket: path.join(stateRoot, 'configured-direct.sock'), parent: stateRoot },
    { socket: path.join(stateRoot, 'pact-harness', 'configured-reserved.sock'), parent: path.join(stateRoot, 'pact-harness') },
  ];
  fs.mkdirSync(configured[0].parent, { mode: 0o700 });
  fs.chmodSync(configured[0].parent, 0o700);
  fs.mkdirSync(configured[2].parent, { mode: 0o700 });
  fs.chmodSync(configured[2].parent, 0o700);
  for (const entry of configured) {
    const worker = makeWorker(stateRoot, treeRoot, { socketPath: entry.socket });
    let child;
    try {
      await worker.start();
      child = worker.child;
      assert.equal(worker.socketPath, entry.socket);
      assertWorkerPrivate(worker, stateRoot, child.pid);
      assert.equal(mode(entry.parent), 0o700);
      assert.equal(mode(stateRoot), 0o700);
    } finally {
      worker.stop();
      await waitForExit(child);
    }
    assert.equal(fs.existsSync(entry.socket), false, 'configured socket cleaned up');
    assert.equal(fs.existsSync(identityPath(worker)), false, 'configured identity record cleaned up');
    assert.equal(mode(entry.parent), 0o700);
  }
});


test('js_harness_configured_nonprivate_parent_refused_without_chmod', { skip: !pythonAvailable() }, async (t) => {
  const base = scratch(t);
  const treeRoot = path.join(base, 'tree');
  writeTree(treeRoot);
  const privateState = path.join(base, 'state');
  fs.mkdirSync(privateState, { mode: 0o700 });
  fs.chmodSync(privateState, 0o700);

  const customBroad = path.join(base, 'custom-broad');
  fs.mkdirSync(customBroad);
  fs.chmodSync(customBroad, 0o755);
  const broadState = path.join(base, 'state-broad');
  fs.mkdirSync(broadState);
  fs.chmodSync(broadState, 0o755);
  const reservedState = path.join(base, 'state-reserved');
  fs.mkdirSync(reservedState, { mode: 0o700 });
  fs.chmodSync(reservedState, 0o700);
  const reservedBroad = path.join(reservedState, 'pact-harness');
  fs.mkdirSync(reservedBroad);
  fs.chmodSync(reservedBroad, 0o755);

  const cases = [
    { parent: customBroad, socket: path.join(customBroad, 'worker.sock'), stateRoot: privateState },
    { parent: broadState, socket: path.join(broadState, 'worker.sock'), stateRoot: broadState },
    { parent: reservedBroad, socket: path.join(reservedBroad, 'custom.sock'), stateRoot: reservedState },
  ];
  for (const entry of cases) {
    const sentinel = path.join(entry.parent, 'operator-sentinel.txt');
    fs.writeFileSync(sentinel, 'leave me alone\n');
    fs.chmodSync(sentinel, 0o640);
    const oldRecord = identityPath({ socketPath: entry.socket });
    fs.writeFileSync(oldRecord, '{"old":true}\n');
    fs.chmodSync(oldRecord, 0o644);
    const before = fs.lstatSync(entry.parent);
    const beforeSentinel = fs.lstatSync(sentinel);
    const unsafe = (error) => {
      assert.ok(error instanceof StatePathError);
      assert.equal(error.code, STATE_PATH_UNSAFE);
      assert.equal(error.path, fs.realpathSync(entry.parent));
      assert.match(error.message, /existing directory is not private/);
      assert.match(error.message, /mode 0755, expected 0700/);
      assert.match(error.message, /refusing to chmod it/);
      assert.match(error.message, /choose or create a private directory with mode 0700/);
      return true;
    };
    assert.throws(
      () => preparePrivateSocketPath(entry.socket, entry.stateRoot, { configured: true }),
      unsafe,
    );
    const worker = makeWorker(entry.stateRoot, treeRoot, { socketPath: entry.socket });
    const previous = process.umask(0o000);
    try {
      await assert.rejects(worker.start(), unsafe);
      assert.equal(worker.child, null, 'no child is spawned for a nonprivate configured parent');
    } finally {
      process.umask(previous);
      worker.stop();
    }
    const after = fs.lstatSync(entry.parent);
    assert.equal(after.mode & 0o777, 0o755, 'configured broad parent mode untouched');
    assert.equal(after.ctimeMs, before.ctimeMs, 'configured parent was not chmod-touched');
    assert.equal(after.ino, before.ino);
    assert.equal(mode(sentinel), 0o640);
    assert.equal(fs.lstatSync(sentinel).ctimeMs, beforeSentinel.ctimeMs);
    assert.equal(fs.readFileSync(sentinel, 'utf8'), 'leave me alone\n');
    assert.equal(mode(oldRecord), 0o644);
    assert.equal(fs.readFileSync(oldRecord, 'utf8'), '{"old":true}\n');
    assert.equal(fs.existsSync(entry.socket), false, 'no socket was bound');
    assert.deepEqual(fs.readdirSync(entry.parent).sort(), ['operator-sentinel.txt', path.basename(oldRecord)].sort());
  }

  const evalWorker = makeWorker(privateState, treeRoot, { socketPath: path.join(customBroad, 'worker.sock') });
  try {
    await assert.rejects(
      evalWorker.evaluate({}),
      (error) => error.code === STATE_PATH_UNSAFE
        && /worker failed to start/.test(error.message)
        && error.cause instanceof StatePathError,
    );
    assert.equal(evalWorker.child, null);
  } finally {
    evalWorker.stop();
  }
  assert.equal(mode(customBroad), 0o755);
});


test('js_harness_configured_symlink_parent_rejected_untouched', { skip: !pythonAvailable() }, async (t) => {
  const base = scratch(t);
  const treeRoot = path.join(base, 'tree');
  writeTree(treeRoot);
  const stateRoot = path.join(base, 'state');
  fs.mkdirSync(stateRoot, { mode: 0o700 });
  fs.chmodSync(stateRoot, 0o700);
  const victim = path.join(base, 'victim');
  fs.mkdirSync(victim);
  fs.chmodSync(victim, 0o755);
  const before = fs.lstatSync(victim);
  const link = path.join(base, 'configured-link');
  fs.symlinkSync(victim, link, 'dir');
  const socket = path.join(link, 'worker.sock');
  const mirrored = (error) => error instanceof StatePathError && error.code === 'MIRROR_SYMLINKED_COMPONENT';
  assert.throws(() => preparePrivateSocketPath(socket, stateRoot, { configured: true }), mirrored);
  const worker = makeWorker(stateRoot, treeRoot, { socketPath: socket });
  try {
    await assert.rejects(worker.start(), mirrored);
    assert.equal(worker.child, null);
  } finally {
    worker.stop();
  }
  assert.deepEqual(fs.readdirSync(victim), []);
  assert.equal(mode(victim), 0o755);
  assert.equal(fs.lstatSync(victim).ctimeMs, before.ctimeMs);
  assert.equal(fs.lstatSync(victim).ino, before.ino);
});


test('js_harness_configured_missing_parents_created_0700', { skip: !pythonAvailable() }, async (t) => {
  const base = scratch(t);
  const treeRoot = path.join(base, 'tree');
  writeTree(treeRoot);
  for (const mask of [0o022, 0o000]) {
    const operator = path.join(base, 'operator-' + mask.toString(8));
    fs.mkdirSync(operator);
    fs.chmodSync(operator, 0o755);
    const operatorInode = fs.lstatSync(operator).ino;
    const stateRoot = path.join(base, 'state-' + mask.toString(8));
    fs.mkdirSync(stateRoot, { mode: 0o700 });
    fs.chmodSync(stateRoot, 0o700);
    const socket = path.join(operator, 'configured', 'nested', 'worker.sock');
    const worker = makeWorker(stateRoot, treeRoot, { socketPath: socket });
    let child;
    const previous = process.umask(mask);
    try {
      await worker.start();
      child = worker.child;
    } finally {
      process.umask(previous);
    }
    try {
      assertWorkerPrivate(worker, stateRoot, child.pid);
      assert.equal(mode(path.join(operator, 'configured')), 0o700);
      assert.equal(mode(path.dirname(socket)), 0o700);
      assert.equal(mode(socket), 0o600);
      assert.equal(mode(stateRoot), 0o700);
      const operatorStat = fs.lstatSync(operator);
      assert.equal(operatorStat.ino, operatorInode);
      assert.equal(operatorStat.mode & 0o777, 0o755, 'existing operator directory was not chmodded');
    } finally {
      worker.stop();
      await waitForExit(child);
    }
    assert.equal(fs.existsSync(socket), false);
    assert.equal(fs.existsSync(identityPath(worker)), false);
    assert.equal(mode(path.dirname(socket)), 0o700);
    assert.equal(mode(operator), 0o755);
  }
});

function canonicalSocketPath(worker, physicalRoot) {
  return path.join(fs.realpathSync(physicalRoot), 'pact-harness', path.basename(worker.socketPath));
}

test('r21_adapter_owned_short_raw_alias_starts_real_worker_when_canonical_socket_is_too_long', { skip: !pythonAvailable() }, async (t) => {
  const base = scratch(t);
  const treeRoot = path.join(base, 'tree');
  writeTree(treeRoot);
  const physicalRoot = path.join(base, 'physical', 'p'.repeat(72));
  fs.mkdirSync(physicalRoot, { recursive: true, mode: 0o700 });
  fs.chmodSync(physicalRoot, 0o700);
  const inner = path.join(base, 'short-b');
  const outer = path.join(base, 'short-a');
  fs.symlinkSync(physicalRoot, inner, 'dir');
  fs.symlinkSync(inner, outer, 'dir');
  const worker = makeWorker(outer, treeRoot);
  const maxPathBytes = process.platform === 'linux' ? 107 : 103;
  const rawSocket = worker.socketPath;
  let child;
  try {
    await worker.start();
    child = worker.child;
    assert.ok(child && child.pid > 0);
    const canonicalSocket = canonicalSocketPath(worker, physicalRoot);
    assert.ok(Buffer.byteLength(canonicalSocket, 'utf8') > maxPathBytes, 'canonical physical socket exceeds AF_UNIX limit');
    assert.ok(Buffer.byteLength(rawSocket, 'utf8') <= maxPathBytes, 'short operator alias keeps raw bind path under the limit');
    assert.equal(worker.socketPath, rawSocket, 'worker keeps the raw alias spelling for bind and identity');
    assert.equal(fs.lstatSync(outer).isSymbolicLink(), true);
    assert.equal(fs.readlinkSync(inner), physicalRoot);
    const payload = JSON.parse(fs.readFileSync(identityPath(worker), 'utf8'));
    assert.equal(payload.pid, child.pid);
    assert.equal(payload.socket, rawSocket);
    assert.ok(fs.lstatSync(path.join(physicalRoot, 'pact-harness')).isDirectory());
    assertWorkerPrivate(worker, physicalRoot, child.pid);
    // The same raw socket under an operator-configured socketPath stays strict:
    // its user-owned alias chain is refused without touching the physical dir.
    const configured = makeWorker(physicalRoot, treeRoot, { socketPath: rawSocket });
    const mirrored = (error) => error instanceof StatePathError && error.code === 'MIRROR_SYMLINKED_COMPONENT';
    await assert.rejects(configured.start(), mirrored);
    assert.equal(configured.child, null);
    configured.stop();
  } finally {
    worker.stop();
    await waitForExit(child);
  }
  assert.equal(fs.existsSync(worker.socketPath), false, 'raw alias socket cleaned up');
  assert.equal(fs.existsSync(identityPath(worker)), false, 'raw alias identity cleaned up');
  assert.deepEqual(fs.readdirSync(path.join(physicalRoot, 'pact-harness')), []);
  assert.equal(fs.realpathSync(outer), fs.realpathSync(physicalRoot));
  assert.equal(mode(physicalRoot), 0o700);
});

test('r21_adapter_owned_parent_refuses_below_root_symlink_non_dir_and_foreign_owners_without_mutation', { skip: !pythonAvailable() }, async (t) => {
  const base = scratch(t);
  const treeRoot = path.join(base, 'tree');
  writeTree(treeRoot);

  const state = path.join(base, 'state');
  fs.mkdirSync(state, { mode: 0o700 });
  fs.chmodSync(state, 0o700);
  const victim = path.join(base, 'victim');
  fs.mkdirSync(victim);
  fs.chmodSync(victim, 0o755);
  const sentinel = path.join(victim, 'operator-sentinel.txt');
  fs.writeFileSync(sentinel, 'leave me alone\n');
  fs.chmodSync(sentinel, 0o640);
  fs.symlinkSync(victim, path.join(state, 'pact-harness'), 'dir');
  const beforeState = fs.lstatSync(state);
  const beforeVictim = fs.lstatSync(victim);
  const beforeSentinel = fs.lstatSync(sentinel);
  const linked = makeWorker(state, treeRoot);
  try {
    await assert.rejects(linked.start(), (error) => error instanceof StatePathError && error.code === 'MIRROR_SYMLINKED_COMPONENT');
    assert.equal(linked.child, null);
    assert.equal(fs.lstatSync(state).ctimeMs, beforeState.ctimeMs);
    assert.equal(fs.lstatSync(victim).ctimeMs, beforeVictim.ctimeMs);
    assert.equal(fs.lstatSync(victim).ino, beforeVictim.ino);
    assert.equal(mode(victim), 0o755);
    assert.equal(mode(sentinel), 0o640);
    assert.equal(fs.lstatSync(sentinel).ctimeMs, beforeSentinel.ctimeMs);
    assert.equal(fs.readFileSync(sentinel, 'utf8'), 'leave me alone\n');
    assert.deepEqual(fs.readdirSync(victim), ['operator-sentinel.txt']);
  } finally { linked.stop(); }

  const nonDirState = path.join(base, 'state-file');
  fs.mkdirSync(nonDirState, { mode: 0o700 });
  fs.chmodSync(nonDirState, 0o700);
  const leafFile = path.join(nonDirState, 'pact-harness');
  fs.writeFileSync(leafFile, 'not a directory', { mode: 0o600 });
  fs.chmodSync(leafFile, 0o600);
  const beforeFile = fs.lstatSync(leafFile);
  const fileWorker = makeWorker(nonDirState, treeRoot);
  try {
    await assert.rejects(fileWorker.start(), (error) => error instanceof StatePathError && error.code === STATE_PATH_UNSAFE);
    assert.equal(fileWorker.child, null);
    assert.equal(fs.lstatSync(leafFile).ino, beforeFile.ino);
    assert.equal(fs.lstatSync(leafFile).ctimeMs, beforeFile.ctimeMs);
    assert.equal(mode(leafFile), 0o600);
    assert.equal(fs.readFileSync(leafFile, 'utf8'), 'not a directory');
    assert.deepEqual(fs.readdirSync(nonDirState), ['pact-harness']);
  } finally { fileWorker.stop(); }

  // A same-UID process cannot create another owner on this host; deterministically
  // simulate the ownership check seeing a foreign uid on the physical leaf.
  const foreignState = path.join(base, 'state-foreign-simulation');
  fs.mkdirSync(foreignState, { mode: 0o700 });
  fs.chmodSync(foreignState, 0o700);
  const foreignLeaf = path.join(foreignState, 'pact-harness');
  fs.mkdirSync(foreignLeaf, { mode: 0o700 });
  fs.chmodSync(foreignLeaf, 0o700);
  const beforeForeign = fs.lstatSync(foreignLeaf);
  const originalGetuid = process.getuid;
  process.getuid = () => originalGetuid.call(process) + 1000;
  try {
    assert.throws(
      () => preparePrivateSocketPath(path.join(foreignState, 'pact-harness', 'dsh-1-1.sock'), foreignState, { adapterOwned: true }),
      (error) => error instanceof StatePathError && error.code === STATE_PATH_UNSAFE && /not owned by this user|owned by another user|different user/.test(error.message),
    );
  } finally {
    process.getuid = originalGetuid;
  }
  assert.equal(fs.lstatSync(foreignLeaf).ino, beforeForeign.ino);
  assert.equal(fs.lstatSync(foreignLeaf).ctimeMs, beforeForeign.ctimeMs);
  assert.equal(mode(foreignLeaf), 0o700);
  assert.deepEqual(fs.readdirSync(foreignLeaf), []);

  // Shape and mode controls fail before touching the filesystem.
  const shape = (error) => error instanceof StatePathError && error.code === STATE_PATH_UNSAFE;
  assert.throws(() => preparePrivateSocketPath(path.join(foreignState, 'pact-harness', 'worker.sock'), foreignState, { adapterOwned: true }), shape);
  assert.throws(() => preparePrivateSocketPath(path.join(foreignState, 'elsewhere', 'dsh-1-1.sock'), foreignState, { adapterOwned: true }), shape);
  assert.throws(() => preparePrivateSocketPath(path.join(foreignState, 'pact-harness', 'dsh-1-1.sock'), foreignState, { configured: true, adapterOwned: true }), TypeError);
  assert.throws(() => preparePrivateSocketPath(path.join(foreignState, 'pact-harness', 'dsh-1-1.sock'), undefined, { adapterOwned: true }), TypeError);
});

test('r21_direct_cli_without_opt_in_or_bad_adapter_leaf_refuses_without_mutation', { skip: !pythonAvailable() }, (t) => {
  const base = scratch(t);
  const treeRoot = path.join(base, 'tree');
  writeTree(treeRoot);
  const state = path.join(base, 'state');
  fs.mkdirSync(state, { mode: 0o700 });
  fs.chmodSync(state, 0o700);
  const alias = path.join(base, 'alias');
  fs.symlinkSync(state, alias, 'dir');
  const env = { ...process.env, PYTHONPATH: SRC, PYTHONDONTWRITEBYTECODE: '1' };
  // Installed default serve has no adapter opt-in: the user-owned alias parent
  // is refused by the unchanged strict private-directory validation.
  const direct = spawnSync('python3', ['-m', 'pact_harness', 'serve', '--socket', path.join(alias, 'pact-harness', 'dsh-1-1.sock'), '--plugin-root', treeRoot], { env, encoding: 'utf8', timeout: 15000 });
  assert.notEqual(direct.status, 0, 'direct default serve must refuse an alias parent');
  assert.match(direct.stderr, /^pact: pact-harness: unsafe private directory/);
  assert.match(direct.stderr, /symlinked component refused|alias/);
  assert.deepEqual(fs.readdirSync(state), [], 'refused direct serve created no parent, socket or record');

  // The explicit Python opt-in validates the derived leaf name itself.
  const wrongLeaf = spawnSync('python3', ['-m', 'pact_harness', 'serve', '--socket', path.join(alias, 'pact-harness', 'arbitrary.sock'), '--plugin-root', treeRoot, '--adapter-state-root', alias], { env, encoding: 'utf8', timeout: 15000 });
  assert.notEqual(wrongLeaf.status, 0);
  assert.match(wrongLeaf.stderr, /refusing a socket outside the derived adapter-owned pact-harness path/);
  assert.deepEqual(fs.readdirSync(state), []);

  // Even if a caller bypasses JS validation, Python never repairs a broad
  // existing physical leaf under its explicit adapter opt-in.
  const broadRoot = path.join(base, 'broad-root');
  const broadLeaf = path.join(broadRoot, 'pact-harness');
  fs.mkdirSync(broadLeaf, { recursive: true });
  fs.chmodSync(broadRoot, 0o700);
  fs.chmodSync(broadLeaf, 0o755);
  const before = fs.lstatSync(broadLeaf);
  const broad = spawnSync('python3', ['-m', 'pact_harness', 'serve', '--socket', path.join(broadRoot, 'pact-harness', 'dsh-1-1.sock'), '--plugin-root', treeRoot, '--adapter-state-root', broadRoot], { env, encoding: 'utf8', timeout: 15000 });
  assert.notEqual(broad.status, 0);
  assert.match(broad.stderr, /existing directory is not private \(mode 0755, expected 0700\)/);
  assert.match(broad.stderr, /refusing to chmod it/);
  assert.equal(fs.lstatSync(broadLeaf).ctimeMs, before.ctimeMs);
  assert.equal(fs.lstatSync(broadLeaf).ino, before.ino);
  assert.equal(mode(broadLeaf), 0o755);
  assert.deepEqual(fs.readdirSync(broadLeaf), []);
});
