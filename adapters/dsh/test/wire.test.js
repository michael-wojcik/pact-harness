import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { test } from 'node:test';

import {
  apply,
  buildActivationExtras,
  captureToolCatalog,
  findPersona,
  registerPactAgent,
  loadMessageFactory,
  loadPlaybook,
  normalizeConfig,
  recordActivation,
  registerCommands,
  registerPersona,
  registerSkills,
  resolveSandboxPolicy,
  stripFrontmatter,
  vendorModeEnv,
  wire,
} from '../index.js';
import * as decisions from '../lib/decisions.js';
import * as events from '../lib/events.js';
import * as tasks from '../lib/tasks.js';
import * as team from '../lib/team.js';
import { sessionsRootFor } from '../lib/reconcile.js';
import { writeForgeReadinessRecord } from '../lib/forge_readiness.js';
import {
  HarnessWorker,
  ensurePrivateHarnessDir,
  isCwdOrHome,
  socketPathFor,
} from '../lib/worker.js';

export function fakeCtx(services = {}) {
  const listeners = new Map();
  const warnings = [];
  return {
    warnings,
    infos: [],
    logger: {
      info(message) {
        this.infos = this.infos ?? [];
      },
      warn(message) {
        warnings.push(message);
      },
      error() {},
    },
    get(name) {
      return services[name];
    },
    on(event, listener) {
      if (!listeners.has(event)) listeners.set(event, []);
      listeners.get(event).push(listener);
      return () => {};
    },
    listenersFor(event) {
      return listeners.get(event) ?? [];
    },
    async emit(event, ...args) {
      const results = [];
      for (const listener of this.listenersFor(event)) results.push(await listener(...args));
      return results;
    },
  };
}

const envelope = (directives) => ({
  v: 1,
  directives,
  meta: { hook: 'test', event: 'tool.pre', adapter: 'dsh' },
});

const settings = (overrides = {}) =>
  normalizeConfig({ mode: 'shadow', enforceGates: ['merge_guard_pre', 'git_commit_check'], ...overrides });

function depsFor(evaluate, ctx, extra = {}) {
  return {
    logger: ctx.logger,
    evaluate,
    makeMessage: (text) => ({ role: 'user', content: [{ type: 'text', text }], source: { kind: 'pact-dsh' } }),
    ...extra,
  };
}

const nextAllow = async () => ({ kind: 'allow-from-next' });

const execFor = (name, args, extra = {}) => ({
  callId: 'call-1',
  name,
  arguments: args,
  agent: { session: { id: 'sess-1', header: { cwd: '/tmp/project' } }, name: 'lead' },
  ...extra,
});

const here = path.dirname(new URL(import.meta.url).pathname);
const repoRoot = path.resolve(here, '..', '..', '..');
const pluginRoot = path.join(repoRoot, 'vendor', 'pact-plugin', 'pact-plugin');
const pythonRoot = path.join(repoRoot, 'python', 'src');
const JOURNAL_CLI = path.join(pluginRoot, 'hooks', 'shared', 'session_journal.py');
const TEST_PYTHON = process.env.PACT_TEST_PYTHON ?? 'python3';

/**
 * G-69: the adoption-start wiring witness must not silently skip. The vendored
 * journal CLI is what the bridge writes through, so its absence is a broken
 * checkout, not an excuse to pass.
 */
function requireJournalCli() {
  assert.ok(
    fs.existsSync(JOURNAL_CLI),
    'the vendored journal CLI is required for the G-69 adoption wiring witness; ' +
      'run git submodule update --init vendor/pact-plugin',
  );
}

/** Seed the current session's journal ending in a close (the adoption case). */
function seedCloseEndingJournal(stateRoot, projectDir, sessionId) {
  const dir = path.join(sessionsRootFor({ stateRoot, projectDir }), sessionId);
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(
    path.join(dir, 'session-journal.jsonl'),
    [
      { v: 1, type: 'session_start', ts: '2026-12-10T10:00:00Z', source: 'startup' },
      { v: 1, type: 'lifecycle_decision', ts: '2026-12-10T10:00:01Z' },
      { v: 1, type: 'session_end', ts: '2026-12-10T10:00:02Z' },
    ]
      .map((row) => JSON.stringify(row))
      .join('\n') + '\n',
  );
  return dir;
}

function readJournalRows(dir) {
  return fs
    .readFileSync(path.join(dir, 'session-journal.jsonl'), 'utf8')
    .split('\n')
    .filter(Boolean)
    .map((line) => JSON.parse(line));
}

/** The synthesized starts the G-69 direction writes: source=adopted, marked. */
function adoptedStarts(dir) {
  return readJournalRows(dir).filter(
    (row) => row.type === 'session_start' && row.synthesized === true && row.source === 'adopted',
  );
}

/** Settings for a G-69 wire test: throwaway state root, real vendored writer. */
function adoptionSettings(stateRoot) {
  return settings({ stateRoot, python: TEST_PYTHON, pluginRoot });
}

/** The vendored tree plus the importable Python package, or the engine test skips. */
function engineAvailable() {
  if (!fs.existsSync(pluginRoot)) return false;
  const probe = spawnSync(process.env.PACT_TEST_PYTHON ?? 'python3', ['-c', 'import pact_harness'], {
    encoding: 'utf8',
    env: { ...process.env, PYTHONPATH: pythonRoot },
  });
  return probe.status === 0;
}

/**
 * Worker env for the engine tests (G-43): inherited PACT_* overrides are
 * dropped (the worker gets its paths explicitly) and the dispatch-variety mode
 * is pinned to `deny`. An inherited `shadow` would hide the liveness
 * control's deny and false-red the parity probe.
 */
function workerEnv(root) {
  const env = Object.fromEntries(
    Object.entries(process.env).filter(([key]) => !key.startsWith('PACT_')),
  );
  env.PYTHONPATH = root;
  env.PACT_DISPATCH_VARIETY_MODE = 'deny';
  return env;
}
test('an enforced refusal denies the call', async () => {
  const ctx = fakeCtx();
  wire(ctx, settings(), depsFor(async () => envelope([
    { kind: 'deny', reason: 'force-push needs approval', rule: 'merge_guard_pre' },
  ]), ctx));
  const [result] = await ctx.emit('tools/pre-execute', execFor('bash', { command: 'git push --force origin main' }), nextAllow);
  assert.deepEqual(result, { kind: 'deny', reason: 'force-push needs approval' });
});

test('a refusal outside the enforce list is shadowed', async () => {
  const ctx = fakeCtx();
  wire(ctx, settings(), depsFor(async () => envelope([
    { kind: 'deny', reason: 'outside the worktree', rule: 'worktree_guard' },
  ]), ctx));
  const [result] = await ctx.emit('tools/pre-execute', execFor('edit', { file_path: '/tmp/a.py' }), nextAllow);
  assert.deepEqual(result, { kind: 'allow-from-next' });
  assert.match(ctx.warnings.join('\n'), /would have denied \(worktree_guard\)/);
});

test('enforce mode refuses even gates outside the list', async () => {
  const ctx = fakeCtx();
  wire(ctx, settings({ mode: 'enforce' }), depsFor(async () => envelope([
    { kind: 'deny', reason: 'no', rule: 'worktree_guard' },
  ]), ctx));
  const [result] = await ctx.emit('tools/pre-execute', execFor('edit', {}), nextAllow);
  assert.equal(result.kind, 'deny');
});

test('an ask becomes a DSH approval request', async () => {
  const ctx = fakeCtx();
  wire(ctx, settings(), depsFor(async () => envelope([{ kind: 'ask', reason: 'confirm' }]), ctx));
  const [result] = await ctx.emit('tools/pre-execute', execFor('bash', { command: 'ls' }), nextAllow);
  assert.deepEqual(result, { kind: 'ask', reason: 'confirm' });
});

test('no directives falls through to the host', async () => {
  const ctx = fakeCtx();
  wire(ctx, settings(), depsFor(async () => envelope([{ kind: 'silent' }]), ctx));
  const [result] = await ctx.emit('tools/pre-execute', execFor('read', { file_path: '/tmp/a' }), nextAllow);
  assert.deepEqual(result, { kind: 'allow-from-next' });
});

test('a harness failure allows when no gate is enforced', async () => {
  // P5: the allow path is only honest when NOTHING is enforcing. The default
  // shadow config enforces two command gates, so it must deny instead.
  const ctx = fakeCtx();
  wire(ctx, settings({ enforceGates: [] }), depsFor(async () => { throw new Error('worker down'); }, ctx));
  const [result] = await ctx.emit('tools/pre-execute', execFor('read', {}), nextAllow);
  assert.deepEqual(result, { kind: 'allow-from-next' });
  assert.match(ctx.warnings.join('\n'), /harness unavailable/i);
});

test('a harness failure denies in enforce mode', async () => {
  const ctx = fakeCtx();
  wire(ctx, settings({ mode: 'enforce' }), depsFor(async () => { throw new Error('worker down'); }, ctx));
  const [result] = await ctx.emit('tools/pre-execute', execFor('read', {}), nextAllow);
  assert.equal(result.kind, 'deny');
  assert.match(result.reason, /harness unavailable/i);
});

test('a harness failure denies when one gate is enforced under global shadow (P5)', async () => {
  const ctx = fakeCtx();
  // enforceGates empty: the deny must come from the gates table alone (New-6).
  wire(ctx, settings({ enforceGates: [], gates: { merge_guard_pre: 'enforce' } }),
    depsFor(async () => { throw new Error('worker down'); }, ctx));
  const [result] = await ctx.emit('tools/pre-execute', execFor('read', {}), nextAllow);
  assert.equal(result.kind, 'deny');
  assert.match(result.reason, /harness unavailable/i);
});

test('post-execute attaches injected context', async () => {
  const ctx = fakeCtx();
  wire(ctx, settings(), depsFor(async () => envelope([
    { kind: 'inject', text: 'remember the handoff', target: 'step', source: 'pact' },
  ]), ctx));
  const [result] = await ctx.emit('tools/post-execute', execFor('edit', {}), { isError: false }, nextAllow);
  assert.equal(result.kind, 'accept');
  assert.equal(result.additionalContexts.length, 1);
  assert.equal(result.additionalContexts[0].content[0].text, 'remember the handoff');
});

test('post-execute renders a notify directive as injected context (ui.notify)', async () => {
  const ctx = fakeCtx();
  wire(ctx, settings(), depsFor(async () => envelope([
    { kind: 'notify', level: 'info', text: 'handoff received' },
  ]), ctx));
  const [result] = await ctx.emit('tools/post-execute', execFor('edit', {}), { isError: false }, nextAllow);
  assert.equal(result.kind, 'accept');
  assert.equal(result.additionalContexts.length, 1);
  assert.equal(result.additionalContexts[0].content[0].text, 'handoff received');
});

test('post-execute can block with corrective feedback', async () => {
  const ctx = fakeCtx();
  wire(ctx, settings({ mode: 'enforce' }), depsFor(async () => envelope([
    { kind: 'block', reason: 'finish the handoff first', gate: 'handoff_ordering_gate' },
  ]), ctx));
  const [result] = await ctx.emit('tools/post-execute', execFor('bash', {}), { isError: false }, nextAllow);
  assert.equal(result.kind, 'block');
  assert.equal(result.feedback[0].text, 'finish the handoff first');
});

test('prompt-time context enters the step', async () => {
  const ctx = fakeCtx();
  wire(ctx, settings(), depsFor(async () => envelope([
    { kind: 'inject', text: 'bootstrap first', target: 'user', source: 'pact' },
  ]), ctx));
  const payload = { agent: { session: { id: 's', header: { cwd: '/tmp' } } }, messages: [{ content: [] }], turn: 1, step: 1 };
  const [result] = await ctx.emit('agent/pre-step', payload, nextAllow);
  assert.equal(result.kind, 'enter');
  assert.equal(result.messages.length, 2);
  assert.equal(result.messages[1].content[0].text, 'bootstrap first');
});

test('an enforced prompt-time refusal rejects the step', async () => {
  const ctx = fakeCtx();
  wire(ctx, settings({ mode: 'enforce' }), depsFor(async () => envelope([
    { kind: 'deny', reason: 'stop', rule: 'bootstrap_gate' },
  ]), ctx));
  const payload = { agent: { session: { id: 's', header: { cwd: '/tmp' } } }, messages: [], turn: 1, step: 1 };
  const [result] = await ctx.emit('agent/pre-step', payload, nextAllow);
  assert.deepEqual(result, { kind: 'reject' });
});

test('session start injects into the agent', async () => {
  const ctx = fakeCtx();
  const injected = [];
  wire(ctx, settings(), depsFor(async () => envelope([
    { kind: 'inject', text: 'welcome to PACT', target: 'user', source: 'pact' },
  ]), ctx));
  const agent = {
    session: { id: 's', header: { cwd: '/tmp' } },
    inject: (message) => injected.push(message),
  };
  await ctx.emit('agent/created', { agent, source: 'startup' });
  assert.equal(injected.length, 2);
  assert.equal(injected[0].content[0].text, 'welcome to PACT');
  assert.match(injected[1].content[0].text, /DSH naming notes/);
});

test('lead activation writes the forge readiness record (G-58 wiring)', async () => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-forge-'));
  const project = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-forge-cwd-'));
  fs.mkdirSync(path.join(project, '.git'), { recursive: true });
  fs.writeFileSync(
    path.join(project, '.git', 'config'),
    '[remote "origin"]\n\turl = git@github.com:o/n.git\n',
  );
  const calls = [];
  const forge = {
    pluginVersion: '9.9.9',
    repositoryFromRemote: () => ({ forge: 'github', host: 'github.com', owner: 'o', name: 'n' }),
    readiness: async (repository, signal) => {
      calls.push({ repository, signal });
      return { state: 'ready', message: 'ok' };
    },
  };
  try {
    const ctx = fakeCtx({ forge });
    const agent = {
      session: { id: 's', header: { cwd: project } },
      name: 'lead',
      inject: () => {},
    };
    wire(ctx, settings({ stateRoot }), depsFor(async () => envelope([]), ctx));
    await ctx.emit('agent/created', { agent, source: 'startup' });

    const file = path.join(stateRoot, 'pact-harness', 'forge-readiness.json');
    const deadline = Date.now() + 3000;
    while (!fs.existsSync(file) && Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 10));
    }
    assert.equal(fs.existsSync(file), true, 'the lead activation must write the forge record');
    const record = JSON.parse(fs.readFileSync(file, 'utf8'));
    assert.equal(record.status, 'ready');
    assert.equal(record.service.pluginVersion, '9.9.9');
    assert.deepEqual(record.repository, {
      forge: 'github',
      host: 'github.com',
      owner: 'o',
      name: 'n',
    });
    assert.equal(calls.length, 1);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
    fs.rmSync(project, { recursive: true, force: true });
  }
});

test('a teammate activation writes no forge record (one-writer gate, G-58)', async () => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-forge-tm-'));
  const project = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-forge-tm-cwd-'));
  fs.mkdirSync(path.join(project, '.git'), { recursive: true });
  fs.writeFileSync(
    path.join(project, '.git', 'config'),
    '[remote "origin"]\n\turl = git@github.com:o/n.git\n',
  );
  const calls = [];
  const forge = {
    pluginVersion: '9.9.9',
    repositoryFromRemote: () => ({ forge: 'github', host: 'github.com', owner: 'o', name: 'n' }),
    readiness: async (repository) => {
      calls.push(repository);
      return { state: 'ready', message: 'ok' };
    },
  };
  try {
    const ctx = fakeCtx({ forge });
    const agent = {
      session: { id: 's', header: { cwd: project } },
      name: 'architect',
      parentSessionId: 'parent-1',
      inject: () => {},
    };
    wire(ctx, settings({ stateRoot }), depsFor(async () => envelope([]), ctx));
    await ctx.emit('agent/created', { agent, source: 'startup' });
    // The probe is fire-and-forget, so give a wrong (teammate) writer time to
    // appear before asserting the negative.
    await new Promise((resolve) => setTimeout(resolve, 150));
    assert.equal(
      fs.existsSync(path.join(stateRoot, 'pact-harness', 'forge-readiness.json')),
      false,
      'a teammate activation must not write the lead-only forge record',
    );
    assert.deepEqual(calls, []);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
    fs.rmSync(project, { recursive: true, force: true });
  }
});

test('a lead activation with no reported cwd degrades to repository-unknown (S7)', async () => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-forge-s7-'));
  const remoteCalls = [];
  let readinessCalls = 0;
  const forge = {
    pluginVersion: '9.9.9',
    repositoryFromRemote: (url) => {
      remoteCalls.push(url);
      return { forge: 'github', host: 'github.com', owner: 'o', name: 'n' };
    },
    readiness: async () => {
      readinessCalls += 1;
      return { state: 'ready', message: 'ok' };
    },
  };
  try {
    const ctx = fakeCtx({ forge });
    // The app's own process.cwd() is a checkout, but the session reported no
    // cwd; attributing the host's repo would be a guess (events.cwdOf falls
    // back to process.cwd(), which this handler deliberately does not use).
    const agent = { session: { id: 's', header: {} }, name: 'lead', inject: () => {} };
    wire(ctx, settings({ stateRoot }), depsFor(async () => envelope([]), ctx));
    await ctx.emit('agent/created', { agent, source: 'startup' });

    const file = path.join(stateRoot, 'pact-harness', 'forge-readiness.json');
    const deadline = Date.now() + 3000;
    while (!fs.existsSync(file) && Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 10));
    }
    assert.equal(fs.existsSync(file), true, 'the probe must still write a record');
    const record = JSON.parse(fs.readFileSync(file, 'utf8'));
    assert.equal(record.status, 'not-applicable');
    assert.equal(record.detail, 'repository-unknown');
    assert.deepEqual(remoteCalls, []);
    assert.equal(readinessCalls, 0);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('an off gate drops its session.start directive at the agent/created sink (A11)', async () => {
  const ctx = fakeCtx();
  const injected = [];
  wire(ctx, settings({ gates: { bootstrap_gate: 'off' } }), depsFor(async () => envelope([
    { kind: 'inject', text: 'bootstrap first', gate: 'bootstrap_gate' },
    { kind: 'notify', level: 'warning', text: 'pin is stale', gate: 'bootstrap_gate' },
  ]), ctx));
  const agent = {
    session: { id: 's', header: { cwd: '/tmp' } },
    inject: (message) => injected.push(message),
  };
  await ctx.emit('agent/created', { agent, source: 'startup' });
  // Only the lead's naming map survives: the off gate's inject and notify are
  // dropped at this sink too, which previously rendered them unfiltered.
  assert.equal(injected.length, 1);
  assert.match(injected[0].content[0].text, /DSH naming notes/);
});

