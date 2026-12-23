import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { exportHarvestRoot, normalizeConfig, registerPactTaskMetadata, wire } from '../index.js';
import * as events from '../lib/events.js';
import * as tasks from '../lib/tasks.js';
import { HarnessWorker } from '../lib/worker.js';

const LEAD_SESSION = '9e8b24c7-a5c7-4472-be0d-9425427509d7';
const CHILD_SESSION = 'c0de0000-1111-2222-3333-444444444444';
const LEAD_TEAM = events.teamNameForSession(LEAD_SESSION);
const PROJECT_DIR = '/tmp/pact-dsh-coverage-project';

function fakeCtx(services = {}) {
  const listeners = new Map();
  const warnings = [];
  return {
    warnings,
    // Every (hook, args) pair the test drove, so a declaration assertion can
    // check the session event type actually travelled through the listener.
    emitted: [],
    logger: {
      info() {},
      warn(message) {
        warnings.push(String(message));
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
      this.emitted.push({ event, args });
      const results = [];
      for (const listener of this.listenersFor(event)) results.push(await listener(...args));
      return results;
    },
    services,
  };
}

const envelope = (directives = []) => ({ v: 1, directives, meta: { hook: 'test' } });
const settings = (overrides = {}) => normalizeConfig({ mode: 'shadow', ...overrides });
const nextAllow = async () => ({ kind: 'allow-from-next' });

/** A DSH Session: .id and .header.cwd directly, never agent.session. */
function session() {
  return { id: 'session-' + LEAD_SESSION, header: { cwd: PROJECT_DIR } };
}

function leadAgent() {
  return { session: session(), name: 'lead', inject() {} };
}

function childAgent() {
  return {
    session: { id: 'session-' + CHILD_SESSION, header: { cwd: PROJECT_DIR, origin: 'subagent' } },
    name: 'architect',
    inject() {},
  };
}

function taskSnapshot(overrides = {}) {
  return {
    id: 'task-1',
    revision: 3,
    subject: 'example subject',
    description: 'example description',
    status: 'completed',
    ownerName: 'architect',
    blockedBy: [],
    writeScopes: [],
    ...overrides,
  };
}

function execFor(name, args, extra = {}) {
  return { callId: 'call-1', name, arguments: args, agent: leadAgent(), ...extra };
}

const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, '..', '..', '..');
const pythonRoot = path.join(repoRoot, 'python', 'src');
const pluginRoot = path.join(repoRoot, 'vendor', 'pact-plugin', 'pact-plugin');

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
 * Worker env for the engine tests: inherited PACT_* overrides are dropped (the
 * worker gets its paths explicitly) and the dispatch-variety mode is pinned to
 * `deny`. An inherited `shadow` -- the gate's own recommended mode -- would hide
 * the B1 liveness control's deny and false-red the test (G-43).
 */
function workerEnv(root) {
  const env = Object.fromEntries(
    Object.entries(process.env).filter(([key]) => !key.startsWith('PACT_')),
  );
  env.PYTHONPATH = root;
  env.PACT_DISPATCH_VARIETY_MODE = 'deny';
  return env;
}

/**
 * Translate one emitted event through the REAL Python adapter, the same way the
 * worker does. Asserting on the synthesized frame is what makes the
 * post-compaction assertions about the vendored hook's actual input rather than
 * about a field the bridge happened to set.
 */
function adapterFrame(event) {
  const script = [
    'import json, sys',
    'from pact_harness.adapters.dsh import DshAdapter',
    'adapter = DshAdapter()',
    'parsed = adapter.normalize(json.load(sys.stdin))',
    'print(adapter.legacy_stdin(parsed).data.decode())',
  ].join('\n');
  const env = { ...process.env };
  env.PYTHONPATH = [pythonRoot, env.PYTHONPATH].filter(Boolean).join(path.delimiter);
  const child = spawnSync(process.env.PACT_TEST_PYTHON ?? 'python3', ['-c', script], {
    input: JSON.stringify(event),
    encoding: 'utf8',
    env,
  });
  assert.equal(child.status, 0, 'adapter subprocess failed: ' + String(child.stderr));
  return JSON.parse(child.stdout);
}

/**
 * One wired bridge per test: a throwaway state root, a fresh fake context, and
 * an evaluator that records every event the bridge asks about.
 */
function rig({ stateRoot, services = {}, evaluate } = {}) {
  const root = stateRoot ?? fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-coverage-'));
  const calls = [];
  const registered = [];
  const allServices = {
    tools: {
      register(definition) {
        registered.push(definition);
        return () => {};
      },
    },
    ...services,
  };
  const ctx = fakeCtx(allServices);
  // A18: lead agent/created takes a resolver RPC and the ownership guard
  // before the upstream hook runs. These coverage tests are not about project
  // memory ownership, so use a pass-through fixture whose resolved target is
  // absent; the dedicated integration test exercises the real guard.
  const worker = {
    resolveProjectMemory: async ({ stateRoot: root }) => {
      const base = path.join(root, 'resolved-project');
      return {
        type: 'resolve_project_memory',
        status: 'ok',
        ok: true,
        target: {
          path: path.join(base, 'CLAUDE.md'),
          base,
          realpath: base,
          exists: false,
          canonicalProjectRoot: base,
        },
        baselinePath: path.join(root, 'pact-sessions', path.basename(base), 'claude-md-baseline.json'),
        resolverSource: {},
      };
    },
  };
  const projectMemoryGuard = {
    ensureSafeTarget: ({ target }) => ({
      ok: true,
      safe: true,
      path: target.path,
      base: target.base,
      canonicalBaselinePath: path.join(target.base, 'pact-sessions', 'resolved-project', 'claude-md-baseline.json'),
    }),
    acquireOwnershipLock: () => ({ ok: true, release() {} }),
    parseManagedOwnership: () => ({ ok: false, state: 'absent' }),
    verifyLiveForeignOwner: () => ({ ok: false, reason: 'no managed block in this fixture' }),
    mergeOwnership: () => ({ ok: false, reason: 'not expected' }),
    readBaseline: () => null,
  };
  const deps = {
    logger: ctx.logger,
    worker,
    projectMemoryGuard,
    evaluate:
      evaluate ??
      (async (event) => {
        calls.push(event);
        return envelope();
      }),
    makeMessage: (text) => ({ role: 'user', content: [{ type: 'text', text }] }),
  };
  wire(ctx, settings({ stateRoot: root }), deps);
  return { ctx, deps, calls, registered, stateRoot: root, services: allServices };
}

/** The DSH hook a declaration names, without the session event type. */
function declaredHook(entry) {
  return entry.dshHook.split(':')[0];
}

/**
 * Emit one fixture's payload through the hook a declaration names.
 *
 * The fixtures deliberately carry no hook literal of their own: the hook comes
 * from EMITTED_EVENTS, so a declaration and the code it describes cannot agree
 * by construction while disagreeing in fact. The hook is overridable for the
 * mutation test, which drives a real payload through a wrong-but-existing hook.
 */
