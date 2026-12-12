/**
 * The warm worker is bound to the plugin-tree identity (the ALERT's remedy).
 *
 * A worker imports <plugin root>/hooks once and the engine caches the registry
 * per tree, so a swap under a live host used to be served with stale shared
 * modules and a stale registry. These three witnesses bind the fix:
 *   1. stale-served control: after a swap the client must refuse (respawn) and
 *      the old shared marker must NOT be what the evaluation observes. Pre-fix
 *      this test fails with the old marker and zero respawns.
 *   2. post-fix new-code: the respawned worker sees a symbol that exists only in
 *      the new tree.
 *   3. unchanged-tree reuse: one worker, no respawn, no per-call churn.
 */

import assert from 'node:assert/strict';
import { execSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';

import {
  HarnessWorker,
  MAX_TREE_RETRIES,
  childIsDead,
  retryStale,
  staleTreeError,
} from '../lib/worker.js';

const REPO_ROOT = path.resolve(import.meta.dirname, '..', '..', '..');
const SRC = path.join(REPO_ROOT, 'python', 'src');

function pythonAvailable() {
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

const HOOK = [
  'import os',
  'from shared.version import MARKER',
  'try:',
  '    from shared.version import EXTRA',
  'except ImportError:',
  '    EXTRA = "absent"',
  'root = os.environ.get("CLAUDE_CONFIG_DIR", ".")',
  'os.makedirs(root, exist_ok=True)',
  'with open(os.path.join(root, "marker.txt"), "a", encoding="utf-8") as handle:',
  '    handle.write(MARKER + ":" + EXTRA + "\\n")',
  'print("{}")',
].join('\n');

const HOOK_SLOW = [
  'import os, time',
  'from shared.version import MARKER',
  'root = os.environ.get("CLAUDE_CONFIG_DIR", ".")',
  'os.makedirs(root, exist_ok=True)',
  'open(os.path.join(root, "marker.txt"), "a", encoding="utf-8").write(MARKER + "\\n")',
  'open(os.path.join(root, "ready.txt"), "w", encoding="utf-8").write("1")',
  'time.sleep(1.0)',
  'print("{}")',
].join('\n');

function writeTree(root, { marker, extra = null, slow = false }) {
  const hooks = path.join(root, 'hooks');
  fs.mkdirSync(path.join(hooks, 'shared'), { recursive: true });
  fs.writeFileSync(
    path.join(hooks, 'hooks.json'),
    JSON.stringify(
      {
        hooks: {
          PreToolUse: [
            {
              hooks: [
                {
                  type: 'command',
                  command: 'python3 "${CLAUDE_PLUGIN_ROOT}/hooks/marker_gate.py"',
                  timeout: 30,
                },
              ],
            },
          ],
        },
      },
      null,
      2,
    ),
  );
  fs.writeFileSync(path.join(hooks, 'shared', '__init__.py'), '');
  const lines = ['MARKER = ' + JSON.stringify(marker)];
  if (extra !== null) lines.push('EXTRA = ' + JSON.stringify(extra));
  fs.writeFileSync(path.join(hooks, 'shared', 'version.py'), lines.join('\n') + '\n');
  fs.writeFileSync(path.join(hooks, 'marker_gate.py'), slow ? HOOK_SLOW : HOOK);
}

function markerLines(stateRoot) {
  const file = path.join(stateRoot, 'marker.txt');
  if (!fs.existsSync(file)) return [];
  return fs
    .readFileSync(file, 'utf8')
    .split('\n')
    .filter((line) => line !== '');
}

function event(cwd) {
  return {
    v: 1,
    id: 'evt_worker_identity',
    kind: 'tool.pre',
    at: new Date().toISOString(),
    adapter: 'dsh',
    session: { id: 'sess-worker-identity', cwd, project_dir: cwd },
    actor: { role: 'lead', name: 'lead', type: 'pact-orchestrator' },
    tool: { canonical: 'Edit', native: 'edit', input: { file_path: path.join(cwd, 'x.py') } },
  };
}

function scratch() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-wid-tree-'));
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-wid-state-'));
  return { root, stateRoot };
}

function workerFor(root, stateRoot) {
  return new HarnessWorker({
    python: 'python3',
    pluginRoot: root,
    stateRoot,
    env: { ...process.env, PYTHONPATH: SRC },
    timeoutMs: 60000,
  });
}

test(
  'stale-served control: a tree swap is refused and a new worker serves it',
  { skip: !pythonAvailable() },
  async (t) => {
    const { root, stateRoot } = scratch();
    const worker = workerFor(root, stateRoot);
    t.after(() => {
      worker.stop();
      fs.rmSync(root, { recursive: true, force: true });
      fs.rmSync(stateRoot, { recursive: true, force: true });
    });

    writeTree(root, { marker: 'A' });
    await worker.evaluate(event(root));
    assert.deepEqual(markerLines(stateRoot), ['A:absent']);
    const firstSocket = worker.socketPath;

    // Swap the tree under the live worker: only the shared module changes, the
    // way the v4.9.1 -> v4.9.4 absorb changed the gate tree.
    writeTree(root, { marker: 'B', extra: 'new-code' });
    await worker.evaluate(event(root));

    assert.deepEqual(
      markerLines(stateRoot),
      ['A:absent', 'B:new-code'],
      'pre-fix the second evaluation would see the stale A:absent marker',
    );
    assert.equal(worker.respawns, 1);
    assert.ok(worker.generation >= 2);
    assert.notEqual(worker.socketPath, firstSocket);
  },
);

test(
  'a respawned worker sees a symbol that exists only in the new tree',
  { skip: !pythonAvailable() },
  async (t) => {
    const { root, stateRoot } = scratch();
    const worker = workerFor(root, stateRoot);
    t.after(() => {
      worker.stop();
      fs.rmSync(root, { recursive: true, force: true });
      fs.rmSync(stateRoot, { recursive: true, force: true });
    });

    writeTree(root, { marker: 'A' });
    await worker.evaluate(event(root));
    const firstPid = worker.child.pid;

    writeTree(root, { marker: 'A', extra: 'new-code' });
    await worker.evaluate(event(root));

    assert.deepEqual(markerLines(stateRoot), ['A:absent', 'A:new-code']);
    assert.notEqual(worker.child.pid, firstPid, 'the response must come from a new worker');
  },
);

test(
  'an unchanged tree reuses the warm worker with no respawn',
  { skip: !pythonAvailable() },
  async (t) => {
    const { root, stateRoot } = scratch();
    const worker = workerFor(root, stateRoot);
    t.after(() => {
      worker.stop();
      fs.rmSync(root, { recursive: true, force: true });
      fs.rmSync(stateRoot, { recursive: true, force: true });
    });

    writeTree(root, { marker: 'A' });
    await worker.evaluate(event(root));
    const socket = worker.socketPath;
    const pid = worker.child.pid;
    await worker.evaluate(event(root));

    assert.deepEqual(markerLines(stateRoot), ['A:absent', 'A:absent']);
    assert.equal(worker.generation, 1);
    assert.equal(worker.respawns, 0);
    assert.equal(worker.socketPath, socket);
    assert.equal(worker.child.pid, pid);
  },
);


// ── Round-2 remediation witnesses ──────────────────────────────────────────


test('childIsDead binds the signalCode clause', () => {
  assert.equal(childIsDead({ exitCode: null, signalCode: null }), false);
  assert.equal(childIsDead({ exitCode: null, signalCode: 'SIGKILL' }), true);
  assert.equal(childIsDead({ exitCode: 1, signalCode: null }), true);
  assert.equal(childIsDead(null), true);
});

test(
  'a post-dispatch worker death is not retried: one dispatch stays one marker',
  { skip: !pythonAvailable() },
  async (t) => {
    const { root, stateRoot } = scratch();
    const worker = workerFor(root, stateRoot);
    t.after(() => {
      worker.stop();
      fs.rmSync(root, { recursive: true, force: true });
      fs.rmSync(stateRoot, { recursive: true, force: true });
    });

    writeTree(root, { marker: 'A', slow: true });
    const pending = worker.evaluate(event(root));
    const ready = path.join(stateRoot, 'ready.txt');
    const deadline = Date.now() + 20000;
    while (!fs.existsSync(ready) && Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 25));
    }
    assert.ok(fs.existsSync(ready), 'the hook never started');
    const firstPid = worker.child.pid;
    process.kill(firstPid, 'SIGKILL');

    await assert.rejects(pending, /closed|died|without a response/);
    assert.deepEqual(markerLines(stateRoot), ['A'], 'a retry would write a second marker');
    assert.equal(worker.respawns, 0);

    // Recovery is still allowed on the NEXT call: one new dispatch, one marker.
    await worker.evaluate(event(root));
    assert.deepEqual(markerLines(stateRoot), ['A', 'A']);
    assert.notEqual(worker.child.pid, firstPid);
  },
);

