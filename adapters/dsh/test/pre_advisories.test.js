import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';

import { normalizeConfig, wire } from '../index.js';

const ALLOW = { kind: 'allow-from-next' };

function makeHarness(t, { envelope, config = {}, agentInject = true, services = {} }) {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-pre-adv-'));
  t.after(() => fs.rmSync(stateRoot, { recursive: true, force: true }));
  const listeners = new Map();
  const warnings = [];
  const infos = [];
  const logger = {
    info(message) { infos.push(String(message)); },
    warn(message) { warnings.push(String(message)); },
    error() {},
  };
  let serviceMap = { ...services };
  const ctx = {
    logger,
    get(name) { return serviceMap[name]; },
    on(name, fn) {
      if (!listeners.has(name)) listeners.set(name, []);
      listeners.get(name).push(fn);
      return () => {};
    },
  };
  const evaluated = [];
  const injected = [];
  let nextCalls = 0;
  const deps = {
    logger,
    evaluate: async (event) => {
      evaluated.push(event);
      return typeof envelope === 'function' ? envelope(event, evaluated.length) : envelope;
    },
    makeMessage: (text) => ({ role: 'user', content: [{ type: 'text', text }], source: { kind: 'pact-dsh' } }),
  };
  const settings = normalizeConfig({ mode: 'shadow', stateRoot, ...config });
  wire(ctx, settings, deps);
  const agent = {
    session: { id: 'session-pre-adv', header: { cwd: stateRoot } },
    name: 'lead',
    sessionId: 'sess-1',
  };
  if (agentInject) {
    agent.inject = typeof agentInject === 'function'
      ? agentInject
      : async (message) => { injected.push(message); };
  }
  async function pre(name, args, extra = {}) {
    const exec = {
      callId: 'call-' + (evaluated.length + nextCalls + 1),
      name,
      arguments: args,
      agent,
      ...extra,
    };
    let result;
    for (const listener of listeners.get('tools/pre-execute') ?? []) {
      result = await listener(exec, async () => { nextCalls += 1; return ALLOW; });
    }
    return { result, exec };
  }
  return { stateRoot, warnings, infos, logger, ctx, evaluated, injected, agent, pre, listeners, deps, settings, get nextCalls() { return nextCalls; }, services: (next) => { serviceMap = { ...serviceMap, ...next }; } };
}

const inject = (text, extra = {}) => ({ kind: 'inject', text, target: 'step', source: 'pact', gate: 'dispatch_gate', ...extra });
const notify = (text, extra = {}) => ({ kind: 'notify', text, level: 'warning', gate: 'handoff_ordering_gate', ...extra });
const v1 = (directives) => ({ v: 1, directives, meta: { hook: 'test', event: 'tool.pre', adapter: 'dsh' } });

test('inject_once_on_allowed', async (t) => {
  const h = makeHarness(t, { envelope: v1([inject('first advisory'), inject('second advisory', { gate: 'task_claim_gate' })]) });
  const { result, exec } = await h.pre('bash', { command: 'true' });
  assert.deepEqual(result, ALLOW);
  assert.equal(h.nextCalls, 1);
  assert.equal(h.evaluated.length, 1);
  assert.equal(h.injected.length, 2, 'one inject call per admitted inject directive');
  assert.deepEqual(h.injected.map((m) => m.content[0].text), ['first advisory', 'second advisory']);
  assert.deepEqual(exec.arguments, { command: 'true' });
  assert.deepEqual(h.warnings, []);
});

test('notify_logged_not_injected', async (t) => {
  const h = makeHarness(t, { envelope: v1([notify('missing handoff advisory'), inject('claim advisory', { gate: 'task_claim_gate' })]) });
  const { result } = await h.pre('bash', { command: 'true' });
  assert.deepEqual(result, ALLOW);
  assert.equal(h.injected.length, 1);
  assert.equal(h.injected[0].content[0].text, 'claim advisory');
  assert.equal(h.warnings.filter((line) => line.includes('PACT advisory (handoff_ordering_gate): missing handoff advisory')).length, 1);
  assert.ok(!h.injected.some((m) => JSON.stringify(m).includes('missing handoff advisory')), 'notify is never injected');
});