function driveThrough(r, entry, hook = declaredHook(entry)) {
  return (...args) => r.ctx.emit(hook, ...args);
}

const FIXTURES = {
  'session.start': async (r, drive) => {
    await drive({ agent: leadAgent(), source: 'startup' });
  },
  'session.end': async (r, drive) => {
    await drive(session());
  },
  'prompt.submit': async (r, drive) => {
    await drive(
      { agent: leadAgent(), messages: [{ content: [{ type: 'text', text: 'go' }] }], turn: 1, step: 1 },
      nextAllow,
    );
  },
  'tool.pre': async (r, drive) => {
    await drive(execFor('bash', { command: 'ls' }), nextAllow);
  },
  'agent.spawn.pre': async (r, drive) => {
    await drive(
      execFor('pact_agent', { subagent_type: 'pact-architect', prompt: 'design it' }),
      nextAllow,
    );
  },
  'tool.post': async (r, drive) => {
    await drive(
      execFor('bash', { command: 'ls' }),
      { isError: false, value: { stdout: 'ok' } },
      nextAllow,
    );
  },
  'tool.fail': async (r, drive) => {
    await drive(
      execFor('bash', { command: 'ls' }),
      { isError: true, error: { message: 'boom' } },
      nextAllow,
    );
  },
  'agent.start': async (r, drive) => {
    await drive({ id: 'child-1', provider: 'spawn', runId: 'run-1', parentSessionId: LEAD_SESSION });
  },
  'agent.stop': async (r, drive) => {
    await drive({ id: 'child-1', provider: 'spawn', stopReason: 'done', parentSessionId: LEAD_SESSION });
  },
  'agent.idle': async (r, drive) => {
    await drive({ status: 'idle', agent: leadAgent() });
  },
  'turn.stop': async (r, drive) => {
    await drive({ agent: leadAgent(), turn: 1 });
  },
  'task.completed': async (r, drive) => {
    await drive(session(), {
      type: 'team/task',
      data: { version: 2, teamId: 'session-' + LEAD_SESSION, task: taskSnapshot() },
    });
  },
  'compact.post': async (r, drive) => {
    const current = session();
    await drive(current, {
      type: 'compaction/summary',
      data: { compactionId: 'compact-1', summary: [{ type: 'text', text: 'the summary' }] },
    });
    await drive(current, {
      type: 'compaction/end',
      data: { compactionId: 'compact-1' },
    });
  },
};

test('every emitted kind is bound to code that produces it', async () => {
  assert.deepEqual(
    Object.keys(FIXTURES).sort(),
    events.EMITTED_EVENTS.map((entry) => entry.kind).sort(),
    'the fixture map and EMITTED_EVENTS must list the same kinds',
  );
  assert.equal(events.EMITTED_EVENTS.length, 13);
  assert.equal(events.UNSUPPORTED_EVENTS.length, 1);
  assert.equal(events.UNSUPPORTED_EVENTS[0].manifest, 'PreCompact');
  const declared = new Set(events.EMITTED_EVENTS.map((entry) => entry.kind));
  const observed = new Set();
  for (const entry of events.EMITTED_EVENTS) {
    const r = rig();
    try {
      await FIXTURES[entry.kind](r, driveThrough(r, entry));
      const matching = r.calls.filter((event) => event.kind === entry.kind);
      assert.equal(matching.length, 1, entry.kind + ' should emit exactly one event');
      for (const event of r.calls) observed.add(event.kind);
    } finally {
      fs.rmSync(r.stateRoot, { recursive: true, force: true });
    }
  }
  // emitted ⊆ declared: a listener that asks the harness about a kind the
  // declaration does not list is exactly the silently-dead event G-03 forbids.
  for (const kind of observed) {
    assert.ok(declared.has(kind), 'a listener emitted an undeclared kind: ' + kind);
  }
});

test('the declaration matches the hook points the bridge really registers', async () => {
  // The exact session event type each session/event-backed kind must ride on.
  const expectedSessionTypes = new Map([
    ['task.completed', 'team/task'],
    ['compact.post', 'compaction/end'],
  ]);
  for (const entry of events.EMITTED_EVENTS) {
    const [hook, type] = entry.dshHook.split(':');
    const r = rig();
    try {
      // Exact key, never a prefix: 'session' is not 'session/event'.
      assert.ok(
        r.ctx.listenersFor(hook).length > 0,
        'EMITTED_EVENTS names a DSH hook with no listener registered on exactly ' + hook,
      );
      if (type === undefined) {
        assert.equal(expectedSessionTypes.has(entry.kind), false, entry.kind + ' should not name a session type');
      } else {
        assert.equal(hook, 'session/event');
        assert.equal(type, expectedSessionTypes.get(entry.kind), entry.kind + ' declares the wrong session event type');
      }
      // Drive the fixture through the DECLARED hook, never a hook literal held
      // inside the fixture, and assert the declared kind is what comes out. That
      // binding is the point: a declaration naming a wrong-but-existing hook
      // produces that hook's kind instead (see the mutation test below).
      await FIXTURES[entry.kind](r, driveThrough(r, entry));
      assert.equal(
        r.calls.filter((event) => event.kind === entry.kind).length,
        1,
        entry.kind + ' is not produced when its declared hook ' + hook + ' is driven',
      );
      if (type !== undefined) {
        // Prove the type travels through the driven path, not just the string.
        const driven = r.ctx.emitted
          .filter((item) => item.event === 'session/event')
          .map((item) => item.args[1]?.type);
        assert.ok(driven.includes(type), entry.kind + ' did not drive a ' + type + ' session event');
      }
    } finally {
      fs.rmSync(r.stateRoot, { recursive: true, force: true });
    }
  }
});

test('a wrong-but-existing declared hook fails the binding, not an exception', async () => {
  // The cited probe: with agent.start declared as subagent/end the old suite
  // stayed green because only listener existence was asserted. Each mutation
  // below names a hook the bridge really registers and takes the same info
  // object, so the drive cannot throw -- the mismatch is the KIND, and that is
  // what the binding must catch.
  const probes = [
    { kind: 'agent.start', dshHook: 'subagent/end', otherKind: 'agent.stop' },
    { kind: 'agent.stop', dshHook: 'subagent/start', otherKind: 'agent.start' },
  ];
  for (const probe of probes) {
    const entry = events.EMITTED_EVENTS.find((candidate) => candidate.kind === probe.kind);
    assert.ok(entry, probe.kind + ' must be declared');
    assert.notEqual(
      entry.dshHook,
      probe.dshHook,
      probe.kind + ' is declared on ' + probe.dshHook +
        ': that is the mutation this guard exists to catch, so production must declare a different hook',
    );
    const r = rig();
    try {
      // The mutated hook exists and runs; it produced the OTHER kind, so a
      // fixture throw is not what makes the mutation fail.
      assert.ok(
        r.ctx.listenersFor(probe.dshHook).length > 0,
        'the mutation hook ' + probe.dshHook + ' must be a hook the bridge registers',
      );
      await FIXTURES[entry.kind](r, driveThrough(r, entry, probe.dshHook));
      assert.equal(
        r.calls.filter((event) => event.kind === probe.otherKind).length,
        1,
        probe.dshHook + ' should have produced its own kind ' + probe.otherKind,
      );
      // The declared kind is absent: the declaration is what failed.
      assert.equal(
        r.calls.filter((event) => event.kind === probe.kind).length,
        0,
        probe.kind + ' must not be produced through the wrong-but-existing hook ' + probe.dshHook,
      );
    } finally {
      fs.rmSync(r.stateRoot, { recursive: true, force: true });
    }
  }
});

