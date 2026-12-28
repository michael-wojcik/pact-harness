/**
 * G-58 forge readiness consumer — bridge witnesses (W1, W2, W5, W6 bridge side).
 *
 * The record is a doctor-visible availability signal, never authority. These
 * tests drive the real module with a fake ctx/forge and a fixture git store:
 * no network, no host app, no real forge service.
 */

import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';

import { buildForgeReadinessRecord } from '../lib/forge_readiness.js';
import { normalizeConfig } from '../index.js';
import {
  MESSAGE_BOUND,
  NOT_APPLICABLE_DELAY_MS,
  PROBE_TIMEOUT_MS,
  parseRemoteUrl,
  probeAndRecordForgeReadiness,
  probeReadiness,
  recordForgeReadinessWhenReady,
  repositoryFromCwd,
  resolveStateRoot,
  sanitizeMessage,
  writeForgeReadinessRecord,
} from '../lib/forge_readiness.js';

const REPO_ROOT = path.resolve(import.meta.dirname, '..', '..', '..');
const SRC = path.join(REPO_ROOT, 'python', 'src');

function scratch(prefix) {
  return fs.mkdtempSync(path.join(os.tmpdir(), prefix));
}

function gitRoot({ config, name = 'repo' } = {}) {
  const root = path.join(scratch('forge-git-'), name);
  fs.mkdirSync(root, { recursive: true });
  fs.mkdirSync(path.join(root, '.git'), { recursive: true });
  fs.writeFileSync(
    path.join(root, '.git', 'config'),
    config ?? '[remote "origin"]\n\turl = git@github.com:michael-wojcik/pact-harness.git\n',
  );
  return root;
}

function fakeForge({
  state = 'ready',
  message = null,
  pluginVersion = '1.2.3',
  repository = { forge: 'github', host: 'github.com', owner: 'michael-wojcik', name: 'pact-harness' },
  throwError = null,
} = {}) {
  const calls = [];
  const remoteCalls = [];
  return {
    calls,
    remoteCalls,
    pluginVersion,
    repositoryFromRemote(url) {
      remoteCalls.push(url);
      return repository;
    },
    async readiness(repo, signal) {
      calls.push({ repository: repo, signal });
      if (throwError) throw throwError;
      return { state, message };
    },
  };
}

function ctxFor(forge) {
  return {
    get(name) {
      return name === 'forge' ? forge : undefined;
    },
  };
}

async function waitForFile(file, timeoutMs = 3000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (fs.existsSync(file)) return;
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
  throw new Error('the record was never written: ' + file);
}

function recordPath(stateRoot) {
  return path.join(stateRoot, 'pact-harness', 'forge-readiness.json');
}

test('W1: the bridge probes ctx.forge.readiness once and writes the record', async (t) => {
  const stateRoot = scratch('forge-w1-state-');
  const cwd = gitRoot({ name: 'w1' });
  t.after(() => {
    fs.rmSync(stateRoot, { recursive: true, force: true });
    fs.rmSync(path.dirname(cwd), { recursive: true, force: true });
  });

  const forge = fakeForge({ message: 'authenticated' });
  recordForgeReadinessWhenReady({
    ctx: ctxFor(forge),
    settings: { stateRoot },
    cwd,
    sessionId: 'sess-w1',
    env: {},
    delayMs: 0,
  });
  await waitForFile(recordPath(stateRoot));
  const record = JSON.parse(fs.readFileSync(recordPath(stateRoot), 'utf8'));

  assert.equal(record.schemaVersion, 1);
  assert.equal(record.kind, 'forge-readiness');
  assert.equal(record.source, 'dsh-bridge');
  assert.equal(record.status, 'ready');
  assert.equal(record.service.mounted, true);
  assert.equal(record.service.pluginVersion, '1.2.3');
  assert.deepEqual(record.repository, {
    forge: 'github',
    host: 'github.com',
    owner: 'michael-wojcik',
    name: 'pact-harness',
  });
  assert.equal(record.repositorySource, 'git-config');
  assert.match(record.checkedAt, /^\d{4}-\d{2}-\d{2}T/);
  assert.equal(record.message, 'authenticated');
  assert.deepEqual(record.session, { id: 'sess-w1', cwd });
  assert.deepEqual(forge.remoteCalls, ['git@github.com:michael-wojcik/pact-harness.git']);

  assert.equal(forge.calls.length, 1, 'one readiness call per activation');
  assert.ok(forge.calls[0].signal instanceof AbortSignal);
  assert.deepEqual(forge.calls[0].repository, record.repository);
});

test('W1b: an absent forge service records not-applicable and never throws', async (t) => {
  const stateRoot = scratch('forge-w1b-state-');
  const cwd = gitRoot({ name: 'w1b' });
  t.after(() => {
    fs.rmSync(stateRoot, { recursive: true, force: true });
    fs.rmSync(path.dirname(cwd), { recursive: true, force: true });
  });

  recordForgeReadinessWhenReady({
    ctx: { get: () => undefined },
    settings: { stateRoot },
    cwd,
    env: {},
    delayMs: 0,
  });
  await waitForFile(recordPath(stateRoot));
  const record = JSON.parse(fs.readFileSync(recordPath(stateRoot), 'utf8'));
  assert.equal(record.status, 'not-applicable');
  assert.equal(record.detail, 'forge-service-absent');
  assert.equal(record.service.mounted, false);
});

test('W2: repository identity is fs-only, worktree-aware, origin-first', (t) => {
  const base = scratch('forge-w2-');
  t.after(() => fs.rmSync(base, { recursive: true, force: true }));

  const simple = path.join(base, 'simple');
  fs.mkdirSync(path.join(simple, '.git'), { recursive: true });
  fs.writeFileSync(
    path.join(simple, '.git', 'config'),
    '[remote "origin"]\n\turl = git@github.com:o/n.git\n',
  );
  assert.deepEqual(repositoryFromCwd(simple, { env: {} }), {
    remoteUrl: 'git@github.com:o/n.git',
    repositorySource: 'git-config',
  });

  // Fallback to the first remote when origin is absent.
  const first = path.join(base, 'first');
  fs.mkdirSync(path.join(first, '.git'), { recursive: true });
  fs.writeFileSync(
    path.join(first, '.git', 'config'),
    '[remote "upstream"]\n\turl = https://github.com/u/r.git\n',
  );
  assert.equal(repositoryFromCwd(first, { env: {} }).remoteUrl, 'https://github.com/u/r.git');

  // Worktree: .git file -> gitdir -> commondir -> main config.
  const main = path.join(base, 'main');
  fs.mkdirSync(path.join(main, '.git', 'worktrees', 'wt'), { recursive: true });
  fs.writeFileSync(
    path.join(main, '.git', 'config'),
    '[remote "origin"]\n\turl = git@github.com:w/t.git\n',
  );
  fs.writeFileSync(path.join(main, '.git', 'worktrees', 'wt', 'commondir'), '../..\n');
  const worktree = path.join(base, 'wt');
  fs.mkdirSync(worktree, { recursive: true });
  fs.writeFileSync(
    path.join(worktree, '.git'),
    'gitdir: ' + path.join('..', 'main', '.git', 'worktrees', 'wt') + '\n',
  );
  assert.equal(repositoryFromCwd(worktree, { env: {} }).remoteUrl, 'git@github.com:w/t.git');

  // No remote, submodule pointer and GIT_DIR override all degrade to null.
  const empty = path.join(base, 'empty');
  fs.mkdirSync(path.join(empty, '.git'), { recursive: true });
  fs.writeFileSync(path.join(empty, '.git', 'config'), '[core]\n\trepositoryformatversion = 0\n');
  assert.equal(repositoryFromCwd(empty, { env: {} }), null);

  // A bare repository is not the outer checkout's repo: do not walk past it.
  const outer = gitRoot({ name: 'outer' });
  const bare = path.join(outer, 'bare');
  fs.mkdirSync(path.join(bare, 'objects'), { recursive: true });
  fs.writeFileSync(path.join(bare, 'config'), '[core]\n\tbare = true\n');
  fs.writeFileSync(path.join(bare, 'HEAD'), 'ref: refs/heads/main\n');
  assert.equal(repositoryFromCwd(bare, { env: {} }), null);

  // A legitimate worktree whose PATH contains a "modules" directory must still
  // resolve; only the exact <parent>/.git/modules shape is a submodule.
  const modulesMain = path.join(base, 'modules', 'repo');
  fs.mkdirSync(path.join(modulesMain, '.git', 'worktrees', 'wt'), { recursive: true });
  fs.writeFileSync(
    path.join(modulesMain, '.git', 'config'),
    '[remote "origin"]\n\turl = git@github.com:m/r.git\n',
  );
  fs.writeFileSync(path.join(modulesMain, '.git', 'worktrees', 'wt', 'commondir'), '../..\n');
  const modulesWt = path.join(base, 'modules', 'wt');
  fs.mkdirSync(modulesWt, { recursive: true });
  fs.writeFileSync(
    path.join(modulesWt, '.git'),
    'gitdir: ' + path.join('..', 'repo', '.git', 'worktrees', 'wt') + '\n',
  );
  assert.equal(repositoryFromCwd(modulesWt, { env: {} }).remoteUrl, 'git@github.com:m/r.git');

  // Realistic submodule: its gitdir has a valid config with a remote, so this
  // negative control only holds if the .git/modules shape is detected.
  const parent = path.join(base, 'parent');
  fs.mkdirSync(path.join(parent, '.git', 'modules', 'sub'), { recursive: true });
  fs.writeFileSync(
    path.join(parent, '.git', 'modules', 'sub', 'config'),
    '[remote "origin"]\n\turl = git@github.com:s/sub.git\n',
  );
  const submodule = path.join(parent, 'sub');
  fs.mkdirSync(submodule, { recursive: true });
  fs.writeFileSync(path.join(submodule, '.git'), 'gitdir: ../.git/modules/sub\n');
  assert.equal(repositoryFromCwd(submodule, { env: {} }), null);
  assert.equal(repositoryFromCwd(simple, { env: { GIT_DIR: '/elsewhere' } }), null);
});

