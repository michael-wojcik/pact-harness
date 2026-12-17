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
  mergeOwnership, computeBaseline, readBaseline, sha256Hex,
} from '../lib/project-memory-guard.js';
import { HarnessWorker } from '../lib/worker.js';

const T = String.fromCharCode(96);
const guardPath = fileURLToPath(new URL('../lib/project-memory-guard.js', import.meta.url));
const RESOLVER = { module: 'shared.claude_md_manager', function: 'resolve_managed_document', pluginRoot: '/plugin' };

function scratch(t) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-guard-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  return root;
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
  const scenarios = [
    { name: 'live-open', team: 'team-owner', sessionId: 'session-live', processKey: process.pid + ':live', journal: '{"type":"session_start"}\n', expected: 'live' },
    { name: 'missing-journal', team: 'team-owner', sessionId: 'session-missing', processKey: process.pid + ':live', journal: undefined, expected: 'unknown' },
    { name: 'unreadable-journal', team: 'team-owner', sessionId: 'session-unreadable', processKey: process.pid + ':live', journal: 'DIRECTORY', expected: 'unknown' },
    { name: 'unknown-pid', team: 'team-owner', sessionId: 'session-unknownpid', processKey: 'not-a-pid', journal: '{"type":"session_start"}\n', expected: 'unknown' },
    { name: 'missing-pid', team: 'team-owner', sessionId: 'session-nopid', processKey: undefined, journal: '{"type":"session_start"}\n', expected: 'unknown' },
    { name: 'identity-team-mismatch', team: 'team-different', sessionId: 'session-mismatch', processKey: process.pid + ':live', journal: '{"type":"session_end"}\n', expected: 'unknown' },
    { name: 'identity-session-mismatch', team: 'team-owner', sessionId: 'session-mismatch', processKey: process.pid + ':live', journal: '{"type":"session_end"}\n', expected: 'unknown' },
    { name: 'missing-context', noContext: true, team: 'team-owner', sessionId: 'session-missing', processKey: process.pid + ':live', journal: '{"type":"session_start"}\n', expected: 'unknown' },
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
    target: fx.target, resolverSource: RESOLVER, projectDir: fx.realProject,
    expectedProjectRoot: fx.realProject, stateRoot: fx.stateRoot, homeDir: path.join(fx.realProject, 'unused-home'),
    ...overrides,
  };
}