test(
  'stopping during a request does not enter the retry path',
  { skip: !pythonAvailable() },
  async (t) => {
    const { root, stateRoot } = scratch();
    const worker = workerFor(root, stateRoot);
    t.after(() => {
      worker.stop();
      fs.rmSync(root, { recursive: true, force: true });
      fs.rmSync(stateRoot, { recursive: true, force: true });
    });

    writeTree(root, { marker: 'A', slow: true });
    const pending = worker.evaluate(event(root));
    const ready = path.join(stateRoot, 'ready.txt');
    const deadline = Date.now() + 20000;
    while (!fs.existsSync(ready) && Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 25));
    }
    worker.stop();
    await assert.rejects(pending);
    assert.equal(worker.respawns, 0);
    assert.equal(worker.child, null);
  },
);

test(
  'a configured socketPath is honoured across a respawn',
  { skip: !pythonAvailable() },
  async (t) => {
    const { stateRoot } = scratch();
    const shortRoot = fs.mkdtempSync(path.join('/tmp', 'pact-cfg-'));
    const configured = path.join(shortRoot, 'worker.sock');
    const treeRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-cfg-tree-'));
    const worker = new HarnessWorker({
      python: 'python3',
      pluginRoot: treeRoot,
      stateRoot,
      socketPath: configured,
      env: { ...process.env, PYTHONPATH: SRC },
      timeoutMs: 60000,
    });
    t.after(() => {
      worker.stop();
      fs.rmSync(treeRoot, { recursive: true, force: true });
      fs.rmSync(stateRoot, { recursive: true, force: true });
      fs.rmSync(shortRoot, { recursive: true, force: true });
    });

    writeTree(treeRoot, { marker: 'A' });
    await worker.evaluate(event(treeRoot));
    assert.equal(worker.socketPath, configured);
    const firstPid = worker.child.pid;

    // The new tree also changes the module's size: a same-size edit within the
    // same mtime second can be masked by CPython's bytecode cache, which is a
    // separate cache from the worker identity this test is about.
    writeTree(treeRoot, { marker: 'B', extra: 'new-code' });
    await worker.evaluate(event(treeRoot));
    assert.deepEqual(markerLines(stateRoot), ['A:absent', 'B:new-code']);
    assert.equal(worker.respawns, 1);
    assert.equal(worker.socketPath, configured, 'the configured path must survive the respawn');
    assert.notEqual(worker.child.pid, firstPid);
  },
);


