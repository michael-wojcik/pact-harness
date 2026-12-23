// The bridge writes its activation record at startup before any hook can run.
// That record owns <stateRoot>/pact-harness, which is also the worker's socket
// parent and must be private (0700) by the time HarnessWorker validates it.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import { normalizeConfig, recordActivation } from '../index.js';
import { MIRROR_SYMLINKED_COMPONENT, StatePathError, STATE_PATH_UNSAFE } from '../lib/state_paths.js';

function mode(target) {
  return fs.lstatSync(target).mode & 0o777;
}

function scratch(t) {
  const base = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-activation-state-'));
  t.after(() => fs.rmSync(base, { recursive: true, force: true }));
  return base;
}

test('recordActivation creates pact-harness 0700 and the record 0600 under a loose umask', (t) => {
  const base = scratch(t);
  for (const mask of [0o022, 0o000]) {
    const stateRoot = path.join(base, `state-${mask.toString(8)}`);
    const previous = process.umask(mask);
    try {
      recordActivation(normalizeConfig({ stateRoot }), { tools: { names: ['bash'] } });
    } finally {
      process.umask(previous);
    }
    const directory = path.join(stateRoot, 'pact-harness');
    const recordPath = path.join(directory, 'dsh-activation.json');
    assert.equal(mode(directory), 0o700, 'activation must leave the socket parent private');
    assert.equal(mode(recordPath), 0o600, 'activation record must be owner-only');
    assert.deepEqual(JSON.parse(fs.readFileSync(recordPath, 'utf8')).tools.names, ['bash']);
    assert.deepEqual(fs.readdirSync(directory), ['dsh-activation.json'], 'atomic write leaves no temp file');
  }
});

test('recordActivation refuses a pre-existing broad pact-harness without touching it', (t) => {
  const base = scratch(t);
  const stateRoot = path.join(base, 'state');
  const directory = path.join(stateRoot, 'pact-harness');
  fs.mkdirSync(directory, { recursive: true, mode: 0o700 });
  fs.chmodSync(stateRoot, 0o700);
  fs.chmodSync(directory, 0o777);
  const sentinel = path.join(directory, 'unrelated.txt');
  fs.writeFileSync(sentinel, 'keep me\n');
  fs.chmodSync(sentinel, 0o644);
  const beforeDir = fs.lstatSync(directory);
  const beforeSentinel = fs.lstatSync(sentinel);
  assert.throws(() => recordActivation(normalizeConfig({ stateRoot }), {}), (error) => {
    assert.ok(error instanceof StatePathError);
    assert.equal(error.code, STATE_PATH_UNSAFE);
    assert.match(error.message, /existing directory is not private \(mode 0777, expected 0700\)/);
    assert.match(error.message, /refusing to chmod it/);
    return true;
  });
  const afterDir = fs.lstatSync(directory);
  assert.equal(afterDir.mode & 0o777, 0o777, 'existing broad directory was not chmodded');
  assert.equal(afterDir.ino, beforeDir.ino);
  assert.equal(afterDir.ctimeMs, beforeDir.ctimeMs, 'existing broad directory was not touched');
  assert.equal(fs.lstatSync(sentinel).ino, beforeSentinel.ino);
  assert.equal(fs.readFileSync(sentinel, 'utf8'), 'keep me\n');
  assert.deepEqual(fs.readdirSync(directory), ['unrelated.txt']);
  assert.equal(fs.existsSync(path.join(directory, 'dsh-activation.json')), false);
});

test('recordActivation refuses a symlinked pact-harness and leaves its target untouched', (t) => {
  const base = scratch(t);
  const stateRoot = path.join(base, 'state');
  fs.mkdirSync(stateRoot, { recursive: true, mode: 0o700 });
  fs.chmodSync(stateRoot, 0o700);
  const target = path.join(base, 'unrelated-target');
  fs.mkdirSync(target, { mode: 0o755 });
  fs.writeFileSync(path.join(target, 'keep.txt'), 'keep\n');
  fs.symlinkSync(target, path.join(stateRoot, 'pact-harness'), 'dir');
  assert.throws(() => recordActivation(normalizeConfig({ stateRoot }), {}), (error) => {
    assert.ok(error instanceof StatePathError);
    assert.equal(error.code, MIRROR_SYMLINKED_COMPONENT);
    assert.match(error.message, /symlink/i);
    return true;
  });
  assert.equal(mode(target), 0o755, 'symlink target was not chmodded');
  assert.equal(fs.readFileSync(path.join(target, 'keep.txt'), 'utf8'), 'keep\n');
  assert.deepEqual(fs.readdirSync(target), ['keep.txt']);
});
