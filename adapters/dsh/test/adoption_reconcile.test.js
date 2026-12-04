/**
 * G-51: headless SessionEnd delivery is at-most-once, so a disposed session can
 * be missing its session_end journal event. On adoption the bridge detects a
 * recent disposed session with no session_end and writes ONE synthesized
 * session_end through the vendored journal CLI, marked source=reconciled /
 * synthesized=true, idempotent via an O_EXCL marker. Live sessions and
 * unreadable journals are skipped and reported, never guessed.
 */
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

import * as reconcile from '../lib/reconcile.js';

const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, '../../..');
const pluginRoot = path.join(repoRoot, 'vendor', 'pact-plugin', 'pact-plugin');
const journalCli = path.join(pluginRoot, 'hooks', 'shared', 'session_journal.py');
const PYTHON = process.env.PACT_TEST_PYTHON ?? 'python3';

function cliAvailable() {
  return fs.existsSync(journalCli);
}

/** A pid that is certainly dead: a child that has already exited. */
function deadPid() {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, ['-e', 'process.exit(0)']);
    child.once('error', reject);
    child.once('exit', () => resolve(child.pid));
  });
}

function tempRoots(prefix) {
  return {
    stateRoot: fs.mkdtempSync(path.join(os.tmpdir(), prefix + '-s-')),
    projectDir: fs.mkdtempSync(path.join(os.tmpdir(), prefix + '-p-')),
  };
}

function sessionsRoot(stateRoot, projectDir) {
  return path.join(stateRoot, 'pact-sessions', reconcile.projectSlug(projectDir));
}

function seedSession({ stateRoot, projectDir, sessionId, pid, startedAt, journal }) {
  const dir = path.join(sessionsRoot(stateRoot, projectDir), sessionId);
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(
    path.join(dir, 'pact-session-context.json'),
    JSON.stringify({
      team_name: 'session-' + sessionId.slice(0, 8),
      session_id: sessionId,
      project_dir: projectDir,
      started_at: startedAt ?? new Date().toISOString(),
      process_key: String(pid) + ':fixture',
    }),
  );
  if (journal !== undefined) fs.writeFileSync(path.join(dir, 'session-journal.jsonl'), journal);
  return dir;
}

function readJournal(dir) {
  const file = path.join(dir, 'session-journal.jsonl');
  if (!fs.existsSync(file)) return [];
  return fs
    .readFileSync(file, 'utf8')
    .split('\n')
    .filter(Boolean)
    .map((line) => JSON.parse(line));
}

function markerPath(dir) {
  return path.join(dir, '.session_end_reconciled');
}

function run(options) {
  const infos = [];
  const warnings = [];
  const result = reconcile.reconcileSessions({
    stateRoot: options.stateRoot,
    projectDir: options.projectDir,
    currentSessionId: options.currentSessionId ?? 'current-session',
    python: PYTHON,
    pluginRoot,
    windowDays: options.windowDays ?? 7,
    now: options.now,
    logger: {
      info: (message) => infos.push(String(message)),
      warn: (message) => warnings.push(String(message)),
    },
  });
  return { result, infos, warnings };
}

function cleanup(t, ...dirs) {
  t.after(() => {
    for (const dir of dirs) fs.rmSync(dir, { recursive: true, force: true });
  });
}

test('a disposed session with no session_end gets one synthesized end (G-51)', async (t) => {
  if (!cliAvailable()) return t.skip('vendored journal CLI missing');
  const { stateRoot, projectDir } = tempRoots('pact-g51a');
  cleanup(t, stateRoot, projectDir);
  const pid = await deadPid();
  const dir = seedSession({
    stateRoot,
    projectDir,
    sessionId: 'sess-g51a',
    pid,
    journal: JSON.stringify({ v: 1, type: 'session_start' }) + '\n',
  });

  const { result, infos } = run({ stateRoot, projectDir });

  const ends = readJournal(dir).filter((row) => row.type === 'session_end');
  assert.equal(ends.length, 1, 'exactly one synthesized end');
  assert.equal(ends[0].source, 'reconciled');
  assert.equal(ends[0].synthesized, true);
  assert.equal(ends[0].reason, 'disposed-without-session_end');
  assert.equal(ends[0].session_id, 'sess-g51a');
  assert.equal(result.reconciled, 1);
  assert.ok(fs.existsSync(markerPath(dir)), 'the idempotence marker is written');
  assert.ok(
    infos.some((line) => /reconciled 1/.test(line)),
    'the adoption reports its reconciled count',
  );
});

test('a session that already ended is not reconciled (G-51)', async (t) => {
  if (!cliAvailable()) return t.skip('vendored journal CLI missing');
  const { stateRoot, projectDir } = tempRoots('pact-g51b');
  cleanup(t, stateRoot, projectDir);
  const pid = await deadPid();
  const dir = seedSession({
    stateRoot,
    projectDir,
    sessionId: 'sess-g51b',
    pid,
    journal:
      JSON.stringify({ v: 1, type: 'session_start' }) +
      '\n' +
      JSON.stringify({ v: 1, type: 'session_end' }) +
      '\n',
  });

  const { result } = run({ stateRoot, projectDir });

  const ends = readJournal(dir).filter((row) => row.type === 'session_end');
  assert.equal(ends.length, 1, 'the original end is untouched');
  assert.equal(result.reconciled, 0);
  assert.ok(!fs.existsSync(markerPath(dir)), 'no marker for an ended session');
});

