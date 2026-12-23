import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import { syncBuiltinESMExports } from 'node:module';
import os from 'node:os';
import path from 'node:path';
import {
  MIRROR_SYMLINKED_COMPONENT, STATE_PATH_UNSAFE, StatePathError, isStatePathRefusal,
  readStateDirectory, readStateFile, readStateText, removeStateFile, stateEntryExists, writeStateFileAtomic,
} from '../lib/state_paths.js';
import { readTaskFile, writeTaskFile, removeTaskFile, tasksDirectory } from '../lib/tasks.js';

function scratch(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-state-confinement-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  return dir;
}
function logger() {
  const warnings = [];
  return { warnings, warn: (message) => warnings.push(String(message)) };
}
function task(id, extra = {}) {
  return { id, subject: 'Subject ' + id, description: '', status: 'pending', owner: 'lead', blockedBy: [], ...extra };
}
function putRaw(file, value) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, typeof value === 'string' ? value : JSON.stringify(value, null, 2));
}

test('outside_leaf_symlink_refused_safe_empty', (t) => {
  const root = scratch(t);
  const state = path.join(root, 'state');
  const victim = path.join(root, 'outside-victim.json');
  putRaw(victim, task('task-1', { subject: 'VICTIM SECRET' }));
  const teamDir = tasksDirectory(state, 'team');
  fs.mkdirSync(teamDir, { recursive: true });
  fs.symlinkSync(victim, path.join(teamDir, 'task-1.json'));
  const log = logger();
  assert.deepEqual(readTaskFile(state, 'team', 'task-1', log), {});
  assert.equal(log.warnings.length, 1);
  assert.match(log.warnings[0], /MIRROR_SYMLINKED_COMPONENT/);
  assert.ok(log.warnings[0].includes(path.join(state, 'tasks', 'team', 'task-1.json')));
  assert.deepEqual(readTaskFile(state, 'team', 'task-1', log), {});
  assert.equal(log.warnings.length, 1);
  assert.ok(fs.lstatSync(path.join(teamDir, 'task-1.json')).isSymbolicLink());
  assert.match(fs.readFileSync(victim, 'utf8'), /VICTIM SECRET/);
});

test('inside_root_leaf_symlink_still_refused', (t) => {
  const root = scratch(t);
  const state = path.join(root, 'state');
  const teamDir = path.join(state, 'tasks', 'team');
  fs.mkdirSync(teamDir, { recursive: true });
  const insideVictim = path.join(state, 'tasks', 'inside-victim.json');
  putRaw(insideVictim, task('task-1', { subject: 'INSIDE VICTIM' }));
  fs.symlinkSync(insideVictim, path.join(teamDir, 'task-1.json'));
  assert.throws(() => readStateFile(state, ['tasks', 'team', 'task-1.json']), (e) => e.code === MIRROR_SYMLINKED_COMPONENT && isStatePathRefusal(e));
  assert.deepEqual(readTaskFile(state, 'team', 'task-1', logger()), {});
  assert.match(fs.readFileSync(insideVictim, 'utf8'), /INSIDE VICTIM/);
});

test('symlinked_parent_refused', (t) => {
  const root = scratch(t);
  const state = path.join(root, 'state');
  const outside = path.join(root, 'outside');
  fs.mkdirSync(outside, { recursive: true, mode: 0o755 });
  fs.chmodSync(outside, 0o755);
  putRaw(path.join(outside, 'team', 'task-1.json'), task('task-1', { subject: 'OUTSIDE' }));
  fs.mkdirSync(state, { recursive: true });
  fs.symlinkSync(outside, path.join(state, 'tasks'));
  const log = logger();
  assert.deepEqual(readTaskFile(state, 'team', 'task-1', log), {});
  assert.equal(log.warnings.length, 1);
  assert.match(log.warnings[0], /MIRROR_SYMLINKED_COMPONENT/);
  assert.throws(() => readStateText(state, ['tasks', 'team', 'task-1.json']), (e) => e.code === MIRROR_SYMLINKED_COMPONENT);
  assert.throws(() => readStateDirectory(state, ['tasks', 'team']), (e) => e.code === MIRROR_SYMLINKED_COMPONENT);
  assert.throws(() => writeTaskFile(state, 'team', task('task-1')), (e) => e.code === MIRROR_SYMLINKED_COMPONENT);
  assert.equal(fs.lstatSync(path.join(state, 'tasks')).isSymbolicLink(), true);
  assert.equal(fs.statSync(outside).mode & 0o777, 0o755);
  assert.deepEqual(fs.readdirSync(path.join(outside, 'team')), ['task-1.json']);
  assert.deepEqual(JSON.parse(fs.readFileSync(path.join(outside, 'team', 'task-1.json'), 'utf8')), task('task-1', { subject: 'OUTSIDE' }));
  removeTaskFile(state, 'team', 'task-1');
  assert.equal(fs.existsSync(path.join(outside, 'team', 'task-1.json')), true);
});