test('the lead naming notes carry the host lead address (G-29)', async () => {
  // The compiled platform note reaches the orchestrator; this bridge-side mirror
  // keeps the mapping in the lead's role-message channel even when the installed
  // playbook predates the compiled note.
  const ctx = fakeCtx();
  const injected = [];
  wire(ctx, settings(), depsFor(async () => envelope([]), ctx));
  const agent = {
    session: { id: 's', header: { cwd: '/tmp' } },
    inject: (message) => injected.push(message),
  };
  await ctx.emit('agent/created', { agent, source: 'startup' });
  const naming = injected
    .map((message) => message.content[0].text)
    .find((text) => /DSH naming notes/.test(text));
  assert.ok(naming, 'the lead receives the naming notes');
  assert.match(naming, /addressable as `lead`/);
  assert.match(naming, /root agent name/);
  assert.match(naming, /`team-lead`\/`main`/);
  assert.match(naming, /\{lead_address\}/);
  assert.match(naming, /send to `lead`/);
});

test('a harness failure at session start injects a visible message (P5)', async () => {
  const ctx = fakeCtx();
  const injected = [];
  // enforceGates is empty so the gates-table entry is what enables the deny when
  // the branch works (New-6). This test covers the session.start RENDERING path:
  // a visible message is injected either way, because ask()'s notify fallback
  // carries the same text; the pre-execute P5 test is the discriminating one.
  wire(ctx, settings({ enforceGates: [], gates: { merge_guard_pre: 'enforce' } }),
    depsFor(async () => { throw new Error('worker down'); }, ctx));
  const agent = {
    session: { id: 's', header: { cwd: '/tmp' } },
    inject: (message) => injected.push(message),
  };
  await ctx.emit('agent/created', { agent, source: 'startup' });
  // The P5 denial is an injected message, not a dropped directive; the lead's
  // naming map still follows it.
  assert.ok(injected.length >= 2);
  assert.match(injected[0].content[0].text, /PACT harness unavailable/);
  assert.ok(injected.some((message) => /DSH naming notes/.test(message.content[0].text)));
});

test('the lead selects the shared task board when the host offers it', async () => {
  const calls = [];
  const agentTeams = {
    isEnabled: () => false,
    setEnabled: async (agent, enabled) => calls.push([agent, enabled]),
  };
  const ctx = fakeCtx({ agentTeams });
  wire(ctx, settings(), depsFor(async () => envelope([]), ctx));
  const agent = {
    session: { id: 's', header: { cwd: '/tmp' } },
    inject: () => {},
  };
  await ctx.emit('agent/created', { agent, source: 'startup' });
  assert.deepEqual(calls, [[agent, true]]);
});

test('team mode is left alone when team task bridging is off', async () => {
  const calls = [];
  const agentTeams = {
    isEnabled: () => false,
    setEnabled: async (...args) => calls.push(args),
  };
  const ctx = fakeCtx({ agentTeams });
  wire(ctx, settings({ teamTasks: false }), depsFor(async () => envelope([]), ctx));
  await ctx.emit('agent/created', {
    agent: { session: { id: 's', header: { cwd: '/tmp' } }, inject: () => {} },
    source: 'startup',
  });
  assert.deepEqual(calls, []);
});

test('a teammate does not re-select the task board', async () => {
  const calls = [];
  const agentTeams = {
    isEnabled: () => false,
    setEnabled: async (...args) => calls.push(args),
  };
  const ctx = fakeCtx({ agentTeams });
  wire(ctx, settings(), depsFor(async () => envelope([]), ctx));
  await ctx.emit('agent/created', {
    agent: {
      session: { id: 's', header: { cwd: '/tmp' } },
      name: 'architect',
      parentSessionId: 'parent-1',
      inject: () => {},
    },
    source: 'startup',
  });
  assert.deepEqual(calls, []);
});

test('a lead adoption with a lost session_start gets exactly one synthesized start (G-69 wire)', async (t) => {
  requireJournalCli();
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-g69w-'));
  const projectDir = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-g69wp-'));
  t.after(() => {
    fs.rmSync(stateRoot, { recursive: true, force: true });
    fs.rmSync(projectDir, { recursive: true, force: true });
  });
  const sessionId = 'sess-g69-wire-lead';
  const dir = seedCloseEndingJournal(stateRoot, projectDir, sessionId);
  const ctx = fakeCtx();
  const seen = [];
  const deps = depsFor(async (event) => {
    seen.push(event.kind);
    return envelope([]);
  }, ctx);
  wire(ctx, adoptionSettings(stateRoot), deps);

  await ctx.emit('agent/created', {
    agent: { session: { id: sessionId, header: { cwd: projectDir } }, inject: () => {} },
    source: 'resume',
  });

  assert.deepEqual(seen, ['session.start'], 'the SessionStart hook is evaluated before reconciliation');
  const synthesized = adoptedStarts(dir);
  assert.equal(synthesized.length, 1, 'exactly one synthesized start for the adopted lead session');
  assert.equal(synthesized[0].reason, 'adopted-after-close');
  assert.equal(synthesized[0].session_id, sessionId);
});

test('a teammate adoption never synthesizes a start (G-69 wire)', async (t) => {
  requireJournalCli();
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-g69w-'));
  const projectDir = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-g69wp-'));
  t.after(() => {
    fs.rmSync(stateRoot, { recursive: true, force: true });
    fs.rmSync(projectDir, { recursive: true, force: true });
  });
  const sessionId = 'sess-g69-wire-teammate';
  const dir = seedCloseEndingJournal(stateRoot, projectDir, sessionId);
  const ctx = fakeCtx();
  wire(ctx, adoptionSettings(stateRoot), depsFor(async () => envelope([]), ctx));

  await ctx.emit('agent/created', {
    agent: {
      session: { id: sessionId, header: { cwd: projectDir } },
      name: 'architect',
      parentSessionId: 'parent-1',
      inject: () => {},
    },
    source: 'resume',
  });

  assert.equal(adoptedStarts(dir).length, 0, 'a teammate frame is not the adopted lead session');
});

test('the adoption synthesis runs after the session.start hook (G-69 wire)', async (t) => {
  requireJournalCli();
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-g69w-'));
  const projectDir = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-g69wp-'));
  t.after(() => {
    fs.rmSync(stateRoot, { recursive: true, force: true });
    fs.rmSync(projectDir, { recursive: true, force: true });
  });
  const sessionId = 'sess-g69-wire-order';
  const dir = seedCloseEndingJournal(stateRoot, projectDir, sessionId);
  const journalPath = path.join(dir, 'session-journal.jsonl');
  const ctx = fakeCtx();
  wire(ctx, adoptionSettings(stateRoot), depsFor(async (event) => {
    if (event.kind === 'session.start') {
      fs.appendFileSync(
        journalPath,
        JSON.stringify({ v: 1, type: 'session_start', source: 'resume', ts: '2026-12-10T10:00:03Z' }) + '\n',
      );
    }
    return envelope([]);
  }, ctx));

  await ctx.emit('agent/created', {
    agent: { session: { id: sessionId, header: { cwd: projectDir } }, inject: () => {} },
    source: 'resume',
  });

  const starts = readJournalRows(dir).filter((row) => row.type === 'session_start');
  assert.equal(starts.length, 2, 'the seeded start plus the hook-written start');
  assert.equal(
    adoptedStarts(dir).length,
    0,
    'the hook start is visible before reconciliation, so no synthesized start is added',
  );
  assert.equal(starts.at(-1).source, 'resume', 'the hook write is the last lifecycle event');
});

test('turn end refusal steers in enforce mode', async () => {
  const ctx = fakeCtx();
  const steered = [];
  wire(ctx, settings({ mode: 'enforce' }), depsFor(async () => envelope([
    { kind: 'block', reason: 'handoff missing', gate: 'stop_background_gate' },
  ]), ctx));
  const agent = {
    session: { id: 's', header: { cwd: '/tmp' } },
    steer: (message) => steered.push(message),
  };
  await ctx.emit('agent/turn-stopping', { agent, turn: 1 });
  assert.equal(steered.length, 1);
  assert.equal(steered[0].content[0].text, 'handoff missing');
});

test('off mode registers no listeners', () => {
  const ctx = fakeCtx();
  wire(ctx, settings({ mode: 'off' }), depsFor(async () => envelope([]), ctx));
  assert.equal(ctx.listenersFor('tools/pre-execute').length, 0);
  assert.equal(ctx.listenersFor('session/event').length, 0);
});

test('invalid configuration is rejected', () => {
  assert.throws(() => normalizeConfig({ mode: 'sometimes' }), TypeError);
  assert.throws(() => normalizeConfig({ enforceGates: 'merge_guard_pre' }), TypeError);
  assert.throws(() => normalizeConfig({ timeoutMs: 0 }), TypeError);
  // An empty CONFIGURED state root would make every mirror/store path
  // CWD-relative, so it is rejected. An empty PACT_HOME is absent, not empty:
  // the Python resolve_state_root ignores it, and the bridge resolves the same
  // way (the cross-language agreement witness lives in forge_readiness.test.js).
  assert.throws(() => normalizeConfig({ stateRoot: '' }, {}), TypeError);
  assert.equal(
    normalizeConfig({}, { PACT_HOME: '' }).stateRoot,
    path.join(os.homedir(), '.pact'),
  );
  assert.throws(() => normalizeConfig({ stateRoot: '   ' }, {}), TypeError);
});

test('defaults enforce exactly the two command gates', () => {
  const config = normalizeConfig({});
  assert.equal(config.mode, 'shadow');
  assert.deepEqual(config.enforceGates, ['merge_guard_pre', 'git_commit_check']);
});

test('tool events use the canonical vocabulary and normalise file paths', () => {
  const agent = { session: { id: 's', header: { cwd: '/tmp' } } };
  const bash = events.toolEvent('tool.pre', { callId: 'c1', name: 'bash', arguments: { command: 'ls' }, agent }, {});
  assert.equal(bash.tool.canonical, 'Bash');
  assert.equal(bash.tool.native, 'bash');
  assert.equal(bash.tool.input.command, 'ls');

  const editor = events.toolEvent('tool.pre', { callId: 'c2', name: 'str_replace_editor', arguments: { path: '/tmp/a.py' }, agent }, {});
  assert.equal(editor.tool.canonical, 'Edit');
  assert.equal(editor.tool.input.file_path, '/tmp/a.py');

  const spawn = events.toolEvent('tool.pre', { callId: 'c3', name: 'subagent', arguments: { description: 'x', prompt: 'y', name: 'arch' }, agent }, {});
  assert.equal(spawn.kind, 'agent.spawn.pre');
  assert.equal(spawn.payload.name, 'arch');
});

test('AskUserQuestion results carry the canonical answers dict for the hooks', () => {
  const agent = { session: { id: 's', header: { cwd: '/tmp' } } };
  const exec = {
    callId: 'c4',
    name: 'ask_user_question',
    arguments: {
      questions: [
        {
          id: 'q1',
          question: 'Approve merge?',
          options: [{ label: 'Merge PR #3 when green', description: 'Run gh pr merge 3' }],
        },
      ],
    },
    agent,
  };
  const post = events.toolEvent('tool.post', exec, {}, {
    value: { answers: [{ id: 'q1', selected: ['Merge PR #3 when green'] }] },
  });
  assert.equal(post.tool.canonical, 'AskUserQuestion');
  // dsh.py passes dict(event.tool.result) through as the hook frame's
  // tool_response, so merge_guard_post.py needs answers at the top level.
  assert.deepEqual(post.tool.result, {
    answers: { 'Approve merge?': 'Merge PR #3 when green' },
  });

  // Multiple labels selected for one question are joined with ', '.
  const multi = events.toolEvent('tool.post', exec, {}, {
    value: { answers: [{ id: 'q1', selected: ['Merge PR #3 when green', 'Also tag it'] }] },
  });
  assert.deepEqual(multi.tool.result, {
    answers: { 'Approve merge?': 'Merge PR #3 when green, Also tag it' },
  });

  // The failure path keeps the error shape, and other tools keep { value }.
  const failed = events.toolEvent('tool.fail', exec, {}, {
    isError: true,
    error: { message: 'cancelled' },
  });
  assert.equal(failed.tool.result, undefined);
  assert.deepEqual(failed.tool.error, { message: 'cancelled' });
  const bash = events.toolEvent('tool.post', {
    callId: 'c5',
    name: 'bash',
    arguments: { command: 'ls' },
    agent,
  }, {}, { value: { stdout: 'ok' } });
  assert.deepEqual(bash.tool.result, { value: { stdout: 'ok' } });
});

test('a terminal command becomes a canonical Bash call with a synthesised command', () => {
  const agent = { session: { id: 's', header: { cwd: '/tmp' } } };
  const pre = events.toolEvent('tool.pre', {
    callId: 'c6',
    name: 'terminal_send',
    arguments: { sessionId: 't1', text: 'gh pr merge 3 --squash', submit: true },
    agent,
  }, {});
  assert.equal(pre.tool.canonical, 'Bash');
  assert.equal(pre.tool.native, 'terminal_send');
  assert.equal(pre.tool.input.command, 'gh pr merge 3 --squash');
  // The terminal-specific fields are kept, not rewritten: a gate may read them,
  // and the model-facing shape is the host's business.
  assert.equal(pre.tool.input.text, 'gh pr merge 3 --squash');
  assert.equal(pre.tool.input.sessionId, 't1');

  // Origin keys on the native tool name, never on a `text` field: a Bash call
  // carrying one is still Bash, and its command is not overwritten.
  const bash = events.toolEvent('tool.pre', {
    callId: 'c7',
    name: 'bash',
    arguments: { command: 'ls', text: 'decoy' },
    agent,
  }, {});
  assert.equal(bash.tool.canonical, 'Bash');
  assert.equal(bash.tool.native, 'bash');
  assert.equal(bash.tool.input.command, 'ls');
});

test('a staged terminal command is gate-visible as a pending execution (B2)', () => {
  const agent = { session: { id: 's', header: { cwd: '/tmp' } } };
  const staged = events.toolEvent('tool.pre', {
    callId: 'c8',
    name: 'terminal_send',
    arguments: { sessionId: 't1', text: 'git reset --hard', submit: false },
    agent,
  }, {});
  assert.equal(staged.tool.canonical, 'Bash');
  // submit:false stages a pending execution: the next submit runs the text, so
  // it must be gate-visible now or the command bypasses merge_guard_pre.
  assert.equal(staged.tool.input.command, 'git reset --hard');
  assert.equal(staged.tool.input.text, 'git reset --hard');
});

test('a staged force-push reaches the gates as a Bash command', async () => {
  const ctx = fakeCtx();
  const seen = [];
  wire(ctx, settings({ mode: 'enforce' }), depsFor(async (event) => {
    seen.push(event);
    return envelope([{ kind: 'deny', reason: 'force-push needs approval', rule: 'merge_guard_pre' }]);
  }, ctx));
  const exec = {
    callId: 'call-staged',
    name: 'terminal_send',
    arguments: { sessionId: 't1', text: 'git push --force origin main', submit: false },
    agent: { session: { id: 'sess-1', header: { cwd: '/tmp/project' } }, name: 'lead' },
  };
  const [result] = await ctx.emit('tools/pre-execute', exec, nextAllow);
  assert.equal(result.kind, 'deny');
  assert.equal(seen[0].tool.canonical, 'Bash');
  assert.equal(seen[0].tool.input.command, 'git push --force origin main');
});

test('a foreground terminal result carries the canonical Bash response shape', () => {
  const agent = { session: { id: 's', header: { cwd: '/tmp' } } };
  const exec = {
    callId: 'c9',
    name: 'terminal_send',
    arguments: { sessionId: 't1', text: 'gh pr merge 3 --squash', submit: true },
    agent,
  };
  const post = events.toolEvent('tool.post', exec, {}, {
    value: {
      kind: 'foreground',
      viewport: 'Merged pull request #3',
      waitReason: 'inferred_idle',
      sessionStatus: { kind: 'running' },
      truncated: false,
    },
  });
  assert.deepEqual(post.tool.result, {
    stdout: 'Merged pull request #3',
    stderr: '',
    interrupted: false,
  });

  // A plain Bash result keeps the {value} wrapper.
  const bash = events.toolEvent('tool.post', {
    callId: 'c10',
    name: 'bash',
    arguments: { command: 'ls' },
    agent,
  }, {}, { value: { stdout: 'ok' } });
  assert.deepEqual(bash.tool.result, { value: { stdout: 'ok' } });

  // Background/promoted terminal results are dispatches, not completed runs;
  // keeping {value} means merge_guard_post sees no success shape and keeps the
  // consumed token (fail-closed on uncertainty).
  for (const value of [
    { kind: 'background', jobId: 'job-1' },
    { kind: 'promoted', cwd: '/tmp', jobId: 'job-2', timeoutMs: 3000, output: 'ok' },
  ]) {
    const dispatched = events.toolEvent('tool.post', exec, {}, { value });
    assert.deepEqual(dispatched.tool.result, { value });
  }
});

