import test from 'node:test';
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawn, spawnSync } from 'node:child_process';
import { fileURLToPath, pathToFileURL } from 'node:url';
import {
  SESSION_START_MARKER, SESSION_END_MARKER, PINNED_START_MARKER, PINNED_END_MARKER,
  parseManagedOwnership, verifyLiveForeignOwner, ensureSafeTarget, acquireOwnershipLock,
  deriveTrustedProjectScope, bestEffortPinState, mergeOwnership, computeBaseline, readBaseline, sha256Hex,
  observeProcessStartToken, parseRecordedProcessKey, verifyRecordedProcessStart,
} from '../lib/project-memory-guard.js';
import { HarnessWorker } from '../lib/worker.js';

const T = String.fromCharCode(96);
const PACT_MEMORY_START = '<!-- PACT_MEMORY_START -->';
const PACT_MEMORY_END = '<!-- PACT_MEMORY_END -->';
const PACT_MANAGED_START = '<!-- PACT_MANAGED_START: Managed by pact-plugin - do not edit this block -->';
const PACT_MANAGED_END = '<!-- PACT_MANAGED_END -->';
const guardPath = fileURLToPath(new URL('../lib/project-memory-guard.js', import.meta.url));
const REPO_ROOT = path.resolve(import.meta.dirname, '..', '..', '..');
const RESOLVER = { module: 'shared.claude_md_manager', function: 'resolve_managed_document', pluginRoot: '/plugin' };

function liveProcessKey(pid = process.pid) {
  const observed = observeProcessStartToken(pid);
  assert.equal(observed.ok, true, 'real process start observation for fixture: ' + JSON.stringify(observed));
  return pid + ':' + observed.startText;
}

function runPinnedPinStateOracle(cases) {
  const hooksPath = path.join(REPO_ROOT, 'vendor', 'pact-plugin', 'pact-plugin', 'hooks');
  const oracleScript = [
    'import json, sys',
    'from shared.claude_md_drift import _pin_state',
    'documents = json.load(sys.stdin)',
    'print(json.dumps([list(_pin_state(document)) for document in documents]))',
  ].join('\n');
  const run = spawnSync('python3', ['-c', oracleScript], {
    input: JSON.stringify(cases.map((entry) => entry.document)),
    encoding: 'utf8',
    cwd: hooksPath,
    env: { ...process.env, PYTHONPATH: hooksPath, PYTHONDONTWRITEBYTECODE: '1' },
    maxBuffer: 64 * 1024 * 1024,
  });
  assert.equal(run.status, 0, 'real pinned Python _pin_state oracle failed: ' + String(run.stderr || run.error));
  const results = JSON.parse(run.stdout);
  assert.equal(results.length, cases.length);
  return results;
}

function scratch(t) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-guard-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  return root;
}

// Canonical physical spelling of an absent target: realpath of its nearest
// existing ancestor plus the missing basename tail. Lock fixtures must seed
// the same authoritative key the production API derives (including /tmp ->
// /private/tmp on macOS).
function canonicalAbsentTarget(targetPath) {
  const absolute = path.resolve(targetPath);
  const tail = [path.basename(absolute)];
  let cursor = path.dirname(absolute);
  while (true) {
    try { fs.lstatSync(cursor); break; }
    catch (error) {
      if (!error || error.code !== 'ENOENT') throw error;
      const parent = path.dirname(cursor);
      if (parent === cursor) throw error;
      tail.unshift(path.basename(cursor));
      cursor = parent;
    }
  }
  return path.join(fs.realpathSync(cursor), ...tail);
}

function makeBlock({ team = 'team-owner', sessionId = 'session-owner', sessionDir = null, pluginRoot = '/plugin', started = '2026-12-16 12:00:00 UTC' } = {}) {
  const lines = [SESSION_START_MARKER, '## Current Session', '<!-- Auto-managed by session_init hook. Overwritten each session. -->'];
  lines.push('- Resume: ' + T + 'claude --agent PACT:pact-orchestrator --resume ' + sessionId + T);
  lines.push('- Team: ' + T + team + T);
  if (sessionDir !== null) lines.push('- Session dir: ' + T + sessionDir + T);
  if (pluginRoot !== null) lines.push('- Plugin root: ' + T + pluginRoot + T);
  lines.push('- Started: ' + started);
  lines.push(SESSION_END_MARKER);
  return lines.join('\n');
}

test('parse_live_block_exact preserves exact managed span and parsed metadata', () => {
  const block = makeBlock({ sessionDir: '/state/pact-sessions/proj/session-owner', pluginRoot: '/opt/plugin', started: '2026-12-16 12:00:00 UTC' });
  const prefix = '# Host title\n\nhost preface \u2603\n';
  const suffix = '\n\n## Host Notes\nlatest bytes\n';
  const document = prefix + block + suffix;
  const parsed = parseManagedOwnership(document);
  assert.equal(parsed.ok, true);
  assert.equal(parsed.state, 'found');
  assert.equal(parsed.block, block);
  assert.equal(parsed.before, prefix);
  assert.equal(parsed.after, suffix);
  assert.equal(document.slice(parsed.start, parsed.end), block);
  assert.equal(parsed.before + parsed.block + parsed.after, document);
  assert.equal(parsed.metadata.team, 'team-owner');
  assert.equal(parsed.metadata.sessionId, 'session-owner');
  assert.equal(parsed.metadata.sessionDir, '/state/pact-sessions/proj/session-owner');
  assert.equal(parsed.metadata.pluginRoot, '/opt/plugin');
  assert.equal(parsed.metadata.started, '2026-12-16 12:00:00 UTC');
  assert.equal(parsed.team, 'team-owner');
  // Optional lines absent are still a complete pinned-format block.
  const minimal = parseManagedOwnership(makeBlock({ pluginRoot: null }));
  assert.equal(minimal.ok, true);
  assert.equal(minimal.pluginRoot, null);
  assert.equal(minimal.sessionDir, null);
  // Absent markers are reported absent, never invented.
  const absent = parseManagedOwnership('# Host only\n');
  assert.equal(absent.ok, false);
  assert.equal(absent.state, 'absent');
});

test('malformed_left_untouched: malformed markers and blocks are rejected without repair', () => {
  const good = makeBlock();
  const variants = [
    good.replace('## Current Session', '## Other Session'),
    good.replace('<!-- Auto-managed by session_init hook. Overwritten each session. -->', '<!-- edited -->'),
    good.replace('- Team: ' + T + 'team-owner' + T, '- Team: ' + T + 'team-owner' + T + '\n- Extra: injected'),
    good.replace(SESSION_END_MARKER, ''),
    good + '\n' + SESSION_END_MARKER,
    good + '\n' + good,
    good + '\nprose mentioning ' + SESSION_START_MARKER + ' inline\n',
    good + '\n' + T + T + T + '\nunclosed fence\n',
    '<!-- SESSION_START -->\nno heading\n<!-- SESSION_END -->',
  ];
  for (const variant of variants) {
    const before = String(variant);
    const parsed = parseManagedOwnership(variant);
    assert.equal(parsed.ok, false, 'variant must be refused');
    assert.notEqual(parsed.state, 'found');
    assert.equal(variant, before, 'parser is pure and never rewrites input');
  }
  const host = '# Host\n\nmanaged body\n';
  const truncated = mergeOwnership({
    currentDocument: host,
    foreignBlock: '<!-- SESSION_START -->\n## Current Session\nbroken\n<!-- SESSION_END -->',
    bBaseline: { base: '/proj', path: '/proj/CLAUDE.md' },
  });
  assert.equal(truncated.ok, false);
  assert.equal(truncated.document, null);
  assert.equal(truncated.changed, false);
  const malformedCurrent = mergeOwnership({
    currentDocument: good.replace(SESSION_END_MARKER, '') + '\ntrailing',
    foreignBlock: makeBlock({ team: 'team-a' }),
    bBaseline: { base: '/proj', path: '/proj/CLAUDE.md' },
  });
  assert.equal(malformedCurrent.ok, false);
  assert.equal(malformedCurrent.document, null);
  assert.equal(malformedCurrent.changed, false);
});

function writeSession(sessionsRoot, dirName, { team, sessionId, processKey, journal }) {
  const dir = path.join(sessionsRoot, dirName);
  fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
  fs.writeFileSync(path.join(dir, 'pact-session-context.json'), JSON.stringify({
    team_name: team, session_id: sessionId, project_dir: '/proj', started_at: '2026-12-16T00:00:00Z', process_key: processKey,
  }));
  if (journal !== undefined) fs.writeFileSync(path.join(dir, 'session-journal.jsonl'), journal);
  return dir;
}

function verifyFixture(t, name) {
  const root = scratch(t);
  const slug = 'proj-slug';
  const sessionsRoot = path.join(root, 'state', 'pact-sessions', slug);
  fs.mkdirSync(sessionsRoot, { recursive: true, mode: 0o700 });
  return { root, slug, sessionsRoot, dirName: name };
}

function deadPid() {
  const child = spawnSync(process.execPath, ['-e', ''], { encoding: 'utf8' });
  assert.equal(child.status, 0);
  assert.ok(Number.isInteger(child.pid) && child.pid > 0);
  return child.pid;
}

test('ended_or_dead_owner_allows_takeover only on readable session_end or definite ESRCH', (t) => {
  const ended = verifyFixture(t, 'session-ended');
  const endedDir = writeSession(ended.sessionsRoot, ended.dirName, {
    team: 'team-owner', sessionId: 'session-ended', processKey: process.pid + ':live-start',
    journal: '{"type":"session_start"}\n{"type":"session_end"}\n',
  });
  const endedBlock = makeBlock({ team: 'team-owner', sessionId: 'session-ended', sessionDir: endedDir });
  const endedVerdict = verifyLiveForeignOwner({ block: endedBlock, sessionsRoot: ended.sessionsRoot, projectSlug: ended.slug, ctx: { teamName: 'team-other', sessionId: 'session-other' } });
  assert.equal(endedVerdict.ok, true);
  assert.equal(endedVerdict.verdict, 'ended');
  assert.equal(endedVerdict.foreign, true);
  assert.equal(endedVerdict.preserve, false);
  assert.equal(endedVerdict.takeoverAllowed, true);
  assert.equal(endedVerdict.diagnostics.pidAlive, true);
  assert.equal(endedVerdict.diagnostics.journal.ended, true);
  assert.equal(endedVerdict.owner.team, 'team-owner');
  assert.equal(endedVerdict.owner.sessionId, 'session-ended');

  const dead = verifyFixture(t, 'session-dead');
  const dpid = deadPid();
  const deadDir = writeSession(dead.sessionsRoot, dead.dirName, {
    team: 'team-owner', sessionId: 'session-dead', processKey: dpid + ':dead-start',
    journal: '{"type":"session_start"}\n',
  });
  for (const journal of [undefined, '{"type":"session_start"}\n']) {
    const root = scratch(t);
    const sr = path.join(root, 'pact-sessions', dead.slug);
    fs.mkdirSync(sr, { recursive: true, mode: 0o700 });
    const dir = writeSession(sr, 'session-dead', { team: 'team-owner', sessionId: 'session-dead', processKey: dpid + ':dead-start', journal });
    const verdict = verifyLiveForeignOwner({ block: makeBlock({ sessionId: 'session-dead', sessionDir: dir }), sessionsRoot: sr, projectSlug: dead.slug, ctx: { teamName: 'team-other', sessionId: 'session-other' } });
    assert.equal(verdict.verdict, 'dead');
    assert.equal(verdict.preserve, false);
    assert.equal(verdict.takeoverAllowed, true);
    assert.equal(verdict.diagnostics.pidAlive, false);
    assert.equal(verdict.owner.team, 'team-owner');
  }
  // Own identity is self, not foreign. No filesystem lookup is needed.
  const self = verifyLiveForeignOwner({ block: endedBlock, sessionsRoot: ended.sessionsRoot, projectSlug: ended.slug, ctx: { team_name: 'team-owner', session_id: 'session-ended' } });
  assert.equal(self.verdict, 'self');
  assert.equal(self.foreign, false);
  assert.equal(self.preserve, false);
  assert.equal(self.takeoverAllowed, true);
});

test('unknown_pid_or_unreadable_preserves: live and uncertain owners are never stolen', (t) => {
  const liveKey = liveProcessKey();
  const scenarios = [
    { name: 'live-open', team: 'team-owner', sessionId: 'session-live', processKey: liveKey, journal: '{"type":"session_start"}\n', expected: 'live' },
    { name: 'missing-journal', team: 'team-owner', sessionId: 'session-missing', processKey: liveKey, journal: undefined, expected: 'unknown' },
    { name: 'unreadable-journal', team: 'team-owner', sessionId: 'session-unreadable', processKey: liveKey, journal: 'DIRECTORY', expected: 'unknown' },
    { name: 'unknown-pid', team: 'team-owner', sessionId: 'session-unknownpid', processKey: 'not-a-pid', journal: '{"type":"session_start"}\n', expected: 'unknown' },
    { name: 'missing-pid', team: 'team-owner', sessionId: 'session-nopid', processKey: undefined, journal: '{"type":"session_start"}\n', expected: 'unknown' },
    { name: 'identity-team-mismatch', team: 'team-different', sessionId: 'session-mismatch', processKey: liveKey, journal: '{"type":"session_end"}\n', expected: 'unknown' },
    { name: 'identity-session-mismatch', team: 'team-owner', sessionId: 'session-mismatch', processKey: liveKey, journal: '{"type":"session_end"}\n', expected: 'unknown' },
    { name: 'missing-context', noContext: true, team: 'team-owner', sessionId: 'session-missing', processKey: liveKey, journal: '{"type":"session_start"}\n', expected: 'unknown' },
  ];
  for (const scenario of scenarios) {
    const fx = verifyFixture(t, scenario.name);
    const blockSession = scenario.name === 'identity-session-mismatch' ? 'session-mismatch' : scenario.sessionId;
    const sessionKey = scenario.name === 'identity-session-mismatch' ? 'session-other' : scenario.sessionId;
    const block = makeBlock({ team: 'team-owner', sessionId: blockSession });
    const dir = path.join(fx.sessionsRoot, sessionKey);
    if (scenario.noContext) {
      fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
      fs.writeFileSync(path.join(dir, 'session-journal.jsonl'), scenario.journal);
    } else if (scenario.journal === 'DIRECTORY') {
      writeSession(fx.sessionsRoot, sessionKey, { team: scenario.team, sessionId: sessionKey, processKey: scenario.processKey });
      fs.mkdirSync(path.join(dir, 'session-journal.jsonl'));
    } else {
      writeSession(fx.sessionsRoot, sessionKey, { team: scenario.team, sessionId: sessionKey, processKey: scenario.processKey, journal: scenario.journal });
    }
    const verdict = verifyLiveForeignOwner({ block, sessionsRoot: fx.sessionsRoot, projectSlug: fx.slug, ctx: { teamName: 'team-current', sessionId: 'session-current' } });
    assert.equal(verdict.ok, true, scenario.name);
    assert.equal(verdict.verdict, scenario.expected, scenario.name + ' reason=' + verdict.reason);
    assert.equal(verdict.preserve, true, scenario.name);
    assert.equal(verdict.takeoverAllowed, false, scenario.name);
  }
  // Malformed block is unknown/preserve, not a licence to overwrite.
  for (const block of ['', 'not a block', '<!-- SESSION_START -->\nbroken\n<!-- SESSION_END -->', { ok: false }]) {
    const verdict = verifyLiveForeignOwner({ block, sessionsRoot: '/nonexistent', ctx: { teamName: 'a', sessionId: 'b' } });
    assert.equal(verdict.verdict, 'unknown');
    assert.equal(verdict.preserve, true);
    assert.equal(verdict.takeoverAllowed, false);
  }
  const missingRoot = verifyLiveForeignOwner({ block: makeBlock(), sessionsRoot: '/definitely/not/here/pact-sessions', ctx: { teamName: 'a', sessionId: 'b' } });
  assert.equal(missingRoot.verdict, 'unknown');
  assert.equal(missingRoot.preserve, true);
});

test('resumed_live_owner_counted_live_and_confined_or_unreadable_journal_preserves', (t) => {
  const fx = verifyFixture(t, 'owner-resumed');
  const { sessionsRoot, slug } = fx;
  const ctx = { teamName: 'team-other', sessionId: 'session-other' };
  const ownerBlock = (dirName, sessionId = 'session-owner') => makeBlock({ team: 'team-owner', sessionId, sessionDir: path.join(sessionsRoot, dirName) });
  const check = (dirName, sessionId = 'session-owner') => verifyLiveForeignOwner({ block: ownerBlock(dirName, sessionId), sessionsRoot, projectSlug: slug, ctx });
  const liveKey = liveProcessKey();
  // S1: a resumed session journal is [session_start, session_end, session_start].
  // The final lifecycle event wins: the alive resumed owner is live, never 'ended'.
  writeSession(sessionsRoot, 'owner-resumed', {
    team: 'team-owner', sessionId: 'session-owner', processKey: liveKey,
    journal: ['session_start', 'session_end', 'session_start'].map((type) => JSON.stringify({ type })).join('\n') + '\n',
  });
  const resumed = check('owner-resumed');
  assert.equal(resumed.ok, true, JSON.stringify(resumed));
  assert.equal(resumed.verdict, 'live');
  assert.equal(resumed.preserve, true);
  assert.equal(resumed.takeoverAllowed, false);
  assert.equal(resumed.reason, 'identity_match_pid_alive_journal_open');
  assert.equal(resumed.diagnostics.journal.ended, false);
  assert.equal(resumed.diagnostics.journal.lastLifecycle, 'session_start');
  assert.equal(resumed.diagnostics.journal.startCount, 2);
  // Genuine final session_end for the still-existing pid remains an ended takeover.
  writeSession(sessionsRoot, 'owner-resumed', {
    team: 'team-owner', sessionId: 'session-owner', processKey: liveKey,
    journal: ['session_start', 'session_end'].map((type) => JSON.stringify({ type })).join('\n') + '\n',
  });
  const ended = check('owner-resumed');
  assert.equal(ended.verdict, 'ended');
  assert.equal(ended.preserve, false);
  assert.equal(ended.takeoverAllowed, true);
  assert.equal(ended.diagnostics.journal.ended, true);
  // S2: any confinement refusal on the journal is unknown/preserve even when
  // the owner pid is provably dead (ESRCH). Never take over through a refusal.
  const dead = deadPid();
  const setupDead = (dirName, journal) => {
    // Each refusal scenario is a distinct foreign owner so the fixture does not
    // create duplicate identities; uniqueness itself is tested separately.
    const sessionId = 'session-' + dirName.replaceAll('-', '');
    writeSession(sessionsRoot, dirName, { team: 'team-owner', sessionId, processKey: dead + ':1', journal });
    return { sessionId, journalPath: path.join(sessionsRoot, dirName, 'session-journal.jsonl') };
  };
  const cases = [];
  // Leaf symlink pointing at a real outside journal with final session_end.
  const symlinkScenario = setupDead('owner-symlink', undefined);
  const symlinkPath = symlinkScenario.journalPath;
  const victim = path.join(fx.root, 'outside-journal.jsonl');
  const victimBytes = JSON.stringify({ type: 'session_start' }) + '\n' + JSON.stringify({ type: 'session_end' }) + '\n';
  fs.writeFileSync(victim, victimBytes);
  fs.symlinkSync(victim, symlinkPath);
  cases.push({ dirName: 'owner-symlink', sessionId: symlinkScenario.sessionId, reason: 'journal_confinement_refused', refused: true });
  // Non-regular journal path (directory).
  const directoryScenario = setupDead('owner-directory', undefined);
  fs.mkdirSync(directoryScenario.journalPath);
  cases.push({ dirName: 'owner-directory', sessionId: directoryScenario.sessionId, reason: 'journal_confinement_refused', refused: true });
  // Bounded read: oversized regular journal is refused before parsing.
  const oversizedScenario = setupDead('owner-oversized', undefined);
  fs.writeFileSync(oversizedScenario.journalPath, Buffer.alloc(4 * 1024 * 1024 + 1, 0x61), { mode: 0o600 });
  cases.push({ dirName: 'owner-oversized', sessionId: oversizedScenario.sessionId, reason: 'journal_confinement_refused', refused: true });
  // Malformed/unreadable regular journal is unknown/preserve as well (not a confinement refusal).
  const malformedScenario = setupDead('owner-malformed', JSON.stringify({ type: 'session_start' }) + '\n{not-json\n');
  cases.push({ dirName: 'owner-malformed', sessionId: malformedScenario.sessionId, reason: 'journal_unreadable', refused: false });
  for (const entry of cases) {
    const result = check(entry.dirName, entry.sessionId);
    assert.equal(result.ok, true, JSON.stringify(result));
    assert.equal(result.verdict, 'unknown', entry.dirName + ': ' + JSON.stringify(result));
    assert.equal(result.preserve, true, entry.dirName);
    assert.equal(result.takeoverAllowed, false, entry.dirName);
    assert.equal(result.reason, entry.reason, entry.dirName);
    assert.equal(result.diagnostics.pidAlive, false, entry.dirName + ' uses a provably dead pid');
    assert.equal(result.diagnostics.journal.confinementRefused, entry.refused, entry.dirName);
  }
  assert.equal(fs.readFileSync(victim, 'utf8'), victimBytes, 'outside journal victim was never read or modified');
  assert.equal(fs.lstatSync(symlinkPath).isSymbolicLink(), true);
});

function projectTarget(root, name, { createDoc = true, createClaudeDir = true } = {}) {
  const project = path.join(root, name);
  fs.mkdirSync(project, { recursive: true });
  const realProject = fs.realpathSync(project);
  const stateRoot = path.join(root, 'state-' + name);
  fs.mkdirSync(stateRoot, { recursive: true });
  const claudeDir = path.join(realProject, '.claude');
  if (createClaudeDir) fs.mkdirSync(claudeDir, { recursive: true });
  const docPath = path.join(claudeDir, 'CLAUDE.md');
  if (createDoc) fs.writeFileSync(docPath, '# Project\n\nhost line\n');
  const target = {
    path: docPath, base: realProject, realpath: docPath,
    exists: createDoc, canonicalProjectRoot: realProject,
  };
  return { project, realProject, stateRoot, docPath, target };
}

function safeInputs(fx, overrides = {}) {
  return {
    target: fx.target, resolverSource: RESOLVER, trustedCwd: fx.realProject, projectDir: fx.realProject,
    expectedProjectRoot: fx.realProject, stateRoot: fx.stateRoot, homeDir: path.join(fx.realProject, 'unused-home'),
    ...overrides,
  };
}

test('target_refuses_user_global_and_symlink accepts only the canonical project document', (t) => {
  const root = scratch(t);
  const valid = projectTarget(root, 'valid');
  const before = fs.readFileSync(valid.docPath);
  const validBaseline = path.join(fs.realpathSync(valid.stateRoot), 'pact-sessions', path.basename(valid.realProject), 'claude-md-baseline.json');
  const ok = ensureSafeTarget(safeInputs(valid, { expectedBaselinePath: validBaseline }));
  assert.equal(ok.ok, true, JSON.stringify(ok));
  assert.equal(ok.safe, true);
  assert.equal(ok.canonicalBaselinePath, validBaseline);
  assert.equal(ok.path, valid.target.path);
  assert.equal(ok.realpath, valid.target.realpath);
  assert.equal(ok.canonicalProjectRoot, valid.realProject);
  assert.deepEqual(fs.readFileSync(valid.docPath), before, 'validation must not write');
  // Root-level CLAUDE.md is canonical too when it is the first existing document.
  const rootOnly = projectTarget(root, 'root-doc-only', { createDoc: false });
  const rootDocPath = path.join(rootOnly.realProject, 'CLAUDE.md');
  fs.writeFileSync(rootDocPath, '# Root doc\n');
  const rootDoc = ensureSafeTarget(safeInputs(rootOnly, { target: { ...rootOnly.target, path: rootDocPath, realpath: rootDocPath, exists: true } }));
  assert.equal(rootDoc.ok, true, JSON.stringify(rootDoc));
  assert.equal(rootDoc.path, rootDocPath);
  // Fresh project with absent .claude dir and absent target is the upstream canonical absent path.
  const fresh = projectTarget(root, 'fresh', { createDoc: false, createClaudeDir: false });
  const freshOk = ensureSafeTarget(safeInputs(fresh));
  assert.equal(freshOk.ok, true, JSON.stringify(freshOk));
  assert.equal(freshOk.existed, false);
  assert.equal(freshOk.canonicalBaselinePath, path.join(fs.realpathSync(fresh.stateRoot), 'pact-sessions', 'fresh', 'claude-md-baseline.json'));
  assert.equal(fs.existsSync(path.join(fresh.realProject, '.claude')), false, 'validation must not create directories');
  // Both user-global documents are refused even when the resolver claims them as project root.
  const home = path.join(root, 'home');
  fs.mkdirSync(path.join(home, '.claude'), { recursive: true });
  const realHome = fs.realpathSync(home);
  for (const p of [path.join(realHome, 'CLAUDE.md'), path.join(realHome, '.claude', 'CLAUDE.md')]) {
    fs.writeFileSync(p, 'private global instructions\n');
    const global = ensureSafeTarget({
      target: { path: p, base: realHome, realpath: p, exists: true, canonicalProjectRoot: realHome },
      resolverSource: RESOLVER, trustedCwd: realHome, projectDir: realHome, expectedProjectRoot: realHome,
      stateRoot: path.join(root, 'state-home'), homeDir: realHome,
    });
    assert.equal(global.ok, false);
    assert.equal(global.safe, false);
    assert.equal(global.reason, 'user_global_document_refused');
    assert.equal(fs.readFileSync(p, 'utf8'), 'private global instructions\n');
  }
  // Leaf symlink to a victim outside the project is refused without touching either.
  const leaf = projectTarget(root, 'leaf', { createDoc: false });
  const victim = path.join(root, 'victim-leaf.md');
  fs.writeFileSync(victim, 'victim bytes\n');
  fs.symlinkSync(victim, leaf.docPath);
  const leafResult = ensureSafeTarget(safeInputs(leaf, { target: { ...leaf.target, exists: true } }));
  assert.equal(leafResult.ok, false);
  assert.equal(leafResult.reason, 'target_symlink_refused');
  assert.equal(fs.readlinkSync(leaf.docPath), victim);
  assert.equal(fs.readFileSync(victim, 'utf8'), 'victim bytes\n');
  // Symlinked .claude parent escaping to another directory is refused.
  const escape = projectTarget(root, 'escape', { createDoc: false, createClaudeDir: false });
  const outside = path.join(root, 'outside-dir');
  fs.mkdirSync(outside);
  fs.symlinkSync(outside, path.join(escape.realProject, '.claude'));
  const escapeResult = ensureSafeTarget(safeInputs(escape));
  assert.equal(escapeResult.ok, false);
  assert.equal(escapeResult.safe, false);
  assert.deepEqual(fs.readdirSync(outside), []);
  // Wrong resolver function, wrong expected root and direct file target fail closed.
  assert.equal(ensureSafeTarget(safeInputs(valid, { resolverSource: { ...RESOLVER, function: 'resolve_other' } })).ok, false);
  assert.equal(ensureSafeTarget(safeInputs(valid, { expectedProjectRoot: fs.realpathSync(path.join(root, 'outside-dir')) })).reason, 'expected_project_root_mismatch');
  const direct = path.join(valid.realProject, 'notes.md');
  fs.writeFileSync(direct, 'x\n');
  assert.equal(ensureSafeTarget(safeInputs(valid, { target: { ...valid.target, path: direct, realpath: direct, exists: true } })).ok, false);
});