test('target_refuses_user_global_and_symlink accepts only the canonical project document', (t) => {
  const root = scratch(t);
  const valid = projectTarget(root, 'valid');
  const before = fs.readFileSync(valid.docPath);
  const ok = ensureSafeTarget(safeInputs(valid, { expectedBaselinePath: path.join(valid.stateRoot, 'pact-sessions', 'slug', 'claude-md-baseline.json') }));
  assert.equal(ok.ok, true, JSON.stringify(ok));
  assert.equal(ok.safe, true);
  assert.equal(ok.path, valid.target.path);
  assert.equal(ok.realpath, valid.target.realpath);
  assert.equal(ok.canonicalProjectRoot, valid.realProject);
  assert.deepEqual(fs.readFileSync(valid.docPath), before, 'validation must not write');
  // Root-level CLAUDE.md is canonical too.
  const rootDocPath = path.join(valid.realProject, 'CLAUDE.md');
  fs.writeFileSync(rootDocPath, '# Root doc\n');
  const rootDoc = ensureSafeTarget(safeInputs(valid, { target: { ...valid.target, path: rootDocPath, realpath: rootDocPath } }));
  assert.equal(rootDoc.ok, true, JSON.stringify(rootDoc));
  // Fresh project with absent .claude dir and absent target is the upstream canonical absent path.
  const fresh = projectTarget(root, 'fresh', { createDoc: false, createClaudeDir: false });
  const freshOk = ensureSafeTarget(safeInputs(fresh));
  assert.equal(freshOk.ok, true, JSON.stringify(freshOk));
  assert.equal(freshOk.existed, false);
  assert.equal(fs.existsSync(path.join(fresh.realProject, '.claude')), false, 'validation must not create directories');
  // Both user-global documents are refused even when the resolver claims them as project root.
  const home = path.join(root, 'home');
  fs.mkdirSync(path.join(home, '.claude'), { recursive: true });
  const realHome = fs.realpathSync(home);
  for (const p of [path.join(realHome, 'CLAUDE.md'), path.join(realHome, '.claude', 'CLAUDE.md')]) {
    fs.writeFileSync(p, 'private global instructions\n');
    const global = ensureSafeTarget({
      target: { path: p, base: realHome, realpath: p, exists: true, canonicalProjectRoot: realHome },
      resolverSource: RESOLVER, projectDir: realHome, expectedProjectRoot: realHome,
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
  assert.equal(stored.targetPath, path.resolve(targetPath));
  // Same-process contender times out while the holder is alive; it never steals.
  const blocked = acquireOwnershipLock({ stateRoot, targetPath, timeoutMs: 140, pollMs: 20 });
  assert.equal(blocked.ok, false);
  assert.equal(blocked.code, 'LOCK_TIMEOUT');
  assert.equal(blocked.reason, 'held_by_live_owner');
  assert.ok(blocked.attempts >= 2);
  assert.equal(JSON.parse(fs.readFileSync(holder.lockPath, 'utf8')).token, holder.token);
  // A real second process blocks until the holding process releases, then acquires.
  const childCode = [
    "import { acquireOwnershipLock } from " + JSON.stringify(pathToFileURL(guardPath).href) + ";",
    "process.stdout.write('GO\\n');",
    "const started = Date.now();",
    "const result = acquireOwnershipLock({ stateRoot: process.env.G_STATE, targetPath: process.env.G_TARGET, timeoutMs: 5000, pollMs: 20 });",
    "const elapsed = Date.now() - started;",
    "const released = result.ok ? result.release() : null;",
    "process.stdout.write('RESULT:' + JSON.stringify({ ok: result.ok, code: result.code || null, attempts: result.attempts, elapsed, released: released && released.released, lockPath: result.lockPath || null }) + '\\n');",
  ].join('\n');
  const child = spawn(process.execPath, ['--input-type=module', '-e', childCode], {
    env: { ...process.env, G_STATE: stateRoot, G_TARGET: targetPath }, stdio: ['ignore', 'pipe', 'pipe'],
  });
  let out = '';
  let err = '';
  let scheduled = false;
  let releaseResult = null;
  child.stderr.on('data', (chunk) => { err += String(chunk); });
  child.stdout.on('data', (chunk) => {
    out += String(chunk);
    if (!scheduled && out.includes('GO')) {
      scheduled = true;
      setTimeout(() => { releaseResult = holder.release(); }, 300);
    }
  });
  const closeCode = await new Promise((resolve, reject) => {
    child.on('error', reject);
    child.on('close', resolve);
  });
  assert.equal(closeCode, 0, err);
  assert.equal(err, '');
  assert.equal(releaseResult.released, true, JSON.stringify(releaseResult));
  assert.equal(fs.existsSync(holder.lockPath), false, 'released lock removed');
  const resultLine = out.split('\n').find((line) => line.startsWith('RESULT:'));
  assert.ok(resultLine, out);
  const childResult = JSON.parse(resultLine.slice('RESULT:'.length));
  assert.equal(childResult.ok, true, JSON.stringify(childResult));
  assert.ok(childResult.attempts >= 2, 'second process observed the held lock and waited');
  assert.ok(childResult.elapsed >= 180, 'second process waited for the holder release, elapsed=' + childResult.elapsed);
  assert.equal(childResult.released, true);
  assert.equal(fs.existsSync(holder.lockPath), false);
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
  const lockFile = path.join(symlinkLockDir, crypto.createHash('sha256').update(path.resolve(targetPath), 'utf8').digest('hex') + '.lock');
  const victim = path.join(root, 'lock-victim.txt');
  fs.writeFileSync(victim, 'lock victim\n', { mode: 0o644 });
  fs.symlinkSync(victim, lockFile);
  const refused = acquireOwnershipLock({ stateRoot: symlinkState, targetPath, timeoutMs: 300, pollMs: 20 });
  assert.equal(refused.ok, false);
  assert.equal(refused.code, 'LOCK_UNSAFE');
  assert.equal(fs.lstatSync(lockFile).isSymbolicLink(), true);
  assert.equal(fs.readFileSync(victim, 'utf8'), 'lock victim\n');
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
  const canonicalTarget = path.resolve(targetPath);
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
  const waited = acquireOwnershipLock({ stateRoot: liveState, targetPath, timeoutMs: 130, pollMs: 20 });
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

test('merge_preserves_latest_host_bytes_and_A_exact: narrow byte-exact block replacement', () => {
  const hostPrefix = '# Host Title\n\nHost added a line after session started \u2014 keep it.\n\n';
  const oldBlock = makeBlock({ team: 'team-B-old', sessionId: 'session-B', sessionDir: '/state/B', pluginRoot: '/plugin-B', started: '2026-01-01 00:00:00 UTC' });
  const hostSuffix = '\n\n## Host Tail\nHost added this too.\r\n' + PINNED_START_MARKER + '\n## Pinned Context\n- pin one\n' + PINNED_END_MARKER + '\n';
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
  // The pinned baseline writer preserves the configured stateRoot spelling.
  const expectedBaseline = path.join(
    stateRoot, 'pact-sessions', path.basename(realProject), 'claude-md-baseline.json',
  );
  assert.equal(rpc.baselinePath, expectedBaseline);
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