test('W2c: case-variant Git config matches the git remote get-url oracle', (t) => {
  const base = scratch('forge-w2c-');
  t.after(() => fs.rmSync(base, { recursive: true, force: true }));
  const gitEnv = { ...process.env, GIT_CONFIG_GLOBAL: '/dev/null', GIT_CONFIG_NOSYSTEM: '1' };
  delete gitEnv.GIT_DIR;
  delete gitEnv.GIT_WORK_TREE;
  const makeRepo = (name, config) => {
    const root = path.join(base, name);
    fs.mkdirSync(root, { recursive: true });
    execFileSync('git', ['init', '-q', root], { env: gitEnv, stdio: 'ignore' });
    fs.writeFileSync(path.join(root, '.git', 'config'), config);
    return root;
  };
  const oracle = (root, remote) =>
    execFileSync('git', ['-C', root, 'remote', 'get-url', remote], {
      env: gitEnv,
      encoding: 'utf8',
    }).trim();

  const upper = 'https://github.com/michael-wojcik/pact-harness.git';
  const mixed = makeRepo(
    'mixed',
    '[Core]\n\trepositoryformatversion = 0\n[Remote "origin"]\n\tURL = ' + upper + '\n',
  );
  assert.equal(oracle(mixed, 'origin'), upper);
  assert.deepEqual(repositoryFromCwd(mixed, { env: {} }), {
    remoteUrl: upper,
    repositorySource: 'git-config',
  });

  const lower = makeRepo('lower', '[remote "origin"]\n\turl = ' + upper + '\n');
  assert.equal(oracle(lower, 'origin'), upper);
  assert.equal(repositoryFromCwd(lower, { env: {} }).remoteUrl, upper);

  // A non-origin remote still falls back to its URL, whatever case its header
  // and key use, and is never reported as origin by Git.
  const upstream = 'https://github.com/u/r.git';
  const other = makeRepo('upstream', '[REMOTE "upstream"]\n\tUrl = ' + upstream + '\n');
  assert.equal(oracle(other, 'upstream'), upstream);
  assert.throws(() => oracle(other, 'origin'));
  assert.equal(repositoryFromCwd(other, { env: {} }).remoteUrl, upstream);

  // Section and key names fold case; the subsection remote name does not.
  const lowerOrigin = 'https://github.com/o/lower.git';
  const subsections = makeRepo(
    'subsections',
    '[remote "aaa"]\n\turl = https://github.com/a/a.git\n' +
      '[REMOTE "Origin"]\n\tURL = https://github.com/o/capital.git\n' +
      '[Remote "origin"]\n\tUrl = ' + lowerOrigin + '\n',
  );
  assert.equal(oracle(subsections, 'origin'), lowerOrigin);
  assert.equal(repositoryFromCwd(subsections, { env: {} }).remoteUrl, lowerOrigin);

  // A remote literally named Origin is distinct: Git resolves it under that
  // name, not as origin, while the first-remote fallback keeps it.
  const capital = 'https://github.com/o/Origin.git';
  const capitalOnly = makeRepo('capital', '[REMOTE "Origin"]\n\tuRl = "' + capital + '"\n');
  assert.equal(oracle(capitalOnly, 'Origin'), capital);
  assert.throws(() => oracle(capitalOnly, 'origin'));
  assert.equal(repositoryFromCwd(capitalOnly, { env: {} }).remoteUrl, capital);
});

