import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';

import { normalizeConfig, wire } from '../index.js';
import * as decisions from '../lib/decisions.js';

const ALLOW = { kind: 'allow-from-next' };
const hookMeta = { hook: 'stop_background_gate', event: 'tool.pre', adapter: 'dsh' };
const v1 = (directives, meta = hookMeta) => ({ v: 1, directives, meta });
const v2 = (directives, meta = hookMeta) => ({ v: 2, directives, meta });
const turnStop = (stopReason = 'background job still running', extra = {}) => ({ kind: 'turn_stop', continue: false, stop_reason: stopReason, ...extra });
const deny = (reason = 'merge blocked by hook', gate = 'merge_guard_pre') => ({ kind: 'deny', reason, gate });
const inject = (text, gate = 'dispatch_gate', extra = {}) => ({ kind: 'inject', text, gate, target: 'step', source: 'pact', ...extra });
const notify = (text, gate = 'handoff_ordering_gate', extra = {}) => ({ kind: 'notify', text, gate, level: 'warning', ...extra });

function makeWire(t, { envelope, mode = 'shadow', gates = {} }) {
  const stateRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-turnstop-'));
  t.after(() => fs.rmSync(stateRoot, { recursive: true, force: true }));
  const listeners = new Map();
  const warnings = [];
  const infos = [];
  const logger = { info: (m) => infos.push(String(m)), warn: (m) => warnings.push(String(m)), error() {} };
  const ctx = {
    logger,
    get() { return undefined; },
    on(name, fn) { if (!listeners.has(name)) listeners.set(name, []); listeners.get(name).push(fn); return () => {}; },
  };
  const evaluated = [];
  const injected = [];
  let nextCalls = 0;
  const deps = {
    logger,
    evaluate: async (event) => { evaluated.push(event); return envelope; },
    makeMessage: (text) => ({ role: 'user', content: [{ type: 'text', text }], source: { kind: 'pact-dsh' } }),
  };
  const settings = normalizeConfig({ mode, stateRoot, gates });
  wire(ctx, settings, deps);
  const agent = {
    session: { id: 'session-stop-test', header: { cwd: stateRoot } },
    name: 'lead',
    inject: async (message) => { injected.push(message); },
  };
  async function pre(name = 'bash', args = { command: 'true' }, extra = {}) {
    const exec = { callId: 'call-stop-1', name, arguments: args, agent, ...extra };
    let result;
    for (const listener of listeners.get('tools/pre-execute') ?? []) {
      result = await listener(exec, async () => { nextCalls += 1; return ALLOW; });
    }
    return { result, exec };
  }
  return { stateRoot, warnings, infos, evaluated, injected, pre, settings, get nextCalls() { return nextCalls; } };
}

function stopLogs(warnings) {
  return warnings
    .filter((line) => line.startsWith('pact-dsh: turn_stop_requested '))
    .map((line) => JSON.parse(line.slice(line.indexOf('{'))));
}

test('reject_v1_turn_stop', () => {
  const bad = v1([turnStop()]);
  const rejected = decisions.validateEnvelope(bad);
  assert.equal(rejected.ok, false);
  assert.match(rejected.reason, /turn_stop requires envelope v2/);
  assert.equal(decisions.turnStopOf(bad), null);
  /* The v1 wire path never treats it as a turn stop either. */
  assert.equal(decisions.turnStopOf(v1([deny(), turnStop()])), null);
  assert.deepEqual(decisions.validateEnvelope(v1([deny()])), { ok: true, v: 1, directives: [deny()] });
  const good = v2([deny(), turnStop('job is running')]);
  assert.equal(decisions.validateEnvelope(good).ok, true);
  assert.deepEqual(decisions.turnStopOf(good), { continue: false, stopReason: 'job is running' });
});