test('dangling_and_nonregular_refused', (t) => {
  const root = scratch(t);
  const state = path.join(root, 'state');
  const teamDir = path.join(state, 'tasks', 'team');
  fs.mkdirSync(teamDir, { recursive: true });
  fs.symlinkSync(path.join(root, 'does-not-exist'), path.join(teamDir, 'task-1.json'));
  assert.deepEqual(readTaskFile(state, 'team', 'task-1', logger()), {});
  assert.throws(() => readStateFile(state, ['tasks', 'team', 'task-1.json']), (e) => e.code === MIRROR_SYMLINKED_COMPONENT);
  fs.mkdirSync(path.join(teamDir, 'task-2.json'));
  assert.deepEqual(readTaskFile(state, 'team', 'task-2', logger()), {});
  assert.throws(() => readStateFile(state, ['tasks', 'team', 'task-2.json']), (e) => e.code === STATE_PATH_UNSAFE);
  assert.throws(() => stateEntryExists(state, ['tasks', 'team', 'task-2.json']), (e) => e.code === STATE_PATH_UNSAFE);
  assert.deepEqual(readTaskFile(state, 'team', 'missing', logger()), {});
  assert.equal(stateEntryExists(state, ['tasks', 'team', 'missing.json']), false);
});

test('root_alias_allowed_leaf_below_refused', (t) => {
  const root = scratch(t);
  const real = path.join(root, 'real-state');
  fs.mkdirSync(real, { recursive: true });
  const alias = path.join(root, 'alias-state');
  fs.symlinkSync(real, alias);
  const file = writeTaskFile(alias, 'team', task('task-1'));
  assert.equal(file, path.join(alias, 'tasks', 'team', 'task-1.json'));
  const realFile = path.join(real, 'tasks', 'team', 'task-1.json');
  assert.equal(fs.statSync(realFile).mode & 0o777, 0o600);
  assert.equal(fs.statSync(path.dirname(realFile)).mode & 0o777, 0o700);
  assert.equal(readTaskFile(alias, 'team', 'task-1').subject, 'Subject task-1');
  const victim = path.join(root, 'victim.json');
  putRaw(victim, task('task-2', { subject: 'VICTIM' }));
  fs.symlinkSync(victim, path.join(real, 'tasks', 'team', 'task-2.json'));
  assert.deepEqual(readTaskFile(alias, 'team', 'task-2', logger()), {});
  assert.throws(() => writeTaskFile(alias, 'team', task('task-2')), (e) => e.code === MIRROR_SYMLINKED_COMPONENT);
  assert.match(fs.readFileSync(victim, 'utf8'), /VICTIM/);
  assert.equal(fs.readFileSync(realFile, 'utf8').includes('Subject task-1'), true);
});