test('both completion paths claim through one ledger and dispatch once', async () => {
  const rootAgent = leadAgent();
  const child = childAgent();
  const subagents = { rootOf: () => rootAgent };
  const r = rig({ services: { subagents } });
  try {
    // 1. The team/task append is the primary path.
    await r.ctx.emit('session/event', session(), {
      type: 'team/task',
      data: { version: 2, teamId: 'session-' + LEAD_SESSION, task: taskSnapshot() },
    });
    assert.equal(r.calls.filter((event) => event.kind === 'task.completed').length, 1);

    // 2. The tool result for the same completion must not dispatch again: the
    //    mirror already records completed, so the ledger claim fails.
    await r.ctx.emit(
      'tools/post-execute',
      execFor('team_task_update', { task_id: 'task-1', action: 'complete' }, { agent: child }),
      { isError: false, value: { ...taskSnapshot(), owner: 'architect' } },
      nextAllow,
    );
    assert.equal(
      r.calls.filter((event) => event.kind === 'task.completed').length,
      1,
      'the second path must see the transition already claimed',
    );
    const mirrored = tasks.readTaskFile(r.stateRoot, LEAD_TEAM, 'task-1');
    assert.equal(mirrored.status, 'completed');
    assert.equal(mirrored.owner, 'architect');
  } finally {
    fs.rmSync(r.stateRoot, { recursive: true, force: true });
  }
});

