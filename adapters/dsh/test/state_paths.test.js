// Strict operator-configured directory validation vs adapter-owned private repair.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { syncBuiltinESMExports } from 'node:module';
import path from 'node:path';

import {
  ensurePrivateDir,
  MIRROR_SYMLINKED_COMPONENT,
  resolveStateRoot,
  STATE_PATH_UNSAFE,
  StatePathError,
} from '../lib/state_paths.js';

function mode(target) {
  return fs.lstatSync(target).mode & 0o777;
}

function scratch(t) {
  const base = fs.mkdtempSync(path.join('/tmp', 'p176sp-'));
  t.after(() => fs.rmSync(base, { recursive: true, force: true }));
  return base;
}

test('strict existing 0700 directory is accepted without calling chmod', (t) => {
  const base = scratch(t);
  const privateDir = path.join(base, 'operator-private');
  fs.mkdirSync(privateDir, { mode: 0o700 });
  fs.chmodSync(privateDir, 0o700);
  const repairProbe = path.join(base, 'legacy-repair-probe');
  fs.mkdirSync(repairProbe, { mode: 0o755 });
  fs.chmodSync(repairProbe, 0o755);
  const before = fs.lstatSync(privateDir);
  const realChmod = fs.chmodSync;
  let calls = 0;
  fs.chmodSync = () => {
    calls += 1;
    throw new Error('strict validation must not chmod');
  };
  syncBuiltinESMExports();
  let result;
  try {
    result = ensurePrivateDir(privateDir, [], { mode: 0o700, strictExisting: true });
    assert.equal(calls, 0, 'existing exact 0700 accepted with zero chmod calls');
    // Prove the spy is bound to the production helper: legacy repair still calls it.
    assert.throws(
      () => ensurePrivateDir(repairProbe, [], { mode: 0o700, strictExisting: false }),
      /strict validation must not chmod/,
    );
    assert.equal(calls, 1, 'legacy adapter-owned repair still uses chmod');
  } finally {
    fs.chmodSync = realChmod;
    syncBuiltinESMExports();
  }
  assert.equal(result, fs.realpathSync(privateDir));
  const after = fs.lstatSync(privateDir);
  assert.equal(after.mode & 0o777, 0o700);
  assert.equal(after.ino, before.ino);
  assert.equal(after.ctimeMs, before.ctimeMs, 'accepted directory was not chmod-touched');
});

test('strict validation refuses broad existing final directories unchanged', (t) => {
  const base = scratch(t);
  for (const bits of [0o755, 0o777, 0o750, 0o600, 0o500, 0o000]) {
    const directory = path.join(base, 'broad-' + bits.toString(8));
    fs.mkdirSync(directory);
    fs.chmodSync(directory, bits);
    const before = fs.lstatSync(directory);
    assert.throws(
      () => ensurePrivateDir(directory, [], { mode: 0o700, strictExisting: true }),
      (error) => {
        assert.ok(error instanceof StatePathError);
        assert.equal(error.code, STATE_PATH_UNSAFE);
        assert.equal(error.path, fs.realpathSync(directory));
        assert.match(error.message, /existing directory is not private/);
        assert.match(error.message, new RegExp('mode ' + bits.toString(8).padStart(4, '0') + ', expected 0700'));
        assert.match(error.message, /refusing to chmod it/);
        assert.match(error.message, /choose or create a private directory with mode 0700/);
        return true;
      },
    );
    const after = fs.lstatSync(directory);
    assert.equal(after.mode & 0o777, bits, 'refused directory mode untouched');
    assert.equal(after.ctimeMs, before.ctimeMs, 'refusal did not call chmod');
    assert.equal(after.ino, before.ino);
    // Restore only for fixture cleanup; all assertions observed the refused mode.
    fs.chmodSync(directory, 0o700);
  }
  const operator = path.join(base, 'operator-broad');
  fs.mkdirSync(operator);
  fs.chmodSync(operator, 0o755);
  const existing = path.join(operator, 'existing-nested-broad');
  fs.mkdirSync(existing);
  fs.chmodSync(existing, 0o755);
  const before = fs.lstatSync(existing);
  assert.throws(
    () => ensurePrivateDir(operator, ['existing-nested-broad'], { mode: 0o700, strictExisting: true }),
    (error) => error.code === STATE_PATH_UNSAFE && error.path === fs.realpathSync(existing),
  );
  assert.equal(mode(existing), 0o755);
  assert.equal(fs.lstatSync(existing).ctimeMs, before.ctimeMs);
  assert.equal(mode(operator), 0o755);
});