test('remove_keeps_victim_bytes', (t) => {
  const root = scratch(t);
  const state = path.join(root, 'state');
  const teamDir = tasksDirectory(state, 'team');
  fs.mkdirSync(teamDir, { recursive: true });
  const victim = path.join(root, 'victim.json');
  putRaw(victim, '{"victim":"keep-these-bytes"}\n');
  fs.symlinkSync(victim, path.join(teamDir, 'task-1.json'));
  assert.throws(() => removeStateFile(state, ['tasks', 'team', 'task-1.json']), (e) => e.code === MIRROR_SYMLINKED_COMPONENT);
  removeTaskFile(state, 'team', 'task-1');
  assert.equal(fs.readFileSync(victim, 'utf8'), '{"victim":"keep-these-bytes"}\n');
  assert.equal(fs.lstatSync(path.join(teamDir, 'task-1.json')).isSymbolicLink(), true);
  writeTaskFile(state, 'team', task('task-2'));
  const realFile = path.join(teamDir, 'task-2.json');
  const victim2 = path.join(root, 'victim2.json');
  putRaw(victim2, 'outside');
  fs.symlinkSync(victim2, path.join(teamDir, 'task-3.json'));
  assert.throws(() => removeStateFile(state, ['tasks', 'team', 'task-3.json']), (e) => e.code === MIRROR_SYMLINKED_COMPONENT);
  assert.equal(fs.readFileSync(victim2, 'utf8'), 'outside');
  assert.equal(removeStateFile(state, ['tasks', 'team', 'task-2.json']), true);
  assert.equal(fs.existsSync(realFile), false);
});

test('write_refusal_outside_unchanged', (t) => {
  const root = scratch(t);
  const state = path.join(root, 'state');
  const teamDir = path.join(state, 'tasks', 'team');
  fs.mkdirSync(teamDir, { recursive: true, mode: 0o755 });
  const victim = path.join(root, 'victim.json');
  putRaw(victim, 'ORIGINAL-VICTIM');
  fs.chmodSync(victim, 0o644);
  fs.symlinkSync(victim, path.join(teamDir, 'task-1.json'));
  assert.throws(() => writeTaskFile(state, 'team', task('task-1')), (e) => e.code === MIRROR_SYMLINKED_COMPONENT);
  assert.equal(fs.readFileSync(victim, 'utf8'), 'ORIGINAL-VICTIM');
  assert.equal(fs.statSync(victim).mode & 0o777, 0o644);
  assert.equal(fs.lstatSync(path.join(teamDir, 'task-1.json')).isSymbolicLink(), true);
  assert.deepEqual(fs.readdirSync(teamDir), ['task-1.json']);
  // A planted temp symlink is never followed or truncated.
  const clean = path.join(root, 'clean-state');
  const badTemp = path.join(root, 'bad-temp');
  putRaw(badTemp, 'TEMP-VICTIM');
  assert.throws(() => (() => {
    fs.mkdirSync(path.join(clean, 'tasks', 'team'), { recursive: true });
    fs.symlinkSync(badTemp, path.join(clean, 'tasks', 'team', 'task-9.json.tmp-planted'));
    writeStateFileAtomic(clean, ['tasks', 'team', 'task-9.json'], 'new', { temporarySuffix: '.tmp-planted' });
  })(), (e) => e.code === 'EEXIST');
  assert.equal(fs.readFileSync(badTemp, 'utf8'), 'TEMP-VICTIM');
  assert.equal(fs.existsSync(path.join(clean, 'tasks', 'team', 'task-9.json')), false);
  assert.equal(fs.lstatSync(path.join(clean, 'tasks', 'team', 'task-9.json.tmp-planted')).isSymbolicLink(), true);
});

test('derived_blocks_symlink_sibling_blocked', (t) => {
  const root = scratch(t);
  const state = path.join(root, 'state');
  writeTaskFile(state, 'team', task('task-1'));
  writeTaskFile(state, 'team', task('task-3', { blockedBy: ['task-1'] }));
  const victim = path.join(root, 'victim-sibling.json');
  putRaw(victim, task('task-2', { blockedBy: ['task-1'] }));
  const teamDir = tasksDirectory(state, 'team');
  fs.symlinkSync(victim, path.join(teamDir, 'task-2.json'));
  writeTaskFile(state, 'team', task('task-1', { subject: 'updated' }));
  const written = JSON.parse(fs.readFileSync(path.join(teamDir, 'task-1.json'), 'utf8'));
  assert.deepEqual(written.blocks, ['task-3']);
  assert.match(fs.readFileSync(victim, 'utf8'), /task-2/);
  assert.equal(fs.lstatSync(path.join(teamDir, 'task-2.json')).isSymbolicLink(), true);
});