test('reject_unknown_version_and_kind', () => {
  for (const value of [null, undefined, 'x', 7, [], true]) {
    assert.equal(decisions.validateEnvelope(value).ok, false, 'non-object envelope ' + String(value));
    assert.equal(decisions.turnStopOf(value), null);
  }
  for (const version of [undefined, null, 0, 3, 1.5, '2', true, false, -1, Number.NaN, Number.POSITIVE_INFINITY]) {
    const checked = decisions.validateEnvelope({ v: version, directives: [], meta: hookMeta });
    assert.equal(checked.ok, false, 'bad version ' + String(version));
    assert.equal(decisions.turnStopOf({ v: version, directives: [turnStop()], meta: hookMeta }), null);
  }
  for (const envelope of [
    { v: 1 },
    { v: 1, directives: null },
    { v: 1, directives: 'deny' },
    { v: 1, directives: {} },
    { v: 2, directives: [], meta: 'not-an-object' },
    { v: 2, directives: [], meta: [] },
    { v: 2, directives: [], extra: true },
    { v: 1, directives: [null] },
    { v: 1, directives: ['deny'] },
    { v: 1, directives: [{ kind: 'teleport' }] },
    { v: 1, directives: [{ kind: 42 }] },
    { v: 1, directives: [{ reason: 'missing kind' }] },
    { v: 2, directives: [turnStop(), { kind: 'unknown_v2_kind' }] },
  ]) {
    assert.equal(decisions.validateEnvelope(envelope).ok, false, JSON.stringify(envelope));
    assert.equal(decisions.turnStopOf(envelope), null);
  }
  /* Unknown directives under a valid-looking prefix are not silently skipped. */
  const withBadAfterGood = v2([deny(), turnStop(), { kind: 'mystery' }]);
  assert.equal(decisions.validateEnvelope(withBadAfterGood).ok, false);
  assert.equal(decisions.turnStopOf(withBadAfterGood), null);
});

test('malformed_turn_stop_rejected', () => {
  const malformed = [
    { kind: 'turn_stop', stop_reason: 'missing continue' },
    { kind: 'turn_stop', continue: true, stop_reason: 'continue true' },
    { kind: 'turn_stop', continue: 0, stop_reason: 'continue zero' },
    { kind: 'turn_stop', continue: 'false', stop_reason: 'continue string' },
    { kind: 'turn_stop', continue: null, stop_reason: 'continue null' },
    { kind: 'turn_stop', continue: false },
    { kind: 'turn_stop', continue: false, stop_reason: '' },
    { kind: 'turn_stop', continue: false, stop_reason: 42 },
    { kind: 'turn_stop', continue: false, stop_reason: { text: 'x' } },
    { kind: 'turn_stop', continue: false, stop_reason: null },
    { kind: 'turn_stop', continue: false, stop_reason: 'ok', stopReason: 'wrong key' },
    { kind: 'turn_stop', continue: false, stop_reason: 'ok', source: 'pact' },
    { kind: 'turn_stop', continue: false, stop_reason: 'ok', gate: 'stop_background_gate' },
    { kind: 'turn_stop', continue: false, stop_reason: 'x'.repeat(decisions.TURN_STOP_REASON_MAX_CHARS + 1) },
  ];
  for (const directive of malformed) {
    const envelope = v2([deny(), directive]);
    const checked = decisions.validateEnvelope(envelope);
    assert.equal(checked.ok, false, JSON.stringify(directive).slice(0, 120));
    assert.equal(decisions.turnStopOf(envelope), null);
  }
  const duplicate = v2([turnStop('one'), turnStop('two')]);
  assert.equal(decisions.validateEnvelope(duplicate).ok, false);
  assert.equal(decisions.turnStopOf(duplicate), null);
  const max = 'r'.repeat(decisions.TURN_STOP_REASON_MAX_CHARS);
  assert.equal(decisions.turnStopOf(v2([turnStop(max)])).stopReason.length, decisions.TURN_STOP_REASON_MAX_CHARS);
});