test('absent_sink_warns_once', async (t) => {
  const h = makeHarness(t, { agentInject: false, envelope: v1([inject('one'), inject('two', { gate: 'task_claim_gate' })]) });
  const { result } = await h.pre('bash', { command: 'true' });
  assert.deepEqual(result, ALLOW)
  const unavailable = h.warnings.filter((line) => line.includes('INJECT_SINK_UNAVAILABLE'));
  assert.equal(unavailable.length, 1, 'one structured warning for the call despite two injects');
  const payload = JSON.parse(unavailable[0].slice(unavailable[0].indexOf('{')));
  assert.equal(payload.code, 'INJECT_SINK_UNAVAILABLE');
  assert.deepEqual(payload.gates, ['dispatch_gate', 'task_claim_gate']);
  assert.equal(payload.textBound, 4000);
  assert.equal(payload.delivery, 'not_delivered');
});

test('failed_sink_warns_not_delivered_and_keeps_allow', async (t) => {
  const attempts = [];
  const h = makeHarness(t, {
    agentInject: async (message) => { attempts.push(message.content[0].text); throw new Error('inject sink closed'); },
    envelope: v1([inject('one'), inject('two', { gate: 'task_claim_gate' })]),
  });
  const { result } = await h.pre('bash', { command: 'true' });
  assert.deepEqual(result, ALLOW, 'sink failure never turns an allowed tool into a deny');
  assert.equal(h.nextCalls, 1);
  assert.deepEqual(attempts, ['one', 'two'], 'each admitted inject is attempted once in order');
  const failed = h.warnings.filter((line) => line.includes('INJECT_SINK_FAILED'));
  assert.equal(failed.length, 2);
  assert.deepEqual(failed.map((line) => {
    const payload = JSON.parse(line.slice(line.indexOf('{')));
    assert.equal(payload.code, 'INJECT_SINK_FAILED');
    assert.equal(payload.reason, 'inject sink closed');
    assert.equal(payload.delivery, 'not_delivered');
    return payload.gate;
  }), ['dispatch_gate', 'task_claim_gate']);
  assert.equal(h.warnings.some((line) => line.includes('INJECT_SINK_UNAVAILABLE')), false);
});

test('refusal_suppresses_inject_and_keeps_deny', async (t) => {
  const enforced = makeHarness(t, {
    config: { mode: 'enforce' },
    envelope: v1([
      { kind: 'deny', reason: 'merge blocked', gate: 'merge_guard_pre' },
      notify('should not render'),
      inject('should not inject', { gate: 'merge_guard_pre' }),
    ]),
  });
  const { result } = await enforced.pre('bash', { command: 'true' });
  assert.deepEqual(result, { kind: 'deny', reason: 'merge blocked' });
  assert.deepEqual(Object.keys(result).sort(), ['kind', 'reason']);
  assert.equal(enforced.nextCalls, 0);
  assert.equal(enforced.injected.length, 0);
  assert.ok(!enforced.warnings.some((line) => line.includes('PACT advisory') || line.includes('should not render')));

  const shadowed = makeHarness(t, {
    config: { mode: 'shadow', gates: { merge_guard_pre: 'shadow' } },
    envelope: v1([
      { kind: 'deny', reason: 'merge would block', gate: 'merge_guard_pre' },
      inject('should not inject in shadow refusal', { gate: 'merge_guard_pre' }),
    ]),
  });
  const shadowResult = await shadowed.pre('bash', { command: 'true' });
  assert.deepEqual(shadowResult.result, ALLOW);
  assert.equal(shadowed.injected.length, 0);
  assert.ok(shadowed.warnings.some((line) => line.includes('PACT would have denied (merge_guard_pre)')));

  for (const blocking of [
    { kind: 'ask', reason: 'approve?', gate: 'merge_guard_pre' },
    { kind: 'cancel', gate: 'merge_guard_pre' },
  ]) {
    const h = makeHarness(t, { config: { mode: 'enforce' }, envelope: v1([blocking, inject('suppressed', { gate: 'merge_guard_pre' })]) });
    const { result: decision } = await h.pre('bash', { command: 'true' });
    assert.equal(decision.kind, blocking.kind);
    assert.equal(h.injected.length, 0);
    assert.equal(h.warnings.filter((line) => line.includes('PACT advisory')).length, 0);
  }

  /* Native ask defer still calls next() without additive injects. */
  const nativeAsk = makeHarness(t, {
    config: { mode: 'enforce' },
    envelope: v1([{ kind: 'ask', reason: 'plan approval', gate: 'merge_guard_pre' }, inject('suppressed on native ask')]),
  });
  const nativeResult = await nativeAsk.pre('exit_plan_mode', {});
  assert.deepEqual(nativeResult.result, ALLOW);
  assert.equal(nativeAsk.injected.length, 0);
});