test('strict validation creates missing directories 0700 under either umask and leaves operator parent untouched', (t) => {
  const base = scratch(t);
  for (const mask of [0o022, 0o000]) {
    const operator = path.join(base, 'operator-' + mask.toString(8));
    fs.mkdirSync(operator);
    fs.chmodSync(operator, 0o755);
    const before = fs.lstatSync(operator);
    const previous = process.umask(mask);
    let result;
    try {
      result = ensurePrivateDir(operator, ['created-parent', 'nested'], { mode: 0o700, strictExisting: true });
    } finally {
      process.umask(previous);
    }
    const created = path.join(operator, 'created-parent');
    assert.equal(result, fs.realpathSync(path.join(created, 'nested')));
    assert.equal(mode(created), 0o700);
    assert.equal(mode(path.join(created, 'nested')), 0o700);
    const after = fs.lstatSync(operator);
    assert.equal(after.mode & 0o777, 0o755, 'existing operator directory is never chmodded');
    assert.equal(after.ino, before.ino);
  }
});

test('strict validation rejects user-owned symlinks but allows the root-owned platform temp alias', (t) => {
  const base = scratch(t);
  // mkdtemp('/tmp/...') exercises the root-owned /tmp -> /private/tmp alias on macOS.
  assert.equal(ensurePrivateDir(base, [], { mode: 0o700, strictExisting: true }), fs.realpathSync(base));
  const victim = path.join(base, 'victim');
  fs.mkdirSync(victim);
  fs.chmodSync(victim, 0o755);
  const before = fs.lstatSync(victim);
  const link = path.join(base, 'configured-link');
  fs.symlinkSync(victim, link, 'dir');
  for (const target of [link, path.join(link, 'nested')]) {
    assert.throws(
      () => ensurePrivateDir(target, [], { mode: 0o700, strictExisting: true }),
      (error) => error instanceof StatePathError && error.code === MIRROR_SYMLINKED_COMPONENT,
    );
  }
  assert.deepEqual(fs.readdirSync(victim), []);
  assert.equal(mode(victim), 0o755);
  assert.equal(fs.lstatSync(victim).ctimeMs, before.ctimeMs);
});

test('adapter-owned legacy repair remains the default for ensurePrivateDir', (t) => {
  const base = scratch(t);
  const state = path.join(base, 'adapter-owned');
  fs.mkdirSync(state);
  fs.chmodSync(state, 0o755);
  assert.equal(ensurePrivateDir(state, [], { mode: 0o700 }), fs.realpathSync(state));
  assert.equal(mode(state), 0o700);
  const nested = path.join(state, 'pact-harness');
  fs.mkdirSync(nested);
  fs.chmodSync(nested, 0o777);
  assert.equal(ensurePrivateDir(state, ['pact-harness'], { mode: 0o700 }), fs.realpathSync(nested));
  assert.equal(mode(nested), 0o700);
});