test(
  'stop() is terminal: in-flight and queued evaluations fail fast with no respawn',
  { skip: !pythonAvailable() },
  async (t) => {
    const { root, stateRoot } = scratch();
    const worker = workerFor(root, stateRoot);
    t.after(() => {
      worker.stop();
      fs.rmSync(root, { recursive: true, force: true });
      fs.rmSync(stateRoot, { recursive: true, force: true });
    });

    writeTree(root, { marker: 'A', slow: true });
    const first = worker.evaluate(event(root));
    const second = worker.evaluate(event(root));
    const ready = path.join(stateRoot, 'ready.txt');
    const deadline = Date.now() + 20000;
    while (!fs.existsSync(ready) && Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 25));
    }
    assert.ok(fs.existsSync(ready), 'the hook never started');
    const generation = worker.generation;
    worker.stop();

    await assert.rejects(first);
    await assert.rejects(second);
    assert.equal(worker.respawns, 0);
    assert.equal(worker.generation, generation);
    // A later call must not resurrect the worker after disposal.
    await assert.rejects(worker.evaluate(event(root)), /stopped/);
    assert.equal(worker.child, null);
    assert.equal(worker.generation, generation);
  },
);


// Outside test/: node --test treats every file under a test/ directory as a
// test, so a protocol fixture there is executed as one on the CI lane.
const FIXTURE = path.join(import.meta.dirname, '..', 'fixtures', 'fake_worker.mjs');

function stubWorker(mode, root, stateRoot) {
  const stub = path.join(stateRoot, 'fake-worker-' + mode + '.mjs');
  fs.copyFileSync(FIXTURE, stub);
  fs.chmodSync(stub, 0o755);
  return new HarnessWorker({
    python: stub,
    pluginRoot: root,
    stateRoot,
    env: { ...process.env, STUB_MODE: mode, STUB_STATE: stateRoot },
    // startTimeoutMs=5000 gives the stub about nine 500 ms ping attempts before
    // the start is declared timed out, and is still 4x tighter than production's
    // START_TIMEOUT_MS=20000; the recovery invariants below, not the retry
    // count, are what these witnesses assert. In practice the timeout witness
    // costs about 5.1 s per run (measured 5.13 s at this head, 5.25 s earlier).
    // timeoutMs=2000 bounds each evaluate request once the worker is up and
    // does not affect startup.
    timeoutMs: 2000,
    startTimeoutMs: 5000,
  });
}