test('a failed terminal command keeps the error shape', () => {
  const agent = { session: { id: 's', header: { cwd: '/tmp' } } };
  const failed = events.toolEvent('tool.fail', {
    callId: 'c11',
    name: 'terminal_send',
    arguments: { sessionId: 't1', text: 'gh pr merge 3', submit: true },
    agent,
  }, {}, { isError: true, error: { message: 'terminal session exited' } });
  assert.equal(failed.tool.result, undefined);
  assert.deepEqual(failed.tool.error, { message: 'terminal session exited' });
});

test('role is derived structurally', () => {
  assert.equal(events.roleOf({}, { session: { id: 's' } }), 'lead');
  assert.equal(events.roleOf({}, { session: { id: 's' }, parentSession: 'p' }), 'teammate');
  const subagents = { rootOf: (agent) => (agent === 'root' ? 'root' : 'other') };
  assert.equal(events.roleOf({ subagents }, 'root'), 'lead');
  assert.equal(events.roleOf({ subagents }, 'child'), 'teammate');
});

test('a DSH subagent session is a teammate even when it is its own tree root', () => {
  const child = {
    name: 'secretary',
    session: { id: 's-child', header: { cwd: '/tmp/project', origin: 'subagent' } },
  };
  // The child session's own runtime can report the child as root of its own
  // subagent tree; header.origin must win over that structural answer.
  const subagents = { rootOf: (agent) => agent };
  assert.equal(events.roleOf({ subagents }, child), 'teammate');
  assert.equal(events.roleOf({}, child), 'teammate');
  // Only the literal 'subagent' origin marks a teammate: a root session with
  // any other origin keeps the structural answer.
  const root = { session: { id: 's-root', header: { cwd: '/tmp/project', origin: 'user' } } };
  assert.equal(events.roleOf({ subagents }, root), 'lead');
  assert.equal(events.roleOf({}, root), 'lead');
});

test('a subagent header produces teammate actor semantics, never the orchestrator type', () => {
  const child = { name: 'secretary', session: { header: { origin: 'subagent' } } };
  assert.deepEqual(events.actorOf({ subagents: { rootOf: (agent) => agent } }, child), {
    role: 'teammate',
    name: 'secretary',
    type: 'secretary',
  });
  const unnamed = { session: { header: { origin: 'subagent' } } };
  assert.deepEqual(events.actorOf({}, unnamed), { role: 'teammate', type: 'pact-teammate' });
  const lead = { name: 'lead', session: { header: { origin: 'user' } } };
  assert.deepEqual(events.actorOf({}, lead), {
    role: 'lead',
    name: 'lead',
    type: 'pact-orchestrator',
  });
});

test('the optional team service is read through ctx.get, never the property', () => {
  const subagents = { rootOf: (agent) => (agent === 'root' ? 'root' : 'other') };
  const services = { subagents };
  const ctx = {
    get(name) {
      return services[name];
    },
  };
  assert.equal(events.roleOf(ctx, 'root'), 'lead');
  assert.equal(events.roleOf(ctx, 'child'), 'teammate');
});

test('a cordis-style property read failure does not break role detection', () => {
  const ctx = {
    get() {
      return undefined;
    },
    get subagents() {
      throw new Error('cannot get property "subagents" without inject');
    },
  };
  assert.equal(events.roleOf(ctx, { session: { id: 's' } }), 'lead');
});

test('event ids are contract-safe', () => {
  const id = events.eventId('session/with spaces:and:colons');
  assert.match(id, /^[A-Za-z0-9][A-Za-z0-9_-]*$/);
  assert.ok(id.length <= 64);
});

function writePlaybook(document) {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-playbook-test-'));
  const target = path.join(directory, 'playbook.json');
  fs.writeFileSync(target, JSON.stringify(document));
  return target;
}

function personaDocument(overrides = {}) {
  return {
    v: 1,
    platform: 'dsh',
    personas: [
      { name: 'pact-orchestrator', body: 'You are the PACT orchestrator.', description: 'x' },
    ],
    platform_notes: 'ToolSearch does not exist here.',
    ...overrides,
  };
}

test('the orchestrator persona becomes a system prompt section', () => {
  const sections = [];
  const ctx = fakeCtx({ systemPrompt: { section: (section) => sections.push(section) } });
  const playbook = writePlaybook(personaDocument());
  const text = registerPersona(ctx, { playbook }, ctx.logger);
  assert.equal(sections.length, 1);
  assert.equal(sections[0].name, 'pact:orchestrator');
  assert.equal(sections[0].order, 0);
  assert.match(sections[0].text, /PACT orchestrator/);
  assert.match(sections[0].text, /ToolSearch does not exist/);
  assert.equal(text, sections[0].text);
});

test('no playbook means no section and no failure', () => {
  const sections = [];
  const ctx = fakeCtx({ systemPrompt: { section: (section) => sections.push(section) } });
  assert.equal(registerPersona(ctx, {}, ctx.logger), null);
  assert.equal(sections.length, 0);
});

test('the persona carries the DSH naming map for PACT prose', () => {
  const sections = [];
  const ctx = fakeCtx({ systemPrompt: { section: (value) => sections.push(value) } });
  const playbook = writePlaybook(personaDocument());
  assert.ok(registerPersona(ctx, { playbook }, ctx.logger));
  const text = sections[0].text;
  assert.match(text, /team_task_create/);
  assert.match(text, /pact_agent/);
  assert.match(text, /pact-<name>/);
  assert.match(text, /pact_task_metadata/);
});

test('a missing system prompt service is reported, not thrown', () => {
  const ctx = fakeCtx({});
  const playbook = writePlaybook(personaDocument());
  assert.equal(registerPersona(ctx, { playbook }, ctx.logger), null);
  assert.match(ctx.warnings.join('\n'), /system prompt service unavailable/);
});

test('a malformed playbook is reported, not thrown', () => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-playbook-bad-'));
  const target = path.join(directory, 'playbook.json');
  fs.writeFileSync(target, '{not json');
  const ctx = fakeCtx({ systemPrompt: { section: () => {} } });
  assert.equal(registerPersona(ctx, { playbook: target }, ctx.logger), null);
  assert.match(ctx.warnings.join('\n'), /cannot read the playbook/);
});

test('a playbook without an orchestrator is reported', () => {
  const ctx = fakeCtx({ systemPrompt: { section: () => {} } });
  const playbook = writePlaybook(personaDocument({ personas: [] }));
  assert.equal(registerPersona(ctx, { playbook }, ctx.logger), null);
  assert.match(ctx.warnings.join('\n'), /no orchestrator persona/);
});

test('loadPlaybook reads a document and rejects a non-object', () => {
  const good = writePlaybook(personaDocument());
  assert.equal(loadPlaybook(good).platform, 'dsh');
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-playbook-arr-'));
  const target = path.join(directory, 'playbook.json');
  fs.writeFileSync(target, '[]');
  assert.throws(() => loadPlaybook(target), /not an object/);
});

test('each injected message has its own identity', async () => {
  // The host helper is preferred; in this process the bare import cannot
  // resolve, so this exercises the fallback -- the path that produced id-less
  // messages and tripped DSH's inbox invariant.
  const factory = await loadMessageFactory({ warn() {} });
  const first = factory('one');
  const second = factory('one');
  assert.equal(typeof first.id, 'string');
  assert.ok(first.id.length > 0);
  assert.notEqual(first.id, second.id);
  assert.equal(first.role, 'user');
  assert.equal(first.content[0].text, 'one');
});

test('the playbook path is part of the resolved config', () => {
  const config = normalizeConfig({ playbook: '/tmp/p.json' }, {});
  assert.equal(config.playbook, '/tmp/p.json');
});

function agentServices() {
  const registered = [];
  const activations = [];
  const tools = { register: (definition) => registered.push(definition) };
  const subagents = {
    startActivation: async (spec) => {
      activations.push(spec);
      return { name: spec.name, childId: 'child-1' };
    },
  };
  const defineTool = (options) => options;
  return { registered, activations, tools, subagents, defineTool };
}

test('pact_agent turns a persona name into a child label', async () => {
  const services = agentServices();
  const ctx = fakeCtx({ tools: services.tools, subagents: services.subagents });
  const count = await registerPactAgent(ctx, {}, ctx.logger, { defineTool: services.defineTool });
  assert.equal(count, 1);
  assert.equal(services.registered[0].name, 'pact_agent');
  const value = await services.registered[0].execute(
    { subagent_type: 'pact-architect', prompt: 'design the data model' },
    { agent: { id: 'lead' }, signal: 'sig' },
  );
  assert.equal(services.activations.length, 1);
  const spec = services.activations[0];
  assert.equal(spec.provider, 'spawn');
  assert.equal(spec.label, 'architect');
  assert.equal(spec.name, 'architect');
  assert.equal(spec.delivery, 'parent');
  assert.equal(spec.prompt[0].text, 'design the data model');
  assert.equal(value.name, 'architect');
  assert.equal(value.child_id, 'child-1');
});

test('pact_agent honours an explicit short name and a configured provider', async () => {
  const services = agentServices();
  const ctx = fakeCtx({ tools: services.tools, subagents: services.subagents });
  await registerPactAgent(ctx, { subagentProvider: 'fork' }, ctx.logger, {
    defineTool: services.defineTool,
  });
  await services.registered[0].execute(
    { subagent_type: 'pact-qa-engineer', name: 'qa', prompt: 'test it' },
    { agent: {}, signal: 's' },
  );
  assert.equal(services.activations[0].provider, 'fork');
  assert.equal(services.activations[0].name, 'qa');
});

test('pact_agent refuses without a calling agent', async () => {
  const services = agentServices();
  const ctx = fakeCtx({ tools: services.tools, subagents: services.subagents });
  await registerPactAgent(ctx, {}, ctx.logger, { defineTool: services.defineTool });
  await assert.rejects(
    services.registered[0].execute({ subagent_type: 'pact-architect', prompt: 'x' }, {}),
    /no calling agent/,
  );
});

test('pact_agent is skipped when a service is absent', async () => {
  const ctx = fakeCtx({ tools: undefined, subagents: undefined });
  assert.equal(await registerPactAgent(ctx, {}, ctx.logger, {}), 0);
});

test('pact_agent registers without the tool DSL package', async () => {
  const services = agentServices();
  const ctx = fakeCtx({ tools: services.tools, subagents: services.subagents });
  // No injected defineTool: the definition is built directly, because a global
  // DSH install does not guarantee the DSL package is resolvable.
  assert.equal(await registerPactAgent(ctx, {}, ctx.logger, {}), 1);
  assert.equal(services.registered.length, 1);
  assert.equal(services.registered[0].name, 'pact_agent');
  assert.equal(services.registered[0].parameters.required.includes('subagent_type'), true);
});

test('the configured subagent provider defaults to spawn', () => {
  assert.equal(normalizeConfig({}, {}).subagentProvider, 'spawn');
  assert.equal(normalizeConfig({ subagentProvider: 'fork' }, {}).subagentProvider, 'fork');
});

function commandDocument() {
  return {
    v: 1,
    platform: 'dsh',
    personas: [],
    commands: [
      {
        name: 'pact-orchestrate',
        description: 'Delegate a task to PACT specialists',
        argument_hint: '[implement feature X]',
        body: 'Orchestrate the PACT cycle to address: {arguments}',
        source: 'commands/orchestrate.md',
      },
    ],
  };
}

test('commands are registered with the platform name and hint', () => {
  const registered = [];
  const ctx = fakeCtx({ commands: { register: (definition) => registered.push(definition) } });
  const playbook = writePlaybook(commandDocument());
  const count = registerCommands(ctx, { playbook }, { makeMessage: (text) => ({ text }) }, ctx.logger);
  assert.equal(count, 1);
  assert.equal(registered[0].name, 'pact-orchestrate');
  assert.equal(registered[0].input.hint, '[implement feature X]');
});

test('a command handler injects the body with the user text substituted', async () => {
  const registered = [];
  const ctx = fakeCtx({ commands: { register: (definition) => registered.push(definition) } });
  const playbook = writePlaybook(commandDocument());
  const delivered = [];
  const deps = { makeMessage: (text) => ({ text }) };
  registerCommands(ctx, { playbook }, deps, ctx.logger);
  const result = await registered[0].handler({
    rawInput: 'build authentication',
    agent: { followup: (message) => delivered.push(message) },
  });
  assert.equal(result.kind, 'success');
  assert.equal(delivered.length, 1);
  assert.match(delivered[0].text, /build authentication/);
  assert.ok(!delivered[0].text.includes('{arguments}'));
});

test('a missing command service is a warning, not a failure', () => {
  const ctx = fakeCtx({});
  const playbook = writePlaybook(commandDocument());
  assert.equal(registerCommands(ctx, { playbook }, { makeMessage: () => ({}) }, ctx.logger), 0);
  assert.match(ctx.warnings.join('\n'), /command service unavailable/);
});

test('DSH session ids are stripped so PACT mints a unique team name', () => {
  assert.equal(
    events.sessionIdOf({ session: { id: 'session-a5b488cd-645c-488f-a040-769eb75243cf' } }),
    'a5b488cd-645c-488f-a040-769eb75243cf',
  );
  assert.equal(events.teamNameForSession('a5b488cd-645c'), 'session-a5b488cd');
  assert.equal(events.teamNameForSession('session-a5b488cd-645c'), 'session-a5b488cd');
  assert.notEqual(
    events.teamNameForSession('a5b488cd-645c'),
    events.teamNameForSession('99999999-645c'),
  );
});

test('the team mirror writes the roster and the secretary inbox witness', () => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-team-'));
  const teamName = 'session-a5b488cd';
  team.ensureTeam(stateRoot, { teamName, sessionId: 'a5b488cd-645c', cwd: '/tmp/project' });
  team.recordMember(stateRoot, {
    teamName,
    sessionId: 'a5b488cd-645c',
    cwd: '/tmp/project',
    name: 'secretary',
    agentType: 'pact-secretary',
  });
  const directory = path.join(stateRoot, 'teams', teamName);
  const config = JSON.parse(fs.readFileSync(path.join(directory, 'config.json'), 'utf8'));
  assert.equal(config.name, teamName);
  assert.equal(config.leadSessionId, 'a5b488cd-645c');
  assert.deepEqual(
    config.members.map((member) => member.name),
    ['team-lead', 'secretary'],
  );
  assert.equal(
    config.members.find((member) => member.name === 'secretary').agentType,
    'pact-secretary',
  );
  assert.ok(fs.existsSync(path.join(directory, 'inboxes', 'secretary.json')));

  // Idempotent: a second observation must not duplicate the member.
  team.recordMember(stateRoot, { teamName, name: 'secretary', sessionId: 'a5b488cd-645c' });
  const again = JSON.parse(fs.readFileSync(path.join(directory, 'config.json'), 'utf8'));
  assert.equal(again.members.length, 2);
});

test('the team mirror refuses an empty state root instead of building a relative path', () => {
  assert.equal(team.teamDirectory('', 'session-x'), undefined);
  assert.equal(team.teamDirectory('   ', 'session-x'), undefined);
  assert.equal(
    team.ensureTeam(undefined, { teamName: 'session-x', sessionId: 's', cwd: '/tmp' }),
    undefined,
  );
  assert.equal(
    team.recordMember('', {
      teamName: 'session-x',
      sessionId: 's',
      cwd: '/tmp',
      name: 'architect',
      agentType: 'pact-architect',
    }),
    undefined,
  );
  assert.equal(team.readTeam('', 'session-x'), undefined);
});

test('a mirror call with no state root never writes a CWD-relative team', async () => {
  const previous = process.cwd();
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-cwd-'));
  process.chdir(scratch);
  try {
    const services = agentServices();
    const ctx = fakeCtx({ tools: services.tools, subagents: services.subagents });
    await registerPactAgent(ctx, {}, ctx.logger, { defineTool: services.defineTool });
    // The tool must still work when the optional mirror cannot be written.
    const value = await services.registered[0].execute(
      { subagent_type: 'pact-architect', prompt: 'design it' },
      { agent: { id: 'lead' }, signal: 's' },
    );
    assert.equal(value.name, 'architect');
    assert.match(ctx.warnings.join('\n'), /no state root configured/);
    assert.equal(fs.existsSync(path.join(scratch, 'teams')), false);
  } finally {
    process.chdir(previous);
    fs.rmSync(scratch, { recursive: true, force: true });
  }
});

