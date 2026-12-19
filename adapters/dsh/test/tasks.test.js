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

// This must be the first write in this process, so the legacy writer's
// predictable .tmp-<pid>-1 name is exactly what an attacker would plant.
test('writeTaskFile ignores a planted predictable temp symlink and still publishes the real record', () => {
  const stateRoot = fixture();
  try {
    const directory = teamDirectory(stateRoot);
    fs.mkdirSync(directory, { recursive: true });
    const victim = path.join(stateRoot, 'victim.txt');
    fs.writeFileSync(victim, 'ORIGINAL');
    const victimMode = fs.statSync(victim).mode & 0o777;
    const planted = path.join(directory, 'task-1.json.tmp-' + process.pid + '-1');
    fs.symlinkSync(victim, planted);

    const returned = tasks.writeTaskFile(stateRoot, TEAM, { id: 'task-1', status: 'pending' });
    const target = path.join(directory, 'task-1.json');
    assert.equal(returned, target);
    assert.equal(fs.readFileSync(victim, 'utf8'), 'ORIGINAL');
    assert.equal(fs.statSync(victim).mode & 0o777, victimMode, 'the victim mode is untouched');
    // The planted link is not ours: a collision-free name must not remove or follow it.
    assert.equal(fs.lstatSync(planted).isSymbolicLink(), true);
    const published = fs.lstatSync(target);
    assert.equal(published.isFile(), true, 'the mirror must be a real regular file');
    assert.equal(published.isSymbolicLink(), false);
    assert.equal(published.mode & 0o777, 0o600);
    const record = JSON.parse(fs.readFileSync(target, 'utf8'));
    assert.equal(record.id, 'task-1');
    assert.equal(record.status, 'pending');
    assert.deepEqual(fs.readdirSync(directory).sort(), ['task-1.json', path.basename(planted)].sort());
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

test('R16: padded valid ids normalize once across path, write, read, blocks, claim, and remove', () => {
  const stateRoot = fixture();
  try {
    const directory = teamDirectory(stateRoot);
    const filePath = path.join(directory, 'task-7.json');
    assert.equal(tasks.taskFilePath(stateRoot, TEAM, '  task-7\t'), filePath);
    assert.equal(tasks.canonicalTask({ id: ' \ttask-canon \n' }, {}).id, 'task-canon');

    const returned = tasks.writeTaskFile(stateRoot, TEAM, {
      id: '  task-7  ',
      subject: 'padded write',
      status: 'in_progress',
      blockedBy: [],
    });
    assert.equal(returned, filePath);
    const written = JSON.parse(fs.readFileSync(filePath, 'utf8'));
    assert.equal(written.id, 'task-7');
    assert.equal(written.subject, 'padded write');
    assert.equal(written.status, 'in_progress');
    assert.equal(fs.lstatSync(filePath).mode & 0o777, 0o600);
    assert.deepEqual(tasks.readTaskFile(stateRoot, TEAM, '  task-7  '), written);
    assert.deepEqual(tasks.readTaskFile(stateRoot, TEAM, 'task-7'), written);

    // The dependency graph derives blocks from canonical filenames even when
    // both the write that opens the task and the rewrite that refreshes its
    // blocks use padded ids.
    tasks.writeTaskFile(stateRoot, TEAM, {
      id: '\ttask-a\n',
      subject: 'teachback gate',
      status: 'in_progress',
    });
    tasks.writeTaskFile(stateRoot, TEAM, {
      id: ' task-b ',
      subject: 'work task',
      status: 'pending',
      blockedBy: ['task-a'],
    });
    tasks.writeTaskFile(stateRoot, TEAM, {
      id: '  task-a  ',
      subject: 'teachback gate',
      status: 'in_progress',
    });
    assert.deepEqual(tasks.readTaskFile(stateRoot, TEAM, '  task-a\t').blocks, ['task-b']);

    const claim = tasks.claimCompletion(stateRoot, TEAM, {
      id: '  task-7  ',
      subject: 'padded claim',
      status: 'completed',
      ownerName: 'coder',
      blockedBy: [],
      writeScopes: [],
      revision: 2,
    });
    assert.equal(claim.previous, 'in_progress');
    assert.equal(claim.transitioned, true);
    assert.equal(claim.task.id, 'task-7');
    assert.equal(tasks.readTaskFile(stateRoot, TEAM, '  task-7  ').status, 'completed');
    const repeated = tasks.claimCompletion(stateRoot, TEAM, { id: ' task-7 ', status: 'completed' });
    assert.equal(repeated.previous, 'completed');
    assert.equal(repeated.transitioned, false);

    tasks.removeTaskFile(stateRoot, TEAM, '\ttask-a\n');
    assert.equal(fs.existsSync(path.join(directory, 'task-a.json')), false);
    assert.deepEqual(tasks.readTaskFile(stateRoot, TEAM, ' task-a '), {});

    // Deleted revisions also reach the confined remover through the normalized id.
    const deleted = tasks.claimCompletion(stateRoot, TEAM, { id: '  task-b  ', status: 'deleted' });
    assert.equal(deleted.previous, 'pending');
    assert.equal(deleted.transitioned, false);
    assert.equal(deleted.task, undefined);
    assert.equal(fs.existsSync(path.join(directory, 'task-b.json')), false);
    assert.deepEqual(tasks.readTaskFile(stateRoot, TEAM, '\ttask-b\n'), {});
    assert.deepEqual(fs.readdirSync(directory), ['task-7.json'], 'padded ids never mint a padded filename');
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('R16: unsafe, empty, and non-string ids fail closed at every entry point', () => {
  const stateRoot = fixture();
  try {
    const invalid = [
      ['number', 3],
      ['zero', 0],
      ['null', null],
      ['undefined', undefined],
      ['boolean', false],
      ['object', {}],
      ['array', []],
      ['boxed string', new String('task-1')],
      ['empty', ''],
      ['whitespace', '   '],
      ['tabs and newlines', '\t\n'],
      ['padded traversal', '  ../escape  '],
      ['padded slash', ' task/1 '],
      ['backslash', 'task\\1'],
      ['NUL', 'task\0id'],
      ['padded NUL', '\0task'],
      ['embedded newline', 'task\nid'],
      ['internal space', 'task id'],
      ['dot', '.'],
      ['dotdot', '..'],
      ['padded dotdot', ' .. '],
    ];
    for (const [label, id] of invalid) {
      const message = label + ' id must fail closed';
      assert.throws(() => tasks.taskFilePath(stateRoot, TEAM, id), TypeError, message + ' (path)');
      assert.deepEqual(tasks.readTaskFile(stateRoot, TEAM, id), {}, message + ' (read)');
      assert.equal(tasks.removeTaskFile(stateRoot, TEAM, id), undefined, message + ' (remove)');
      assert.throws(
        () => tasks.writeTaskFile(stateRoot, TEAM, { id, subject: 'must not write' }),
        TypeError,
        message + ' (write)',
      );
      assert.throws(() => tasks.canonicalTask({ id }, {}), TypeError, message + ' (canonical)');
      if (id !== null && id !== undefined) {
        assert.throws(
          () => tasks.claimCompletion(stateRoot, TEAM, { id, status: 'completed' }),
          TypeError,
          message + ' (claim)',
        );
      }
    }
    assert.throws(() => tasks.writeTaskFile(stateRoot, TEAM, null), TypeError);
    assert.throws(() => tasks.writeTaskFile(stateRoot, TEAM, {}), TypeError);
    for (const task of [null, undefined, {}, { id: undefined }, { id: null }]) {
      assert.deepEqual(tasks.claimCompletion(stateRoot, TEAM, task), {
        previous: undefined,
        transitioned: false,
        task: undefined,
      });
    }
    assert.equal(fs.existsSync(path.join(stateRoot, 'tasks')), false, 'a refused id creates no directory or mirror');
    assert.equal(fs.existsSync(path.join(stateRoot, 'escape.json')), false);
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

test('mergeOnWrite preserves a hook-added own __proto__ data property from disk metadata', () => {
  const stateRoot = fixture();
  try {
    const initialMetadata = JSON.parse(
      '{"__proto__":{"polluted":true},"ordinary":1}',
    );
    tasks.writeTaskFile(stateRoot, TEAM, {
      id: 'task-proto', subject: 'seed hook metadata', status: 'in_progress',
      metadata: initialMetadata,
    });
    const file = path.join(teamDirectory(stateRoot), 'task-proto.json');
    const seeded = JSON.parse(fs.readFileSync(file, 'utf8'));
    assert.equal(Object.prototype.hasOwnProperty.call(seeded.metadata, '__proto__'), true);
    assert.equal(Object.getPrototypeOf(seeded.metadata), Object.prototype);
    // The hook added __proto__ after the caller's prior snapshot (which only
    // had ordinary). The second mirror write must carry the own data property
    // forward instead of assigning it through the prototype setter and losing
    // it. Constructor and prototype are preserved as own data too.
    tasks.writeTaskFile(stateRoot, TEAM, {
      id: 'task-proto', subject: 'updated board revision', status: 'in_progress',
      metadata: { ordinary: 2, constructor: { x: 1 }, prototype: { y: 2 }, handoff: { produced: 'bridge' } },
    }, { priorMetadata: { ordinary: 1 } });
    const raw = fs.readFileSync(file, 'utf8');
    const written = JSON.parse(raw);
    assert.equal(Object.prototype.polluted, undefined, 'Object.prototype is never polluted');
    assert.equal(Object.getPrototypeOf(written.metadata), Object.prototype);
    assert.equal(Object.prototype.hasOwnProperty.call(written.metadata, '__proto__'), true);
    assert.equal(written.metadata.__proto__.polluted, true);
    assert.equal(written.metadata.ordinary, 2, 'caller metadata wins conflicts');
    assert.equal(written.metadata.handoff.produced, 'bridge');
    assert.equal(Object.prototype.hasOwnProperty.call(written.metadata, 'constructor'), true);
    assert.equal(Object.prototype.hasOwnProperty.call(written.metadata, 'prototype'), true);
    assert.equal(Object.getPrototypeOf(written.metadata.constructor), Object.prototype);
    assert.equal(Object.getPrototypeOf(written.metadata.prototype), Object.prototype);
    const mirrored = tasks.readTaskFile(stateRoot, TEAM, 'task-proto');
    assert.equal(mirrored.metadata.__proto__.polluted, true);
    assert.equal(Object.prototype.polluted, undefined);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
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

// --- G-49: the read path refuses a symlinked component (empty read, logged) ---

test('readTaskFile refuses a symlinked tasks component instead of reading the victim (G-49)', () => {
  const stateRoot = fixture();
  try {
    const victim = path.join(stateRoot, 'victim-tasks-read');
    const victimTeam = path.join(victim, TEAM);
    fs.mkdirSync(victimTeam, { recursive: true });
    fs.writeFileSync(
      path.join(victimTeam, 'task-1.json'),
      JSON.stringify({ id: 'task-1', subject: 'VICTIM DATA' }),
    );
    fs.symlinkSync(victim, path.join(stateRoot, 'tasks'));
    const warnings = [];
    const logger = { warn: (message) => warnings.push(String(message)) };

    const read = tasks.readTaskFile(stateRoot, TEAM, 'task-1', logger);

    assert.deepEqual(read, {}, 'a read through a symlinked tasks component must empty-read');
    assert.ok(
      warnings.some((line) => /MIRROR_SYMLINKED_COMPONENT/.test(line)),
      'the refusal must log the stable code',
    );
    assert.ok(
      warnings.some((line) => line.includes(path.join(stateRoot, 'tasks'))),
      'the refusal must name the symlinked component',
    );
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('readTaskFile refuses a symlinked team-directory component (G-49)', () => {
  const stateRoot = fixture();
  try {
    fs.mkdirSync(path.join(stateRoot, 'tasks'));
    const victim = path.join(stateRoot, 'victim-team-read');
    fs.mkdirSync(victim);
    fs.writeFileSync(
      path.join(victim, 'task-2.json'),
      JSON.stringify({ id: 'task-2', subject: 'VICTIM TEAM DATA' }),
    );
    fs.symlinkSync(victim, path.join(stateRoot, 'tasks', TEAM));
    const warnings = [];
    const logger = { warn: (message) => warnings.push(String(message)) };

    const read = tasks.readTaskFile(stateRoot, TEAM, 'task-2', logger);

    assert.deepEqual(read, {}, 'a read through a symlinked team directory must empty-read');
    assert.ok(warnings.some((line) => /MIRROR_SYMLINKED_COMPONENT/.test(line)));
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('readTaskFile still reads a real mirror file (G-49 regression)', () => {
  const stateRoot = fixture();
  try {
    const directory = teamDirectory(stateRoot);
    fs.mkdirSync(directory, { recursive: true });
    fs.writeFileSync(
      path.join(directory, 'task-3.json'),
      JSON.stringify({ id: 'task-3', status: 'pending', metadata: { variety: { total: 4 } } }),
    );
    const read = tasks.readTaskFile(stateRoot, TEAM, 'task-3');
    assert.equal(read.id, 'task-3');
    assert.equal(read.status, 'pending');
    assert.equal(read.metadata.variety.total, 4);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

// --- G-33: board-SSOT merge-on-write (ruling A) ---

function boardTask(overrides = {}) {
  return {
    id: 'task-1',
    subject: 'Subject',
    description: 'Desc',
    status: 'completed',
    owner: 'lead',
    blockedBy: [],
    writeScopes: [],
    revision: 7,
    metadata: { handoff: { produced: 'x' } },
    ...overrides,
  };
}

test('writeTaskFile merges a hook back-write: board fields win and hook metadata survives (G-33)', () => {
  const stateRoot = fixture();
  try {
    const directory = teamDirectory(stateRoot);
    fs.mkdirSync(directory, { recursive: true });
    const file = path.join(directory, 'task-1.json');
    // The caller read this snapshot before composing the board revision.
    const priorMetadata = { handoff: { produced: 'x' } };
    fs.writeFileSync(
      file,
      JSON.stringify({ ...boardTask({ status: 'pending', owner: '', revision: 3 }), metadata: priorMetadata }),
    );
    // A vendored hook back-write lands between the caller's read and this
    // write: the same task plus the hook's own metadata keys.
    fs.writeFileSync(
      file,
      JSON.stringify({
        ...boardTask({ status: 'pending', owner: '', revision: 3 }),
        metadata: { ...priorMetadata, gate_writeback: true, completion_disputed: true },
      }),
    );

    tasks.writeTaskFile(stateRoot, TEAM, boardTask(), { priorMetadata });

    const written = JSON.parse(fs.readFileSync(file, 'utf8'));
    assert.equal(written.status, 'completed', 'the board revision must win the board fields');
    assert.equal(written.owner, 'lead');
    assert.equal(written.revision, 7);
    assert.deepEqual(written.metadata.handoff, { produced: 'x' });
    assert.equal(written.metadata.gate_writeback, true, 'the hook back-write metadata must survive');
    assert.equal(written.metadata.completion_disputed, true);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('merge-on-write does not resurrect a metadata key the caller deleted (G-33)', () => {
  const stateRoot = fixture();
  try {
    const directory = teamDirectory(stateRoot);
    fs.mkdirSync(directory, { recursive: true });
    const file = path.join(directory, 'task-1.json');
    const priorMetadata = { handoff: { produced: 'x' }, retired: 'delete me' };
    fs.writeFileSync(
      file,
      JSON.stringify({ ...boardTask({ status: 'pending' }), metadata: priorMetadata }),
    );

    // The caller read that snapshot, then deleted `retired` (mergeMetadata null).
    tasks.writeTaskFile(stateRoot, TEAM, boardTask(), { priorMetadata });

    const written = JSON.parse(fs.readFileSync(file, 'utf8'));
    assert.equal('retired' in written.metadata, false, 'a deliberately deleted key must not come back');
    assert.deepEqual(written.metadata.handoff, { produced: 'x' });
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('a stale hook back-write is repaired by the next board mirror write (G-33)', () => {
  const stateRoot = fixture();
  try {
    const directory = teamDirectory(stateRoot);
    fs.mkdirSync(directory, { recursive: true });
    const file = path.join(directory, 'task-1.json');
    // The bridge mirrored the board's completed revision...
    tasks.writeTaskFile(stateRoot, TEAM, boardTask());
    // ...then a hook whole-file rewrite from an older read lands late,
    // reverting the board fields but adding its metadata marker.
    fs.writeFileSync(
      file,
      JSON.stringify({
        ...boardTask({ status: 'pending', owner: '', revision: 3 }),
        metadata: { handoff: { produced: 'x' }, gate_writeback: true },
      }),
    );
    // The next board mirror write re-reads and restores the board revision.
    tasks.writeTaskFile(stateRoot, TEAM, boardTask(), {
      priorMetadata: { handoff: { produced: 'x' } },
    });

    const written = JSON.parse(fs.readFileSync(file, 'utf8'));
    assert.equal(written.status, 'completed', 'the mirror must converge on the board revision');
    assert.equal(written.owner, 'lead');
    assert.equal(written.metadata.gate_writeback, true, 'the merge keeps the hook marker across the repair');
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('the mirror write restores 0600 after a 0644 hook rewrite and keeps the team dir 0700 (G-33)', () => {
  const stateRoot = fixture();
  try {
    const directory = teamDirectory(stateRoot);
    fs.mkdirSync(directory, { recursive: true });
    const file = path.join(directory, 'task-1.json');
    fs.writeFileSync(file, JSON.stringify(boardTask()));
    fs.chmodSync(file, 0o644);
    tasks.writeTaskFile(stateRoot, TEAM, boardTask());
    assert.equal(fs.statSync(file).mode & 0o777, 0o600, 'the mirror file must be 0600 after the write');
    assert.equal(fs.statSync(directory).mode & 0o777, 0o700, 'the team directory must stay 0700');
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

// --- G-33 follow-up: omitted snapshot => the caller's metadata is authoritative ---

test('a handoff-less write with no options clears a stale metadata key (PR-3 contract fix)', () => {
  const stateRoot = fixture();
  try {
    const directory = teamDirectory(stateRoot);
    // Mirrors python/tests/test_task_mirror_emit.py: its fixture writer drives
    // the production writer with NO prior snapshot -- a task with a handoff,
    // then the same completed board task with empty metadata.
    tasks.writeTaskFile(stateRoot, TEAM, boardTask());
    tasks.writeTaskFile(stateRoot, TEAM, boardTask({ metadata: {} }));
    const written = JSON.parse(fs.readFileSync(path.join(directory, 'task-1.json'), 'utf8'));
    assert.deepEqual(written.metadata, {}, 'an omitted snapshot makes the caller authoritative');
    assert.equal(written.status, 'completed');
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('an explicit prior snapshot preserves hook keys when the prior had no metadata', () => {
  const stateRoot = fixture();
  try {
    const directory = teamDirectory(stateRoot);
    fs.mkdirSync(directory, { recursive: true });
    const file = path.join(directory, 'task-1.json');
    // The caller read a file with NO metadata, then a vendor back-write added
    // its marker; the caller passes { priorMetadata: undefined } explicitly.
    fs.writeFileSync(
      file,
      JSON.stringify({ ...boardTask({ status: 'pending' }), metadata: { gate_writeback: true } }),
    );
    tasks.writeTaskFile(stateRoot, TEAM, boardTask({ metadata: {} }), { priorMetadata: undefined });
    const written = JSON.parse(fs.readFileSync(file, 'utf8'));
    assert.deepEqual(
      written.metadata,
      { gate_writeback: true },
      'the own-property prior snapshot preserves hook keys',
    );
    assert.equal(written.status, 'completed');
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('R17: the 250-character task id bound works end to end in fresh and existing team dirs', () => {
  for (const preexisting of [false, true]) {
    const stateRoot = fixture();
    try {
      const id = 'a'.repeat(250);
      const padded = ' \t' + id + ' \n';
      const directory = teamDirectory(stateRoot);
      if (preexisting) {
        fs.mkdirSync(directory, { recursive: true, mode: 0o755 });
        fs.chmodSync(directory, 0o755);
      }
      const filePath = path.join(directory, id + '.json');
      assert.equal(path.basename(filePath).length, 255);
      assert.equal(Buffer.byteLength(path.basename(filePath)), 255);
      assert.equal(tasks.taskFilePath(stateRoot, TEAM, padded), filePath);

      assert.equal(
        tasks.writeTaskFile(stateRoot, TEAM, {
          id: padded,
          subject: 'max id initial',
          status: 'in_progress',
          owner: 'lead',
          blockedBy: [],
          writeScopes: [],
          revision: 1,
        }),
        filePath,
      );
      const published = fs.lstatSync(filePath);
      assert.equal(published.isFile(), true);
      assert.equal(published.isSymbolicLink(), false);
      assert.equal(published.mode & 0o777, 0o600);
      assert.equal(fs.statSync(directory).mode & 0o777, 0o700);
      let stored = JSON.parse(fs.readFileSync(filePath, 'utf8'));
      assert.equal(stored.id, id);
      assert.equal(stored.subject, 'max id initial');
      assert.equal(stored.status, 'in_progress');
      assert.deepEqual(tasks.readTaskFile(stateRoot, TEAM, id), stored);
      assert.deepEqual(tasks.readTaskFile(stateRoot, TEAM, padded), stored);
      assert.deepEqual(fs.readdirSync(directory), [id + '.json']);

      const claim = tasks.claimCompletion(stateRoot, TEAM, {
        id: padded,
        subject: 'max id claimed',
        description: 'claimed at the bound',
        status: 'completed',
        ownerName: 'lead',
        blockedBy: [],
        writeScopes: [],
        revision: 2,
      });
      assert.equal(claim.previous, 'in_progress');
      assert.equal(claim.transitioned, true);
      assert.equal(claim.task.id, id);
      assert.equal(claim.task.status, 'completed');
      stored = JSON.parse(fs.readFileSync(filePath, 'utf8'));
      assert.equal(stored.id, id);
      assert.equal(stored.status, 'completed');
      assert.equal(stored.revision, 2);
      assert.deepEqual(tasks.readTaskFile(stateRoot, TEAM, padded), stored);
      assert.equal(fs.statSync(filePath).mode & 0o777, 0o600);
      assert.deepEqual(fs.readdirSync(directory), [id + '.json'], 'the compact temp is renamed, never left behind');

      tasks.removeTaskFile(stateRoot, TEAM, padded);
      assert.equal(fs.existsSync(filePath), false);
      assert.deepEqual(tasks.readTaskFile(stateRoot, TEAM, id), {});
      assert.deepEqual(fs.readdirSync(directory), []);
    } finally {
      fs.rmSync(stateRoot, { recursive: true, force: true });
    }
  }
});

test('R17: overlong ids fail uniformly before filesystem work in fresh and existing team dirs', () => {
  const over = 'b'.repeat(251);
  const invalid = [over, ' \t' + over + ' \n'];
  for (const preexisting of [false, true]) {
    const stateRoot = fixture();
    try {
      const directory = teamDirectory(stateRoot);
      let sentinel;
      let sentinelBytes;
      if (preexisting) {
        fs.mkdirSync(directory, { recursive: true, mode: 0o700 });
        sentinel = path.join(directory, 'task-sentinel.json');
        sentinelBytes = JSON.stringify({ id: 'task-sentinel', status: 'pending', blockedBy: [] }) + '\n';
        fs.writeFileSync(sentinel, sentinelBytes, { mode: 0o600 });
        fs.chmodSync(sentinel, 0o600);
        fs.chmodSync(directory, 0o700);
      }
      const beforeNames = preexisting ? fs.readdirSync(directory).sort() : null;
      for (const id of invalid) {
        const expected = 'pact-dsh: refusing an unsafe task id for the mirror: ' + JSON.stringify(id);
        const isDomainTypeError = (error) => {
          assert.equal(error instanceof TypeError, true);
          assert.equal(error.code, undefined, 'domain refusal, never a raw ENAMETOOLONG');
          assert.equal(error.message, expected);
          return true;
        };
        assert.throws(() => tasks.taskFilePath(stateRoot, TEAM, id), isDomainTypeError);
        assert.throws(() => tasks.canonicalTask({ id }, {}), isDomainTypeError);
        let warnings = 0;
        const logger = { warn() { warnings += 1; } };
        assert.deepEqual(tasks.readTaskFile(stateRoot, TEAM, id, logger), {});
        assert.equal(warnings, 0, 'normalization refuses before any read or warning');
        assert.equal(tasks.removeTaskFile(stateRoot, TEAM, id), undefined);
        assert.throws(
          () => tasks.writeTaskFile(stateRoot, TEAM, { id, subject: 'must not write' }),
          isDomainTypeError,
        );
        assert.throws(
          () => tasks.claimCompletion(stateRoot, TEAM, { id, status: 'completed' }),
          isDomainTypeError,
        );
        assert.throws(
          () => tasks.claimCompletion(stateRoot, TEAM, { id, status: 'deleted' }),
          isDomainTypeError,
        );
      }
      if (preexisting) {
        assert.deepEqual(fs.readdirSync(directory).sort(), beforeNames);
        assert.equal(fs.readFileSync(sentinel, 'utf8'), sentinelBytes);
        assert.equal(fs.statSync(sentinel).mode & 0o777, 0o600);
        assert.equal(fs.statSync(directory).mode & 0o777, 0o700);
      } else {
        assert.equal(fs.existsSync(path.join(stateRoot, 'tasks')), false, 'a refused id creates no directory');
      }
    } finally {
      fs.rmSync(stateRoot, { recursive: true, force: true });
    }
  }
});

test('R17: canonicalTask normalizes only blockedBy and blocks, keeping valid refs in order', () => {
  const max = 'r'.repeat(250);
  const over = 'r'.repeat(251);
  const canonical = tasks.canonicalTask(
    {
      id: ' task-refs ',
      blockedBy: [
        ' task-b ',
        7,
        null,
        undefined,
        true,
        {},
        [],
        new String('task-boxed'),
        '',
        '   ',
        '../escape',
        'bad/id',
        'bad\\id',
        'bad\0id',
        'bad id',
        ' \t' + max + ' \n',
        over,
        ' ' + over + ' ',
        'task-a',
        ' task-b ',
      ],
      blocks: [' task-c ', 42, false, '..', ' ' + over + ' ', ' ' + max + '\t', 'task-c'],
      writeScopes: [' src/a.js ', 7, null],
    },
    {},
  );
  assert.equal(canonical.id, 'task-refs');
  assert.deepEqual(canonical.blockedBy, ['task-b', max, 'task-a', 'task-b']);
  assert.deepEqual(canonical.blocks, ['task-c', max, 'task-c']);
  assert.deepEqual(canonical.writeScopes, [' src/a.js ', '7', 'null'], 'writeScopes keeps its existing stringification');
  const nonArray = tasks.canonicalTask({ id: 'task-empty', blockedBy: 'task-a', blocks: { task: 'task-b' } }, {});
  assert.deepEqual(nonArray.blockedBy, []);
  assert.deepEqual(nonArray.blocks, []);
});

test('R17: nested dependency refs normalize on write and derive only canonical inverse edges', () => {
  const stateRoot = fixture();
  try {
    const directory = teamDirectory(stateRoot);
    const max = 'm'.repeat(250);
    const over = 'x'.repeat(251);
    tasks.writeTaskFile(stateRoot, TEAM, {
      id: ' task-gate ',
      subject: 'gate',
      status: 'in_progress',
      blockedBy: [],
      writeScopes: [],
    });
    tasks.writeTaskFile(stateRoot, TEAM, {
      id: '\ttask-work\n',
      subject: 'work',
      status: 'pending',
      blockedBy: [
        ' task-gate ',
        7,
        null,
        undefined,
        true,
        {},
        [],
        new String('task-gate'),
        '',
        '   ',
        '../escape',
        'bad/id',
        'bad\\id',
        'bad\0id',
        'bad id',
        ' ' + max + ' ',
        over,
        ' ' + over + ' ',
        'task-gate',
      ],
      writeScopes: ['  src/a.js  '],
    });
    const workPath = path.join(directory, 'task-work.json');
    let work = JSON.parse(fs.readFileSync(workPath, 'utf8'));
    assert.equal(work.id, 'task-work');
    assert.deepEqual(work.blockedBy, ['task-gate', max, 'task-gate']);
    assert.deepEqual(work.writeScopes, ['  src/a.js  ']);
    assert.equal(fs.statSync(workPath).mode & 0o777, 0o600);
    assert.equal(fs.readdirSync(directory).some((name) => name.startsWith('.pact-dsh-atomic-')), false);

    // A legacy/raw sibling on disk is normalized by derivedBlocks too: padded
    // valid refs count, while numeric/boolean/overlong/invalid refs never do.
    const legacy = path.join(directory, 'legacy.json');
    fs.writeFileSync(
      legacy,
      JSON.stringify({
        id: 'legacy',
        subject: 'legacy raw refs',
        status: 'pending',
        blockedBy: [7, true, ' task-gate ', ' ' + over + ' ', '   ', '../escape', 'bad/id', null, {}, ' \t' + max + ' \n'],
      }) + '\n',
      { mode: 0o600 },
    );

    tasks.writeTaskFile(stateRoot, TEAM, {
      id: ' task-malformed ',
      subject: 'malformed refs only',
      status: 'pending',
      blockedBy: [7, true, ' ' + over + ' ', '   ', '../escape', 'bad/id', null, {}],
      blocks: ['7', 'true'],
    });
    const malformed = JSON.parse(fs.readFileSync(path.join(directory, 'task-malformed.json'), 'utf8'));
    assert.equal(malformed.id, 'task-malformed');
    assert.deepEqual(malformed.blockedBy, []);
    assert.deepEqual(malformed.blocks, [], 'only derived blocks are mirrored');

    // '7' and 'true' are legal IDs, so string-coercing the malformed refs
    // would manufacture spurious inverse edges to these two tasks.
    tasks.writeTaskFile(stateRoot, TEAM, { id: '7', subject: 'numeric-string id', status: 'pending' });
    tasks.writeTaskFile(stateRoot, TEAM, { id: 'true', subject: 'boolean-string id', status: 'pending' });
    assert.deepEqual(tasks.readTaskFile(stateRoot, TEAM, '7').blocks, []);
    assert.deepEqual(tasks.readTaskFile(stateRoot, TEAM, 'true').blocks, []);

    const control = tasks.canonicalTask(
      {
        id: ' task-control ',
        subject: 'canonical control',
        status: 'pending',
        blockedBy: [' task-gate ', 'task-gate', 5, null, over],
        blocks: [' task-work ', 42, over],
        writeScopes: ['  src/a.js  '],
        revision: 1,
      },
      {},
    );
    assert.equal(control.id, 'task-control');
    assert.deepEqual(control.blockedBy, ['task-gate', 'task-gate']);
    assert.deepEqual(control.blocks, ['task-work']);
    tasks.writeTaskFile(stateRoot, TEAM, control);
    let storedControl = JSON.parse(fs.readFileSync(path.join(directory, 'task-control.json'), 'utf8'));
    assert.equal(storedControl.id, 'task-control');
    assert.deepEqual(storedControl.blockedBy, ['task-gate', 'task-gate'], 'valid order and duplicates survive canonically');
    assert.deepEqual(storedControl.blocks, [], 'caller-supplied blocks are never trusted over the graph');

    const claim = tasks.claimCompletion(stateRoot, TEAM, {
      id: ' \t' + 'task-control' + ' \n',
      subject: 'claimed control',
      status: 'completed',
      ownerName: 'lead',
      blockedBy: [' task-gate ', 42, null, over, '   ', 'task-gate'],
      blocks: [42, over, null],
      writeScopes: [],
      revision: 2,
    });
    assert.equal(claim.previous, 'pending');
    assert.equal(claim.transitioned, true);
    assert.equal(claim.task.id, 'task-control');
    assert.equal(claim.task.status, 'completed');
    assert.deepEqual(claim.task.blockedBy, ['task-gate', 'task-gate']);
    assert.deepEqual(claim.task.blocks, []);
    storedControl = JSON.parse(fs.readFileSync(path.join(directory, 'task-control.json'), 'utf8'));
    assert.equal(storedControl.id, 'task-control');
    assert.equal(storedControl.status, 'completed');
    assert.equal(storedControl.revision, 2);
    assert.deepEqual(storedControl.blockedBy, ['task-gate', 'task-gate']);
    assert.deepEqual(tasks.readTaskFile(stateRoot, TEAM, ' task-control '), storedControl);
    assert.equal(fs.statSync(path.join(directory, 'task-control.json')).mode & 0o777, 0o600);

    tasks.writeTaskFile(stateRoot, TEAM, {
      id: ' task-gate ',
      subject: 'gate',
      status: 'in_progress',
      blockedBy: [],
      writeScopes: [],
    });
    const gate = JSON.parse(fs.readFileSync(path.join(directory, 'task-gate.json'), 'utf8'));
    assert.equal(gate.id, 'task-gate');
    assert.deepEqual(gate.blocks, ['legacy', 'task-control', 'task-work']);
    assert.deepEqual(work.blockedBy, tasks.readTaskFile(stateRoot, TEAM, 'task-work').blockedBy);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});