test(
  'a stale startup ping is retried and later evaluations recover',
  { skip: !pythonAvailable() },
  async (t) => {
    const { root, stateRoot } = scratch();
    const worker = stubWorker('stale', root, stateRoot);
    t.after(() => {
      worker.stop();
      fs.rmSync(root, { recursive: true, force: true });
      fs.rmSync(stateRoot, { recursive: true, force: true });
    });
    const envelope = await worker.evaluate(event(root));
    assert.equal(envelope.v, 1);
    // A loaded runner may need more than one refusal before a healthy worker
    // answers; the invariant is that recovery happened, not the retry count.
    // Removing the recovery path makes evaluate() reject, which still reds this.
    assert.ok(
      worker.respawns >= 1 && worker.respawns <= MAX_TREE_RETRIES,
      'the stale startup must be refused at least once and never beyond the retry budget',
    );
    const again = await worker.evaluate(event(root));
    assert.equal(again.v, 1);
  },
);

test(
  'a startup timeout is retried and later evaluations recover',
  { skip: !pythonAvailable() },
  async (t) => {
    const { root, stateRoot } = scratch();
    const worker = stubWorker('timeout', root, stateRoot);
    t.after(() => {
      worker.stop();
      fs.rmSync(root, { recursive: true, force: true });
      fs.rmSync(stateRoot, { recursive: true, force: true });
    });
    const envelope = await worker.evaluate(event(root));
    assert.equal(envelope.v, 1);
    // Same invariant as the stale-ping witness: a loaded runner may exhaust
    // several start windows before the healthy stub answers.
    assert.ok(
      worker.respawns >= 1 && worker.respawns <= MAX_TREE_RETRIES,
      'the startup timeout must be retried and never beyond the retry budget',
    );
    const again = await worker.evaluate(event(root));
    assert.equal(again.v, 1);
  },
);



// ── B1/B2 remediation witnesses ────────────────────────────────────────────


test(
  'concurrent evaluates are serialised: neither call is lost and no gate runs twice',
  { skip: !pythonAvailable() },
  async (t) => {
    const { root, stateRoot } = scratch();
    const worker = workerFor(root, stateRoot);
    t.after(() => {
      worker.stop();
      fs.rmSync(root, { recursive: true, force: true });
      fs.rmSync(stateRoot, { recursive: true, force: true });
    });

    writeTree(root, { marker: 'A' });
    await worker.evaluate(event(root));
    writeTree(root, { marker: 'B', extra: 'new-code' });

    // Both calls start while the tree is swapped and the worker is stale: one
    // triggers the respawn, the other must queue behind it. A lost call rejects;
    // a double-applied gate writes an extra marker.
    const results = await Promise.allSettled([
      worker.evaluate(event(root)),
      worker.evaluate(event(root)),
    ]);
    assert.deepEqual(
      results.map((item) => item.status),
      ['fulfilled', 'fulfilled'],
    );
    assert.deepEqual(markerLines(stateRoot), ['A:absent', 'B:new-code', 'B:new-code']);
    assert.equal(worker.respawns, 1);
  },
);

test(
  'a SIGKILLed worker is detected from signalCode and restarted',
  { skip: !pythonAvailable() },
  async (t) => {
    const { root, stateRoot } = scratch();
    const warnings = [];
    const worker = new HarnessWorker({
      python: 'python3',
      pluginRoot: root,
      stateRoot,
      env: { ...process.env, PYTHONPATH: SRC },
      timeoutMs: 20000,
      logger: { warn: (message) => warnings.push(String(message)) },
    });
    t.after(() => {
      worker.stop();
      fs.rmSync(root, { recursive: true, force: true });
      fs.rmSync(stateRoot, { recursive: true, force: true });
    });

    writeTree(root, { marker: 'A' });
    await worker.evaluate(event(root));
    const child = worker.child;
    const firstPid = child.pid;
    const exited = new Promise((resolve) => child.once('exit', resolve));
    process.kill(firstPid, 'SIGKILL');
    await exited;

    // The client must clear a signalled child (exitCode is null on SIGKILL),
    // then start a fresh one on the next call instead of reusing the corpse.
    assert.equal(child.signalCode, 'SIGKILL');
    assert.equal(worker.child, null);
    await worker.evaluate(event(root));
    await worker.evaluate(event(root));
    assert.notEqual(worker.child.pid, firstPid);
    assert.ok(worker.generation >= 2);
  },
);

test('retryStale retries more than once and stops at the bound', async () => {
  let attempts = 0;
  const recovered = await retryStale(async () => {
    attempts += 1;
    if (attempts < 3) throw staleTreeError('moved');
    return 'ok';
  });
  assert.equal(recovered, 'ok');
  assert.equal(attempts, 3);

  let bounded = 0;
  await assert.rejects(
    retryStale(async () => {
      bounded += 1;
      throw staleTreeError('moved');
    }, { maxRetries: 2 }),
    /moved/,
  );
  assert.equal(bounded, 3);

  let hard = 0;
  await assert.rejects(
    retryStale(async () => {
      hard += 1;
      throw new Error('a gate failure is not retried');
    }),
    /gate failure/,
  );
  assert.equal(hard, 1);
});

