import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';

import * as tasks from '../lib/tasks.js';

const TEAM = 'session-9e8b24c7';

function fixture() {
  return fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-tasks-'));
}

function teamDirectory(stateRoot, team = TEAM) {
  return path.join(stateRoot, 'tasks', team);
}

// This must be the first write in this process so the temp name is the
// predictable .tmp-<pid>-1 the attacker would plant.
test('writeTaskFile refuses a planted temp symlink and never writes the victim', () => {
  const stateRoot = fixture();
  try {
    const directory = teamDirectory(stateRoot);
    fs.mkdirSync(directory, { recursive: true });
    const victim = path.join(stateRoot, 'victim.txt');
    fs.writeFileSync(victim, 'ORIGINAL');
    const planted = path.join(directory, 'task-1.json.tmp-' + process.pid + '-1');
    fs.symlinkSync(victim, planted);

    assert.throws(
      () => tasks.writeTaskFile(stateRoot, TEAM, { id: 'task-1', status: 'pending' }),
      (error) => error?.code === 'EEXIST',
      'O_EXCL must refuse the occupied temp path',
    );
    assert.equal(fs.readFileSync(victim, 'utf8'), 'ORIGINAL');
    // The planted link is not ours: the failed write must not remove or follow it.
    assert.equal(fs.lstatSync(planted).isSymbolicLink(), true);
    assert.equal(fs.existsSync(path.join(directory, 'task-1.json')), false);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('writeTaskFile refuses to replace a symlinked task file', () => {
  const stateRoot = fixture();
  try {
    const directory = teamDirectory(stateRoot);
    fs.mkdirSync(directory, { recursive: true });
    const victim = path.join(stateRoot, 'victim-2.txt');
    fs.writeFileSync(victim, 'ORIGINAL2');
    const target = path.join(directory, 'task-2.json');
    fs.symlinkSync(victim, target);

    assert.throws(
      () => tasks.writeTaskFile(stateRoot, TEAM, { id: 'task-2', status: 'pending' }),
      /symlinked task file/,
    );
    assert.equal(fs.readFileSync(victim, 'utf8'), 'ORIGINAL2');
    assert.equal(fs.lstatSync(target).isSymbolicLink(), true);
    assert.deepEqual(
      fs.readdirSync(directory).filter((name) => name.includes('.tmp-')),
      [],
      'the refused write must clean its temp sidecar',
    );
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('the mirror rejects unsafe task ids and team names by allowlist', () => {
  const stateRoot = fixture();
  try {
    for (const id of ['../escape', 'bad\nid', 'a/b', 'a\\b', '.', '..', '', 'sp ace']) {
      assert.throws(
        () => tasks.writeTaskFile(stateRoot, TEAM, { id }),
        TypeError,
        'id ' + JSON.stringify(id) + ' must be refused',
      );
    }
    assert.throws(() => tasks.tasksDirectory(stateRoot, '../team'), TypeError);
    assert.throws(() => tasks.tasksDirectory(stateRoot, ''), TypeError);
    assert.throws(() => tasks.tasksDirectory('', TEAM), TypeError);
    assert.throws(() => tasks.tasksDirectory('   ', TEAM), TypeError);
    assert.equal(fs.existsSync(path.join(stateRoot, 'escape.json')), false);
    assert.equal(fs.existsSync(path.join(stateRoot, 'tasks', 'escape.json')), false);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('writeTaskFile tightens a pre-existing team directory to 0700', () => {
  const stateRoot = fixture();
  try {
    const directory = teamDirectory(stateRoot);
    fs.mkdirSync(directory, { recursive: true, mode: 0o755 });
    fs.chmodSync(directory, 0o755);
    tasks.writeTaskFile(stateRoot, TEAM, { id: 'task-3', status: 'pending' });
    assert.equal(fs.statSync(directory).mode & 0o777, 0o700);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('a failed rename cleans the temp sidecar', () => {
  const stateRoot = fixture();
  try {
    const directory = teamDirectory(stateRoot);
    fs.mkdirSync(directory, { recursive: true });
    // A directory at the target path makes renameSync fail after the temp file
    // has been written.
    fs.mkdirSync(path.join(directory, 'task-4.json'));
    assert.throws(() => tasks.writeTaskFile(stateRoot, TEAM, { id: 'task-4', status: 'pending' }));
    assert.deepEqual(fs.readdirSync(directory).filter((name) => name.includes('.tmp-')), []);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('blocks are derived from the team dependency graph', () => {
  const stateRoot = fixture();
  try {
    tasks.writeTaskFile(stateRoot, TEAM, { id: 'task-1', subject: 'teachback gate', status: 'in_progress' });
    // B and C are blocked by A, so A blocks B and C. DSH carries only blockedBy.
    tasks.writeTaskFile(stateRoot, TEAM, {
      id: 'task-2',
      subject: 'work task B',
      status: 'in_progress',
      blockedBy: ['task-1'],
    });
    tasks.writeTaskFile(stateRoot, TEAM, {
      id: 'task-3',
      subject: 'work task C',
      status: 'in_progress',
      blockedBy: ['task-1'],
    });
    assert.deepEqual(tasks.readTaskFile(stateRoot, TEAM, 'task-2').blocks, []);
    // A's blocks are refreshed on A's next write — which is the same write the
    // vendored gate reads after a teachback submission on A.
    tasks.writeTaskFile(stateRoot, TEAM, { id: 'task-1', subject: 'teachback gate', status: 'in_progress' });
    assert.deepEqual(tasks.readTaskFile(stateRoot, TEAM, 'task-1').blocks, ['task-2', 'task-3']);
    assert.deepEqual(tasks.readTaskFile(stateRoot, TEAM, 'task-2').blocks, []);

    tasks.removeTaskFile(stateRoot, TEAM, 'task-2');
    tasks.writeTaskFile(stateRoot, TEAM, { id: 'task-1', subject: 'teachback gate', status: 'in_progress' });
    assert.deepEqual(tasks.readTaskFile(stateRoot, TEAM, 'task-1').blocks, ['task-3']);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('a corrupt mirror reads as {} once and a board rewrite repairs it', () => {
  const stateRoot = fixture();
  const warnings = [];
  const logger = { warn: (message) => warnings.push(String(message)) };
  try {
    const directory = teamDirectory(stateRoot);
    fs.mkdirSync(directory, { recursive: true });
    fs.writeFileSync(path.join(directory, 'task-5.json'), '{ not json');
    assert.deepEqual(tasks.readTaskFile(stateRoot, TEAM, 'task-5', logger), {});
    assert.deepEqual(tasks.readTaskFile(stateRoot, TEAM, 'task-5', logger), {});
    assert.equal(warnings.length, 1, 'one warning per unreadable file, not one per read');
    const claim = tasks.claimCompletion(
      stateRoot,
      TEAM,
      {
        id: 'task-5',
        subject: 'repaired',
        description: 'd',
        status: 'completed',
        ownerName: 'architect',
        blockedBy: [],
        writeScopes: [],
        revision: 2,
      },
      logger,
    );
    assert.equal(claim.transitioned, true);
    const repaired = tasks.readTaskFile(stateRoot, TEAM, 'task-5');
    assert.equal(repaired.status, 'completed');
    assert.equal(repaired.subject, 'repaired');
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('mergeMetadata keeps dangerous keys as own data and never pollutes prototypes', () => {
  const patch = JSON.parse(
    '{"__proto__":{"polluted":true},"constructor":{"x":1},"prototype":{"y":2},"handoff":{"produced":"x"}}',
  );
  const merged = tasks.mergeMetadata({}, patch);
  assert.equal(Object.prototype.polluted, undefined);
  assert.equal(Object.getPrototypeOf(merged), Object.prototype);
  assert.equal(Object.prototype.hasOwnProperty.call(merged, '__proto__'), true);
  assert.equal(merged.__proto__.polluted, true);
  assert.equal(merged.handoff.produced, 'x');
  const roundTripped = JSON.parse(JSON.stringify(merged));
  assert.equal(roundTripped.__proto__.polluted, true);
  assert.equal(roundTripped.constructor.x, 1);
  assert.equal(roundTripped.prototype.y, 2);

  const cleared = tasks.mergeMetadata(merged, JSON.parse('{"__proto__":null}'));
  assert.equal(Object.prototype.hasOwnProperty.call(cleared, '__proto__'), false);
  assert.equal(Object.getPrototypeOf(cleared), Object.prototype);
  assert.equal(cleared.handoff.produced, 'x');
});