test('command bodies are exposed as model-invocable skills', async () => {
  const providers = [];
  const ctx = fakeCtx({ skills: { registerProvider: (factory) => providers.push(factory()) } });
  const playbook = writePlaybook({
    v: 1,
    platform: 'dsh',
    personas: [],
    skills: [],
    commands: [
      {
        name: 'pact-bootstrap',
        description: 'Session-start ritual',
        argument_hint: '',
        body: '---\ndescription: ritual\n---\n\n# Session-Start Ritual\nDo the ritual.\n',
        source: 'commands/bootstrap.md',
      },
    ],
  });
  const count = registerSkills(ctx, { playbook }, ctx.logger);
  assert.equal(count, 1);
  const candidates = await providers[0].list({});
  assert.equal(candidates.length, 1);
  assert.equal(candidates[0].name, 'pact-bootstrap');
  assert.equal(candidates[0].locator.kind, 'pact-command');
  const definition = await providers[0].get(candidates[0]);
  assert.match(definition.content, /# Session-Start Ritual/);
  assert.ok(!definition.content.includes('name: ritual'));
});

test('frontmatter is stripped from a skill body', () => {
  assert.equal(stripFrontmatter('---\nname: x\n---\n\nBody\n'), '\nBody\n');
  assert.equal(stripFrontmatter('no frontmatter'), 'no frontmatter');
  assert.equal(stripFrontmatter('---\nunclosed'), '---\nunclosed');
});

test('personas match on the bare and prefixed spelling', () => {
  const playbook = { personas: [{ name: 'pact-architect', body: 'design' }] };
  assert.equal(findPersona(playbook, 'architect').name, 'pact-architect');
  assert.equal(findPersona(playbook, 'pact-architect').name, 'pact-architect');
  assert.equal(findPersona(playbook, 'unknown'), undefined);
  assert.equal(findPersona({}, 'architect'), undefined);
});

function skillDocument(directory) {
  return {
    v: 1,
    platform: 'dsh',
    personas: [],
    commands: [],
    skills: [
      {
        name: 'pact-memory',
        description: 'Persistent memory for PACT agents.',
        path: directory,
        source: 'skills/pact-memory/SKILL.md',
      },
    ],
  };
}

test('skills are registered as a zero-copy provider', async () => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-skill-'));
  fs.writeFileSync(
    path.join(directory, 'SKILL.md'),
    '---\nname: pact-memory\ndescription: memory\n---\n\n# Memory\nBody here.\n',
  );
  const providers = [];
  const ctx = fakeCtx({ skills: { registerProvider: (factory) => providers.push(factory()) } });
  const playbook = writePlaybook(skillDocument(directory));
  const count = registerSkills(ctx, { playbook }, ctx.logger);
  assert.equal(count, 1);
  assert.equal(providers.length, 1);
  assert.equal(providers[0].name, 'pact');

  const candidates = await providers[0].list({});
  assert.equal(candidates.length, 1);
  assert.equal(candidates[0].name, 'pact-memory');
  assert.equal(candidates[0].rank, 300);
  assert.equal(candidates[0].provider, 'pact');
  assert.equal(candidates[0].resourceBase.kind, 'directory');

  const definition = await providers[0].get(candidates[0]);
  assert.match(definition.content, /# Memory/);
  assert.ok(!definition.content.includes('name: pact-memory'));
  assert.equal(definition.provider, 'pact');
});

test('a missing skill service is a warning, not a failure', () => {
  const ctx = fakeCtx({});
  const playbook = writePlaybook(skillDocument('/tmp/x'));
  assert.equal(registerSkills(ctx, { playbook }, ctx.logger), 0);
  assert.match(ctx.warnings.join('\n'), /skill service unavailable/);
});

test('a teammate agent receives its specialist persona on creation', async () => {
  const ctx = fakeCtx({});
  const injected = [];
  const deps = depsFor(async () => envelope([]), ctx);
  const playbook = writePlaybook({
    v: 1,
    platform: 'dsh',
    personas: [{ name: 'pact-architect', body: 'You design systems.' }],
    commands: [],
    skills: [],
  });
  deps.playbook = loadPlaybook(playbook);
  wire(ctx, settings(), deps);
  await ctx.emit('agent/created', {
    agent: {
      session: { id: 's', header: { cwd: '/tmp' } },
      name: 'architect',
      parentSession: 'parent-1',
      inject: (message) => injected.push(message),
    },
    source: 'startup',
  });
  const texts = injected.map((message) => message.content[0].text);
  assert.ok(texts.some((text) => text.includes('PACT ROLE (pact-architect)')));
  assert.ok(texts.some((text) => text.includes('You design systems.')));
});

test('the lead agent receives the naming map but no specialist persona', async () => {
  const ctx = fakeCtx({});
  const injected = [];
  const deps = depsFor(async () => envelope([]), ctx);
  deps.playbook = { personas: [{ name: 'pact-architect', body: 'You design systems.' }] };
  wire(ctx, settings(), deps);
  await ctx.emit('agent/created', {
    agent: {
      session: { id: 's', header: { cwd: '/tmp' } },
      name: 'architect',
      inject: (message) => injected.push(message),
    },
    source: 'startup',
  });
  assert.equal(injected.length, 1);
  assert.match(injected[0].content[0].text, /DSH naming notes/);
  assert.ok(!injected[0].content[0].text.includes('PACT ROLE (pact-architect)'));
});

test('a DSH subagent session is not mirrored into a child-derived team', async () => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-mirror-child-'));
  const ctx = fakeCtx({});
  const deps = depsFor(async () => envelope([]), ctx);
  wire(ctx, settings({ stateRoot }), deps);

  const leadSession = 'bbbbbbbb-1111-2222-3333-444444444444';
  const leadTeam = events.teamNameForSession(leadSession);
  team.ensureTeam(stateRoot, { teamName: leadTeam, sessionId: leadSession, cwd: '/tmp/project' });
  const leadBefore = team.readTeam(stateRoot, leadTeam);

  const childSession = 'aaaaaaaa-1111-2222-3333-444444444444';
  await ctx.emit('agent/created', {
    agent: {
      session: {
        id: 'session-' + childSession,
        header: { cwd: '/tmp/project', origin: 'subagent' },
      },
      name: 'secretary',
      inject: () => {},
    },
    source: 'startup',
  });

  const childTeam = events.teamNameForSession(childSession);
  assert.equal(team.readTeam(stateRoot, childTeam), undefined);
  assert.equal(fs.existsSync(path.join(stateRoot, 'teams', childTeam)), false);
  // Real membership is recorded by pact_agent.execute under the lead team;
  // the child event must leave that mirror untouched.
  assert.deepEqual(team.readTeam(stateRoot, leadTeam), leadBefore);

  // Non-subagent teammates keep the existing behavior: they still mirror into
  // their own session-derived team.
  const otherSession = 'dddddddd-1111-2222-3333-444444444444';
  await ctx.emit('agent/created', {
    agent: {
      session: { id: 'session-' + otherSession, header: { cwd: '/tmp/project' } },
      name: 'architect',
      parentSessionId: leadSession,
      inject: () => {},
    },
    source: 'startup',
  });
  const otherConfig = team.readTeam(stateRoot, events.teamNameForSession(otherSession));
  assert.ok(otherConfig);
  assert.deepEqual(otherConfig.members.map((member) => member.name), ['team-lead', 'architect']);
  fs.rmSync(stateRoot, { recursive: true, force: true });
});

test('a lead agent with no subagent origin still mirrors its session team', async () => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-mirror-lead-'));
  const ctx = fakeCtx({});
  const deps = depsFor(async () => envelope([]), ctx);
  wire(ctx, settings({ stateRoot }), deps);

  const sessionId = 'cccccccc-1111-2222-3333-444444444444';
  await ctx.emit('agent/created', {
    agent: {
      session: { id: 'session-' + sessionId, header: { cwd: '/tmp/project' } },
      name: 'lead',
      inject: () => {},
    },
    source: 'startup',
  });

  const config = team.readTeam(stateRoot, events.teamNameForSession(sessionId));
  assert.ok(config);
  assert.equal(config.leadSessionId, sessionId);
  assert.deepEqual(config.members.map((member) => member.name), ['team-lead']);
  fs.rmSync(stateRoot, { recursive: true, force: true });
});

test('lead activation backfills a mirror for pre-existing board tasks', async () => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-task-backfill-'));
  const sessionId = 'eeeeeeee-1111-2222-3333-444444444444';
  const teamName = events.teamNameForSession(sessionId);
  const calls = [];
  const agentTeams = {
    isEnabled: () => true,
    setEnabled: async () => {},
    listTasks: () => [
      {
        id: 'task-1',
        revision: 2,
        subject: 'old task',
        description: 'still running',
        status: 'in_progress',
        ownerName: 'architect',
        blockedBy: [],
        writeScopes: [],
      },
      {
        id: 'task-2',
        revision: 5,
        subject: 'finished task',
        description: 'already done',
        status: 'completed',
        ownerName: 'architect',
        blockedBy: [],
        writeScopes: [],
      },
      {
        id: 'task-3',
        revision: 1,
        subject: 'finished without a handoff',
        description: 'nothing to reconcile',
        status: 'completed',
        ownerName: 'architect',
        blockedBy: [],
        writeScopes: [],
      },
    ],
  };
  // A handoff already on disk must survive the backfill rewrite.
  tasks.writeTaskFile(
    stateRoot,
    teamName,
    tasks.canonicalTask(
      { id: 'task-2', subject: 'finished task', status: 'completed', owner: 'architect', revision: 4 },
      { handoff: { produced: 'earlier' } },
    ),
  );
  const ctx = fakeCtx({ agentTeams });
  wire(ctx, settings({ stateRoot }), depsFor(async (event) => {
    calls.push(event);
    return envelope([]);
  }, ctx));

  await ctx.emit('agent/created', {
    agent: {
      session: { id: 'session-' + sessionId, header: { cwd: '/tmp/project' } },
      name: 'lead',
      inject: () => {},
    },
    source: 'startup',
  });

  const running = tasks.readTaskFile(stateRoot, teamName, 'task-1');
  assert.equal(running.status, 'in_progress');
  assert.equal(running.owner, 'architect');
  const finished = tasks.readTaskFile(stateRoot, teamName, 'task-2');
  assert.equal(finished.status, 'completed');
  assert.equal(finished.metadata.handoff.produced, 'earlier');
  // Reconciliation: a completed task that carries a handoff re-dispatches once
  // (the earlier fire-and-forget dispatch may have been lost), while the
  // in-progress task and a completion without a handoff do not.
  assert.equal(calls.filter((event) => event.kind === 'task.completed').length, 1);
  fs.rmSync(stateRoot, { recursive: true, force: true });
});

test('lead activation defers the reconciliation dispatch until the session context exists (G-34)', async () => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-task-deferral-'));
  const sessionId = 'dddddddd-1111-2222-3333-444444444444';
  const teamName = events.teamNameForSession(sessionId);
  const session = { id: 'session-' + sessionId, header: { cwd: '/tmp/project' } };
  // The path the vendored SessionStart hook persists (state root + project slug +
  // session id); its ABSENCE is what closes the emitter's #917 writability gate.
  const contextFile = path.join(stateRoot, 'pact-sessions', 'project', sessionId, 'pact-session-context.json');
  const order = [];
  let contextSeenAtDispatch = null;
  const agentTeams = {
    isEnabled: () => true,
    setEnabled: async () => {},
    listTasks: () => [
      {
        id: 'task-1',
        revision: 2,
        subject: 'finished task',
        description: 'already done',
        status: 'completed',
        ownerName: 'architect',
        blockedBy: [],
        writeScopes: [],
      },
    ],
  };
  tasks.writeTaskFile(
    stateRoot,
    teamName,
    tasks.canonicalTask(
      { id: 'task-1', subject: 'finished task', status: 'completed', owner: 'architect', revision: 2 },
      { handoff: { produced: 'earlier' } },
    ),
  );
  const ctx = fakeCtx({ agentTeams });
  wire(
    ctx,
    settings({ stateRoot }),
    depsFor(async (event) => {
      order.push(event.kind);
      if (event.kind === 'session.start') {
        // The file the fake SessionStart evaluation writes (this test does not
        // run the real vendored hook; the durability lane exercises that end to
        // end). The dispatch must not ask the emitter before this write.
        fs.mkdirSync(path.dirname(contextFile), { recursive: true });
        fs.writeFileSync(contextFile, JSON.stringify({ team_name: teamName, session_id: sessionId }));
      }
      if (event.kind === 'task.completed') {
        contextSeenAtDispatch = fs.existsSync(contextFile);
        // The real emitter appends its agent_handoff row on this dispatch. The
        // fake evaluation mirrors that so the G-50 verification sees the emit
        // and does not call the retry path; this test is about the deferral
        // ordering, not the retry.
        fs.appendFileSync(
          path.join(path.dirname(contextFile), 'session-journal.jsonl'),
          JSON.stringify({ v: 1, type: 'agent_handoff', agent: 'architect', task_id: 'task-1' }) + '\n',
        );
      }
      return envelope([]);
    }, ctx),
  );

  await ctx.emit('agent/created', { agent: { session, name: 'lead', inject: () => {} }, source: 'startup' });
  await new Promise((resolve) => setImmediate(resolve));

  assert.deepEqual(order, ['session.start', 'task.completed']);
  assert.equal(
    contextSeenAtDispatch,
    true,
    'the reconciliation dispatch must evaluate after SessionStart persisted the context',
  );
  fs.rmSync(stateRoot, { recursive: true, force: true });
});
// ─── P2: per-gate mode table, policy rules, activation record ────────────────

const PLAYBOOK = Object.freeze({
  personas: [{ name: 'pact-architect' }, { name: 'pact-secretary' }, { name: 'pact-orchestrator' }],
});

const sandboxCtx = (mode) => fakeCtx({ sandboxPolicy: { resolve: () => ({ mode }) } });

test('the per-gate table resolves over enforceGates and the global mode (A6)', () => {
  const shadow = settings();
  assert.equal(decisions.modeOf('worktree_guard', shadow), 'shadow');
  assert.equal(decisions.modeOf('merge_guard_pre', shadow), 'enforce');
  assert.equal(decisions.modeOf('worktree_guard', settings({ gates: { worktree_guard: 'enforce' } })), 'enforce');
  assert.equal(decisions.modeOf('merge_guard_pre', settings({ gates: { merge_guard_pre: 'off' } })), 'off');
  assert.equal(
    decisions.modeOf('merge_guard_pre', settings({ mode: 'enforce', gates: { merge_guard_pre: 'off' } })),
    'off',
  );
  assert.equal(decisions.modeOf('anything', settings({ mode: 'enforce' })), 'enforce');
  assert.equal(decisions.modeOf('anything', settings({ mode: 'off' })), 'off');
  assert.equal(decisions.shouldEnforce('merge_guard_pre', shadow), true);
  assert.equal(decisions.shouldEnforce('worktree_guard', shadow), false);
});

test('the gates table is validated at boot (G-20)', () => {
  assert.throws(() => normalizeConfig({ gates: [] }), TypeError);
  assert.throws(() => normalizeConfig({ gates: 'shadow' }), TypeError);
  assert.throws(() => normalizeConfig({ gates: { worktree_guard: 'sometimes' } }), TypeError);
  assert.deepEqual(normalizeConfig({ gates: { worktree_guard: 'enforce' } }).gates, {
    worktree_guard: 'enforce',
  });
  assert.deepEqual(normalizeConfig({}).gates, {});
});

test('an off gate drops its directive at the tool sink without a warning', async () => {
  const ctx = fakeCtx();
  wire(ctx, settings({ gates: { worktree_guard: 'off' } }), depsFor(async () => envelope([
    { kind: 'deny', reason: 'outside the worktree', rule: 'worktree_guard' },
  ]), ctx));
  const [result] = await ctx.emit('tools/pre-execute', execFor('edit', { file_path: '/tmp/a.py' }), nextAllow);
  assert.deepEqual(result, { kind: 'allow-from-next' });
  assert.deepEqual(ctx.warnings, []);
});

test('an off gate drops its decoded inject at the post sink (A11 gate field)', async () => {
  // Production shape: inject/notify/block carry `gate`, never `rule`.
  const ctx = fakeCtx();
  wire(ctx, settings({ gates: { dispatch_gate: 'off' } }), depsFor(async () => envelope([
    { kind: 'inject', text: 'delegate to a specialist', gate: 'dispatch_gate' },
  ]), ctx));
  const [result] = await ctx.emit('tools/post-execute', execFor('edit', {}), { isError: false }, nextAllow);
  assert.deepEqual(result, { kind: 'allow-from-next' });
  assert.deepEqual(ctx.warnings, []);
});

test('an off gate drops its prompt-time directive at the pre-step sink', async () => {
  // Design §5: an off gate's directives are dropped at EVERY render sink. The
  // tool, post and turn-stop sinks had a witness; the pre-step sink did not, so
  // this minimal case closes it: the same off gate carries both a refusal and an
  // injection, and neither may reach the step (and nothing may be logged).
  const ctx = fakeCtx();
  wire(ctx, settings({ gates: { bootstrap_gate: 'off' } }), depsFor(async () => envelope([
    { kind: 'deny', reason: 'stop', rule: 'bootstrap_gate' },
    { kind: 'inject', text: 'read the plan first', gate: 'bootstrap_gate' },
  ]), ctx));
  const payload = { agent: { session: { id: 's', header: { cwd: '/tmp' } } }, messages: [], turn: 1, step: 1 };
  const [result] = await ctx.emit('agent/pre-step', payload, nextAllow);
  assert.deepEqual(result, { kind: 'allow-from-next' });
  assert.deepEqual(ctx.warnings, []);
});

test('the post-execute block path honours the table (lead ruling 5)', async () => {
  const shadowCtx = fakeCtx();
  wire(shadowCtx, settings(), depsFor(async () => envelope([
    { kind: 'block', reason: 'handoff missing', gate: 'handoff_ordering_gate' },
  ]), shadowCtx));
  const [shadowResult] = await shadowCtx.emit('tools/post-execute', execFor('bash', {}), { isError: false }, nextAllow);
  assert.deepEqual(shadowResult, { kind: 'allow-from-next' });
  assert.match(shadowCtx.warnings.join('\n'), /would have blocked the tool result \(handoff_ordering_gate\)/);

  const enforceCtx = fakeCtx();
  wire(enforceCtx, settings({ gates: { handoff_ordering_gate: 'enforce' } }), depsFor(async () => envelope([
    { kind: 'block', reason: 'handoff missing', gate: 'handoff_ordering_gate' },
  ]), enforceCtx));
  const [enforceResult] = await enforceCtx.emit('tools/post-execute', execFor('bash', {}), { isError: false }, nextAllow);
  assert.equal(enforceResult.kind, 'block');
  assert.equal(enforceResult.feedback[0].text, 'handoff missing');
});