test('additive_off_and_shadow_filter', () => {
  const list = [
    inject('dispatch advice', 'dispatch_gate'),
    notify('handoff warning', 'handoff_ordering_gate'),
    inject('claim advice', 'task_claim_gate'),
    { kind: 'deny', reason: 'deny is not additive', gate: 'merge_guard_pre' },
    { kind: 'ask', reason: 'ask is not additive', gate: 'merge_guard_pre' },
    { kind: 'cancel', gate: 'merge_guard_pre' },
    { kind: 'block', reason: 'block is not additive', gate: 'merge_guard_pre' },
  ];
  const shadow = decisions.additivePre(list, { mode: 'shadow', gates: {} });
  assert.deepEqual(shadow.map((x) => [x.kind, x.text]), [
    ['inject', 'dispatch advice'],
    ['notify', 'handoff warning'],
    ['inject', 'claim advice'],
  ]);
  assert.deepEqual(shadow.map((x) => [x.gate, x.warning]), [
    ['dispatch_gate', false],
    ['handoff_ordering_gate', true],
    ['task_claim_gate', false],
  ]);
  assert.deepEqual(decisions.additivePre(list, { mode: 'shadow', gates: { dispatch_gate: 'off', handoff_ordering_gate: 'off' } }), [
    { kind: 'inject', text: 'claim advice', gate: 'task_claim_gate', warning: false },
  ]);
  assert.deepEqual(decisions.additivePre(list, { mode: 'off' }), []);
  assert.deepEqual(decisions.additivePre(list, { mode: 'enforce', gates: { dispatch_gate: 'off' } }).map((x) => x.text), ['handoff warning', 'claim advice']);
  assert.deepEqual(decisions.additivePre([], { mode: 'shadow' }), []);
  /* Only inject/notify cross into the additive projection. */
  assert.deepEqual(decisions.additivePre([deny(), { kind: 'allow' }, { kind: 'turn_stop', continue: false, stop_reason: 'x' }], { mode: 'enforce' }), []);
});

test('additive_order_preserved', () => {
  const list = [
    notify('N1', 'handoff_ordering_gate'),
    inject('I1', 'dispatch_gate'),
    inject('I2', 'task_claim_gate'),
    notify('N2', 'wait_filler_gate'),
    inject('I3', 'dispatch_gate'),
  ];
  const frozen = JSON.stringify(list);
  const result = decisions.additivePre(list, { mode: 'shadow', gates: {} });
  assert.deepEqual(result.map((x) => x.kind + ':' + x.text), ['notify:N1', 'inject:I1', 'inject:I2', 'notify:N2', 'inject:I3']);
  assert.equal(JSON.stringify(list), frozen, 'projection has no side effects and mutates nothing');
  const longText = 'A'.repeat(decisions.ADVISORY_TEXT_MAX_CHARS + 1500);
  const bounded = decisions.additivePre([inject(longText), notify('bad\u0000\u0007\u001b[31m text')], { mode: 'shadow', gates: {} });
  assert.ok(bounded[0].text.length <= decisions.ADVISORY_TEXT_MAX_CHARS);
  assert.ok(bounded[0].text.endsWith('… [truncated]'));
  assert.equal(bounded[1].text, 'bad[31m text');
  assert.equal(bounded[1].warning, true);
});

test('host_decision_strict_keys_unchanged', async (t) => {
  const h = makeWire(t, { mode: 'enforce', envelope: v2([deny('merge blocked'), turnStop('job running')]) });
  const { result, exec } = await h.pre();
  assert.equal(result.kind, 'deny');
  assert.deepEqual(Object.keys(result).sort(), ['kind', 'reason'], 'only the host-supported deny shape');
  assert.equal(typeof result.reason, 'string');
  assert.equal('continue' in result, false);
  assert.equal('stopReason' in result, false);
  assert.equal('concludeTurn' in result, false);
  assert.equal(h.nextCalls, 0);
  assert.equal(h.injected.length, 0);
  assert.deepEqual(exec.arguments, { command: 'true' });
});