test('W2b: the identity path imports no process API and spawns nothing', () => {
  const modulePath = path.join(import.meta.dirname, '..', 'lib', 'forge_readiness.js');
  const source = fs.readFileSync(modulePath, 'utf8');
  const imports = [...source.matchAll(/from '([^']+)'/g)].map((match) => match[1]);
  // The writer reuses the hardened confined state-path primitives; that is
  // the only local dependency and it is itself fs/path/crypto only.
  assert.deepEqual(imports.sort(), ['./state_paths.js', 'node:fs', 'node:os', 'node:path']);
  assert.equal(source.includes('child_process'), false);
  assert.equal(parseRemoteUrl('[remote "origin"]\nurl = x\n'), 'x');

  // Behavioural no-spawn: a preload patches every child_process entry point,
  // then imports the resolver and runs it; any spawn attempt bumps the counter
  // (and throws) instead of being visible only in the import list.
  const root = scratch('forge-nospawn-');
  const spyFile = path.join(root, 'spawn-count');
  const spyPath = path.join(root, 'spy.cjs');
  const childPath = path.join(root, 'child.cjs');
  fs.writeFileSync(
    spyPath,
    [
      "const cp = require('node:child_process');",
      "const fs = require('node:fs');",
      'const state = { spawned: 0 };',
      "for (const key of ['spawn','exec','execFile','execSync','execFileSync','spawnSync','fork']) {",
      "  if (typeof cp[key] === 'function') cp[key] = () => { state.spawned += 1; throw new Error('spawn attempt'); };",
      '}',
      "process.on('exit', () => { try { fs.writeFileSync(process.env.SPY_FILE, String(state.spawned)); } catch {} });",
    ].join('\n'),
  );
  fs.writeFileSync(
    childPath,
    [
      "const { pathToFileURL } = require('node:url');",
      '(async () => {',
      '  const { repositoryFromCwd } = await import(pathToFileURL(process.env.FORGE_MODULE).href);',
      '  const result = repositoryFromCwd(process.env.FORGE_CWD, { env: {} });',
      '  process.exit(result ? 0 : 3);',
      '})();',
    ].join('\n'),
  );
  try {
    const fixture = gitRoot({ name: 'nospawn' });
    execFileSync(process.execPath, ['--require', spyPath, childPath], {
      env: {
        ...process.env,
        SPY_FILE: spyFile,
        FORGE_MODULE: modulePath,
        FORGE_CWD: fixture,
      },
      stdio: 'ignore',
    });
    assert.equal(fs.readFileSync(spyFile, 'utf8'), '0', 'the resolver spawned a process');
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('W5: record hygiene, token redaction, 0600 and atomic write', async (t) => {
  const stateRoot = scratch('forge-w5-state-');
  const cwd = gitRoot({ name: 'w5' });
  t.after(() => {
    fs.rmSync(stateRoot, { recursive: true, force: true });
    fs.rmSync(path.dirname(cwd), { recursive: true, force: true });
  });

  const hostile =
    '\u001b[31mred\u001b[0m\u001b]0;title\u0007 ' +
    'ghp_' + 'A'.repeat(30) + ' ' + 'x'.repeat(400);
  const forge = fakeForge({
    state: 'unauthenticated',
    message: hostile,
    repository: {
      forge: 'github',
      host: 'github.com',
      owner: '\u001b[31mowner\u0007',
      name: 'pact-harness',
    },
  });
  await probeAndRecordForgeReadiness({ stateRoot, forge, cwd, env: {} });

  const file = recordPath(stateRoot);
  const record = JSON.parse(fs.readFileSync(file, 'utf8'));
  assert.equal(record.status, 'unauthenticated');
  assert.equal(record.message.includes('\u001b'), false);
  assert.equal(record.message.includes('\u0007'), false);
  assert.ok(record.message.length <= MESSAGE_BOUND, 'the TOTAL bound includes the suffix');
  assert.ok(record.message.includes('[redacted]'));
  assert.equal(/gh[pousr]_[A-Za-z0-9]{20,}/.test(record.message), false);
  assert.equal(JSON.stringify(record).includes('ghp_'), false);
  assert.equal(record.repository.owner, 'owner');
  assert.equal(JSON.stringify(record).includes('\u001b'), false);
  assert.equal(JSON.stringify(record).includes('\u0007'), false);
  assert.equal(fs.statSync(file).mode & 0o777, 0o600);
  assert.deepEqual(fs.readdirSync(path.dirname(file)).filter((n) => n.includes('.tmp')), []);

  // A second write replaces the record atomically and leaves no temp file.
  await probeAndRecordForgeReadiness({
    stateRoot,
    forge: fakeForge({ state: 'ready', message: 'ok' }),
    cwd,
    env: {},
  });
  const again = JSON.parse(fs.readFileSync(file, 'utf8'));
  assert.equal(again.status, 'ready');
  assert.deepEqual(fs.readdirSync(path.dirname(file)).filter((n) => n.includes('.tmp')), []);

  // N1: a temp left by a crashed writer is cleaned when it is old, and a fresh
  // write still leaves only the record.
  const staleTemp = path.join(path.dirname(file), '.forge-readiness.crashed.tmp');
  fs.writeFileSync(staleTemp, '{}');
  const ancient = new Date(Date.now() - 2 * 60 * 60 * 1000);
  fs.utimesSync(staleTemp, ancient, ancient);
  await probeAndRecordForgeReadiness({
    stateRoot,
    forge: fakeForge({ state: 'ready', message: 'ok' }),
    cwd,
    env: {},
  });
  assert.equal(fs.existsSync(staleTemp), false, 'a stale temp must be cleaned');
  assert.deepEqual(fs.readdirSync(path.dirname(file)).filter((n) => n.includes('.tmp')), []);

  // B2: the bound slices by code point; a split surrogate pair would write a
  // lone surrogate the Python doctor cannot print.
  const emoji = String.fromCodePoint(0x1f600);
  const boundedEmoji = sanitizeMessage('a'.repeat(10) + emoji + 'tail', 11);
  assert.equal(boundedEmoji, 'a'.repeat(10) + emoji);
  assert.equal(
    Array.from(boundedEmoji).every((char) => {
      const code = char.codePointAt(0);
      return code < 0xd800 || code > 0xdfff;
    }),
    true,
  );

  // R101-SEC-S2: sanitizeMessage strips bidi controls (\u061c, \u200e, \u200f,
  // \u202a-\u202e, \u2066-\u2069) and zero-width chars (\u200b, \u2060, \ufeff)
  // and replaces lone UTF-16 surrogates with U+FFFD while preserving valid
  // surrogate pairs and surrogate-pair-safe truncation.
  const bidiAndZeroWidth =
    '\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u200b\u2060\ufeff';
  assert.equal(sanitizeMessage('pre' + bidiAndZeroWidth + 'post'), 'prepost');
  assert.equal(sanitizeMessage('a \u200e b'), 'a b');
  assert.equal(sanitizeMessage(bidiAndZeroWidth), null);
  assert.equal(sanitizeMessage('ghp_\u200b' + 'A'.repeat(30)), '[redacted]');
  assert.equal(sanitizeMessage('a\uD83Db'), 'a\ufffdb');
  assert.equal(sanitizeMessage('a\uDE00b'), 'a\ufffdb');
  assert.equal(sanitizeMessage('\uDE00\uD83D'), '\ufffd\ufffd');
  assert.equal(sanitizeMessage('a\uD83D\uDE00b'), 'a' + emoji + 'b');
  assert.equal(sanitizeMessage('\uD83D\uD83D\uDE00\uDE00'), '\ufffd' + emoji + '\ufffd');
  assert.equal(
    sanitizeMessage('a'.repeat(8) + bidiAndZeroWidth + '\uD83D' + emoji + 'tail', 10),
    'a'.repeat(8) + '\ufffd' + emoji,
  );

  // Every display sink is untrusted text at the write, not just message.
  const hostileRecord = buildForgeReadinessRecord({
    service: { pluginVersion: 'ver\u001b]0;x\u0007\u202esion' },
    repository: { forge: 'github', host: 'h', owner: '\u001b[31mown\u200ber\u0007', name: 'n\uD83D' },
    repositorySource: 'git-config',
    status: 'unknown',
    message: 'm\u2066\uD83D\uDE00\uDE00\u2069',
    detail: 'before\u001b]0;x\u0007\ufeffafter',
  });
  assert.equal(hostileRecord.repository.owner, 'owner');
  assert.equal(hostileRecord.repository.name, 'n\ufffd');
  assert.equal(hostileRecord.message, 'm' + emoji + '\ufffd');
  assert.equal(hostileRecord.detail, 'beforeafter');
  assert.equal(hostileRecord.service.pluginVersion, 'version');
  assert.equal(JSON.stringify(hostileRecord).includes('\u001b'), false);
  assert.equal(JSON.stringify(hostileRecord).includes('\u202e'), false);
  assert.equal(JSON.stringify(hostileRecord).includes('\u200b'), false);
  assert.equal(JSON.stringify(hostileRecord).includes('\ufeff'), false);
});

test('R16: a planted predictable temp symlink is ignored; the record is a real regular file', (t) => {
  const stateRoot = scratch('forge-r16-state-');
  t.after(() => fs.rmSync(stateRoot, { recursive: true, force: true }));
  const directory = path.join(stateRoot, 'pact-harness');
  fs.mkdirSync(directory, { recursive: true, mode: 0o755 });
  fs.chmodSync(directory, 0o755);
  const victim = path.join(stateRoot, 'victim.txt');
  fs.writeFileSync(victim, 'VICTIM BYTES');
  fs.chmodSync(victim, 0o644);
  // The old writer's exact predictable path under a fixed clock: an attacker
  // who guesses pid + time plants this symlink, and a deterministic Date.now
  // makes the regression fail on that old implementation every run.
  const fixedNow = 1760000000000;
  const planted = path.join(directory, '.forge-readiness.' + process.pid + '.' + fixedNow + '.tmp');
  fs.symlinkSync(victim, planted);
  const record = buildForgeReadinessRecord({
    status: 'ready',
    message: 'ok',
    now: () => new Date(fixedNow),
  });
  const realDateNow = Date.now;
  let returned;
  try {
    Date.now = () => fixedNow;
    returned = writeForgeReadinessRecord(stateRoot, record);
  } finally {
    Date.now = realDateNow;
  }
  assert.equal(returned, recordPath(stateRoot), 'the legacy public path shape is preserved');
  assert.equal(fs.statSync(directory).mode & 0o777, 0o700, 'a same-uid permissive directory is repaired to 0700');
  assert.equal(fs.readFileSync(victim, 'utf8'), 'VICTIM BYTES');
  assert.equal(fs.statSync(victim).mode & 0o777, 0o644, 'the symlink target bytes and mode are untouched');
  assert.equal(fs.lstatSync(planted).isSymbolicLink(), true, 'the planted link belongs to the attacker and stays put');
  const published = fs.lstatSync(returned);
  assert.equal(published.isFile(), true, 'the published record is a real regular file');
  assert.equal(fs.lstatSync(path.join(directory, 'forge-readiness.json')).isSymbolicLink(), false);
  assert.equal(published.mode & 0o777, 0o600);
  assert.deepEqual(JSON.parse(fs.readFileSync(returned, 'utf8')), record);
  assert.deepEqual(fs.readdirSync(directory).filter((name) => name.startsWith('forge-readiness.json.tmp-')), []);
});

test('R16: stale cleanup removes only old regular owned temps and never follows symlinks', (t) => {
  const stateRoot = scratch('forge-r16-stale-');
  t.after(() => fs.rmSync(stateRoot, { recursive: true, force: true }));
  const directory = path.join(stateRoot, 'pact-harness');
  fs.mkdirSync(directory, { recursive: true, mode: 0o700 });
  fs.chmodSync(directory, 0o700);
  const victim = path.join(stateRoot, 'victim-stale.txt');
  fs.writeFileSync(victim, 'KEEP ME');
  fs.chmodSync(victim, 0o644);
  const ancient = new Date(Date.now() - 2 * 60 * 60 * 1000);
  const staleNew = path.join(directory, 'forge-readiness.json.tmp-424242-9-deadbeef');
  const staleLegacy = path.join(directory, '.forge-readiness.crashed.tmp');
  const freshNew = path.join(directory, 'forge-readiness.json.tmp-424242-10-feedface');
  const freshLegacy = path.join(directory, '.forge-readiness.424242.fresh.tmp');
  const staleLink = path.join(directory, 'forge-readiness.json.tmp-424242-11-0badc0de');
  const staleLegacyLink = path.join(directory, '.forge-readiness.link.tmp');
  for (const old of [staleNew, staleLegacy]) {
    fs.writeFileSync(old, '{}');
    fs.utimesSync(old, ancient, ancient);
  }
  for (const fresh of [freshNew, freshLegacy]) fs.writeFileSync(fresh, '{}');
  for (const link of [staleLink, staleLegacyLink]) {
    fs.symlinkSync(victim, link);
    fs.lutimesSync(link, ancient, ancient);
  }
  const record = buildForgeReadinessRecord({ status: 'ready', message: 'after cleanup' });
  writeForgeReadinessRecord(stateRoot, record);
  assert.equal(fs.existsSync(staleNew), false, 'an old regular temp from the new writer is cleaned');
  assert.equal(fs.existsSync(staleLegacy), false, 'an old regular legacy temp is still cleaned');
  assert.equal(fs.existsSync(freshNew), true, 'another active writer fresh temp is never deleted');
  assert.equal(fs.existsSync(freshLegacy), true, 'a fresh legacy-shaped temp is never deleted');
  for (const link of [staleLink, staleLegacyLink]) {
    assert.equal(fs.lstatSync(link).isSymbolicLink(), true, 'even an old symlink temp is not unlinked or followed');
  }
  assert.equal(fs.readFileSync(victim, 'utf8'), 'KEEP ME');
  assert.equal(fs.statSync(victim).mode & 0o777, 0o644);
  assert.equal(fs.lstatSync(recordPath(stateRoot)).isFile(), true);
  assert.deepEqual(JSON.parse(fs.readFileSync(recordPath(stateRoot), 'utf8')), record);
});

test('R16: unsafe forge destinations fail closed and report typed errors without fabrication', async (t) => {
  const base = scratch('forge-r16-unsafe-');
  const cwd = gitRoot({ name: 'r16-unsafe' });
  t.after(() => {
    fs.rmSync(base, { recursive: true, force: true });
    fs.rmSync(path.dirname(cwd), { recursive: true, force: true });
  });
  const record = buildForgeReadinessRecord({ status: 'ready', message: 'must not publish' });

  // A symlinked pact-harness parent is refused before listing/chmod/opening it.
  const linkRoot = path.join(base, 'parent-link-root');
  fs.mkdirSync(linkRoot, { recursive: true });
  const victimDirectory = path.join(base, 'victim-directory');
  fs.mkdirSync(victimDirectory, { recursive: true });
  fs.chmodSync(victimDirectory, 0o755);
  const victimRecord = path.join(victimDirectory, 'forge-readiness.json');
  fs.writeFileSync(victimRecord, 'VICTIM RECORD');
  fs.chmodSync(victimRecord, 0o644);
  fs.symlinkSync(victimDirectory, path.join(linkRoot, 'pact-harness'));
  assert.throws(
    () => writeForgeReadinessRecord(linkRoot, record),
    (error) => error?.code === 'MIRROR_SYMLINKED_COMPONENT',
  );
  assert.equal(fs.statSync(victimDirectory).mode & 0o777, 0o755);
  assert.equal(fs.readFileSync(victimRecord, 'utf8'), 'VICTIM RECORD');
  assert.equal(fs.statSync(victimRecord).mode & 0o777, 0o644);
  assert.deepEqual(fs.readdirSync(victimDirectory), ['forge-readiness.json']);
  assert.equal(fs.lstatSync(path.join(linkRoot, 'pact-harness')).isSymbolicLink(), true);
  const warnings = [];
  const linkedResult = await recordForgeReadinessWhenReady({
    ctx: ctxFor(fakeForge()),
    settings: { stateRoot: linkRoot },
    cwd,
    sessionId: 'sess-r16-linked',
    env: {},
    delayMs: 0,
    logger: { warn: (message) => warnings.push(String(message)) },
  });
  assert.equal(linkedResult.status, 'error');
  assert.equal(linkedResult.record, undefined, 'no fabricated record on a refused destination');
  assert.ok(warnings.some((line) => line.includes('forge readiness probe failed')));
  assert.equal(fs.readFileSync(victimRecord, 'utf8'), 'VICTIM RECORD');

  // A regular file where the private directory belongs is refused untouched.
  const fileRoot = path.join(base, 'file-parent-root');
  fs.mkdirSync(fileRoot, { recursive: true });
  const fileParent = path.join(fileRoot, 'pact-harness');
  fs.writeFileSync(fileParent, 'NOT A DIRECTORY');
  fs.chmodSync(fileParent, 0o644);
  assert.throws(
    () => writeForgeReadinessRecord(fileRoot, record),
    (error) => error?.code === 'STATE_PATH_UNSAFE',
  );
  assert.equal(fs.readFileSync(fileParent, 'utf8'), 'NOT A DIRECTORY');
  assert.equal(fs.statSync(fileParent).mode & 0o777, 0o644);

  // A symlink planted at the record itself is refused, never followed/chmodded.
  const leafRoot = path.join(base, 'leaf-link-root');
  const leafDirectory = path.join(leafRoot, 'pact-harness');
  fs.mkdirSync(leafDirectory, { recursive: true, mode: 0o700 });
  const leafVictim = path.join(base, 'leaf-victim.txt');
  fs.writeFileSync(leafVictim, 'LEAF VICTIM');
  fs.chmodSync(leafVictim, 0o644);
  fs.symlinkSync(leafVictim, recordPath(leafRoot));
  assert.throws(
    () => writeForgeReadinessRecord(leafRoot, record),
    (error) => error?.code === 'MIRROR_SYMLINKED_COMPONENT',
  );
  assert.equal(fs.readFileSync(leafVictim, 'utf8'), 'LEAF VICTIM');
  assert.equal(fs.statSync(leafVictim).mode & 0o777, 0o644);
  assert.equal(fs.lstatSync(recordPath(leafRoot)).isSymbolicLink(), true);
  assert.deepEqual(fs.readdirSync(leafDirectory), ['forge-readiness.json']);

  // A rename failure after the temp is written removes only the owned temp.
  const dirTargetRoot = path.join(base, 'dir-target-root');
  const dirTarget = path.join(dirTargetRoot, 'pact-harness');
  fs.mkdirSync(path.join(dirTarget, 'forge-readiness.json'), { recursive: true });
  assert.throws(() => writeForgeReadinessRecord(dirTargetRoot, record));
  assert.deepEqual(fs.readdirSync(dirTarget), ['forge-readiness.json'], 'own temp is cleaned after a failed rename');
  assert.equal(fs.lstatSync(path.join(dirTarget, 'forge-readiness.json')).isDirectory(), true);
});

test('R16: the returned legacy path through a state-root alias resolves to the published file', (t) => {
  const base = scratch('forge-r16-alias-');
  t.after(() => fs.rmSync(base, { recursive: true, force: true }));
  const realRoot = path.join(base, 'real-root');
  fs.mkdirSync(realRoot, { recursive: true });
  const alias = path.join(base, 'alias-root');
  fs.symlinkSync(realRoot, alias);
  const record = buildForgeReadinessRecord({ status: 'ready', message: 'aliased' });
  const returned = writeForgeReadinessRecord(alias, record);
  assert.equal(returned, path.join(alias, 'pact-harness', 'forge-readiness.json'));
  assert.equal(fs.lstatSync(returned).isFile(), true);
  assert.equal(fs.realpathSync(returned), fs.realpathSync(path.join(realRoot, 'pact-harness', 'forge-readiness.json')));
  assert.equal(fs.statSync(path.join(realRoot, 'pact-harness')).mode & 0o777, 0o700);
  assert.equal(fs.statSync(returned).mode & 0o777, 0o600);
  assert.deepEqual(JSON.parse(fs.readFileSync(returned, 'utf8')), record);
});

test('the bridge and Python resolve one state root from the same environment', (t) => {
  const home = scratch('forge-home-');
  const custom = scratch('forge-custom-');
  t.after(() => {
    fs.rmSync(home, { recursive: true, force: true });
    fs.rmSync(custom, { recursive: true, force: true });
  });

  const cases = [
    { label: 'absent', env: {} },
    { label: 'empty PACT_HOME is absent', env: { PACT_HOME: '' } },
    { label: 'whitespace-only ASCII PACT_HOME is absent', env: { PACT_HOME: '   ' } },
    { label: 'PACT_HOME set', env: { PACT_HOME: custom } },
    { label: 'PACT_HOME preserves trailing ASCII space', env: { PACT_HOME: custom + ' ' } },
    { label: 'PACT_HOME U+FEFF BOM parity (not Python str.isspace)', env: { PACT_HOME: custom + '\ufeff' } },
    { label: 'bare tilde expands to home', env: { PACT_HOME: '~' } },
    { label: 'tilde expands against home', env: { PACT_HOME: '~/state' } },
    { label: 'tilde PACT_HOME preserves trailing ASCII space', env: { PACT_HOME: '~/state ' } },
    // Match pact_harness.paths._expanded (and POSIX expanduser): strip leading
    // separators after `~/` so `~//x` stays strictly contained inside home.
    { label: 'tilde with an absolute tail', env: { PACT_HOME: '~//x' } },
    { label: 'tilde with trailing slash', env: { PACT_HOME: '~/' } },
    { label: 'tilde with repeated leading slashes', env: { PACT_HOME: '~///x' } },
  ];
  const python = process.env.PACT_DSH_PYTHON || 'python3';
  // F3a: a scrubbed child environment. Ambient PACT_HOME must not skew the
  // comparison; only the case env plus the interpreter path is inherited.
  const baseChildEnv = { PATH: process.env.PATH || '', PYTHONPATH: SRC, HOME: home };
  const previousPactHome = process.env.PACT_HOME;
  process.env.PACT_HOME = '/tmp/ambient-decoy-must-not-be-read';
  const script =
    "import json, sys\n" +
    'from pathlib import Path\n' +
    'from pact_harness.paths import resolve_state_root\n' +
    "print(resolve_state_root(adapter='dsh', env=json.loads(sys.argv[1]), home=Path(sys.argv[2])).path)";
  try {
    for (const item of cases) {
      const expected = execFileSync(python, ['-c', script, JSON.stringify(item.env), home], {
        encoding: 'utf8',
        env: { ...baseChildEnv, ...item.env },
      }).replace(/\r?\n$/, '');
      assert.equal(resolveStateRoot({ env: item.env, home }), expected, item.label);
    }
    // COLD-R98-S2: U+FEFF BOM is not Python str.isspace(); JS and Python agree on home as well.
    const bomHome = home + '\ufeff';
    for (const envCase of [{}, { PACT_HOME: '~' }]) {
      const expectedBom = execFileSync(python, ['-c', script, JSON.stringify(envCase), bomHome], {
        encoding: 'utf8',
        env: { ...baseChildEnv, HOME: bomHome, ...envCase },
      }).replace(/\r?\n$/, '');
      assert.equal(
        resolveStateRoot({ env: envCase, home: bomHome }),
        expectedBom,
        'home U+FEFF BOM parity for env=' + JSON.stringify(envCase),
      );
    }
  } finally {
    if (previousPactHome === undefined) delete process.env.PACT_HOME;
    else process.env.PACT_HOME = previousPactHome;
  }

  // COLD-R94-S2 / COLD-R95-S1 / R95-COD-S2 / R95-SEC-N1 / R95-TST-N2 / COLD-R98-S2 / R97-TST-N3:
  // DSH resolveStateRoot preserves trailing POSIX ASCII spaces verbatim, treats
  // ASCII-space-only PACT_HOME as absent, rejects C0/DEL controls (\x00-\x1f, \x7f),
  // leading/non-ASCII whitespace (matching Python's exact 28-codepoint set, excluding U+FEFF),
  // and ~<user> prefixes in PACT_HOME, and enforces strict home validation lazily via resolveSafeHome.
  assert.equal(resolveStateRoot({ env: { PACT_HOME: custom + ' ' }, home }), custom + ' ');
  assert.equal(resolveStateRoot({ env: { PACT_HOME: '   ' }, home }), path.join(home, '.pact'));
  assert.equal(resolveStateRoot({ env: { PACT_HOME: custom }, home: '' }), custom);
  const badPactHomes = [
    { value: '\u00a0', pattern: /PACT_HOME must not contain non-ASCII-space whitespace/ },
    { value: custom + '\u00a0', pattern: /PACT_HOME must not contain non-ASCII-space whitespace/ },
    { value: custom + '\u2000', pattern: /PACT_HOME must not contain non-ASCII-space whitespace/ },
    { value: ' ' + custom, pattern: /PACT_HOME must not have leading whitespace/ },
    { value: custom + '\x00', pattern: /PACT_HOME must not contain control characters/ },
    { value: custom + '\x07', pattern: /PACT_HOME must not contain control characters/ },
    { value: custom + '\x7f', pattern: /PACT_HOME must not contain control characters/ },
    { value: custom + '\u0085', pattern: /PACT_HOME must not contain control characters/ },
    { value: custom + '\x9b', pattern: /PACT_HOME must not contain control characters/ },
    { value: custom + '\x9d', pattern: /PACT_HOME must not contain control characters/ },
    { value: custom + '\u061c', pattern: /PACT_HOME must not contain control characters/ },
    { value: custom + '\u200e', pattern: /PACT_HOME must not contain control characters/ },
    { value: custom + '\u200f', pattern: /PACT_HOME must not contain control characters/ },
    { value: custom + '\u2028', pattern: /PACT_HOME must not contain control characters/ },
    { value: custom + '\u2029', pattern: /PACT_HOME must not contain control characters/ },
    { value: custom + '\u202e', pattern: /PACT_HOME must not contain control characters/ },
    { value: custom + '\u2066', pattern: /PACT_HOME must not contain control characters/ },
    { value: custom + '\t', pattern: /PACT_HOME must not contain control characters/ },
    { value: custom + '\u001f', pattern: /PACT_HOME must not contain control characters/ },
    { value: custom + '\ud800', pattern: /PACT_HOME must not contain lone UTF-16 surrogates/ },
    { value: custom + '\udcff', pattern: /PACT_HOME must not contain lone UTF-16 surrogates/ },
    { value: custom + '\udfff', pattern: /PACT_HOME must not contain lone UTF-16 surrogates/ },
    { value: '~ ', pattern: /PACT_HOME does not support ~<user> prefixes.*fs-only/ },
    { value: '~nosuchuser_r96_xyz/state', pattern: /PACT_HOME does not support ~<user> prefixes.*fs-only/ },
  ];
  const rejectScript =
    'import json, sys\n' +
    'from pathlib import Path\n' +
    'from pact_harness.paths import resolve_state_root\n' +
    'try:\n' +
    "    resolve_state_root(adapter='dsh', env=json.loads(sys.argv[1]), home=Path(sys.argv[2]))\n" +
    'except (ValueError, RuntimeError):\n' +
    "    print('REJECTED')\n";
  for (const { value: bad, pattern } of badPactHomes) {
    assert.throws(
      () => resolveStateRoot({ env: { PACT_HOME: bad }, home }),
      (err) => {
        assert.ok(err instanceof TypeError);
        assert.match(err.message, pattern);
        return true;
      },
      'resolveStateRoot must reject invalid PACT_HOME: ' + JSON.stringify(bad),
    );
    const pyOutcome = execFileSync(
      python,
      ['-c', rejectScript, JSON.stringify({ PACT_HOME: bad }), home],
      { encoding: 'utf8', env: baseChildEnv },
    ).trim();
    assert.equal(pyOutcome, 'REJECTED', 'Python parity rejection for PACT_HOME=' + JSON.stringify(bad));
  }
  // COLD-R98-S2: documented intentional fs-only divergence — JS rejects ~<user>
  // for BOTH nonexistent users and the current OS user (no getpwnam/subprocesses).
  const currentUser = os.userInfo().username;
  for (const userTilde of ['~nosuchuser_r96_xyz/state', `~${currentUser}/state`]) {
    assert.throws(
      () => resolveStateRoot({ env: { PACT_HOME: userTilde }, home }),
      (err) => {
        assert.ok(err instanceof TypeError);
        assert.match(err.message, /PACT_HOME does not support ~<user> prefixes.*fs-only/);
        return true;
      },
      'resolveStateRoot must reject ~<user> prefix: ' + JSON.stringify(userTilde),
    );
  }
  const badHomes = [
    { value: 123, pattern: /home must be a string/ },
    { value: home + '\x00', pattern: /home must not contain control characters/ },
    { value: home + '\x07', pattern: /home must not contain control characters/ },
    { value: home + '\x7f', pattern: /home must not contain control characters/ },
    { value: home + '\u0085', pattern: /home must not contain control characters/ },
    { value: home + '\x9b', pattern: /home must not contain control characters/ },
    { value: home + '\x9d', pattern: /home must not contain control characters/ },
    { value: home + '\u061c', pattern: /home must not contain control characters/ },
    { value: home + '\u200e', pattern: /home must not contain control characters/ },
    { value: home + '\u200f', pattern: /home must not contain control characters/ },
    { value: home + '\u2028', pattern: /home must not contain control characters/ },
    { value: home + '\u2029', pattern: /home must not contain control characters/ },
    { value: home + '\u202e', pattern: /home must not contain control characters/ },
    { value: home + '\u2066', pattern: /home must not contain control characters/ },
    { value: home + '\u001f', pattern: /home must not contain control characters/ },
    { value: home + '\ud800', pattern: /home must not contain lone UTF-16 surrogates/ },
    { value: home + '\udcff', pattern: /home must not contain lone UTF-16 surrogates/ },
    { value: home + '\udfff', pattern: /home must not contain lone UTF-16 surrogates/ },
    { value: home + '\u00a0', pattern: /home must not contain non-ASCII-space whitespace/ },
    { value: home + '\u2000', pattern: /home must not contain non-ASCII-space whitespace/ },
    { value: '', pattern: /home must not be empty/ },
    { value: '   ', pattern: /home must not be empty/ },
    { value: ' ' + home, pattern: /home must not have leading whitespace/ },
    { value: 'rel/home', pattern: /home must be an absolute path/ },
    { value: '/tmp/a/../b', pattern: /home must not contain "\.\." segments/ },
  ];
  for (const { value: badHome, pattern } of badHomes) {
    for (const envCase of [{}, { PACT_HOME: '~' }, { PACT_HOME: '~/state' }]) {
      assert.throws(
        () => resolveStateRoot({ env: envCase, home: badHome }),
        (err) => {
          assert.ok(err instanceof TypeError);
          assert.match(err.message, pattern);
          return true;
        },
        `resolveStateRoot must reject invalid home=${JSON.stringify(badHome)} for env=${JSON.stringify(envCase)}`,
      );
    }
  }

  // R99-SEC-S3 / COLD-R99-N1: when home is omitted, honor explicit env.HOME (matching Python
  // paths.resolve_state_root(adapter='dsh', env={'HOME': ...})), fail closed on empty/traversal
  // env.HOME, and fall back to os.homedir() only when env omits HOME.
  const customEnvHome = scratch('forge-env-home-');
  t.after(() => fs.rmSync(customEnvHome, { recursive: true, force: true }));
  const envHomeScript =
    'import json, sys\n' +
    'from pact_harness.paths import resolve_state_root\n' +
    "print(resolve_state_root(adapter='dsh', env=json.loads(sys.argv[1])).path)";
  const previousHome = process.env.HOME;
  try {
    for (const ambientHome of ['', '/tmp/ambient-home-decoy']) {
      process.env.HOME = ambientHome;
      const expectedEnvHome = execFileSync(
        python,
        ['-c', envHomeScript, JSON.stringify({ HOME: customEnvHome })],
        { encoding: 'utf8', env: { ...baseChildEnv, HOME: ambientHome } },
      ).replace(/\r?\n$/, '');
      assert.equal(expectedEnvHome, path.join(customEnvHome, '.pact'));
      assert.equal(
        resolveStateRoot({ env: { HOME: customEnvHome } }),
        expectedEnvHome,
        `resolveStateRoot must honor explicit env.HOME under ambient HOME=${JSON.stringify(ambientHome)}`,
      );
      assert.equal(
        resolveStateRoot({ env: { HOME: customEnvHome, PACT_HOME: '~' } }),
        customEnvHome,
      );
      assert.equal(
        resolveStateRoot({ env: { HOME: customEnvHome, PACT_HOME: '~/state' } }),
        path.join(customEnvHome, 'state'),
      );
    }
    assert.throws(
      () => resolveStateRoot({ env: { HOME: '' } }),
      (err) => {
        assert.ok(err instanceof TypeError);
        assert.match(err.message, /home must not be empty/);
        return true;
      },
    );
    assert.throws(
      () => resolveStateRoot({ env: { HOME: '/tmp/a/../b' } }),
      (err) => {
        assert.ok(err instanceof TypeError);
        assert.match(err.message, /home must not contain "\.\." segments/);
        return true;
      },
    );
    for (const ctrlCh of ['\x9b', '\x9d', '\u061c', '\u200e', '\u202e', '\u2066']) {
      assert.throws(
        () => resolveStateRoot({ env: { HOME: `/tmp/home${ctrlCh}` } }),
        (err) => {
          assert.ok(err instanceof TypeError);
          assert.match(err.message, /home must not contain control characters/);
          return true;
        },
        'resolveStateRoot must reject C1/bidi control in env.HOME: ' + JSON.stringify(ctrlCh),
      );
    }
    for (const surCh of ['\ud800', '\udcff', '\udfff']) {
      assert.throws(
        () => resolveStateRoot({ env: { HOME: `/tmp/home${surCh}` } }),
        (err) => {
          assert.ok(err instanceof TypeError);
          assert.match(err.message, /home must not contain lone UTF-16 surrogates/);
          return true;
        },
        'resolveStateRoot must reject unpaired UTF-16 surrogate in env.HOME: ' + JSON.stringify(surCh),
      );
    }
    // R109-COD-S2 / R109-ARCH-S2: valid astral surrogate pairs (e.g. emoji) remain accepted.
    const astralHome = `${customEnvHome}-\u{1f680}`;
    const astralPact = `${custom}-\u{1f680}`;
    assert.equal(resolveStateRoot({ env: { HOME: astralHome } }), path.join(astralHome, '.pact'));
    assert.equal(resolveStateRoot({ env: { PACT_HOME: astralPact }, home: astralHome }), astralPact);
    assert.equal(resolveStateRoot({ configStateRoot: astralPact, env: {}, home: astralHome }), astralPact);
    process.env.HOME = '';
    const savedAmbientPactHome = process.env.PACT_HOME;
    delete process.env.PACT_HOME;
    try {
      assert.throws(
        () => resolveStateRoot(),
        (err) => {
          assert.ok(err instanceof TypeError);
          assert.match(err.message, /home must not be empty/);
          return true;
        },
      );
    } finally {
      if (savedAmbientPactHome === undefined) delete process.env.PACT_HOME;
      else process.env.PACT_HOME = savedAmbientPactHome;
    }
  } finally {
    if (previousHome === undefined) delete process.env.HOME;
    else process.env.HOME = previousHome;
  }
  assert.equal(resolveStateRoot({ env: {} }), path.join(os.homedir(), '.pact'));

  // F4: a null config value is absent, not an error; it falls back to PACT_HOME
  // and then the adapter default (base f01bbb1 behaviour).
  assert.equal(normalizeConfig({ stateRoot: null }, { PACT_HOME: custom }).stateRoot, custom);
  assert.equal(
    normalizeConfig({ stateRoot: null }, {}).stateRoot,
    path.join(os.homedir(), '.pact'),
  );
  assert.throws(() => normalizeConfig({ stateRoot: 123 }, {}), TypeError);

  // A '..' segment folds lexically in JS but the OS resolves symlinks first, so
  // the bridge refuses rather than writing a record the doctor would not read.
  assert.throws(
    () => resolveStateRoot({ env: { PACT_HOME: '~/../x' }, home }),
    /\.\./,
  );
  assert.throws(
    () => normalizeConfig({ stateRoot: '/tmp/a/../b' }, {}),
    /\.\./,
  );

  // F3b: an explicit config.stateRoot has no Python twin. The witness above
  // covers env-derived resolution only; a deployment using the config override
  // must give the doctor the same PACT_HOME, or the doctor reads elsewhere.
});

test('an explicit empty or non-string stateRoot is refused, never falling back to PACT_HOME', (t) => {
  // docs/platforms/dsh.md and the generated DSH notes state the precedence:
  // only an omitted/null stateRoot falls back to PACT_HOME, then ~/.pact. An
  // explicit non-null value must be a non-empty string; an empty string is not
  // silently treated as absent. These assertions drive the real functions.
  const home = scratch('forge-state-root-home-');
  const decoy = scratch('forge-state-root-pact-home-');
  t.after(() => {
    fs.rmSync(home, { recursive: true, force: true });
    fs.rmSync(decoy, { recursive: true, force: true });
  });
  const env = { PACT_HOME: decoy };
  for (const value of ['', '   ', 123, false, {}, []]) {
    assert.throws(
      () => normalizeConfig({ stateRoot: value }, env),
      TypeError,
      'normalizeConfig must refuse an explicit stateRoot of ' + JSON.stringify(value),
    );
    assert.throws(
      () => resolveStateRoot({ configStateRoot: value, env, home }),
      TypeError,
      'resolveStateRoot must refuse an explicit stateRoot of ' + JSON.stringify(value),
    );
  }
  // R99-SEC-N3 / COLD-R100-S1 / R100-SEC-S2 / R101-SEC-S2: explicit configStateRoot
  // rejects C0/DEL/C1 and bidi/line-separator control characters, non-ASCII-space whitespace,
  // leading ASCII whitespace, "..", and ~<user> prefixes while matching Python/PACT_HOME on
  // U+FEFF and fs-only ~/... expansion.
  for (const { value: badConfigRoot, pattern } of [
    { value: '/tmp/a\x07b', pattern: /stateRoot must not contain control characters/ },
    { value: '/tmp/a\x00b', pattern: /stateRoot must not contain control characters/ },
    { value: '/tmp/a\x7fb', pattern: /stateRoot must not contain control characters/ },
    { value: '/tmp/a\x85b', pattern: /stateRoot must not contain control characters/ },
    { value: '/tmp/a\x9bb', pattern: /stateRoot must not contain control characters/ },
    { value: '/tmp/a\x9db', pattern: /stateRoot must not contain control characters/ },
    { value: '/tmp/a\u061cb', pattern: /stateRoot must not contain control characters/ },
    { value: '/tmp/a\u200eb', pattern: /stateRoot must not contain control characters/ },
    { value: '/tmp/a\u200fb', pattern: /stateRoot must not contain control characters/ },
    { value: '/tmp/a\u2028b', pattern: /stateRoot must not contain control characters/ },
    { value: '/tmp/a\u2029b', pattern: /stateRoot must not contain control characters/ },
    { value: '/tmp/a\u202eb', pattern: /stateRoot must not contain control characters/ },
    { value: '/tmp/a\u2066b', pattern: /stateRoot must not contain control characters/ },
    { value: '/tmp/a\ud800b', pattern: /stateRoot must not contain lone UTF-16 surrogates/ },
    { value: '/tmp/a\udcffb', pattern: /stateRoot must not contain lone UTF-16 surrogates/ },
    { value: '/tmp/a\udfffb', pattern: /stateRoot must not contain lone UTF-16 surrogates/ },
    { value: '\t', pattern: /stateRoot must not contain control characters/ },
    { value: '/tmp/a\u00a0b', pattern: /stateRoot must not contain non-ASCII-space whitespace/ },
    { value: '\u00a0', pattern: /stateRoot must not contain non-ASCII-space whitespace/ },
    { value: ' /tmp/foo', pattern: /stateRoot must not have leading whitespace/ },
    { value: '~/../x', pattern: /stateRoot must not contain "\.\." segments/ },
    { value: '~root/sub', pattern: /stateRoot does not support ~<user> prefixes.*fs-only/ },
    { value: `~${os.userInfo().username}/sub`, pattern: /stateRoot does not support ~<user> prefixes.*fs-only/ },
    { value: '~ ', pattern: /stateRoot does not support ~<user> prefixes.*fs-only/ },
  ]) {
    for (const fn of [
      () => resolveStateRoot({ configStateRoot: badConfigRoot }),
      () => resolveStateRoot({ configStateRoot: badConfigRoot, env, home }),
      () => normalizeConfig({ stateRoot: badConfigRoot }, env),
    ]) {
      assert.throws(
        fn,
        (err) => {
          assert.ok(err instanceof TypeError);
          assert.match(err.message, pattern);
          return true;
        },
        'must reject unsafe configStateRoot: ' + JSON.stringify(badConfigRoot),
      );
    }
  }

  // COLD-R100-S1: configStateRoot U+FEFF parity, trailing ASCII space preservation,
  // and fs-only tilde expansion/containment match the Python resolve_state_root oracle.
  const python = process.env.PACT_DSH_PYTHON || 'python3';
  const baseOracleEnv = { PATH: process.env.PATH || '', PYTHONPATH: SRC, HOME: home };
  const oracleScript =
    'import json, sys\n' +
    'from pact_harness.paths import resolve_state_root\n' +
    "print(resolve_state_root(adapter='dsh', env=json.loads(sys.argv[1])).path)";
  const customHome = '/custom/home';
  const configParityCases = [
    { label: 'configStateRoot U+FEFF BOM parity', configStateRoot: '\ufeff', env: { HOME: customHome } },
    { label: 'configStateRoot bare tilde', configStateRoot: '~', env: { HOME: customHome } },
    { label: 'configStateRoot tilde slash', configStateRoot: '~/', env: { HOME: customHome } },
    { label: 'configStateRoot tilde double-slash only', configStateRoot: '~//', env: { HOME: customHome } },
    { label: 'configStateRoot tilde subdir', configStateRoot: '~/sub', env: { HOME: customHome } },
    { label: 'configStateRoot tilde double-slash containment', configStateRoot: '~//etc/passwd', env: { HOME: customHome } },
    { label: 'configStateRoot tilde backslash containment', configStateRoot: '~\\//etc/passwd', env: { HOME: customHome } },
    { label: 'configStateRoot preserves trailing ASCII space', configStateRoot: '/tmp/explicit-root ', env: { HOME: customHome } },
  ];
  for (const item of configParityCases) {
    const expected = execFileSync(
      python,
      ['-c', oracleScript, JSON.stringify({ ...item.env, PACT_HOME: item.configStateRoot })],
      { encoding: 'utf8', env: { ...baseOracleEnv, ...item.env } },
    ).replace(/\r?\n$/, '');
    assert.equal(
      resolveStateRoot({ configStateRoot: item.configStateRoot, env: item.env }),
      expected,
      item.label,
    );
  }
  assert.equal(resolveStateRoot({ configStateRoot: '\ufeff' }), '\ufeff');
  assert.equal(
    resolveStateRoot({ configStateRoot: '~/sub', env: { HOME: customHome } }),
    path.join(customHome, 'sub'),
  );
  assert.equal(
    resolveStateRoot({ configStateRoot: '~//etc/passwd', env: { HOME: customHome } }),
    path.join(customHome, 'etc', 'passwd'),
  );
  assert.throws(
    () => resolveStateRoot({ configStateRoot: '~', env: { HOME: '' } }),
    (err) => {
      assert.ok(err instanceof TypeError);
      assert.match(err.message, /home must not be empty/);
      return true;
    },
  );

  // R100-SEC-S2: prototype-inherited PACT_HOME is never honored; own undefined falls
  // back cleanly while explicit own non-string PACT_HOME fails closed with TypeError.
  const protoPactHomeEnv = Object.create({ PACT_HOME: '/evil' });
  assert.equal(
    resolveStateRoot({ env: protoPactHomeEnv, home }),
    path.join(home, '.pact'),
  );
  const protoPactHomeWithOwnHome = Object.assign(Object.create({ PACT_HOME: '/evil' }), {
    HOME: customHome,
  });
  assert.equal(
    resolveStateRoot({ env: protoPactHomeWithOwnHome }),
    path.join(customHome, '.pact'),
  );
  assert.equal(
    resolveStateRoot({ env: Object.create({ PACT_HOME: '/evil', HOME: '/evil-home' }) }),
    path.join(os.homedir(), '.pact'),
  );
  assert.equal(
    normalizeConfig({}, Object.create({ PACT_HOME: '/evil' })).stateRoot,
    path.join(os.homedir(), '.pact'),
  );
  assert.equal(
    resolveStateRoot({ env: { PACT_HOME: undefined }, home }),
    path.join(home, '.pact'),
  );
  for (const badType of [123, null, false, {}, []]) {
    assert.throws(
      () => resolveStateRoot({ env: { PACT_HOME: badType }, home }),
      (err) => {
        assert.ok(err instanceof TypeError);
        assert.match(err.message, /PACT_HOME must be a string/);
        return true;
      },
      'resolveStateRoot must reject non-string own PACT_HOME: ' + JSON.stringify(badType),
    );
  }

  assert.equal(normalizeConfig({ stateRoot: null }, env).stateRoot, decoy);
  assert.equal(normalizeConfig({}, env).stateRoot, decoy);
  assert.equal(resolveStateRoot({ configStateRoot: '/tmp/explicit-root', env, home }), '/tmp/explicit-root');
});

test('W6: the record is written for the doctor and read by nothing else', () => {
  const bridgeRoot = path.resolve(import.meta.dirname, '..');
  const allowed = new Set(['lib/forge_readiness.js', 'index.js']);
  const writers = [];
  const indexSource = fs.readFileSync(path.join(bridgeRoot, 'index.js'), 'utf8');
  if (
    indexSource.includes('forge-readiness.json') ||
    indexSource.includes('recordForgeReadinessWhenReady') ||
    indexSource.includes('forge_readiness')
  ) {
    writers.push('index.js');
  }
  const walk = (directory) => {
    for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
      const full = path.join(directory, entry.name);
      if (entry.isDirectory()) {
        walk(full);
      } else if (entry.name.endsWith('.js')) {
        const text = fs.readFileSync(full, 'utf8');
        if (
          text.includes('forge-readiness.json') ||
          text.includes('recordForgeReadinessWhenReady') ||
          text.includes('forge_readiness')
        ) {
          writers.push(path.relative(bridgeRoot, full).split(path.sep).join('/'));
        }
      }
    }
  };
  walk(path.join(bridgeRoot, 'lib'));
  assert.deepEqual(writers.sort(), [...allowed].sort());

  // No OTHER module may even name forge: that covers a decision, a worker, a
  // tool, and any future module that opens the record by another path.
  for (const entry of fs.readdirSync(path.join(bridgeRoot, 'lib'))) {
    if (!entry.endsWith('.js') || entry === 'forge_readiness.js') continue;
    const text = fs.readFileSync(path.join(bridgeRoot, 'lib', entry), 'utf8');
    assert.equal(/\bforge\b/i.test(text), false, 'only the writer may name forge: ' + entry);
  }
  assert.equal(
    fs.readFileSync(path.join(bridgeRoot, 'index.js'), 'utf8').includes('pact_forge_status'),
    false,
  );

  // The plain sanitizer keeps its bounded, control-free contract.
  assert.equal(sanitizeMessage('a'.repeat(10), 5), 'aaaaa');
  const bounded = sanitizeMessage('x'.repeat(400));
  assert.ok(bounded.length <= MESSAGE_BOUND);
  assert.ok(bounded.endsWith(' [truncated]'));
});

test('awaited_ready_observed: caller awaits the typed ready result and record', async (t) => {
  const stateRoot = scratch('forge-awaited-state-');
  const cwd = gitRoot({ name: 'awaited' });
  t.after(() => { fs.rmSync(stateRoot, { recursive: true, force: true }); fs.rmSync(path.dirname(cwd), { recursive: true, force: true }); });
  const forge = fakeForge({ message: 'authenticated via awaited path' });
  const result = await recordForgeReadinessWhenReady({
    ctx: ctxFor(forge), settings: { stateRoot }, cwd, sessionId: 'sess-awaited', env: {}, delayMs: 0,
  });
  assert.equal(result.status, 'ready');
  assert.equal(result.record.status, 'ready');
  assert.equal(result.record.message, 'authenticated via awaited path');
  assert.equal(forge.calls.length, 1);
  const onDisk = JSON.parse(fs.readFileSync(recordPath(stateRoot), 'utf8'));
  assert.deepEqual(onDisk, result.record, 'the awaited result carries the actually written record');
  assert.equal(fs.statSync(recordPath(stateRoot)).mode & 0o777, 0o600);
});

async function flushMockTimerContinuations() {
  // Node's mock timers expose synchronous tick(); await the promise continuations it queued.
  for (let i = 0; i < 16; i += 1) await Promise.resolve();
}

test('not_applicable_within_500ms_returns_typed_absent with cleared timer', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const stateRoot = scratch('forge-na-state-');
  const cwd = gitRoot({ name: 'na' });
  t.after(() => { fs.rmSync(stateRoot, { recursive: true, force: true }); fs.rmSync(path.dirname(cwd), { recursive: true, force: true }); });
  let injected = null;
  const ctx = { get: () => undefined, inject(names, callback) { injected = callback; } };
  const promise = recordForgeReadinessWhenReady({ ctx, settings: { stateRoot }, cwd, sessionId: 'sess-na', env: {} });
  assert.equal(typeof injected, 'function', 'waits for a late forge mount through ctx.inject');
  // The full 500ms grace advances on mocked time; no real sleep and no probe ran early.
  t.mock.timers.tick(NOT_APPLICABLE_DELAY_MS - 1);
  await flushMockTimerContinuations();
  assert.equal(fs.existsSync(recordPath(stateRoot)), false);
  t.mock.timers.tick(1);
  await flushMockTimerContinuations();
  const result = await promise;
  assert.equal(result.status, 'not_applicable');
  assert.equal(result.reason, 'forge-service-absent');
  assert.equal(result.record.status, 'not-applicable', 'not ready and not fabricated as ready');
  assert.equal(result.record.service.mounted, false);
  const onDisk = JSON.parse(fs.readFileSync(recordPath(stateRoot), 'utf8'));
  assert.equal(onDisk.status, 'not-applicable');
  // The timer is cleared on settlement: a late registration cannot trigger a second probe/write.
  let lateCalls = 0;
  fs.rmSync(recordPath(stateRoot), { force: true });
  // Cordis passes a derived Context, never the ForgeService itself.
  injected({ get: () => ({ readiness: async () => { lateCalls += 1; return { state: 'ready' }; }, repositoryFromRemote: () => ({}) }) });
  await Promise.resolve();
  assert.equal(lateCalls, 0);
  assert.equal(fs.existsSync(recordPath(stateRoot)), false);
});

test('non_repo_is_not_applicable_and_unavailable_state_is_typed_unavailable', async (t) => {
  const stateRoot = scratch('forge-neg-state-');
  const plain = scratch('forge-not-git-');
  const repo = gitRoot({ name: 'unavailable' });
  t.after(() => {
    fs.rmSync(stateRoot, { recursive: true, force: true });
    fs.rmSync(plain, { recursive: true, force: true });
    fs.rmSync(path.dirname(repo), { recursive: true, force: true });
  });
  const nonRepoForge = fakeForge({ state: 'ready' });
  const nonRepo = await recordForgeReadinessWhenReady({
    ctx: ctxFor(nonRepoForge), settings: { stateRoot }, cwd: plain, sessionId: 'sess-plain', env: {}, delayMs: 0,
  });
  assert.equal(nonRepo.status, 'not_applicable');
  assert.equal(nonRepo.reason, 'repository-unknown');
  assert.notEqual(nonRepo.record.status, 'ready');
  assert.equal(nonRepoForge.calls.length, 0, 'no provider probe without a repository');
  const unavailableForge = fakeForge({ state: 'unavailable', message: 'gh missing' });
  const unavailable = await recordForgeReadinessWhenReady({
    ctx: ctxFor(unavailableForge), settings: { stateRoot }, cwd: repo, sessionId: 'sess-unavailable', env: {}, delayMs: 0,
  });
  assert.equal(unavailable.status, 'unavailable');
  assert.equal(unavailable.record.status, 'unavailable');
  assert.equal(unavailable.record.message, 'gh missing');
});

test('probe_timeout_bounded: hanging provider settles at the budget with typed timeout', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const stateRoot = scratch('forge-timeout-state-');
  const cwd = gitRoot({ name: 'timeout' });
  t.after(() => { fs.rmSync(stateRoot, { recursive: true, force: true }); fs.rmSync(path.dirname(cwd), { recursive: true, force: true }); });
  let aborted = false;
  const forge = {
    pluginVersion: '1.2.3',
    repositoryFromRemote() { return { forge: 'github', owner: 'o', name: 'r' }; },
    readiness(repository, signal) {
      signal.addEventListener('abort', () => { aborted = true; });
      return new Promise(() => {}); // ignores completion forever; respects neither signal nor deadline on its own
    },
  };
  const warnings = [];
  const logger = { warn(message) { warnings.push(String(message)); } };
  assert.equal(PROBE_TIMEOUT_MS, 5000);
  const pending = recordForgeReadinessWhenReady({
    ctx: ctxFor(forge), settings: { stateRoot }, cwd, sessionId: 'sess-timeout', env: {}, delayMs: 0, logger,
  });
  // Not settled early: advance mocked time to the existing probe budget only.
  t.mock.timers.tick(PROBE_TIMEOUT_MS - 1);
  await flushMockTimerContinuations();
  let settledEarly = false;
  pending.then(() => { settledEarly = true; });
  await Promise.resolve();
  assert.equal(settledEarly, false);
  t.mock.timers.tick(1);
  await flushMockTimerContinuations();
  const result = await pending;
  assert.equal(result.status, 'timeout');
  assert.equal(result.reason, 'probe-timeout');
  assert.equal(result.record.status, 'unknown');
  assert.equal(result.record.detail, 'probe-timeout');
  assert.equal(aborted, true, 'the probe signal is aborted at the bound');
  assert.ok(warnings.some((w) => w.includes('probe-timeout')));
  const onDisk = JSON.parse(fs.readFileSync(recordPath(stateRoot), 'utf8'));
  assert.equal(onDisk.status, 'unknown');
  assert.equal(onDisk.detail, 'probe-timeout');
  // Direct probeReadiness keeps the same bounded contract with a custom budget.
  const direct = probeReadiness({ readiness: () => new Promise(() => {}) }, {}, { timeoutMs: 17 });
  t.mock.timers.tick(17);
  await flushMockTimerContinuations();
  const directResult = await direct;
  assert.equal(directResult.status, 'unknown');
  assert.equal(directResult.detail, 'probe-timeout');
});