test('baseline_claim_independently_derived_and_forged_paths_refused', (t) => {
  const root = fs.realpathSync(scratch(t));
  const valid = projectTarget(root, 'valid');
  const canonicalState = fs.realpathSync(valid.stateRoot);
  const derived = path.join(canonicalState, 'pact-sessions', 'valid', 'claude-md-baseline.json');
  const original = fs.readFileSync(valid.docPath, 'utf8');
  const refuse = (label, overrides, reason) => {
    const result = ensureSafeTarget(safeInputs(valid, overrides));
    assert.equal(result.ok, false, label + ': ' + JSON.stringify(result));
    assert.equal(result.safe, false, label);
    assert.equal(result.reason, reason, label + ': ' + JSON.stringify(result));
    assert.equal(fs.readFileSync(valid.docPath, 'utf8'), original, label + ': target never written');
  };
  const validBoth = ensureSafeTarget(safeInputs(valid, { baselinePath: derived, expectedBaselinePath: derived }));
  assert.equal(validBoth.ok, true, JSON.stringify(validBoth));
  assert.equal(validBoth.canonicalBaselinePath, derived);
  assert.equal(fs.existsSync(derived), false, 'validation derives but never creates the baseline');
  const slugDir = path.dirname(derived);
  const forged = [
    ['target document as baseline', valid.target.path, 'baseline_path_invalid'],
    ['unrelated task artifact', path.join(canonicalState, 'tasks', 'team', 'task-1.json'), 'baseline_path_invalid'],
    ['arbitrary json name', path.join(slugDir, 'other.json'), 'baseline_path_invalid'],
    ['nested under baseline directory', path.join(slugDir, 'nested', 'claude-md-baseline.json'), 'baseline_path_mismatch'],
    ['other state root', path.join(root, 'other-state', 'pact-sessions', 'valid', 'claude-md-baseline.json'), 'baseline_path_mismatch'],
    ['sibling project', path.join(canonicalState, 'pact-sessions', 'sibling', 'claude-md-baseline.json'), 'baseline_path_mismatch'],
    ['other project slug', path.join(canonicalState, 'pact-sessions', 'other', 'claude-md-baseline.json'), 'baseline_path_mismatch'],
    ['traversal segment', slugDir + '/../valid/claude-md-baseline.json', 'baseline_path_invalid'],
    ['dot segment', slugDir + '/./claude-md-baseline.json', 'baseline_path_invalid'],
    ['relative path', 'pact-sessions/valid/claude-md-baseline.json', 'baseline_path_invalid'],
    ['backslash spelling', derived.split('/').join('\\'), 'baseline_path_invalid'],
    ['trailing separator', derived + '/', 'baseline_path_invalid'],
    ['NUL suffix', derived + '\0', 'baseline_path_invalid'],
  ];
  for (const [label, forgedPath, reason] of forged) {
    refuse(label + ' (expectedBaselinePath)', { expectedBaselinePath: forgedPath }, reason);
    refuse(label + ' (baselinePath)', { baselinePath: forgedPath }, reason);
  }
  // A symlink at the independently derived baseline is refused, never followed.
  fs.mkdirSync(slugDir, { recursive: true, mode: 0o700 });
  const victim = path.join(root, 'baseline-victim.json');
  fs.writeFileSync(victim, '{"victim":"untouched"}\n', { mode: 0o640 });
  fs.symlinkSync(victim, derived);
  refuse('derived baseline symlink', { expectedBaselinePath: derived }, 'baseline_symlink_refused');
  refuse('derived baseline symlink without claim', {}, 'baseline_symlink_refused');
  assert.equal(fs.lstatSync(derived).isSymbolicLink(), true);
  assert.equal(fs.readFileSync(victim, 'utf8'), '{"victim":"untouched"}\n');
  fs.unlinkSync(derived);
  // A non-regular file at the derived baseline is refused.
  fs.mkdirSync(derived);
  refuse('derived baseline directory', {}, 'baseline_not_regular_file');
  fs.rmdirSync(derived);
  // A nested claim through a symlink leaf points at another parent and cannot match; it is never read or followed.
  const claimParent = path.join(root, 'claim-parent');
  fs.mkdirSync(claimParent);
  const claimLink = path.join(claimParent, 'claude-md-baseline.json');
  fs.symlinkSync(victim, claimLink);
  refuse('symlinked baseline claim elsewhere', { baselinePath: claimLink }, 'baseline_path_mismatch');
  assert.equal(fs.lstatSync(claimLink).isSymbolicLink(), true);
  assert.equal(fs.readFileSync(victim, 'utf8'), '{"victim":"untouched"}\n');
  // Symlinked pact-sessions parent or slug parent is refused without touching the outside directory.
  const symSessions = projectTarget(root, 'symsess');
  const outsideSessions = path.join(root, 'outside-sessions');
  fs.mkdirSync(outsideSessions);
  fs.symlinkSync(outsideSessions, path.join(symSessions.stateRoot, 'pact-sessions'));
  const parentRefusal = ensureSafeTarget(safeInputs(symSessions));
  assert.equal(parentRefusal.ok, false);
  assert.equal(parentRefusal.reason, 'baseline_parent_unsafe');
  assert.deepEqual(fs.readdirSync(outsideSessions), []);
  const symSlug = projectTarget(root, 'symslug');
  const realSessions = path.join(symSlug.stateRoot, 'pact-sessions');
  fs.mkdirSync(realSessions, { mode: 0o700 });
  const outsideSlug = path.join(root, 'outside-slug');
  fs.mkdirSync(outsideSlug);
  fs.symlinkSync(outsideSlug, path.join(realSessions, 'symslug'));
  const slugRefusal = ensureSafeTarget(safeInputs(symSlug));
  assert.equal(slugRefusal.ok, false);
  assert.equal(slugRefusal.reason, 'baseline_parent_unsafe');
  assert.deepEqual(fs.readdirSync(outsideSlug), []);
  // Native /tmp lexical alias in the state root and resolver claim resolves to one physical baseline.
  const aliasRoot = fs.mkdtempSync('/tmp/pact-guard-baseline-alias-');
  t.after(() => fs.rmSync(aliasRoot, { recursive: true, force: true }));
  const physicalAliasRoot = fs.realpathSync(aliasRoot);
  const aliasProject = path.join(physicalAliasRoot, 'alias-project');
  fs.mkdirSync(path.join(aliasProject, '.claude'), { recursive: true });
  const aliasDoc = path.join(aliasProject, '.claude', 'CLAUDE.md');
  fs.writeFileSync(aliasDoc, '# alias project\n');
  const aliasStateRaw = path.join(aliasRoot, 'state');
  fs.mkdirSync(aliasStateRaw);
  const aliasStatePhysical = fs.realpathSync(aliasStateRaw);
  const aliasClaim = path.join(aliasStateRaw, 'pact-sessions', 'alias-project', 'claude-md-baseline.json');
  const aliasResult = ensureSafeTarget({
    target: { path: aliasDoc, base: aliasProject, realpath: aliasDoc, exists: true, canonicalProjectRoot: aliasProject },
    resolverSource: RESOLVER, trustedCwd: aliasProject, projectDir: aliasProject, stateRoot: aliasStateRaw,
    homeDir: path.join(root, 'unused-home'), expectedBaselinePath: aliasClaim, baselinePath: aliasClaim,
  });
  assert.equal(aliasResult.ok, true, JSON.stringify(aliasResult));
  assert.equal(aliasResult.canonicalBaselinePath, path.join(aliasStatePhysical, 'pact-sessions', 'alias-project', 'claude-md-baseline.json'));
});

test('pinned_project_slug_differential_matches_vendor_baseline_derivation', (t) => {
  const root = fs.realpathSync(scratch(t));
  const stateRoot = path.join(root, 'state');
  fs.mkdirSync(stateRoot, { mode: 0o700 });
  const names = ['plain-project', 'my  project!!', '项目—café😀', '...', '__under-score__', 'dots.and.dots', 'tab\tname', 'emoji😀😀x', 'a/b'.replace('/', '-')];
  const projects = names.map((name, index) => {
    const lexical = path.join(root, 'projects', name);
    fs.mkdirSync(path.join(lexical, '.claude'), { recursive: true });
    const real = fs.realpathSync(lexical);
    const doc = path.join(real, '.claude', 'CLAUDE.md');
    fs.writeFileSync(doc, '# Host ' + index + '\n');
    return { name, lexical, real, doc };
  });
  const aliasProject = path.join(root, 'alias-for-unicode');
  fs.symlinkSync(projects[2].real, aliasProject, 'dir');
  const hooks = path.join(REPO_ROOT, 'vendor', 'pact-plugin', 'pact-plugin', 'hooks');
  const oracleScript = [
    'import json, sys',
    'from shared.pact_context import project_slug, _build_session_path',
    'out = []',
    'for project in json.loads(sys.argv[1]):',
    '    slug = project_slug(project)',
    '    baseline = _build_session_path(slug, "probe-session").parent / "claude-md-baseline.json"',
    '    out.append({"slug": baseline.parent.name, "baseline": str(baseline.resolve(strict=False))})',
    'print(json.dumps(out))',
  ].join('\n');
  const oracle = spawnSync('python3', ['-c', oracleScript, JSON.stringify(projects.map((p) => p.real))], {
    encoding: 'utf8', env: { ...process.env, CLAUDE_CONFIG_DIR: stateRoot, PYTHONPATH: hooks },
  });
  assert.equal(oracle.status, 0, 'vendor oracle failed: ' + oracle.stderr);
  const expected = JSON.parse(oracle.stdout);
  const verify = (project, lexicalCwd) => {
    const result = ensureSafeTarget({
      target: { path: project.doc, base: project.real, realpath: project.doc, exists: true, canonicalProjectRoot: project.real },
      resolverSource: RESOLVER, trustedCwd: lexicalCwd, projectDir: lexicalCwd, stateRoot, homeDir: path.join(root, 'unused-home'),
    });
    assert.equal(result.ok, true, project.name + ': ' + JSON.stringify(result));
    const index = projects.findIndex((p) => p.real === project.real);
    const pinned = expected[index];
    assert.equal(path.basename(path.dirname(result.canonicalBaselinePath)), pinned.slug, project.name + ' slug parity');
    assert.equal(result.canonicalBaselinePath, pinned.baseline, project.name + ' baseline parity');
  };
  for (const project of projects) verify(project, project.real);
  verify(projects[2], aliasProject);
});

test('sec_r2_01_ensure_safe_target_returns_canonical_target_for_symlink_and_tmp_aliases', (t) => {
  // SEC-R2-01: validation must not hand its caller a lexical alias as identity.
  // Both a legitimate symlinked project directory and the platform /tmp alias
  // (macOS /tmp -> /private/tmp) are accepted only after realpath, and every
  // successful result reports the same physical canonical document path.
  const root = fs.mkdtempSync('/tmp/pact-guard-canonical-');
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const physicalRoot = fs.realpathSync(root);
  const stateRoot = path.join(root, 'state');
  fs.mkdirSync(stateRoot);
  const home = path.join(root, 'home');
  fs.mkdirSync(home);
  const check = (target, trustedCwd, projectDir, canonicalRoot, canonicalTarget) => {
    const result = ensureSafeTarget({
      target, resolverSource: RESOLVER, trustedCwd, projectDir, stateRoot, homeDir: home,
    });
    assert.equal(result.ok, true, JSON.stringify(result));
    assert.equal(result.safe, true);
    assert.equal(result.path, canonicalTarget, 'returned path is physically canonical');
    assert.equal(result.canonicalTarget, canonicalTarget);
    assert.equal(result.realpath, canonicalTarget);
    assert.equal(result.base, canonicalRoot);
    assert.equal(result.canonicalProjectRoot, canonicalRoot);
    return result;
  };
  // Existing document through a symlinked project directory (alias spelling).
  const existingReal = path.join(physicalRoot, 'existing-real');
  fs.mkdirSync(path.join(existingReal, '.claude'), { recursive: true });
  const existingCanonical = path.join(existingReal, '.claude', 'CLAUDE.md');
  fs.writeFileSync(existingCanonical, '# existing host bytes\n');
  const existingLink = path.join(physicalRoot, 'existing-link');
  fs.symlinkSync(existingReal, existingLink, 'dir');
  const existingAlias = path.join(existingLink, '.claude', 'CLAUDE.md');
  assert.notEqual(existingAlias, existingCanonical);
  const existingOk = check({
    path: existingAlias, base: existingReal, realpath: existingCanonical, canonicalProjectRoot: existingReal, exists: true,
  }, existingLink, existingLink, existingReal, existingCanonical);
  assert.equal(existingOk.existed, true);
  assert.equal(fs.readFileSync(existingCanonical, 'utf8'), '# existing host bytes\n');
  // Absent document through a symlinked project directory: canonical path is
  // derived from the real directory and missing .claude/CLAUDE.md tail.
  const absentReal = path.join(physicalRoot, 'absent-real');
  fs.mkdirSync(absentReal);
  const absentLink = path.join(physicalRoot, 'absent-link');
  fs.symlinkSync(absentReal, absentLink, 'dir');
  const absentAlias = path.join(absentLink, '.claude', 'CLAUDE.md');
  const absentCanonical = path.join(absentReal, '.claude', 'CLAUDE.md');
  const absentOk = check({
    path: absentAlias, base: absentReal, realpath: absentCanonical, canonicalProjectRoot: absentReal, exists: false,
  }, absentLink, absentLink, absentReal, absentCanonical);
  assert.equal(absentOk.existed, false);
  assert.equal(fs.existsSync(path.join(absentReal, '.claude')), false, 'validation creates neither alias target nor parent');
  // Native /tmp alias (raw root differs from its physical /private/tmp path on macOS)
  // for both an existing regular document and an absent document.
  const nativeExistingReal = path.join(physicalRoot, 'native-existing-real');
  fs.mkdirSync(path.join(nativeExistingReal, '.claude'), { recursive: true });
  const nativeExistingCanonical = path.join(nativeExistingReal, '.claude', 'CLAUDE.md');
  fs.writeFileSync(nativeExistingCanonical, '# native existing\n');
  const nativeExistingAlias = path.join(root, 'native-existing-real', '.claude', 'CLAUDE.md');
  const nativeExistingOk = check({
    path: nativeExistingAlias, base: nativeExistingReal, realpath: nativeExistingCanonical,
    canonicalProjectRoot: nativeExistingReal, exists: true,
  }, path.join(root, 'native-existing-real'), path.join(root, 'native-existing-real'), nativeExistingReal, nativeExistingCanonical);
  assert.equal(nativeExistingOk.existed, true);
  const nativeAbsentReal = path.join(physicalRoot, 'native-absent-real');
  fs.mkdirSync(nativeAbsentReal);
  const nativeAbsentCanonical = path.join(nativeAbsentReal, '.claude', 'CLAUDE.md');
  const nativeAbsentAlias = path.join(root, 'native-absent-real', '.claude', 'CLAUDE.md');
  const nativeAbsentOk = check({
    path: nativeAbsentAlias, base: nativeAbsentReal, realpath: nativeAbsentCanonical,
    canonicalProjectRoot: nativeAbsentReal, exists: false,
  }, path.join(root, 'native-absent-real'), path.join(root, 'native-absent-real'), nativeAbsentReal, nativeAbsentCanonical);
  assert.equal(nativeAbsentOk.existed, false);
  assert.equal(fs.existsSync(path.join(nativeAbsentReal, '.claude')), false);
  assert.equal(fs.readFileSync(nativeExistingCanonical, 'utf8'), '# native existing\n');
});

test('independent_scope_derivation_validates_rpc_claims_for_normal_subdir_and_linked_worktree', (t) => {
  const root = fs.realpathSync(scratch(t));
  const repo = path.join(root, 'repo');
  fs.mkdirSync(repo);
  // Fixture construction must not inherit a developer's global excludes,
  // hooks, or command-scope config; the repository commands remain real git.
  const gitEnv = { ...process.env, GIT_CONFIG_GLOBAL: '/dev/null', GIT_CONFIG_NOSYSTEM: '1' };
  for (const key of Object.keys(gitEnv)) {
    if (/^GIT_CONFIG_(COUNT|KEY_[0-9]+|VALUE_[0-9]+|PARAMETERS)$/.test(key)) delete gitEnv[key];
  }
  const git = (cwd, ...args) => {
    const result = spawnSync('git', ['-C', cwd, '-c', 'core.excludesFile=/dev/null', ...args], {
      encoding: 'utf8', env: gitEnv,
    });
    assert.equal(result.status, 0, 'git ' + args.join(' ') + ': ' + result.stderr);
    return result.stdout;
  };
  git(repo, 'init', '-q');
  git(repo, 'config', 'user.name', 'Parity Test');
  git(repo, 'config', 'user.email', 'parity@example.invalid');
  fs.mkdirSync(path.join(repo, '.claude'));
  const mainDoc = path.join(repo, '.claude', 'CLAUDE.md');
  fs.writeFileSync(mainDoc, '# Main checkout memory\n');
  git(repo, 'add', '.');
  git(repo, 'commit', '-q', '-m', 'initial memory');
  const stateRoot = path.join(root, 'state');
  fs.mkdirSync(stateRoot);
  const homeDir = path.join(root, 'unused-home');
  const rpcFor = (rootDir, baseDir, docPath, { exists = true, overrides = {} } = {}) => ({
    path: docPath, base: baseDir, realpath: docPath, exists, canonicalProjectRoot: rootDir, ...overrides,
  });
  const invoke = ({ target, trustedCwd = repo, projectDir = repo, ...overrides }) => ensureSafeTarget({
    target, resolverSource: RESOLVER, trustedCwd, projectDir, stateRoot, homeDir, ...overrides,
  });
  // Normal checkout: independently derived from trustedCwd/projectDir and real .git dir.
  const normalScope = deriveTrustedProjectScope({ trustedCwd: repo, projectDir: repo });
  assert.equal(normalScope.ok, true, JSON.stringify(normalScope));
  assert.equal(normalScope.kind, 'normal-checkout');
  assert.equal(normalScope.root, repo);
  assert.equal(normalScope.base, repo);
  assert.equal(normalScope.target, mainDoc);
  const normalTarget = rpcFor(repo, repo, mainDoc);
  const normal = invoke({ target: normalTarget });
  assert.equal(normal.ok, true, JSON.stringify(normal));
  assert.equal(normal.projectKind, 'normal-checkout');
  // Normal checkout subdir with its own document: that subdir is the pinned memory root.
  const ownSub = path.join(repo, 'packages', 'own');
  fs.mkdirSync(path.join(ownSub, '.claude'), { recursive: true });
  const ownDoc = path.join(ownSub, '.claude', 'CLAUDE.md');
  fs.writeFileSync(ownDoc, '# Subproject memory\n');
  const ownScope = deriveTrustedProjectScope({ trustedCwd: ownSub, projectDir: ownSub });
  assert.equal(ownScope.ok, true, JSON.stringify(ownScope));
  assert.equal(ownScope.kind, 'normal-subdir');
  assert.equal(ownScope.root, ownSub);
  assert.equal(ownScope.base, ownSub);
  assert.equal(ownScope.target, ownDoc);
  const ownResult = invoke({ target: rpcFor(ownSub, ownSub, ownDoc), trustedCwd: ownSub, projectDir: ownSub });
  assert.equal(ownResult.ok, true, JSON.stringify(ownResult));
  assert.equal(ownResult.projectKind, 'normal-subdir');
  // Normal checkout subdir without its own document falls back to the enclosing main document.
  const plainSub = path.join(repo, 'packages', 'plain');
  fs.mkdirSync(plainSub, { recursive: true });
  const plainScope = deriveTrustedProjectScope({ trustedCwd: plainSub, projectDir: plainSub });
  assert.equal(plainScope.ok, true, JSON.stringify(plainScope));
  assert.equal(plainScope.kind, 'normal-subdir');
  assert.equal(plainScope.root, plainSub);
  assert.equal(plainScope.base, repo);
  assert.equal(plainScope.target, mainDoc);
  const plainResult = invoke({ target: rpcFor(plainSub, repo, mainDoc), trustedCwd: plainSub, projectDir: plainSub });
  assert.equal(plainResult.ok, true, JSON.stringify(plainResult));
  assert.equal(plainResult.projectKind, 'normal-subdir');
  // Forged resolver claims are refused against the independently derived scope.
  const forgedRoot = invoke({ target: rpcFor(ownSub, repo, mainDoc) });
  assert.equal(forgedRoot.ok, false);
  assert.equal(forgedRoot.reason, 'project_root_mismatch');
  const outside = path.join(root, 'outside');
  fs.mkdirSync(outside);
  const forgedBase = invoke({ target: rpcFor(repo, outside, mainDoc) });
  assert.equal(forgedBase.ok, false);
  assert.equal(forgedBase.reason, 'project_base_mismatch');
  const fakeDoc = path.join(repo, 'CLAUDE.md');
  const forgedTarget = invoke({ target: rpcFor(repo, repo, fakeDoc, { exists: false }) });
  assert.equal(forgedTarget.ok, false);
  assert.equal(forgedTarget.reason, 'project_target_mismatch');
  const forgedProjectDir = invoke({ target: normalTarget, trustedCwd: repo, projectDir: ownSub });
  assert.equal(forgedProjectDir.ok, false);
  assert.equal(forgedProjectDir.reason, 'project_dir_untrusted');
  const missingTrusted = invoke({ target: normalTarget, trustedCwd: null, projectDir: repo });
  assert.equal(missingTrusted.ok, false);
  assert.equal(missingTrusted.reason, 'trusted_cwd_unavailable');
  // Optional expected root is checked against derived scope, never used as the anchor.
  const wrongExpected = invoke({ target: normalTarget, expectedProjectRoot: ownSub });
  assert.equal(wrongExpected.ok, false);
  assert.equal(wrongExpected.reason, 'expected_project_root_mismatch');
  // Linked worktree: .git gitfile -> admin gitdir/commondir/back-pointer resolves the main checkout.
  const linked = path.join(root, 'linked-worktree');
  git(repo, 'worktree', 'add', '-q', '-b', 'parity-linked', linked);
  const linkedSub = path.join(linked, 'packages', 'app');
  fs.mkdirSync(linkedSub, { recursive: true });
  const linkedScope = deriveTrustedProjectScope({ trustedCwd: linkedSub, projectDir: linkedSub });
  assert.equal(linkedScope.ok, true, JSON.stringify(linkedScope));
  assert.equal(linkedScope.kind, 'linked-worktree');
  assert.equal(linkedScope.root, repo);
  assert.equal(linkedScope.base, repo);
  assert.equal(linkedScope.target, mainDoc);
  assert.equal(linkedScope.checkoutRoot, linked);
  const linkedTarget = rpcFor(repo, repo, mainDoc);
  const linkedResult = invoke({ target: linkedTarget, trustedCwd: linkedSub, projectDir: linkedSub });
  assert.equal(linkedResult.ok, true, JSON.stringify(linkedResult));
  assert.equal(linkedResult.projectKind, 'linked-worktree');
  const forgedLinkedRoot = invoke({ target: rpcFor(linked, repo, mainDoc), trustedCwd: linkedSub, projectDir: linkedSub });
  assert.equal(forgedLinkedRoot.ok, false);
  assert.equal(forgedLinkedRoot.reason, 'project_root_mismatch');
  const forgedLinkedBase = invoke({ target: rpcFor(repo, linkedSub, mainDoc), trustedCwd: linkedSub, projectDir: linkedSub });
  assert.equal(forgedLinkedBase.ok, false);
  assert.equal(forgedLinkedBase.reason, 'project_base_mismatch');
  // Malformed or symlinked .git metadata fails closed as unresolved.
  const malformed = path.join(root, 'malformed');
  fs.mkdirSync(malformed);
  fs.writeFileSync(path.join(malformed, '.git'), 'not-a-gitdir-pointer\n');
  const malformedScope = deriveTrustedProjectScope({ trustedCwd: malformed, projectDir: malformed });
  assert.equal(malformedScope.ok, false);
  assert.equal(malformedScope.reason, 'project_root_unresolved');
  fs.writeFileSync(path.join(malformed, '.git'), 'gitdir: ' + path.join(root, 'missing-admin-dir') + '\n');
  assert.equal(deriveTrustedProjectScope({ trustedCwd: malformed, projectDir: malformed }).reason, 'project_root_unresolved');
  const symlinkedGit = path.join(root, 'symlinked-git');
  fs.mkdirSync(symlinkedGit);
  fs.symlinkSync(path.join(repo, '.git'), path.join(symlinkedGit, '.git'));
  assert.equal(deriveTrustedProjectScope({ trustedCwd: symlinkedGit, projectDir: symlinkedGit }).reason, 'project_root_unresolved');
  const unresolved = invoke({ target: normalTarget, trustedCwd: malformed, projectDir: malformed });
  assert.equal(unresolved.ok, false);
  assert.equal(unresolved.reason, 'project_root_unresolved');
});