test('deny_reason_contains_bounded_stop_guidance', async (t) => {
  const reason = 'merge_guard_pre blocked this call';
  const stop = 'Stop: final untouched stop reason 123\u0000\u0007\u001b';
  const h = makeWire(t, { mode: 'enforce', envelope: v2([deny(reason), turnStop(stop)]) });
  const { result } = await h.pre();
  assert.equal(result.kind, 'deny');
  assert.ok(result.reason.startsWith(reason + '\n\n'), 'original hook reason is kept first');
  assert.match(result.reason, /PACT_TURN_STOP_GUIDANCE/);
  assert.match(result.reason, /stop_background_gate|merge_guard_pre/);
  assert.match(result.reason, /hook requested a turn stop/i);
  assert.match(result.reason, /host cannot end the turn automatically/i);
  assert.match(result.reason, /Stop now instead of retrying or calling more tools/i);
  assert.ok(result.reason.includes('Stop: final untouched stop reason 123'), 'sanitized stop reason is visible');
  assert.ok(!/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/.test(result.reason.slice(reason.length)));
  const logs = stopLogs(h.warnings);
  assert.equal(logs.length, 1);
  assert.equal(logs[0].code, 'turn_stop_requested');
  assert.equal(logs[0].boundary, 'tools/pre-execute');
  assert.equal(logs[0].hook, 'stop_background_gate');
  assert.equal(logs[0].gate, 'merge_guard_pre');
  assert.equal(logs[0].shadowed, false);

  /* Direct helper bounds an overlong raw reason and strips control bytes. */
  const huge = 'x'.repeat(5000) + '\u0000\u0007END';
  const guided = decisions.withTurnStopGuidance('hook reason', huge, { gate: 'merge_guard_pre' });
  assert.ok(guided.startsWith('hook reason\n\nPACT_TURN_STOP_GUIDANCE'));
  assert.ok(guided.length < 2300, 'raw over-bound reason is truncated');
  assert.match(guided, /… \[truncated\]/);
  assert.ok(!/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/.test(guided));
  assert.equal('x'.repeat(4000).includes('\u0000'), false);
});

test('shadow_no_guidance_no_steer', async (t) => {
  const h = makeWire(t, { mode: 'shadow', gates: { merge_guard_pre: 'shadow' }, envelope: v2([deny('shadow reason'), turnStop('shadow stop')]) });
  const { result } = await h.pre();
  assert.deepEqual(result, ALLOW, 'shadow does not alter the host decision');
  assert.equal(h.nextCalls, 1);
  assert.equal(h.injected.length, 0);
  const logs = stopLogs(h.warnings);
  assert.equal(logs.length, 1);
  assert.equal(logs[0].shadowed, true);
  assert.equal(logs[0].code, 'turn_stop_requested');
  assert.ok(h.warnings.some((line) => line.includes('PACT would have denied (merge_guard_pre): shadow reason')));
  assert.ok(!JSON.stringify(result).includes('PACT_TURN_STOP_GUIDANCE'));
});

test('ordinary deny and allow unaffected; v1 ordinary has no typed stop', async (t) => {
  const plain = makeWire(t, { mode: 'enforce', envelope: v2([deny('ordinary deny reason')]) });
  const plainResult = (await plain.pre()).result;
  assert.deepEqual(plainResult, { kind: 'deny', reason: 'ordinary deny reason' });
  assert.ok(!plainResult.reason.includes('PACT_TURN_STOP_GUIDANCE'));
  assert.equal(stopLogs(plain.warnings).length, 0);

  const allowed = makeWire(t, { mode: 'enforce', envelope: v2([{ kind: 'allow' }]) });
  assert.deepEqual((await allowed.pre()).result, ALLOW);
  assert.equal(allowed.nextCalls, 1);
  assert.equal(stopLogs(allowed.warnings).length, 0);

  const legacy = makeWire(t, { mode: 'enforce', envelope: v1([deny('legacy deny')]) });
  assert.deepEqual((await legacy.pre()).result, { kind: 'deny', reason: 'legacy deny' });

  /* A malformed turn_stop never contributes guidance to a deny. */
  const malformed = makeWire(t, { mode: 'enforce', envelope: v2([deny('still denied'), { kind: 'turn_stop', continue: true, stop_reason: 'bad' }]) });
  const malformedResult = (await malformed.pre()).result;
  assert.deepEqual(malformedResult, { kind: 'deny', reason: 'still denied' });
  assert.equal(stopLogs(malformed.warnings).length, 0);
});
