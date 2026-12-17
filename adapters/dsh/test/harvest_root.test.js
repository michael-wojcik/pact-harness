import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { exportHarvestRoot } from '../index.js';

const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, '..', '..', '..');
const pluginRoot = path.join(repoRoot, 'vendor', 'pact-plugin', 'pact-plugin');
const harvestScript = path.join(pluginRoot, 'hooks', 'shared', 'pact_harvest.py');

const PROJECT_DIR = '/tmp/p1-harvest-project';
const SESSION_ID = '9e8b24c7-a5c7-4472-be0d-9425427509d7';

function seedStateRoot() {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-harvest-root-'));
  const sessionDir = path.join(stateRoot, 'pact-sessions', 'p1-harvest-project', SESSION_ID);
  fs.mkdirSync(sessionDir, { recursive: true });
  const contextFile = path.join(sessionDir, 'pact-session-context.json');
  fs.writeFileSync(
    contextFile,
    JSON.stringify({ project_dir: PROJECT_DIR, session_id: SESSION_ID }, null, 2),
  );
  fs.writeFileSync(path.join(sessionDir, 'session-journal.jsonl'), '');
  return { stateRoot, sessionDir, contextFile };
}

test('an agent-shell-equivalent process resolves the seeded session dir', () => {
  const seed = seedStateRoot();
  try {
    // The child env is built the way DSH builds a bash child's: a copy of the
    // host process environment. exportHarvestRoot is what puts the state root
    // into it, and the vendored resolver is what proves the copy resolves.
    const env = { ...process.env };
    // This test exercises exportHarvestRoot's export when the child has no
    // operator override. Do not inherit a developer's ambient PACT state.
    delete env.CLAUDE_CONFIG_DIR;
    const result = exportHarvestRoot({ stateRoot: seed.stateRoot }, env);
    assert.equal(result.set, true);
    assert.equal(env.CLAUDE_CONFIG_DIR, seed.stateRoot);

    const child = spawnSync(
      process.env.PACT_TEST_PYTHON ?? 'python3',
      [harvestScript, 'resolve-session-dir', '--context-file', seed.contextFile],
      { env, encoding: 'utf8' },
    );
    assert.equal(child.status, 0, String(child.stderr));
    assert.equal(child.stdout.trim(), seed.sessionDir);
    assert.equal(fs.existsSync(child.stdout.trim()), true);
  } finally {
    fs.rmSync(seed.stateRoot, { recursive: true, force: true });
  }
});

test('an explicit CLAUDE_CONFIG_DIR is preserved and an empty root is a no-op', () => {
  const seeded = seedStateRoot();
  try {
    const env = { ...process.env, CLAUDE_CONFIG_DIR: seeded.stateRoot };
    const kept = exportHarvestRoot({ stateRoot: '/tmp/some-other-root' }, env);
    assert.equal(kept.set, false);
    assert.equal(env.CLAUDE_CONFIG_DIR, seeded.stateRoot);

    const empty = {};
    const noop = exportHarvestRoot({ stateRoot: '' }, empty);
    assert.equal(noop.set, false);
    assert.equal(empty.CLAUDE_CONFIG_DIR, undefined);
  } finally {
    fs.rmSync(seeded.stateRoot, { recursive: true, force: true });
  }
});

test('the vendored resolver is missing from the repo only if the plugin is not vendored', () => {
  assert.equal(fs.existsSync(harvestScript), true, 'expected the vendored pact_harvest.py at ' + harvestScript);
});

test('a mismatched operator CLAUDE_CONFIG_DIR is preserved with a loud warning, not corrected', () => {
  const messages = [];
  const logger = { info: (text) => messages.push(['info', text]), warn: (text) => messages.push(['warn', text]) };
  const mismatchEnv = { CLAUDE_CONFIG_DIR: '/tmp/operator-root' };
  const kept = exportHarvestRoot({ stateRoot: '/tmp/harness-root' }, mismatchEnv, logger);
  assert.equal(kept.set, false);
  assert.equal(kept.value, '/tmp/operator-root');
  assert.equal(mismatchEnv.CLAUDE_CONFIG_DIR, '/tmp/operator-root', 'the operator value is left alone');
  assert.deepEqual(messages, [[
    'warn',
    'pact-dsh: CLAUDE_CONFIG_DIR is /tmp/operator-root, not the harness state root /tmp/harness-root; leaving it alone',
  ]]);

  const equalMessages = [];
  const equalEnv = { CLAUDE_CONFIG_DIR: '/tmp/harness-root' };
  const equal = exportHarvestRoot({ stateRoot: '/tmp/harness-root' }, equalEnv, {
    info: (text) => equalMessages.push(['info', text]),
    warn: (text) => equalMessages.push(['warn', text]),
  });
  assert.equal(equal.set, false);
  assert.equal(equalEnv.CLAUDE_CONFIG_DIR, '/tmp/harness-root');
  assert.deepEqual(equalMessages, [], 'an already-correct value needs no warning');

  const missingMessages = [];
  const missingEnv = {};
  const missing = exportHarvestRoot({ stateRoot: '' }, missingEnv, {
    info() {},
    warn: (text) => missingMessages.push(['warn', text]),
  });
  assert.equal(missing.set, false);
  assert.equal(missingEnv.CLAUDE_CONFIG_DIR, undefined);
  assert.deepEqual(missingMessages, [['warn', 'pact-dsh: no state root to export as CLAUDE_CONFIG_DIR']]);
});