test('lock_exclusive_two_processes_second_waits: exclusive lock, wrong token and unsafe paths', async (t) => {
  const root = scratch(t);
  const stateRoot = path.join(root, 'state');
  fs.mkdirSync(stateRoot);
  const targetPath = path.join(root, 'project', '.claude', 'CLAUDE.md');
  const holder = acquireOwnershipLock({ stateRoot, targetPath, timeoutMs: 1000, pollMs: 20 });
  assert.equal(holder.ok, true, JSON.stringify(holder));
  assert.equal(holder.attempts, 1);
  assert.match(holder.token, /^[0-9a-f]{48}$/);
  const lockDir = path.join(fs.realpathSync(stateRoot), 'project-memory-locks');
  assert.equal(fs.statSync(lockDir).mode & 0o777, 0o700);
  assert.equal(path.dirname(holder.lockPath), lockDir);
  assert.equal(fs.statSync(holder.lockPath).mode & 0o777, 0o600);
  const stored = JSON.parse(fs.readFileSync(holder.lockPath, 'utf8'));
  assert.equal(stored.token, holder.token);
  assert.equal(stored.pid, process.pid);
  assert.equal(stored.targetPath, canonicalAbsentTarget(targetPath), 'stored lock target is the filesystem-canonical path');
  assertCanonicalLockRecord(stored);
  // Same-process contender times out while the holder is alive; it never steals.
  // Inject the clock and process lookup so a delayed ps liveness probe deterministically
  // consumes timeout budget instead of racing the real wall clock in this assertion.
  let virtualNow = 1000;
  const virtualSleeps = [];
  let startProbes = 0;
  const delayedStartLookup = (pid) => {
    startProbes += 1;
    virtualNow += 35;
    return pid === process.pid ? stored.start : null;
  };
  const blocked = acquireOwnershipLock({
    stateRoot, targetPath, timeoutMs: 140, pollMs: 20,
    now: () => virtualNow,
    sleep: (ms) => { virtualSleeps.push(ms); virtualNow += ms; },
    isPidAlive: (pid) => (pid === process.pid ? true : null),
    startIdentityOf: delayedStartLookup,
  });
  assert.equal(blocked.ok, false);
  assert.equal(blocked.code, 'LOCK_TIMEOUT');
  assert.equal(blocked.reason, 'held_by_live_owner');
  assert.ok(blocked.attempts >= 2, 'live contention retried after delayed lookup');
  assert.ok(virtualSleeps.length >= 1, 'contender yielded between probes');
  assert.ok(startProbes >= blocked.attempts + 1, 'each contention round performed a delayed process-start lookup');
  assert.ok(virtualNow - 1000 >= 140, 'virtual budget exhausted only after modeled probes and bounded sleeps');
  assert.equal(JSON.parse(fs.readFileSync(holder.lockPath, 'utf8')).token, holder.token);
  assert.equal(fs.readFileSync(holder.lockPath, 'utf8'), JSON.stringify(stored) + '\n', 'live owner lock bytes untouched');
  const initialRelease = holder.release();
  assert.equal(initialRelease.released, true, JSON.stringify(initialRelease));
  assert.equal(fs.existsSync(holder.lockPath), false, 'initial holder lock removed before later owner-token checks');
  // Real two-process exclusion with deterministic handoff: the child's injected
  // synchronous sleep publishes a full WAITING line only after it has actually
  // observed the held lock and returned from a delayed process-start probe. It
  // stays inside bounded contention (Atomics.wait polls the parent marker) until
  // the parent observes that line and releases its own token. No wall-clock race.
  const childCode = [
    "import fs from 'node:fs';",
    "import { acquireOwnershipLock } from " + JSON.stringify(pathToFileURL(guardPath).href) + ";",
    "const waitArray = new Int32Array(new SharedArrayBuffer(4));",
    "const pause = (ms) => Atomics.wait(waitArray, 0, 0, ms);",
    "let sleepCalls = 0;",
    "let sawMarker = false;",
    "const ownerPid = Number(process.env.G_OWNER_PID);",
    "const delayedStartLookup = (pid) => { pause(40); if (pid === ownerPid) return process.env.G_OWNER_START; if (pid === process.pid) return process.env.G_CHILD_START; return null; };",
    "const result = acquireOwnershipLock({",
    "  stateRoot: process.env.G_STATE, targetPath: process.env.G_TARGET, timeoutMs: 8000, pollMs: 20,",
    "  startIdentityOf: delayedStartLookup,",
    "  sleep: () => {",
    "    sleepCalls += 1;",
    "    fs.writeSync(1, 'WAITING\\n');",
    "    const until = Date.now() + 8000;",
    "    while (!fs.existsSync(process.env.G_RELEASE)) {",
    "      if (Date.now() >= until) throw new Error('bounded contender wait expired');",
    "      Atomics.wait(waitArray, 0, 0, 5);",
    "    }",
    "    sawMarker = true;",
    "  },",
    "});",
    "let released = null;",
    "let releaseReason = null;",
    "if (result.ok) { const info = result.release(); released = info && info.released; releaseReason = info ? info.reason || null : null; }",
    "fs.writeSync(1, 'RESULT:' + JSON.stringify({ ok: result.ok, code: result.code || null, reason: result.reason || null, attempts: result.attempts, sleepCalls, sawMarker, released, releaseReason, lockPath: result.lockPath || null }) + '\\n');",
  ].join('\n');
  const stressRounds = 24;
  for (let iteration = 0; iteration < stressRounds; iteration += 1) {
    const iterationRoot = path.join(root, 'stress-' + iteration);
    const iterationState = path.join(iterationRoot, 'state');
    const iterationTarget = path.join(iterationRoot, 'project', '.claude', 'CLAUDE.md');
    const iterationHolder = acquireOwnershipLock({ stateRoot: iterationState, targetPath: iterationTarget, timeoutMs: 1000, pollMs: 20 });
    assert.equal(iterationHolder.ok, true, 'stress ' + iteration + ' holder: ' + JSON.stringify(iterationHolder));
    const iterationStored = JSON.parse(fs.readFileSync(iterationHolder.lockPath, 'utf8'));
    const iterationBytes = fs.readFileSync(iterationHolder.lockPath, 'utf8');
    const releaseMarker = path.join(root, 'release-' + iteration);
    const child = spawn(process.execPath, ['--input-type=module', '-e', childCode], {
      env: {
        ...process.env,
        G_STATE: iterationState, G_TARGET: iterationTarget, G_RELEASE: releaseMarker,
        G_OWNER_PID: String(process.pid), G_OWNER_START: iterationStored.start,
        G_CHILD_START: 'synthetic-child-start-' + iteration,
      },
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    let out = '';
    let err = '';
    let triggered = false;
    let heldAtWaiting = null;
    let observedRelease = null;
    let parentReleaseError = null;
    const close = await new Promise((resolve, reject) => {
      let done = false;
      let timer = null;
      const finish = (fn, value) => {
        if (done) return;
        done = true;
        if (timer !== null) clearTimeout(timer);
        fn(value);
      };
      timer = setTimeout(() => {
        try { child.kill('SIGKILL'); } catch {}
        finish(reject, new Error('stress child ' + iteration + ' timed out before completion; stdout=' + out + ' stderr=' + err));
      }, 15000);
      if (typeof timer.unref === 'function') timer.unref();
      child.stdout.on('data', (chunk) => {
        out += String(chunk);
        if (!triggered && out.split('\n').includes('WAITING')) {
          triggered = true;
          heldAtWaiting = fs.readFileSync(iterationHolder.lockPath, 'utf8');
          try {
            observedRelease = iterationHolder.release();
          } catch (error) {
            parentReleaseError = error;
          } finally {
            fs.writeFileSync(releaseMarker, 'release\n');
          }
        }
      });
      child.stderr.on('data', (chunk) => { err += String(chunk); });
      child.on('error', (error) => finish(reject, error));
      child.on('close', (code, signal) => {
        if (!triggered) {
          finish(reject, new Error('stress child ' + iteration + ' closed before WAITING: code=' + code + ' signal=' + signal + ' stdout=' + out + ' stderr=' + err));
          return;
        }
        finish(resolve, { code, signal });
      });
    });
    assert.equal(parentReleaseError, null, String(parentReleaseError && parentReleaseError.stack));
    assert.equal(close.code, 0, 'stress ' + iteration + ' child stderr=' + err + ' stdout=' + out);
    assert.equal(err, '', 'stress ' + iteration + ' stderr');
    assert.equal(heldAtWaiting, iterationBytes, 'stress ' + iteration + ': live holder lock bytes must remain exact while contender waits');
    assert.equal(observedRelease && observedRelease.released, true, 'stress ' + iteration + ' release: ' + JSON.stringify(observedRelease));
    const resultLine = out.split('\n').find((line) => line.startsWith('RESULT:'));
    assert.ok(resultLine, 'stress ' + iteration + ' missing RESULT in ' + out);
    const childResult = JSON.parse(resultLine.slice('RESULT:'.length));
    assert.equal(childResult.ok, true, 'stress ' + iteration + ': ' + JSON.stringify(childResult));
    assert.ok(childResult.attempts >= 2, 'stress ' + iteration + ': contender observed held lock and retried after release: ' + JSON.stringify(childResult));
    assert.ok(childResult.sleepCalls >= 1, 'stress ' + iteration + ': contender yielded while held: ' + JSON.stringify(childResult));
    assert.equal(childResult.sawMarker, true, 'stress ' + iteration + ': contender resumed only after parent release marker: ' + JSON.stringify(childResult));
    assert.equal(childResult.released, true, 'stress ' + iteration + ': contender released its own token: ' + JSON.stringify(childResult));
    assert.equal(childResult.lockPath, iterationHolder.lockPath);
    assert.equal(fs.existsSync(iterationHolder.lockPath), false, 'stress ' + iteration + ': released lock removed');
    assert.deepEqual(fs.readdirSync(path.dirname(iterationHolder.lockPath)), [], 'stress ' + iteration + ': no lock or staging files remain');
  }
  // Wrong token can never release a lock, and release is idempotent only for its own token.
  const second = acquireOwnershipLock({ stateRoot, targetPath, timeoutMs: 500, pollMs: 20 });
  assert.equal(second.ok, true, JSON.stringify(second));
  const original = fs.readFileSync(second.lockPath, 'utf8');
  const foreign = { ...JSON.parse(original), token: 'foreign-token-must-not-release' };
  fs.writeFileSync(second.lockPath, JSON.stringify(foreign) + '\n');
  const wrong = second.release();
  assert.equal(wrong.released, false);
  assert.equal(wrong.reason, 'wrong_token');
  assert.equal(fs.existsSync(second.lockPath), true);
  assert.equal(JSON.parse(fs.readFileSync(second.lockPath, 'utf8')).token, foreign.token);
  fs.writeFileSync(second.lockPath, original);
  const ownRelease = second.release();
  assert.equal(ownRelease.released, true);
  const again = second.release();
  assert.equal(again.released, false);
  assert.equal(again.reason, 'already_released');
  // Symlinked lock leaf is refused, victim and symlink intact.
  const symlinkState = path.join(root, 'state-symlink');
  const symlinkLockDir = path.join(symlinkState, 'project-memory-locks');
  fs.mkdirSync(symlinkLockDir, { recursive: true, mode: 0o700 });
  fs.chmodSync(symlinkLockDir, 0o700);
  const lockFile = path.join(symlinkLockDir, crypto.createHash('sha256').update(canonicalAbsentTarget(targetPath), 'utf8').digest('hex') + '.lock');
  const victim = path.join(root, 'lock-victim.txt');
  fs.writeFileSync(victim, 'lock victim\n', { mode: 0o644 });
  fs.symlinkSync(victim, lockFile);
  const refused = acquireOwnershipLock({ stateRoot: symlinkState, targetPath, timeoutMs: 300, pollMs: 20 });
  assert.equal(refused.ok, false);
  assert.equal(refused.code, 'LOCK_UNSAFE');
  assert.equal(fs.lstatSync(lockFile).isSymbolicLink(), true);
  assert.equal(fs.readFileSync(victim, 'utf8'), 'lock victim\n');
});

test('sec_r2_01_alias_and_canonical_spellings_share_one_canonical_lock', (t) => {
  // SEC-R2-01: the exported lock API itself derives physical identity. An
  // existing target is realpath'd; an absent target uses the real nearest
  // existing directory plus its missing basename tail. Lexical aliases via a
  // symlinked project directory and the native /tmp alias must hash to the
  // identical lock filename, contend for that one lock, and never coexist.
  const root = fs.mkdtempSync('/tmp/pact-guard-alias-lock-');
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const physicalRoot = fs.realpathSync(root);
  // On macOS /tmp is a symlink (for example to /private/tmp), so the raw
  // mkdtemp path is a genuine lexical alias of physicalRoot. On Linux /tmp
  // is already physical: root === physicalRoot, so the raw-root spelling is
  // the canonical spelling and only symlink variants provide real aliases.
  const rawRootIsAlias = root !== physicalRoot;
  const lockNameFor = (canonicalTarget) => crypto.createHash('sha256').update(canonicalTarget, 'utf8').digest('hex') + '.lock';
  const exercise = ({ label, aliasTarget, canonicalTarget }) => {
    const stateRoot = path.join(root, 'state-' + label);
    const expectedLockDir = path.join(physicalRoot, 'state-' + label, 'project-memory-locks');
    const expectedLockPath = path.join(expectedLockDir, lockNameFor(canonicalTarget));
    assert.notEqual(aliasTarget, canonicalTarget, label + ': fixture must actually use an alias spelling');
    const holder = acquireOwnershipLock({ stateRoot, targetPath: aliasTarget, timeoutMs: 500, pollMs: 10 });
    assert.equal(holder.ok, true, label + ': ' + JSON.stringify(holder));
    assert.equal(holder.attempts, 1);
    assert.equal(holder.lockPath, expectedLockPath, label + ': alias acquires the canonical lock path');
    assert.equal(path.dirname(holder.lockPath), expectedLockDir);
    assert.equal(fs.realpathSync(holder.lockPath), expectedLockPath);
    assert.equal(fs.statSync(expectedLockDir).mode & 0o777, 0o700, label + ': private lock dir mode');
    assert.equal(fs.statSync(holder.lockPath).mode & 0o777, 0o600, label + ': lock file mode');
    const holderBytes = fs.readFileSync(holder.lockPath, 'utf8');
    const stored = JSON.parse(holderBytes);
    assert.equal(stored.token, holder.token);
    assert.equal(stored.pid, process.pid);
    assert.equal(stored.targetPath, canonicalTarget, label + ': lock payload stores canonical target');
    assert.deepEqual(fs.readdirSync(expectedLockDir), [path.basename(expectedLockPath)], label + ': exactly one lock entry');
    // Canonical spelling meets alias holder: deterministic virtual budget and
    // delayed process-start lookup prove bounded live contention without stealing.
    let virtualNow = 1000;
    const sleeps = [];
    let probes = 0;
    const blocked = acquireOwnershipLock({
      stateRoot, targetPath: canonicalTarget, timeoutMs: 140, pollMs: 20,
      now: () => virtualNow,
      sleep: (ms) => { sleeps.push(ms); virtualNow += ms; },
      isPidAlive: (pid) => (pid === process.pid ? true : null),
      startIdentityOf: (pid) => { probes += 1; virtualNow += 35; return pid === process.pid ? stored.start : null; },
    });
    assert.equal(blocked.ok, false, label + ': ' + JSON.stringify(blocked));
    assert.equal(blocked.code, 'LOCK_TIMEOUT');
    assert.equal(blocked.reason, 'held_by_live_owner');
    assert.ok(blocked.attempts >= 2, label + ': live contention retried');
    assert.ok(sleeps.length >= 1, label + ': contender yielded');
    assert.ok(probes >= blocked.attempts + 1, label + ': each retry performed liveness/start lookup');
    assert.ok(virtualNow - 1000 >= 140);
    assert.equal(fs.readFileSync(holder.lockPath, 'utf8'), holderBytes, label + ': live holder bytes untouched');
    assert.deepEqual(fs.readdirSync(expectedLockDir), [path.basename(expectedLockPath)], label + ': contender created no second lock or temp');
    const released = holder.release();
    assert.equal(released.released, true, label + ': ' + JSON.stringify(released));
    assert.equal(fs.existsSync(expectedLockPath), false);
    assert.deepEqual(fs.readdirSync(expectedLockDir), []);
    // Release lets the canonical spelling acquire the same byte-identical lock.
    const successor = acquireOwnershipLock({ stateRoot, targetPath: canonicalTarget, timeoutMs: 500, pollMs: 10 });
    assert.equal(successor.ok, true, label + ': ' + JSON.stringify(successor));
    assert.equal(successor.lockPath, expectedLockPath);
    assert.notEqual(successor.token, holder.token);
    const successorBytes = fs.readFileSync(successor.lockPath, 'utf8');
    assert.equal(JSON.parse(successorBytes).targetPath, canonicalTarget);
    const aliasAgain = acquireOwnershipLock({ stateRoot, targetPath: aliasTarget, timeoutMs: 0, pollMs: 10 });
    assert.equal(aliasAgain.ok, false, label + ': alias must not obtain a distinct lock while successor is live');
    assert.equal(aliasAgain.code, 'LOCK_TIMEOUT');
    assert.match(aliasAgain.reason, /^held_by_live/);
    assert.equal(aliasAgain.attempts, 1);
    assert.equal(fs.readFileSync(expectedLockPath, 'utf8'), successorBytes, label + ': successor bytes untouched by alias contender');
    assert.deepEqual(fs.readdirSync(expectedLockDir), [path.basename(expectedLockPath)]);
    const finalRelease = successor.release();
    assert.equal(finalRelease.released, true, label + ': ' + JSON.stringify(finalRelease));
    assert.deepEqual(fs.readdirSync(expectedLockDir), [], label + ': release leaves no lock or staging files');
  };
  // Existing target fixture: one physical document reachable by symlinked
  // project directory on every platform, and by the raw /tmp spelling where
  // that spelling is genuinely distinct from physicalRoot.
  const existingReal = path.join(physicalRoot, 'existing-real');
  fs.mkdirSync(path.join(existingReal, '.claude'), { recursive: true });
  const existingCanonical = path.join(existingReal, '.claude', 'CLAUDE.md');
  fs.writeFileSync(existingCanonical, '# existing project bytes\n', { mode: 0o640 });
  const existingLink = path.join(physicalRoot, 'existing-link');
  fs.symlinkSync(existingReal, existingLink, 'dir');
  const symlinkExistingAlias = path.join(existingLink, '.claude', 'CLAUDE.md');
  assert.equal(fs.realpathSync(symlinkExistingAlias), existingCanonical);
  exercise({ label: 'symlink-existing', aliasTarget: symlinkExistingAlias, canonicalTarget: existingCanonical });
  if (rawRootIsAlias) {
    const nativeExistingAlias = path.join(root, 'existing-real', '.claude', 'CLAUDE.md');
    exercise({ label: 'native-existing', aliasTarget: nativeExistingAlias, canonicalTarget: existingCanonical });
  }
  // Absent target fixture: neither .claude nor CLAUDE.md exists. Both alias
  // spellings must resolve to the physical existing directory plus missing tail:
  // the symlink always, and the raw root wherever it is genuinely distinct.
  const absentReal = path.join(physicalRoot, 'absent-real');
  fs.mkdirSync(absentReal);
  const absentLink = path.join(physicalRoot, 'absent-link');
  fs.symlinkSync(absentReal, absentLink, 'dir');
  const absentCanonical = path.join(absentReal, '.claude', 'CLAUDE.md');
  const symlinkAbsentAlias = path.join(absentLink, '.claude', 'CLAUDE.md');
  exercise({ label: 'symlink-absent', aliasTarget: symlinkAbsentAlias, canonicalTarget: absentCanonical });
  if (rawRootIsAlias) {
    const nativeAbsentAlias = path.join(root, 'absent-real', '.claude', 'CLAUDE.md');
    exercise({ label: 'native-absent', aliasTarget: nativeAbsentAlias, canonicalTarget: absentCanonical });
  }
  // No alias spelling created the absent target or its missing parent.
  assert.equal(fs.existsSync(path.join(absentReal, '.claude')), false);
  assert.deepEqual(fs.readdirSync(absentReal), []);
  assert.equal(fs.readFileSync(existingCanonical, 'utf8'), '# existing project bytes\n');
  assert.equal((fs.statSync(existingCanonical).mode & 0o777), 0o640, 'target bytes/mode untouched by locking');
  assert.equal(fs.lstatSync(existingLink).isSymbolicLink(), true);
  assert.equal(fs.lstatSync(absentLink).isSymbolicLink(), true);
});

test('sec_r2_01_lock_fails_closed_for_symlink_dangling_nonregular_and_unresolvable_targets', (t) => {
  // SEC-R2-01: canonicalization is read-only and fails closed before even
  // creating the private lock root. Never follow a hostile final leaf, accept
  // a dangling/nonregular target, or ascend through ENOTDIR/ELOOP/non-directory.
  const root = scratch(t);
  const projectDir = path.join(root, 'project');
  fs.mkdirSync(path.join(projectDir, '.claude'), { recursive: true });
  const victim = path.join(root, 'regular-victim.txt');
  fs.writeFileSync(victim, 'victim bytes must stay intact\n', { mode: 0o644 });
  const leafSymlink = path.join(projectDir, '.claude', 'CLAUDE.md');
  fs.symlinkSync(victim, leafSymlink);
  const danglingDir = path.join(root, 'dangling-project');
  fs.mkdirSync(path.join(danglingDir, '.claude'), { recursive: true });
  const danglingLeaf = path.join(danglingDir, '.claude', 'CLAUDE.md');
  fs.symlinkSync(path.join(root, 'does-not-exist.txt'), danglingLeaf);
  const directoryDir = path.join(root, 'directory-project');
  fs.mkdirSync(path.join(directoryDir, '.claude', 'CLAUDE.md'), { recursive: true });
  const directoryLeaf = path.join(directoryDir, '.claude', 'CLAUDE.md');
  const fifoDir = path.join(root, 'fifo-project');
  fs.mkdirSync(path.join(fifoDir, '.claude'), { recursive: true });
  const fifoLeaf = path.join(fifoDir, '.claude', 'CLAUDE.md');
  const fifoMade = spawnSync('mkfifo', [fifoLeaf]);
  assert.equal(fifoMade.status, 0, 'mkfifo fixture: ' + String(fifoMade.stderr || fifoMade.error));
  const notADir = path.join(root, 'regular-ancestor');
  fs.writeFileSync(notADir, 'ancestor is a regular file\n');
  const danglingAncestor = path.join(root, 'dangling-ancestor');
  fs.symlinkSync(path.join(root, 'missing-directory'), danglingAncestor, 'dir');
  const loopA = path.join(root, 'loop-a');
  const loopB = path.join(root, 'loop-b');
  fs.symlinkSync(loopB, loopA, 'dir');
  fs.symlinkSync(loopA, loopB, 'dir');
  const cases = [
    { label: 'leaf-symlink-to-regular', targetPath: leafSymlink },
    { label: 'dangling-leaf-symlink', targetPath: danglingLeaf },
    { label: 'directory-target', targetPath: directoryLeaf },
    { label: 'fifo-target', targetPath: fifoLeaf },
    { label: 'enotdir-ancestor', targetPath: path.join(notADir, 'CLAUDE.md') },
    { label: 'non-directory-ancestor-tail', targetPath: path.join(notADir, 'missing', 'CLAUDE.md') },
    { label: 'dangling-ancestor-symlink', targetPath: path.join(danglingAncestor, '.claude', 'CLAUDE.md') },
    { label: 'eloop-ancestor-symlink', targetPath: path.join(loopA, 'CLAUDE.md') },
  ];
  for (const entry of cases) {
    const stateRoot = path.join(root, 'state-' + entry.label);
    const refused = acquireOwnershipLock({ stateRoot, targetPath: entry.targetPath, timeoutMs: 200, pollMs: 10 });
    assert.equal(refused.ok, false, entry.label + ': ' + JSON.stringify(refused));
    assert.equal(refused.code, 'LOCK_UNSAFE', entry.label);
    assert.match(refused.reason, /^lock_target_unavailable: /, entry.label + ': ' + refused.reason);
    assert.equal(refused.attempts, 0, entry.label);
    assert.equal(fs.existsSync(stateRoot), false, entry.label + ': refusal must not create state root or lock artifacts');
  }
  assert.equal(fs.lstatSync(leafSymlink).isSymbolicLink(), true);
  assert.equal(fs.readlinkSync(leafSymlink), victim);
  assert.equal(fs.readFileSync(victim, 'utf8'), 'victim bytes must stay intact\n');
  assert.equal(fs.lstatSync(danglingLeaf).isSymbolicLink(), true);
  assert.equal(fs.readlinkSync(danglingLeaf), path.join(root, 'does-not-exist.txt'));
  assert.equal(fs.existsSync(path.join(danglingDir, '.claude', 'does-not-exist.txt')), false);
  assert.equal(fs.statSync(directoryLeaf).isDirectory(), true);
  assert.equal(fs.lstatSync(fifoLeaf).isFIFO(), true);
  assert.equal(fs.statSync(notADir).isFile(), true);
  assert.equal(fs.lstatSync(danglingAncestor).isSymbolicLink(), true);
  assert.equal(fs.lstatSync(loopA).isSymbolicLink(), true);
  assert.deepEqual(fs.readdirSync(projectDir), ['.claude'], 'no lock artifacts in existing project either');
  assert.deepEqual(fs.readdirSync(fifoDir), ['.claude']);
});
test('concurrent_first_lock_root_creation_no_spurious_lock_unsafe', async (t) => {
  // Regression: two real startups racing first lock-dir creation made the loser's
  // mkdirSync hit EEXIST, which ensurePrivateDir surfaced as LOCK_UNSAFE. Every
  // contender must accept the concurrently-created owned private directory and
  // serialize through the lock file instead. Synchronized traffic also verifies
  // that a published lock is always complete (atomic temp + hard link, never a
  // partially written file read as malformed) and that stale reclamation cannot
  // rename/unlink a successor's newly published live lock (serialized reclaim
  // guard + fresh proof). Each holder must release its own token successfully.
  const root = scratch(t);
  const childCode = [
    "import fs from 'node:fs';",
    "import { acquireOwnershipLock } from " + JSON.stringify(pathToFileURL(guardPath).href) + ";",
    "process.stdout.write('READY\\n');",
    "while (!fs.existsSync(process.env.G_BARRIER)) {}",
    "const started = Date.now();",
    "const result = acquireOwnershipLock({ stateRoot: process.env.G_STATE, targetPath: process.env.G_TARGET, timeoutMs: 8000, pollMs: 5 });",
    "let released = null;",
    "let releaseInfo = null;",
    "if (result.ok) { const until = Date.now() + 15; while (Date.now() < until) {} releaseInfo = result.release(); released = releaseInfo && releaseInfo.released; }",
    "process.stdout.write('RESULT:' + JSON.stringify({ ok: result.ok, code: result.code || null, reason: result.reason || null, attempts: result.attempts, released, releaseReason: releaseInfo ? releaseInfo.reason || null : null }) + '\\n');",
  ].join('\n');
  const rounds = [
    { label: 'existing-root', stateRoot: path.join(root, 'existing-state'), precreate: true },
    { label: 'missing-nested-root', stateRoot: path.join(root, 'missing', 'nested', 'state'), precreate: false },
  ];
  const contenders = 12;
  for (const round of rounds) {
    if (round.precreate) {
      fs.mkdirSync(round.stateRoot, { recursive: true, mode: 0o755 });
      fs.chmodSync(round.stateRoot, 0o755);
    }
    const coord = path.join(root, 'coord-' + round.label);
    fs.mkdirSync(coord);
    const barrier = path.join(coord, 'go');
    const targetPath = path.join(root, 'project-' + round.label, '.claude', 'CLAUDE.md');
    const children = [];
    for (let index = 0; index < contenders; index += 1) {
      const child = spawn(process.execPath, ['--input-type=module', '-e', childCode], {
        env: { ...process.env, G_STATE: round.stateRoot, G_TARGET: targetPath, G_BARRIER: barrier },
        stdio: ['ignore', 'pipe', 'pipe'],
      });
      const record = { child, out: '', err: '', ready: false };
      record.readyPromise = new Promise((resolve, reject) => {
        record.readyResolve = resolve;
        child.on('error', reject);
        child.on('close', (code) => { if (!record.ready) reject(new Error('child exited before READY: ' + code + ' ' + record.err)); });
      });
      child.stdout.on('data', (chunk) => {
        record.out += String(chunk);
        if (!record.ready && record.out.includes('READY')) { record.ready = true; record.readyResolve(); }
      });
      child.stderr.on('data', (chunk) => { record.err += String(chunk); });
      record.closed = new Promise((resolve) => { child.on('close', resolve); });
      children.push(record);
    }
    try {
      await Promise.all(children.map((record) => record.readyPromise));
      fs.writeFileSync(barrier, 'go\n');
      const codes = await Promise.all(children.map((record) => record.closed));
      for (const [index, record] of children.entries()) {
        assert.equal(codes[index], 0, record.err || record.out);
        assert.equal(record.err, '');
        const line = record.out.split('\n').find((entry) => entry.startsWith('RESULT:'));
        assert.ok(line, record.out);
        const result = JSON.parse(line.slice('RESULT:'.length));
        assert.equal(result.ok, true, round.label + ' contender ' + index + ': ' + JSON.stringify(result));
        assert.equal(result.released, true, round.label + ' contender ' + index + ': ' + JSON.stringify(result));
      }
      const lockDir = path.join(fs.realpathSync(round.stateRoot), 'project-memory-locks');
      assert.equal(fs.statSync(lockDir).mode & 0o777, 0o700, round.label + ' private lock directory mode');
      assert.deepEqual(fs.readdirSync(lockDir), [], round.label + ' all contenders released their own lock');
    } finally {
      for (const record of children) { try { record.child.kill('SIGKILL'); } catch { /* already exited */ } }
    }
  }
});

test('stale_lock_only_dead_reclaimed and live, unknown or malformed locks preserved', (t) => {
  const root = scratch(t);
  const targetPath = path.join(root, 'project', '.claude', 'CLAUDE.md');
  const canonicalTarget = canonicalAbsentTarget(targetPath);
  const lockName = crypto.createHash('sha256').update(canonicalTarget, 'utf8').digest('hex') + '.lock';
  const makeDir = (stateRoot) => {
    const dir = path.join(stateRoot, 'project-memory-locks');
    fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
    fs.chmodSync(dir, 0o700);
    return path.join(dir, lockName);
  };
  const entry = (extra) => ({
    token: 'foreign-old-token', pid: 12345, start: 'old-start', identityKind: 'process-start',
    targetPath: canonicalTarget, createdAt: '2026-01-01T00:00:00.000Z', ...extra,
  });
  // Provably dead owner (ESRCH): reclaimed and replaced with our token, no tombstone leaked.
  const deadState = path.join(root, 'state-dead');
  const deadFile = makeDir(deadState);
  const deadPayload = entry({ pid: deadPid() });
  fs.writeFileSync(deadFile, JSON.stringify(deadPayload) + '\n', { mode: 0o600 });
  const reclaimed = acquireOwnershipLock({ stateRoot: deadState, targetPath, timeoutMs: 500, pollMs: 20 });
  assert.equal(reclaimed.ok, true, JSON.stringify(reclaimed));
  assert.notEqual(reclaimed.token, deadPayload.token);
  assert.ok(reclaimed.attempts >= 2);
  assert.equal(reclaimed.release().released, true);
  assert.deepEqual(fs.readdirSync(path.dirname(deadFile)), []);
  // Alive process represented by wall-clock fallback (no comparable start token): unknown => timeout, untouched.
  const liveState = path.join(root, 'state-live');
  const liveFile = makeDir(liveState);
  const unknownPayload = entry({ pid: process.pid, start: 'wall:123', identityKind: 'wallclock-fallback' });
  const unknownBytes = JSON.stringify(unknownPayload) + '\n';
  fs.writeFileSync(liveFile, unknownBytes, { mode: 0o600 });
  const waited = acquireOwnershipLock({ stateRoot: liveState, targetPath, timeoutMs: 130, pollMs: 20, startIdentityOf: () => 'test-owner-start' });
  assert.equal(waited.ok, false);
  assert.equal(waited.code, 'LOCK_TIMEOUT');
  assert.ok(waited.attempts >= 2);
  assert.equal(fs.readFileSync(liveFile, 'utf8'), unknownBytes, 'live owner lock bytes untouched');
  fs.unlinkSync(liveFile);
  // Malformed lock metadata is never stolen.
  const badState = path.join(root, 'state-bad');
  const badFile = makeDir(badState);
  fs.writeFileSync(badFile, '{not json\n', { mode: 0o600 });
  const invalid = acquireOwnershipLock({ stateRoot: badState, targetPath, timeoutMs: 200, pollMs: 20 });
  assert.equal(invalid.ok, false);
  assert.equal(invalid.code, 'LOCK_INVALID');
  assert.equal(fs.readFileSync(badFile, 'utf8'), '{not json\n');
  // Lock aimed at another target is not this caller's lock to reclaim.
  fs.writeFileSync(badFile, JSON.stringify(entry({ pid: deadPid(), targetPath: '/some/other/CLAUDE.md' })) + '\n', { mode: 0o600 });
  const other = acquireOwnershipLock({ stateRoot: badState, targetPath, timeoutMs: 200, pollMs: 20 });
  assert.equal(other.ok, false);
  assert.equal(other.code, 'LOCK_INVALID');
  fs.unlinkSync(badFile);
});

test('orphan_reclaim_guard_fails_closed_without_stealing_dead_lock', (t) => {
  // Regression evidence for review O2: a crashed reclaimer's .reclaim sidecar is
  // not provably owned by a dead pid under the current sidecar format, so it is
  // preserved and blocks reclaim (bounded timeout) rather than being risked as ABA.
  const root = scratch(t);
  const stateRoot = path.join(root, 'state');
  const targetPath = path.join(root, 'project', '.claude', 'CLAUDE.md');
  const canonicalTarget = canonicalAbsentTarget(targetPath);
  const lockDir = path.join(stateRoot, 'project-memory-locks');
  fs.mkdirSync(lockDir, { recursive: true, mode: 0o700 });
  fs.chmodSync(lockDir, 0o700);
  const lockFile = path.join(lockDir, crypto.createHash('sha256').update(canonicalTarget, 'utf8').digest('hex') + '.lock');
  const deadBytes = JSON.stringify({
    token: 'dead-owner', pid: deadPid(), start: 'old-start', identityKind: 'process-start',
    targetPath: canonicalTarget, createdAt: '2026-01-01T00:00:00.000Z',
  }) + '\n';
  fs.writeFileSync(lockFile, deadBytes, { mode: 0o600 });
  const orphanGuard = lockFile + '.reclaim';
  fs.writeFileSync(orphanGuard, '', { mode: 0o600 });
  const waited = acquireOwnershipLock({ stateRoot, targetPath, timeoutMs: 120, pollMs: 20, startIdentityOf: () => 'orphan-test-owner-start' });
  assert.equal(waited.ok, false, JSON.stringify(waited));
  assert.equal(waited.code, 'LOCK_TIMEOUT');
  assert.equal(waited.reason, 'stale_reclaim_in_progress');
  assert.ok(waited.attempts >= 2);
  assert.equal(fs.readFileSync(lockFile, 'utf8'), deadBytes, 'dead-owner bytes preserved while guard orphan is unknown');
  assert.equal(fs.existsSync(orphanGuard), true, 'unknown reclaim guard is not deleted');
  // O2 operator-facing diagnosis: bounded canonical paths, explicit manual-only recovery.
  assert.equal(waited.lockPath, fs.realpathSync(lockFile));
  assert.equal(waited.guardPath, fs.realpathSync(lockFile) + '.reclaim');
  assert.equal(waited.diagnostic.kind, 'reclaim_guard_present');
  assert.equal(waited.diagnostic.lockPath, waited.lockPath);
  assert.equal(waited.diagnostic.guardPath, waited.guardPath);
  assert.equal(waited.diagnostic.automaticRecovery, false);
  assert.equal(waited.diagnostic.operatorAction, 'verify_no_active_reclaimer_then_remove_leftover_reclaim_guard');
  assert.ok(waited.diagnostic.manualRecovery.includes(orphanGuard), 'manual instruction names the actual leftover guard');
  assert.match(waited.diagnostic.manualRecovery, /no stale-lock reclaim process is active/i);
  assert.match(waited.diagnostic.manualRecovery, /remove only the leftover reclaim guard/i);
  assert.match(waited.diagnostic.manualRecovery, /did not automatically remove or recover/i);
  assert.match(waited.diagnostic.manualRecovery, /retry startup/i);
  assert.equal(JSON.stringify(waited).includes('dead-owner'), false, 'lock payload token never crosses the diagnostic boundary');
  // A plain live-owner timeout is not a reclaim-guard diagnosis.
  const liveRoot = path.join(root, 'live-state');
  const liveHolder = acquireOwnershipLock({ stateRoot: liveRoot, targetPath, timeoutMs: 1000, pollMs: 20 });
  assert.equal(liveHolder.ok, true, JSON.stringify(liveHolder));
  const liveTimeout = acquireOwnershipLock({ stateRoot: liveRoot, targetPath, timeoutMs: 120, pollMs: 20 });
  assert.equal(liveTimeout.ok, false);
  assert.equal(liveTimeout.reason, 'held_by_live_owner');
  assert.equal('diagnostic' in liveTimeout, false);
  assert.equal('guardPath' in liveTimeout, false);
  assert.equal(liveHolder.release().released, true);
  // Only an operator who verified no active reclaimer removes the orphan guard;
  // the existing dead-owner lock is then reclaimed normally by the next startup.
  fs.unlinkSync(orphanGuard);
  const recovered = acquireOwnershipLock({ stateRoot, targetPath, timeoutMs: 1000, pollMs: 20, startIdentityOf: () => 'orphan-test-owner-start' });
  assert.equal(recovered.ok, true, JSON.stringify(recovered));
  assert.notEqual(recovered.token, 'dead-owner');
  assert.equal(fs.existsSync(orphanGuard), false, 'own reclaim guard is cleaned up after the reclaim attempt');
  assert.equal(recovered.release().released, true);
  assert.equal(fs.existsSync(lockFile), false, 'operator recovery leaves no stale lock behind');
  assert.deepEqual(fs.readdirSync(lockDir), []);
});

test('merge_preserves_latest_host_bytes_and_A_exact: narrow byte-exact block replacement', () => {
  const hostPrefix = '# Host Title\n\nHost added a line after session started \u2014 keep it.\n\n';
  const oldBlock = makeBlock({ team: 'team-B-old', sessionId: 'session-B', sessionDir: '/state/B', pluginRoot: '/plugin-B', started: '2026-01-01 00:00:00 UTC' });
  const hostSuffix = '\n\n## Host Tail\nHost added this too.\r\n' + PACT_MEMORY_START + '\n' + PINNED_START_MARKER + '\n## Pinned Context\n### pin one\n' + PINNED_END_MARKER + '\n' + PACT_MEMORY_END + '\n';
  const currentDocument = hostPrefix + oldBlock + hostSuffix;
  const aBlock = makeBlock({ team: 'team-A', sessionId: 'session-A', sessionDir: '/state/A', pluginRoot: '/plugin-A', started: '2026-12-16 12:34:56 UTC' });
  const bBaseline = { base: '/old/project/base', path: '/old/project/.claude/CLAUDE.md', hash: 'b'.repeat(64), count: null, state: 'not_found', extraKey: 'keep-prior' };
  const snapshot = { base: '/latest/project', path: '/latest/project/.claude/CLAUDE.md', baselinePath: '/state/pact-sessions/slug/claude-md-baseline.json', mode: 0o640 };
  const merged = mergeOwnership({ currentDocument, foreignBlock: aBlock, bBaseline, snapshot });
  assert.equal(merged.ok, true, JSON.stringify(merged));
  assert.equal(merged.changed, true);
  assert.equal(merged.document, hostPrefix + aBlock + hostSuffix, 'host bytes outside the managed span remain byte-identical');
  assert.equal(merged.before + merged.block + merged.after, merged.document);
  assert.equal(merged.block, aBlock, 'A exact block bytes installed verbatim');
  assert.equal(merged.document.includes('team-B-old'), false);
  assert.equal(merged.baseline.base, '/latest/project', 'snapshot.base is the document containment base directory');
  assert.equal(merged.baseline.path, '/latest/project/.claude/CLAUDE.md', 'baseline.path is the document path, never the baseline file path');
  assert.equal(merged.baselinePath, snapshot.baselinePath);
  assert.equal(merged.baseline.hash, sha256Hex(merged.document));
  assert.equal(merged.baseline.state, 'found');
  assert.equal(merged.baseline.count, 1);
  assert.equal(merged.baseline.extraKey, 'keep-prior');
  assert.equal('mode' in merged.baseline, false, 'unrelated snapshot keys are not written into baseline');
  // Idempotent over already merged document: changed false and identical bytes.
  const again = mergeOwnership({ currentDocument: merged.document, foreignBlock: aBlock, bBaseline: merged.baseline, snapshot });
  assert.equal(again.ok, true);
  assert.equal(again.changed, false);
  assert.equal(again.document, merged.document);
  assert.equal(again.baseline.hash, merged.baseline.hash);
  // Without snapshot path override, pinned prior fields are preserved as base/path.
  const prior = mergeOwnership({ currentDocument, foreignBlock: aBlock, bBaseline });
  assert.equal(prior.ok, true, JSON.stringify(prior));
  assert.equal(prior.baseline.base, bBaseline.base);
  assert.equal(prior.baseline.path, bBaseline.path);
  assert.equal(prior.baseline.extraKey, 'keep-prior');
  assert.equal(prior.baselinePath, null);
  // Missing base/path cannot silently invent a baseline.
  const noPath = mergeOwnership({ currentDocument, foreignBlock: aBlock, bBaseline: { hash: 'x' } });
  assert.equal(noPath.ok, false);
  assert.equal(noPath.document, null);
  // Unsigned foreign exact with invalid block shape is refused.
  assert.equal(mergeOwnership({ currentDocument, foreignBlock: '<!-- SESSION_START -->\n<!-- SESSION_END -->', bBaseline }).ok, false);
  // Read-back helper is bounded and refuses symlinks/malformed JSON.
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-guard-read-'));
  try {
    const baselineFile = path.join(root, 'claude-md-baseline.json');
    fs.writeFileSync(baselineFile, JSON.stringify(merged.baseline) + '\n');
    assert.deepEqual(readBaseline(baselineFile), merged.baseline);
    const victim = path.join(root, 'victim.json');
    fs.writeFileSync(victim, JSON.stringify({ keep: true }));
    const link = path.join(root, 'link-baseline.json');
    fs.symlinkSync(victim, link);
    assert.equal(readBaseline(link), null);
    assert.equal(readBaseline(path.join(root, 'missing.json')), null);
    fs.writeFileSync(path.join(root, 'bad.json'), '[1,2]');
    assert.equal(readBaseline(path.join(root, 'bad.json')), null);
  } finally { fs.rmSync(root, { recursive: true, force: true }); }
});

test('baseline_digest_matches_merged_document in pinned UTF-8 format', () => {
  // Known SHA-256 vector.
  assert.equal(sha256Hex('abc'), 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad');
  // Pinned Python _digest uses utf-8 surrogatepass; compare bytes for a lone surrogate too.
  assert.equal(sha256Hex('\uD800'), crypto.createHash('sha256').update(Buffer.from([0xED, 0xA0, 0x80])).digest('hex'));
  const host = '# Host \u2603\n\n';
  const current = host + makeBlock({ team: 'team-old' }) + '\n## Tail \u{1F600}\n';
  const aBlock = makeBlock({ team: 'team-new' });
  const merged = mergeOwnership({ currentDocument: current, foreignBlock: aBlock, bBaseline: { base: '/proj', path: '/proj/.claude/CLAUDE.md' } });
  assert.equal(merged.ok, true);
  const expected = crypto.createHash('sha256').update(Buffer.from(merged.document, 'utf8')).digest('hex');
  assert.equal(merged.baseline.hash, expected);
  assert.equal(sha256Hex(merged.document), expected);
  assert.equal(merged.baseline.base, '/proj');
  assert.equal(merged.baseline.path, '/proj/.claude/CLAUDE.md');
  assert.equal(merged.baseline.state, 'not_found');
  assert.equal(merged.baseline.count, null);
  const direct = computeBaseline({ document: merged.document, base: merged.baseline.base, path: merged.baseline.path, prior: { custom: 7, hash: 'stale', state: 'found', count: 3 } });
  assert.equal(direct.hash, expected);
  assert.equal(direct.custom, 7);
  assert.equal(direct.state, 'not_found', 'no pinned section in this document, regardless of stale prior state');
  assert.equal(direct.count, null);
  const noPins = computeBaseline({ document: '# no pins\n', base: '/p', path: '/p/CLAUDE.md' });
  assert.equal(noPins.state, 'not_found');
  assert.equal(noPins.count, null);
  assert.equal(noPins.hash, crypto.createHash('sha256').update('# no pins\n', 'utf8').digest('hex'));
});

test('baseline_recomputes_final_pin_state_and_never_carries_stale_prior_count', () => {
  const host = '# Host notes\n\n';
  const finalSection = PACT_MEMORY_START + '\n' + PINNED_START_MARKER + '\n## Pinned Context\n### pin one\n- body bullet is not a pin\n### pin two\n' + PINNED_END_MARKER + '\n' + PACT_MEMORY_END + '\n';
  const currentDocument = host + makeBlock({ team: 'team-B-old', sessionId: 'session-B' }) + '\n' + finalSection;
  const foreignBlock = makeBlock({ team: 'team-A', sessionId: 'session-A' });
  const expectedDocument = host + foreignBlock + '\n' + finalSection;
  const base = '/project';
  const documentPath = '/project/.claude/CLAUDE.md';
  const stalePrior = { customKey: 'keep-unrelated', base, path: documentPath, hash: 'f'.repeat(64), count: 7, state: 'found' };
  const withStale = mergeOwnership({
    currentDocument, foreignBlock, bBaseline: stalePrior,
    snapshot: { base, path: documentPath, baseline: { ...stalePrior, count: 7, state: 'found' } },
  });
  const withFresh = mergeOwnership({
    currentDocument, foreignBlock, bBaseline: { base, path: documentPath },
    snapshot: { base, path: documentPath },
  });
  assert.equal(withStale.ok, true, JSON.stringify(withStale));
  assert.equal(withFresh.ok, true, JSON.stringify(withFresh));
  assert.equal(withStale.document, expectedDocument);
  assert.equal(withStale.baseline.count, 2, 'count reflects the final merged document, not prior 7');
  assert.equal(withStale.baseline.state, 'found');
  assert.equal(withStale.baseline.hash, sha256Hex(expectedDocument));
  assert.equal(withStale.baseline.customKey, 'keep-unrelated');
  for (const key of ['base', 'path', 'hash', 'count', 'state']) {
    assert.equal(withStale.baseline[key], withFresh.baseline[key], 'stale prior and no prior yield the same final ' + key);
  }
  const directStale = computeBaseline({ document: expectedDocument, base, path: documentPath, prior: { ...stalePrior, count: 7, state: 'found' } });
  const directNull = computeBaseline({ document: expectedDocument, base, path: documentPath, prior: null });
  assert.equal(directStale.count, 2);
  assert.equal(directStale.state, 'found');
  assert.equal(directStale.hash, crypto.createHash('sha256').update(expectedDocument, 'utf8').digest('hex'));
  assert.deepEqual({ count: directStale.count, state: directStale.state, hash: directStale.hash }, { count: directNull.count, state: directNull.state, hash: directNull.hash });
  // Conservative unknown: ambiguous pinned structure with a numeric prior count
  // must not retain that stale count/state.
  const ambiguous = [
    host + PACT_MEMORY_START + '\n' + PINNED_START_MARKER + '\n## Pinned Context\n### one\n' + PINNED_END_MARKER + '\n### two\n' + PINNED_END_MARKER + '\n' + PACT_MEMORY_END + '\n',
    host + PACT_MEMORY_START + '\n' + PINNED_START_MARKER + '\n## Pinned Context\n### one\n' + T + T + T + '\nunclosed\n' + PINNED_END_MARKER + '\n' + PACT_MEMORY_END + '\n',
    host + PACT_MEMORY_START + '\n' + PINNED_START_MARKER + '\n## Other Heading\n### one\n' + PINNED_END_MARKER + '\n' + PACT_MEMORY_END + '\n',
    host + PACT_MEMORY_START + '\n## Pinned Context\n### one\n## Other\n## Pinned Context\n### two\n' + PACT_MEMORY_END + '\n',
  ];
  for (const document of ambiguous) {
    const baseline = computeBaseline({ document, base, path: documentPath, prior: stalePrior });
    assert.equal(baseline.state, 'not_found');
    assert.equal(baseline.count, null, 'never retain stale numeric prior count: ' + JSON.stringify(document));
    assert.equal(baseline.hash, sha256Hex(document));
  }
});

// ── A16: the real JS client talks to the pinned Python resolver ────────────
test('pin_state_pinned_vectors_matches_markers_prose_fences_and_never_stale_baseline', () => {
  const fifteenPins = Array.from({ length: 15 }, (_, index) => {
    const day = String(index + 1).padStart(2, '0');
    return [
      '<!-- pinned: 2026-12-' + day + ' -->',
      '### 2026-12-' + day + ' \u2014 Decision ' + day,
      '',
      'Rationale for pinned decision ' + day + '.',
      '- rationale bullet is not a pin',
      '  - nested bullet is not a pin',
      '1. ordered rationale is not a pin',
    ].join('\n');
  }).join('\n');
  const canonical = '# Host notes\n\n' + PACT_MEMORY_START + '\n' + PINNED_START_MARKER + '\n## Pinned Context\n' + fifteenPins + '\n' + PINNED_END_MARKER + '\n' + PACT_MEMORY_END + '\n## Tail\n### Outside the managed section\n';
  const expectPins = (document, state, count, label) => {
    assert.deepEqual(bestEffortPinState(document), { state, count }, label);
  };

  expectPins(canonical, 'found', 15, 'canonical dated ### headings under the managed pinned markers');
  expectPins('## Pinned Context\n### One\n### Two\n', 'no_markers', null, 'prose-only Pinned Context with no PACT memory markers has no_markers state');
  expectPins(PACT_MEMORY_START + '\n' + PINNED_START_MARKER + '\n## Pinned Context\n- bullet one\n* bullet two\n1. ordered item\nplain body\n' + PINNED_END_MARKER + '\n' + PACT_MEMORY_END + '\n', 'found', 0, 'bullets and ordered lists in bodies are never pins');

  const fenced = PACT_MEMORY_START + '\n## Pinned Context\n### prose outside fence\n' + T + T + T + 'md\n### backtick fenced fake\n' + T + T + T + '\n### second prose\n~~~\n### tilde fenced fake\n~~~\n# Next Section\n### outside section\n' + PACT_MEMORY_END + '\n';
  expectPins(fenced, 'found', 2, 'only PROSE ### headings inside the section count; fenced and post-section headings do not');
  expectPins(PACT_MEMORY_START + '\n## Pinned Context \t\u00a0\n### One\n' + PACT_MEMORY_END + '\n', 'found', 1, 'pinned heading accepts Python Unicode whitespace trailing forms');
  const crlfBom = '\ufeff' + [PACT_MEMORY_START, PINNED_START_MARKER, '## Pinned Context', '### One', '- bullet body', '### Two', '### Three', PINNED_END_MARKER, PACT_MEMORY_END].join('\r\n') + '\r\n';
  expectPins(crlfBom, 'found', 3, 'CRLF rows and a leading BOM are parsed like pinned Document');
  expectPins(PACT_MEMORY_START + '\n## Pinned Context\n### A\n### B\n' + PACT_MEMORY_END + '\n', 'found', 2, 'section inside the managed memory block works without optional pinned pair markers');
  expectPins(PINNED_START_MARKER + '\n## Pinned Context\n### A\n### B\n' + PINNED_END_MARKER + '\n', 'no_markers', null, 'pinned pair without the managed memory block yields no_markers');
  expectPins(PACT_MEMORY_START + '\nhello\n' + PACT_MEMORY_END + '\n## Pinned Context\n### Outside memory\n', 'not_found', null, 'a section outside a present memory block is not searched when no_markers is evaluated');
  expectPins(PACT_MEMORY_START + '\n' + PINNED_START_MARKER + '\n' + PINNED_END_MARKER + '\n' + PACT_MEMORY_END + '\n## Pinned Context\n### Outside pinned pair\n', 'not_found', null, 'a section outside a present pinned pair is out of scope');
  expectPins(PACT_MANAGED_START + '\n## Pinned Context\n### Managed one\n### Managed two\n' + PACT_MANAGED_END + '\n', 'no_markers', null, 'managed block alone is the legacy no_markers location');

  expectPins(PACT_MEMORY_START + '\n## Pinned Context\n### One\n## Other\n## Pinned Context\n### Two\n' + PACT_MEMORY_END + '\n', 'not_found', null, 'two visible Pinned Context headings are ambiguous/duplicate');
  expectPins(PACT_MEMORY_START + '\n<!--\n## Pinned Context\n### One\n-->\n' + PACT_MEMORY_END + '\n', 'not_found', null, 'a Pinned Context heading hidden inside a multi-line HTML comment is not visible');
  expectPins(PACT_MEMORY_START + '\n## Pinned Context\n' + T + T + T + '\n### swallowed\n' + PINNED_END_MARKER + '\n' + PACT_MEMORY_END + '\n', 'not_found', null, 'an unclosed fence makes the marker scope unknown, never guessed');
  expectPins(PACT_MEMORY_START + '\n' + PINNED_START_MARKER + '\n## Pinned Context\n### A\n' + PINNED_END_MARKER + '\n' + PINNED_START_MARKER + '\n### B\n' + PINNED_END_MARKER + '\n' + PACT_MEMORY_END + '\n', 'not_found', null, 'duplicate pinned marker pairs are ambiguous');
  expectPins(PACT_MEMORY_START + '\n## Pinned Context\n### A\nText ' + PINNED_END_MARKER + ' stray\n' + PACT_MEMORY_END + '\n', 'not_found', null, 'a stray marker copy outside inline code is malformed');
  expectPins(PACT_MEMORY_START + '\n## Pinned Context\n### A\n' + PACT_MEMORY_END + '\n' + PACT_MEMORY_START + '\n### B\n' + PACT_MEMORY_END + '\n', 'not_found', null, 'duplicate managed memory blocks are ambiguous');
  // Pinned find_lines counts PROSE rows even when a row is hidden by an HTML block;
  // list bullets, unlike hidden PROSE headings, are still never pins.
  expectPins(PACT_MEMORY_START + '\n## Pinned Context\n<!--\n### Hidden PROSE heading still counted\n-->\n### Visible\n- bullet body\n' + PACT_MEMORY_END + '\n', 'found', 2, 'hidden PROSE headings have pinned find_lines count parity');
});

test('pin_state_differential_matches_real_pinned_python_oracle', () => {
  const repoRoot = path.resolve(import.meta.dirname, '..', '..', '..');
  const hooksPath = path.join(repoRoot, 'vendor', 'pact-plugin', 'pact-plugin', 'hooks');
  const cases = [];
  const add = (name, document) => { cases.push({ name, document }); };
  const fifteenPins = Array.from({ length: 15 }, (_, index) => {
    const day = String(index + 1).padStart(2, '0');
    return '<!-- pinned: 2026-12-' + day + ' -->\n### 2026-12-' + day + ' \u2014 Decision ' + day + '\nBody.\n- bullet body\n';
  }).join('\n');
  add('canonical-15', '# Host\n\n' + PACT_MEMORY_START + '\n' + PINNED_START_MARKER + '\n## Pinned Context\n' + fifteenPins + PINNED_END_MARKER + '\n' + PACT_MEMORY_END + '\n## Tail\n### Outside\n');
  add('prose-only', '## Pinned Context\n### One\n### Two\n');
  add('bullets-only', PACT_MEMORY_START + '\n' + PINNED_START_MARKER + '\n## Pinned Context\n- one\n- two\n' + PINNED_END_MARKER + '\n' + PACT_MEMORY_END + '\n');
  add('mixed-fences', PACT_MEMORY_START + '\n' + PINNED_START_MARKER + '\n## Pinned Context\n### Real one\n' + T + T + T + 'md\n### backtick fake\n' + T + T + T + '\n### Real two\n~~~\n### tilde fake\n~~~\n  ' + T + T + T + '\n### indented closer fake?\n  ' + T + T + T + '\n    ### indented prose not pin\n### Real three\n' + PINNED_END_MARKER + '\n' + PACT_MEMORY_END + '\n');
  add('unclosed-fence', PACT_MEMORY_START + '\n' + PINNED_START_MARKER + '\n## Pinned Context\n### Real one\n' + T + T + T + 'md\n### fake\n' + PINNED_END_MARKER + '\n' + PACT_MEMORY_END + '\n');
  add('unicode-heading-space', PACT_MEMORY_START + '\n## Pinned Context\u00a0\n### One\n' + PACT_MEMORY_END + '\n');
  add('duplicate-headings', PACT_MEMORY_START + '\n## Pinned Context\n### One\n## Pinned Context\n### Two\n' + PACT_MEMORY_END + '\n');
  add('hidden-heading', PACT_MEMORY_START + '\n<!--\n## Pinned Context\n### One\n-->\n' + PACT_MEMORY_END + '\n');
  add('hidden-and-visible-heading', PACT_MEMORY_START + '\n<!--\n## Pinned Context\n-->\n## Pinned Context\n### One\n' + PACT_MEMORY_END + '\n');
  add('hidden-prose-pin', PACT_MEMORY_START + '\n## Pinned Context\n### A\n<!-- start\n### Hidden maybe counts\nend -->\n### B\n' + PACT_MEMORY_END + '\n');
  add('crlf', PACT_MEMORY_START + '\r\n' + PINNED_START_MARKER + '\r\n## Pinned Context\r\n### One\r\n- body\r\n### Two\r\n' + PINNED_END_MARKER + '\r\n' + PACT_MEMORY_END + '\r\n');
  add('bom', '\ufeff' + PACT_MEMORY_START + '\n## Pinned Context\n### One\n' + PACT_MEMORY_END + '\n');
  add('dup-memory', PACT_MEMORY_START + '\n## Pinned Context\n### A\n' + PACT_MEMORY_END + '\n' + PACT_MEMORY_START + '\n### B\n' + PACT_MEMORY_END + '\n');
  add('missing-memory-end', PACT_MEMORY_START + '\n## Pinned Context\n### A\n');
  add('missing-memory-start', '## Pinned Context\n### A\n' + PACT_MEMORY_END + '\n');
  add('nested-memory', PACT_MEMORY_START + '\n' + PACT_MEMORY_START + '\n## Pinned Context\n### A\n' + PACT_MEMORY_END + '\n');
  add('stray-memory-indented4', '    ' + PACT_MEMORY_START + '\n## Pinned Context\n### A\n');
  add('quoted-memory-marker', '> ' + PACT_MEMORY_START + '\n## Pinned Context\n### A\n');
  add('inlinecode-memory-marker', 'Example ' + T + PACT_MEMORY_START + T + ' then\n## Pinned Context\n### A\n');
  add('double-inlinecode-memory', 'Example ' + T + T + ' x ' + PACT_MEMORY_START + ' ' + T + T + ' then\n## Pinned Context\n### A\n');
  add('escaped-inlinecode-marker', 'Example \\' + T + PACT_MEMORY_START + T + ' then\n## Pinned Context\n### A\n');
  add('dup-pinned-pair', PACT_MEMORY_START + '\n' + PINNED_START_MARKER + '\n## Pinned Context\n### A\n' + PINNED_END_MARKER + '\n' + PINNED_START_MARKER + '\n### B\n' + PINNED_END_MARKER + '\n' + PACT_MEMORY_END + '\n');
  add('missing-pinned-end', PACT_MEMORY_START + '\n' + PINNED_START_MARKER + '\n## Pinned Context\n### A\n' + PACT_MEMORY_END + '\n');
  add('stray-pinned-end', PACT_MEMORY_START + '\n' + PINNED_START_MARKER + '\n## Pinned Context\n### A\nText ' + PINNED_END_MARKER + ' more\n' + PINNED_END_MARKER + '\n' + PACT_MEMORY_END + '\n');
  add('pinned-adjacent', PACT_MEMORY_START + '\n' + PINNED_START_MARKER + '\n' + PINNED_END_MARKER + '\n' + PACT_MEMORY_END + '\n');
  add('managed-only', PACT_MANAGED_START + '\n## Pinned Context\n### M1\n### M2\n' + PACT_MANAGED_END + '\n');
  add('memory-section-outside', PACT_MEMORY_START + '\nhello\n' + PACT_MEMORY_END + '\n## Pinned Context\n### Outside\n');
  add('memory-pair-section-outside', PACT_MEMORY_START + '\n' + PINNED_START_MARKER + '\n' + PINNED_END_MARKER + '\n' + PACT_MEMORY_END + '\n## Pinned Context\n### Outside\n');
  add('multiple-headings-inside-pair', PACT_MEMORY_START + '\n' + PINNED_START_MARKER + '\n## Pinned Context\n### A\n## Pinned Context\n### B\n' + PINNED_END_MARKER + '\n' + PACT_MEMORY_END + '\n');
  add('container-fences', PACT_MEMORY_START + '\n## Pinned Context\n### A\n- ' + T + T + T + '\n### maybe\n' + T + T + T + '\n' + PACT_MEMORY_END + '\n');
  add('quoted-container-fence', PACT_MEMORY_START + '\n## Pinned Context\n### A\n> ' + T + T + T + '\n### hidden?\n' + T + T + T + '\n' + PACT_MEMORY_END + '\n');
  add('html-script', '<script>\n### no\n</script>\n' + PACT_MEMORY_START + '\n## Pinned Context\n### A\n' + PACT_MEMORY_END + '\n');
  add('html-type4-decl', PACT_MEMORY_START + '\n## Pinned Context\n### A\n<!DOCTYPE\n### maybe\n>\n### B\n' + PACT_MEMORY_END + '\n');
  add('html-unclosed-after-memory', PACT_MEMORY_START + '\n## Pinned Context\n### A\n' + PACT_MEMORY_END + '\n<script>\n');
  // Round-23 Unicode type-1 token regressions. Pinned claude_md_markers uses
  // Python re.I; these are the measured cold-lane counterexamples where the
  // old ECMAScript /iu matcher disagreed on the closing token or counted a
  // heading inside a backtick fence hidden by an exotic opening token.
  const unicodeType1 = (opener, closer) => PACT_MEMORY_START + '\n## Pinned Context\n### One\n' + opener + '\n' + T + T + T + '\n### Two\n' + T + T + T + '\n' + closer + '\n' + PACT_MEMORY_END + '\n';
  add('unicode-html-type1-cold-dotless-capital-i-opening', unicodeType1('<scr\u0130pt>', '</script>'));
  add('unicode-html-type1-cold-dotless-small-i-opening', unicodeType1('<scr\u0131pt>', '</script>'));
  add('unicode-html-type1-cold-unicode-i-closing', unicodeType1('<script>', '</scr\u0130pt>'));
  add('unicode-html-type1-cold-both-unicode-i-tokens', unicodeType1('<scr\u0130pt>', '</scr\u0131pt>'));
  add('unicode-html-type1-cold-long-s-and-unicode-i', unicodeType1('<\u017fcr\u0130pt>', '</\u017fCR\u0130PT>'));
  add('unicode-html-type1-no-marker-minimized-both-exotic', '<scr\u0130pt>\n## Pinned Context\n### One\n</scr\u0130pt>\n');
  add('unicode-html-type1-no-marker-ascii-open-exotic-close', '<script>\n## Pinned Context\n### One\n</scr\u0130pt>\n');
  add('unicode-html-type1-negative-kelvin-is-not-an-s', unicodeType1('<\u212acript>', '</script>'));
  add('unicode-html-type1-negative-long-s-is-not-an-s-except-where-pinned-folds', unicodeType1('<s\u017fript>', '</script>'));
  add('unicode-html-type1-negative-dotted-capital-i-is-not-an-s', unicodeType1('<\u0130cript>', '</script>'));
  add('pinned-marker-extra-text', PACT_MEMORY_START + ' x\n## Pinned Context\n### A\n');
  add('pinned-markers-without-memory', PINNED_START_MARKER + '\n## Pinned Context\n### A\n### B\n' + PINNED_END_MARKER + '\n');
  add('pact-boundary-terminator', PACT_MEMORY_START + '\n## Pinned Context\n### A\n<!-- PACT_ROUTING_START -->\n### B\n' + PACT_MEMORY_END + '\n');
  add('session-boundary-terminator', PACT_MEMORY_START + '\n## Pinned Context\n### A\n<!-- SESSION_START -->\n### B\n' + PACT_MEMORY_END + '\n');

  // Deterministic mixed-line corpus exercises uncertainty boundaries and marker
  // combinations far beyond the hand-picked cases. It stays reproducible.
  let seed = 0x12345678;
  const nextRandom = () => { seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0; return seed; };
  const pool = [
    PACT_MEMORY_START, PACT_MEMORY_END, PINNED_START_MARKER, PINNED_END_MARKER, PACT_MANAGED_START, PACT_MANAGED_END,
    '## Pinned Context', '## Pinned Context   ', '## Pinned Context\u00a0', '## Other', '### Pin A', '### Pin B', '### ', '###x',
    '   ### indented3?', '\t### tab', '- bullet', '  - nested', '1. ordered', '', 'plain prose', T + T + T, '~~~', T + T + T + 'js',
    '<!-- comment -->', '<!--', '-->', '<script>', '</script>', '<?x?>', '<!DOCTYPE', '>', '<![CDATA[', ']]>',
    '    ' + PACT_MEMORY_START, '> ' + PACT_MEMORY_START, T + PACT_MEMORY_START + T,
    '<!-- PACT_ROUTING_START -->', '<!-- SESSION_END -->', '\\t' + T + T + T,
  ];
  for (let index = 0; index < 240; index += 1) {
    const count = 4 + (nextRandom() % 24);
    const lines = [];
    for (let row = 0; row < count; row += 1) lines.push(pool[nextRandom() % pool.length]);
    const separator = nextRandom() % 5 === 0 ? '\r\n' : '\n';
    add('deterministic-corpus-' + index, lines.join(separator) + (nextRandom() % 2 ? separator : ''));
  }

  const oracleScript = [
    'import json, sys',
    'from shared.claude_md_drift import _pin_state',
    'documents = json.load(sys.stdin)',
    'print(json.dumps([list(_pin_state(document)) for document in documents]))',
  ].join('\n');
  const oracleRun = spawnSync('python3', ['-c', oracleScript], {
    input: JSON.stringify(cases.map((entry) => entry.document)),
    encoding: 'utf8',
    cwd: hooksPath,
    env: { ...process.env, PYTHONPATH: hooksPath },
    maxBuffer: 32 * 1024 * 1024,
  });
  assert.equal(oracleRun.status, 0, 'real pinned Python _pin_state oracle failed: ' + String(oracleRun.stderr || oracleRun.error));
  const oracle = JSON.parse(oracleRun.stdout);
  assert.equal(oracle.length, cases.length);
  assert.deepEqual(oracle[0], ['found', 15], 'oracle must be the pinned implementation: canonical document has 15 pin headings');
  for (let index = 0; index < cases.length; index += 1) {
    const { name, document } = cases[index];
    assert.deepEqual(
      bestEffortPinState(document),
      { state: oracle[index][0], count: oracle[index][1] },
      'pin-state parity mismatch for ' + name + ': ' + JSON.stringify(document),
    );
  }
});

test('pin_state_unicode_type1_token_matrix_matches_pinned_oracle_and_known_verdicts', () => {
  // Python re.I literal equivalence for every character that occurs in the
  // four type-1 HTML tokens. Enumerate each token position, opening and
  // closing, including ASCII case and the measured non-ASCII folds. The
  // verdicts are fixed independently of the JS implementation: a recognized
  // type-1 opener makes the following fenced fake heading ordinary prose so
  // both real pins count; with an ASCII opener, recognizing a closing token
  // ends the HTML block before the managed end markers, again yielding two
  // pins. A rejected closer leaves the block unclosed through those markers
  // (not_found); a rejected opener leaves the backtick fence active (one pin).
  const foldClasses = Object.freeze({
    i: ['i', 'I', '\u0130', '\u0131'],
    s: ['s', 'S', '\u017f'],
    k: ['k', 'K', '\u212a'],
  });
  const tokens = ['script', 'pre', 'style', 'textarea'];
  const specialFoldCodePoints = ['\u0130', '\u0131', '\u017f', '\u212a'];
  const cases = [];
  const addCase = (name, document, expected) => cases.push({ name, document, expected });
  for (const token of tokens) {
    for (const [kind, literal, canonicalOther] of [
      ['opening', '<' + token + '>', '</' + token + '>'],
      ['closing', '</' + token + '>', '<' + token + '>'],
    ]) {
      const documentFor = (variant) => kind === 'opening'
        ? PACT_MEMORY_START + '\n## Pinned Context\n### One\n' + variant + '\n' + T + T + T + '\n### Two\n' + T + T + T + '\n' + canonicalOther + '\n' + PACT_MEMORY_END + '\n'
        : PACT_MEMORY_START + '\n## Pinned Context\n### One\n' + canonicalOther + '\n' + T + T + T + '\n### Two\n' + T + T + T + '\n' + variant + '\n' + PACT_MEMORY_END + '\n';
      const seenPositive = new Set();
      for (let pos = 0; pos < literal.length; pos += 1) {
        const original = literal[pos];
        if (original < 'a' || original > 'z') continue;
        const equivalents = foldClasses[original] || [original, original.toUpperCase()];
        for (const replacement of equivalents) {
          const variant = literal.slice(0, pos) + replacement + literal.slice(pos + 1);
          if (seenPositive.has(variant)) continue;
          seenPositive.add(variant);
          const codePoint = 'U+' + replacement.codePointAt(0).toString(16).toUpperCase().padStart(4, '0');
          addCase(kind + '-' + token + '-pos' + pos + '-' + codePoint, documentFor(variant), ['found', 2]);
        }
      }
      // Near misses: Unicode fold characters that Python does not admit for
      // this literal (for example Kelvin sign for an s, long s for an i, or
      // dotless/dotted I for a non-i). Recognition must not be overbroad.
      for (let pos = 0; pos < literal.length; pos += 1) {
        const original = literal[pos];
        if (original < 'a' || original > 'z') continue;
        const equivalents = foldClasses[original] || [original, original.toUpperCase()];
        for (const special of specialFoldCodePoints) {
          if (equivalents.includes(special)) continue;
          const variant = literal.slice(0, pos) + special + literal.slice(pos + 1);
          assert.ok(!seenPositive.has(variant), 'negative fold character must not be one of the positive variants');
          const codePoint = 'U+' + special.codePointAt(0).toString(16).toUpperCase().padStart(4, '0');
          // A rejected opener leaves the following backtick fence active (one
          // real pin); a rejected closer leaves the HTML block open through
          // the managed markers (no visible pin section).
          addCase('negative-' + kind + '-' + token + '-pos' + pos + '-' + codePoint, documentFor(variant), kind === 'opening' ? ['found', 1] : ['not_found', null]);
        }
      }
    }
  }
  assert.equal(cases.filter((entry) => !entry.name.startsWith('negative-')).length, 60, 'every opening and closing token position and its Python-equivalent choices are exercised');
  assert.equal(cases.filter((entry) => entry.name.startsWith('negative-')).length, 168, 'every non-equivalent special fold character at every letter position is a negative control');
  // Pin the cold-lane counterexamples explicitly, not only by oracle round-trip.
  const cold = '\x3C!-- PACT_MEMORY_START -->\n## Pinned Context\n### One\n<scr\u0130pt>\n' + T + T + T + '\n### Two\n' + T + T + T + '\n</script>\n\x3C!-- PACT_MEMORY_END -->\n';
  assert.deepEqual(bestEffortPinState(cold), { state: 'found', count: 2 }, 'U+0130 in the script opener must be recognized as the pinned type-1 HTML start');
  assert.deepEqual(bestEffortPinState('<scr\u0130pt>\n## Pinned Context\n### One\n</scr\u0130pt>\n'), { state: 'not_found', count: null }, 'exotic opening and closing hide the no-marker section exactly like pinned Python');
  const oracle = runPinnedPinStateOracle(cases);
  for (let index = 0; index < cases.length; index += 1) {
    const { name, document, expected } = cases[index];
    assert.deepEqual(oracle[index], expected, 'real pinned _pin_state verdict for ' + name + ': ' + JSON.stringify(document));
    assert.deepEqual(bestEffortPinState(document), { state: expected[0], count: expected[1] }, 'JS pin-state parity for ' + name);
  }
});

test('pin_state_deterministic_unicode_mixed_line_corpus_matches_real_pinned_oracle', () => {
  const pool = [
    PACT_MEMORY_START, PACT_MEMORY_END, PINNED_START_MARKER, PINNED_END_MARKER, PACT_MANAGED_START, PACT_MANAGED_END,
    '## Pinned Context', '## Pinned Context\u00a0', '## Other', '### Pin A', '### Pin B', '### Hidden?', '### ', '',
    '- bullet', '  - nested', '1. ordered', 'plain prose', '   ### indented3?', '\t### tab', T + T + T, T + T + T + 'md', '~~~', '~~~md',
    '<script>', '</script>', '<pre>', '</pre>', '<STYLE>', '</STYLE>', '<TeXtArEa>', '</TeXtArEa>',
    '<scr\u0130pt>', '</scr\u0130pt>', '<scr\u0131pt>', '</scr\u0131pt>', '<SCR\u0130PT>', '</SCR\u0130PT>',
    '<\u017fcript>', '</\u017fcript>', '<\u017fCR\u0130PT>', '</\u017fCR\u0130PT>', '<\u017fTYLE>', '</\u017fTYLE>',
    '<sCr\u0131Pt>', '</sCr\u0131Pt>', '<scr\u0130Pt>', '</scr\u0130Pt>',
    '<\u212acript>', '</\u212acript>', '<s\u017fript>', '</s\u017fript>', '<\u0130cript>', '</\u0130cript>',
    '<!-- comment -->', '<!--', '-->', '<?x?>', '<?', '?>', '<!DOCTYPE', '<!D', '<!A', '>', '<![CDATA[', ']]>', '<!\u0130', '<!\u017f', '<!\u212a',
    '    ' + PACT_MEMORY_START, '> ' + PACT_MEMORY_START, T + PACT_MEMORY_START + T, '\x3C!-- PACT_ROUTING_START -->', '\x3C!-- SESSION_END -->',
  ];
  const cases = [];
  let seed = 0x5eedc0de;
  const nextRandom = () => { seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0; return seed; };
  for (let index = 0; index < 180; index += 1) {
    const count = 4 + (nextRandom() % 24);
    const lines = [];
    for (let row = 0; row < count; row += 1) lines.push(pool[nextRandom() % pool.length]);
    const separator = nextRandom() % 5 === 0 ? '\r\n' : '\n';
    cases.push({ name: 'deterministic-unicode-corpus-' + index, document: lines.join(separator) + (nextRandom() % 2 ? separator : '') });
  }
  assert.equal(cases.length, 180);
  // Add structured marker documents alongside the random mixtures so the corpus
  // also exercises positive found verdicts with exotic type-1 tokens.
  cases.push({
    name: 'deterministic-unicode-corpus-structured-found-dotless-capital-i',
    document: PACT_MEMORY_START + '\n## Pinned Context\n### One\n<scr\u0130pt>\n' + T + T + T + '\n### Two\n' + T + T + T + '\n</script>\n' + PACT_MEMORY_END + '\n',
  });
  cases.push({
    name: 'deterministic-unicode-corpus-structured-found-long-s-and-unicode-i-closing',
    document: PACT_MEMORY_START + '\n## Pinned Context\n### One\n### Two\n<\u017fCR\u0130PT>\n## Other\n</scr\u0131pt>\n### Three\n' + PACT_MEMORY_END + '\n',
  });
  assert.ok(new Set(cases.map((entry) => entry.document)).size > 150, 'deterministic corpus is varied rather than repeating one fixture');
  const oracle = runPinnedPinStateOracle(cases);
  const verdicts = new Set();
  for (let index = 0; index < cases.length; index += 1) {
    const { name, document } = cases[index];
    const expected = { state: oracle[index][0], count: oracle[index][1] };
    verdicts.add(JSON.stringify(expected));
    assert.deepEqual(bestEffortPinState(document), expected, 'pin-state Unicode corpus parity mismatch for ' + name + ': ' + JSON.stringify(document));
  }
  assert.ok(verdicts.size >= 3, 'the corpus must exercise multiple pinned outcomes, saw ' + JSON.stringify([...verdicts]));
});

 // ── A16: the real JS client talks to the pinned Python resolver ────────────
test('resolver_rpc_client_contract', async (t) => {
  const repoRoot = path.resolve(import.meta.dirname, '..', '..', '..');
  const src = path.join(repoRoot, 'python', 'src');
  const pluginRoot = path.join(repoRoot, 'vendor', 'pact-plugin', 'pact-plugin');
  const probe = spawnSync('python3', ['-c', 'import pact_harness'], {
    env: { ...process.env, PYTHONPATH: src },
    stdio: 'ignore',
  });
  if (probe.status !== 0 || !fs.existsSync(pluginRoot)) {
    t.skip('python3 with pact_harness and the vendored pinned plugin are required');
    return;
  }
  // Short /tmp stateRoot keeps the AF_UNIX socket path bounded on macOS.
  const stateRoot = fs.mkdtempSync(path.join('/tmp', 'pgrpc-'));
  const project = fs.mkdtempSync(path.join('/tmp', 'pgrpcproj-'));
  const realProject = fs.realpathSync(project);
  fs.mkdirSync(path.join(realProject, '.claude'), { recursive: true });
  const docPath = path.join(realProject, '.claude', 'CLAUDE.md');
  const original = '# Host project memory\n\nkeep these bytes\n';
  fs.writeFileSync(docPath, original, { mode: 0o600 });
  const worker = new HarnessWorker({
    python: 'python3',
    pluginRoot,
    stateRoot,
    env: { ...process.env, PYTHONPATH: src },
    timeoutMs: 30000,
  });
  t.after(() => {
    worker.stop();
    fs.rmSync(stateRoot, { recursive: true, force: true });
    fs.rmSync(project, { recursive: true, force: true });
  });

  const request = {
    cwd: project,
    projectDir: project,
    sessionId: 'session-resolver-js',
    stateRoot,
    teamName: 'team-resolver',
  };
  const rpc = await worker.resolveProjectMemory(request);
  assert.equal(rpc.type, 'resolve_project_memory');
  assert.equal(rpc.status, 'ok');
  assert.equal(rpc.ok, true);
  assert.equal(rpc.target.canonicalProjectRoot, realProject);
  assert.equal(rpc.target.base, realProject);
  assert.equal(rpc.target.realpath, docPath);
  assert.equal(rpc.target.exists, true);
  assert.equal(path.basename(rpc.target.path), 'CLAUDE.md');
  assert.equal(fs.realpathSync(rpc.target.path), docPath);
  // baselinePath is the canonical resolved target, so a /tmp stateRoot alias
  // reports its physical /private/tmp spelling. The request keeps the raw
  // stateRoot spelling; resolution must remain read-only at that target.
  const canonicalStateRoot = fs.realpathSync(stateRoot);
  const expectedBaseline = path.join(
    canonicalStateRoot, 'pact-sessions', path.basename(realProject), 'claude-md-baseline.json',
  );
  assert.equal(rpc.baselinePath, expectedBaseline);
  assert.equal(rpc.baselinePath, path.resolve(expectedBaseline));
  assert.equal(rpc.request.stateRoot, stateRoot, 'the echoed request preserves the raw stateRoot spelling');
  assert.equal(fs.existsSync(expectedBaseline), false, 'resolution is read-only and must not create a baseline');
  assert.equal(rpc.resolverSource.module, 'shared.claude_md_manager');
  assert.equal(rpc.resolverSource.function, 'resolve_managed_document');
  assert.equal(rpc.resolverSource.pluginRoot, fs.realpathSync(pluginRoot));
  assert.match(rpc.resolverSource.file, /vendor\/pact-plugin\/pact-plugin\/hooks\/shared\/claude_md_manager\.py$/);
  assert.match(rpc.resolverSource.baselineFile, /hooks\/shared\/claude_md_drift\.py$/);
  assert.equal(rpc.resolverSource.baselineConstant, 'claude-md-baseline.json');
  assert.equal(fs.readFileSync(docPath, 'utf8'), original, 'the project document is untouched');
  assert.deepEqual(fs.readdirSync(path.join(realProject, '.claude')), ['CLAUDE.md']);
  assert.equal(fs.existsSync(path.join(stateRoot, 'pact-sessions')), false, 'resolver created no session artifacts');

  // Typed refusals are returned as data, not thrown or flattened to a generic failure.
  const global = await worker.resolveProjectMemory({ ...request, projectDir: stateRoot, cwd: realProject });
  assert.equal(global.type, 'resolve_project_memory');
  assert.equal(global.status, 'error');
  assert.equal(global.ok, false);
  assert.equal(global.code, 'user_global_document_refused');
  assert.equal(typeof global.error, 'string');
  assert.match(global.error, /user_global/);
  assert.equal(global.message, global.error);

  const invalid = await worker.resolveProjectMemory({ ...request, projectDir: 'relative/project' });
  assert.equal(invalid.status, 'error');
  assert.equal(invalid.ok, false);
  assert.equal(invalid.code, 'invalid_resolver_request');
  assert.equal(typeof invalid.error, 'string');
  assert.equal(fs.readFileSync(docPath, 'utf8'), original);
});

// Cross-slug owner evidence lives under the shared canonical container
// <stateRoot>/pact-sessions/<slug>/<session>. Each checkout slug is deliberately
// a separate directory; the verifier receives the current slug's root.
function containerFixture(t) {
  const root = scratch(t);
  const stateRoot = path.join(root, 'state');
  const rawContainer = path.join(stateRoot, 'pact-sessions');
  fs.mkdirSync(rawContainer, { recursive: true, mode: 0o700 });
  const container = fs.realpathSync(rawContainer);
  const slugRoot = (slug) => {
    const raw = path.join(rawContainer, slug);
    fs.mkdirSync(raw, { recursive: true, mode: 0o700 });
    const real = fs.realpathSync(raw);
    assert.equal(real, path.join(container, slug));
    return real;
  };
  return { root, stateRoot, rawContainer, container, slugRoot };
}

test('cross_slug_owner_liveness_detects_ended_dead_live_and_resumed_owner', (t) => {
  const fx = containerFixture(t);
  const mainRoot = fx.slugRoot('main-checkout');
  const worktreeRoot = fx.slugRoot('linked-worktree');
  const nestedRoot = fx.slugRoot('nested-subdir');
  const ctx = { teamName: 'team-current', sessionId: 'session-current' };
  const liveKey = liveProcessKey();
  writeSession(mainRoot, 'session-current', {
    team: ctx.teamName, sessionId: ctx.sessionId, processKey: liveKey,
    journal: '{"type":"session_start"}\n',
  });
  // A foreign owner in another slug ended its session (final terminal event).
  const endedDir = writeSession(worktreeRoot, 'session-ended', {
    team: 'team-ended', sessionId: 'session-ended', processKey: liveKey,
    journal: '{"type":"session_start"}\n{"type":"session_end"}\n',
  });
  const endedBlock = makeBlock({ team: 'team-ended', sessionId: 'session-ended', sessionDir: endedDir });
  const discoveredBlock = makeBlock({ team: 'team-ended', sessionId: 'session-ended' });
  for (const [label, block] of [['explicit hint', endedBlock], ['unhinted discovery', discoveredBlock]]) {
    const verdict = verifyLiveForeignOwner({ block, sessionsRoot: mainRoot, projectSlug: 'main-checkout', ctx });
    assert.equal(verdict.ok, true, label + ': ' + JSON.stringify(verdict));
    assert.equal(verdict.verdict, 'ended', label);
    assert.equal(verdict.preserve, false, label);
    assert.equal(verdict.takeoverAllowed, true, label);
    assert.equal(verdict.foreign, true, label);
    assert.equal(verdict.reason, 'identity_match_journal_session_end', label);
    assert.equal(verdict.sessionDir, endedDir, label);
    assert.equal(verdict.diagnostics.slugName, 'linked-worktree', label);
    assert.equal(verdict.diagnostics.dirName, 'session-ended', label);
  }
  // A provably dead foreign owner in another slug is still dead without a hint.
  const dpid = deadPid();
  const deadDir = writeSession(worktreeRoot, 'session-dead', {
    team: 'team-dead', sessionId: 'session-dead', processKey: dpid + ':1',
    journal: '{"type":"session_start"}\n',
  });
  const dead = verifyLiveForeignOwner({
    block: makeBlock({ team: 'team-dead', sessionId: 'session-dead' }),
    sessionsRoot: mainRoot, projectSlug: 'main-checkout', ctx,
  });
  assert.equal(dead.verdict, 'dead', JSON.stringify(dead));
  assert.equal(dead.reason, 'identity_match_pid_esrch');
  assert.equal(dead.preserve, false);
  assert.equal(dead.takeoverAllowed, true);
  assert.equal(dead.sessionDir, deadDir);
  assert.equal(dead.diagnostics.slugName, 'linked-worktree');
  assert.equal(dead.diagnostics.pidAlive, false);
  // A live foreign owner with an open journal in another slug preserves.
  const liveDir = writeSession(worktreeRoot, 'session-live', {
    team: 'team-live', sessionId: 'session-live', processKey: liveKey,
    journal: '{"type":"session_start"}\n',
  });
  const live = verifyLiveForeignOwner({
    block: makeBlock({ team: 'team-live', sessionId: 'session-live', sessionDir: liveDir }),
    sessionsRoot: mainRoot, projectSlug: 'main-checkout', ctx,
  });
  assert.equal(live.verdict, 'live', JSON.stringify(live));
  assert.equal(live.reason, 'identity_match_pid_alive_journal_open');
  assert.equal(live.preserve, true);
  assert.equal(live.takeoverAllowed, false);
  assert.equal(live.sessionDir, liveDir);
  assert.equal(live.diagnostics.slugName, 'linked-worktree');
  // A resumed live session in a nested/new slug ends with a later session_start.
  const resumedDir = writeSession(nestedRoot, 'session-resumed', {
    team: 'team-resumed', sessionId: 'session-resumed', processKey: liveKey,
    journal: '{"type":"session_start"}\n{"type":"session_end"}\n{"type":"session_start"}\n',
  });
  const resumed = verifyLiveForeignOwner({
    block: makeBlock({ team: 'team-resumed', sessionId: 'session-resumed' }),
    sessionsRoot: mainRoot, projectSlug: mainRoot.split('/').at(-1), ctx,
  });
  assert.equal(resumed.verdict, 'live', JSON.stringify(resumed));
  assert.equal(resumed.reason, 'identity_match_pid_alive_journal_open');
  assert.equal(resumed.preserve, true);
  assert.equal(resumed.takeoverAllowed, false);
  assert.equal(resumed.sessionDir, resumedDir);
  assert.equal(resumed.diagnostics.slugName, 'nested-subdir');
  assert.equal(resumed.diagnostics.journal.startCount, 2);
  assert.equal(resumed.diagnostics.journal.ended, false);
  assert.equal(resumed.diagnostics.journal.lastLifecycle, 'session_start');
});

test('cross_slug_journal_refusals_preserve_even_dead_and_ambiguous_identity_preserves', (t) => {
  const fx = containerFixture(t);
  const mainRoot = fx.slugRoot('main-checkout');
  const worktreeRoot = fx.slugRoot('linked-worktree');
  const thirdRoot = fx.slugRoot('third-checkout');
  const ctx = { teamName: 'team-current', sessionId: 'session-current' };
  const dead = deadPid();
  const setup = (dirName, sessionId) => {
    const dir = writeSession(worktreeRoot, dirName, { team: 'team-refuse', sessionId, processKey: dead + ':1' });
    return { dir, journalPath: path.join(dir, 'session-journal.jsonl'), sessionId };
  };
  const cases = [];
  const symlinkCase = setup('owner-symlink', 'session-symlink');
  const victim = path.join(fx.root, 'outside-ended-journal.jsonl');
  const victimBytes = '{"type":"session_start"}\n{"type":"session_end"}\n';
  fs.writeFileSync(victim, victimBytes);
  fs.symlinkSync(victim, symlinkCase.journalPath);
  cases.push({ ...symlinkCase, reason: 'journal_confinement_refused', refused: true });
  const directoryCase = setup('owner-directory', 'session-directory');
  fs.mkdirSync(directoryCase.journalPath);
  cases.push({ ...directoryCase, reason: 'journal_confinement_refused', refused: true });
  const oversizedCase = setup('owner-oversized', 'session-oversized');
  fs.writeFileSync(oversizedCase.journalPath, Buffer.alloc(4 * 1024 * 1024 + 1, 0x61), { mode: 0o600 });
  cases.push({ ...oversizedCase, reason: 'journal_confinement_refused', refused: true });
  const malformedCase = setup('owner-malformed', 'session-malformed');
  fs.writeFileSync(malformedCase.journalPath, '{"type":"session_start"}\n{not-json\n');
  cases.push({ ...malformedCase, reason: 'journal_unreadable', refused: false });
  for (const entry of cases) {
    const verdict = verifyLiveForeignOwner({
      block: makeBlock({ team: 'team-refuse', sessionId: entry.sessionId, sessionDir: entry.dir }),
      sessionsRoot: mainRoot, projectSlug: 'main-checkout', ctx,
    });
    assert.equal(verdict.ok, true, JSON.stringify(verdict));
    assert.equal(verdict.verdict, 'unknown', entry.sessionId + ': ' + JSON.stringify(verdict));
    assert.equal(verdict.preserve, true, entry.sessionId);
    assert.equal(verdict.takeoverAllowed, false, entry.sessionId);
    assert.equal(verdict.reason, entry.reason, entry.sessionId);
    assert.equal(verdict.sessionDir, entry.dir, entry.sessionId);
    assert.equal(verdict.diagnostics.pidAlive, false, entry.sessionId + ' uses a provably dead pid');
    assert.equal(verdict.diagnostics.journal.confinementRefused, entry.refused, entry.sessionId);
    assert.equal(verdict.diagnostics.slugName, 'linked-worktree', entry.sessionId);
  }
  assert.equal(fs.readFileSync(victim, 'utf8'), victimBytes, 'outside symlink target was never read or modified');
  assert.equal(fs.lstatSync(symlinkCase.journalPath).isSymbolicLink(), true);
  // The same identity appearing in two different slugs is ambiguous: even
  // terminal journals cannot establish which session directory owns it.
  writeSession(worktreeRoot, 'dup-in-worktree', {
    team: 'team-dup', sessionId: 'session-dup', processKey: process.pid + ':dup',
    journal: '{"type":"session_start"}\n{"type":"session_end"}\n',
  });
  writeSession(thirdRoot, 'dup-in-third', {
    team: 'team-dup', sessionId: 'session-dup', processKey: process.pid + ':dup',
    journal: '{"type":"session_start"}\n{"type":"session_end"}\n',
  });
  const duplicate = verifyLiveForeignOwner({
    block: makeBlock({ team: 'team-dup', sessionId: 'session-dup', sessionDir: path.join(worktreeRoot, 'dup-in-worktree') }),
    sessionsRoot: mainRoot, projectSlug: 'main-checkout', ctx,
  });
  assert.equal(duplicate.ok, true, JSON.stringify(duplicate));
  assert.equal(duplicate.verdict, 'unknown', JSON.stringify(duplicate));
  assert.equal(duplicate.reason, 'owner-identity-ambiguous');
  assert.equal(duplicate.preserve, true);
  assert.equal(duplicate.takeoverAllowed, false);
  assert.equal(duplicate.diagnostics.ambiguous, true);
  assert.equal(duplicate.diagnostics.matchCount, 2);
  assert.deepEqual(
    duplicate.diagnostics.matchingSessions.map((entry) => entry.slugName + '/' + entry.dirName).sort(),
    ['linked-worktree/dup-in-worktree', 'third-checkout/dup-in-third'],
  );
});

test('session_dir_hint_is_confined_and_alias_mapped_without_following_outside_targets', (t) => {
  const fx = containerFixture(t);
  const mainRoot = fx.slugRoot('main-checkout');
  const worktreeRoot = fx.slugRoot('linked-worktree');
  const ctx = { teamName: 'team-current', sessionId: 'session-current' };
  const endedDir = writeSession(worktreeRoot, 'session-ended', {
    team: 'team-owner-hint', sessionId: 'session-ended', processKey: process.pid + ':hint',
    journal: '{"type":"session_start"}\n{"type":"session_end"}\n',
  });
  // An outside tree with the SAME foreign identity and ended journal. If a
  // hostile hint were followed it would look like takeover evidence.
  const outsideContainer = path.join(fx.root, 'outside-sessions');
  const outsideDir = writeSession(outsideContainer, 'outside-owner', {
    team: 'team-owner-hint', sessionId: 'session-ended', processKey: process.pid + ':hint',
    journal: '{"type":"session_start"}\n{"type":"session_end"}\n',
  });
  const outsideSentinel = path.join(outsideDir, 'sentinel.txt');
  fs.writeFileSync(outsideSentinel, 'OUTSIDE-DO-NOT-TOUCH');
  const outsideAlias = path.join(fx.root, 'outside-alias');
  fs.symlinkSync(outsideContainer, outsideAlias);
  const block = (sessionDir) => makeBlock({ team: 'team-owner-hint', sessionId: 'session-ended', sessionDir });
  const refusals = [
    { hint: 'pact-sessions/linked-worktree/session-ended', reason: 'session-dir-hint-invalid' },
    { hint: fx.container + '/linked-worktree/../third/session-ended', reason: 'session-dir-hint-invalid' },
    { hint: fx.container + '/linked-worktree/./session-ended', reason: 'session-dir-hint-invalid' },
    { hint: fx.container + '//linked-worktree/session-ended', reason: 'session-dir-hint-invalid' },
    { hint: fx.container + '/linked-worktree/session-ended/', reason: 'session-dir-hint-invalid' },
    { hint: fx.container + '/linked-worktree/session.json', reason: 'session-dir-hint-invalid' },
    { hint: fx.container + '/linked-worktree/.hidden', reason: 'session-dir-hint-invalid' },
    { hint: fx.container + '/linked-worktree/session ended', reason: 'session-dir-hint-invalid' },
    { hint: fx.container + '/linked-worktree/session-ended\0suffix', reason: 'session-dir-hint-invalid' },
    { hint: fx.container + '\\linked-worktree\\session-ended', reason: 'session-dir-hint-invalid' },
    { hint: fx.container + '/linked-worktree/session-ended/extra', reason: 'session-dir-hint-outside-container' },
    { hint: outsideDir, reason: 'session-dir-hint-outside-container' },
    { hint: path.join(outsideAlias, 'outside-owner'), reason: 'session-dir-hint-outside-container' },
  ];
  for (const entry of refusals) {
    const verdict = verifyLiveForeignOwner({ block: block(entry.hint), sessionsRoot: mainRoot, projectSlug: 'main-checkout', ctx });
    assert.equal(verdict.verdict, 'unknown', JSON.stringify(entry) + ': ' + JSON.stringify(verdict));
    assert.equal(verdict.preserve, true, JSON.stringify(entry));
    assert.equal(verdict.takeoverAllowed, false, JSON.stringify(entry));
    assert.equal(verdict.reason, entry.reason, JSON.stringify(entry));
    assert.equal(verdict.sessionDir, null, JSON.stringify(entry));
  }
  assert.equal(fs.readFileSync(outsideSentinel, 'utf8'), 'OUTSIDE-DO-NOT-TOUCH');
  // A safely confined hint whose leaf or slug does not exist may fall back to
  // discovery, which finds the actual other-slug ended owner; nothing is created.
  for (const hint of [
    path.join(fx.container, 'linked-worktree', 'missing-session'),
    path.join(fx.container, 'missing-slug', 'missing-session'),
  ]) {
    const verdict = verifyLiveForeignOwner({ block: block(hint), sessionsRoot: mainRoot, projectSlug: 'main-checkout', ctx });
    assert.equal(verdict.verdict, 'ended', hint + ': ' + JSON.stringify(verdict));
    assert.equal(verdict.reason, 'identity_match_journal_session_end');
    assert.equal(verdict.sessionDir, endedDir);
    assert.equal(fs.existsSync(hint), false, 'guard never creates the hinted path');
  }
  // Existing explicit directories with a different identity or no context are
  // inconsistent evidence and preserve even though another dir matches.
  const mismatchDir = writeSession(worktreeRoot, 'session-mismatch', {
    team: 'team-someone-else', sessionId: 'session-someone-else', processKey: process.pid + ':other',
    journal: '{"type":"session_start"}\n{"type":"session_end"}\n',
  });
  const mismatch = verifyLiveForeignOwner({ block: block(mismatchDir), sessionsRoot: mainRoot, projectSlug: 'main-checkout', ctx });
  assert.equal(mismatch.verdict, 'unknown', JSON.stringify(mismatch));
  assert.equal(mismatch.reason, 'identity_mismatch');
  assert.equal(mismatch.preserve, true);
  assert.equal(mismatch.diagnostics.slugName, 'linked-worktree');
  assert.equal(mismatch.diagnostics.dirName, 'session-mismatch');
  const emptyDir = path.join(worktreeRoot, 'session-empty');
  fs.mkdirSync(emptyDir, { mode: 0o700 });
  const empty = verifyLiveForeignOwner({ block: block(emptyDir), sessionsRoot: mainRoot, projectSlug: 'main-checkout', ctx });
  assert.equal(empty.verdict, 'unknown', JSON.stringify(empty));
  assert.equal(empty.reason, 'owner_session_context_missing');
  assert.equal(empty.preserve, true);
  // Legitimate directory aliases (stateRoot symlink and container symlink)
  // map validated relative slug/session components onto the canonical container.
  const stateAlias = path.join(fx.root, 'state-alias');
  fs.symlinkSync(fx.stateRoot, stateAlias);
  const aliasedRoot = path.join(stateAlias, 'pact-sessions', 'main-checkout');
  const canonicalHint = verifyLiveForeignOwner({ block: block(endedDir), sessionsRoot: aliasedRoot, projectSlug: 'main-checkout', ctx });
  assert.equal(canonicalHint.verdict, 'ended', JSON.stringify(canonicalHint));
  assert.equal(canonicalHint.sessionDir, endedDir);
  const aliasSpellingHint = path.join(stateAlias, 'pact-sessions', 'linked-worktree', 'session-ended');
  const aliased = verifyLiveForeignOwner({ block: block(aliasSpellingHint), sessionsRoot: aliasedRoot, projectSlug: 'main-checkout', ctx });
  assert.equal(aliased.verdict, 'ended', JSON.stringify(aliased));
  assert.equal(aliased.sessionDir, endedDir);
  const containerAlias = path.join(fx.root, 'sessions-alias');
  fs.symlinkSync(fx.container, containerAlias);
  const viaContainerAlias = path.join(containerAlias, 'linked-worktree', 'session-ended');
  const symlinkMapped = verifyLiveForeignOwner({ block: block(viaContainerAlias), sessionsRoot: mainRoot, projectSlug: 'main-checkout', ctx });
  assert.equal(symlinkMapped.verdict, 'ended', JSON.stringify(symlinkMapped));
  assert.equal(symlinkMapped.sessionDir, endedDir);
  assert.equal(fs.readFileSync(outsideSentinel, 'utf8'), 'OUTSIDE-DO-NOT-TOUCH');
});

test('unsafe_container_or_session_entries_and_unreadable_contexts_refuse_takeover', (t) => {
  const ctx = { teamName: 'team-current', sessionId: 'session-current' };
  // A symlinked slug directory at the container level is unsafe evidence.
  let fx = containerFixture(t);
  let mainRoot = fx.slugRoot('main-checkout');
  let worktreeRoot = fx.slugRoot('linked-worktree');
  let legitDir = writeSession(worktreeRoot, 'session-ended', {
    team: 'team-owner', sessionId: 'session-ended', processKey: process.pid + ':1',
    journal: '{"type":"session_start"}\n{"type":"session_end"}\n',
  });
  const outsideSlug = path.join(fx.root, 'outside-slug');
  fs.mkdirSync(outsideSlug, { mode: 0o700 });
  fs.writeFileSync(path.join(outsideSlug, 'sentinel.txt'), 'OUTSIDE-SLUG');
  fs.symlinkSync(outsideSlug, path.join(fx.container, 'escape-slug'));
  let verdict = verifyLiveForeignOwner({
    block: makeBlock({ team: 'team-owner', sessionId: 'session-ended', sessionDir: legitDir }),
    sessionsRoot: mainRoot, projectSlug: 'main-checkout', ctx,
  });
  assert.equal(verdict.verdict, 'unknown', JSON.stringify(verdict));
  assert.equal(verdict.reason, 'sessions-container-entry-unsafe');
  assert.equal(verdict.preserve, true);
  assert.equal(verdict.takeoverAllowed, false);
  assert.equal(verdict.diagnostics.slugName, 'escape-slug');
  assert.equal(fs.readFileSync(path.join(outsideSlug, 'sentinel.txt'), 'utf8'), 'OUTSIDE-SLUG');
  assert.equal(fs.lstatSync(path.join(fx.container, 'escape-slug')).isSymbolicLink(), true);
  // A symlinked session entry inside another slug is unsafe discovery evidence.
  fx = containerFixture(t);
  mainRoot = fx.slugRoot('main-checkout');
  worktreeRoot = fx.slugRoot('linked-worktree');
  legitDir = writeSession(worktreeRoot, 'session-ended', {
    team: 'team-owner', sessionId: 'session-ended', processKey: process.pid + ':1',
    journal: '{"type":"session_start"}\n{"type":"session_end"}\n',
  });
  const outsideLeaf = path.join(fx.root, 'outside-leaf');
  fs.mkdirSync(outsideLeaf, { mode: 0o700 });
  fs.writeFileSync(path.join(outsideLeaf, 'sentinel.txt'), 'OUTSIDE-LEAF');
  fs.symlinkSync(outsideLeaf, path.join(worktreeRoot, 'linked-session'));
  verdict = verifyLiveForeignOwner({
    block: makeBlock({ team: 'team-owner', sessionId: 'session-ended', sessionDir: legitDir }),
    sessionsRoot: mainRoot, projectSlug: 'main-checkout', ctx,
  });
  assert.equal(verdict.verdict, 'unknown', JSON.stringify(verdict));
  assert.equal(verdict.reason, 'sessions-discovery-entry-unsafe');
  assert.equal(verdict.preserve, true);
  assert.equal(verdict.takeoverAllowed, false);
  assert.equal(verdict.diagnostics.slugName, 'linked-worktree');
  assert.equal(verdict.diagnostics.dirName, 'linked-session');
  assert.equal(fs.readFileSync(path.join(outsideLeaf, 'sentinel.txt'), 'utf8'), 'OUTSIDE-LEAF');
  // An unrelated session directory with a symlinked context file may hide or
  // duplicate owner evidence: reading it is refused and takeover preserves.
  fx = containerFixture(t);
  mainRoot = fx.slugRoot('main-checkout');
  worktreeRoot = fx.slugRoot('linked-worktree');
  legitDir = writeSession(worktreeRoot, 'session-ended', {
    team: 'team-owner', sessionId: 'session-ended', processKey: process.pid + ':1',
    journal: '{"type":"session_start"}\n{"type":"session_end"}\n',
  });
  const brokenDir = writeSession(worktreeRoot, 'broken-context', {
    team: 'team-broken', sessionId: 'session-broken', processKey: process.pid + ':broken',
    journal: '{"type":"session_start"}\n',
  });
  const outsideContext = path.join(fx.root, 'outside-context.json');
  const outsideBytes = JSON.stringify({ team_name: 'team-owner', session_id: 'session-ended', process_key: process.pid + ':1' });
  fs.writeFileSync(outsideContext, outsideBytes);
  const linkedContext = path.join(brokenDir, 'pact-session-context.json');
  fs.unlinkSync(linkedContext);
  fs.symlinkSync(outsideContext, linkedContext);
  verdict = verifyLiveForeignOwner({
    block: makeBlock({ team: 'team-owner', sessionId: 'session-ended', sessionDir: legitDir }),
    sessionsRoot: mainRoot, projectSlug: 'main-checkout', ctx,
  });
  assert.equal(verdict.verdict, 'unknown', JSON.stringify(verdict));
  assert.equal(verdict.reason, 'context-unreadable');
  assert.equal(verdict.preserve, true);
  assert.equal(verdict.takeoverAllowed, false);
  assert.equal(verdict.diagnostics.slugName, 'linked-worktree');
  assert.equal(verdict.diagnostics.dirName, 'broken-context');
  assert.equal(fs.readFileSync(outsideContext, 'utf8'), outsideBytes);
  assert.equal(fs.lstatSync(linkedContext).isSymbolicLink(), true);
  // A regular but unparseable context in a discovered session is unreadable
  // traversal evidence too; it is never silently skipped to allow takeover.
  fx = containerFixture(t);
  mainRoot = fx.slugRoot('main-checkout');
  worktreeRoot = fx.slugRoot('linked-worktree');
  legitDir = writeSession(worktreeRoot, 'session-ended', {
    team: 'team-owner', sessionId: 'session-ended', processKey: process.pid + ':1',
    journal: '{"type":"session_start"}\n{"type":"session_end"}\n',
  });
  const invalidDir = writeSession(worktreeRoot, 'invalid-context', {
    team: 'team-invalid', sessionId: 'session-invalid', processKey: process.pid + ':invalid',
    journal: '{"type":"session_start"}\n',
  });
  fs.writeFileSync(path.join(invalidDir, 'pact-session-context.json'), '{not-json');
  verdict = verifyLiveForeignOwner({
    block: makeBlock({ team: 'team-owner', sessionId: 'session-ended', sessionDir: legitDir }),
    sessionsRoot: mainRoot, projectSlug: 'main-checkout', ctx,
  });
  assert.equal(verdict.verdict, 'unknown', JSON.stringify(verdict));
  assert.equal(verdict.reason, 'context-invalid-json');
  assert.equal(verdict.preserve, true);
  assert.equal(verdict.takeoverAllowed, false);
  assert.equal(verdict.diagnostics.slugName, 'linked-worktree');
  assert.equal(verdict.diagnostics.dirName, 'invalid-context');
});


test('recorded_process_start_matches_pinned_producer_and_pid_reuse_is_proven_dead', (t) => {
  const hooksPath = path.join(REPO_ROOT, 'vendor', 'pact-plugin', 'pact-plugin', 'hooks');
  const observed = observeProcessStartToken(process.pid);
  assert.equal(observed.ok, true, JSON.stringify(observed));
  assert.equal(observed.reason, 'ok');
  assert.match(observed.startText, /^(Sun|Mon|Tue|Wed|Thu|Fri|Sat) (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) \d{1,2} \d{2}:\d{2}:\d{2} \d{4}$/);
  // Real pinned producer oracle: current_process_key runs ps with LC_ALL=C,
  // TZ=UTC and collapses whitespace. The outer process environment chooses a
  // non-UTC zone/locale to prove neither leaks into the recorded token.
  const producer = spawnSync('python3', ['-c', 'from shared.pact_context import current_process_key; print(current_process_key())'], {
    encoding: 'utf8', cwd: hooksPath, timeout: 10000,
    env: { ...process.env, PYTHONPATH: hooksPath, PYTHONDONTWRITEBYTECODE: '1', CLAUDE_PID: String(process.pid), TZ: 'Pacific/Honolulu', LC_ALL: 'en_US.UTF-8' },
  });
  assert.equal(producer.status, 0, 'real pinned current_process_key oracle: ' + String(producer.stderr || producer.error));
  const pinnedKey = producer.stdout.trim();
  assert.equal(pinnedKey, process.pid + ':' + observed.startText);
  const parsedPinned = parseRecordedProcessKey(pinnedKey);
  assert.deepEqual(parsedPinned, { ok: true, pid: process.pid, startText: observed.startText, reason: 'ok' });
  const hostZoneObserved = observeProcessStartToken(process.pid, { env: { ...process.env, TZ: 'America/New_York', LC_ALL: 'en_US.UTF-8' } });
  assert.equal(hostZoneObserved.ok, true);
  assert.equal(hostZoneObserved.startText, observed.startText);
  const verifiedPinned = verifyRecordedProcessStart(pinnedKey);
  assert.equal(verifiedPinned.alive, true);
  assert.equal(verifiedPinned.status, 'match');
  assert.equal(verifiedPinned.reason, 'start_match');
  assert.equal(verifiedPinned.recordedStart, observed.startText);
  assert.equal(verifiedPinned.observedStart, observed.startText);

  // ps lstart has a space-padded single-digit day; pinned whitespace
  // collapsing and our parser canonicalize it without changing its instant.
  const pad2 = (value) => String(value).padStart(2, '0');
  const utcPsToken = (date) => ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'][date.getUTCDay()]
    + ' ' + ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][date.getUTCMonth()]
    + ' ' + date.getUTCDate() + ' ' + pad2(date.getUTCHours()) + ':' + pad2(date.getUTCMinutes()) + ':' + pad2(date.getUTCSeconds())
    + ' ' + date.getUTCFullYear();
  const sampleDate = new Date(Date.UTC(2026, 11, 6, 7, 49, 19));
  const sample = utcPsToken(sampleDate);
  assert.notEqual(sample, observed.startText);
  const sampleParts = sample.split(' ');
  assert.equal(sampleParts[2], '6');
  const padded = sampleParts.map((part, index) => index === 2 ? '0' + part : part).join('   ');
  const normalized = parseRecordedProcessKey(process.pid + ':   ' + padded + '  ');
  assert.deepEqual(normalized, { ok: true, pid: process.pid, startText: sample, reason: 'ok' });
  const sampleKey = process.pid + ':' + sample;
  const injectedMatch = verifyRecordedProcessStart(sampleKey, {
    isPidAlive: () => true,
    observeStart: () => ({ ok: true, startText: padded, reason: 'ok' }),
  });
  assert.equal(injectedMatch.status, 'match');
  assert.equal(injectedMatch.observedStart, sample);
  const injectedMismatch = verifyRecordedProcessStart(sampleKey, {
    isPidAlive: () => true,
    observeStart: () => ({ ok: true, startText: observed.startText, reason: 'ok' }),
  });
  assert.equal(injectedMismatch.alive, true);
  assert.equal(injectedMismatch.status, 'mismatch');
  assert.equal(injectedMismatch.reason, 'start_mismatch');
  assert.equal(injectedMismatch.recordedStart, sample);
  assert.equal(injectedMismatch.observedStart, observed.startText);

  const malformedKeys = [
    '', 'not-a-key', '0:' + observed.startText, '-3:' + observed.startText, '12x:' + observed.startText,
    process.pid + ':', process.pid + ':   ', process.pid + ':live', process.pid + ':1',
    process.pid + ':legacy-start', process.pid + ':' + observed.startText + ' UTC',
    process.pid + ':' + observed.startText + ' extra', process.pid + ':Sat Feb 30 08:00:00 2026',
    process.pid + ':Sat Feb 29 08:00:00 2025', process.pid + ':' + samplePartWithWrongYear(sample),
  ];
  for (const key of malformedKeys) {
    const parsed = parseRecordedProcessKey(key);
    assert.equal(parsed.ok, false, 'must reject synthetic/malformed key: ' + key);
    assert.equal(parsed.startText, null, key);
    const verdict = verifyRecordedProcessStart(key, { isPidAlive: () => true, observeStart: () => { throw new Error('must not probe malformed token'); } });
    assert.equal(verdict.status, 'unknown', key);
    assert.equal(verdict.alive, parsed.pid === null ? null : true, key);
    assert.equal(verdict.observedStart, null, key);
    assert.equal(verdict.recordedStart, null, key);
  }
  const unknownObservers = [
    { observeStart: () => ({ ok: false, startText: null, reason: 'ps_unreadable' }), reason: 'ps_unreadable' },
    { observeStart: () => ({ ok: true, startText: 'not a start token' }), reason: 'observed_start_malformed' },
    { observeStart: () => { throw new Error('probe exploded'); }, reason: 'process_start_unobservable' },
    { observeStart: () => null, reason: 'process_start_unobservable' },
  ];
  for (const scenario of unknownObservers) {
    const verdict = verifyRecordedProcessStart(sampleKey, { isPidAlive: () => true, observeStart: scenario.observeStart });
    assert.equal(verdict.alive, true);
    assert.equal(verdict.status, 'unknown', scenario.reason);
    assert.equal(verdict.reason, scenario.reason);
    assert.equal(verdict.recordedStart, sample);
    assert.equal(verdict.observedStart, null);
  }
  assert.equal(verifyRecordedProcessStart(sampleKey, { isPidAlive: () => null }).reason, 'pid_liveness_unknown');
  assert.equal(verifyRecordedProcessStart(sampleKey, { isPidAlive: () => undefined }).alive, null);
  assert.equal(verifyRecordedProcessStart(sampleKey, { isPidAlive: () => { throw new Error('no probe'); } }).status, 'unknown');
  const observedDead = verifyRecordedProcessStart(sampleKey + '-unparseable-suffix', { isPidAlive: () => false });
  assert.equal(observedDead.alive, false);
  assert.equal(observedDead.status, 'dead');
  assert.equal(observedDead.reason, 'pid-esrch');

  // Pin the actual ps argv and exact C/UTC child environment. The fake result
  // carries a space-padded single-digit day to exercise normalization.
  const fakeGoodToken = sampleParts.map((part, index) => index === 2 ? ' ' + part : part).join(' ');
  let psCall = null;
  const fakeSpawn = (command, args, options) => {
    psCall = { command, args, options };
    return { status: 0, stdout: '  ' + fakeGoodToken + '  \n' };
  };
  const fakeObserved = observeProcessStartToken(4242, {
    spawn: fakeSpawn, platform: 'darwin', env: { PATH: '/bin', TZ: 'Pacific/Auckland', LC_ALL: 'en_US.UTF-8' },
  });
  assert.deepEqual(fakeObserved, { ok: true, startText: sample, reason: 'ok' });
  assert.equal(psCall.command, 'ps');
  assert.deepEqual(psCall.args, ['-o', 'lstart=', '-p', '4242']);
  assert.equal(psCall.options.encoding, 'utf8');
  assert.equal(psCall.options.timeout, 1500);
  assert.equal(psCall.options.maxBuffer, 4096);
  assert.equal(psCall.options.env.TZ, 'UTC');
  assert.equal(psCall.options.env.LC_ALL, 'C');
  assert.equal(psCall.options.env.PATH, '/bin');
  assert.equal(observeProcessStartToken(0, { spawn: fakeSpawn }).ok, false);
  assert.equal(observeProcessStartToken(4242, { spawn: fakeSpawn, platform: 'win32' }).ok, false);
  assert.equal(observeProcessStartToken(4242, { spawn: () => { throw new Error('ENOENT'); }, platform: 'linux' }).ok, false);
  const unreadableOutputs = [
    { error: Object.assign(new Error('spawn ps ENOENT'), { code: 'ENOENT' }) },
    { status: 1, stdout: sample + '\n' },
    { status: 0, signal: 'SIGTERM', stdout: sample + '\n' },
    { status: null, stdout: sample + '\n' },
    { status: 0, stdout: '' },
    { status: 0, stdout: 'garbage\n' },
    { status: 0, stdout: sample + '\n' + sample + '\n' },
    { status: 0, stdout: 'x'.repeat(513) },
    { status: 0, stdout: null },
  ];
  for (const result of unreadableOutputs) {
    const probe = observeProcessStartToken(4242, { spawn: () => result, platform: 'darwin', env: {} });
    assert.equal(probe.ok, false, JSON.stringify(result));
    assert.equal(probe.startText, null);
  }

  const ctx = { teamName: 'team-current', sessionId: 'session-current' };
  const fx = verifyFixture(t, 'owner-session');
  const dir = writeSession(fx.sessionsRoot, fx.dirName, {
    team: 'team-owner', sessionId: 'owner-session', processKey: pinnedKey, journal: '{"type":"session_start"}\n',
  });
  const block = makeBlock({ team: 'team-owner', sessionId: 'owner-session', sessionDir: dir });
  const verify = (extra = {}) => verifyLiveForeignOwner({ block, sessionsRoot: fx.sessionsRoot, projectSlug: fx.slug, ctx, ...extra });
  let verdict = verify();
  assert.equal(verdict.ok, true);
  assert.equal(verdict.verdict, 'live', JSON.stringify(verdict));
  assert.equal(verdict.reason, 'identity_match_pid_alive_journal_open');
  assert.equal(verdict.foreign, true);
  assert.equal(verdict.preserve, true);
  assert.equal(verdict.takeoverAllowed, false);
  assert.equal(verdict.diagnostics.pidAlive, true);
  assert.equal(verdict.diagnostics.processStart.status, 'match');
  assert.equal(verdict.diagnostics.processStart.reason, 'start_match');
  assert.equal(verdict.diagnostics.processStart.recordedStart, observed.startText);
  assert.equal(verdict.diagnostics.processStart.observedStart, observed.startText);

  // Recycled PID: the recorded start is a well-formed distinct instant while
  // the live PID is this process. This is positive evidence of reuse, not an
  // observation failure, so takeover is permitted with the stale-owner reason.
  const staleText = utcPsToken(new Date(Date.UTC(2025, 11, 14, 8, 21, 3)));
  assert.equal(staleText, 'Sun Dec 14 08:21:03 2025');
  assert.notEqual(staleText, observed.startText);
  const staleKey = process.pid + ':' + staleText;
  writeSession(fx.sessionsRoot, fx.dirName, { team: 'team-owner', sessionId: 'owner-session', processKey: staleKey, journal: '{"type":"session_start"}\n' });
  verdict = verify();
  assert.equal(verdict.ok, true);
  assert.equal(verdict.verdict, 'dead', JSON.stringify(verdict));
  assert.equal(verdict.reason, 'identity_match_pid_reused');
  assert.equal(verdict.foreign, true);
  assert.equal(verdict.preserve, false);
  assert.equal(verdict.takeoverAllowed, true);
  assert.equal(verdict.diagnostics.pidAlive, true);
  assert.equal(verdict.diagnostics.journal.readable, true);
  assert.equal(verdict.diagnostics.journal.lastLifecycle, 'session_start');
  assert.equal(verdict.diagnostics.processStart.status, 'mismatch');
  assert.equal(verdict.diagnostics.processStart.reason, 'start_mismatch');
  assert.equal(verdict.diagnostics.pidAlive, true);
  assert.equal(verdict.diagnostics.processStart.recordedStart, staleText);
  assert.equal(verdict.diagnostics.processStart.observedStart, observed.startText);
  // An appended resumed-lifecycle marker cannot turn a proven-reused PID live.
  writeSession(fx.sessionsRoot, fx.dirName, { team: 'team-owner', sessionId: 'owner-session', processKey: staleKey, journal: '{"type":"session_start"}\n{"type":"session_end"}\n{"type":"session_start"}\n' });
  verdict = verify();
  assert.equal(verdict.verdict, 'dead');
  assert.equal(verdict.reason, 'identity_match_pid_reused');
  assert.equal(verdict.diagnostics.journal.lastLifecycle, 'session_start');
  // A genuine final session_end remains ended regardless of the stale token.
  writeSession(fx.sessionsRoot, fx.dirName, { team: 'team-owner', sessionId: 'owner-session', processKey: staleKey, journal: '{"type":"session_start"}\n{"type":"session_end"}\n' });
  verdict = verify();
  assert.equal(verdict.verdict, 'ended');
  assert.equal(verdict.reason, 'identity_match_journal_session_end');
  assert.equal(verdict.preserve, false);
  assert.equal(verdict.takeoverAllowed, true);

  // Alive PID with synthetic/legacy/corrupt recorded suffix or unobservable
  // probe: unknown + preserve; never inferred dead from failed tools.
  for (const key of [
    process.pid + ':live-start', process.pid + ':1', process.pid + ':' + sample + ' UTC', process.pid + ':Sat Feb 30 08:00:00 2026',
  ]) {
    writeSession(fx.sessionsRoot, fx.dirName, { team: 'team-owner', sessionId: 'owner-session', processKey: key, journal: '{"type":"session_start"}\n' });
    verdict = verify();
    assert.equal(verdict.verdict, 'unknown', key);
    assert.equal(verdict.reason, 'identity_match_insufficient_liveness_evidence', key);
    assert.equal(verdict.preserve, true, key);
    assert.equal(verdict.takeoverAllowed, false, key);
    assert.equal(verdict.diagnostics.pidAlive, true, key);
    assert.equal(verdict.diagnostics.processStart.status, 'unknown', key);
  }
  writeSession(fx.sessionsRoot, fx.dirName, { team: 'team-owner', sessionId: 'owner-session', processKey: pinnedKey, journal: '{"type":"session_start"}\n' });
  verdict = verify({ isPidAlive: () => true, observeStart: () => ({ ok: false, startText: null, reason: 'ps_probe_timeout' }) });
  assert.equal(verdict.verdict, 'unknown');
  assert.equal(verdict.reason, 'identity_match_insufficient_liveness_evidence');
  assert.equal(verdict.preserve, true);
  assert.equal(verdict.takeoverAllowed, false);
  assert.equal(verdict.diagnostics.pidAlive, true);
  assert.equal(verdict.diagnostics.processStart.status, 'unknown');
  assert.equal(verdict.diagnostics.processStart.reason, 'ps_probe_timeout');
  verdict = verify({ isPidAlive: () => null });
  assert.equal(verdict.verdict, 'unknown');
  assert.equal(verdict.diagnostics.processStart.status, 'unknown');
  assert.equal(verdict.diagnostics.processStart.reason, 'pid_liveness_unknown');
  assert.equal(verdict.diagnostics.pidAlive, null);
  assert.equal(verdict.preserve, true);

  const dpid = deadPid();
  writeSession(fx.sessionsRoot, fx.dirName, { team: 'team-owner', sessionId: 'owner-session', processKey: dpid + ':legacy-suffix', journal: '{"type":"session_start"}\n' });
  verdict = verify();
  assert.equal(verdict.verdict, 'dead');
  assert.equal(verdict.reason, 'identity_match_pid_esrch');
  assert.equal(verdict.preserve, false);
  assert.equal(verdict.takeoverAllowed, true);
  assert.equal(verdict.diagnostics.pidAlive, false);
  assert.equal(verdict.diagnostics.processStart.status, 'dead');
  assert.equal(verdict.diagnostics.processStart.reason, 'pid-esrch');
});

function samplePartWithWrongYear(sample) {
  return sample.replace(/ 2026$/, ' 2025');
}

test('managed_ownership_markers_follow_pinned_html_fence_and_inline_grammar', () => {
  const good = makeBlock();
  const goodLineCount = good.split('\n').length;
  const T3 = T + T + T;
  const host = '# Host notes\n\n';
  const vectors = [
    { id: 'normal-host-preface-tail', document: host + good + '\n\n# Tail\n', state: 'FOUND', cause: null, spans: [[2, 2 + goodLineCount - 1]], guard: { ok: true, state: 'found', reason: 'ok', block: good } },
    { id: 'normal-root', document: good, state: 'FOUND', cause: null, spans: [[0, goodLineCount - 1]], guard: { ok: true, state: 'found', reason: 'ok', block: good } },
    { id: 'commented-example', document: '# Host notes\n\n<!-- example\n' + good + '\n-->\n', state: 'UNKNOWN', cause: 'COMMENT_BOUNDARY', spans: [], guard: { ok: false, state: 'unknown', reason: 'uncertain-markdown-boundary:COMMENT_BOUNDARY' } },
    { id: 'plain-unclosed-comment-around', document: '# Host\n\n<!--\n' + good + '\n-->', state: 'UNKNOWN', cause: 'COMMENT_BOUNDARY', spans: [], guard: { ok: false, state: 'unknown', reason: 'uncertain-markdown-boundary:COMMENT_BOUNDARY' } },
    { id: 'backtick-fenced-example', document: T3 + '\n' + good + '\n' + T3 + '\n', state: 'ABSENT', cause: null, spans: [], guard: { ok: false, state: 'absent', reason: 'no-session-markers' } },
    { id: 'tilde-fenced-example', document: '~~~text\n' + good + '\n~~~\n', state: 'ABSENT', cause: null, spans: [], guard: { ok: false, state: 'absent', reason: 'no-session-markers' } },
    { id: 'inline-code-marker-copy', document: '# Host\n\n' + T + SESSION_START_MARKER + T + '\n## Current Session\n' + T + SESSION_END_MARKER + T + '\n', state: 'ABSENT', cause: null, spans: [], guard: { ok: false, state: 'absent', reason: 'no-session-markers' } },
    { id: 'prose-inline-code-copy', document: '# Host\n\nExample ' + T + SESSION_START_MARKER + T + ' and ' + T + SESSION_END_MARKER + T + '\n', state: 'ABSENT', cause: null, spans: [], guard: { ok: false, state: 'absent', reason: 'no-session-markers' } },
    { id: 'unclosed-fence-before-block', document: '# Host\n\n' + T3 + '\nunclosed\n' + good + '\n', state: 'UNKNOWN', cause: 'UNCLOSED_FENCE', spans: [], guard: { ok: false, state: 'unknown', reason: 'uncertain-markdown-boundary:UNCLOSED_FENCE' } },
    { id: 'unclosed-comment-before-block', document: '# Host\n\n<!-- unclosed\n' + good + '\n', state: 'UNKNOWN', cause: 'COMMENT_BOUNDARY', spans: [], guard: { ok: false, state: 'unknown', reason: 'uncertain-markdown-boundary:COMMENT_BOUNDARY' } },
    // Pinned parser finds rows inside <script>, but guard is deliberately
    // narrower: a marker in an HTML block is ambiguous and never rewritten.
    { id: 'script-html-block-conservative', document: '# Host\n\n<script>\n' + good + '\n</script>\n', state: 'FOUND', cause: null, spans: [[3, 3 + goodLineCount - 1]], guard: { ok: false, state: 'unknown', reason: 'markers-inside-html-block' } },
    // Pinned locator accepts an already complete leading block before a later
    // unclosed fence; guard keeps the block readonly-conservative instead.
    { id: 'good-block-then-unclosed-fence-conservative', document: good + '\n' + T3 + '\nunclosed\n', state: 'FOUND', cause: null, spans: [[0, goodLineCount - 1]], guard: { ok: false, state: 'unknown', reason: 'uncertain-markdown-boundary:UNCLOSED_FENCE' } },
    { id: 'good-block-then-closed-html-comment', document: good + '\n<!-- trailing host comment\n-->\n', state: 'FOUND', cause: null, spans: [[0, goodLineCount - 1]], guard: { ok: true, state: 'found', reason: 'ok', block: good } },
  ];
  const hooksPath = path.join(REPO_ROOT, 'vendor', 'pact-plugin', 'pact-plugin', 'hooks');
  const oracleScript = [
    'import json, sys',
    'from shared.claude_md_markers import parse',
    'S = "<!-- SESSION_START -->"',
    'E = "<!-- SESSION_END -->"',
    'documents = json.load(sys.stdin)',
    'results = []',
    'for document in documents:',
    '    found = parse(document).find_block(S, E)',
    '    results.append({"state": str(found.state).split(".")[-1], "cause": (str(found.cause).split(".")[-1] if found.cause is not None else None), "spans": [list(span) for span in found.spans]})',
    'print(json.dumps(results))',
  ].join('\n');
  const oracle = spawnSync('python3', ['-c', oracleScript], {
    input: JSON.stringify(vectors.map((vector) => vector.document)), encoding: 'utf8', cwd: hooksPath, maxBuffer: 64 * 1024 * 1024,
    env: { ...process.env, PYTHONPATH: hooksPath, PYTHONDONTWRITEBYTECODE: '1' },
  });
  assert.equal(oracle.status, 0, 'real pinned marker oracle failed: ' + String(oracle.stderr || oracle.error));
  const pinned = JSON.parse(oracle.stdout);
  assert.equal(pinned.length, vectors.length);
  for (let index = 0; index < vectors.length; index += 1) {
    const vector = vectors[index];
    assert.equal(pinned[index].state, vector.state, vector.id + ' pinned state');
    assert.equal(pinned[index].cause, vector.cause, vector.id + ' pinned cause');
    assert.deepEqual(pinned[index].spans, vector.spans, vector.id + ' pinned spans');
    const parsed = parseManagedOwnership(vector.document);
    assert.equal(parsed.ok, vector.guard.ok, vector.id + ' guard ok');
    assert.equal(parsed.state, vector.guard.state, vector.id + ' guard state');
    assert.equal(parsed.reason, vector.guard.reason, vector.id + ' guard reason');
    if (vector.guard.block) assert.equal(parsed.block, vector.guard.block, vector.id + ' exact guard block');
    else assert.equal(parsed.block, null, vector.id + ' refused block is null');
  }

  // Hidden markers can never authorize ownership, become a foreign block, or
  // be rewritten by a merge. Invalid/absent inputs remain byte-unchanged.
  const real = makeBlock({ team: 'team-a', sessionId: 'session-a' });
  const commented = '# Host notes\n\n<!-- example\n' + real + '\n-->\n';
  const foreign = makeBlock({ team: 'team-b', sessionId: 'session-b' });
  const prior = { base: '/proj', path: '/proj/CLAUDE.md', hash: 'a'.repeat(64), count: null, state: 'not_found' };
  let merged = mergeOwnership({ currentDocument: commented, foreignBlock: foreign, bBaseline: prior });
  assert.equal(merged.ok, false);
  assert.equal(merged.changed, false);
  assert.equal(merged.document, null);
  assert.equal(merged.reason, 'current_document_uncertain-markdown-boundary:COMMENT_BOUNDARY');
  const validCurrent = '# Host\n\n' + foreign + '\nHost tail\n';
  merged = mergeOwnership({ currentDocument: validCurrent, foreignBlock: commented, bBaseline: prior });
  assert.equal(merged.ok, false);
  assert.equal(merged.document, null);
  assert.equal(merged.reason, 'foreign_block_malformed:uncertain-markdown-boundary:COMMENT_BOUNDARY');
  for (const hidden of [
    T3 + '\n' + real + '\n' + T3 + '\n',
    '# Host\n\n' + T + SESSION_START_MARKER + T + '\n' + T + SESSION_END_MARKER + T + '\n',
    '# Host\n\n<script>\n' + real + '\n</script>\n',
  ]) {
    const parsed = parseManagedOwnership(hidden);
    assert.equal(parsed.ok, false, parsed.reason);
    merged = mergeOwnership({ currentDocument: hidden, foreignBlock: foreign, bBaseline: prior });
    assert.equal(merged.ok, false, parsed.reason);
    assert.equal(merged.document, null);
    merged = mergeOwnership({ currentDocument: validCurrent, foreignBlock: hidden, bBaseline: prior });
    assert.equal(merged.ok, false, parsed.reason);
    assert.equal(merged.document, null);
    assert.equal(merged.reason, 'foreign_block_malformed:' + parsed.reason);
  }
  const hiddenVerdict = verifyLiveForeignOwner({ block: '<!-- example\n' + real + '\n-->', sessionsRoot: '/definitely/not/present', ctx: { teamName: 'team-current', sessionId: 'session-current' } });
  assert.equal(hiddenVerdict.ok, true);
  assert.equal(hiddenVerdict.verdict, 'unknown');
  assert.equal(hiddenVerdict.preserve, true);
  assert.equal(hiddenVerdict.takeoverAllowed, false);
  assert.equal(hiddenVerdict.owner, null);
  assert.equal(hiddenVerdict.reason, 'managed-block-malformed-or-absent');
  for (const scripted of ['# Host\n\n<script>\n' + real + '\n</script>\n', good + '\n' + T3 + '\nunclosed\n']) {
    const verdict = verifyLiveForeignOwner({ block: scripted, sessionsRoot: '/definitely/not/present', ctx: { teamName: 'team-current', sessionId: 'session-current' } });
    assert.equal(verdict.verdict, 'unknown');
    assert.equal(verdict.preserve, true);
    assert.equal(verdict.takeoverAllowed, false);
  }
  const safeMerged = mergeOwnership({ currentDocument: host + real + '\nHost tail\n', foreignBlock: foreign, bBaseline: prior });
  assert.equal(safeMerged.ok, true);
  assert.equal(safeMerged.document, host + foreign + '\nHost tail\n');
  assert.equal(safeMerged.baseline.hash, sha256Hex(host + foreign + '\nHost tail\n'));
});

test('mergeOwnership_rejects_noncanonical_foreign_block_bytes_before_splice', () => {
  const prefix = '# Host title\n\nhost bytes\n';
  const suffix = '\n## Host tail\nlatest\n';
  const current = prefix + makeBlock({ team: 'team-a', sessionId: 'session-a' }) + suffix;
  const blockB = makeBlock({ team: 'team-b', sessionId: 'session-b' });
  const prior = { base: '/proj', path: '/proj/CLAUDE.md', hash: 'h'.repeat(64), count: 7, state: 'found' };
  const snapshot = { base: '/proj', path: '/proj/CLAUDE.md', mode: 0o600 };
  const exactInjectedForeign = [
    blockB + '\nEXTRA trailing junk\n',
    blockB + '\ntrailing',
    blockB + '\n',
    '\n' + blockB,
    'leading junk\n' + blockB,
    '\uFEFF' + blockB,
  ];
  for (const candidate of exactInjectedForeign) {
    const viaString = mergeOwnership({ currentDocument: current, foreignBlock: candidate, bBaseline: prior, snapshot });
    assert.equal(viaString.ok, false);
    assert.equal(viaString.changed, false);
    assert.equal(viaString.document, null);
    assert.equal(viaString.block, null);
    assert.equal(viaString.baseline, null);
    assert.equal(viaString.reason, 'foreign_block_not_canonical_exact', JSON.stringify(candidate.slice(-30)));
    const viaObject = mergeOwnership({ currentDocument: current, foreignBlock: { block: candidate }, bBaseline: prior, snapshot });
    assert.equal(viaObject.ok, false);
    assert.equal(viaObject.document, null);
    assert.equal(viaObject.reason, viaString.reason);
  }
  const malformedForeign = [
    'x' + blockB,
    blockB + '\n' + blockB,
    blockB.replace('## Current Session', '## Current Session\n- Extra: injected'),
    blockB.replace(SESSION_END_MARKER, ''),
  ];
  for (const candidate of malformedForeign) {
    const parsed = parseManagedOwnership(candidate);
    assert.equal(parsed.ok, false, JSON.stringify(candidate.slice(-30)));
    const viaString = mergeOwnership({ currentDocument: current, foreignBlock: candidate, bBaseline: prior, snapshot });
    assert.equal(viaString.ok, false);
    assert.equal(viaString.document, null);
    assert.equal(viaString.reason, 'foreign_block_malformed:' + parsed.reason);
    const viaObject = mergeOwnership({ currentDocument: current, foreignBlock: { exact: candidate }, bBaseline: prior, snapshot });
    assert.equal(viaObject.ok, false);
    assert.equal(viaObject.document, null);
    assert.equal(viaObject.reason, viaString.reason);
  }
  for (const objectForm of [{ exact: blockB + '\nINJECTED' }, { block: '\n' + blockB }, { exact: blockB, block: blockB + 'junk' }]) {
    const result = mergeOwnership({ currentDocument: current, foreignBlock: objectForm, bBaseline: prior, snapshot });
    assert.equal(result.ok, false, JSON.stringify(objectForm));
    assert.equal(result.document, null);
  }
  // A canonical validated block is accepted as a string, parsed object or
  // exact-only object, and only its exact bytes replace A's span.
  const direct = mergeOwnership({ currentDocument: current, foreignBlock: blockB, bBaseline: prior, snapshot });
  assert.equal(direct.ok, true);
  assert.equal(direct.changed, true);
  assert.equal(direct.block, blockB);
  assert.equal(direct.document, prefix + blockB + suffix);
  assert.equal(direct.baseline.base, '/proj');
  assert.equal(direct.baseline.path, '/proj/CLAUDE.md');
  assert.equal(direct.baseline.hash, sha256Hex(prefix + blockB + suffix));
  assert.equal(direct.baseline.count, null);
  assert.equal(direct.baseline.state, 'not_found');
  const parsedForeign = parseManagedOwnership(blockB);
  assert.equal(parsedForeign.ok, true);
  const fromParsed = mergeOwnership({ currentDocument: current, foreignBlock: parsedForeign, bBaseline: prior, snapshot });
  assert.equal(fromParsed.ok, true);
  assert.equal(fromParsed.document, direct.document);
  const fromExact = mergeOwnership({ currentDocument: current, foreignBlock: { exact: blockB }, bBaseline: prior, snapshot });
  assert.equal(fromExact.ok, true);
  assert.equal(fromExact.document, direct.document);
  const already = mergeOwnership({ currentDocument: direct.document, foreignBlock: blockB, bBaseline: direct.baseline, snapshot });
  assert.equal(already.ok, true);
  assert.equal(already.changed, false);
  assert.equal(already.document, direct.document);
  assert.equal(already.baseline.hash, direct.baseline.hash);
});

function canonicalOwnStart(pid = process.pid) {
  if (process.platform === 'linux') {
    const stat = fs.readFileSync('/proc/' + pid + '/stat', 'utf8');
    const close = stat.lastIndexOf(')');
    assert.notEqual(close, -1);
    const fields = stat.slice(close + 2).trim().split(/\s+/);
    assert.match(fields[19], /^\d+$/);
    return 'linux-starttime:' + fields[19];
  }
  const observed = observeProcessStartToken(pid);
  assert.equal(observed.ok, true, JSON.stringify(observed));
  return 'ps-lstart-utc:' + observed.startText;
}

function assertCanonicalLockRecord(record) {
  assert.equal(record.identityKind, 'process-start-canonical');
  if (process.platform === 'linux') {
    assert.match(record.start, /^linux-starttime:\d+$/);
  } else if (process.platform === 'darwin' || process.platform === 'freebsd') {
    assert.ok(record.start.startsWith('ps-lstart-utc:'), 'pinned UTC ps identity: ' + record.start);
    const token = record.start.slice('ps-lstart-utc:'.length);
    const parsed = parseRecordedProcessKey('1:' + token);
    assert.equal(parsed.ok, true, JSON.stringify(parsed));
    assert.equal(parsed.startText, token);
  }
}

function outputLine(output, prefix) {
  const start = output.indexOf(prefix);
  if (start < 0) return null;
  const end = output.indexOf('\n', start);
  if (end < 0) return null;
  return output.slice(start + prefix.length, end);
}

const ROUND26_HOLDER_SCRIPT = [
  "import fs from 'node:fs';",
  "import { acquireOwnershipLock } from " + JSON.stringify(pathToFileURL(guardPath).href) + ";",
  "const result = acquireOwnershipLock({ stateRoot: process.env.G_STATE, targetPath: process.env.G_TARGET, timeoutMs: 1500, pollMs: 20 });",
  "if (!result.ok) { fs.writeSync(1, 'ERROR:' + JSON.stringify({ ok: result.ok, code: result.code || null, reason: result.reason || null }) + '\\n'); process.exit(1); }",
  "const record = JSON.parse(fs.readFileSync(result.lockPath, 'utf8'));",
  "fs.writeSync(1, 'READY:' + JSON.stringify({ token: result.token, lockPath: result.lockPath, record }) + '\\n');",
  "const wait = new Int32Array(new SharedArrayBuffer(4));",
  "const until = Date.now() + 15000;",
  "while (!fs.existsSync(process.env.G_RELEASE)) {",
  "  if (Date.now() >= until) { const timedOut = result.release(); fs.writeSync(1, 'ERROR:' + JSON.stringify({ timeout: true, release: timedOut }) + '\\n'); process.exit(2); }",
  "  Atomics.wait(wait, 0, 0, 10);",
  "}",
  "const released = result.release();",
  "fs.writeSync(1, 'RELEASED:' + JSON.stringify(released) + '\\n');",
].join('\n');

const ROUND26_CONTENDER_SCRIPT = [
  "import fs from 'node:fs';",
  "import { acquireOwnershipLock } from " + JSON.stringify(pathToFileURL(guardPath).href) + ";",
  "const result = acquireOwnershipLock({ stateRoot: process.env.G_STATE, targetPath: process.env.G_TARGET, timeoutMs: 320, pollMs: 20 });",
  "const summary = { ok: result.ok, code: result.code || null, reason: result.reason || null, attempts: result.attempts };",
  "if (result.ok) { const released = result.release(); summary.released = released && released.released; }",
  "fs.writeSync(1, 'RESULT:' + JSON.stringify(summary) + '\\n');",
  "if (result.ok) process.exitCode = 3;",
].join('\n');

async function launchWaitingLockHolder({ stateRoot, targetPath, env = {} }) {
  const releasePath = path.join(path.dirname(stateRoot), 'release-' + crypto.randomBytes(6).toString('hex'));
  const child = spawn(process.execPath, ['--input-type=module', '-e', ROUND26_HOLDER_SCRIPT], {
    env: { ...process.env, ...env, G_STATE: stateRoot, G_TARGET: targetPath, G_RELEASE: releasePath },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let output = '';
  let errors = '';
  child.stdout.on('data', (chunk) => { output += chunk.toString('utf8'); });
  child.stderr.on('data', (chunk) => { errors += chunk.toString('utf8'); });
  const exited = new Promise((resolve) => child.once('exit', (code, signal) => resolve({ code, signal })));
  let disposed = false;
  const dispose = async () => {
    if (disposed) return;
    disposed = true;
    if (child.exitCode === null && child.signalCode === null) { child.kill('SIGKILL'); await exited; }
  };
  const deadline = Date.now() + 10000;
  let readyLine = null;
  while ((readyLine = outputLine(output, 'READY:')) === null) {
    if (Date.now() >= deadline || child.exitCode !== null) throw new Error('holder not ready: output=' + JSON.stringify(output) + ' stderr=' + JSON.stringify(errors));
    await new Promise((resolve) => setTimeout(resolve, 15));
  }
  const ready = JSON.parse(readyLine);
  const release = async () => {
    fs.writeFileSync(releasePath, 'release\n');
    const until = Date.now() + 10000;
    let line = null;
    while ((line = outputLine(output, 'RELEASED:')) === null) {
      if (Date.now() >= until || child.exitCode !== null) throw new Error('holder did not release: output=' + JSON.stringify(output) + ' stderr=' + JSON.stringify(errors));
      await new Promise((resolve) => setTimeout(resolve, 10));
    }
    const exit = await Promise.race([exited, new Promise((_, reject) => setTimeout(() => reject(new Error('holder exit timeout')), 5000))]);
    if (exit.code !== 0) throw new Error('holder exit ' + JSON.stringify(exit) + ' stderr=' + JSON.stringify(errors));
    return JSON.parse(line);
  };
  return { ready, release, dispose };
}

test('r26_canonical_process_start_is_tz_pinned_and_live_holder_survives_foreign_tz_contender', async (t) => {
  const root = scratch(t);
  const stateRoot = path.join(root, 'state');
  fs.mkdirSync(stateRoot);
  const targetPath = path.join(root, 'project', '.claude', 'CLAUDE.md');
  const holder = await launchWaitingLockHolder({ stateRoot, targetPath, env: { TZ: 'America/New_York' } });
  try {
    assertCanonicalLockRecord(holder.ready.record);
    assert.ok(Number.isSafeInteger(holder.ready.record.pid) && holder.ready.record.pid > 0 && holder.ready.record.pid !== process.pid, 'holder pid is the real child process');
    const holderBytes = fs.readFileSync(holder.ready.lockPath, 'utf8');
    const contender = spawnSync(process.execPath, ['--input-type=module', '-e', ROUND26_CONTENDER_SCRIPT], {
      env: { ...process.env, TZ: 'Asia/Tokyo', G_STATE: stateRoot, G_TARGET: targetPath },
      encoding: 'utf8', timeout: 8000, maxBuffer: 1024 * 1024,
    });
    assert.equal(contender.status, 0, 'contender stdout=' + JSON.stringify(contender.stdout) + ' stderr=' + JSON.stringify(contender.stderr) + ' error=' + String(contender.error));
    const result = JSON.parse(outputLine(contender.stdout, 'RESULT:'));
    assert.equal(result.ok, false);
    assert.equal(result.code, 'LOCK_TIMEOUT');
    assert.equal(result.reason, 'held_by_live_owner');
    assert.ok(result.attempts >= 2, 'foreign-TZ contender retried while holder stayed live: ' + JSON.stringify(result));
    assert.equal(fs.readFileSync(holder.ready.lockPath, 'utf8'), holderBytes, 'live New York holder bytes unchanged by Tokyo contender');
    const stored = JSON.parse(holderBytes);
    assertCanonicalLockRecord(stored);
    assert.equal(stored.token, holder.ready.token);
    const released = await holder.release();
    assert.equal(released.released, true, JSON.stringify(released));
    assert.equal(fs.existsSync(holder.ready.lockPath), false);
  } finally {
    await holder.dispose();
  }
});

test('r26_legacy_noncanonical_and_unobservable_live_locks_fail_closed', (t) => {
  const root = scratch(t);
  const targetPath = path.join(root, 'project', '.claude', 'CLAUDE.md');
  const canonicalTarget = canonicalAbsentTarget(targetPath);
  const lockName = crypto.createHash('sha256').update(canonicalTarget, 'utf8').digest('hex') + '.lock';
  const prepare = (label, extra) => {
    const stateRoot = path.join(root, 'state-' + label);
    const dir = path.join(stateRoot, 'project-memory-locks');
    fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
    fs.chmodSync(dir, 0o700);
    const file = path.join(dir, lockName);
    const payload = { token: 'r26-holder-token-' + label, pid: process.pid, targetPath: canonicalTarget, createdAt: '2026-01-01T00:00:00.000Z', ...extra };
    const bytes = JSON.stringify(payload) + '\n';
    fs.writeFileSync(file, bytes, { mode: 0o600 });
    return { stateRoot, dir, file, bytes };
  };
  const ownCanonical = canonicalOwnStart();
  const legacyPs = 'ps-lstart:Sat Dec 19 12:33:25 2026';
  const canonicalLooking = 'ps-lstart-utc:Sat Dec 19 12:33:25 2026';
  const protectedVariants = [
    ['legacy-unpinned-local-ps', { identityKind: 'process-start', start: legacyPs }],
    ['legacy-arbitrary-old-start', { identityKind: 'process-start', start: 'old-start' }],
    ['legacy-pinned-prefix-without-canonical-kind', { identityKind: 'process-start', start: canonicalLooking }],
    ['canonical-kind-legacy-local-ps', { identityKind: 'process-start-canonical', start: legacyPs }],
    ['canonical-kind-malformed-date', { identityKind: 'process-start-canonical', start: 'ps-lstart-utc:not-a-date' }],
    ['canonical-kind-trailing-space', { identityKind: 'process-start-canonical', start: canonicalLooking + ' ' }],
    ['canonical-kind-malformed-linux', { identityKind: 'process-start-canonical', start: 'linux-starttime:not-digits' }],
    ['canonical-kind-leading-zero-linux', { identityKind: 'process-start-canonical', start: 'linux-starttime:00123' }],
    ['canonical-kind-unbounded-linux', { identityKind: 'process-start-canonical', start: 'linux-starttime:' + '9'.repeat(120) }],
    ['canonical-kind-unbounded', { identityKind: 'process-start-canonical', start: 'ps-lstart-utc:' + 'x'.repeat(600) }],
    ['unknown-kind-canonical-looking', { identityKind: 'process-start-v2', start: canonicalLooking }],
    ['wallclock-kind-canonical-looking', { identityKind: 'wallclock-fallback', start: canonicalLooking }],
  ];
  for (const [label, variant] of protectedVariants) {
    const seeded = prepare(label, variant);
    const result = acquireOwnershipLock({ stateRoot: seeded.stateRoot, targetPath, timeoutMs: 70, pollMs: 10, startIdentityOf: () => ownCanonical });
    assert.equal(result.ok, false, label + ': ' + JSON.stringify(result));
    assert.equal(result.code, 'LOCK_TIMEOUT', label);
    assert.equal(result.reason, 'held_by_live_or_reused_owner', label + ': legacy/noncanonical live holder is unknown, never reclaimed');
    assert.equal(fs.readFileSync(seeded.file, 'utf8'), seeded.bytes, label + ': holder bytes preserved');
  }
  for (const [label, liveness] of [['pid-unknown-null', () => null], ['pid-unknown-throw', () => { throw new Error('liveness probe unavailable'); }]]) {
    const seeded = prepare(label, { identityKind: 'process-start-canonical', start: ownCanonical });
    const result = acquireOwnershipLock({ stateRoot: seeded.stateRoot, targetPath, timeoutMs: 70, pollMs: 10, isPidAlive: liveness, startIdentityOf: () => ownCanonical });
    assert.equal(result.ok, false, label);
    assert.equal(result.code, 'LOCK_TIMEOUT', label);
    assert.equal(result.reason, 'holder_liveness_unknown', label);
    assert.equal(fs.readFileSync(seeded.file, 'utf8'), seeded.bytes, label + ': unknown liveness never stale');
  }
  const otherFamily = ownCanonical.startsWith('linux-starttime:') ? 'ps-lstart-utc:Sun Dec 14 08:21:03 2025' : 'linux-starttime:12345';
  const observerOutcomes = [
    ['null', () => null], ['malformed', () => 'garbage'], ['legacy-prefix', () => legacyPs],
    ['different-family', () => otherFamily], ['noncanonical-trailing', () => ownCanonical + ' '],
    ['throws', () => { throw new Error('ps unavailable'); }],
  ];
  for (const [label, unavailable] of observerOutcomes) {
    const seeded = prepare('observer-' + label, { identityKind: 'process-start-canonical', start: ownCanonical });
    let calls = 0;
    const sequenceSeam = () => { calls += 1; return calls === 1 ? ownCanonical : unavailable(); };
    const result = acquireOwnershipLock({ stateRoot: seeded.stateRoot, targetPath, timeoutMs: 70, pollMs: 10, isPidAlive: () => true, startIdentityOf: sequenceSeam });
    assert.equal(result.ok, false, label + ': ' + JSON.stringify(result));
    assert.equal(result.code, 'LOCK_TIMEOUT', label);
    assert.equal(result.reason, 'held_by_live_owner', label + ': unavailable/malformed live probe is never a mismatch');
    assert.ok(calls >= result.attempts + 1, label + ': creation + each contention observed');
    assert.equal(fs.readFileSync(seeded.file, 'utf8'), seeded.bytes, label + ': canonical holder bytes preserved');
  }
});

test('r26_pinned_probe_unavailable_creation_uses_wallclock_fallback_and_alive_fallback_is_never_stale', async (t) => {
  const root = scratch(t);
  const stateRoot = path.join(root, 'state-seam');
  const targetPath = path.join(root, 'project', '.claude', 'CLAUDE.md');
  const fixedNow = 1700000000000;
  const fallback = acquireOwnershipLock({ stateRoot, targetPath, timeoutMs: 300, pollMs: 20, now: () => fixedNow, startIdentityOf: () => null });
  assert.equal(fallback.ok, true, JSON.stringify(fallback));
  assert.equal(fallback.attempts, 1);
  const fallbackBytes = fs.readFileSync(fallback.lockPath, 'utf8');
  const fallbackRecord = JSON.parse(fallbackBytes);
  assert.equal(fallbackRecord.identityKind, 'wallclock-fallback');
  assert.equal(fallbackRecord.start, 'wall:' + fixedNow);
  assert.equal(fallbackRecord.createdAt, new Date(fixedNow).toISOString());
  const blockedFallback = acquireOwnershipLock({ stateRoot, targetPath, timeoutMs: 80, pollMs: 10, startIdentityOf: () => canonicalOwnStart() });
  assert.equal(blockedFallback.ok, false);
  assert.equal(blockedFallback.code, 'LOCK_TIMEOUT');
  assert.equal(blockedFallback.reason, 'held_by_live_or_reused_owner');
  assert.ok(blockedFallback.attempts >= 2);
  assert.equal(fs.readFileSync(fallback.lockPath, 'utf8'), fallbackBytes, 'wallclock fallback holder is protected while alive');
  assert.equal(fallback.release().released, true);
  if (process.platform === 'darwin' || process.platform === 'freebsd') {
    const probeState = path.join(root, 'state-missing-ps');
    const probeTarget = path.join(root, 'project-missing-ps', '.claude', 'CLAUDE.md');
    const holder = await launchWaitingLockHolder({ stateRoot: probeState, targetPath: probeTarget, env: { PATH: path.join(root, 'no-ps-on-path') } });
    try {
      assert.equal(holder.ready.record.identityKind, 'wallclock-fallback', 'unavailable pinned ps probe never fabricates a process-start token');
      assert.match(holder.ready.record.start, /^wall:[0-9]+$/);
      const heldBytes = fs.readFileSync(holder.ready.lockPath, 'utf8');
      const contender = spawnSync(process.execPath, ['--input-type=module', '-e', ROUND26_CONTENDER_SCRIPT], {
        env: { ...process.env, TZ: 'Asia/Tokyo', G_STATE: probeState, G_TARGET: probeTarget },
        encoding: 'utf8', timeout: 8000, maxBuffer: 1024 * 1024,
      });
      assert.equal(contender.status, 0, 'contender stdout=' + JSON.stringify(contender.stdout) + ' stderr=' + JSON.stringify(contender.stderr));
      const result = JSON.parse(outputLine(contender.stdout, 'RESULT:'));
      assert.equal(result.ok, false);
      assert.equal(result.code, 'LOCK_TIMEOUT');
      assert.equal(result.reason, 'held_by_live_or_reused_owner');
      assert.ok(result.attempts >= 2);
      assert.equal(fs.readFileSync(holder.ready.lockPath, 'utf8'), heldBytes);
      const released = await holder.release();
      assert.equal(released.released, true, JSON.stringify(released));
      assert.equal(fs.existsSync(holder.ready.lockPath), false);
    } finally {
      await holder.dispose();
    }
  }
});

test('r26_definite_esrch_or_canonical_pid_reuse_still_reclaims', (t) => {
  const root = scratch(t);
  const targetPath = path.join(root, 'project', '.claude', 'CLAUDE.md');
  const canonicalTarget = canonicalAbsentTarget(targetPath);
  const lockName = crypto.createHash('sha256').update(canonicalTarget, 'utf8').digest('hex') + '.lock';
  const prepare = (label, payload) => {
    const stateRoot = path.join(root, 'state-' + label);
    const dir = path.join(stateRoot, 'project-memory-locks');
    fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
    fs.chmodSync(dir, 0o700);
    const file = path.join(dir, lockName);
    fs.writeFileSync(file, JSON.stringify(payload) + '\n', { mode: 0o600 });
    return { stateRoot, dir, file };
  };
  const ownCanonical = canonicalOwnStart();
  const deadVariants = [
    ['dead-legacy-local-ps', { identityKind: 'process-start', start: 'ps-lstart:Sat Dec 19 12:33:25 2026' }],
    ['dead-legacy-arbitrary', { identityKind: 'process-start', start: 'old-start' }],
    ['dead-canonical-old', { identityKind: 'process-start-canonical', start: 'ps-lstart-utc:Sun Dec 14 08:21:03 2025' }],
  ];
  for (const [label, variant] of deadVariants) {
    const payload = { token: 'r26-dead-' + label, pid: deadPid(), targetPath: canonicalTarget, createdAt: '2026-01-01T00:00:00.000Z', ...variant };
    const seeded = prepare(label, payload);
    const reclaimed = acquireOwnershipLock({ stateRoot: seeded.stateRoot, targetPath, timeoutMs: 500, pollMs: 20 });
    assert.equal(reclaimed.ok, true, label + ': ' + JSON.stringify(reclaimed));
    assert.notEqual(reclaimed.token, payload.token, label);
    assert.ok(reclaimed.attempts >= 2, label);
    const record = JSON.parse(fs.readFileSync(reclaimed.lockPath, 'utf8'));
    assertCanonicalLockRecord(record);
    assert.equal(record.start, ownCanonical, label);
    assert.equal(reclaimed.release().released, true, label);
    assert.deepEqual(fs.readdirSync(seeded.dir), [], label);
  }
  const historicalCanonical = ownCanonical === 'ps-lstart-utc:Sun Dec 14 08:21:03 2025' ? 'ps-lstart-utc:Mon Dec 15 08:21:03 2025' : 'ps-lstart-utc:Sun Dec 14 08:21:03 2025';
  const staleCanonical = ownCanonical.startsWith('linux-starttime:') ? 'linux-starttime:' + (BigInt(ownCanonical.slice('linux-starttime:'.length)) + 12345n).toString() : historicalCanonical;
  assert.notEqual(staleCanonical, ownCanonical);
  const reusePayload = { token: 'r26-reused-pid-old-token', pid: process.pid, targetPath: canonicalTarget, createdAt: '2026-01-01T00:00:00.000Z', identityKind: 'process-start-canonical', start: staleCanonical };
  const reuseState = prepare('canonical-reuse', reusePayload);
  const reused = acquireOwnershipLock({ stateRoot: reuseState.stateRoot, targetPath, timeoutMs: 500, pollMs: 20 });
  assert.equal(reused.ok, true, JSON.stringify(reused));
  assert.notEqual(reused.token, reusePayload.token);
  assert.ok(reused.attempts >= 2);
  const reuseRecord = JSON.parse(fs.readFileSync(reused.lockPath, 'utf8'));
  assertCanonicalLockRecord(reuseRecord);
  assert.equal(reuseRecord.start, ownCanonical, 'new canonical live start replaces proven-reused old start');
  assert.equal(reused.release().released, true);
  assert.deepEqual(fs.readdirSync(reuseState.dir), []);
  if (process.platform === 'linux') {
    const legacyLinuxBytes = { token: 'r26-legacy-linux-live', pid: process.pid, targetPath: canonicalTarget, createdAt: '2026-01-01T00:00:00.000Z', identityKind: 'process-start', start: ownCanonical };
    const legacyLinuxState = prepare('legacy-linux-same', legacyLinuxBytes);
    const held = acquireOwnershipLock({ stateRoot: legacyLinuxState.stateRoot, targetPath, timeoutMs: 70, pollMs: 10 });
    assert.equal(held.ok, false);
    assert.equal(held.code, 'LOCK_TIMEOUT');
    assert.equal(held.reason, 'held_by_live_owner');
    const legacyLinuxOld = { ...legacyLinuxBytes, token: 'r26-legacy-linux-old', start: staleCanonical };
    const legacyReuseState = prepare('legacy-linux-reuse', legacyLinuxOld);
    const legacyReused = acquireOwnershipLock({ stateRoot: legacyReuseState.stateRoot, targetPath, timeoutMs: 500, pollMs: 20 });
    assert.equal(legacyReused.ok, true, JSON.stringify(legacyReused));
    assert.equal(legacyReused.release().released, true);
  }
});