test('rejection_caught_no_unhandled: provider rejection is logged, typed, never unhandled', async (t) => {
  const stateRoot = scratch('forge-reject-state-');
  const cwd = gitRoot({ name: 'reject' });
  t.after(() => { fs.rmSync(stateRoot, { recursive: true, force: true }); fs.rmSync(path.dirname(cwd), { recursive: true, force: true }); });
  const unhandled = [];
  const listener = (reason) => { unhandled.push(reason); };
  process.on('unhandledRejection', listener);
  t.after(() => process.off('unhandledRejection', listener));
  const warnings = [];
  const logger = { warn(message) { warnings.push(String(message)); } };
  const forge = fakeForge({ throwError: new Error('provider exploded') });
  const result = await recordForgeReadinessWhenReady({
    ctx: ctxFor(forge), settings: { stateRoot }, cwd, sessionId: 'sess-reject', env: {}, delayMs: 0, logger,
  });
  await new Promise((resolve) => setTimeout(resolve, 20));
  assert.equal(unhandled.length, 0, 'no rejection escaped the awaited path');
  assert.equal(result.status, 'unavailable');
  assert.equal(result.reason, 'probe-error');
  assert.equal(result.record.status, 'unknown');
  assert.equal(result.record.detail, 'probe-error');
  assert.equal(result.record.message, 'provider exploded');
  assert.ok(warnings.some((w) => w.includes('probe-error')), 'rejection is explicitly logged: ' + warnings.join(' | '));
  // A write failure is also caught and returned as a typed error, never thrown unhandled.
  const fileStateRoot = path.join(path.dirname(stateRoot), 'forge-state-not-a-dir-' + process.pid);
  fs.writeFileSync(fileStateRoot, 'not a directory');
  t.after(() => fs.rmSync(fileStateRoot, { force: true }));
  const errorResult = await recordForgeReadinessWhenReady({
    ctx: ctxFor(fakeForge()), settings: { stateRoot: fileStateRoot }, cwd, sessionId: 'sess-write-error', env: {}, delayMs: 0, logger,
  });
  assert.equal(errorResult.status, 'error');
  assert.ok(typeof errorResult.reason === 'string' && errorResult.reason.length > 0);
  assert.equal(errorResult.record, undefined, 'no fabricated record on write failure');
  assert.ok(warnings.some((w) => w.includes('forge readiness probe failed')));
  assert.equal(unhandled.length, 0);
});