test('off_emits_nothing', async (t) => {
  const h = makeHarness(t, {
    config: { mode: 'shadow', gates: { dispatch_gate: 'off', handoff_ordering_gate: 'off' } },
    envelope: v1([inject('off inject'), notify('off notify')]),
  });
  const { result } = await h.pre('bash', { command: 'true' });
  assert.deepEqual(result, ALLOW);
  assert.equal(h.injected.length, 0);
  assert.ok(!h.warnings.some((line) => line.includes('PACT advisory') || line.includes('off notify')));
  assert.equal(h.evaluated.length, 1, 'hook still evaluated; only rendering is off');

  const allOff = makeHarness(t, { config: { mode: 'off' }, envelope: v1([inject('none')]) });
  assert.equal((allOff.listeners.get('tools/pre-execute') ?? []).length, 0);
});

test('composite_warns_and_mutates_nothing', async (t) => {
  const h = makeHarness(t, { envelope: v1([]) });
  const variants = [
    { task_id: 'task-1', owner: 'coder-x', blocked_by: ['task-2'] },
    { task_id: 'task-1', user: 'coder-x', addBlocks: ['task-2'] },
    { task_id: 'task-1', agent: 'coder-x', addBlockedBy: ['task-2'] },
    { task_id: 'task-1', owner: 'coder-x', action: 'set_dependencies', blocked_by: ['task-2'] },
  ];
  for (const args of variants) {
    const { result, exec } = await h.pre('team_task_update', args);
    assert.equal(result.kind, 'deny');
    assert.match(result.reason, /^COMPOSITE_TASK_WRITE_UNREPRESENTABLE:/);
    assert.match(result.reason, /refused/i);
    assert.match(result.reason, /no task state was changed/i);
    assert.equal(h.evaluated.length, 0, 'no hook/upstream mutation path for composite call');
    assert.equal(h.nextCalls, 0, 'mutating next() is never invoked');
    assert.deepEqual(exec.arguments, args, 'caller args are left intact, no fabricated canonical input');
    const warnings = h.warnings.filter((line) => line.includes('COMPOSITE_TASK_WRITE_UNREPRESENTABLE'));
    assert.equal(warnings.length, variants.indexOf(args) + 1, 'one visible structured warning per refused call');
  }
  /* Ordinary single-field writes are unaffected and reach the normal path. */
  const dependencyOnly = await h.pre('team_task_update', { task_id: 'task-1', blocked_by: ['task-2'] });
  assert.deepEqual(dependencyOnly.result, ALLOW);
  assert.equal(h.evaluated.length, 1);
  const ownerOnly = await h.pre('team_task_update', { task_id: 'task-1', owner: 'coder-x' });
  assert.deepEqual(ownerOnly.result, ALLOW);
  assert.equal(h.evaluated.length, 2);
  assert.equal(h.warnings.filter((line) => line.includes('COMPOSITE_TASK_WRITE_UNREPRESENTABLE')).length, variants.length);
});