test('R17: compact temp fallback publishes and replaces a legal 255-byte leaf', (t) => {
  const root = scratch(t);
  const state = path.join(root, 'state');
  const leaf = 'a'.repeat(250) + '.json';
  assert.equal(Buffer.byteLength(leaf), 255);
  const target = writeStateFileAtomic(state, ['confined', leaf], 'first complete value');
  const directory = path.join(state, 'confined');
  assert.equal(target, path.join(fs.realpathSync(state), 'confined', leaf), 'the returned path is the canonical real directory');
  assert.equal(fs.readFileSync(target, 'utf8'), 'first complete value');
  assert.equal(readStateText(state, ['confined', leaf]), 'first complete value');
  assert.equal(fs.lstatSync(target).isFile(), true);
  assert.equal(fs.lstatSync(target).isSymbolicLink(), false);
  assert.equal(fs.statSync(target).mode & 0o777, 0o600);
  assert.equal(fs.statSync(directory).mode & 0o777, 0o700);
  assert.deepEqual(fs.readdirSync(directory), [leaf], 'no compact temp remains after publication');

  const replaced = writeStateFileAtomic(state, ['confined', leaf], 'second complete value');
  assert.equal(replaced, target);
  assert.equal(fs.readFileSync(target, 'utf8'), 'second complete value');
  assert.equal(fs.lstatSync(target).isSymbolicLink(), false);
  assert.equal(fs.statSync(target).mode & 0o777, 0o600);
  assert.deepEqual(fs.readdirSync(directory), [leaf], 'no compact temp remains after replacement');
});

test('R20b: a directory at the maximum-length leaf is refused at preflight as typed STATE_PATH_UNSAFE without temp creation', (t) => {
  const root = scratch(t);
  const state = path.join(root, 'state');
  const directory = path.join(state, 'confined');
  const leaf = 'z'.repeat(250) + '.json';
  const target = path.join(directory, leaf);
  fs.mkdirSync(target, { recursive: true, mode: 0o700 });
  fs.chmodSync(target, 0o700);
  const canonicalTarget = path.join(fs.realpathSync(directory), leaf);
  const beforeDirectory = fs.lstatSync(target);
  let refusal;
  assert.throws(
    () => writeStateFileAtomic(state, ['confined', leaf], 'must not replace a directory'),
    (error) => {
      refusal = error;
      return error instanceof StatePathError;
    },
  );
  assert.equal(refusal.code, STATE_PATH_UNSAFE);
  assert.equal(refusal.path, canonicalTarget, 'refusal names the canonical target leaf');
  assert.match(refusal.message, /state leaf is not a regular file/);
  assert.equal(refusal.cause, undefined, 'preflight refusal creates no temp and surfaces no native rename failure');
  const afterDirectory = fs.lstatSync(target);
  assert.equal(afterDirectory.isDirectory(), true);
  assert.equal(afterDirectory.ino, beforeDirectory.ino);
  assert.equal(afterDirectory.mtimeMs, beforeDirectory.mtimeMs, 'directory metadata is untouched');
  assert.equal(afterDirectory.mode & 0o777, 0o700);
  assert.deepEqual(fs.readdirSync(target), [], 'the existing directory stays empty and is not a publication container');
  assert.deepEqual(fs.readdirSync(directory), [leaf], 'refusal happens before any compact temp is created');
  for (const [operation, read] of [
    ['read', () => readStateFile(state, ['confined', leaf])],
    ['existence', () => stateEntryExists(state, ['confined', leaf])],
    ['remove', () => removeStateFile(state, ['confined', leaf])],
  ]) {
    assert.throws(read, (error) => {
      assert.ok(error instanceof StatePathError, operation + ' uses typed refusal');
      assert.equal(error.code, STATE_PATH_UNSAFE, operation + ' uses STATE_PATH_UNSAFE');
      assert.equal(error.path, canonicalTarget, operation + ' names canonical leaf');
      return true;
    }, operation + ' refuses the same directory leaf');
  }
  assert.deepEqual(fs.readdirSync(target), [], 'reads and a refused remove leave the directory empty and intact');
  assert.equal(fs.lstatSync(target).ino, beforeDirectory.ino);
  assert.equal(fs.lstatSync(target).mode & 0o777, 0o700);
  assert.deepEqual(fs.readdirSync(directory), [leaf]);
});