test('late_forge_mount_through_derived_context_resolves_service_once', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const stateRoot = scratch('forge-late-context-state-');
  const cwd = gitRoot({ name: 'late-context' });
  t.after(() => { fs.rmSync(stateRoot, { recursive: true, force: true }); fs.rmSync(path.dirname(cwd), { recursive: true, force: true }); });
  const rootLookups = [];
  let injectCallback = null;
  const rootCtx = {
    get(name) { rootLookups.push(name); return undefined; },
    inject(names, callback) { assert.deepEqual(names, ['forge']); injectCallback = callback; },
  };
  const warnings = [];
  const logger = { warn(message) { warnings.push(String(message)); } };
  const pending = recordForgeReadinessWhenReady({ ctx: rootCtx, settings: { stateRoot }, cwd, sessionId: 'sess-late-context', env: {}, logger });
  assert.equal(typeof injectCallback, 'function');
  assert.deepEqual(rootLookups, ['forge'], 'initial mount lookup only');
  t.mock.timers.tick(100);
  await flushMockTimerContinuations();
  assert.equal(fs.existsSync(recordPath(stateRoot)), false, 'no record before the late mount arrives');
  const lateForge = fakeForge({ message: 'authenticated after late Cordis mount' });
  const derivedLookups = [];
  const derivedCtx = {
    get(name) { derivedLookups.push(name); return name === 'forge' ? lateForge : undefined; },
  };
  assert.notEqual(derivedCtx, lateForge, 'a derived Context is not the ForgeService');
  injectCallback(derivedCtx);
  await flushMockTimerContinuations();
  const result = await pending;
  assert.equal(result.status, 'ready');
  assert.equal(result.record.status, 'ready');
  assert.equal(result.record.message, 'authenticated after late Cordis mount');
  assert.ok(result.record.detail == null, 'no probe-error detail on a healthy mount');
  assert.equal(lateForge.calls.length, 1, 'the mounted provider is probed exactly once');
  assert.deepEqual(derivedLookups, ['forge'], 'service resolved from the derived Context accessor, never its first argument itself');
  assert.deepEqual(rootLookups, ['forge'], 'root was looked up only for the initial absent-service observation');
  assert.equal(warnings.some((w) => w.includes('probe-error') || w.includes('probe-timeout')), false, 'no fabricated probe error: ' + warnings.join(' | '));
  const onDisk = JSON.parse(fs.readFileSync(recordPath(stateRoot), 'utf8'));
  assert.equal(onDisk.status, 'ready');
  assert.equal(onDisk.message, 'authenticated after late Cordis mount');
  // Once settled the grace timer is cleared and a duplicate callback cannot probe/write again.
  t.mock.timers.tick(NOT_APPLICABLE_DELAY_MS + 1000);
  await flushMockTimerContinuations();
  injectCallback({ get: () => lateForge });
  await flushMockTimerContinuations();
  assert.equal(lateForge.calls.length, 1);
  assert.equal(warnings.length, 0);
});