test('an off gate cannot block a tool result', async () => {
  const ctx = fakeCtx();
  wire(ctx, settings({ gates: { handoff_ordering_gate: 'off' } }), depsFor(async () => envelope([
    { kind: 'block', reason: 'no', gate: 'handoff_ordering_gate' },
  ]), ctx));
  const [result] = await ctx.emit('tools/post-execute', execFor('bash', {}), { isError: false }, nextAllow);
  assert.deepEqual(result, { kind: 'allow-from-next' });
  assert.deepEqual(ctx.warnings, []);
});

test('turn-stop honours the per-gate table', async () => {
  const shadowCtx = fakeCtx();
  const shadowSteers = [];
  wire(shadowCtx, settings(), depsFor(async () => envelope([
    { kind: 'block', reason: 'jobs running', gate: 'stop_background_gate' },
  ]), shadowCtx));
  const shadowAgent = { session: { id: 's', header: { cwd: '/tmp' } }, steer: (m) => shadowSteers.push(m) };
  await shadowCtx.emit('agent/turn-stopping', { agent: shadowAgent, turn: 1 });
  assert.equal(shadowSteers.length, 0);
  assert.match(shadowCtx.warnings.join('\n'), /would have refused the turn end/);

  const enforceCtx = fakeCtx();
  const steers = [];
  wire(enforceCtx, settings({ gates: { stop_background_gate: 'enforce' } }), depsFor(async () => envelope([
    { kind: 'block', reason: 'jobs running', gate: 'stop_background_gate' },
  ]), enforceCtx));
  const agent = { session: { id: 's', header: { cwd: '/tmp' } }, steer: (m) => steers.push(m) };
  await enforceCtx.emit('agent/turn-stopping', { agent, turn: 1 });
  assert.equal(steers.length, 1);
  assert.equal(steers[0].content[0].text, 'jobs running');

  const offCtx = fakeCtx();
  const offSteers = [];
  wire(offCtx, settings({ gates: { stop_background_gate: 'off' } }), depsFor(async () => envelope([
    { kind: 'block', reason: 'jobs running', gate: 'stop_background_gate' },
  ]), offCtx));
  const offAgent = { session: { id: 's', header: { cwd: '/tmp' } }, steer: (m) => offSteers.push(m) };
  await offCtx.emit('agent/turn-stopping', { agent: offAgent, turn: 1 });
  assert.equal(offSteers.length, 0);
  assert.deepEqual(offCtx.warnings, []);
});

test('run_code_capability denies the transport in enforce mode for every session policy', async () => {
  // A9 as amended: no session policy bounds PTC command execution or network,
  // so enforce refuses the transport regardless of the resolved file policy.
  for (const mode of ['read-only', 'workspace-write', 'danger-full-access']) {
    const ctx = sandboxCtx(mode);
    let evaluations = 0;
    wire(ctx, settings({ mode: 'enforce' }), depsFor(async () => {
      evaluations += 1;
      return envelope([]);
    }, ctx));
    const [result] = await ctx.emit('tools/pre-execute', execFor('run_code', { code: 'x' }), nextAllow);
    assert.equal(result.kind, 'deny', mode + ' must be refused');
    // S1: the policy pre-pass runs BEFORE the hook round.
    assert.equal(evaluations, 0, 'the hook round must not run for a refused transport');
    assert.match(
      result.reason,
      /the PTC transport can execute commands and reach the network with no PACT gate/,
    );
  }

  // A requested sandbox escalation cannot make the channel bounded either.
  const requested = sandboxCtx('workspace-write');
  wire(requested, settings({ mode: 'enforce' }), depsFor(async () => envelope([]), requested));
  const [escalated] = await requested.emit('tools/pre-execute',
    execFor('run_code', { code: 'x', sandbox_permissions: 'danger-full-access' }), nextAllow);
  assert.equal(escalated.kind, 'deny');
  assert.match(escalated.reason, /bounds file writes only/);
});

test('run_code_capability shadows the would-deny and logs it', async () => {
  const ctx = sandboxCtx('workspace-write');
  wire(ctx, settings(), depsFor(async () => envelope([]), ctx));
  const [result] = await ctx.emit('tools/pre-execute', execFor('run_code', { code: 'x' }), nextAllow);
  assert.deepEqual(result, { kind: 'allow-from-next' });
  assert.match(ctx.warnings.join('\n'), /PACT would have denied \(run_code_capability\)/);
  assert.match(ctx.warnings.join('\n'), /PTC transport can execute commands/);
});

test('run_code_capability fails closed when the policy service is unavailable or throws', async () => {
  const missing = fakeCtx();
  wire(missing, settings({ mode: 'enforce' }), depsFor(async () => envelope([]), missing));
  const [a] = await missing.emit('tools/pre-execute', execFor('run_code', {}), nextAllow);
  assert.equal(a.kind, 'deny');
  assert.match(a.reason, /cannot resolve the DSH sandbox policy/);

  const throwing = fakeCtx({ sandboxPolicy: { resolve: () => { throw new Error('boom'); } } });
  wire(throwing, settings({ mode: 'enforce' }), depsFor(async () => envelope([]), throwing));
  const [b] = await throwing.emit('tools/pre-execute', execFor('run_code', {}), nextAllow);
  assert.equal(b.kind, 'deny');
  assert.match(b.reason, /cannot resolve the DSH sandbox policy/);
});

test('an off policy gate skips its rule entirely', async () => {
  const ctx = sandboxCtx('danger-full-access');
  let asked = 0;
  wire(ctx, settings({ mode: 'enforce', gates: { run_code_capability: 'off' } }),
    depsFor(async () => { asked += 1; return envelope([]); }, ctx));
  const [result] = await ctx.emit('tools/pre-execute', execFor('run_code', {}), nextAllow);
  assert.deepEqual(result, { kind: 'allow-from-next' });
  assert.equal(asked, 1);
  assert.deepEqual(ctx.warnings, []);
});

test('a nested execution takes the same gate denial as a direct call', async () => {
  const seen = [];
  const evaluate = async (event) => {
    seen.push(event);
    return envelope([{ kind: 'deny', reason: 'write before the marker is set', rule: 'bootstrap_gate' }]);
  };
  const ctx = fakeCtx();
  wire(ctx, settings({ mode: 'enforce' }), depsFor(evaluate, ctx));

  const [direct] = await ctx.emit('tools/pre-execute',
    execFor('write', { file_path: '/tmp/a' }), nextAllow);
  assert.equal(direct.kind, 'deny');

  const nestedExec = execFor('write', { file_path: '/tmp/a' }, {
    callId: 'call-nested',
    parent: { rootCallId: 'call-root' },
  });
  const [nested] = await ctx.emit('tools/pre-execute', nestedExec, nextAllow);
  assert.equal(nested.kind, 'deny');
  assert.equal(nested.reason, direct.reason);
  assert.equal(seen.length, 2);
  assert.equal(seen[0].tool.is_sub_dispatch, false);
  assert.equal(seen[1].tool.is_sub_dispatch, true);
  assert.equal(seen[1].kind, 'tool.pre');
  // The transport rule is keyed on the transport call, never on a nested call.
  assert.equal(seen[1].tool.native, 'write');
});

function playbookDeps(evaluate, ctx) {
  return depsFor(evaluate, ctx, { playbook: PLAYBOOK });
}

test('native_dispatch denies a native spawn that carries PACT semantics', async () => {
  const cases = [
    ['named', { name: 'arch', prompt: 'do it' }],
    ['preset', { agent_preset: 'pact', prompt: 'do it' }],
    ['role token', { prompt: 'YOUR PACT ROLE: teammate' }],
    ['playbook persona', { prompt: 'You are pact-architect; design it' }],
  ];
  for (const [label, args] of cases) {
    const ctx = fakeCtx();
    wire(ctx, settings({ mode: 'enforce' }), playbookDeps(async () => envelope([]), ctx));
    const [result] = await ctx.emit('tools/pre-execute', execFor('subagent', args), nextAllow);
    assert.equal(result.kind, 'deny', label + ' should be denied');
    assert.match(result.reason, /use pact_agent\(subagent_type=<persona>, name=<short>\)/, label);
  }
});

test('native_dispatch allows the anonymous cold-reviewer lane and pact_agent', async () => {
  const ctx = fakeCtx();
  const asked = [];
  wire(ctx, settings({ mode: 'enforce' }), playbookDeps(async (event) => {
    asked.push(event);
    return envelope([]);
  }, ctx));

  const [anon] = await ctx.emit('tools/pre-execute',
    execFor('subagent', { prompt: 'Review the working diff; no PACT semantics.' }), nextAllow);
  assert.deepEqual(anon, { kind: 'allow-from-next' });

  const [pact] = await ctx.emit('tools/pre-execute',
    execFor('pact_agent', { subagent_type: 'pact-architect', name: 'arch', prompt: 'YOUR PACT ROLE: architect' }),
    nextAllow);
  assert.deepEqual(pact, { kind: 'allow-from-next' });
  // pact_agent is still rostered: the spawn event keeps its native name and the
  // hook round (dispatch_gate) still evaluates it.
  assert.equal(asked.length, 2);
  assert.equal(asked[0].kind, 'agent.spawn.pre');
  assert.equal(asked[0].payload.native, 'subagent');
  assert.equal(asked[1].payload.native, 'pact_agent');
});

test('native_dispatch denies fork, teammate, workflow and ralph even when anonymous', async () => {
  const cases = [
    ['subagent_fork', { prompt: 'x' }],
    ['spawn_teammate', { prompt: 'x' }],
    ['workflow', { script: 'x' }],
    ['ralph', { objective: 'x' }],
  ];
  for (const [native, args] of cases) {
    const ctx = fakeCtx();
    wire(ctx, settings({ mode: 'enforce' }), playbookDeps(async () => envelope([]), ctx));
    const [result] = await ctx.emit('tools/pre-execute', execFor(native, args), nextAllow);
    assert.equal(result.kind, 'deny', native + ' should be denied');
  }
});

test('spawn events carry the native name and the agent preset (A7)', () => {
  const agent = { session: { id: 's', header: { cwd: '/tmp' } } };
  const spawn = events.toolEvent('tool.pre', {
    callId: 'c9',
    name: 'subagent',
    arguments: { name: 'arch', agent_preset: 'pact', prompt: 'p' },
    agent,
  }, {});
  assert.equal(spawn.kind, 'agent.spawn.pre');
  assert.equal(spawn.payload.native, 'subagent');
  assert.equal(spawn.payload.agent_preset, 'pact');

  const pact = events.toolEvent('tool.pre', {
    callId: 'c10',
    name: 'pact_agent',
    arguments: { subagent_type: 'pact-secretary', name: 'secretary', prompt: 'p' },
    agent,
  }, {});
  assert.equal(pact.payload.native, 'pact_agent');
});

test('tool capture, sandbox resolution and vendor modes expose the doctor inputs', () => {
  const ctx = {
    get: (name) => (name === 'tools'
      ? { definitions: () => [{ name: 'edit' }, { name: 'bash' }] }
      : undefined),
  };
  const captured = captureToolCatalog(ctx);
  assert.deepEqual(captured.names, ['bash', 'edit']);
  assert.match(captured.capturedAt, /^\d{4}-\d{2}-\d{2}T/);
  assert.equal(captureToolCatalog({}), null);

  assert.deepEqual(resolveSandboxPolicy({ get: () => undefined }, {}), { error: 'sandboxPolicy unavailable' });
  assert.deepEqual(
    resolveSandboxPolicy({ get: () => ({ resolve: () => ({ mode: 'workspace-write' }) }) }, { agent: {} }),
    { mode: 'workspace-write' },
  );
  assert.deepEqual(vendorModeEnv({ PACT_DISPATCH_VARIETY_MODE: 'warn', PATH: '/bin' }), {
    PACT_DISPATCH_VARIETY_MODE: 'warn',
  });
});

test('the activation-record builder populates the four doctor-facing fields (B2)', () => {
  const ctx = fakeCtx({
    agentTeams: {},
    subagents: {},
    tools: { definitions: () => [{ name: 'edit' }, { name: 'bash' }] },
    sandboxPolicy: {},
  });
  const extras = buildActivationExtras(ctx, normalizeConfig({ gates: { worktree_guard: 'enforce' } }), {
    registration: { persona: true },
    env: { PACT_DISPATCH_VARIETY_MODE: 'warn' },
  });
  assert.deepEqual(extras.gates, { worktree_guard: 'enforce' });
  assert.deepEqual(extras.tools.names, ['bash', 'edit']);
  assert.match(extras.tools.capturedAt, /^\d{4}-\d{2}-\d{2}T/);
  assert.deepEqual(extras.services, {
    agentTeams: true,
    subagents: true,
    tools: true,
    sandboxPolicy: true,
    // C2 (P6-5): the two bundle services are probed, not assumed; this fake
    // context does not mount them. Forge is presence-only for the G-58 row.
    pluginMarket: false,
    pluginManager: false,
    forge: false,
  });
  assert.deepEqual(extras.vendorModes, { PACT_DISPATCH_VARIETY_MODE: 'warn' });
});