test('R20b: a normal-length existing directory leaf is refused typed at preflight and never chmodded or replaced', (t) => {
  const root = scratch(t);
  const state = path.join(root, 'state');
  const segments = ['teams', 't1', 'config.json'];
  const target = path.join(state, 'teams', 't1', 'config.json');
  const sentinelName = 'existing-entry.txt';
  const sentinel = path.join(target, sentinelName);
  fs.mkdirSync(target, { recursive: true, mode: 0o700 });
  fs.chmodSync(target, 0o750);
  fs.writeFileSync(sentinel, 'ORIGINAL DIRECTORY CONTENT');
  fs.chmodSync(sentinel, 0o640);
  const canonicalTarget = path.join(fs.realpathSync(path.dirname(target)), 'config.json');
  const beforeDirectory = fs.lstatSync(target);
  let refusal;
  assert.throws(
    () => writeStateFileAtomic(state, segments, 'must not replace a normal-length directory'),
    (error) => {
      refusal = error;
      return error instanceof StatePathError;
    },
  );
  assert.equal(refusal.code, STATE_PATH_UNSAFE);
  assert.equal(refusal.path, canonicalTarget);
  assert.match(refusal.message, /state leaf is not a regular file/);
  assert.equal(refusal.cause, undefined);
  const afterDirectory = fs.lstatSync(target);
  assert.equal(afterDirectory.isDirectory(), true);
  assert.equal(afterDirectory.ino, beforeDirectory.ino);
  assert.equal(afterDirectory.mtimeMs, beforeDirectory.mtimeMs);
  assert.equal(afterDirectory.mode & 0o777, 0o750, 'the existing directory mode is not tightened or otherwise chmodded');
  assert.deepEqual(fs.readdirSync(target), [sentinelName]);
  assert.equal(fs.readFileSync(sentinel, 'utf8'), 'ORIGINAL DIRECTORY CONTENT');
  assert.equal(fs.statSync(sentinel).mode & 0o777, 0o640);
  assert.deepEqual(fs.readdirSync(path.dirname(target)), ['config.json'], 'no normal temp was created or left behind');
  assert.equal(fs.readFileSync(path.join(state, 'teams', 't1', 'config.json', sentinelName), 'utf8'), 'ORIGINAL DIRECTORY CONTENT');
  assert.throws(() => readStateText(state, segments), (error) => error instanceof StatePathError && error.code === STATE_PATH_UNSAFE);
  assert.throws(() => removeStateFile(state, segments), (error) => error instanceof StatePathError && error.code === STATE_PATH_UNSAFE);
  assert.equal(fs.lstatSync(target).isDirectory(), true);
  assert.equal(fs.readFileSync(sentinel, 'utf8'), 'ORIGINAL DIRECTORY CONTENT');
});

