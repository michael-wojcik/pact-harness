/**
 * G-52: pact_agent_memory_append -- the host-process compat-#4 append.
 *
 * The tool is registered like pact_task_metadata; these tests capture the
 * definition and execute it directly with a fake caller, so the write path is
 * the real one and no shell/sandbox is involved.
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';

import { registerPactAgentMemoryAppend } from '../index.js';

function register(deps = {}, ctx = {}) {
  let captured;
  const toolCtx = {
    ...ctx,
    tools: {
      register: (definition) => {
        captured = definition;
        return () => {};
      },
    },
    logger: { warn() {}, info() {} },
  };
  const count = registerPactAgentMemoryAppend(toolCtx, {}, toolCtx.logger, deps);
  assert.equal(count, 1);
  assert.ok(captured, 'the definition is registered');
  return captured;
}

function tempHome(t) {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-memtool-'));
  t.after(() => fs.rmSync(home, { recursive: true, force: true }));
  return home;
}

function teammate(sessionId, name = 'lane-teammate') {
  return {
    name,
    session: { id: sessionId, header: { cwd: '/tmp', origin: 'subagent' } },
  };
}

function lead(sessionId = 'sess-lead') {
  return { name: 'lead', session: { id: sessionId, header: { cwd: '/tmp' } } };
}

function memoryPath(home, persona) {
  return path.join(home, '.claude', 'agent-memory', 'PACT-' + persona, 'MEMORY.md');
}

test('the tool appends to the caller own compat #4 index (no shell, no sandbox)', async (t) => {
  const home = tempHome(t);
  const deps = { home, childPersonas: new Map([['sess-child', 'pact-test-engineer']]) };
  const definition = register(deps);
  const result = await definition.execute(
    { text: 'lifecycle-lane write: agent memory reachable' },
    { agent: teammate('sess-child') },
  );
  const file = memoryPath(home, 'pact-test-engineer');
  assert.equal(result.path, file);
  assert.equal(result.created, true);
  assert.ok(result.appended_bytes > 0);
  const text = fs.readFileSync(file, 'utf8');
  assert.match(text, /# PACT-pact-test-engineer agent memory/);
  assert.match(text, /lifecycle-lane write: agent memory reachable\n$/);
  // 0600 index / 0700 dir: the documented compat #4 modes.
  assert.equal(fs.lstatSync(file).mode & 0o777, 0o600);
  assert.equal(fs.lstatSync(path.dirname(file)).mode & 0o777, 0o700);
});

test('two callers write to their own dirs, never each other (G-52)', async (t) => {
  const home = tempHome(t);
  const deps = {
    home,
    childPersonas: new Map([
      ['sess-a', 'pact-test-engineer'],
      ['sess-b', 'pact-architect'],
    ]),
  };
  const definition = register(deps);
  await definition.execute({ text: 'entry from A' }, { agent: teammate('sess-a') });
  await definition.execute({ text: 'entry from B' }, { agent: teammate('sess-b', 'lane-arch') });
  const a = fs.readFileSync(memoryPath(home, 'pact-test-engineer'), 'utf8');
  const b = fs.readFileSync(memoryPath(home, 'pact-architect'), 'utf8');
  assert.match(a, /entry from A/);
  assert.doesNotMatch(a, /entry from B/);
  assert.match(b, /entry from B/);
  assert.doesNotMatch(b, /entry from A/);
});

test('an unmapped or native caller is refused, never guessed (G-52)', async (t) => {
  const home = tempHome(t);
  const deps = { home, childPersonas: new Map() };
  const definition = register(deps);
  await assert.rejects(
    definition.execute({ text: 'nope' }, { agent: teammate('sess-unknown') }),
    /refusing to guess an agent-memory directory/,
  );
  await assert.rejects(definition.execute({ text: 'nope' }, {}), /no calling agent/);
  // Nothing was created for the refused callers.
  assert.equal(fs.existsSync(path.join(home, '.claude', 'agent-memory')), false);
});

test('the lead appends to its own orchestrator index (the only alias)', async (t) => {
  const home = tempHome(t);
  const deps = { home };
  const definition = register(deps);
  const result = await definition.execute({ text: 'lead memory line' }, { agent: lead() });
  assert.equal(result.path, memoryPath(home, 'pact-orchestrator'));
  assert.match(fs.readFileSync(result.path, 'utf8'), /lead memory line/);
});

test('an unsafe mapped persona is refused before any write (G-52)', async (t) => {
  const home = tempHome(t);
  const deps = { home, childPersonas: new Map([['sess-evil', '../escape']]) };
  const definition = register(deps);
  await assert.rejects(definition.execute({ text: 'escape' }, { agent: teammate('sess-evil') }));
  const agentRoot = path.join(home, '.claude', 'agent-memory');
  assert.equal(fs.existsSync(agentRoot), false, 'no directory was created for an unsafe persona');
});

test('foreign entries are never truncated; the append lands below them (G-52)', async (t) => {
  const home = tempHome(t);
  const file = memoryPath(home, 'pact-test-engineer');
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const foreign = '# PACT-pact-test-engineer agent memory\n\nFOREIGN ENTRY: another instance wrote this\n';
  fs.writeFileSync(file, foreign);
  const deps = { home, childPersonas: new Map([['sess-child', 'pact-test-engineer']]) };
  const definition = register(deps);
  const result = await definition.execute({ text: 'my new pointer' }, { agent: teammate('sess-child') });
  assert.equal(result.created, false);
  const after = fs.readFileSync(file, 'utf8');
  assert.ok(after.startsWith(foreign), 'the foreign prefix is byte-for-byte intact');
  assert.match(after, /FOREIGN ENTRY: another instance wrote this\nmy new pointer\n$/);
});

test('a file without a trailing newline gets one before the append (G-52)', async (t) => {
  const home = tempHome(t);
  const file = memoryPath(home, 'pact-test-engineer');
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, 'no trailing newline');
  const deps = { home, childPersonas: new Map([['sess-child', 'pact-test-engineer']]) };
  const definition = register(deps);
  await definition.execute({ text: 'next line' }, { agent: teammate('sess-child') });
  assert.equal(fs.readFileSync(file, 'utf8'), 'no trailing newline\nnext line\n');
});

test('a symlinked index is refused so the append cannot leave compat #4 (G-52)', async (t) => {
  const home = tempHome(t);
  const dir = path.join(home, '.claude', 'agent-memory', 'PACT-pact-test-engineer');
  fs.mkdirSync(dir, { recursive: true });
  const victim = path.join(home, 'victim.md');
  fs.writeFileSync(victim, 'victim content\n');
  fs.symlinkSync(victim, path.join(dir, 'MEMORY.md'));
  const deps = { home, childPersonas: new Map([['sess-child', 'pact-test-engineer']]) };
  const definition = register(deps);
  await assert.rejects(
    definition.execute({ text: 'redirected' }, { agent: teammate('sess-child') }),
    /symlinked agent-memory index|refusing a symlinked/,
  );
  assert.equal(fs.readFileSync(victim, 'utf8'), 'victim content\n', 'the victim was not written');
});

test('an empty or oversized entry is refused (G-52)', async (t) => {
  const home = tempHome(t);
  const deps = { home, childPersonas: new Map([['sess-child', 'pact-test-engineer']]) };
  const definition = register(deps);
  await assert.rejects(definition.execute({ text: '   ' }, { agent: teammate('sess-child') }), /text is required/);
  await assert.rejects(
    definition.execute({ text: 'x'.repeat(70 * 1024) }, { agent: teammate('sess-child') }),
    /refusing an agent-memory entry larger/,
  );
});