test('apply wires the activation-record refresh on agent/created (B2 residual)', async () => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-apply-'));
  const activationFile = path.join(stateRoot, 'pact-harness', 'dsh-activation.json');
  const previousConfigDir = process.env.CLAUDE_CONFIG_DIR;
  const previousHome = process.env.HOME;
  // S4 (cold review): apply() provisions compat-#4 agent memory under the
  // operator's home. Redirect HOME so the suite never writes the developer's
  // real ~/.claude/agent-memory (two seed dirs leaked from this path before).
  const tempHome = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-home-'));
  process.env.HOME = tempHome;
  try {
    const ctx = fakeCtx({ tools: { definitions: () => [{ name: 'bash' }, { name: 'edit' }] } });
    apply(ctx, {
      stateRoot,
      mode: 'shadow',
      enforceGates: [],
      // A real executable that exits immediately keeps the later ask() failure
      // fast and deterministic; this test is about the record wiring.
      python: process.execPath,
    });
    // Flush the registration callbacks that also call record().
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(fs.existsSync(activationFile), true, 'apply writes the initial record');
    fs.rmSync(activationFile, { force: true });
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(fs.existsSync(activationFile), false, 'no pending writer recreates the record');

    const agent = {
      session: { id: 's', header: { cwd: '/tmp' } },
      name: 'lead',
      inject: () => {},
    };
    await ctx.emit('agent/created', { agent, source: 'startup' });
    // This assertion fails if deps.recordActivation is not wired: capturing the
    // tool list alone would leave the record absent.
    assert.equal(fs.existsSync(activationFile), true, 'agent/created refreshes the record');
    const onDisk = JSON.parse(fs.readFileSync(activationFile, 'utf8'));
    assert.deepEqual(onDisk.tools.names, ['bash', 'edit']);
    // S4: provisioning followed the redirected HOME; nothing escaped to the real
    // home's agent-memory tree.
    assert.equal(
      fs.existsSync(
        path.join(tempHome, '.claude', 'agent-memory', 'PACT-pact-orchestrator', 'MEMORY.md'),
      ),
      true,
      'the lead memory is provisioned under the test HOME',
    );
  } finally {
    if (previousConfigDir === undefined) delete process.env.CLAUDE_CONFIG_DIR;
    else process.env.CLAUDE_CONFIG_DIR = previousConfigDir;
    if (previousHome === undefined) delete process.env.HOME;
    else process.env.HOME = previousHome;
    fs.rmSync(tempHome, { recursive: true, force: true });
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('the activation record carries gates, tools, services and vendor modes', () => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-activation-'));
  try {
    recordActivation(normalizeConfig({ stateRoot }), {
      gates: { worktree_guard: 'enforce' },
      tools: { capturedAt: '2026-12-02T00:00:00.000Z', names: ['bash', 'edit'] },
      services: { agentTeams: true, subagents: true, tools: true, sandboxPolicy: false },
      vendorModes: { PACT_DISPATCH_VARIETY_MODE: 'warn' },
    });
    const onDisk = JSON.parse(fs.readFileSync(path.join(stateRoot, 'pact-harness', 'dsh-activation.json'), 'utf8'));
    assert.deepEqual(onDisk.gates, { worktree_guard: 'enforce' });
    assert.deepEqual(onDisk.tools.names, ['bash', 'edit']);
    assert.equal(onDisk.services.agentTeams, true);
    assert.equal(onDisk.services.sandboxPolicy, false);
    assert.equal(onDisk.vendorModes.PACT_DISPATCH_VARIETY_MODE, 'warn');
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('recordActivation and writeForgeReadinessRecord create pact-harness at 0o700 under umask 0002', () => {
  const activationRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-umask-act-'));
  const forgeRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-umask-forge-'));
  const previousUmask = process.umask(0o002);
  try {
    recordActivation(normalizeConfig({ stateRoot: activationRoot }));
    const actDir = path.join(activationRoot, 'pact-harness');
    const actFile = path.join(actDir, 'dsh-activation.json');
    assert.equal(fs.statSync(actDir).mode & 0o777, 0o700);
    assert.equal(fs.statSync(actFile).mode & 0o777, 0o600);

    writeForgeReadinessRecord(forgeRoot, { schemaVersion: 1, ok: true });
    const forgeDir = path.join(forgeRoot, 'pact-harness');
    const forgeFile = path.join(forgeDir, 'forge-readiness.json');
    assert.equal(fs.statSync(forgeDir).mode & 0o777, 0o700);
    assert.equal(fs.statSync(forgeFile).mode & 0o777, 0o600);
  } finally {
    process.umask(previousUmask);
    fs.rmSync(activationRoot, { recursive: true, force: true });
    fs.rmSync(forgeRoot, { recursive: true, force: true });
  }
});

test('recordActivation tightens pre-existing 0o755 dir and 0o644 file atomically with no temp residue', () => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-tighten-'));
  try {
    const actDir = path.join(stateRoot, 'pact-harness');
    const actFile = path.join(actDir, 'dsh-activation.json');
    fs.mkdirSync(actDir, { recursive: true });
    fs.chmodSync(actDir, 0o755);
    fs.writeFileSync(actFile, '{"stale":true}\n');
    fs.chmodSync(actFile, 0o644);
    assert.equal(fs.statSync(actDir).mode & 0o777, 0o755);
    assert.equal(fs.statSync(actFile).mode & 0o777, 0o644);

    recordActivation(normalizeConfig({ stateRoot }), {
      gates: { git_commit_check: 'enforce' },
    });

    assert.equal(fs.statSync(actDir).mode & 0o777, 0o700);
    assert.equal(fs.statSync(actFile).mode & 0o777, 0o600);
    const onDisk = JSON.parse(fs.readFileSync(actFile, 'utf8'));
    assert.equal(onDisk.schemaVersion, 1);
    assert.deepEqual(onDisk.gates, { git_commit_check: 'enforce' });
    assert.deepEqual(fs.readdirSync(actDir), ['dsh-activation.json']);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('writeForgeReadinessRecord tightens pre-existing 0o755 pact-harness dir to 0o700', () => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-forge-tighten-'));
  try {
    const harnessDir = path.join(stateRoot, 'pact-harness');
    fs.mkdirSync(harnessDir, { recursive: true });
    fs.chmodSync(harnessDir, 0o755);
    assert.equal(fs.statSync(harnessDir).mode & 0o777, 0o755);

    const written = writeForgeReadinessRecord(stateRoot, { schemaVersion: 1, ok: true });
    assert.equal(fs.statSync(harnessDir).mode & 0o777, 0o700);
    assert.equal(fs.statSync(written).mode & 0o777, 0o600);
    assert.deepEqual(JSON.parse(fs.readFileSync(written, 'utf8')), { schemaVersion: 1, ok: true });
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('HarnessWorker start tightens pre-existing 0o755 pact-harness dir to 0o700', async () => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-worker-tighten-'));
  const harnessDir = path.join(stateRoot, 'pact-harness');
  const worker = new HarnessWorker({
    stateRoot,
    python: process.execPath,
    startTimeoutMs: 500,
  });
  try {
    fs.mkdirSync(harnessDir, { recursive: true });
    fs.chmodSync(harnessDir, 0o755);
    assert.equal(fs.statSync(harnessDir).mode & 0o777, 0o755);

    await assert.rejects(() => worker.start());
    assert.equal(fs.statSync(harnessDir).mode & 0o777, 0o700);
  } finally {
    worker.stop();
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('R13-N4/R24-C-N4: recordActivation, writeForgeReadinessRecord, and HarnessWorker refuse a symlinked pact-harness dir without writing or chmodding its target', async () => {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-symlink-chmod-'));
  const targetDir = path.join(scratch, 'outside-target');
  const stateRoot = path.join(scratch, 'state-root');
  const harnessLink = path.join(stateRoot, 'pact-harness');
  const worker = new HarnessWorker({
    stateRoot,
    python: process.execPath,
    startTimeoutMs: 500,
  });
  try {
    fs.mkdirSync(targetDir, { recursive: true });
    fs.chmodSync(targetDir, 0o755);
    fs.mkdirSync(stateRoot, { recursive: true });
    fs.symlinkSync(targetDir, harnessLink, 'dir');
    assert.equal(fs.statSync(targetDir).mode & 0o777, 0o755);

    assert.throws(
      () => recordActivation(normalizeConfig({ stateRoot }), { pid: process.pid }),
      /refusing symlinked or non-directory pact-harness path/,
    );
    assert.equal(fs.statSync(targetDir).mode & 0o777, 0o755);
    assert.deepEqual(fs.readdirSync(targetDir), []);

    assert.throws(
      () => writeForgeReadinessRecord(stateRoot, { schemaVersion: 1, ok: true }),
      /refusing symlinked or non-directory pact-harness path/,
    );
    assert.equal(fs.statSync(targetDir).mode & 0o777, 0o755);
    assert.deepEqual(fs.readdirSync(targetDir), []);

    await assert.rejects(
      () => worker.start(),
      /refusing symlinked or non-directory pact-harness path/,
    );
    assert.equal(fs.statSync(targetDir).mode & 0o777, 0o755);
    assert.deepEqual(fs.readdirSync(targetDir), []);
  } finally {
    worker.stop();
    fs.rmSync(scratch, { recursive: true, force: true });
  }
});

test('R24-C-N4: pact-harness refuses dangling symlinks, non-directories, and symlinked activation/forge record targets while preserving 0700/0600 on real dirs', async () => {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-r24-c-n4-'));
  try {
    // 1) Dangling symlink at <stateRoot>/pact-harness is refused cleanly.
    const danglingRoot = path.join(scratch, 'dangling-root');
    fs.mkdirSync(danglingRoot, { recursive: true });
    fs.symlinkSync(path.join(scratch, 'missing-target'), path.join(danglingRoot, 'pact-harness'), 'dir');
    assert.throws(
      () => recordActivation(normalizeConfig({ stateRoot: danglingRoot })),
      /refusing symlinked or non-directory pact-harness path/,
    );
    assert.throws(
      () => writeForgeReadinessRecord(danglingRoot, { schemaVersion: 1, ok: true }),
      /refusing symlinked or non-directory pact-harness path/,
    );
    assert.equal(fs.existsSync(path.join(scratch, 'missing-target')), false);

    // 2) Regular file at <stateRoot>/pact-harness is refused cleanly.
    const fileRoot = path.join(scratch, 'file-root');
    fs.mkdirSync(fileRoot, { recursive: true });
    fs.writeFileSync(path.join(fileRoot, 'pact-harness'), 'not a dir\n');
    assert.throws(
      () => recordActivation(normalizeConfig({ stateRoot: fileRoot })),
      /refusing symlinked or non-directory pact-harness path/,
    );

    // 3) Symlinked destination record file inside a real pact-harness/ dir is refused without touching target.
    const recLinkRoot = path.join(scratch, 'reclink-root');
    const recDir = path.join(recLinkRoot, 'pact-harness');
    const victim = path.join(scratch, 'victim.json');
    fs.mkdirSync(recDir, { recursive: true, mode: 0o700 });
    fs.writeFileSync(victim, '{"victim":true}\n');
    fs.symlinkSync(victim, path.join(recDir, 'dsh-activation.json'));
    fs.symlinkSync(victim, path.join(recDir, 'forge-readiness.json'));
    assert.throws(
      () => recordActivation(normalizeConfig({ stateRoot: recLinkRoot })),
      /refusing symlinked activation record path/,
    );
    assert.throws(
      () => writeForgeReadinessRecord(recLinkRoot, { schemaVersion: 1, ok: true }),
      /refusing symlinked forge readiness record path/,
    );
    assert.equal(fs.readFileSync(victim, 'utf8'), '{"victim":true}\n');

    // 4) Legitimate 0o755 directory is tightened atomically via fchmodSync to 0o700 with 0o600 record,
    //    and rapid back-to-back writeForgeReadinessRecord() calls never collide on O_CREAT|O_EXCL temp names.
    const realRoot = path.join(scratch, 'real-root');
    const realDir = path.join(realRoot, 'pact-harness');
    fs.mkdirSync(realDir, { recursive: true });
    fs.chmodSync(realDir, 0o755);
    recordActivation(normalizeConfig({ stateRoot: realRoot }), { pid: process.pid });
    assert.equal(fs.statSync(realDir).mode & 0o777, 0o700);
    assert.equal(fs.statSync(path.join(realDir, 'dsh-activation.json')).mode & 0o777, 0o600);

    const firstForge = writeForgeReadinessRecord(realRoot, { schemaVersion: 1, seq: 1 });
    const secondForge = writeForgeReadinessRecord(realRoot, { schemaVersion: 1, seq: 2 });
    assert.equal(firstForge, secondForge);
    assert.equal(fs.statSync(secondForge).mode & 0o777, 0o600);
    assert.deepEqual(JSON.parse(fs.readFileSync(secondForge, 'utf8')), { schemaVersion: 1, seq: 2 });
    assert.deepEqual(fs.readdirSync(realDir).sort(), ['dsh-activation.json', 'forge-readiness.json']);
  } finally {
    fs.rmSync(scratch, { recursive: true, force: true });
  }
});

test('R25-C-S3/R26-B1/R26-B2/R26-S1: ensurePrivateHarnessDir refuses writable/special-bit/non-dedicated/HOME/CWD/sticky dirs before spawn without destructive fchmod', async () => {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-r26-neg-'));
  const workers = [];
  const noSpawnPython = '/nonexistent-pact-python-must-not-spawn';
  const previousHome = process.env.HOME;
  const previousCwd = process.cwd();
  try {
    // 1) Pre-existing 0o775 and 0o777 pact-harness dirs are refused across all 3 entrypoints.
    for (const badMode of [0o775, 0o777]) {
      const root = path.join(scratch, `bad-write-${badMode.toString(8)}`);
      const harnessDir = path.join(root, 'pact-harness');
      fs.mkdirSync(harnessDir, { recursive: true });
      fs.chmodSync(harnessDir, badMode);
      assert.equal(fs.statSync(harnessDir).mode & 0o7777, badMode);

      assert.throws(
        () => recordActivation(normalizeConfig({ stateRoot: root }), { pid: process.pid }),
        /refusing group- or world-writable pact-harness directory/,
      );
      assert.throws(
        () => writeForgeReadinessRecord(root, { schemaVersion: 1, ok: true }),
        /refusing group- or world-writable pact-harness directory/,
      );
      const badWorker = new HarnessWorker({
        stateRoot: root,
        python: noSpawnPython,
        startTimeoutMs: 500,
      });
      workers.push(badWorker);
      await assert.rejects(
        () => badWorker.start(),
        /refusing group- or world-writable pact-harness directory/,
      );
      assert.equal(fs.statSync(harnessDir).mode & 0o7777, badMode);
      assert.deepEqual(fs.readdirSync(harnessDir), []);
    }

    // 2) R26-S1: Pre-existing special mode bits (0o1700 sticky, 0o1777 sticky+writable, 0o2700 setgid)
    //    on pact-harness dirs are refused across all 3 entrypoints with mode unchanged.
    for (const specialMode of [0o1700, 0o1777, 0o2700]) {
      const root = path.join(scratch, `bad-special-${specialMode.toString(8)}`);
      const harnessDir = path.join(root, 'pact-harness');
      fs.mkdirSync(harnessDir, { recursive: true });
      fs.chmodSync(harnessDir, specialMode);
      const appliedMode = fs.statSync(harnessDir).mode & 0o7777;
      assert.equal(appliedMode, specialMode);

      assert.throws(
        () => recordActivation(normalizeConfig({ stateRoot: root }), { pid: process.pid }),
        /refusing pact-harness directory with special mode bits/,
      );
      assert.throws(
        () => writeForgeReadinessRecord(root, { schemaVersion: 1, ok: true }),
        /refusing pact-harness directory with special mode bits/,
      );
      const specialWorker = new HarnessWorker({
        stateRoot: root,
        python: noSpawnPython,
        startTimeoutMs: 500,
      });
      workers.push(specialWorker);
      await assert.rejects(
        () => specialWorker.start(),
        /refusing pact-harness directory with special mode bits/,
      );
      assert.equal(fs.statSync(harnessDir).mode & 0o7777, appliedMode);
      assert.deepEqual(fs.readdirSync(harnessDir), []);
    }

    // 3) Symlinked and regular-file custom non-pact-harness socketDirs are refused before spawn.
    const symlinkTarget = path.join(scratch, 'custom-target');
    const symlinkSockDir = path.join(scratch, 'custom-link');
    fs.mkdirSync(symlinkTarget, { recursive: true });
    fs.chmodSync(symlinkTarget, 0o755);
    fs.symlinkSync(symlinkTarget, symlinkSockDir, 'dir');
    const symlinkWorker = new HarnessWorker({
      stateRoot: path.join(scratch, 'sr-link'),
      socketPath: path.join(symlinkSockDir, 'custom.sock'),
      python: noSpawnPython,
      startTimeoutMs: 500,
    });
    workers.push(symlinkWorker);
    await assert.rejects(
      () => symlinkWorker.start(),
      /refusing symlinked or non-directory socket path/,
    );
    assert.equal(fs.statSync(symlinkTarget).mode & 0o777, 0o755);

    const fileSockDir = path.join(scratch, 'custom-file');
    fs.writeFileSync(fileSockDir, 'not a dir\n');
    const fileWorker = new HarnessWorker({
      stateRoot: path.join(scratch, 'sr-file'),
      socketPath: path.join(fileSockDir, 'custom.sock'),
      python: noSpawnPython,
      startTimeoutMs: 500,
    });
    workers.push(fileWorker);
    await assert.rejects(
      () => fileWorker.start(),
      /refusing symlinked or non-directory socket path/,
    );

    // 4) Invalid socketPath with literal ".." / "." segments, "."/".." basename, or trailing slash is refused before spawn,
    //    and R27-S1 embedded "/." and trailing "/" on symlinks are refused without touching symlink targets.
    for (const badSocket of [
      `${scratch}/../escape.sock`,
      `${symlinkSockDir}/./custom.sock`,
      `${scratch}/.`,
      `${scratch}/..`,
      `${scratch}/trailing-dir/`,
    ]) {
      const badSockWorker = new HarnessWorker({
        stateRoot: path.join(scratch, 'sr-bad-sock'),
        socketPath: badSocket,
        python: noSpawnPython,
        startTimeoutMs: 500,
      });
      workers.push(badSockWorker);
      await assert.rejects(() => badSockWorker.start(), /refusing invalid warm socket path/);
    }
    assert.equal(fs.statSync(symlinkTarget).mode & 0o777, 0o755);

    const pactLinkTarget = path.join(scratch, 'pact-link-target');
    const pactLinkParent = path.join(scratch, 'pact-link-parent');
    const symlinkPactHarness = path.join(pactLinkParent, 'pact-harness');
    fs.mkdirSync(pactLinkTarget, { recursive: true });
    fs.chmodSync(pactLinkTarget, 0o755);
    fs.mkdirSync(pactLinkParent, { recursive: true });
    fs.symlinkSync(pactLinkTarget, symlinkPactHarness, 'dir');
    assert.throws(
      () => ensurePrivateHarnessDir(`${symlinkPactHarness}/`),
      /refusing symlinked or non-directory pact-harness path/,
    );
    assert.equal(fs.statSync(pactLinkTarget).mode & 0o777, 0o755);
    for (const dotBypass of [`${symlinkPactHarness}/.`, `${symlinkPactHarness}/./`, '/.', './']) {
      assert.throws(
        () => ensurePrivateHarnessDir(dotBypass),
        /refusing relative dot segment/,
      );
    }
    assert.equal(fs.statSync(pactLinkTarget).mode & 0o777, 0o755);

    // 5) R26-B1: Pre-existing 0o775/0o777 and 0o755 custom non-pact-harness socketDirs are
    //    refused before spawn WITHOUT destructive fchmodSync.
    for (const [mode, expected] of [
      [0o775, /refusing group- or world-writable socket directory/],
      [0o777, /refusing group- or world-writable socket directory/],
      [0o755, /refusing overly permissive socket directory mode 0o755/],
    ]) {
      const customDir = path.join(scratch, `custom-${mode.toString(8)}`);
      fs.mkdirSync(customDir, { recursive: true });
      fs.chmodSync(customDir, mode);
      const customWorker = new HarnessWorker({
        stateRoot: path.join(scratch, `sr-custom-${mode.toString(8)}`),
        socketPath: path.join(customDir, 'custom.sock'),
        python: noSpawnPython,
        startTimeoutMs: 500,
      });
      workers.push(customWorker);
      await assert.rejects(() => customWorker.start(), expected);
      assert.equal(fs.statSync(customDir).mode & 0o7777, mode);
    }

    // 6) R26-B1: Simulated $HOME (0o755) and CWD (even when named pact-harness at 0o755)
    //    are refused before spawn WITHOUT mutating their permissions.
    const fakeHome = path.join(scratch, 'fake-home');
    fs.mkdirSync(fakeHome, { recursive: true });
    fs.chmodSync(fakeHome, 0o755);
    process.env.HOME = fakeHome;
    const homeWorker = new HarnessWorker({
      stateRoot: path.join(scratch, 'sr-home'),
      socketPath: path.join(fakeHome, 'home.sock'),
      python: noSpawnPython,
      startTimeoutMs: 500,
    });
    workers.push(homeWorker);
    await assert.rejects(
      () => homeWorker.start(),
      /refusing overly permissive socket directory mode 0o755/,
    );
    assert.equal(fs.statSync(fakeHome).mode & 0o7777, 0o755);

    const cwdRoot = path.join(scratch, 'cwd-root');
    const cwdPactDir = path.join(cwdRoot, 'pact-harness');
    fs.mkdirSync(cwdPactDir, { recursive: true });
    fs.chmodSync(cwdPactDir, 0o755);
    process.chdir(cwdPactDir);
    const cwdWorker = new HarnessWorker({
      stateRoot: cwdRoot,
      python: noSpawnPython,
      startTimeoutMs: 500,
    });
    workers.push(cwdWorker);
    await assert.rejects(
      () => cwdWorker.start(),
      /refusing overly permissive pact-harness directory mode 0o755/,
    );
    assert.throws(
      () => recordActivation(normalizeConfig({ stateRoot: cwdRoot }), { pid: process.pid }),
      /refusing overly permissive pact-harness directory mode 0o755/,
    );
    assert.throws(
      () => writeForgeReadinessRecord(cwdRoot, { schemaVersion: 1, ok: true }),
      /refusing overly permissive pact-harness directory mode 0o755/,
    );
    assert.equal(fs.statSync(cwdPactDir).mode & 0o7777, 0o755);

    // 7) R26-B2: Foreign-owned sticky /tmp (uid 0) AND self-owned 0o1777 sticky custom dir
    //    are both refused before spawn (100% aligned with warm.py:505-512).
    if (fs.existsSync('/tmp') && !fs.lstatSync('/tmp').isSymbolicLink()) {
      const tmpWorker = new HarnessWorker({
        stateRoot: path.join(scratch, 'sr-tmp'),
        socketPath: path.join('/tmp', `pact-dsh-tmp-${process.pid}.sock`),
        python: noSpawnPython,
        startTimeoutMs: 500,
      });
      workers.push(tmpWorker);
      await assert.rejects(
        () => tmpWorker.start(),
        /refusing socket directory (not owned by current user|with special mode bits)/,
      );
    }

    const stickyCustom = path.join(scratch, 'sticky-custom');
    fs.mkdirSync(stickyCustom, { recursive: true });
    fs.chmodSync(stickyCustom, 0o1777);
    assert.equal(fs.statSync(stickyCustom).mode & 0o7777, 0o1777);
    const stickyWorker = new HarnessWorker({
      stateRoot: path.join(scratch, 'sr-sticky'),
      socketPath: path.join(stickyCustom, 'sticky.sock'),
      python: noSpawnPython,
      startTimeoutMs: 500,
    });
    workers.push(stickyWorker);
    await assert.rejects(
      () => stickyWorker.start(),
      /refusing socket directory with special mode bits 0o1777/,
    );
    assert.equal(fs.statSync(stickyCustom).mode & 0o7777, 0o1777);
  } finally {
    process.chdir(previousCwd);
    if (previousHome === undefined) delete process.env.HOME;
    else process.env.HOME = previousHome;
    for (const worker of workers) worker.stop();
    fs.rmSync(scratch, { recursive: true, force: true });
  }
});

test(
  'R26-B1/R26-B2/R26-S1: real pact_harness serve starts and stops cleanly for 0o700 custom, newly created custom, and legacy 0o755 pact-harness dirs',
  { skip: !engineAvailable() },
  async () => {
    const scratch = fs.mkdtempSync(path.join('/tmp', 'pact-r26-live-'));
    const workers = [];
    try {
      // (a) Pre-existing 0o700 custom socketDir starts real pact_harness serve cleanly.
      const existing700Dir = path.join(scratch, 'c700');
      fs.mkdirSync(existing700Dir, { mode: 0o700 });
      fs.chmodSync(existing700Dir, 0o700);
      const sockA = path.join(existing700Dir, 'a.sock');
      const workerA = new HarnessWorker({
        python: TEST_PYTHON,
        pluginRoot,
        stateRoot: path.join(scratch, 'sra'),
        socketPath: sockA,
        env: workerEnv(pythonRoot),
        timeoutMs: 30000,
      });
      workers.push(workerA);
      await workerA.start();
      assert.equal(fs.lstatSync(sockA).isSocket(), true);
      assert.equal(fs.statSync(existing700Dir).mode & 0o7777, 0o700);
      workerA.stop();

      // (b) Newly created custom socketDir is created at 0o700 and starts real pact_harness serve cleanly.
      const freshCustomDir = path.join(scratch, 'cnew');
      const sockB = path.join(freshCustomDir, 'b.sock');
      const workerB = new HarnessWorker({
        python: TEST_PYTHON,
        pluginRoot,
        stateRoot: path.join(scratch, 'srb'),
        socketPath: sockB,
        env: workerEnv(pythonRoot),
        timeoutMs: 30000,
      });
      workers.push(workerB);
      await workerB.start();
      assert.equal(fs.lstatSync(sockB).isSocket(), true);
      assert.equal(fs.statSync(freshCustomDir).mode & 0o7777, 0o700);
      workerB.stop();

      // (c) Legacy 0o755 dedicated pact-harness dir is tightened to 0o700 and starts real pact_harness serve cleanly.
      const srLegacy = path.join(scratch, 'srl');
      const legacyHarnessDir = path.join(srLegacy, 'pact-harness');
      fs.mkdirSync(legacyHarnessDir, { recursive: true });
      fs.chmodSync(legacyHarnessDir, 0o755);
      assert.equal(fs.statSync(legacyHarnessDir).mode & 0o7777, 0o755);
      const workerC = new HarnessWorker({
        python: TEST_PYTHON,
        pluginRoot,
        stateRoot: srLegacy,
        env: workerEnv(pythonRoot),
        timeoutMs: 30000,
      });
      workers.push(workerC);
      await workerC.start();
      assert.equal(fs.statSync(legacyHarnessDir).mode & 0o7777, 0o700);
      assert.equal(fs.lstatSync(workerC.socketPath).isSocket(), true);
      workerC.stop();
    } finally {
      for (const worker of workers) worker.stop();
      fs.rmSync(scratch, { recursive: true, force: true });
    }
  },
);

test('wire captures the live tool list on agent/created and refreshes the record', async () => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-toolcapture-'));
  try {
    const ctx = fakeCtx({ tools: { definitions: () => [{ name: 'edit' }, { name: 'bash' }] } });
    let records = 0;
    const deps = depsFor(async () => envelope([]), ctx, { recordActivation: () => { records += 1; } });
    wire(ctx, settings({ stateRoot }), deps);
    await ctx.emit('agent/created', {
      agent: { session: { id: 's', header: { cwd: '/tmp' } }, name: 'lead', inject: () => {} },
      source: 'startup',
    });
    assert.deepEqual(deps.activation.tools.names, ['bash', 'edit']);
    assert.equal(records, 1);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('the capture repair records the agent-scoped set on lead creation (P6-0)', async () => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-capture-scope-'));
  try {
    const globalTools = [{ name: 'bash' }];
    const leadTools = [{ name: 'bash' }, { name: 'exit_plan_mode' }];
    const ctx = fakeCtx({
      // The host's scoped view: the lead's agent scope carries the preset tools;
      // the deployment-global view is the structural subset (probes §2.2).
      tools: { definitions: (agent) => (agent?.name === 'lead' ? leadTools : globalTools) },
    });
    const deps = depsFor(async () => envelope([]), ctx, { recordActivation: () => {} });
    wire(ctx, settings({ stateRoot }), deps);
    const lead = { session: { id: 's', header: { cwd: '/tmp' } }, name: 'lead', inject: () => {} };
    await ctx.emit('agent/created', { agent: lead, source: 'startup' });
    assert.deepEqual(deps.activation.tools.names, ['bash', 'exit_plan_mode']);
    assert.equal(deps.activation.tools.scope, 'agent');

    // A subagent creation must capture nothing: the shared record would
    // otherwise flip to the subagent's preset or downgrade to the global view.
    const child = {
      session: { id: 'child', header: { cwd: '/tmp', origin: 'subagent' } },
      name: 'coder-x',
      inject: () => {},
    };
    await ctx.emit('agent/created', { agent: child, source: 'startup' });
    assert.deepEqual(deps.activation.tools.names, ['bash', 'exit_plan_mode']);
    assert.equal(deps.activation.tools.scope, 'agent');
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('a later record() cannot downgrade the agent-scoped capture (P6-0 precedence)', async () => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-capture-record-'));
  const activationFile = path.join(stateRoot, 'pact-harness', 'dsh-activation.json');
  const previousHome = process.env.HOME;
  const tempHome = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-capture-home-'));
  process.env.HOME = tempHome;
  try {
    const globalTools = [{ name: 'bash' }];
    const leadTools = [{ name: 'bash' }, { name: 'exit_plan_mode' }];
    const ctx = fakeCtx({
      tools: { definitions: (agent) => (agent?.name === 'lead' ? leadTools : globalTools) },
    });
    apply(ctx, { stateRoot, mode: 'shadow', enforceGates: [], python: process.execPath });
    await new Promise((resolve) => setImmediate(resolve));
    const initial = JSON.parse(fs.readFileSync(activationFile, 'utf8'));
    assert.equal(initial.tools.scope, 'global', 'the init-time fallback captures the deployment view');
    assert.deepEqual(initial.tools.names, ['bash']);

    const lead = { session: { id: 's', header: { cwd: '/tmp' } }, name: 'lead', inject: () => {} };
    await ctx.emit('agent/created', { agent: lead, source: 'startup' });
    await new Promise((resolve) => setImmediate(resolve));
    // The record() inside the agent/created handler re-runs
    // buildActivationExtras; without the options.tools precedence it would
    // re-capture globally here and clobber the richer set.
    const onDisk = JSON.parse(fs.readFileSync(activationFile, 'utf8'));
    assert.equal(onDisk.tools.scope, 'agent');
    assert.deepEqual(onDisk.tools.names, ['bash', 'exit_plan_mode']);

    const child = {
      session: { id: 'child', header: { cwd: '/tmp', origin: 'subagent' } },
      name: 'coder-x',
      inject: () => {},
    };
    await ctx.emit('agent/created', { agent: child, source: 'startup' });
    await new Promise((resolve) => setImmediate(resolve));
    const afterChild = JSON.parse(fs.readFileSync(activationFile, 'utf8'));
    assert.equal(afterChild.tools.scope, 'agent', 'a subagent creation does not recapture');
    assert.deepEqual(afterChild.tools.names, ['bash', 'exit_plan_mode']);
  } finally {
    if (previousHome === undefined) delete process.env.HOME;
    else process.env.HOME = previousHome;
    fs.rmSync(tempHome, { recursive: true, force: true });
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('an empty agent-scope capture cannot clobber a populated capture (P6-0)', async () => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-capture-empty-'));
  try {
    // The scoped view is transiently empty while the deployment view is
    // populated: the handler must keep the populated capture, not record zero.
    const ctx = fakeCtx({
      tools: { definitions: (agent) => (agent ? [] : [{ name: 'bash' }]) },
    });
    const deps = depsFor(async () => envelope([]), ctx, { recordActivation: () => {} });
    wire(ctx, settings({ stateRoot }), deps);
    deps.activation = {
      tools: { capturedAt: new Date().toISOString(), scope: 'global', names: ['bash'] },
    };
    const lead = { session: { id: 's', header: { cwd: '/tmp' } }, name: 'lead', inject: () => {} };
    await ctx.emit('agent/created', { agent: lead, source: 'startup' });
    assert.deepEqual(deps.activation.tools.names, ['bash'], 'the populated capture survives');
    assert.equal(deps.activation.tools.scope, 'global', 'it was not relabelled agent-scoped');
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('an empty agent-scope capture is not recorded as an empty record (P6-0)', async () => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-capture-empty-record-'));
  try {
    let recorded = 0;
    const ctx = fakeCtx({
      tools: { definitions: (agent) => (agent ? [] : [{ name: 'bash' }]) },
    });
    const deps = depsFor(async () => envelope([]), ctx, {
      recordActivation: () => {
        recorded += 1;
      },
    });
    wire(ctx, settings({ stateRoot }), deps);
    const lead = { session: { id: 's', header: { cwd: '/tmp' } }, name: 'lead', inject: () => {} };
    await ctx.emit('agent/created', { agent: lead, source: 'startup' });
    assert.equal(deps.activation?.tools, undefined, 'an empty agent capture is not recorded');
    assert.equal(recorded, 0, 'no record write is pinned to the empty capture');
    // Because nothing was pinned, the later deployment-global capture still lands.
    const extras = buildActivationExtras(ctx, settings({ stateRoot }), {
      tools: deps.activation?.tools,
    });
    assert.equal(extras.tools.scope, 'global');
    assert.deepEqual(extras.tools.names, ['bash']);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('the pre-execute sink defers the PACT ask (next() runs); the host ask is the lane class-B evidence (W-APR-3, G-16)', async () => {
  const askEnvelope = envelope([
    { kind: 'ask', reason: 'approval needed', gate: 'bootstrap_gate' },
  ]);
  const infos = [];
  const ctx = fakeCtx();
  const deps = depsFor(async () => askEnvelope, ctx, {
    logger: { info: (message) => infos.push(String(message)), warn() {}, error() {} },
  });
  wire(ctx, settings(), deps);
  const [deferred] = await ctx.emit(
    'tools/pre-execute',
    execFor('exit_plan_mode', {}),
    nextAllow,
  );
  assert.deepEqual(
    deferred,
    { kind: 'allow-from-next' },
    'the ask is not returned; next() runs (the host ask itself is the lane class-B evidence)',
  );
  assert.ok(
    infos.some((line) => line.includes('deferred PACT ask on exit_plan_mode (native ask)')),
    infos.join('\n'),
  );

  // Control: the same ask on an ordinary tool still renders at the sink.
  const controlCtx = fakeCtx();
  wire(controlCtx, settings(), depsFor(async () => askEnvelope, controlCtx));
  const [rendered] = await controlCtx.emit(
    'tools/pre-execute',
    execFor('web_fetch', { url: 'https://example.com' }),
    nextAllow,
  );
  assert.deepEqual(rendered, { kind: 'ask', reason: 'approval needed' });

  // Control: an enforced deny on the native-ask tool never becomes a defer.
  const denyCtx = fakeCtx();
  wire(
    denyCtx,
    settings({ mode: 'enforce' }),
    depsFor(
      async () =>
        envelope([{ kind: 'deny', reason: 'hard deny', rule: 'merge_guard_pre' }]),
      denyCtx,
    ),
  );
  const [denied] = await denyCtx.emit(
    'tools/pre-execute',
    execFor('exit_plan_mode', {}),
    nextAllow,
  );
  assert.deepEqual(denied, { kind: 'deny', reason: 'hard deny' });
});

test('the bridged PreToolUse path agrees with the real handoff_ordering_gate (G-39)', { skip: !engineAvailable() }, async (t) => {
  // The plan's parity shape: the bridge's own frame for a gated task write must
  // produce the same verdict through the real vendored hook, and the pre-fix
  // composite must still be refused on both sides. Before this test the JS
  // engine probe drove hand-built frames, so the bridge's normalisation was
  // never itself exercised through the gate.
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-g39-'));
  const project = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-g39-proj-'));
  const worker = new HarnessWorker({
    python: process.env.PACT_TEST_PYTHON ?? 'python3',
    pluginRoot,
    stateRoot,
    env: workerEnv(pythonRoot),
    timeoutMs: 60000,
  });
  const exec = execFor(
    'team_task_update',
    {
      task_id: 'task-g39',
      expected_revision: 1,
      action: 'set_dependencies',
      owner: 'coder-x',
      blocked_by: ['task-1'],
    },
    { agent: { session: { id: 'sess-g39', header: { cwd: project } }, name: 'lead' } },
  );
  t.after(() => {
    worker.stop();
    fs.rmSync(stateRoot, { recursive: true, force: true });
    fs.rmSync(project, { recursive: true, force: true });
  });

  // 1) Capture the bridge's frame with a stub evaluator, then seed what the real
  // hooks resolve (session context, team config, work task).
  let emitted = null;
  const probeCtx = fakeCtx();
  wire(probeCtx, settings({ mode: 'enforce' }), depsFor(async (event) => {
    emitted = event;
    return envelope([]);
  }, probeCtx));
  await probeCtx.emit('tools/pre-execute', exec, nextAllow);
  assert.equal('owner' in emitted.tool.input, false, 'G-40 must scope the owner away');
  assert.deepEqual(emitted.tool.input.addBlockedBy, ['task-1']);

  const team = events.teamNameForSession(emitted.session.id);
  const contextDir = path.join(stateRoot, 'pact-sessions', path.basename(project), emitted.session.id);
  fs.mkdirSync(contextDir, { recursive: true });
  fs.writeFileSync(
    path.join(contextDir, 'pact-session-context.json'),
    JSON.stringify({ team_name: team, session_id: emitted.session.id, project_dir: project }),
  );
  fs.mkdirSync(path.join(stateRoot, 'teams', team), { recursive: true });
  fs.writeFileSync(
    path.join(stateRoot, 'teams', team, 'config.json'),
    JSON.stringify({ members: [{ name: 'coder-x', agentType: 'pact-backend-coder' }] }),
  );
  fs.mkdirSync(path.join(stateRoot, 'tasks', team), { recursive: true });
  fs.writeFileSync(
    path.join(stateRoot, 'tasks', team, 'task-g39.json'),
    JSON.stringify({
      id: 'task-g39',
      revision: 1,
      subject: 'CODE: wire me',
      description: 'the work',
      status: 'pending',
      owner: '',
      blockedBy: [],
      blocks: [],
      writeScopes: [],
    }),
  );

  // 2) The bridged path: wire with the REAL worker as the evaluator.
  let bridgedFrame = null;
  const ctx = fakeCtx();
  wire(ctx, settings({ mode: 'enforce' }), depsFor(async (event) => {
    bridgedFrame = event;
    return worker.evaluate(event);
  }, ctx));
  const [decision] = await ctx.emit('tools/pre-execute', exec, nextAllow);
  assert.deepEqual(decision, { kind: 'allow-from-next' }, 'the fixed frame must agree with the silent real gate');

  // 3) The real hook's own verdict on that frame, and the composite control.
  const direct = await worker.evaluate(bridgedFrame);
  assert.match(String(direct.meta.hook), /handoff_ordering_gate/, 'the gate must run for the frame');
  assert.equal(
    direct.directives.filter((directive) => directive.kind === 'deny').length,
    0,
    'the real gate must be silent for the fixed frame',
  );
  const composite = {
    ...bridgedFrame,
    id: bridgedFrame.id + '-composite',
    tool: { ...bridgedFrame.tool, input: { ...bridgedFrame.tool.input, owner: 'coder-x' } },
  };
  const control = await worker.evaluate(composite);
  assert.ok(
    control.directives.some(
      (directive) => directive.kind === 'deny' && /dispatch-variety/.test(String(directive.reason)),
    ),
    'the real gate must still refuse the pre-fix composite',
  );

  // 4) The bridged side agrees with the denied composite too.
  const controlCtx = fakeCtx();
  wire(controlCtx, settings({ mode: 'enforce' }), depsFor(async () => control, controlCtx));
  const [controlDecision] = await controlCtx.emit('tools/pre-execute', exec, nextAllow);
  assert.equal(controlDecision.kind, 'deny', 'the bridged decision must agree with the denied composite');
});

test('a completion write reaches the post frame with its status alias (G-39)', async () => {
  // The plan's second leg: the completion status alias's POST path was
  // unwitnessed. Drive the real post-execute listener and assert the frame the
  // gates evaluate is a tool.post carrying the canonical status.
  const seen = [];
  const ctx = fakeCtx();
  wire(ctx, settings(), depsFor(async (event) => {
    seen.push(event);
    return envelope([]);
  }, ctx));
  await ctx.emit(
    'tools/post-execute',
    execFor('team_task_update', { task_id: 'task-9', expected_revision: 2, action: 'complete' }),
    { isError: false },
    nextAllow,
  );
  const post = seen.find((event) => event.kind === 'tool.post');
  assert.ok(post, 'the post frame must reach the gate evaluation');
  assert.equal(post.tool.canonical, 'TaskUpdate');
  assert.equal(post.tool.input.status, 'completed', 'the completion status alias must reach the post frame');
  assert.equal(post.tool.input.taskId, 'task-9');
});

test('R38-S3: recordActivation, writeForgeReadinessRecord, socketPathFor, and HarnessWorker reject raw stateRoot traversal, dot segments, empty, non-string, and NUL before path.join', async () => {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-r38-s3-'));
  const escaped = path.join(scratch, 'escaped');
  const inner = path.join(scratch, 'inner');
  const customSockDir = path.join(scratch, 'custom-sock');
  const noSpawnPython = path.join(scratch, 'no-such-python-r38');
  try {
    const badStateRoots = [
      `${inner}/../escaped`,
      `${inner}/./sub`,
      `${inner}/.`,
      `${inner}/..`,
      '..',
      '.',
      '',
      '   ',
      ` ${inner}`,
      `${inner}\0evil`,
      123,
      {},
    ];
    for (const badRoot of badStateRoots) {
      assert.throws(
        () => recordActivation({ mode: 'shadow', enforceGates: [], stateRoot: badRoot }),
        /refusing invalid stateRoot/,
        `recordActivation must refuse ${JSON.stringify(badRoot)}`,
      );
      assert.throws(
        () => writeForgeReadinessRecord(badRoot, { schemaVersion: 1, ok: true }),
        /refusing invalid stateRoot/,
        `writeForgeReadinessRecord must refuse ${JSON.stringify(badRoot)}`,
      );
      assert.throws(
        () => socketPathFor(badRoot, process.pid),
        /refusing invalid stateRoot/,
        `socketPathFor must refuse ${JSON.stringify(badRoot)}`,
      );
      await assert.rejects(
        async () =>
          new HarnessWorker({
            stateRoot: badRoot,
            python: noSpawnPython,
            startTimeoutMs: 500,
          }).start(),
        /refusing invalid stateRoot/,
        `HarnessWorker(stateRoot) must refuse ${JSON.stringify(badRoot)}`,
      );
      const customWorker = new HarnessWorker({
        stateRoot: badRoot,
        socketPath: path.join(customSockDir, 'w.sock'),
        python: noSpawnPython,
        startTimeoutMs: 500,
      });
      await assert.rejects(
        () => customWorker.start(),
        /refusing invalid stateRoot/,
        `HarnessWorker(stateRoot + socketPath).start() must refuse ${JSON.stringify(badRoot)}`,
      );
    }

    // Zero directories or files were created on disk across all rejected inputs.
    assert.deepEqual(fs.readdirSync(scratch), []);
    assert.equal(fs.existsSync(escaped), false);
    assert.equal(fs.existsSync(inner), false);
    assert.equal(fs.existsSync(customSockDir), false);

    // Positive controls: undefined/null fallback on socketPathFor still uses os.tmpdir(),
    // and clean stateRoot works on recordActivation + writeForgeReadinessRecord + socketPathFor.
    assert.ok(socketPathFor(undefined, 999).startsWith(os.tmpdir()));
    assert.ok(socketPathFor(null, 999).startsWith(os.tmpdir()));
    const cleanRoot = path.join(scratch, 'clean-state');
    assert.ok(socketPathFor(cleanRoot, 999).startsWith(path.join(cleanRoot, 'pact-harness')));
    recordActivation({ mode: 'shadow', enforceGates: [], stateRoot: cleanRoot });
    writeForgeReadinessRecord(cleanRoot, { schemaVersion: 1, ok: true });
    assert.equal(fs.existsSync(path.join(cleanRoot, 'pact-harness', 'dsh-activation.json')), true);
    assert.equal(fs.existsSync(path.join(cleanRoot, 'pact-harness', 'forge-readiness.json')), true);
  } finally {
    fs.rmSync(scratch, { recursive: true, force: true });
  }
});

test('R57-C-S1: worker isCwdOrHome / ensurePrivateHarnessDir ignores invalid relative or whitespace HOME, preserves valid absolute HOME, and refuses filesystem root', () => {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-r57-s1-'));
  const previousHome = process.env.HOME;
  const previousCwd = process.cwd();
  try {
    // 1) Relative HOME="pact-harness" with cwd == <root> must NOT block tightening legacy 0o755 <root>/pact-harness/.
    const relRoot = path.join(scratch, 'rel-root');
    const relDir = path.join(relRoot, 'pact-harness');
    fs.mkdirSync(relDir, { recursive: true });
    fs.chmodSync(relDir, 0o755);
    process.chdir(relRoot);
    process.env.HOME = 'pact-harness';
    assert.equal(isCwdOrHome(relDir), false);
    ensurePrivateHarnessDir(relDir);
    assert.equal(fs.statSync(relDir).mode & 0o7777, 0o700);

    // 2) Leading-whitespace, non-existent trailing-space, empty, and whitespace-only HOME values
    //    must NOT match or block tightening legacy 0o755 <root>/pact-harness/.
    for (const [tag, makeHome] of [
      ['leading-ws', (dir) => ` ${dir}`],
      ['trailing-ws-nonexistent', (dir) => `${dir} `],
      ['empty', () => ''],
      ['blank', () => '   '],
    ]) {
      const wsRoot = path.join(scratch, tag);
      const wsDir = path.join(wsRoot, 'pact-harness');
      fs.mkdirSync(wsDir, { recursive: true });
      fs.chmodSync(wsDir, 0o755);
      process.env.HOME = makeHome(wsDir);
      assert.equal(isCwdOrHome(wsDir), false, `${tag} HOME must not match`);
      ensurePrivateHarnessDir(wsDir);
      assert.equal(fs.statSync(wsDir).mode & 0o7777, 0o700, `${tag} dir must tighten to 0o700`);
    }

    // 2b) R58-C-N1: a literal existing trailing-space POSIX home directory matches
    //     (1:1 parity with Python paths.resolve_safe_home / is_cwd_or_home), while
    //     leading whitespace on the same directory still fails path.isAbsolute.
    const trailingHome = path.join(scratch, 'home ');
    fs.mkdirSync(trailingHome, { recursive: true });
    process.env.HOME = trailingHome;
    assert.equal(isCwdOrHome(trailingHome), true);
    process.env.HOME = ` ${trailingHome}`;
    assert.equal(isCwdOrHome(trailingHome), false);

    // 3) Valid absolute HOME="<root>/pact-harness" STILL refuses to tighten (0o755 preserved).
    const validRoot = path.join(scratch, 'valid-home');
    const validDir = path.join(validRoot, 'pact-harness');
    fs.mkdirSync(validDir, { recursive: true });
    fs.chmodSync(validDir, 0o755);
    process.env.HOME = validDir;
    assert.equal(isCwdOrHome(validDir), true);
    assert.throws(
      () => ensurePrivateHarnessDir(validDir),
      /refusing overly permissive pact-harness directory mode 0o755/,
    );
    assert.equal(fs.statSync(validDir).mode & 0o7777, 0o755);

    // 4) Filesystem root '/' is refused cleanly by both isCwdOrHome and ensurePrivateHarnessDir.
    assert.equal(isCwdOrHome('/'), true);
    assert.throws(() => ensurePrivateHarnessDir('/'), /refusing (socket|pact-harness) directory/);
  } finally {
    process.chdir(previousCwd);
    if (previousHome === undefined) delete process.env.HOME;
    else process.env.HOME = previousHome;
    fs.rmSync(scratch, { recursive: true, force: true });
  }
});

test('R57-C-B1: HarnessWorker handles SIGTERM-drained stale-tree responses cleanly in #start and #evaluateOnce', async () => {
  const scratch = fs.mkdtempSync(path.join('/tmp', 'pact-dsh-r57-b1-'));
  const fakeWorkerBin = path.join(scratch, 'fake-worker.cjs');
  const workers = [];
  const sampleEvent = {
    v: 1,
    id: 'evt_r57_b1',
    kind: 'tool.pre',
    at: new Date().toISOString(),
    adapter: 'dsh',
    session: { id: 'sess-r57-b1', cwd: scratch, project_dir: scratch },
    actor: { role: 'lead', name: 'lead', type: 'pact-orchestrator' },
    tool: { canonical: 'Bash', native: 'bash', input: { command: 'echo ok' } },
  };
  fs.writeFileSync(
    fakeWorkerBin,
    [
      `#!${process.execPath}`,
      "'use strict';",
      "const fs = require('node:fs');",
      "const net = require('node:net');",
      "const sockIdx = process.argv.indexOf('--socket');",
      'const socketPath = sockIdx >= 0 ? process.argv[sockIdx + 1] : "";',
      'const countFile = process.env.FAKE_COUNT_FILE;',
      'const mode = process.env.FAKE_MODE;',
      'const evalSignal = process.env.FAKE_EVAL_SIGNAL;',
      'let gen = 1;',
      'try {',
      "  gen = Number(fs.readFileSync(countFile, 'utf8').trim()) + 1;",
      '} catch {}',
      'fs.writeFileSync(countFile, String(gen));',
      'try { fs.unlinkSync(socketPath); } catch {}',
      'let pendingEvalSocket = null;',
      'const server = net.createServer((socket) => {',
      "  let buf = '';",
      "  socket.setEncoding('utf8');",
      "  socket.on('data', (chunk) => {",
      '    buf += chunk;',
      "    const nl = buf.indexOf('\\n');",
      '    if (nl === -1) return;',
      '    const req = JSON.parse(buf.slice(0, nl));',
      "    buf = buf.slice(nl + 1);",
      "    if (req.type === 'ping') {",
      "      if ((mode === 'ping-stale-direct' || mode === 'ping-stale-respawn') && gen === 1) {",
      '        socket.end(JSON.stringify({',
      "          type: 'ping',",
      "          status: 'stale-tree',",
      "          reason: 'warm worker exiting (sigterm) before dispatch',",
      "        }) + '\\n');",
      '        server.close(() => process.exit(0));',
      '        return;',
      '      }',
      "      socket.end(JSON.stringify({ type: 'ping', status: 'ok', gen }) + '\\n');",
      '      return;',
      '    }',
      "    if (req.type === 'evaluate') {",
      "      if (mode === 'eval-stale-respawn' && gen === 1) {",
      '        socket.end(JSON.stringify({',
      "          type: 'evaluate',",
      "          status: 'stale-tree',",
      "          reason: 'warm worker exiting (sigterm) before dispatch',",
      "        }) + '\\n');",
      '        server.close(() => process.exit(0));',
      '        return;',
      '      }',
      "      if (mode === 'eval-stale-stopped' && gen === 1) {",
      '        pendingEvalSocket = socket;',
      "        if (evalSignal) fs.writeFileSync(evalSignal, 'ready');",
      '        return;',
      '      }',
      '      socket.end(JSON.stringify({',
      "        type: 'evaluate',",
      "        status: 'ok',",
      '        envelope: { v: 1, directives: [], meta: { gen } },',
      "      }) + '\\n');",
      '    }',
      '  });',
      '});',
      "process.on('SIGTERM', () => {",
      '  if (pendingEvalSocket) {',
      '    const sock = pendingEvalSocket;',
      '    pendingEvalSocket = null;',
      '    sock.end(JSON.stringify({',
      "      type: 'evaluate',",
      "      status: 'stale-tree',",
      "      reason: 'warm worker exiting (sigterm) before dispatch',",
      "    }) + '\\n', () => server.close(() => process.exit(0)));",
      '    return;',
      '  }',
      '  server.close(() => process.exit(0));',
      '});',
      'server.listen(socketPath);',
      '',
    ].join('\n'),
    { mode: 0o755 },
  );
  try {
    // 1) #start: direct start() rejects a SIGTERM-drained ping stale-tree reply (never accepts exiting worker).
    const directState = path.join(scratch, 'state-ping-direct');
    const directWorker = new HarnessWorker({
      python: fakeWorkerBin,
      stateRoot: directState,
      startTimeoutMs: 5000,
      timeoutMs: 5000,
      env: {
        ...process.env,
        FAKE_MODE: 'ping-stale-direct',
        FAKE_COUNT_FILE: path.join(scratch, 'count-ping-direct'),
      },
    });
    workers.push(directWorker);
    await assert.rejects(
      () => directWorker.start(),
      (err) => err?.staleTree === true,
      '#start must reject SIGTERM-drained ping stale-tree with a staleTree error',
    );
    assert.equal(directWorker.generation, 1);

    // 2) #start via evaluate(): respawns generation 2 cleanly on SIGTERM-drained ping stale-tree.
    const pingRespawnState = path.join(scratch, 'state-ping-respawn');
    const pingWorker = new HarnessWorker({
      python: fakeWorkerBin,
      stateRoot: pingRespawnState,
      startTimeoutMs: 5000,
      timeoutMs: 5000,
      env: {
        ...process.env,
        FAKE_MODE: 'ping-stale-respawn',
        FAKE_COUNT_FILE: path.join(scratch, 'count-ping-respawn'),
      },
    });
    workers.push(pingWorker);
    const pingEnv = await pingWorker.evaluate(sampleEvent);
    assert.deepEqual(pingEnv, { v: 1, directives: [], meta: { gen: 2 } });
    assert.equal(pingWorker.generation, 2);
    assert.equal(pingWorker.respawns, 1);

    // 3) #evaluateOnce: respawns generation 2 cleanly on SIGTERM-drained evaluate stale-tree (no 'no envelope' throw).
    const evalRespawnState = path.join(scratch, 'state-eval-respawn');
    const evalWorker = new HarnessWorker({
      python: fakeWorkerBin,
      stateRoot: evalRespawnState,
      startTimeoutMs: 5000,
      timeoutMs: 5000,
      env: {
        ...process.env,
        FAKE_MODE: 'eval-stale-respawn',
        FAKE_COUNT_FILE: path.join(scratch, 'count-eval-respawn'),
      },
    });
    workers.push(evalWorker);
    const evalEnv = await evalWorker.evaluate(sampleEvent);
    assert.deepEqual(evalEnv, { v: 1, directives: [], meta: { gen: 2 } });
    assert.equal(evalWorker.generation, 2);
    assert.equal(evalWorker.respawns, 1);

    // 4) Stopped worker receiving SIGTERM-drained evaluate stale-tree refuses to retry or respawn.
    const stoppedState = path.join(scratch, 'state-eval-stopped');
    const evalSignal = path.join(scratch, 'eval-in-flight');
    const stoppedWorker = new HarnessWorker({
      python: fakeWorkerBin,
      stateRoot: stoppedState,
      startTimeoutMs: 5000,
      timeoutMs: 5000,
      env: {
        ...process.env,
        FAKE_MODE: 'eval-stale-stopped',
        FAKE_COUNT_FILE: path.join(scratch, 'count-eval-stopped'),
        FAKE_EVAL_SIGNAL: evalSignal,
      },
    });
    workers.push(stoppedWorker);
    const pendingEval = stoppedWorker.evaluate(sampleEvent);
    const deadline = Date.now() + 5000;
    while (!fs.existsSync(evalSignal) && Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 10));
    }
    assert.equal(fs.existsSync(evalSignal), true, 'gen-1 worker must receive evaluate before stop()');
    stoppedWorker.stop();
    await assert.rejects(
      () => pendingEval,
      /worker was stopped during evaluation; not retrying/,
    );
    assert.equal(stoppedWorker.generation, 1);
    assert.equal(stoppedWorker.respawns, 0);
  } finally {
    for (const worker of workers) worker.stop();
    fs.rmSync(scratch, { recursive: true, force: true });
  }
});