test('late_inject_raw_service_argument_is_not_trusted_as_context', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const stateRoot = scratch('forge-late-raw-state-');
  const cwd = gitRoot({ name: 'late-raw' });
  t.after(() => { fs.rmSync(stateRoot, { recursive: true, force: true }); fs.rmSync(path.dirname(cwd), { recursive: true, force: true }); });
  let injectCallback = null;
  const rootCtx = { get: () => undefined, inject(names, callback) { injectCallback = callback; } };
  const pending = recordForgeReadinessWhenReady({ ctx: rootCtx, settings: { stateRoot }, cwd, sessionId: 'sess-late-raw', env: {} });
  const rawService = fakeForge({ message: 'must not be consulted' });
  injectCallback(rawService);
  await flushMockTimerContinuations();
  assert.equal(rawService.calls.length, 0, 'the callback argument is not itself resolved as the service');
  t.mock.timers.tick(NOT_APPLICABLE_DELAY_MS);
  await flushMockTimerContinuations();
  const result = await pending;
  assert.equal(result.status, 'not_applicable');
  assert.equal(result.reason, 'forge-service-absent');
  assert.equal(rawService.calls.length, 0);
  assert.equal(JSON.parse(fs.readFileSync(recordPath(stateRoot), 'utf8')).status, 'not-applicable');
});
