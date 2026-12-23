import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';

import { normalizeConfig, registerPactAgent, registerStopAgent, wire } from '../index.js';
import * as lifecycle from '../lib/lifecycle.js';
import * as team from '../lib/team.js';

const TEAM = 'session-9e8b24c7';

function fakeCtx(services = {}) {
  const listeners = new Map();
  const warnings = [];
  return {
    warnings,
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
  normalizeConfig({ mode: 'shadow', enforceGates: [], ...overrides });

function depsFor(evaluate, ctx, extra = {}) {
  // Pass-through A18 ownership fixture for legacy lifecycle tests: no managed
  // block exists at the resolved target, so the upstream hook runs normally.
  const worker = {
    resolveProjectMemory: async ({ stateRoot: root }) => {
      const base = path.join(root ?? '/tmp/pact-lifecycle-fixture-state', 'resolved-project');
      return {
        type: 'resolve_project_memory', status: 'ok', ok: true,
        target: { path: path.join(base, 'CLAUDE.md'), base, realpath: base, exists: false, canonicalProjectRoot: base },
        baselinePath: path.join(base, 'pact-sessions', 'resolved-project', 'claude-md-baseline.json'),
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
  return {
    logger: ctx.logger,
    worker,
    projectMemoryGuard,
    evaluate,
    makeMessage: (text) => ({ role: 'user', content: [{ type: 'text', text }], source: { kind: 'pact-dsh' } }),
    ...extra,
  };
}

const nextAllow = async () => ({ kind: 'allow-from-next' });

function fixture() {
  return fs.mkdtempSync(path.join(os.tmpdir(), 'pact-lifecycle-'));
}

function leadAgent() {
  // DSH session ids are 'session-<uuid>'; this one derives TEAM above through
  // the bridge's own teamNameForSession, so the mirrored roster the test seeds
  // is the roster the stop/refusal/ledger code resolves.
  return {
    name: 'lead',
    session: { id: 'session-9e8b24c7-lead', header: { cwd: '/tmp/project' } },
    inject: () => {},
  };
}

function seedTeam(stateRoot, names = ['architect']) {
  team.ensureTeam(stateRoot, { teamName: TEAM, sessionId: 'lead-1', cwd: '/tmp/project' });
  for (const name of names) {
    team.recordMember(stateRoot, {
      teamName: TEAM,
      sessionId: 'lead-1',
      cwd: '/tmp/project',
      name,
      agentType: 'pact-' + name,
    });
  }
}

function stopDouble({ resolve = () => 'session-child-1', interruptError = null } = {}) {
  const interrupts = [];
  return {
    interrupts,
    rootOf: (agent) => agent,
    resolveName: async (caller, name) => resolve(name),
    interrupt: (targetId, authority) => {
      if (interruptError) throw interruptError;
      interrupts.push({ targetId, authority });
    },
  };
}

function stopDefinition(subagents, stateRoot) {
  const captured = {};
  const ctx = fakeCtx({
    tools: { register: (definition) => { captured.definition = definition; return () => {}; } },
    subagents,
  });
  registerStopAgent(ctx, settings({ stateRoot }), ctx.logger, {});
  return captured.definition;
}

// ─── W-L1: stop_agent ────────────────────────────────────────────────────────

test('stop_agent interrupts a known member with ancestor authority and finalises its roster entry', async () => {
  const stateRoot = fixture();
  try {
    seedTeam(stateRoot);
    const subagents = stopDouble();
    const definition = stopDefinition(subagents, stateRoot);
    const lead = leadAgent();

    const result = await definition.execute({ agent: 'architect' }, { agent: lead });
    assert.deepEqual(result, { stopped: true });
    assert.equal(subagents.interrupts.length, 1, 'the service was asked to interrupt exactly once');
    assert.equal(subagents.interrupts[0].targetId, 'session-child-1');
    assert.deepEqual(subagents.interrupts[0].authority, { kind: 'ancestor', agent: lead });

    const config = team.readTeam(stateRoot, TEAM);
    assert.deepEqual(config.members.map((member) => member.name), ['team-lead']);
    assert.deepEqual((config.stopped ?? []).map((entry) => entry.name), ['architect']);
    assert.equal(
      fs.existsSync(path.join(stateRoot, 'teams', TEAM, 'inboxes', 'architect.json')),
      false,
      'the inbox witness is removed with the roster entry',
    );

    const again = await definition.execute({ agent: 'architect' }, { agent: lead });
    assert.deepEqual(again, { stopped: true, already_stopped: true });
    assert.equal(subagents.interrupts.length, 1, 'a tombstoned name is not interrupted twice');
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('stop_agent treats an unknown name as already stopped without tombstoning it', async () => {
  const stateRoot = fixture();
  try {
    seedTeam(stateRoot);
    const subagents = stopDouble();
    const definition = stopDefinition(subagents, stateRoot);

    const result = await definition.execute({ agent: 'ghost' }, { agent: leadAgent() });
    assert.deepEqual(result, { stopped: true, already_stopped: true });
    assert.equal(subagents.interrupts.length, 0, 'an unknown name is never interrupted');
    const config = team.readTeam(stateRoot, TEAM);
    assert.equal(config.stopped, undefined, 'an unknown name must not poison a future spawn');
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('stop_agent treats a known member the service cannot resolve as already stopped, and still finalises it', async () => {
  const stateRoot = fixture();
  try {
    seedTeam(stateRoot);
    const notFound = Object.assign(new Error('agent name "architect" was not found'), {
      code: 'AGENT_NAME_NOT_FOUND',
    });
    const subagents = stopDouble({ resolve: () => { throw notFound; } });
    const definition = stopDefinition(subagents, stateRoot);

    const result = await definition.execute({ agent: 'architect' }, { agent: leadAgent() });
    assert.deepEqual(result, { stopped: true, already_stopped: true });
    assert.equal(subagents.interrupts.length, 0);
    const config = team.readTeam(stateRoot, TEAM);
    assert.deepEqual(config.members.map((member) => member.name), ['team-lead']);
    assert.deepEqual((config.stopped ?? []).map((entry) => entry.name), ['architect']);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('stop_agent surfaces an unauthorized interrupt and leaves the roster untouched', async () => {
  const stateRoot = fixture();
  try {
    seedTeam(stateRoot);
    const unauthorized = Object.assign(new Error('not an ancestor'), { code: 'UNAUTHORIZED' });
    const subagents = stopDouble({ interruptError: unauthorized });
    const definition = stopDefinition(subagents, stateRoot);

    await assert.rejects(
      definition.execute({ agent: 'architect' }, { agent: leadAgent() }),
      (error) => error?.code === 'UNAUTHORIZED',
    );
    const config = team.readTeam(stateRoot, TEAM);
    assert.deepEqual(config.members.map((member) => member.name), ['team-lead', 'architect']);
    assert.equal(config.stopped, undefined, 'a refused stop records no tombstone');
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('stop_agent requires a target name', async () => {
  const stateRoot = fixture();
  try {
    const definition = stopDefinition(stopDouble(), stateRoot);
    await assert.rejects(definition.execute({}, { agent: leadAgent() }), /agent/);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});


test('a branded unresolved token is treated as already stopped and finalises the roster (S3)', async () => {
  const stateRoot = fixture();
  try {
    seedTeam(stateRoot);
    const subagents = stopDouble({ resolve: () => 'architect' }); // targetId === name
    const definition = stopDefinition(subagents, stateRoot);
    const result = await definition.execute({ agent: 'architect' }, { agent: leadAgent() });
    assert.deepEqual(result, { stopped: true, already_stopped: true });
    assert.equal(subagents.interrupts.length, 1, 'the accepted no-op interrupt is still issued');
    const config = team.readTeam(stateRoot, TEAM);
    assert.deepEqual(config.members.map((member) => member.name), ['team-lead']);
    assert.deepEqual((config.stopped ?? []).map((entry) => entry.name), ['architect']);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('a non-lead caller cannot finalise a non-resident teammate (S2)', async () => {
  const stateRoot = fixture();
  try {
    seedTeam(stateRoot);
    const lead = leadAgent();
    const interrupts = [];
    const subagents = {
      rootOf: () => lead,
      resolveName: async () => 'architect', // branded token: no live activation
      interrupt: (targetId, authority) => interrupts.push({ targetId, authority }),
    };
    const definition = stopDefinition(subagents, stateRoot);
    const teammate = {
      name: 'reviewer',
      session: {
        id: 'session-child-9',
        header: { origin: 'subagent', cwd: '/tmp/project' },
      },
      parentSessionId: 'session-9e8b24c7-lead',
    };
    await assert.rejects(
      definition.execute({ agent: 'architect' }, { agent: teammate }),
      (error) => error?.code === 'UNAUTHORIZED',
      'a non-resident target needs explicit lead authority',
    );
    assert.equal(interrupts.length, 0);
    const config = team.readTeam(stateRoot, TEAM);
    assert.deepEqual(config.members.map((member) => member.name), ['team-lead', 'architect']);
    assert.equal(config.stopped, undefined, 'nothing is tombstoned without authority');
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('a re-recorded live member is stopped again, not called already-stopped (B1 membership-first)', async () => {
  const stateRoot = fixture();
  try {
    seedTeam(stateRoot);
    const subagents = stopDouble();
    const definition = stopDefinition(subagents, stateRoot);
    const lead = leadAgent();
    await definition.execute({ agent: 'architect' }, { agent: lead });
    assert.equal(subagents.interrupts.length, 1);

    // The cold review reversed the earlier same-name rule: a re-recorded member
    // is LIVE, and the vendor respawns the secretary under the same name, so the
    // live copy must be interrupted rather than reported already-stopped.
    team.recordMember(stateRoot, {
      teamName: TEAM,
      sessionId: 'lead-1',
      cwd: '/tmp/project',
      name: 'architect',
      agentType: 'pact-architect',
    });
    const again = await definition.execute({ agent: 'architect' }, { agent: lead });
    assert.deepEqual(again, { stopped: true }, 'membership, not the stale tombstone, decides');
    assert.equal(subagents.interrupts.length, 2, 'the live respawn is interrupted');
    const config = team.readTeam(stateRoot, TEAM);
    const tombstones = (config.stopped ?? []).filter((entry) => entry.name === 'architect');
    assert.equal(tombstones.length, 1, 'the re-record cleared it and the stop re-added one');
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('a resolveName authorization refusal propagates instead of reading as already exited', async () => {
  const stateRoot = fixture();
  try {
    seedTeam(stateRoot);
    const unauthorized = Object.assign(new Error('resolution refused'), { code: 'UNAUTHORIZED' });
    const subagents = stopDouble({
      resolve: () => {
        throw unauthorized;
      },
    });
    const definition = stopDefinition(subagents, stateRoot);
    await assert.rejects(
      definition.execute({ agent: 'architect' }, { agent: leadAgent() }),
      (error) => error?.code === 'UNAUTHORIZED',
      'an authority refusal must not be swallowed as already-exited',
    );
    const config = team.readTeam(stateRoot, TEAM);
    assert.deepEqual(config.members.map((member) => member.name), ['team-lead', 'architect']);
    assert.equal(config.stopped, undefined);
    assert.equal(subagents.interrupts.length, 0);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});


test('a same-name respawn is addressable: the refresh->bootstrap secretary stays live and stoppable (B1)', async () => {
  const stateRoot = fixture();
  try {
    seedTeam(stateRoot, ['secretary']);
    const subagents = stopDouble();
    const definition = stopDefinition(subagents, stateRoot);
    const lead = leadAgent();

    // The refresh -> bootstrap flow stops the old secretary, then respawns one
    // under the same name. The respawn MUST be addressable (the vendor's
    // mandatory flow), which the earlier permanent-tombstone rule broke.
    const first = await definition.execute({ agent: 'secretary' }, { agent: lead });
    assert.deepEqual(first, { stopped: true });
    assert.equal(subagents.interrupts.length, 1);
    team.recordMember(stateRoot, {
      teamName: TEAM,
      sessionId: 'lead-1',
      cwd: '/tmp/project',
      name: 'secretary',
      agentType: 'pact-secretary',
    });
    // B1: the re-record clears the stale tombstone in the same atomic write.
    let config = team.readTeam(stateRoot, TEAM);
    assert.equal(config.stopped, undefined, 're-recording a live member clears the tombstone');
    // A legacy config can still carry BOTH; a live member must win over it.
    const configFile = path.join(stateRoot, 'teams', TEAM, 'config.json');
    const stored = JSON.parse(fs.readFileSync(configFile, 'utf8'));
    stored.stopped = [{ name: 'secretary', at: Date.now(), reason: 'stop_agent' }];
    fs.writeFileSync(configFile, JSON.stringify(stored, null, 2) + '\n');

    const ctx = fakeCtx({ subagents: { rootOf: () => lead } });
    wire(ctx, settings({ stateRoot }), depsFor(async () => envelope([]), ctx));
    const send = {
      callId: 'send-live-secretary',
      name: 'send_message',
      arguments: { agent: 'secretary', message: 'bootstrap' },
      agent: lead,
    };
    const [decision] = await ctx.emit('tools/pre-execute', send, nextAllow);
    assert.deepEqual(decision, { kind: 'allow-from-next' }, 'a live member is addressable after a respawn');

    const second = await definition.execute({ agent: 'secretary' }, { agent: lead });
    assert.deepEqual(second, { stopped: true }, 'the live respawn is stopped, not called already-stopped');
    assert.equal(subagents.interrupts.length, 2, 'the live copy is interrupted');
    config = team.readTeam(stateRoot, TEAM);
    assert.deepEqual(config.members.map((member) => member.name), ['team-lead']);
    assert.deepEqual((config.stopped ?? []).map((entry) => entry.name), ['secretary']);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('a transient resolve error is surfaced and never tombstones a live teammate (B2)', async () => {
  const stateRoot = fixture();
  try {
    seedTeam(stateRoot);
    const transient = Object.assign(new Error('catalog unavailable'), { code: 'EIO' });
    const subagents = stopDouble({
      resolve: () => {
        throw transient;
      },
    });
    const definition = stopDefinition(subagents, stateRoot);
    await assert.rejects(
      definition.execute({ agent: 'architect' }, { agent: leadAgent() }),
      (error) => error?.code === 'STOP_AGENT_RESOLVE_FAILED',
      'only the vendor not-found signal may fabricate already_stopped',
    );
    const config = team.readTeam(stateRoot, TEAM);
    assert.deepEqual(config.members.map((member) => member.name), ['team-lead', 'architect']);
    assert.equal(config.stopped, undefined, 'a failed resolve never tombstones');
    assert.equal(subagents.interrupts.length, 0);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

// ─── W-L2 bridge half: tombstoned-send refusal + wake ledger ─────────────────

test('the bridge refuses a send to a tombstoned teammate with a stable reason', async () => {
  const stateRoot = fixture();
  try {
    seedTeam(stateRoot);
    team.removeMember(stateRoot, TEAM, 'architect');
    const ctx = fakeCtx({ subagents: { rootOf: (agent) => agent } });
    wire(ctx, settings({ stateRoot }), depsFor(async () => envelope([]), ctx));

    const exec = {
      callId: 'c1',
      name: 'send_message',
      arguments: { agent: 'architect', message: 'hello' },
      agent: leadAgent(),
    };
    const [denied] = await ctx.emit('tools/pre-execute', exec, nextAllow);
    assert.equal(denied.kind, 'deny');
    assert.match(String(denied.reason), /architect was stopped/);
    assert.match(String(denied.reason), /spawn a replacement/);

    const healthy = {
      callId: 'c2',
      name: 'send_message',
      arguments: { agent: 'architect-two', message: 'hello' },
      agent: leadAgent(),
    };
    const [allowed] = await ctx.emit('tools/pre-execute', healthy, nextAllow);
    assert.deepEqual(allowed, { kind: 'allow-from-next' }, 'a non-tombstoned target still proceeds');
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('a successful send to a team member lands a dispatch row, and a running status consumes it', async () => {
  const stateRoot = fixture();
  try {
    seedTeam(stateRoot, ['architect']);
    // The real service roots a child in the lead's tree (team attribution) and
    // reports the model-facing name; the status payload's agent.name is empty.
    const lead = leadAgent();
    const subagents = {
      rootOf: () => lead,
      namesOf: (agent) => ({ self: agent?.__memberName ?? 'architect' }),
    };
    const ctx = fakeCtx({ subagents });
    wire(ctx, settings({ stateRoot }), depsFor(async () => envelope([]), ctx));

    const exec = {
      callId: 'c3',
      name: 'send_message',
      arguments: { agent: 'architect', message: 'wake up' },
      agent: lead,
    };
    await ctx.emit('tools/post-execute', exec, { isError: false, value: { messageId: 'msg-1' } }, nextAllow);
    let rows = lifecycle.readWakeLedger(stateRoot, TEAM);
    assert.equal(rows.length, 1, 'one dispatch row');
    assert.equal(rows[0].to, 'architect');
    assert.equal(rows[0].messageId, 'msg-1');
    assert.equal(rows[0].from, 'lead');
    assert.equal(rows[0].consumed, undefined);

    await ctx.emit('agent/status', {
      status: 'running',
      agent: {
        name: '',
        __memberName: 'architect',
        session: { id: 'session-child-1', header: { cwd: '/tmp/project' } },
      },
    });
    rows = lifecycle.readWakeLedger(stateRoot, TEAM);
    assert.equal(rows.length, 2, 'one consumed row');
    assert.deepEqual(rows[1].to, 'architect');
    assert.equal(rows[1].consumed, true);
    assert.equal(rows[1].messageId, 'msg-1', 'the consumed row carries the dispatch id');
    assert.deepEqual(
      lifecycle.unconfirmedWakes(stateRoot, 'architect', TEAM),
      [],
      'a dispatch with a real messageId is consumed, not unconfirmed forever',
    );

    // A failed send and a send to a non-member write nothing.
    await ctx.emit('tools/post-execute', exec, { isError: true, error: { message: 'nope' } }, nextAllow);
    await ctx.emit(
      'tools/post-execute',
      { ...exec, callId: 'c4', arguments: { agent: 'stranger', message: 'hi' } },
      { isError: false, value: { messageId: 'msg-2' } },
      nextAllow,
    );
    assert.equal(lifecycle.readWakeLedger(stateRoot, TEAM).length, 2, 'neither a failure nor a non-member is ledgered');
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});


test('a successful send_message is wake-ledgered without populating the mirrored inbox witness (G-70)', async () => {
  // What this witness can and cannot prove: the DSH host owns native message
  // delivery and is not running here. The test feeds the bridge the successful
  // tools/post-execute result the host would deliver for a native send_message,
  // then checks the bridge's own observable effects. It proves the bridge
  // records the dispatch in the wake ledger while leaving the mirrored inbox
  // witness byte-for-byte at its static empty shape; it does not simulate the
  // host's delivery path or a live session's inbox.
  const stateRoot = fixture();
  try {
    seedTeam(stateRoot, ['architect']);
    const witness = path.join(stateRoot, 'teams', TEAM, 'inboxes', 'architect.json');
    const seededBytes = JSON.stringify({ name: 'architect', team: TEAM, messages: [] }, null, 2) + '\n';
    assert.equal(fs.readFileSync(witness, 'utf8'), seededBytes, 'the witness starts as the static empty mirror');

    const ctx = fakeCtx({ subagents: { rootOf: (agent) => agent } });
    wire(ctx, settings({ stateRoot }), depsFor(async () => envelope([]), ctx));
    const exec = {
      callId: 'g70-send-1',
      name: 'send_message',
      arguments: { agent: 'architect', message: 'first native message' },
      agent: leadAgent(),
    };
    await ctx.emit('tools/post-execute', exec, { isError: false, value: { messageId: 'native-msg-1' } }, nextAllow);
    const rows = lifecycle.readWakeLedger(stateRoot, TEAM);
    assert.equal(rows.length, 1, 'the accepted native send lands a wake-ledger dispatch row');
    assert.equal(rows[0].to, 'architect');
    assert.equal(rows[0].messageId, 'native-msg-1');
    assert.equal(fs.readFileSync(witness, 'utf8'), seededBytes, 'the mirrored inbox witness is never populated by the bridge');
    assert.deepEqual(JSON.parse(fs.readFileSync(witness, 'utf8')).messages, []);

    const second = { ...exec, callId: 'g70-send-2', arguments: { agent: 'architect', message: 'second native message' } };
    await ctx.emit('tools/post-execute', second, { isError: false, value: { messageId: 'native-msg-2' } }, nextAllow);
    assert.equal(lifecycle.readWakeLedger(stateRoot, TEAM).length, 2, 'a second accepted send adds another ledger row');
    assert.equal(fs.readFileSync(witness, 'utf8'), seededBytes, 'the witness still holds no messages after repeated native sends');
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('unconfirmedWakes matches consumption like the doctor: exact messageId or target+time', () => {
  const stateRoot = fixture();
  const other = fixture();
  try {
    // A dispatch with a real id confirmed by a legacy consumed row that omits
    // the id but is later for the same target.
    lifecycle.appendWakeRecord(stateRoot, TEAM, {
      at: '2026-01-01T00:00:00Z',
      from: 'lead',
      to: 'architect',
      messageId: 'msg-1',
    });
    lifecycle.appendWakeRecord(stateRoot, TEAM, { at: '2026-01-01T00:00:05Z', to: 'architect', consumed: true });
    assert.deepEqual(lifecycle.unconfirmedWakes(stateRoot, 'architect', TEAM), []);

    // A consumed row that predates the send does not confirm it.
    lifecycle.appendWakeRecord(stateRoot, TEAM, {
      at: '2026-01-01T00:01:00Z',
      from: 'lead',
      to: 'architect',
      messageId: 'msg-2',
    });
    assert.deepEqual(
      lifecycle.unconfirmedWakes(stateRoot, 'architect', TEAM).map((row) => row.messageId),
      ['msg-2'],
    );

    // Exact id match confirms even when the timestamps are unusable.
    lifecycle.appendWakeRecord(stateRoot, TEAM, {
      at: 'not-a-date',
      to: 'architect',
      consumed: true,
      messageId: 'msg-2',
    });
    assert.deepEqual(lifecycle.unconfirmedWakes(stateRoot, 'architect', TEAM), []);

    // Ids are authoritative when BOTH rows carry one: a different id on the
    // same target does not confirm, however the timestamps relate (S1).
    lifecycle.appendWakeRecord(stateRoot, TEAM, {
      at: '2026-01-01T00:02:00Z',
      from: 'lead',
      to: 'architect',
      messageId: 'msg-3',
    });
    lifecycle.appendWakeRecord(stateRoot, TEAM, {
      at: '2026-01-01T00:03:00Z',
      to: 'architect',
      consumed: true,
      messageId: 'msg-9',
    });
    assert.deepEqual(
      lifecycle.unconfirmedWakes(stateRoot, 'architect', TEAM).map((row) => row.messageId),
      ['msg-3'],
    );

    // Another target's consumption never confirms this target's send.
    lifecycle.appendWakeRecord(other, TEAM, {
      at: '2026-01-01T00:04:00Z',
      from: 'lead',
      to: 'architect',
      messageId: 'msg-4',
    });
    lifecycle.appendWakeRecord(other, TEAM, {
      at: '2026-01-01T00:05:00Z',
      to: 'reviewer',
      consumed: true,
      messageId: 'msg-4',
    });
    assert.deepEqual(
      lifecycle.unconfirmedWakes(other, 'architect', TEAM).map((row) => row.messageId),
      ['msg-4'],
    );
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
    fs.rmSync(other, { recursive: true, force: true });
  }
});



test('wake ledgers are per-team: another session cannot clear this one (S1)', () => {
  const stateRoot = fixture();
  const otherTeam = 'session-ffffffff';
  try {
    lifecycle.appendWakeRecord(stateRoot, TEAM, {
      at: '2026-01-01T00:00:00Z',
      from: 'lead',
      to: 'architect',
      messageId: 'msg-1',
    });
    // The same agent name in another session consumes its OWN dispatch only.
    lifecycle.appendWakeRecord(stateRoot, otherTeam, {
      at: '2026-01-01T00:00:05Z',
      to: 'architect',
      consumed: true,
      messageId: 'msg-1',
    });
    assert.equal(
      lifecycle.unconfirmedWakes(stateRoot, 'architect', TEAM).length,
      1,
      'team A keeps its unconfirmed wake',
    );
    assert.equal(
      lifecycle.unconfirmedWakes(stateRoot, 'architect', otherTeam).length,
      0,
      'team B sees its own consumption only',
    );
    assert.equal(
      fs.existsSync(path.join(stateRoot, 'pact-harness', 'wake-ledger-' + TEAM + '.jsonl')),
      true,
    );
    assert.equal(
      fs.existsSync(path.join(stateRoot, 'pact-harness', 'wake-ledger-' + otherTeam + '.jsonl')),
      true,
    );
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});


test('one consumption confirms at most one dispatch (S1)', () => {
  const stateRoot = fixture();
  try {
    lifecycle.appendWakeRecord(stateRoot, TEAM, {
      at: '2026-01-01T00:00:00Z',
      from: 'lead',
      to: 'architect',
      messageId: 'msg-1',
    });
    lifecycle.appendWakeRecord(stateRoot, TEAM, {
      at: '2026-01-01T00:00:01Z',
      from: 'lead',
      to: 'architect',
      messageId: 'msg-2',
    });
    // A legacy consumption without an id pairs only the OLDEST dispatch.
    lifecycle.appendWakeRecord(stateRoot, TEAM, {
      at: '2026-01-01T00:00:05Z',
      to: 'architect',
      consumed: true,
    });
    assert.deepEqual(
      lifecycle.unconfirmedWakes(stateRoot, 'architect', TEAM).map((row) => row.messageId),
      ['msg-2'],
      'the single consumption confirmed only the oldest dispatch',
    );
    // An exact messageId pairs its own dispatch.
    lifecycle.appendWakeRecord(stateRoot, TEAM, {
      at: '2026-01-01T00:00:06Z',
      to: 'architect',
      consumed: true,
      messageId: 'msg-2',
    });
    assert.deepEqual(lifecycle.unconfirmedWakes(stateRoot, 'architect', TEAM), []);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

// ─── Wake-consumed ordering (lifecycle-lane finding) ────────────────────────

test('a waking transition that lands before the dispatch row is still recorded as consumed', async () => {
  const stateRoot = fixture();
  try {
    seedTeam(stateRoot, ['architect']);
    const subagents = {
      rootOf: (agent) => agent,
      // The real status payload carries an empty agent.name; the service names it.
      namesOf: (agent) => ({ self: agent?.__memberName ?? 'architect' }),
    };
    const ctx = fakeCtx({ subagents });
    wire(ctx, settings({ stateRoot }), depsFor(async () => envelope([]), ctx));

    const send = {
      callId: 'wake-1',
      name: 'send_message',
      arguments: { agent: 'architect', message: 'wake up' },
      agent: leadAgent(),
    };
    await ctx.emit('tools/pre-execute', send, nextAllow);
    // The waking delivery enters running INSIDE the send: before post-execute.
    await ctx.emit('agent/status', {
      status: 'running',
      agent: { name: '', __memberName: 'architect', session: { id: 'session-child-1', header: { cwd: '/tmp/project' } } },
    });
    await ctx.emit('tools/post-execute', send, { isError: false, value: { messageId: 'msg-1' } }, nextAllow);

    const rows = lifecycle.readWakeLedger(stateRoot, TEAM);
    assert.equal(rows.length, 2, 'a dispatch and a consumed row');
    assert.equal(rows[0].to, 'architect');
    assert.equal(rows[0].messageId, 'msg-1');
    assert.equal(rows[1].to, 'architect');
    assert.equal(rows[1].consumed, true);
    assert.equal(rows[1].messageId, 'msg-1', 'the consumed row pairs by the dispatch id');
    assert.deepEqual(lifecycle.unconfirmedWakes(stateRoot, 'architect', TEAM), []);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('a running transition that predates the send does not confirm it', async () => {
  const stateRoot = fixture();
  try {
    seedTeam(stateRoot, ['architect']);
    const subagents = {
      rootOf: (agent) => agent,
      namesOf: (agent) => ({ self: agent?.__memberName ?? 'architect' }),
    };
    const ctx = fakeCtx({ subagents });
    wire(ctx, settings({ stateRoot }), depsFor(async () => envelope([]), ctx));

    // The target was already busy: no idle->running transition inside the send.
    await ctx.emit('agent/status', {
      status: 'running',
      agent: { name: '', __memberName: 'architect', session: { id: 'session-child-1', header: { cwd: '/tmp/project' } } },
    });
    const send = {
      callId: 'wake-2',
      name: 'send_message',
      arguments: { agent: 'architect', message: 'deliberately unconsumed' },
      agent: leadAgent(),
    };
    await ctx.emit('tools/pre-execute', send, nextAllow);
    await ctx.emit('tools/post-execute', send, { isError: false, value: { messageId: 'msg-2' } }, nextAllow);

    const rows = lifecycle.readWakeLedger(stateRoot, TEAM);
    assert.equal(rows.length, 1, 'only the dispatch row');
    assert.equal(rows[0].messageId, 'msg-2');
    assert.equal(lifecycle.unconfirmedWakes(stateRoot, 'architect', TEAM).length, 1, 'it stays unconfirmed');
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('a running transition that lands after the dispatch row is consumed by the status path', async () => {
  const stateRoot = fixture();
  try {
    seedTeam(stateRoot, ['architect']);
    // The status path resolves the agent's team through the tree root.
    const lead = leadAgent();
    const subagents = {
      rootOf: () => lead,
      namesOf: (agent) => ({ self: agent?.__memberName ?? 'architect' }),
    };
    const ctx = fakeCtx({ subagents });
    wire(ctx, settings({ stateRoot }), depsFor(async () => envelope([]), ctx));

    const send = {
      callId: 'wake-3',
      name: 'send_message',
      arguments: { agent: 'architect', message: 'wake later' },
      agent: leadAgent(),
    };
    await ctx.emit('tools/pre-execute', send, nextAllow);
    await ctx.emit('tools/post-execute', send, { isError: false, value: { messageId: 'msg-3' } }, nextAllow);
    await ctx.emit('agent/status', {
      status: 'running',
      agent: { name: '', __memberName: 'architect', session: { id: 'session-child-1', header: { cwd: '/tmp/project' } } },
    });

    const rows = lifecycle.readWakeLedger(stateRoot, TEAM);
    assert.equal(rows.length, 2);
    assert.equal(rows[1].consumed, true);
    assert.equal(rows[1].messageId, 'msg-3');
    assert.deepEqual(lifecycle.unconfirmedWakes(stateRoot, 'architect', TEAM), []);
  } finally {
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

// ─── Specialist address uses the spawn persona, not the lead's ──────────────

test('a pact_agent specialist with a caller-chosen label gets its own address, not the lead\'s', async () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-memory-home-'));
  const stateRoot = fixture();
  try {
    const injected = [];
    const captured = {};
    const lead = leadAgent();
    const child = {
      name: 'lane-teammate',
      session: {
        id: 'session-child-1',
        header: { origin: 'subagent', parentSession: lead.session.id, cwd: '/tmp/project' },
      },
      inject: (message) => injected.push(message),
    };
    const subagents = {
      rootOf: () => lead,
      startActivation: async (spec) => {
        captured.spec = spec;
        // The REAL ordering: agent/created fires while startActivation is in
        // flight, before the child id is returned to the bridge. The persona is
        // promoted to the session id there so the first assembly can resolve it.
        await ctx.emit('agent/created', { agent: child, source: 'startup' });
        captured.mapDuringSpawn =
          deps.childPersonas instanceof Map ? deps.childPersonas.get('child-1') : undefined;
        return { name: spec.name ?? 'child', childId: 'session-child-1' };
      },
    };
    const ctx = fakeCtx({
      tools: {
        register: (definition) => {
          captured.definition = definition;
          return () => {};
        },
      },
      subagents,
    });
    const deps = depsFor(async () => envelope([]), ctx, { home });
    deps.playbook = { personas: [{ name: 'pact-test-engineer', body: 'You test systems.' }] };
    const config = settings({ stateRoot });
    wire(ctx, config, deps);
    await registerPactAgent(ctx, config, ctx.logger, deps);
    // The lead activation establishes leadSessionId, the authority for the
    // pre-spawn label mapping (S3 fails closed without it).
    await ctx.emit('agent/created', { agent: lead, source: 'startup' });
    await captured.definition.execute(
      { subagent_type: 'pact-test-engineer', name: 'lane-teammate', prompt: 'do the work' },
      { agent: lead },
    );
    assert.equal(
      captured.mapDuringSpawn,
      'pact-test-engineer',
      'agent/created promotes the spawn mapping to the session id BEFORE startActivation returns',
    );
    assert.equal(
      deps.childPersonas.get('child-1'),
      'pact-test-engineer',
      'the session-id key is in place for the first assembly',
    );

    const texts = injected.map((message) => message.content[0].text);
    assert.ok(
      texts.some((text) => /PACT ROLE \(pact-test-engineer\)/.test(text)),
      'the spawn persona reaches the renamed child',
    );
    const address = texts.find((text) => /AGENT MEMORY \(compat #4\)/.test(text));
    assert.ok(address, 'the specialist receives an address');
    assert.match(address, /PACT-pact-test-engineer\/MEMORY\.md/, "it is the specialist's own index");
    assert.ok(!address.includes('PACT-pact-orchestrator'), "never the lead's address");
    assert.equal(
      fs.existsSync(
        path.join(home, '.claude', 'agent-memory', 'PACT-pact-test-engineer', 'MEMORY.md'),
      ),
      true,
    );
  } finally {
    fs.rmSync(home, { recursive: true, force: true });
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('a nested native subagent labelled like a PACT child gets no sibling address (S3)', async () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-memory-home-'));
  const stateRoot = fixture();
  try {
    const contexts = [];
    const ctx = fakeCtx({
      systemPrompt: {
        context: (section) => {
          contexts.push(section);
          return () => {};
        },
        getContextOrder: () => 120,
      },
    });
    const deps = depsFor(async () => envelope([]), ctx, { home });
    // The pre-spawn label evidence a pact_agent call leaves while startActivation
    // is in flight; a non-direct agent must not be able to spend it.
    deps.childPersonas = new Map([['lane-teammate', 'pact-test-engineer']]);
    wire(ctx, settings({ stateRoot }), deps);
    const lead = leadAgent();
    await ctx.emit('agent/created', { agent: lead, source: 'startup' });
    const section = contexts[0];
    assert.ok(section, 'the context section registers at lead activation');

    const nestedInjected = [];
    const nested = {
      name: 'lane-teammate',
      session: {
        id: 'session-native-9',
        header: { origin: 'subagent', parentSession: 'session-child-1', cwd: '/tmp/project' },
      },
      parentSessionId: 'session-child-1',
      inject: (message) => nestedInjected.push(message),
    };
    assert.equal(
      section.text({ agent: nested }),
      '',
      'a nested native subagent never carries the sibling address in its system prompt',
    );
    await ctx.emit('agent/created', { agent: nested, source: 'startup' });
    assert.equal(
      nestedInjected.filter((message) => /AGENT MEMORY \(compat #4\)/.test(message.content[0].text))
        .length,
      0,
      'and no address message is injected into it',
    );
    assert.equal(
      deps.childPersonas.get('lane-teammate'),
      'pact-test-engineer',
      'the non-direct agent did not consume the pre-spawn label evidence',
    );
  } finally {
    fs.rmSync(home, { recursive: true, force: true });
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

// ─── W-L7 bridge half: agent memory ─────────────────────────────────────────

test('provisionAgentMemory creates the compat-#4 directory and seeds MEMORY.md without overwriting', () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-memory-home-'));
  try {
    const first = lifecycle.provisionAgentMemory(home, 'pact-architect');
    assert.equal(first.created, true);
    assert.equal(
      first.path,
      path.join(home, '.claude', 'agent-memory', 'PACT-pact-architect', 'MEMORY.md'),
    );
    const directory = path.dirname(first.path);
    assert.equal(fs.statSync(directory).mode & 0o777, 0o700);
    assert.equal(fs.statSync(first.path).mode & 0o777, 0o600);
    const seeded = fs.readFileSync(first.path, 'utf8');
    assert.match(seeded, /PACT-pact-architect/);
    assert.match(seeded, /MEMORY-\*\.md and INDEX_\*\.md roll up a topic; ARCHIVE_\*\.md holds retired entries\./);

    const second = lifecycle.provisionAgentMemory(home, 'pact-architect');
    assert.equal(second.created, false);
    assert.equal(second.path, first.path);
    assert.equal(fs.readFileSync(first.path, 'utf8'), seeded, 'an existing index is never rewritten');

    fs.writeFileSync(first.path, '# custom index\n');
    lifecycle.provisionAgentMemory(home, 'pact-architect');
    assert.equal(fs.readFileSync(first.path, 'utf8'), '# custom index\n', 'a caller-authored index survives');
  } finally {
    fs.rmSync(home, { recursive: true, force: true });
  }
});

test('provisionAgentMemory refuses traversal-shaped persona names', () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-memory-home-'));
  try {
    for (const persona of ['../escape', 'a/b', 'pact architect', '', '..', 'x\\y', '.hidden']) {
      assert.throws(
        () => lifecycle.provisionAgentMemory(home, persona),
        TypeError,
        JSON.stringify(persona) + ' must be refused',
      );
    }
    assert.equal(fs.existsSync(path.join(home, '.claude', 'agent-memory')), false);
  } finally {
    fs.rmSync(home, { recursive: true, force: true });
  }
});

test('the injected memory address names the compat-#4 path and the index conventions', () => {
  const address = lifecycle.memoryAddress('/home/u/.claude/agent-memory/PACT-pact-architect/MEMORY.md');
  assert.match(address, /AGENT MEMORY \(compat #4\)/);
  assert.match(address, /\/agent-memory\/PACT-pact-architect\/MEMORY\.md/);
  assert.match(address, /MEMORY-\*\.md and INDEX_\*\.md roll up a topic; ARCHIVE_\*\.md holds retired entries\./);
});


test('provisionAgentMemory refuses a symlinked persona leaf and never touches the victim (B1)', () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-memory-home-'));
  try {
    const root = path.join(home, '.claude', 'agent-memory');
    fs.mkdirSync(root, { recursive: true });
    const victim = path.join(home, 'victim-dir');
    fs.mkdirSync(victim, { mode: 0o755 });
    fs.chmodSync(victim, 0o755);
    fs.symlinkSync(victim, path.join(root, 'PACT-evil'));
    assert.throws(
      () => lifecycle.provisionAgentMemory(home, 'evil'),
      (error) => error instanceof TypeError && /symlinked agent-memory/.test(error.message),
      'a symlinked persona leaf must be refused',
    );
    assert.equal(fs.statSync(victim).mode & 0o777, 0o755, 'the victim directory mode is untouched');
    assert.equal(fs.existsSync(path.join(victim, 'MEMORY.md')), false, 'no index is written through it');
  } finally {
    fs.rmSync(home, { recursive: true, force: true });
  }
});

test('provisionAgentMemory chmods only a directory it created (B1)', () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-memory-home-'));
  try {
    const existing = path.join(home, '.claude', 'agent-memory', 'PACT-pact-architect');
    fs.mkdirSync(existing, { recursive: true, mode: 0o755 });
    fs.chmodSync(existing, 0o755);
    const result = lifecycle.provisionAgentMemory(home, 'pact-architect');
    assert.equal(result.created, true);
    assert.equal(
      fs.statSync(existing).mode & 0o777,
      0o755,
      'an existing directory keeps its operator-managed mode',
    );
    assert.equal(fs.statSync(result.path).mode & 0o777, 0o600);
  } finally {
    fs.rmSync(home, { recursive: true, force: true });
  }
});

test('a legitimately symlinked agent-memory root still provisions (B1)', () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-memory-home-'));
  try {
    const shared = path.join(home, 'shared-memory');
    fs.mkdirSync(shared);
    fs.mkdirSync(path.join(home, '.claude'), { recursive: true });
    fs.symlinkSync(shared, path.join(home, '.claude', 'agent-memory'));
    const result = lifecycle.provisionAgentMemory(home, 'pact-architect');
    assert.equal(result.created, true);
    const directory = path.join(shared, 'PACT-pact-architect');
    assert.equal(fs.statSync(directory).mode & 0o777, 0o700);
    assert.equal(fs.existsSync(path.join(directory, 'MEMORY.md')), true);
  } finally {
    fs.rmSync(home, { recursive: true, force: true });
  }
});

// ─── W-L7 wire-level seams: address injection ───────────────────────────────

test('lead activation registers the compat-#4 memory address once through systemPrompt.context', async () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-memory-home-'));
  const stateRoot = fixture();
  try {
    const contexts = [];
    const ctx = fakeCtx({
      systemPrompt: {
        context: (section) => {
          contexts.push(section);
          return () => {};
        },
        getContextOrder: (name) => {
          assert.equal(name, 'SUBAGENT_DELEGATION');
          return 120;
        },
      },
    });
    const deps = depsFor(async () => envelope([]), ctx, { home });
    // The session-id mapping a PACT spawn promotes at agent/created; a native
    // subagent is unmapped (and may carry a colliding label — S3).
    deps.childPersonas = new Map([['child-1', 'pact-test-engineer']]);
    wire(ctx, settings({ stateRoot }), deps);
    const injected = [];
    const agent = {
      session: { id: 'session-9e8b24c7-lead', header: { cwd: '/tmp/project' } },
      name: 'lead',
      inject: (message) => injected.push(message),
    };
    await ctx.emit('agent/created', { agent, source: 'startup' });
    await ctx.emit('agent/created', { agent, source: 'startup' });
    assert.equal(contexts.length, 1, 'the context section registers once per process');
    assert.equal(contexts[0].name, 'pact:agent-memory');
    assert.equal(contexts[0].order, 125, 'the approved order is SUBAGENT_DELEGATION + 5');
    const leadAssembly = { agent };
    const teammateSession = {
      id: 'session-child-1',
      header: { origin: 'subagent', cwd: '/tmp/project' },
    };
    const mappedSpecialist = {
      agent: { name: 'lane-teammate', session: teammateSession, parentSessionId: 'session-9e8b24c7-lead' },
    };
    const nativeSpecialist = {
      agent: {
        name: 'architect',
        session: { id: 'session-child-2', header: { origin: 'subagent', cwd: '/tmp/project' } },
        parentSessionId: 'session-9e8b24c7-lead',
      },
    };
    const collidingNative = {
      agent: {
        name: 'lane-teammate',
        session: {
          id: 'session-native-9',
          header: { origin: 'subagent', parentSession: 'session-child-1', cwd: '/tmp/project' },
        },
        parentSessionId: 'session-child-1',
      },
    };
    assert.match(contexts[0].text(leadAssembly), /AGENT MEMORY \(compat #4\)/);
    assert.match(contexts[0].text(leadAssembly), /PACT-pact-orchestrator\/MEMORY\.md/);
    assert.equal(
      contexts[0].text(nativeSpecialist),
      '',
      "an unmapped specialist's assembly never carries the lead's address",
    );
    assert.match(
      contexts[0].text(mappedSpecialist),
      /PACT-pact-test-engineer\/MEMORY\.md/,
      'a PACT-spawned specialist gets its own address in its own assembly',
    );
    assert.ok(
      !contexts[0].text(mappedSpecialist).includes('PACT-pact-orchestrator'),
      'and never the lead\'s address',
    );
    assert.equal(
      contexts[0].text(collidingNative),
      '',
      'a nested native subagent with a colliding label never receives the sibling address (S3)',
    );
    assert.equal(contexts[0].text({}), '', 'a diagnostic assembly carries nothing');
    assert.equal(
      fs.existsSync(
        path.join(home, '.claude', 'agent-memory', 'PACT-pact-orchestrator', 'MEMORY.md'),
      ),
      true,
    );
    assert.ok(injected.length >= 2, 'each activation injects the naming map');
    assert.ok(
      injected.every((message) => /DSH naming notes/.test(message.content[0].text)),
      'the address rides the context section, never an injected message on this path',
    );
  } finally {
    fs.rmSync(home, { recursive: true, force: true });
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});

test('a spawned specialist is provisioned and told its compat-#4 address', async () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-memory-home-'));
  const stateRoot = fixture();
  try {
    const injected = [];
    const ctx = fakeCtx({});
    const deps = depsFor(async () => envelope([]), ctx, { home });
    deps.playbook = { personas: [{ name: 'pact-architect', body: 'You design systems.' }] };
    wire(ctx, settings({ stateRoot }), deps);
    const agent = {
      session: { id: 'session-child-1', header: { cwd: '/tmp/project' } },
      name: 'architect',
      parentSessionId: 'session-9e8b24c7-lead',
      inject: (message) => injected.push(message),
    };
    await ctx.emit('agent/created', { agent, source: 'startup' });
    const texts = injected.map((message) => message.content[0].text);
    assert.ok(texts.some((text) => /PACT ROLE \(pact-architect\)/.test(text)));
    assert.ok(
      texts.some(
        (text) =>
          /AGENT MEMORY \(compat #4\)/.test(text) &&
          /PACT-pact-architect\/MEMORY\.md/.test(text),
      ),
      'the address message names the compat-#4 index path',
    );
    assert.equal(
      fs.existsSync(path.join(home, '.claude', 'agent-memory', 'PACT-pact-architect', 'MEMORY.md')),
      true,
    );
  } finally {
    fs.rmSync(home, { recursive: true, force: true });
    fs.rmSync(stateRoot, { recursive: true, force: true });
  }
});
