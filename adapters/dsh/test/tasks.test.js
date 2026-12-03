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

// --- G-35: the two P1 review probes (NEW-1 symlinked component, NEW-2 depth) ---

// NEW-2's probe depth: a handoff this deep made the bridge's recursive
// canonicalJson (index.js:695-708, called from handoffChanged at :978) throw
// RangeError only AFTER writeTaskFile had already replaced the mirror. Plain
// JSON.stringify survives it, so the 1 MiB check cannot catch it.
const PROBE_DEPTH = 4000;

// Exactly `depth` nested containers, terminating in a primitive leaf.
function containerChain(depth) {
  let value = { leaf: 1 };
  for (let level = 1; level < depth; level += 1) value = { a: value };
  return value;
}

// A metadata object whose deepest container chain is exactly `depth`
// containers; the metadata object itself counts as the first one.
function metadataAtDepth(depth) {
  return { handoff: containerChain(depth - 1) };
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

// --- G-35: negative tests reproducing the P1 review probes ---

test('writeTaskFile refuses a symlinked tasks component and never touches the victim directory', () => {
  const stateRoot = fixture();
  try {
    const victim = path.join(stateRoot, 'victim-tasks');
    fs.mkdirSync(victim, { mode: 0o755 });
    fs.chmodSync(victim, 0o755);
    fs.symlinkSync(victim, path.join(stateRoot, 'tasks'));

    assert.throws(
      () => tasks.writeTaskFile(stateRoot, TEAM, { id: 'task-1', status: 'pending' }),
      (error) => error?.code === 'MIRROR_SYMLINKED_COMPONENT',
      'a symlinked tasks component must refuse before any write',
    );
    assert.equal(fs.existsSync(path.join(victim, TEAM)), false, 'nothing may be created inside the victim');
    assert.equal(fs.statSync(victim).mode & 0o777, 0o755, 'the victim directory mode must not change');
    assert.equal(fs.lstatSync(path.join(stateRoot, 'tasks')).isSymbolicLink(), true);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('writeTaskFile refuses a symlinked team-directory component and never touches the victim directory', () => {
  const stateRoot = fixture();
  try {
    fs.mkdirSync(path.join(stateRoot, 'tasks'));
    const victim = path.join(stateRoot, 'victim-team');
    fs.mkdirSync(victim, { mode: 0o755 });
    fs.chmodSync(victim, 0o755);
    fs.symlinkSync(victim, path.join(stateRoot, 'tasks', TEAM));

    assert.throws(
      () => tasks.writeTaskFile(stateRoot, TEAM, { id: 'task-1', status: 'pending' }),
      (error) => error?.code === 'MIRROR_SYMLINKED_COMPONENT',
      'a symlinked team directory must refuse before any write',
    );
    assert.equal(fs.existsSync(path.join(victim, 'task-1.json')), false, 'the task file must not land in the victim');
    assert.equal(fs.statSync(victim).mode & 0o777, 0o755, 'the victim directory mode must not change');
    assert.equal(fs.lstatSync(path.join(stateRoot, 'tasks', TEAM)).isSymbolicLink(), true);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('removeTaskFile does not delete through a symlinked team-directory component', () => {
  const stateRoot = fixture();
  try {
    fs.mkdirSync(path.join(stateRoot, 'tasks'));
    const victim = path.join(stateRoot, 'victim-remove');
    fs.mkdirSync(victim);
    fs.writeFileSync(path.join(victim, 'task-1.json'), 'VICTIM');
    fs.symlinkSync(victim, path.join(stateRoot, 'tasks', TEAM));

    tasks.removeTaskFile(stateRoot, TEAM, 'task-1');
    assert.equal(fs.existsSync(path.join(victim, 'task-1.json')), true, 'the victim file must survive');
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('writeTaskFile refuses the deep-handoff probe before writing anything', () => {
  const stateRoot = fixture();
  try {
    assert.throws(
      () =>
        tasks.writeTaskFile(stateRoot, TEAM, {
          id: 'task-1',
          status: 'completed',
          metadata: metadataAtDepth(PROBE_DEPTH),
        }),
      (error) => error?.code === 'MIRROR_METADATA_TOO_DEEP',
      'the deep blob must be refused with the stable code',
    );
    assert.equal(fs.existsSync(path.join(stateRoot, 'tasks')), false, 'nothing may be created before the refusal');
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('a too-deep metadata write leaves an existing mirror byte-identical', () => {
  const stateRoot = fixture();
  try {
    tasks.writeTaskFile(stateRoot, TEAM, {
      id: 'task-2',
      status: 'completed',
      metadata: { handoff: { produced: 'kept' } },
    });
    const file = path.join(teamDirectory(stateRoot), 'task-2.json');
    const before = fs.readFileSync(file);
    assert.throws(
      () =>
        tasks.writeTaskFile(stateRoot, TEAM, {
          id: 'task-2',
          status: 'completed',
          metadata: metadataAtDepth(PROBE_DEPTH),
        }),
      (error) => error?.code === 'MIRROR_METADATA_TOO_DEEP',
    );
    assert.deepEqual(fs.readFileSync(file), before, 'the existing mirror must be untouched');
    assert.deepEqual(
      fs.readdirSync(path.dirname(file)).filter((name) => name.includes('.tmp-')),
      [],
      'the refused write must leave no temp sidecar',
    );
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('metadata exactly at the depth cap is accepted and one level deeper is refused', () => {
  const stateRoot = fixture();
  try {
    tasks.writeTaskFile(stateRoot, TEAM, {
      id: 'task-at-cap',
      status: 'pending',
      metadata: metadataAtDepth(tasks.MAX_METADATA_DEPTH),
    });
    assert.equal(fs.existsSync(path.join(teamDirectory(stateRoot), 'task-at-cap.json')), true);

    assert.throws(
      () =>
        tasks.writeTaskFile(stateRoot, TEAM, {
          id: 'task-over-cap',
          status: 'pending',
          metadata: metadataAtDepth(tasks.MAX_METADATA_DEPTH + 1),
        }),
      (error) => error?.code === 'MIRROR_METADATA_TOO_DEEP',
    );
    assert.equal(fs.existsSync(path.join(teamDirectory(stateRoot), 'task-over-cap.json')), false);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});
