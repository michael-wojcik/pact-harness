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

import {
  MESSAGE_BOUND,
  parseRemoteUrl,
  probeAndRecordForgeReadiness,
  recordForgeReadinessWhenReady,
  repositoryFromCwd,
  resolveStateRoot,
  sanitizeMessage,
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
  return {
    calls,
    pluginVersion,
    repositoryFromRemote() {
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

  const submodule = path.join(base, 'submodule');
  fs.mkdirSync(submodule, { recursive: true });
  fs.writeFileSync(
    path.join(submodule, '.git'),
    'gitdir: ../.git/modules/submodule\n',
  );
  assert.equal(repositoryFromCwd(submodule, { env: {} }), null);
  assert.equal(repositoryFromCwd(simple, { env: { GIT_DIR: '/elsewhere' } }), null);
});

test('W2b: the identity path imports no process API', () => {
  const source = fs.readFileSync(
    path.join(import.meta.dirname, '..', 'lib', 'forge_readiness.js'),
    'utf8',
  );
  const imports = [...source.matchAll(/from '([^']+)'/g)].map((match) => match[1]);
  assert.deepEqual(imports.sort(), ['node:fs', 'node:os', 'node:path']);
  assert.equal(source.includes('child_process'), false);
  assert.equal(parseRemoteUrl('[remote "origin"]\nurl = x\n'), 'x');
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
  const forge = fakeForge({ state: 'unauthenticated', message: hostile });
  await probeAndRecordForgeReadiness({ stateRoot, forge, cwd, env: {} });

  const file = recordPath(stateRoot);
  const record = JSON.parse(fs.readFileSync(file, 'utf8'));
  assert.equal(record.status, 'unauthenticated');
  assert.equal(record.message.includes('\u001b'), false);
  assert.equal(record.message.includes('\u0007'), false);
  assert.ok(record.message.length <= MESSAGE_BOUND + ' [truncated]'.length);
  assert.ok(record.message.includes('[redacted]'));
  assert.equal(/gh[pousr]_[A-Za-z0-9]{20,}/.test(record.message), false);
  assert.equal(JSON.stringify(record).includes('ghp_'), false);
  assert.equal(fs.statSync(file).mode & 0o777, 0o600);
  assert.deepEqual(fs.readdirSync(path.dirname(file)).filter((n) => n.endsWith('.tmp')), []);

  // A second write replaces the record atomically and leaves no temp file.
  await probeAndRecordForgeReadiness({
    stateRoot,
    forge: fakeForge({ state: 'ready', message: 'ok' }),
    cwd,
    env: {},
  });
  const again = JSON.parse(fs.readFileSync(file, 'utf8'));
  assert.equal(again.status, 'ready');
  assert.deepEqual(fs.readdirSync(path.dirname(file)).filter((n) => n.endsWith('.tmp')), []);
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
    { label: 'PACT_HOME set', env: { PACT_HOME: custom } },
    { label: 'tilde expands against home', env: { PACT_HOME: '~/state' } },
  ];
  const python = process.env.PACT_DSH_PYTHON || 'python3';
  const script =
    "import json, sys\n" +
    'from pathlib import Path\n' +
    'from pact_harness.paths import resolve_state_root\n' +
    "print(resolve_state_root(adapter='dsh', env=json.loads(sys.argv[1]), home=Path(sys.argv[2])).path)";
  for (const item of cases) {
    const expected = execFileSync(python, ['-c', script, JSON.stringify(item.env), home], {
      encoding: 'utf8',
      env: { ...process.env, PYTHONPATH: SRC },
    }).trim();
    assert.equal(resolveStateRoot({ env: item.env, home }), expected, item.label);
  }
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

  const decisions = fs.readFileSync(path.join(bridgeRoot, 'lib', 'decisions.js'), 'utf8');
  const worker = fs.readFileSync(path.join(bridgeRoot, 'lib', 'worker.js'), 'utf8');
  const tools = fs.readFileSync(path.join(bridgeRoot, 'lib', 'tools.js'), 'utf8');
  for (const text of [decisions, worker, tools]) {
    assert.equal(text.includes('forge'), false, 'no decision, worker or tool reads forge');
  }
  assert.equal(
    fs.readFileSync(path.join(bridgeRoot, 'index.js'), 'utf8').includes('pact_forge_status'),
    false,
  );

  // The plain sanitizer keeps its bounded, control-free contract.
  assert.equal(sanitizeMessage('a'.repeat(10), 5), 'aaaaa [truncated]');
});