test('R17: compact temp collisions refuse deterministically and never touch planted entries', (t) => {
  const root = scratch(t);
  const moduleUrl = new URL('../lib/state_paths.js', import.meta.url).href;
  const probe = [
    "import assert from 'node:assert/strict';",
    "import crypto from 'node:crypto';",
    "import fs from 'node:fs';",
    "import path from 'node:path';",
    "const { StatePathError, STATE_PATH_UNSAFE, writeStateFileAtomic } = await import(process.env.PACT_STATE_PATHS_URL);",
    "const root = process.env.PACT_R17_COLLISION_ROOT;",
    "const leaf = 'b'.repeat(250) + '.json';",
    "const token = '0123456789abcdef0123456789abcdef';",
    "assert.equal(typeof crypto.randomBytes, 'function');",
    "crypto.randomBytes = (size) => {",
    "  assert.equal(size, 16, 'the compact fallback requests 128 bits of randomness');",
    "  return Buffer.from(token, 'hex');",
    "};",
    "const victim = path.join(root, 'victim');",
    "fs.writeFileSync(victim, 'KEEP-THIS-VICTIM');",
    "fs.chmodSync(victim, 0o644);",
    "const victimMode = fs.statSync(victim).mode & 0o777;",
    "",
    "const stateLink = path.join(root, 'state-link');",
    "const dirLink = path.join(stateLink, 'confined');",
    "fs.mkdirSync(dirLink, { recursive: true, mode: 0o700 });",
    "const linkName = '.pact-dsh-atomic-' + process.pid + '-1-' + token + '.tmp';",
    "const plantedLink = path.join(dirLink, linkName);",
    "fs.symlinkSync(victim, plantedLink);",
    "let linkError;",
    "assert.throws(",
    "  () => writeStateFileAtomic(stateLink, ['confined', leaf], 'not published'),",
    "  (error) => { linkError = error; return error instanceof StatePathError; },",
    ");",
    "assert.equal(linkError.code, STATE_PATH_UNSAFE);",
    "assert.equal(linkError.path, path.join(fs.realpathSync(dirLink), linkName), 'the refusal names the canonical planted temp');",
    "assert.equal(linkError.cause?.code, 'EEXIST');",
    "assert.equal(fs.readFileSync(victim, 'utf8'), 'KEEP-THIS-VICTIM');",
    "assert.equal(fs.statSync(victim).mode & 0o777, victimMode);",
    "assert.equal(fs.lstatSync(plantedLink).isSymbolicLink(), true);",
    "assert.equal(fs.existsSync(path.join(dirLink, leaf)), false);",
    "assert.deepEqual(fs.readdirSync(dirLink), [linkName], 'no retry, cleanup, or publication touched the planted symlink');",
    "",
    "const stateFile = path.join(root, 'state-file');",
    "const dirFile = path.join(stateFile, 'confined');",
    "fs.mkdirSync(dirFile, { recursive: true, mode: 0o700 });",
    "const fileName = '.pact-dsh-atomic-' + process.pid + '-2-' + token + '.tmp';",
    "const plantedFile = path.join(dirFile, fileName);",
    "fs.writeFileSync(plantedFile, 'OTHER WRITER BYTES');",
    "fs.chmodSync(plantedFile, 0o640);",
    "let fileError;",
    "assert.throws(",
    "  () => writeStateFileAtomic(stateFile, ['confined', leaf], 'not published'),",
    "  (error) => { fileError = error; return error instanceof StatePathError; },",
    ");",
    "assert.equal(fileError.code, STATE_PATH_UNSAFE);",
    "assert.equal(fileError.path, path.join(fs.realpathSync(dirFile), fileName), 'the refusal names the canonical planted temp');",
    "assert.equal(fileError.cause?.code, 'EEXIST');",
    "assert.equal(fs.readFileSync(plantedFile, 'utf8'), 'OTHER WRITER BYTES');",
    "assert.equal(fs.statSync(plantedFile).mode & 0o777, 0o640);",
    "assert.equal(fs.existsSync(path.join(dirFile, leaf)), false);",
    "assert.deepEqual(fs.readdirSync(dirFile), [fileName], 'an unowned compact temp survives the refusal');",
  ].join('\n');
  execFileSync(process.execPath, ['--input-type=module', '-e', probe], {
    encoding: 'utf8',
    env: { ...process.env, PACT_STATE_PATHS_URL: moduleUrl, PACT_R17_COLLISION_ROOT: root },
  });
});