test('two adoptions still write exactly one synthesized end (G-51)', async (t) => {
  if (!cliAvailable()) return t.skip('vendored journal CLI missing');
  const { stateRoot, projectDir } = tempRoots('pact-g51c');
  cleanup(t, stateRoot, projectDir);
  const pid = await deadPid();
  const dir = seedSession({
    stateRoot,
    projectDir,
    sessionId: 'sess-g51c',
    pid,
    journal: JSON.stringify({ v: 1, type: 'session_start' }) + '\n',
  });

  // The marker layer alone (a prior claim whose write never landed) also
  // suppresses: idempotence is the existing end OR the marker, never a second
  // synthesized event.
  const marked = seedSession({
    stateRoot,
    projectDir,
    sessionId: 'sess-g51c-marked',
    pid,
    journal: JSON.stringify({ v: 1, type: 'session_start' }) + '\n',
  });
  fs.writeFileSync(markerPath(marked), JSON.stringify({ reason: 'fixture' }));

  const first = run({ stateRoot, projectDir });
  const second = run({ stateRoot, projectDir });

  const ends = readJournal(dir).filter((row) => row.type === 'session_end');
  assert.equal(ends.length, 1, 'the marker keeps the adoption idempotent');
  assert.equal(readJournal(marked).filter((row) => row.type === 'session_end').length, 0);
  assert.equal(first.result.reconciled, 1);
  assert.equal(first.result.alreadyReconciled, 1);
  assert.equal(second.result.reconciled, 0);
});

test('a live session is never reconciled (G-51)', async (t) => {
  if (!cliAvailable()) return t.skip('vendored journal CLI missing');
  const { stateRoot, projectDir } = tempRoots('pact-g51d');
  cleanup(t, stateRoot, projectDir);
  const dir = seedSession({
    stateRoot,
    projectDir,
    sessionId: 'sess-g51d',
    pid: process.pid,
    journal: JSON.stringify({ v: 1, type: 'session_start' }) + '\n',
  });

  const { result } = run({ stateRoot, projectDir });

  assert.equal(readJournal(dir).filter((row) => row.type === 'session_end').length, 0);
  assert.equal(result.live, 1);
  assert.equal(result.reconciled, 0);
  assert.ok(!fs.existsSync(markerPath(dir)));
});

test('unreadable and missing journals are skipped and reported (G-51)', async (t) => {
  if (!cliAvailable()) return t.skip('vendored journal CLI missing');
  const { stateRoot, projectDir } = tempRoots('pact-g51e');
  cleanup(t, stateRoot, projectDir);
  const pid = await deadPid();
  const broken = seedSession({
    stateRoot,
    projectDir,
    sessionId: 'sess-g51e-broken',
    pid,
    journal: '{ not json' + '\n',
  });
  const missing = seedSession({
    stateRoot,
    projectDir,
    sessionId: 'sess-g51e-missing',
    pid,
  });

  const { result, warnings } = run({ stateRoot, projectDir });

  assert.equal(result.reconciled, 0);
  assert.equal(result.unreadable, 2);
  assert.ok(!fs.existsSync(markerPath(broken)), 'no write for an unparsable journal');
  assert.ok(!fs.existsSync(markerPath(missing)), 'no write for a missing journal');
  assert.equal(fs.existsSync(path.join(missing, 'session-journal.jsonl')), false, 'no journal created');
  assert.ok(warnings.some((line) => /journal-unreadable/.test(line)));
  assert.ok(warnings.some((line) => /journal-missing/.test(line)));
});

test('sessions older than the window are not backfilled (G-51)', async (t) => {
  if (!cliAvailable()) return t.skip('vendored journal CLI missing');
  const { stateRoot, projectDir } = tempRoots('pact-g51f');
  cleanup(t, stateRoot, projectDir);
  const pid = await deadPid();
  const old = new Date(Date.now() - 30 * 24 * 60 * 60 * 1000).toISOString();
  const dir = seedSession({
    stateRoot,
    projectDir,
    sessionId: 'sess-g51f',
    pid,
    startedAt: old,
    journal: JSON.stringify({ v: 1, type: 'session_start' }) + '\n',
  });

  const { result, infos } = run({ stateRoot, projectDir });

  assert.equal(readJournal(dir).filter((row) => row.type === 'session_end').length, 0);
  assert.equal(result.outsideWindow, 1);
  assert.ok(!fs.existsSync(markerPath(dir)));
  assert.ok(infos.some((line) => /outside-window 1/.test(line)), 'the window bound is reported');
});
