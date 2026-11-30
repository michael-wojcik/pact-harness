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