test('R20b: directory substituted after fsync is refused by the second leaf check with owned compact-temp cleanup', (t) => {
  const root = scratch(t);
  const state = path.join(root, 'state');
  const parent = path.join(state, 'confined');
  const leaf = 'c'.repeat(250) + '.json';
  const segments = ['confined', leaf];
  const target = path.join(parent, leaf);
  const sentinelName = 'keep.txt';
  let refusal;
  let fsyncCalls = 0;
  let renameCalls = 0;
  const realFsyncSync = fs.fsyncSync;
  const realRenameSync = fs.renameSync;
  try {
    fs.renameSync = (...args) => {
      renameCalls += 1;
      return realRenameSync(...args);
    };
    fs.fsyncSync = (fd) => {
      const result = realFsyncSync(fd);
      fsyncCalls += 1;
      if (fsyncCalls === 1) {
        // Simulate another same-uid actor creating the leaf directory after
        // the writer's first check and while its compact temp is being synced.
        fs.mkdirSync(target, { mode: 0o700 });
        fs.chmodSync(target, 0o700);
        fs.writeFileSync(path.join(target, sentinelName), 'DIRECTORY APPEARED AFTER FSYNC');
        fs.chmodSync(path.join(target, sentinelName), 0o640);
      }
      return result;
    };
    syncBuiltinESMExports();
    assert.throws(
      () => writeStateFileAtomic(state, segments, 'must not publish over a directory'),
      (error) => {
        refusal = error;
        return error instanceof StatePathError;
      },
    );
  } finally {
    fs.fsyncSync = realFsyncSync;
    fs.renameSync = realRenameSync;
    syncBuiltinESMExports();
  }
  assert.equal(fsyncCalls, 1, 'the compact temporary was written and fsync\'d before the target became a directory');
  assert.equal(renameCalls, 0, 'the second existing-leaf check refused before rename was attempted');
  const canonicalParent = fs.realpathSync(parent);
  const canonicalTarget = path.join(canonicalParent, leaf);
  assert.ok(refusal instanceof StatePathError);
  assert.equal(refusal.code, STATE_PATH_UNSAFE);
  assert.equal(refusal.path, canonicalTarget);
  assert.match(refusal.message, /state leaf is not a regular file/);
  assert.equal(refusal.cause, undefined, 'typed second-check refusal is not native rename normalization');
  const targetStat = fs.lstatSync(target);
  assert.equal(targetStat.isDirectory(), true);
  assert.equal(targetStat.mode & 0o777, 0o700);
  assert.deepEqual(fs.readdirSync(target), [sentinelName]);
  assert.equal(fs.readFileSync(path.join(target, sentinelName), 'utf8'), 'DIRECTORY APPEARED AFTER FSYNC');
  assert.equal(fs.statSync(path.join(target, sentinelName)).mode & 0o777, 0o640);
  assert.deepEqual(fs.readdirSync(parent), [leaf], 'the owned compact temp was unlinked and the directory remains');
  assert.throws(
    () => readStateFile(state, segments),
    (error) => error instanceof StatePathError && error.code === STATE_PATH_UNSAFE && error.path === canonicalTarget,
  );
  assert.equal(fs.lstatSync(target).isDirectory(), true);
});