test('the mirrored file with its handoff exists inside the task.completed dispatch', async () => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-coverage-'));
  let observed;
  const r = rig({
    stateRoot,
    evaluate: async (event) => {
      if (event.kind === 'task.completed') {
        observed = tasks.readTaskFile(stateRoot, LEAD_TEAM, 'task-1');
      }
      return envelope();
    },
  });
  try {
    tasks.writeTaskFile(
      stateRoot,
      LEAD_TEAM,
      tasks.canonicalTask(
        { ...taskSnapshot({ status: 'in_progress', revision: 2 }) },
        { handoff: { produced: 'the work' } },
      ),
    );
    await r.ctx.emit('session/event', session(), {
      type: 'team/task',
      data: { version: 2, teamId: 'session-' + LEAD_SESSION, task: taskSnapshot() },
    });
    assert.ok(observed, 'the dispatch must observe the mirrored file');
    assert.equal(observed.status, 'completed');
    assert.equal(observed.metadata.handoff.produced, 'the work');
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

function toolRig(stateRoot, services) {
  const registered = [];
  const ctx = fakeCtx({
    tools: {
      register(definition) {
        registered.push(definition);
        return () => {};
      },
    },
    ...services,
  });
  const calls = [];
  const deps = {
    logger: ctx.logger,
    evaluate: async (event) => {
      calls.push(event);
      return envelope();
    },
  };
  const count = registerPactTaskMetadata(ctx, settings({ stateRoot }), ctx.logger, deps);
  return { ctx, calls, deps, definition: registered[0], count };
}

test('pact_task_metadata seeds from the board, merges, preserves, deletes and replaces', async () => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-coverage-'));
  const rootAgent = leadAgent();
  const board = {
    getTask: () => taskSnapshot({ status: 'pending', revision: 1, ownerName: 'architect' }),
  };
  const r = toolRig(stateRoot, { subagents: { rootOf: () => rootAgent }, agentTeams: board });
  const exec = { agent: childAgent() };
  try {
    assert.equal(r.count, 1);
    assert.equal(r.definition.name, 'pact_task_metadata');
    const first = await r.definition.execute(
      { task_id: 'task-9', metadata: { handoff: { produced: 'x' } } },
      exec,
    );
    assert.deepEqual(first, { task_id: 'task-9', revision: 1, metadata_keys: ['handoff'] });
    let mirrored = tasks.readTaskFile(stateRoot, LEAD_TEAM, 'task-9');
    assert.equal(mirrored.status, 'pending');
    assert.equal(mirrored.metadata.handoff.produced, 'x');

    const second = await r.definition.execute(
      { task_id: 'task-9', metadata: { variety: { total: 13 } } },
      exec,
    );
    assert.deepEqual(second.metadata_keys, ['handoff', 'variety']);
    mirrored = tasks.readTaskFile(stateRoot, LEAD_TEAM, 'task-9');
    assert.equal(mirrored.metadata.handoff.produced, 'x');
    assert.equal(mirrored.metadata.variety.total, 13);

    await r.definition.execute({ task_id: 'task-9', metadata: { variety: null } }, exec);
    mirrored = tasks.readTaskFile(stateRoot, LEAD_TEAM, 'task-9');
    assert.equal(mirrored.metadata.variety, undefined);
    assert.equal(mirrored.metadata.handoff.produced, 'x');

    const replaced = await r.definition.execute(
      { task_id: 'task-9', metadata: { intentional_wait: { reason: 'x' } }, replace: true },
      exec,
    );
    assert.deepEqual(replaced.metadata_keys, ['intentional_wait']);
    mirrored = tasks.readTaskFile(stateRoot, LEAD_TEAM, 'task-9');
    assert.deepEqual(mirrored.metadata, { intentional_wait: { reason: 'x' } });
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('a handoff written after completion dispatches TaskCompleted exactly once more', async () => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-coverage-'));
  const rootAgent = leadAgent();
  const board = {
    getTask: () => taskSnapshot({ status: 'completed', revision: 4, ownerName: 'architect' }),
  };
  const r = toolRig(stateRoot, { subagents: { rootOf: () => rootAgent }, agentTeams: board });
  const exec = { agent: childAgent() };
  try {
    tasks.writeTaskFile(
      stateRoot,
      LEAD_TEAM,
      tasks.canonicalTask(taskSnapshot({ status: 'completed', revision: 4 }), {}),
    );
    const first = await r.definition.execute(
      { task_id: 'task-1', metadata: { handoff: { produced: 'late' } } },
      exec,
    );
    assert.equal(first.revision, 4);
    assert.equal(r.calls.filter((event) => event.kind === 'task.completed').length, 1);
    // An identical re-write must not dispatch again: the mirror already carries
    // the handoff, so this call is not a late repair any more.
    await r.definition.execute({ task_id: 'task-1', metadata: { handoff: { produced: 'late' } } }, exec);
    assert.equal(r.calls.filter((event) => event.kind === 'task.completed').length, 1);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('pact_task_metadata errors clearly with no mirror and no board', async () => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-coverage-'));
  const r = toolRig(stateRoot, { subagents: { rootOf: () => leadAgent() } });
  try {
    await assert.rejects(
      r.definition.execute({ task_id: 'task-7', metadata: { a: 1 } }, { agent: childAgent() }),
      /no mirrored task task-7 and the shared task board is unavailable/,
    );
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('exportHarvestRoot sets, preserves and no-ops', () => {
  const fresh = {};
  assert.deepEqual(exportHarvestRoot({ stateRoot: '/tmp/state' }, fresh), {
    set: true,
    value: '/tmp/state',
  });
  assert.equal(fresh.CLAUDE_CONFIG_DIR, '/tmp/state');

  const preset = { CLAUDE_CONFIG_DIR: '/tmp/operator' };
  assert.deepEqual(exportHarvestRoot({ stateRoot: '/tmp/state' }, preset), {
    set: false,
    value: '/tmp/operator',
  });
  assert.equal(preset.CLAUDE_CONFIG_DIR, '/tmp/operator');

  const empty = {};
  assert.deepEqual(exportHarvestRoot({ stateRoot: '' }, empty), { set: false, value: undefined });
  assert.equal(empty.CLAUDE_CONFIG_DIR, undefined);
});

test('the TaskCompleted frame carries the lead session, team, owner and env root', () => {
  const event = events.taskEvent(
    { id: 'task-2', subject: 'the subject', revision: 4, owner: 'architect' },
    session(),
    LEAD_TEAM,
  );
  assert.equal(event.kind, 'task.completed');
  assert.equal(event.session.id, LEAD_SESSION);
  assert.equal(event.session.cwd, PROJECT_DIR);
  assert.equal(event.session.project_dir, PROJECT_DIR);
  assert.equal(event.team.name, LEAD_TEAM);
  // C1: the synthesized event is the root-session system projection of the
  // mirrored ledger revision, not a teammate-authored frame. It names the owner
  // but carries no actor.type, so the Python frame has no agent_type and the
  // v4.9.9 emitter writes the handoff itself instead of stepping aside.
  assert.deepEqual(event.actor, { role: 'unknown', name: 'architect' });
  assert.equal('type' in event.actor, false);
  assert.equal(event.task.id, 'task-2');
  assert.equal(event.task.subject, 'the subject');
  assert.equal(event.task.team_name, LEAD_TEAM);
  assert.equal(event.task.teammate_name, 'architect');
  assert.equal(event.task.status, 'completed');

  const env = {};
  exportHarvestRoot({ stateRoot: '/tmp/state' }, env);
  assert.equal(env.CLAUDE_CONFIG_DIR, '/tmp/state');
});

test('compact.post joins the summary and skips a failed compaction', async () => {
  const r = rig();
  try {
    const current = session();
    await r.ctx.emit('session/event', current, {
      type: 'compaction/summary',
      data: { compactionId: 'compact-2', summary: [{ type: 'text', text: 'one' }, { type: 'text', text: 'two' }] },
    });
    await r.ctx.emit('session/event', current, { type: 'compaction/end', data: { compactionId: 'compact-2' } });
    const emitted = r.calls.filter((event) => event.kind === 'compact.post');
    assert.equal(emitted.length, 1);
    assert.equal(emitted[0].payload.compact_summary, 'one\ntwo');
    assert.equal(emitted[0].session.id, LEAD_SESSION);

    await r.ctx.emit('session/event', current, {
      type: 'compaction/end',
      data: { compactionId: 'compact-3', error: 'failed' },
    });
    assert.equal(r.calls.filter((event) => event.kind === 'compact.post').length, 1);
  } finally {
    fs.rmSync(r.stateRoot, { recursive: true, force: true });
  }
});

test('a lead-session compaction produces a lead-shaped PostCompact frame', async () => {
  const r = rig();
  try {
    // The lead's agent/created is what captures the lead session id in wire().
    await r.ctx.emit('agent/created', { agent: leadAgent(), source: 'startup' });
    const current = session();
    await r.ctx.emit('session/event', current, {
      type: 'compaction/summary',
      data: { compactionId: 'c-lead', summary: [{ type: 'text', text: 'one' }, { type: 'text', text: 'two' }] },
    });
    await r.ctx.emit('session/event', current, { type: 'compaction/end', data: { compactionId: 'c-lead' } });

    const emitted = r.calls.filter((event) => event.kind === 'compact.post');
    assert.equal(emitted.length, 1);
    const frame = adapterFrame(emitted[0]);
    assert.equal(frame.hook_event_name, 'PostCompact');
    assert.equal(frame.agent_type, 'pact-orchestrator');
    assert.equal(frame.compact_summary, 'one\ntwo');
    assert.equal(frame.session_id, LEAD_SESSION);
  } finally {
    fs.rmSync(r.stateRoot, { recursive: true, force: true });
  }
});

test('a subagent or origin-unknown compaction keeps a non-lead frame', async () => {
  const r = rig();
  try {
    await r.ctx.emit('agent/created', { agent: leadAgent(), source: 'startup' });
    const childSession = {
      id: 'session-' + CHILD_SESSION,
      header: { cwd: PROJECT_DIR, origin: 'subagent' },
    };
    await r.ctx.emit('session/event', childSession, {
      type: 'compaction/summary',
      data: { compactionId: 'c-child', summary: [{ type: 'text', text: 'child summary' }] },
    });
    await r.ctx.emit('session/event', childSession, {
      type: 'compaction/end',
      data: { compactionId: 'c-child' },
    });
    const childEvent = r.calls.filter((event) => event.kind === 'compact.post').at(-1);
    const childFrame = adapterFrame(childEvent);
    assert.equal(childFrame.hook_event_name, 'PostCompact');
    assert.equal('agent_type' in childFrame, false);
    assert.equal(childFrame.compact_summary, 'child summary');

    // A session with no origin marker that is not the captured lead is
    // origin-unknown, and the reliable-signal rule keeps it non-lead.
    const otherSession = {
      id: 'session-' + 'ffffffff-1111-2222-3333-444444444444',
      header: { cwd: PROJECT_DIR },
    };
    await r.ctx.emit('session/event', otherSession, {
      type: 'compaction/summary',
      data: { compactionId: 'c-other', summary: [{ type: 'text', text: 'other summary' }] },
    });
    await r.ctx.emit('session/event', otherSession, {
      type: 'compaction/end',
      data: { compactionId: 'c-other' },
    });
    const otherEvent = r.calls.filter((event) => event.kind === 'compact.post').at(-1);
    assert.equal('agent_type' in adapterFrame(otherEvent), false);
  } finally {
    fs.rmSync(r.stateRoot, { recursive: true, force: true });
  }
});

test('a failed lead compaction emits no PostCompact event at all', async () => {
  const r = rig();
  try {
    await r.ctx.emit('agent/created', { agent: leadAgent(), source: 'startup' });
    const current = session();
    await r.ctx.emit('session/event', current, {
      type: 'compaction/summary',
      data: { compactionId: 'c-fail', summary: [{ type: 'text', text: 'doomed' }] },
    });
    await r.ctx.emit('session/event', current, {
      type: 'compaction/end',
      data: { compactionId: 'c-fail', error: 'summarizer failed' },
    });
    assert.equal(r.calls.filter((event) => event.kind === 'compact.post').length, 0);
  } finally {
    fs.rmSync(r.stateRoot, { recursive: true, force: true });
  }
});

test('the tool-result path alone mirrors and dispatches one completion', async () => {
  // No session/event is emitted here: deleting the tools/post-execute call site
  // must fail this test, which is what the review's mutation probe asked for.
  const rootAgent = leadAgent();
  const child = childAgent();
  const r = rig({ services: { subagents: { rootOf: () => rootAgent } } });
  try {
    tasks.writeTaskFile(
      r.stateRoot,
      LEAD_TEAM,
      tasks.canonicalTask(
        {
          id: 'task-1',
          subject: 'the subject',
          description: 'the description',
          status: 'in_progress',
          owner: 'architect',
          blockedBy: [],
          writeScopes: [],
          revision: 2,
        },
        { handoff: { produced: 'the work' } },
      ),
    );
    await r.ctx.emit(
      'tools/post-execute',
      execFor('team_task_update', { task_id: 'task-1', action: 'complete' }, { agent: child }),
      { isError: false, value: { ...taskSnapshot(), owner: 'architect' } },
      nextAllow,
    );
    assert.equal(r.calls.filter((event) => event.kind === 'task.completed').length, 1);
    const mirrored = tasks.readTaskFile(r.stateRoot, LEAD_TEAM, 'task-1');
    assert.equal(mirrored.status, 'completed');
    assert.equal(mirrored.metadata.handoff.produced, 'the work');
  } finally {
    fs.rmSync(r.stateRoot, { recursive: true, force: true });
  }
});

test('a deleted revision removes the mirror from both paths', async () => {
  const rootAgent = leadAgent();
  const child = childAgent();
  const r = rig({ services: { subagents: { rootOf: () => rootAgent } } });
  try {
    tasks.writeTaskFile(r.stateRoot, LEAD_TEAM, tasks.canonicalTask(taskSnapshot({ status: 'in_progress' }), {}));
    await r.ctx.emit('session/event', session(), {
      type: 'team/task',
      data: {
        version: 2,
        teamId: 'session-' + LEAD_SESSION,
        task: taskSnapshot({ status: 'deleted', revision: 4 }),
      },
    });
    assert.equal(fs.existsSync(tasks.taskFilePath(r.stateRoot, LEAD_TEAM, 'task-1')), false);

    tasks.writeTaskFile(
      r.stateRoot,
      LEAD_TEAM,
      tasks.canonicalTask(taskSnapshot({ id: 'task-2', status: 'in_progress' }), {}),
    );
    await r.ctx.emit(
      'tools/post-execute',
      execFor('team_task_update', { task_id: 'task-2', action: 'delete' }, { agent: child }),
      { isError: false, value: { ...taskSnapshot({ id: 'task-2', status: 'deleted' }), owner: 'architect' } },
      nextAllow,
    );
    assert.equal(fs.existsSync(tasks.taskFilePath(r.stateRoot, LEAD_TEAM, 'task-2')), false);
    assert.equal(r.calls.filter((event) => event.kind === 'task.completed').length, 0);
  } finally {
    fs.rmSync(r.stateRoot, { recursive: true, force: true });
  }
});

test('an unsafe task id is logged by the caller and never escapes the team dir', async () => {
  const rootAgent = leadAgent();
  const child = childAgent();
  const r = rig({ services: { subagents: { rootOf: () => rootAgent } } });
  try {
    const unsafe = { ...taskSnapshot({ id: '../escape', status: 'in_progress', revision: 1 }) };
    await r.ctx.emit('session/event', session(), {
      type: 'team/task',
      data: { version: 2, teamId: 'session-' + LEAD_SESSION, task: unsafe },
    });
    assert.match(r.ctx.warnings.join('\n'), /could not mirror task/);

    await r.ctx.emit(
      'tools/post-execute',
      execFor('team_task_update', { task_id: '../escape', action: 'complete' }, { agent: child }),
      { isError: false, value: { ...unsafe, status: 'completed' } },
      nextAllow,
    );
    assert.match(r.ctx.warnings.join('\n'), /could not mirror a task tool result/);
    assert.equal(fs.existsSync(path.join(r.stateRoot, 'escape.json')), false);
    assert.equal(fs.existsSync(path.join(r.stateRoot, 'tasks', 'escape.json')), false);
    assert.equal(r.calls.filter((event) => event.kind === 'task.completed').length, 0);
  } finally {
    fs.rmSync(r.stateRoot, { recursive: true, force: true });
  }
});

test('a revised handoff on a completed task dispatches exactly once more', async () => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-coverage-'));
  const rootAgent = leadAgent();
  const board = { getTask: () => taskSnapshot({ status: 'completed', revision: 5 }) };
  const r = toolRig(stateRoot, { subagents: { rootOf: () => rootAgent }, agentTeams: board });
  const exec = { agent: childAgent() };
  try {
    tasks.writeTaskFile(
      stateRoot,
      LEAD_TEAM,
      tasks.canonicalTask(taskSnapshot({ status: 'completed', revision: 5 }), {
        handoff: { produced: 'v1' },
      }),
    );
    await r.definition.execute({ task_id: 'task-1', metadata: { handoff: { produced: 'v2' } } }, exec);
    assert.equal(r.calls.filter((event) => event.kind === 'task.completed').length, 1);
    // Identical content is not a revision: the vendor marker would suppress it,
    // and the bridge must not even ask.
    await r.definition.execute({ task_id: 'task-1', metadata: { handoff: { produced: 'v2' } } }, exec);
    assert.equal(r.calls.filter((event) => event.kind === 'task.completed').length, 1);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('a teachback-only write on a completed task does not dispatch', async () => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-coverage-'));
  const rootAgent = leadAgent();
  const board = { getTask: () => taskSnapshot({ status: 'completed', revision: 5 }) };
  const r = toolRig(stateRoot, { subagents: { rootOf: () => rootAgent }, agentTeams: board });
  const exec = { agent: childAgent() };
  try {
    tasks.writeTaskFile(
      stateRoot,
      LEAD_TEAM,
      tasks.canonicalTask(taskSnapshot({ status: 'completed', revision: 5 }), {
        handoff: { produced: 'v1' },
      }),
    );
    await r.definition.execute(
      { task_id: 'task-1', metadata: { teachback_submit: { understanding: 'x' } } },
      exec,
    );
    assert.equal(r.calls.filter((event) => event.kind === 'task.completed').length, 0);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('pact_task_metadata rejects metadata over the 1 MiB serialized limit', async () => {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-coverage-'));
  const rootAgent = leadAgent();
  const board = { getTask: () => taskSnapshot({ status: 'pending', revision: 1 }) };
  const r = toolRig(stateRoot, { subagents: { rootOf: () => rootAgent }, agentTeams: board });
  try {
    assert.equal(r.definition.parameters.properties.task_id.maxLength, 128);
    assert.equal(r.definition.parameters.properties.metadata.maxProperties, 64);
    await assert.rejects(
      r.definition.execute(
        { task_id: 'task-1', metadata: { blob: 'x'.repeat(1024 * 1024 + 1) } },
        { agent: childAgent() },
      ),
      /1 MiB/,
    );
    assert.equal(fs.existsSync(tasks.taskFilePath(stateRoot, LEAD_TEAM, 'task-1')), false);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('compaction event ids are unique when the compaction id is missing', () => {
  const current = session();
  const first = events.compactEvent(current, undefined, 'a');
  const second = events.compactEvent(current, undefined, 'b');
  assert.notEqual(first.id, second.id);
  assert.match(first.id, /^evt_[a-f0-9]{16}$/);
  // The seed must strip the "session-" prefix like every other builder, so the
  // same session produces the same id whether it is passed prefixed or bare.
  const prefixed = events.compactEvent({ id: 'session-' + LEAD_SESSION, header: { cwd: PROJECT_DIR } }, 'same', 'x');
  const bare = events.compactEvent({ id: LEAD_SESSION, header: { cwd: PROJECT_DIR } }, 'same', 'x');
  assert.equal(prefixed.id, bare.id);
});

test('pact_task_metadata canonicalises as TaskUpdate and carries metadata to the gates', async () => {
  const r = rig();
  try {
    const args = {
      task_id: 'task-1',
      metadata: { teachback_submit: { understanding: 'the design is frozen' } },
    };
    await r.ctx.emit('tools/pre-execute', execFor('pact_task_metadata', args), nextAllow);
    await r.ctx.emit(
      'tools/post-execute',
      execFor('pact_task_metadata', args),
      { isError: false, value: { task_id: 'task-1', revision: 1, metadata_keys: ['teachback_submit'] } },
      nextAllow,
    );
    const pre = r.calls.find((event) => event.kind === 'tool.pre');
    assert.equal(pre.tool.canonical, 'TaskUpdate');
    assert.deepEqual(pre.tool.input.metadata, args.metadata);
    // G-36 regression: the gate reads tool_input["taskId"]
    // (task_lifecycle_gate.py:2609), so removing the translation fails here.
    assert.equal(pre.tool.input.taskId, 'task-1');
    const post = r.calls.find((event) => event.kind === 'tool.post');
    assert.equal(post.tool.canonical, 'TaskUpdate');
    assert.deepEqual(post.tool.input.metadata, args.metadata);
    assert.equal(post.tool.input.taskId, 'task-1');
  } finally {
    fs.rmSync(r.stateRoot, { recursive: true, force: true });
  }
});

test('team_task_update carries the camelCase keys the vendored task gates read', async () => {
  // task_lifecycle_gate.py:2196 keys the completion rules on
  // tool_input["status"] and :3134 keys claim bookkeeping on "in_progress";
  // before G-36 both reads saw only DSH's action= argument and stayed silent.
  const cases = [
    ['claim', 'in_progress'],
    ['complete', 'completed'],
    ['reopen', 'pending'],
    ['delete', 'deleted'],
  ];
  const r = rig();
  try {
    for (const [action, status] of cases) {
      const args = { task_id: 'task-7', expected_revision: 3, action };
      await r.ctx.emit('tools/pre-execute', execFor('team_task_update', args), nextAllow);
      const event = r.calls.filter((entry) => entry.kind === 'tool.pre').at(-1);
      assert.equal(event.tool.canonical, 'TaskUpdate');
      assert.equal(event.tool.input.taskId, 'task-7', action + ' must carry taskId');
      assert.equal(event.tool.input.status, status, action + ' must carry its status transition');
      // The native keys stay: DSH executes the call from these, and dropping
      // one would make the hook frame describe a different call.
      assert.equal(event.tool.input.task_id, 'task-7');
      assert.equal(event.tool.input.action, action);
      assert.equal(event.tool.input.expected_revision, 3);
    }
  } finally {
    fs.rmSync(r.stateRoot, { recursive: true, force: true });
  }
});

test('release and reassign statuses stay unmapped, DECLARED with their consumer (G-41)', async () => {
  // DECLARED (G-41), not a bug: DSH's store DOES move the status on release (to
  // pending) and on reassign (to in_progress with an owner, pending without).
  // The only vendored read site that keys on an in_progress transition is
  // task_lifecycle_gate.py:3110-3136 (background-work record extension), so the
  // mapping deliberately ships no status for those actions; the native action
  // still travels so the frame describes the call DSH executes.
  const r = rig();
  try {
    for (const action of ['edit', 'set_dependencies', 'reassign', 'release']) {
      await r.ctx.emit(
        'tools/pre-execute',
        execFor('team_task_update', { task_id: 'task-3', expected_revision: 1, action }),
        nextAllow,
      );
      const event = r.calls.filter((entry) => entry.kind === 'tool.pre').at(-1);
      assert.equal('status' in event.tool.input, false, action + ' must not invent a status');
      assert.equal(event.tool.input.action, action, action + ' keeps the native action');
      assert.equal(event.tool.input.taskId, 'task-3', action + ' keeps the canonical task id');
    }
  } finally {
    fs.rmSync(r.stateRoot, { recursive: true, force: true });
  }
});

test('the native field wins over an injected camelCase alias', async () => {
  // The host executes from task_id/action, so a stray Claude-shaped key a model
  // also supplied must not describe a different call (S1): task_id wins over a
  // pre-existing taskId, action wins over a pre-existing status, and a stray
  // addBlockedBy is removed when no qualifying write carries blocked_by.
  const r = rig();
  try {
    await r.ctx.emit(
      'tools/pre-execute',
      execFor('team_task_update', {
        task_id: 'task-7',
        taskId: 'task-stale',
        expected_revision: 3,
        action: 'claim',
        status: 'completed',
      }),
      nextAllow,
    );
    const event = r.calls.filter((entry) => entry.kind === 'tool.pre').at(-1);
    assert.equal(event.tool.input.taskId, 'task-7', 'task_id must win over an injected taskId');
    assert.equal(event.tool.input.status, 'in_progress', 'action must win over an injected status');

    await r.ctx.emit(
      'tools/pre-execute',
      execFor('team_task_update', {
        task_id: 'task-7',
        expected_revision: 4,
        action: 'claim',
        blocked_by: ['task-1'],
        addBlockedBy: ['task-stale'],
      }),
      nextAllow,
    );
    const blocked = r.calls.filter((entry) => entry.kind === 'tool.pre').at(-1);
    assert.equal('addBlockedBy' in blocked.tool.input, false, 'a claim must not carry blockers');
  } finally {
    fs.rmSync(r.stateRoot, { recursive: true, force: true });
  }
});

test('blocked_by is aliased only where the store applies it', async () => {
  // G-42/B1: DSH applies blocked_by on create and on set_dependencies only. On
  // every other update the store discards it, so aliasing it there presented
  // the owner+addBlockedBy composite that shared/dispatch_helpers.py:324-327
  // reads as terminal dispatch wiring -- which made handoff_ordering_gate.py's
  // dispatch-variety deny reachable for a write that wired no dependency.
  const r = rig();
  try {
    // A dependency list alone is an expressible write; A12 refuses a native
    // composite that also carries an ownership change before this point.
    for (const action of ['claim', 'complete', 'reopen', 'edit', 'reassign', 'release', 'delete']) {
      await r.ctx.emit(
        'tools/pre-execute',
        execFor('team_task_update', {
          task_id: 'task-2',
          expected_revision: 1,
          action,
          blocked_by: ['task-1'],
        }),
        nextAllow,
      );
      const event = r.calls.filter((entry) => entry.kind === 'tool.pre').at(-1);
      assert.equal(
        'addBlockedBy' in event.tool.input,
        false,
        action + ' carries blocked_by but the store discards it: no addBlockedBy may reach the gate',
      );
    }
  } finally {
    fs.rmSync(r.stateRoot, { recursive: true, force: true });
  }
});

test('owner is scoped to the writes DSH applies it on (G-40)', async () => {
  // Installed team_task_update applies owner only on reassign; on other writes
  // the bridge drops it. Installed team_task_create accepts no owner at all and
  // creates an UNOWNED pending task, so a raw owner is dropped there too. A frame
  // carrying owner + addBlockedBy is the composite
  // shared/dispatch_helpers.py:319-327 reads as terminal dispatch wiring --
  // which handoff_ordering_gate denies and task_lifecycle_gate E1 watches.
  const r = rig();
  try {
    for (const action of ['claim', 'complete', 'reopen', 'delete', 'edit', 'set_dependencies', 'release']) {
      await r.ctx.emit(
        'tools/pre-execute',
        execFor('team_task_update', {
          task_id: 'task-4',
          expected_revision: 1,
          action,
          owner: 'coder-x',
        }),
        nextAllow,
      );
      const event = r.calls.filter((entry) => entry.kind === 'tool.pre').at(-1);
      assert.equal(
        'owner' in event.tool.input,
        false,
        action + ' must not carry the owner DSH discards',
      );
      // The native keys DSH executes from stay untouched; this owner-only
      // write synthesizes no dependency alias on any action.
      assert.equal('addBlockedBy' in event.tool.input, false);
      assert.equal(event.tool.input.action, action);
      assert.equal(event.tool.input.task_id, 'task-4');
    }

    await r.ctx.emit(
      'tools/pre-execute',
      execFor('team_task_update', {
        task_id: 'task-4',
        expected_revision: 2,
        action: 'reassign',
        owner: 'architect',
      }),
      nextAllow,
    );
    const reassign = r.calls.filter((entry) => entry.kind === 'tool.pre').at(-1);
    assert.equal(reassign.tool.input.owner, 'architect', 'reassign keeps the owner');

    await r.ctx.emit(
      'tools/pre-execute',
      execFor('team_task_create', {
        subject: 'CODE: G-40',
        owner: 'architect',
        blocked_by: ['task-1'],
      }),
      nextAllow,
    );
    const create = r.calls.filter((entry) => entry.kind === 'tool.pre').at(-1);
    assert.equal(create.tool.canonical, 'TaskCreate');
    assert.equal(create.tool.input.subject, 'CODE: G-40');
    assert.equal('owner' in create.tool.input, false, 'installed create is unowned; raw owner is not projected');
    assert.deepEqual(create.tool.input.addBlockedBy, ['task-1']);
    assert.equal('addBlockedBy' in create.tool.input, true);
    assert.equal('blockedBy' in create.tool.input, false, 'no forged camelCase alias travels');
  } finally {
    fs.rmSync(r.stateRoot, { recursive: true, force: true });
  }
});

test('team_task_update blockers and team_task_create subject reach the gates', async () => {
  const r = rig();
  try {
    // DSH models the blocker list on the task write; Claude's TaskUpdate spells
    // it addBlockedBy, which handoff_ordering_gate.py:441 (via
    // shared/dispatch_helpers.py:326) reads as the dispatch-wiring shape.
    await r.ctx.emit(
      'tools/pre-execute',
      execFor('team_task_update', {
        task_id: 'task-2',
        expected_revision: 4,
        action: 'set_dependencies',
        blocked_by: ['task-1', 'task-0'],
      }),
      nextAllow,
    );
    const update = r.calls.filter((entry) => entry.kind === 'tool.pre').at(-1);
    assert.deepEqual(update.tool.input.addBlockedBy, ['task-1', 'task-0']);
    assert.equal('status' in update.tool.input, false);

    await r.ctx.emit(
      'tools/pre-execute',
      execFor('team_task_create', {
        subject: 'CODE: G-36',
        description: 'the work',
        blocked_by: ['task-1'],
      }),
      nextAllow,
    );
    const create = r.calls.filter((entry) => entry.kind === 'tool.pre').at(-1);
    assert.equal(create.tool.canonical, 'TaskCreate');
    assert.equal(create.tool.input.subject, 'CODE: G-36');
    assert.equal(create.tool.input.description, 'the work');
    assert.deepEqual(create.tool.input.addBlockedBy, ['task-1']);
  } finally {
    fs.rmSync(r.stateRoot, { recursive: true, force: true });
  }
});

test('a write whose store discards blocked_by cannot reach the dispatch-variety deny', { skip: !engineAvailable() }, async (t) => {
  // A parent shell that exports the gate's recommended `shadow` must not leak
  // into the hook child; workerEnv() pins deny explicitly (G-43).
  const previousVarietyMode = process.env.PACT_DISPATCH_VARIETY_MODE;
  process.env.PACT_DISPATCH_VARIETY_MODE = 'shadow';
  t.after(() => {
    if (previousVarietyMode === undefined) delete process.env.PACT_DISPATCH_VARIETY_MODE;
    else process.env.PACT_DISPATCH_VARIETY_MODE = previousVarietyMode;
  });

  // B1 end to end. The bridge's frame for a dependency-only edit carrying
  // blocked_by must not synthesize addBlockedBy: DSH discards that list on an
  // edit, and a synthesized owner+addBlockedBy is the composite
  // handoff_ordering_gate.py's dispatch-variety branch refuses. (A native
  // composite carrying owner is refused earlier by A12.) The liveness control
  // below presents the composite directly to the worker and must still be
  // refused, so the no-deny assertion cannot pass because the gate stopped.
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-b1-state-'));
  const project = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-dsh-b1-project-'));
  const raws = rig();
  t.after(() => {
    fs.rmSync(stateRoot, { recursive: true, force: true });
    fs.rmSync(project, { recursive: true, force: true });
    fs.rmSync(raws.stateRoot, { recursive: true, force: true });
  });

  await raws.ctx.emit(
    'tools/pre-execute',
    execFor('team_task_update', {
      task_id: 'task-99',
      expected_revision: 1,
      action: 'edit',
      blocked_by: ['task-47'],
    }),
    nextAllow,
  );
  const emitted = raws.calls.filter((entry) => entry.kind === 'tool.pre').at(-1);
  assert.equal('addBlockedBy' in emitted.tool.input, false, 'the edit frame must carry no addBlockedBy');

  // Seed what the real hooks resolve: session context, team config, work task.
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
    path.join(stateRoot, 'tasks', team, 'task-99.json'),
    JSON.stringify({
      id: 'task-99',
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

  const worker = new HarnessWorker({
    python: process.env.PACT_TEST_PYTHON ?? 'python3',
    pluginRoot,
    stateRoot,
    env: workerEnv(pythonRoot),
    timeoutMs: 60000,
  });
  t.after(() => worker.stop());

  const event = { ...emitted, session: { ...emitted.session, cwd: project, project_dir: project } };
  const fixed = await worker.evaluate(event);
  assert.match(fixed.meta.hook, /handoff_ordering_gate/, 'the gate must run for the frame');
  assert.equal(
    fixed.directives.filter((directive) => directive.kind === 'deny').length,
    0,
    'an edit carrying blocked_by must not produce the dispatch-variety deny',
  );

  // G-40 scopes the owner away, so the liveness control must present the
  // pre-fix composite explicitly: owner AND addBlockedBy, the shape
  // shared/dispatch_helpers.py:319-327 reads as terminal dispatch wiring.
  const control = await worker.evaluate({
    ...event,
    id: event.id + '-control',
    tool: { ...event.tool, input: { ...event.tool.input, addBlockedBy: ['task-47'], owner: 'coder-x' } },
  });
  assert.ok(
    control.directives.some(
      (directive) => directive.kind === 'deny' && /dispatch-variety/.test(String(directive.reason)),
    ),
    'the dispatch-variety deny must still fire when a composite frame is presented',
  );
});

test('the B1 worker env pins the dispatch-variety deny against inherited PACT_*', () => {
  const previousVarietyMode = process.env.PACT_DISPATCH_VARIETY_MODE;
  const previousHome = process.env.PACT_HOME;
  process.env.PACT_DISPATCH_VARIETY_MODE = 'shadow';
  process.env.PACT_HOME = '/tmp/pact-b1-leak';
  try {
    const env = workerEnv(pythonRoot);
    assert.equal(env.PACT_DISPATCH_VARIETY_MODE, 'deny');
    assert.deepEqual(
      Object.keys(env).filter((key) => key.startsWith('PACT_')).sort(),
      ['PACT_DISPATCH_VARIETY_MODE'],
    );
  } finally {
    if (previousVarietyMode === undefined) delete process.env.PACT_DISPATCH_VARIETY_MODE;
    else process.env.PACT_DISPATCH_VARIETY_MODE = previousVarietyMode;
    if (previousHome === undefined) delete process.env.PACT_HOME;
    else process.env.PACT_HOME = previousHome;
  }
});

test('a set_dependencies write carrying the owner cannot reach the dispatch-variety deny (G-40)', { skip: !engineAvailable() }, async (t) => {
  // G-40 live probe. A dependency-only set_dependencies call keeps its
  // addBlockedBy alias and carries no owner, so the composite
  // shared/dispatch_helpers.py:319-327 reads as terminal dispatch wiring never
  // leaves the bridge. (A raw call co-presenting an ownership change is refused
  // by A12 before normalization.) The liveness control presents the composite
  // DIRECTLY to the real hook and must still be refused, so the no-deny
  // assertion cannot pass because the gate stopped running.
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-g40-'));
  const project = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-g40-proj-'));
  const raws = rig();
  t.after(() => {
    fs.rmSync(stateRoot, { recursive: true, force: true });
    fs.rmSync(project, { recursive: true, force: true });
    fs.rmSync(raws.stateRoot, { recursive: true, force: true });
  });

  await raws.ctx.emit(
    'tools/pre-execute',
    execFor('team_task_update', {
      task_id: 'task-84',
      expected_revision: 1,
      action: 'set_dependencies',
      blocked_by: ['task-47'],
    }),
    nextAllow,
  );
  const emitted = raws.calls.filter((entry) => entry.kind === 'tool.pre').at(-1);
  assert.deepEqual(emitted.tool.input.addBlockedBy, ['task-47']);
  assert.equal('owner' in emitted.tool.input, false, 'a dependency-only write carries no owner');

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
    path.join(stateRoot, 'tasks', team, 'task-84.json'),
    JSON.stringify({
      id: 'task-84',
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

  const worker = new HarnessWorker({
    python: process.env.PACT_TEST_PYTHON ?? 'python3',
    pluginRoot,
    stateRoot,
    env: workerEnv(pythonRoot),
    timeoutMs: 60000,
  });
  t.after(() => worker.stop());

  const event = { ...emitted, session: { ...emitted.session, cwd: project, project_dir: project } };
  const fixed = await worker.evaluate(event);
  assert.match(fixed.meta.hook, /handoff_ordering_gate/, 'the gate must run for the frame');
  assert.equal(
    fixed.directives.filter((directive) => directive.kind === 'deny').length,
    0,
    'a scoped set_dependencies frame must not produce the dispatch-variety deny',
  );

  const control = await worker.evaluate({
    ...event,
    id: event.id + '-control',
    tool: { ...event.tool, input: { ...event.tool.input, owner: 'coder-x' } },
  });
  assert.ok(
    control.directives.some(
      (directive) => directive.kind === 'deny' && /dispatch-variety/.test(String(directive.reason)),
    ),
    'the composite control must still be refused',
  );
});
