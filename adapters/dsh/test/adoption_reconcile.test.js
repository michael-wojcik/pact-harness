/**
 * G-51: headless SessionEnd delivery is at-most-once, so a disposed session can
 * be missing its session_end journal event. On adoption the bridge detects a
 * recent disposed session with no session_end and writes ONE synthesized
 * session_end through the vendored journal CLI, marked source=reconciled /
 * synthesized=true, idempotent via an O_EXCL marker. Live sessions and
 * unreadable journals are skipped and reported, never guessed.
 */
import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

import * as reconcile from '../lib/reconcile.js';

const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, '../../..');
const pluginRoot = path.join(repoRoot, 'vendor', 'pact-plugin', 'pact-plugin');
const journalCli = path.join(pluginRoot, 'hooks', 'shared', 'session_journal.py');
const PYTHON = process.env.PACT_TEST_PYTHON ?? 'python3';

function cliAvailable() {
  return fs.existsSync(journalCli);
}

/** G-69: the adoption witnesses must not silently skip a missing vendored CLI. */
function requireCli() {
  assert.ok(
    cliAvailable(),
    'vendored journal CLI missing; the G-69 adoption witness must not skip silently',
  );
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

/** The per-interval marker the current code writes (G-69/NEW-1). */
function markerPath(dir, startCount) {
  return reconcile.reconcileMarkerPath(dir, startCount);
}

/** Whether the session dir carries any lifecycle marker (legacy or interval). */
function hasAnyMarker(dir) {
  try {
    return fs.readdirSync(dir).some((name) => name.startsWith('.session_end_reconciled'));
  } catch {
    return false;
  }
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

/** G-69: run the adopted-start reconciliation against the CURRENT session. */
function runStart(options) {
  const infos = [];
  const warnings = [];
  const result = reconcile.reconcileAdoptedStart({
    stateRoot: options.stateRoot,
    projectDir: options.projectDir,
    currentSessionId: options.currentSessionId,
    python: PYTHON,
    pluginRoot,
    logger: {
      info: (message) => infos.push(String(message)),
      warn: (message) => warnings.push(String(message)),
    },
  });
  return { result, infos, warnings };
}

/**
 * G-69 witness #4: read the journal through the production checker, so the
 * fixture asserts the RULE's verdict, not the bridge's own belief.
 */
function checkJournalRules(dir) {
  const script = [
    'import json, sys',
    'from pathlib import Path',
    'from pact_harness.journal_lifecycle import check_lifecycle, read_journal',
    'events, malformed = read_journal(Path(sys.argv[1]))',
    'print(json.dumps([finding.rule for finding in check_lifecycle(events)]))',
  ].join('\n');
  const result = spawnSync(
    PYTHON,
    ['-c', script, path.join(dir, 'session-journal.jsonl')],
    {
      encoding: 'utf8',
      env: { ...process.env, PYTHONPATH: path.join(repoRoot, 'python', 'src') },
    },
  );
  assert.equal(result.status, 0, result.stderr);
  return JSON.parse(String(result.stdout).trim());
}

/** One journal line for the fixtures. */
function line(event) {
  return JSON.stringify({ v: 1, ...event });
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
  assert.ok(fs.existsSync(markerPath(dir, 1)), 'the interval marker is written');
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
  assert.ok(!hasAnyMarker(dir), 'no marker for an ended session');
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

  // A per-interval marker (another adopter's claim for the SAME open interval)
  // suppresses: idempotence is the existing end OR that interval's marker,
  // never a second synthesized event. The name carries the start count, so a
  // later interval cannot be suppressed by this one (G-69/NEW-1/NEW-2).
  const marked = seedSession({
    stateRoot,
    projectDir,
    sessionId: 'sess-g51c-marked',
    pid,
    journal: JSON.stringify({ v: 1, type: 'session_start' }) + '\n',
  });
  fs.writeFileSync(markerPath(marked, 1), JSON.stringify({ starts: 1, reason: 'fixture' }));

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
  assert.ok(!hasAnyMarker(dir));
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
  assert.ok(!hasAnyMarker(broken), 'no write for an unparsable journal');
  assert.ok(!hasAnyMarker(missing), 'no write for a missing journal');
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
  assert.ok(!hasAnyMarker(dir));
  assert.ok(infos.some((line) => /outside-window 1/.test(line)), 'the window bound is reported');
});

test('an adopted journal ending in a close gains one synthesized start (G-69)', async (t) => {
  requireCli();
  const { stateRoot, projectDir } = tempRoots('pact-g69a');
  cleanup(t, stateRoot, projectDir);
  const pid = await deadPid();
  const dir = seedSession({
    stateRoot,
    projectDir,
    sessionId: 'sess-g69a',
    pid,
    journal:
      line({ type: 'session_start', ts: '2026-12-10T10:00:00Z', source: 'startup' }) + '\n' +
      line({ type: 'lifecycle_decision', ts: '2026-12-10T10:00:01Z' }) + '\n' +
      line({ type: 'session_end', ts: '2026-12-10T10:00:02Z' }) + '\n',
  });

  const { result, infos } = runStart({ stateRoot, projectDir, currentSessionId: 'sess-g69a' });

  const starts = readJournal(dir).filter((row) => row.type === 'session_start');
  assert.equal(starts.length, 2, 'the original start plus exactly one synthesized start');
  const synthesized = starts[1];
  assert.equal(synthesized.source, 'adopted');
  assert.equal(synthesized.synthesized, true);
  assert.equal(synthesized.reason, 'adopted-after-close');
  assert.equal(synthesized.session_id, 'sess-g69a');
  assert.equal(synthesized.project_dir, projectDir);
  assert.equal(result.synthesized, 1);
  assert.ok(infos.some((message) => /synthesized 1/.test(message)));
});

test('an adopted journal that is already open gains no start (G-69)', async (t) => {
  requireCli();
  const { stateRoot, projectDir } = tempRoots('pact-g69b');
  cleanup(t, stateRoot, projectDir);
  const pid = await deadPid();
  const dir = seedSession({
    stateRoot,
    projectDir,
    sessionId: 'sess-g69b',
    pid,
    journal:
      line({ type: 'session_start', ts: '2026-12-10T10:00:00Z', source: 'startup' }) + '\n' +
      line({ type: 'session_end', ts: '2026-12-10T10:00:01Z' }) + '\n' +
      line({ type: 'session_start', ts: '2026-12-10T10:00:02Z', source: 'resume' }) + '\n',
  });
  const before = readJournal(dir).length;

  const { result } = runStart({ stateRoot, projectDir, currentSessionId: 'sess-g69b' });

  assert.equal(readJournal(dir).length, before, 'no event is written while the interval is open');
  assert.equal(result.synthesized, 0);
  assert.equal(result.alreadyStarted, 1);
});

test('two adoptions still write exactly one synthesized start (G-69)', async (t) => {
  requireCli();
  const { stateRoot, projectDir } = tempRoots('pact-g69c');
  cleanup(t, stateRoot, projectDir);
  const pid = await deadPid();
  const dir = seedSession({
    stateRoot,
    projectDir,
    sessionId: 'sess-g69c',
    pid,
    journal:
      line({ type: 'session_start', ts: '2026-12-10T10:00:00Z', source: 'startup' }) + '\n' +
      line({ type: 'session_end', ts: '2026-12-10T10:00:01Z' }) + '\n',
  });

  const first = runStart({ stateRoot, projectDir, currentSessionId: 'sess-g69c' });
  const second = runStart({ stateRoot, projectDir, currentSessionId: 'sess-g69c' });

  const synthesized = readJournal(dir).filter(
    (row) => row.type === 'session_start' && row.synthesized === true,
  );
  assert.equal(synthesized.length, 1, 'the synthesized start is the idempotence witness');
  assert.equal(first.result.synthesized, 1);
  assert.equal(second.result.synthesized, 0);
  assert.equal(second.result.alreadyStarted, 1);
});

test('the synthesized start anchors work that follows the adoption (G-69)', async (t) => {
  requireCli();
  // Models the RESUMED interval, not the recorded pre-adoption shape: the
  // journal ends in a close, the bridge synthesizes the start, and the work
  // follows the start. No live journal is copied. The red twin proves the rule
  // is not vacuous; the green twin proves the synthesized start anchors only
  // work that comes after it. The pre-adoption residue case is the separate
  // recorded-shape witness below.
  const { stateRoot, projectDir } = tempRoots('pact-g69d');
  cleanup(t, stateRoot, projectDir);
  const pid = await deadPid();
  const closedArc =
    line({ type: 'session_start', ts: '2026-12-10T10:00:00Z', source: 'startup' }) + '\n' +
    line({ type: 'lifecycle_decision', ts: '2026-12-10T10:00:01Z' }) + '\n' +
    line({ type: 'session_end', ts: '2026-12-10T10:00:02Z' }) + '\n' +
    line({ type: 'cleanup_summary', ts: '2026-12-10T10:00:03Z' }) + '\n';
  const resumedWork =
    line({ type: 'dispatch_decision', ts: '2026-12-10T11:00:00Z', decision: 'allow' }) + '\n' +
    line({ type: 'agent_handoff', ts: '2026-12-10T11:00:01Z' }) + '\n';
  const redDir = seedSession({
    stateRoot,
    projectDir,
    sessionId: 'sess-g69d-red',
    pid,
    journal: closedArc + resumedWork,
  });
  const greenDir = seedSession({
    stateRoot,
    projectDir,
    sessionId: 'sess-g69d-green',
    pid,
    journal: closedArc,
  });

  assert.deepEqual(
    checkJournalRules(redDir),
    ['work_outside_session', 'work_outside_session'],
    'negative control: without synthesis the close+work+no-start rule still reds',
  );

  runStart({ stateRoot, projectDir, currentSessionId: 'sess-g69d-green' });
  fs.appendFileSync(path.join(greenDir, 'session-journal.jsonl'), resumedWork);

  assert.deepEqual(checkJournalRules(greenDir), [], 'the synthesized start anchors the resumed work');
  const synthesized = readJournal(greenDir).filter(
    (row) => row.type === 'session_start' && row.synthesized === true,
  );
  assert.equal(synthesized.length, 1);
  assert.equal(synthesized[0].source, 'adopted');
  assert.equal(synthesized[0].reason, 'adopted-after-close');
});

test('a missing current journal is reported and never created (G-69)', async (t) => {
  requireCli();
  const { stateRoot, projectDir } = tempRoots('pact-g69e');
  cleanup(t, stateRoot, projectDir);
  const pid = await deadPid();
  const dir = seedSession({
    stateRoot,
    projectDir,
    sessionId: 'sess-g69e',
    pid,
  });

  const { result } = runStart({ stateRoot, projectDir, currentSessionId: 'sess-g69e' });

  assert.equal(result.synthesized, 0);
  assert.equal(result.missing, 1);
  assert.equal(fs.existsSync(path.join(dir, 'session-journal.jsonl')), false);
});

test('an adopted session lost end is repairable after the synthesized start (G-69/B1)', async (t) => {
  requireCli();
  const { stateRoot, projectDir } = tempRoots('pact-g69b1');
  cleanup(t, stateRoot, projectDir);
  const pid = await deadPid();
  const dir = seedSession({
    stateRoot,
    projectDir,
    sessionId: 'sess-g69b1',
    pid,
    journal:
      line({ type: 'session_start', ts: '2026-12-10T10:00:00Z', source: 'startup' }) + '\n' +
      line({ type: 'session_end', ts: '2026-12-10T10:00:01Z' }) + '\n',
  });

  const synth = runStart({ stateRoot, projectDir, currentSessionId: 'sess-g69b1' });
  assert.equal(synth.result.synthesized, 1, 'the adoption synthesizes the start after the close');
  assert.equal(
    readJournal(dir).filter((row) => row.type === 'session_start').length,
    2,
    'close-ending journal: original start + synthesized start',
  );

  // The adopted session's own end is then lost. G-51's sibling scan must see an
  // OPEN interval (last lifecycle event is a start) and append exactly one end;
  // keying on "the journal has any session_end" would skip it forever.
  const repair = run({ stateRoot, projectDir, currentSessionId: 'sess-sibling' });
  const ends = readJournal(dir).filter((row) => row.type === 'session_end');
  assert.equal(ends.length, 2, 'the original end plus exactly one repaired end');
  assert.equal(ends[1].source, 'reconciled');
  assert.equal(ends[1].synthesized, true);
  assert.equal(ends[1].reason, 'disposed-without-session_end');
  assert.equal(repair.result.reconciled, 1);

  // The repaired end closes the interval, so a further adoption is a no-op.
  const again = run({ stateRoot, projectDir, currentSessionId: 'sess-sibling' });
  assert.equal(readJournal(dir).filter((row) => row.type === 'session_end').length, 2);
  assert.equal(again.result.reconciled, 0);
});

test('the recorded close/work/no-start shape keeps its pre-adoption residue after synthesis (G-69)', async (t) => {
  requireCli();
  // The recorded shape: the work was appended to the journal BEFORE the
  // adoption (and before any synthesized start). A start appended at adoption
  // cannot retroactively anchor it, so the residue must stay red; the separate
  // green twin covers the resumed interval.
  const { stateRoot, projectDir } = tempRoots('pact-g69res');
  cleanup(t, stateRoot, projectDir);
  const pid = await deadPid();
  const dir = seedSession({
    stateRoot,
    projectDir,
    sessionId: 'sess-g69-residue',
    pid,
    journal:
      line({ type: 'session_start', ts: '2026-12-10T10:00:00Z', source: 'startup' }) + '\n' +
      line({ type: 'lifecycle_decision', ts: '2026-12-10T10:00:01Z' }) + '\n' +
      line({ type: 'session_end', ts: '2026-12-10T10:00:02Z' }) + '\n' +
      line({ type: 'cleanup_summary', ts: '2026-12-10T10:00:03Z' }) + '\n' +
      line({ type: 'dispatch_decision', ts: '2026-12-10T11:00:00Z', decision: 'allow' }) + '\n' +
      line({ type: 'agent_handoff', ts: '2026-12-10T11:00:01Z' }) + '\n',
  });

  assert.deepEqual(
    checkJournalRules(dir),
    ['work_outside_session', 'work_outside_session'],
    'the recorded shape is red before any synthesis',
  );

  runStart({ stateRoot, projectDir, currentSessionId: 'sess-g69-residue' });

  assert.deepEqual(
    checkJournalRules(dir),
    ['work_outside_session', 'work_outside_session'],
    'pre-adoption work is not retroactively anchored by the synthesized start',
  );
  assert.equal(
    readJournal(dir).filter((row) => row.type === 'session_start' && row.synthesized === true).length,
    1,
    'the adopted interval is still anchored for future work',
  );
});

test('a count-less legacy marker does not keep an open interval unrepairable (G-69/NEW-2)', async (t) => {
  requireCli();
  const { stateRoot, projectDir } = tempRoots('pact-g69m');
  cleanup(t, stateRoot, projectDir);
  const pid = await deadPid();
  const dir = seedSession({
    stateRoot,
    projectDir,
    sessionId: 'sess-g69m',
    pid,
    journal: line({ type: 'session_start', ts: '2026-12-10T10:00:00Z', source: 'startup' }) + '\n',
  });
  // A marker written by a previous release carries no start count. It must not
  // keep the open interval unrepairable after upgrade (the exact B1 symptom).
  fs.writeFileSync(
    path.join(dir, '.session_end_reconciled'),
    JSON.stringify({ reason: 'legacy', at: new Date().toISOString() }),
  );

  const repair = run({ stateRoot, projectDir, currentSessionId: 'sess-sibling' });

  assert.equal(
    readJournal(dir).filter((row) => row.type === 'session_end').length,
    1,
    'the open interval is repaired despite a count-less legacy marker',
  );
  assert.equal(repair.result.reconciled, 1);
  assert.ok(
    fs.existsSync(path.join(dir, '.session_end_reconciled.1')),
    'the repair marks the CURRENT interval by its start count',
  );
});

test('concurrent adoptions of one open interval append exactly one end (G-69/NEW-1)', async (t) => {
  requireCli();
  const { stateRoot, projectDir } = tempRoots('pact-g69race');
  cleanup(t, stateRoot, projectDir);
  const pid = await deadPid();
  const dir = seedSession({
    stateRoot,
    projectDir,
    sessionId: 'sess-g69race',
    pid,
    journal:
      line({ type: 'session_start', ts: '2026-12-10T10:00:00Z', source: 'startup' }) + '\n' +
      line({ type: 'session_end', ts: '2026-12-10T10:00:01Z' }) + '\n' +
      line({ type: 'session_start', ts: '2026-12-10T10:00:02Z', source: 'resume' }) + '\n',
  });
  // The stale marker from the EARLIER interval is in the old shared-name scheme;
  // it must not become a reclaim race window for the new interval.
  fs.writeFileSync(
    path.join(dir, '.session_end_reconciled'),
    JSON.stringify({ starts: 1, at: new Date().toISOString() }),
  );

  const moduleUrl = pathToFileURL(path.join(repoRoot, 'adapters/dsh/lib/reconcile.js')).href;
  const script =
    "import { reconcileSessions } from " + JSON.stringify(moduleUrl) + ";" +
    ' reconcileSessions({ stateRoot: process.env.T_STATE, projectDir: process.env.T_PROJECT,' +
    " currentSessionId: 'sess-other', python: process.env.T_PYTHON," +
    ' pluginRoot: process.env.T_PLUGIN, logger: { info() {}, warn() {} } });';
  const env = {
    ...process.env,
    T_STATE: stateRoot,
    T_PROJECT: projectDir,
    T_PYTHON: PYTHON,
    T_PLUGIN: pluginRoot,
  };
  const runChild = () =>
    new Promise((resolve, reject) => {
      const child = spawn(process.execPath, ['--input-type=module', '-e', script], {
        env,
        stdio: 'ignore',
      });
      child.once('error', reject);
      child.once('exit', (code) =>
        code === 0 ? resolve() : reject(new Error('reconcile child exited ' + code)),
      );
    });

  await Promise.all([runChild(), runChild()]);

  const ends = readJournal(dir).filter((row) => row.type === 'session_end');
  assert.equal(ends.length, 2, 'the original end plus exactly one repaired end');
  assert.equal(
    ends.filter((row) => row.source === 'reconciled').length,
    1,
    'the interval marker admits exactly one writer across concurrent adoptions',
  );
});

test('a later adopted interval is repaired again after an earlier repair (G-69/B1)', async (t) => {
  requireCli();
  const { stateRoot, projectDir } = tempRoots('pact-g69b1b');
  cleanup(t, stateRoot, projectDir);
  const pid = await deadPid();
  const dir = seedSession({
    stateRoot,
    projectDir,
    sessionId: 'sess-g69b1b',
    pid,
    journal:
      line({ type: 'session_start', ts: '2026-12-10T10:00:00Z', source: 'startup' }) + '\n' +
      line({ type: 'session_end', ts: '2026-12-10T10:00:01Z' }) + '\n',
  });

  runStart({ stateRoot, projectDir, currentSessionId: 'sess-g69b1b' });
  const first = run({ stateRoot, projectDir, currentSessionId: 'sess-sibling' });
  assert.equal(first.result.reconciled, 1);
  assert.equal(readJournal(dir).filter((row) => row.type === 'session_end').length, 2);

  // The same session is adopted again: a NEW open interval starts after the
  // repaired end, and the marker from the earlier repair must not cover it.
  const synthAgain = runStart({ stateRoot, projectDir, currentSessionId: 'sess-g69b1b' });
  assert.equal(synthAgain.result.synthesized, 1);

  const second = run({ stateRoot, projectDir, currentSessionId: 'sess-sibling' });
  assert.equal(second.result.reconciled, 1, 'the later open interval is repaired too');
  assert.equal(readJournal(dir).filter((row) => row.type === 'session_end').length, 3);
});
