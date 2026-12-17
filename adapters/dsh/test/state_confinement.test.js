import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {
  MIRROR_SYMLINKED_COMPONENT, STATE_PATH_UNSAFE, isStatePathRefusal,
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