test('r22_foreign_existing_ancestors_are_refused_before_creating_state_or_private_dirs', (t) => {
  if (typeof process.getuid !== 'function') return;
  const base = scratch(t);
  fs.chmodSync(base, 0o755);
  const before = fs.lstatSync(base);
  const realGetuid = process.getuid;
  const realUid = realGetuid.call(process);
  const missing = path.join(base, 'missing-state');
  const refuses = (predicate) => (error) => {
    assert.ok(error instanceof StatePathError);
    assert.equal(error.code, STATE_PATH_UNSAFE);
    assert.match(error.message, predicate);
    return true;
  };
  try {
    process.getuid = () => realUid + 1000;
    assert.throws(
      () => resolveStateRoot(missing),
      refuses(/state root ancestor is not owned by this user or root/),
      'missing-root walk must reject a foreign existing ancestor before any mkdir',
    );
    assert.throws(
      () => ensurePrivateDir(base, ['missing-state', 'pact-harness'], { mode: 0o700, strictExisting: false }),
      refuses(/state root is not owned by this user/),
      'an existing foreign state root is refused before creation or repair',
    );
    assert.throws(
      () => ensurePrivateDir(base, [], { mode: 0o700, strictExisting: true }),
      refuses(/state root is not owned by this user/),
    );
  } finally {
    process.getuid = realGetuid;
  }
  // Keep resolveStateRoot's final-root ownership check passing, then present the
  // canonical root as foreign exactly when ensurePrivateDir walks its components.
  const canonicalBase = fs.realpathSync(base);
  const realLstat = fs.lstatSync;
  let baseLstatCalls = 0;
  let foreignPresented = false;
  fs.lstatSync = (target, ...args) => {
    const stat = realLstat.call(fs, target, ...args);
    if (target === canonicalBase) {
      baseLstatCalls += 1;
      if (baseLstatCalls >= 2) {
        foreignPresented = true;
        return new Proxy(stat, {
          get(object, property) {
            if (property === 'uid') return realUid + 1000;
            const value = Reflect.get(object, property, object);
            return typeof value === 'function' ? value.bind(object) : value;
          },
        });
      }
    }
    return stat;
  };
  syncBuiltinESMExports();
  try {
    assert.throws(
      () => ensurePrivateDir(base, ['missing-state', 'pact-harness'], { mode: 0o700, strictExisting: false }),
      refuses(/existing state path ancestor is not owned by this user or root/),
      'existing-component walk must reject a foreign ancestor before mkdir or repair',
    );
    assert.equal(foreignPresented, true, 'the existing-component ownership branch was exercised');
  } finally {
    fs.lstatSync = realLstat;
    syncBuiltinESMExports();
  }
  assert.equal(fs.existsSync(missing), false);
  assert.deepEqual(fs.readdirSync(base), []);
  const after = fs.lstatSync(base);
  assert.equal(after.ino, before.ino);
  assert.equal(after.ctimeMs, before.ctimeMs, 'foreign ancestor was not chmodded or replaced');
  assert.equal(after.mode & 0o777, 0o755);
  // Restore only for fixture cleanup; all assertions above observed the refusal.
  fs.chmodSync(base, 0o700);
});

test('r22_current_uid_creation_beneath_root_owned_platform_prefix_stays_supported', (t) => {
  const suffix = `pact-dsh-r22-${process.pid}-${Date.now()}-${Math.random().toString(16).slice(2)}`;
  const missingRoot = path.join('/tmp', suffix);
  assert.equal(fs.existsSync(missingRoot), false, 'fixture must be a fresh missing root');
  let created = false;
  t.after(() => { if (created) fs.rmSync(missingRoot, { recursive: true, force: true }); });
  const result = ensurePrivateDir(missingRoot, ['pact-harness'], { mode: 0o700, strictExisting: true });
  created = true;
  const physicalRoot = path.join(fs.realpathSync('/tmp'), suffix);
  assert.equal(result, path.join(physicalRoot, 'pact-harness'));
  assert.equal(mode(physicalRoot), 0o700);
  assert.equal(mode(result), 0o700);
  assert.equal(fs.lstatSync(result).uid, process.getuid());
  assert.deepEqual(fs.readdirSync(result), []);
});