test('R20b: directory substituted after the final check makes native rename EISDIR, normalized to typed refusal and cleaned', (t) => {
  const root = scratch(t);
  const state = path.join(root, 'state');
  const parent = path.join(state, 'confined');
  const leaf = 'race-leaf.json';
  const segments = ['confined', leaf];
  const target = path.join(parent, leaf);
  const sentinelName = 'racing-sentinel.txt';
  let refusal;
  let nativeError;
  let observedDestination;
  let renameCalls = 0;
  const realRenameSync = fs.renameSync;
  try {
    fs.renameSync = (source, destination) => {
      renameCalls += 1;
      observedDestination = destination;
      if (renameCalls === 1) {
        // Both point-in-time checks already approved the absent target. Make a
        // directory appear immediately before invoking the real native rename.
        fs.mkdirSync(destination, { mode: 0o700 });
        fs.chmodSync(destination, 0o700);
        fs.writeFileSync(path.join(destination, sentinelName), 'RACING DIRECTORY CONTENT');
        fs.chmodSync(path.join(destination, sentinelName), 0o640);
      }
      try {
        return realRenameSync(source, destination);
      } catch (error) {
        nativeError = error;
        throw error;
      }
    };
    syncBuiltinESMExports();
    assert.throws(
      () => writeStateFileAtomic(state, segments, 'must not publish over a racing directory'),
      (error) => {
        refusal = error;
        return error instanceof StatePathError;
      },
    );
  } finally {
    fs.renameSync = realRenameSync;
    syncBuiltinESMExports();
  }
  assert.equal(renameCalls, 1, 'publication reached real rename only after crossing both existing-leaf checks');
  const canonicalParent = fs.realpathSync(parent);
  const canonicalTarget = path.join(canonicalParent, leaf);
  assert.equal(observedDestination, canonicalTarget);
  assert.ok(nativeError instanceof Error);
  assert.equal(nativeError instanceof StatePathError, false, 'the underlying rename failed with a native error');
  assert.equal(nativeError.code, 'EISDIR');
  assert.equal(nativeError.syscall, 'rename');
  assert.ok(refusal instanceof StatePathError);
  assert.equal(refusal.code, STATE_PATH_UNSAFE);
  assert.equal(refusal.path, canonicalTarget);
  assert.equal(refusal.message, 'pact-dsh: state leaf is not a regular file: ' + canonicalTarget);
  assert.equal(refusal.cause, nativeError, 'the original native EISDIR failure is preserved as cause');
  const targetStat = fs.lstatSync(target);
  assert.equal(targetStat.isDirectory(), true);
  assert.equal(targetStat.mode & 0o777, 0o700);
  assert.deepEqual(fs.readdirSync(target), [sentinelName]);
  assert.equal(fs.readFileSync(path.join(target, sentinelName), 'utf8'), 'RACING DIRECTORY CONTENT');
  assert.equal(fs.statSync(path.join(target, sentinelName)).mode & 0o777, 0o640);
  assert.deepEqual(fs.readdirSync(parent), [leaf], 'the owned temporary was unlinked after native rename failed');
  for (const operation of [
    () => readStateFile(state, segments),
    () => removeStateFile(state, segments),
  ]) {
    assert.throws(
      operation,
      (error) => error instanceof StatePathError && error.code === STATE_PATH_UNSAFE && error.path === canonicalTarget,
    );
  }
  assert.equal(fs.readFileSync(path.join(target, sentinelName), 'utf8'), 'RACING DIRECTORY CONTENT');
  assert.deepEqual(fs.readdirSync(parent), [leaf]);
});

test('R20b: unrelated rename failures propagate unchanged and only this call\'s temp is cleaned', (t) => {
  const root = scratch(t);
  const realRenameSync = fs.renameSync;
  for (const code of ['ENOSPC', 'EACCES', 'EPERM', 'EXDEV', 'EBUSY', 'ENOTDIR', 'ENOTEMPTY']) {
    const state = path.join(root, 'state-' + code);
    const leaf = 'unrelated.json';
    const segments = ['confined', leaf];
    let injected;
    let caught;
    let renameCalls = 0;
    try {
      fs.renameSync = () => {
        renameCalls += 1;
        injected = new Error('injected ' + code + ' during rename');
        injected.code = code;
        injected.syscall = 'rename';
        throw injected;
      };
      syncBuiltinESMExports();
      assert.throws(
        () => writeStateFileAtomic(state, segments, 'must not publish on unrelated rename failure'),
        (error) => {
          caught = error;
          return true;
        },
      );
    } finally {
      fs.renameSync = realRenameSync;
      syncBuiltinESMExports();
    }
    assert.equal(renameCalls, 1);
    assert.equal(caught, injected, code + ' is rethrown as the original error object');
    assert.equal(caught instanceof StatePathError, false, code + ' is not promoted to a typed path refusal');
    assert.equal(caught.code, code);
    assert.equal(caught.syscall, 'rename');
    assert.equal(fs.existsSync(path.join(state, 'confined', leaf)), false, 'no target was published');
    assert.deepEqual(fs.readdirSync(path.join(state, 'confined')), [], 'the temp created by this call was unlinked');
  }
});
