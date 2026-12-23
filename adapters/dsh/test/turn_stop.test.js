import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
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
const deny = (reason = 'merge blocked by hook', rule = 'merge_guard_pre') => ({ kind: 'deny', reason, rule });
const inject = (text, gate = 'dispatch_gate', extra = {}) => ({ kind: 'inject', text, gate, target: 'step', source: 'pact', ...extra });
const notify = (text, gate = 'handoff_ordering_gate', extra = {}) => ({ kind: 'notify', text, gate, level: 'warning', ...extra });

function makeWire(t, { envelope, mode = 'shadow', gates = {}, enforceGates } = {}) {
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
  const steered = [];
  let nextCalls = 0;
  const deps = {
    logger,
    evaluate: async (event) => { evaluated.push(event); return envelope; },
    makeMessage: (text) => ({ role: 'user', content: [{ type: 'text', text }], source: { kind: 'pact-dsh' } }),
  };
  const settings = normalizeConfig({
    mode, stateRoot, gates, ...(enforceGates !== undefined ? { enforceGates } : {}),
  });
  wire(ctx, settings, deps);
  const agent = {
    session: { id: 'session-stop-test', header: { cwd: stateRoot } },
    name: 'lead',
    inject: async (message) => { injected.push(message); },
    steer: async (message) => { steered.push(message); },
  };
  async function pre(name = 'bash', args = { command: 'true' }, extra = {}) {
    const exec = { callId: 'call-stop-1', name, arguments: args, agent, ...extra };
    let result;
    for (const listener of listeners.get('tools/pre-execute') ?? []) {
      result = await listener(exec, async () => { nextCalls += 1; return ALLOW; });
    }
    return { result, exec };
  }
  return { stateRoot, warnings, infos, evaluated, injected, steered, listeners, agent, pre, settings, get nextCalls() { return nextCalls; } };
}

function stopLogs(warnings) {
  return warnings
    .filter((line) => line.startsWith('pact-dsh: turn_stop_requested '))
    .map((line) => JSON.parse(line.slice(line.indexOf('{'))));
}

function unattributedLogs(warnings) {
  return warnings
    .filter((line) => line.startsWith('pact-dsh: turn_stop_unattributed '))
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
  assert.deepEqual(decisions.turnStopOf(good), { continue: false, stopReason: 'job is running', gate: null });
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
    // R17b B-1: gate is an additive, bounded origin attribution, not a free-form field.
    { kind: 'turn_stop', continue: false, stop_reason: 'ok', gate: '' },
    { kind: 'turn_stop', continue: false, stop_reason: 'ok', gate: '   ' },
    { kind: 'turn_stop', continue: false, stop_reason: 'ok', gate: '\t\n' },
    { kind: 'turn_stop', continue: false, stop_reason: 'ok', gate: 7 },
    { kind: 'turn_stop', continue: false, stop_reason: 'ok', gate: true },
    { kind: 'turn_stop', continue: false, stop_reason: 'ok', gate: {} },
    { kind: 'turn_stop', continue: false, stop_reason: 'ok', gate: [] },
    { kind: 'turn_stop', continue: false, stop_reason: 'ok', gate: 'g'.repeat(decisions.TURN_STOP_GATE_MAX_CHARS + 1) },
    { kind: 'turn_stop', continue: false, stop_reason: 'ok', gate: '😀'.repeat(decisions.TURN_STOP_GATE_MAX_CHARS + 1) },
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
  // Absent or explicitly null attribution is legacy, schema-valid and becomes
  // null at the typed API. Present attribution round-trips only when valid.
  assert.deepEqual(decisions.turnStopOf(v2([{ ...turnStop('legacy'), gate: null }])), {
    continue: false, stopReason: 'legacy', gate: null,
  });
  for (const gate of ['stop_background_gate', 'g'.repeat(200), '😀'.repeat(200), 'gate.with_punctuation']) {
    const attributed = turnStop('attributed', { gate });
    assert.equal(decisions.validateEnvelope(v2([attributed])).ok, true, gate);
    assert.deepEqual(decisions.turnStopOf(v2([attributed])), {
      continue: false, stopReason: 'attributed', gate,
    });
  }
});

test('additive_off_and_shadow_filter', () => {
  const list = [
    inject('dispatch advice', 'dispatch_gate'),
    notify('handoff warning', 'handoff_ordering_gate'),
    inject('claim advice', 'task_claim_gate'),
    { kind: 'deny', reason: 'deny is not additive', rule: 'merge_guard_pre' },
    { kind: 'ask', reason: 'ask is not additive' },
    { kind: 'cancel' },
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
  const h = makeWire(t, { mode: 'enforce', envelope: v2([deny('merge blocked'), turnStop('job running', { gate: 'stop_background_gate' })]) });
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
  const mixedMeta = { hook: 'merge_guard_pre,stop_background_gate', event: 'tool.pre', adapter: 'dsh' };
  const h = makeWire(t, {
    mode: 'enforce',
    envelope: v2([deny(reason), turnStop(stop, { gate: 'stop_background_gate' })], mixedMeta),
  });
  const { result } = await h.pre();
  assert.equal(result.kind, 'deny');
  assert.ok(result.reason.startsWith(reason + '\n\n'), 'original hook reason is kept first');
  assert.match(result.reason, /PACT_TURN_STOP_GUIDANCE/);
  assert.ok(result.reason.includes('PACT_TURN_STOP_GUIDANCE (gate: stop_background_gate):'), 'guidance names the stop author, not the first refusal');
  assert.equal(result.reason.includes('(gate: merge_guard_pre)'), false);
  assert.match(result.reason, /hook requested a turn stop/i);
  assert.match(result.reason, /host cannot end the turn automatically/i);
  assert.match(result.reason, /Stop now instead of retrying or calling more tools/i);
  assert.ok(result.reason.includes('Stop: final untouched stop reason 123'), 'sanitized stop reason is visible');
  assert.ok(!/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/.test(result.reason.slice(reason.length)));
  const logs = stopLogs(h.warnings);
  assert.equal(logs.length, 1);
  assert.equal(logs[0].code, 'turn_stop_requested');
  assert.equal(logs[0].boundary, 'tools/pre-execute');
  assert.equal(logs[0].hook, 'merge_guard_pre,stop_background_gate');
  assert.equal(logs[0].gate, 'stop_background_gate');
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
  const h = makeWire(t, { mode: 'shadow', gates: { merge_guard_pre: 'shadow' }, envelope: v2([deny('shadow reason'), turnStop('shadow stop', { gate: 'stop_background_gate' })]) });
  const { result } = await h.pre();
  assert.deepEqual(result, ALLOW, 'shadow does not alter the host decision');
  assert.equal(h.nextCalls, 1);
  assert.equal(h.injected.length, 0);
  const logs = stopLogs(h.warnings);
  assert.equal(logs.length, 1);
  assert.equal(logs[0].shadowed, true);
  assert.equal(logs[0].code, 'turn_stop_requested');
  assert.equal(logs[0].gate, 'stop_background_gate');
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

  /* A malformed turn_stop invalidates the whole envelope: the embedded deny is
   * not enforced either, and an enforcing pre-execute gate fails closed with an
   * adapter-authored rejection that copies none of the hook's reason. */
  const malformed = makeWire(t, { mode: 'enforce', envelope: v2([deny('still denied'), { kind: 'turn_stop', continue: true, stop_reason: 'bad' }]) });
  const malformedResult = (await malformed.pre()).result;
  assert.equal(malformedResult.kind, 'deny');
  assert.deepEqual(Object.keys(malformedResult).sort(), ['kind', 'reason']);
  assert.match(malformedResult.reason, /^ENVELOPE_REJECTED:/);
  assert.match(malformedResult.reason, /no embedded directive was trusted/);
  assert.equal(malformedResult.reason.includes('still denied'), false, 'untrusted embedded reason is never copied as authority');
  assert.equal(malformed.nextCalls, 0);
  assert.equal(stopLogs(malformed.warnings).length, 0);
  const rejected = malformed.warnings.filter((line) => line.includes('ENVELOPE_REJECTED'));
  assert.equal(rejected.length, 1);
  const rejection = JSON.parse(rejected[0].slice(rejected[0].indexOf('{')));
  assert.equal(rejection.code, 'ENVELOPE_REJECTED');
  assert.equal(rejection.embeddedDirectivesIgnored, true);
  assert.equal(rejection.failClosed, true);
});
function rejectionLogs(warnings) {
  return warnings
    .filter((line) => line.includes('ENVELOPE_REJECTED'))
    .map((line) => JSON.parse(line.slice(line.indexOf('{'))));
}
function hasLoneSurrogate(text) {
  for (let i = 0; i < text.length; i += 1) {
    const unit = text.charCodeAt(i);
    if (unit >= 0xd800 && unit <= 0xdbff) {
      const next = text.charCodeAt(i + 1);
      if (!(next >= 0xdc00 && next <= 0xdfff)) return true;
      i += 1;
    } else if (unit >= 0xdc00 && unit <= 0xdfff) return true;
  }
  return false;
}

test('strict_per_kind_fields_and_meta_schema_match_python', () => {
  const valid = [
    deny(), { kind: 'deny', reason: 'why', rule: 'merge_guard_pre', info: { nested: 1 } },
    { kind: 'deny', reason: 'why', rule: null, info: null },
    { kind: 'ask' }, { kind: 'ask', reason: 'confirm?' }, { kind: 'cancel' }, { kind: 'allow' },
    inject('dispatch text'), { ...inject('with gate'), gate: null },
    notify('warning text'), { kind: 'notify', text: 'info text', level: 'info', gate: null },
    { kind: 'block', reason: 'blocked', gate: 'stop_background_gate' },
    { kind: 'compact_instructions', text: 'compact' }, { kind: 'silent' },
    { kind: 'hook_error', hook: 'dispatch_gate', stage: 'launch', message: 'failed' },
    { kind: 'hook_error', hook: 'dispatch_gate', stage: 'exit', message: 'failed', fatal: true },
    { kind: 'hook_error', hook: 'dispatch_gate', stage: 'decode', message: 'failed', fatal: false },
  ];
  for (const directive of valid) {
    const checked = decisions.validateEnvelope(v1([directive]));
    assert.equal(checked.ok, true, JSON.stringify(directive) + ' => ' + JSON.stringify(checked));
  }
  assert.deepEqual(decisions.validateEnvelope({ v: 1, meta: hookMeta }), { ok: true, v: 1, directives: [] });
  const fullMeta = {
    hook: 'stop_background_gate', event: 'turn.stop', adapter: 'dsh', tier: 'T3', exit: 0,
    elapsed_ms: 0, raw_stdout_bytes: 0, gate_skips: [{ gate: 'dispatch_gate', reason: 'not applicable' }],
  };
  assert.equal(decisions.validateEnvelope(v1([{ kind: 'allow' }], fullMeta)).ok, true);
  const nullableMeta = { ...hookMeta, exit: null, elapsed_ms: null, raw_stdout_bytes: null, gate_skips: [] };
  assert.equal(decisions.validateEnvelope(v1([{ kind: 'allow' }], nullableMeta)).ok, true);
  const stop = turnStop('reason');
  assert.equal(decisions.validateEnvelope(v2([{ kind: 'allow' }, stop])).ok, true);
  assert.equal(decisions.validateEnvelope(v2([{ kind: 'allow' }, { ...stop, gate: 'stop_background_gate' }])).ok, true);
  assert.equal(decisions.validateEnvelope(v2([{ kind: 'allow' }, { ...stop, gate: null }])).ok, true);

  const badMeta = [
    undefined, null, [], 'meta', {},
    { hook: 'h', event: 'e' }, { hook: 'h', adapter: 'a' }, { event: 'e', adapter: 'a' },
    { hook: '', event: 'e', adapter: 'a' }, { hook: 'h', event: 7, adapter: 'a' },
    { ...hookMeta, extra: true }, { ...hookMeta, tier: 'T9' }, { ...hookMeta, tier: null },
    { ...hookMeta, exit: true }, { ...hookMeta, exit: 1.5 }, { ...hookMeta, exit: '0' },
    { ...hookMeta, elapsed_ms: -1 }, { ...hookMeta, elapsed_ms: true }, { ...hookMeta, raw_stdout_bytes: 1.2 },
    { ...hookMeta, gate_skips: null }, { ...hookMeta, gate_skips: {} },
    { ...hookMeta, gate_skips: [null] }, { ...hookMeta, gate_skips: [{}] },
    { ...hookMeta, gate_skips: [{ gate: 'g', reason: '' }] },
    { ...hookMeta, gate_skips: [{ gate: 'g', reason: 'r', extra: 1 }] },
  ];
  for (const meta of badMeta) {
    const checked = decisions.validateEnvelope({ v: 1, directives: [], meta });
    assert.equal(checked.ok, false, 'bad meta ' + JSON.stringify(meta));
  }
  for (const envelope of [
    { v: 1, directives: [] }, { ...v1([]), extra: true }, { ...v1([]), directives: null },
    { ...v1([]), directives: {} }, { ...v1([]), directives: 'none' },
  ]) {
    assert.equal(decisions.validateEnvelope(envelope).ok, false, 'bad envelope ' + JSON.stringify(envelope));
  }
  const badDirectives = [
    null, [], 'deny', 7, {}, { kind: 'unknown' }, { ...deny(), extra: true },
    { kind: 'deny' }, { kind: 'deny', reason: '' }, { kind: 'deny', reason: 7 },
    { kind: 'deny', reason: 'x', rule: '' }, { kind: 'deny', reason: 'x', rule: 7 },
    { kind: 'deny', reason: 'x', info: [] }, { kind: 'deny', reason: 'x', info: 'x' },
    { kind: 'deny', reason: 'x', gate: 'g' }, { kind: 'ask', rule: 'g' }, { kind: 'ask', reason: '' },
    { kind: 'ask', fatal: true }, { kind: 'cancel', reason: 'x' }, { kind: 'allow', reason: 'x' },
    { kind: 'silent', rule: 'x' }, { kind: 'inject', target: 'step', source: 'pact' },
    { kind: 'inject', text: 'x', source: 'pact' }, { kind: 'inject', text: 'x', target: 'step' },
    { kind: 'inject', text: '', target: 'step', source: 'pact' },
    { kind: 'inject', text: 'x', target: 'pipeline', source: 'pact' },
    { kind: 'inject', text: 'x', target: 'step', source: 7 },
    { kind: 'inject', text: 'x', target: 'step', source: 'pact', gate: '' },
    { kind: 'inject', text: 'x', target: 'step', source: 'pact', level: 'info' },
    { kind: 'notify', text: 'x' }, { kind: 'notify', text: 'x', level: 'error' },
    { kind: 'notify', text: '', level: 'info' }, { kind: 'notify', text: 'x', level: 'info', gate: false },
    { kind: 'notify', text: 'x', level: 'info', target: 'user' },
    { kind: 'block' }, { kind: 'block', reason: '' }, { kind: 'block', reason: 'x', gate: '' },
    { kind: 'block', reason: 'x', rule: 'g' }, { kind: 'compact_instructions' },
    { kind: 'compact_instructions', text: '' }, { kind: 'compact_instructions', text: 'x', gate: 'g' },
    { kind: 'hook_error', hook: 'h', stage: 'launch' }, { kind: 'hook_error', hook: 'h', message: 'm' },
    { kind: 'hook_error', stage: 'launch', message: 'm' },
    { kind: 'hook_error', hook: '', stage: 'launch', message: 'm' },
    { kind: 'hook_error', hook: 'h', stage: 'other', message: 'm' },
    { kind: 'hook_error', hook: 'h', stage: 'launch', message: '' },
    { kind: 'hook_error', hook: 'h', stage: 'launch', message: 'm', fatal: 'true' },
    { kind: 'hook_error', hook: 'h', stage: 'launch', message: 'm', fatal: null },
    { kind: 'hook_error', hook: 'h', stage: 'launch', message: 'm', fatal: 0 },
    { kind: 'hook_error', hook: 'h', stage: 'launch', message: 'm', rule: 'g' },
  ];
  for (const directive of badDirectives) {
    const checked = decisions.validateEnvelope(v1([directive]));
    assert.equal(checked.ok, false, 'bad directive ' + JSON.stringify(directive));
  }
  const badStops = [
    { kind: 'turn_stop', stop_reason: 'r' },
    { ...stop, continue: true }, { ...stop, continue: 'false' }, { ...stop, continue: null },
    { ...stop, stop_reason: '' }, { ...stop, stop_reason: 7 }, { ...stop, stop_reason: null },
    { ...stop, gate: '' }, { ...stop, gate: '   ' }, { ...stop, gate: 7 }, { ...stop, gate: 'g'.repeat(201) },
    { ...stop, reason: 'r' }, { ...stop, fatal: true },
  ];
  for (const directive of badStops) {
    const checked = decisions.validateEnvelope(v2([directive]));
    assert.equal(checked.ok, false, 'bad turn_stop ' + JSON.stringify(directive));
  }
  assert.equal(decisions.validateEnvelope(v2([stop, stop])).ok, false);
  assert.equal(decisions.validateEnvelope(v1([stop])).ok, false);
});

test('unicode_stop_reason_and_advisory_bounds_are_code_points_without_split_surrogates', () => {
  for (const count of [1000, 1001, 2000]) {
    const reason = '😀'.repeat(count);
    const env = v2([turnStop(reason)]);
    assert.equal(reason.length, count * 2, 'JS UTF-16 length differs from code points');
    assert.equal(decisions.codePointLength(reason), count);
    assert.equal(decisions.validateEnvelope(env).ok, true, 'astral stop_reason count ' + count);
    assert.equal(decisions.turnStopOf(env).stopReason, reason);
  }
  const mixed = 'a😀'.repeat(1000);
  assert.equal(decisions.codePointLength(mixed), 2000);
  assert.equal(decisions.validateEnvelope(v2([turnStop(mixed)])).ok, true);
  const tooLong = '😀'.repeat(2001);
  const rejected = decisions.validateEnvelope(v2([turnStop(tooLong)]));
  assert.equal(rejected.ok, false);
  assert.match(rejected.reason, /at most 2000/);
  assert.equal(decisions.turnStopOf(v2([turnStop(tooLong)])), null);

  const marker = '… [truncated]';
  const markerLength = decisions.codePointLength(marker);
  const input = 'a' + '😀'.repeat(20);
  const limit = 20;
  const bounded = decisions.boundAdvisoryText(input, limit);
  assert.equal(bounded, Array.from(input).slice(0, limit - markerLength).join('') + marker);
  assert.equal(decisions.codePointLength(bounded), limit);
  assert.equal(hasLoneSurrogate(bounded), false);
  assert.equal(bounded.includes('\ud83d…'), false, 'no high surrogate may be stranded before the marker');
  const exact = '😀'.repeat(limit);
  assert.equal(decisions.boundAdvisoryText(exact, limit), exact);
  const tiny = decisions.boundAdvisoryText(input, 5);
  assert.equal(tiny, 'a😀😀😀😀');
  assert.equal(hasLoneSurrogate(tiny), false);
  assert.equal(decisions.boundAdvisoryText('a\r\nb\u0000c', 4000), 'a\nbc');
  const longStop = decisions.turnStopGuidance('😀'.repeat(2000));
  assert.equal(hasLoneSurrogate(longStop), false);
});

test('invalid_envelope_pre_execute_fails_closed_only_when_enforced', async (t) => {
  const invalidEnvelopes = [
    { v: 3, directives: [deny('untrusted deny reason'), inject('untrusted inject text'), turnStop('untrusted stop reason')], meta: hookMeta },
    { v: 2, directives: [deny('untrusted deny reason'), inject('untrusted inject text'), { ...turnStop('untrusted stop reason'), gate: '   ' }], meta: hookMeta },
    { v: 2, directives: [deny('untrusted deny reason'), inject('untrusted inject text'), { ...turnStop('untrusted stop reason'), gate: 'g'.repeat(201) }], meta: hookMeta },
  ];
  for (const envelope of invalidEnvelopes) {
    const enforced = makeWire(t, { mode: 'enforce', envelope });
    const denied = (await enforced.pre('bash', { command: 'git push --force' })).result;
    assert.equal(denied.kind, 'deny');
    assert.deepEqual(Object.keys(denied).sort(), ['kind', 'reason']);
    assert.match(denied.reason, /^ENVELOPE_REJECTED:/);
    assert.match(denied.reason, /no embedded directive was trusted/);
    for (const secret of ['untrusted deny reason', 'untrusted inject text', 'untrusted stop reason', 'PACT_TURN_STOP_GUIDANCE']) {
      assert.equal(denied.reason.includes(secret), false);
    }
    assert.equal(enforced.evaluated.length, 1);
    assert.equal(enforced.nextCalls, 0);
    assert.equal(enforced.injected.length, 0);
    assert.equal(enforced.steered.length, 0);
    assert.equal(stopLogs(enforced.warnings).length, 0);
    const logs = rejectionLogs(enforced.warnings);
    assert.equal(logs.length, 1);
    assert.deepEqual(logs[0], {
      code: 'ENVELOPE_REJECTED', event: 'tool.pre', boundary: 'tools/pre-execute',
      reason: logs[0].reason, embeddedDirectivesIgnored: true, failClosed: true,
    });
    assert.ok(logs[0].reason.length > 0 && logs[0].reason.length <= 512);

    const shadowed = makeWire(t, { mode: 'shadow', enforceGates: [], envelope });
    assert.deepEqual((await shadowed.pre('bash', { command: 'git push --force' })).result, ALLOW);
    assert.equal(shadowed.nextCalls, 1);
    assert.equal(shadowed.injected.length, 0);
    assert.equal(shadowed.steered.length, 0);
    assert.equal(stopLogs(shadowed.warnings).length, 0);
    assert.equal(shadowed.warnings.some((line) => line.includes('PACT advisory') || line.includes('PACT would have denied')), false);
    const shadowLogs = rejectionLogs(shadowed.warnings);
    assert.equal(shadowLogs.length, 1);
    assert.equal(shadowLogs[0].code, 'ENVELOPE_REJECTED');
    assert.equal(shadowLogs[0].boundary, 'tools/pre-execute');
    assert.equal(shadowLogs[0].embeddedDirectivesIgnored, true);
    assert.equal(shadowLogs[0].failClosed, false);
  }
});

test('invalid_envelope_pre_step_and_post_execute_ignore_every_directive', async (t) => {
  const invalid = {
    v: 2,
    directives: [
      deny('untrusted deny reason'), inject('untrusted inject text'), notify('untrusted notice'),
      { kind: 'block', reason: 'untrusted block reason', gate: 'stop_background_gate' },
      turnStop('untrusted stop reason'), turnStop('second stop'),
    ],
    meta: hookMeta,
  };
  const STEP_NEXT = { kind: 'step-next' };
  const enforcedStep = makeWire(t, { mode: 'enforce', envelope: invalid });
  const preStepListener = enforcedStep.listeners.get('agent/pre-step')?.[0];
  assert.equal(typeof preStepListener, 'function');
  const baseMessages = [{ role: 'user', content: [{ type: 'text', text: 'base prompt' }] }];
  const stepResult = await preStepListener(
    { agent: enforcedStep.agent, turn: 'turn-invalid', messages: baseMessages },
    async () => STEP_NEXT,
  );
  assert.deepEqual(stepResult, { kind: 'reject' });
  assert.equal(baseMessages.length, 1, 'the untrusted envelope must not render or mutate messages');
  assert.equal(enforcedStep.injected.length, 0);
  assert.equal(enforcedStep.evaluated.length, 1);
  const stepLogs = rejectionLogs(enforcedStep.warnings);
  assert.equal(stepLogs.length, 1);
  assert.equal(stepLogs[0].boundary, 'agent/pre-step');
  assert.equal(stepLogs[0].failClosed, true);
  assert.equal(stepLogs[0].event, 'prompt.submit');
  assert.equal(stepLogs[0].embeddedDirectivesIgnored, true);

  const shadowStep = makeWire(t, { mode: 'shadow', enforceGates: [], envelope: invalid });
  const shadowResult = await shadowStep.listeners.get('agent/pre-step')[0](
    { agent: shadowStep.agent, turn: 'turn-invalid-shadow', messages: baseMessages },
    async () => STEP_NEXT,
  );
  assert.deepEqual(shadowResult, STEP_NEXT);
  assert.equal(baseMessages.length, 1);
  assert.equal(shadowStep.injected.length, 0);
  assert.equal(rejectionLogs(shadowStep.warnings)[0].failClosed, false);

  const POST_NEXT = { kind: 'post-next' };
  const post = makeWire(t, { mode: 'enforce', envelope: invalid });
  const postListener = post.listeners.get('tools/post-execute')?.[0];
  assert.equal(typeof postListener, 'function');
  const postResult = await postListener({
    callId: 'post-invalid-1', name: 'bash', arguments: { command: 'true' }, agent: post.agent,
  }, { isError: false, value: { kind: 'foreground', cwd: post.stateRoot, exitCode: 0, signal: null, timedOut: false, aborted: false, timeoutMs: 1, stdout: { text: 'ok', truncated: false }, stderr: { text: '', truncated: false } } }, async () => POST_NEXT);
  assert.deepEqual(postResult, POST_NEXT, 'observe-only consumers ignore invalid directives and never fake a block or accept');
  assert.equal(post.injected.length, 0);
  assert.equal(post.evaluated.length, 1);
  const postLogs = rejectionLogs(post.warnings);
  assert.equal(postLogs.length, 1);
  assert.equal(postLogs[0].boundary, 'ask');
  assert.equal(postLogs[0].failClosed, false);
  assert.equal(post.warnings.some((line) => line.includes('PACT would have blocked') || line.includes('PACT advisory')), false);
});

test('invalid_envelope_turn_stopping_does_not_steer_or_log_turn_stop', async (t) => {
  const invalid = {
    v: 2,
    directives: [
      { kind: 'block', reason: 'untrusted block reason', gate: 'stop_background_gate' },
      inject('untrusted inject text'), turnStop('untrusted stop reason'), turnStop('second'),
    ],
    meta: hookMeta,
  };
  for (const mode of ['enforce', 'shadow']) {
    const h = makeWire(t, { mode, gates: { stop_background_gate: mode }, envelope: invalid });
    const listener = h.listeners.get('agent/turn-stopping')?.[0];
    assert.equal(typeof listener, 'function');
    await listener({ agent: h.agent, turn: 'turn-stop-invalid-' + mode });
    assert.equal(h.evaluated.length, 1);
    assert.equal(h.evaluated[0].kind, 'turn.stop');
    assert.equal(h.steered.length, 0);
    assert.equal(h.injected.length, 0);
    assert.equal(stopLogs(h.warnings).length, 0);
    assert.equal(h.warnings.some((line) => line.includes('untrusted block reason')), false);
    const logs = rejectionLogs(h.warnings);
    assert.equal(logs.length, 1);
    assert.equal(logs[0].code, 'ENVELOPE_REJECTED');
    assert.equal(logs[0].boundary, 'ask');
    assert.equal(logs[0].event, 'turn.stop');
    assert.equal(logs[0].embeddedDirectivesIgnored, true);
    assert.equal(logs[0].failClosed, false);
  }
});

test('turn_stop_origin_attribution_never_inferred_from_refusal_meta_or_fallback', () => {
  const mixedMeta = { hook: 'merge_guard_pre,stop_background_gate,acceptance_stall_launcher', event: 'tool.pre', adapter: 'dsh' };
  const legacy = v2([
    deny('first refusal', 'merge_guard_pre'),
    { kind: 'block', reason: 'background running', gate: 'stop_background_gate' },
    turnStop('legacy unattributed stop'),
  ], mixedMeta);
  assert.equal(decisions.validateEnvelope(legacy).ok, true, 'legacy unattributed stop remains wire-valid');
  assert.deepEqual(decisions.turnStopOf(legacy), { continue: false, stopReason: 'legacy unattributed stop', gate: null });
  assert.deepEqual(
    decisions.turnStopAttribution(legacy, { gate: 'stop_background_gate' }),
    { hook: mixedMeta.hook, gate: null },
    'neither first refusal, block, hooked meta or a caller fallback attests the stop author',
  );
  assert.equal(decisions.turnStopGuidance('legacy', decisions.turnStopAttribution(legacy)).includes('(gate:'), false);

  const authored = v2([
    deny('first refusal', 'merge_guard_pre'),
    { kind: 'block', reason: 'background running', gate: 'stop_background_gate' },
    turnStop('authored stop', { gate: 'acceptance_stall_launcher' }),
  ], mixedMeta);
  assert.deepEqual(decisions.turnStopOf(authored), {
    continue: false, stopReason: 'authored stop', gate: 'acceptance_stall_launcher',
  });
  assert.deepEqual(decisions.turnStopAttribution(authored, { gate: 'merge_guard_pre' }), {
    hook: mixedMeta.hook, gate: 'acceptance_stall_launcher',
  });
  assert.match(decisions.turnStopGuidance('authored', decisions.turnStopAttribution(authored)), /\(gate: acceptance_stall_launcher\)/);

  for (const badGate of ['', '   ', 7, 'g'.repeat(201), '😀'.repeat(201)]) {
    const malformed = v2([deny('first refusal'), turnStop('untrusted', { gate: badGate })], mixedMeta);
    assert.equal(decisions.validateEnvelope(malformed).ok, false, JSON.stringify(badGate));
    assert.equal(decisions.turnStopOf(malformed), null);
    assert.deepEqual(decisions.turnStopAttribution(malformed, { gate: 'stop_background_gate' }), {
      hook: mixedMeta.hook, gate: null,
    }, 'a malformed attributed stop never yields any attribution');
  }
});

test('preexecute_turn_stop_honors_only_an_enforced_origin_without_stealing_unrelated_deny', async (t) => {
  const mixedMeta = { hook: 'merge_guard_pre,acceptance_stall_launcher', event: 'tool.pre', adapter: 'dsh' };
  const stopped = (gate, reason = 'STALL STOP') => v2([
    deny('force-push needs approval', 'merge_guard_pre'),
    deny('stall deny', 'acceptance_stall_launcher'),
    turnStop(reason, { gate }),
  ], mixedMeta);

  // Enforced stop author: its deny is returned with bounded guidance naming
  // acceptance_stall_launcher, not the unrelated first refusal merge_guard_pre.
  const enforced = makeWire(t, {
    mode: 'enforce', gates: { merge_guard_pre: 'enforce', acceptance_stall_launcher: 'enforce' },
    envelope: stopped('acceptance_stall_launcher'),
  });
  const enforcedResult = (await enforced.pre()).result;
  assert.equal(enforcedResult.kind, 'deny');
  assert.deepEqual(Object.keys(enforcedResult).sort(), ['kind', 'reason']);
  assert.ok(enforcedResult.reason.startsWith('force-push needs approval\n\nPACT_TURN_STOP_GUIDANCE (gate: acceptance_stall_launcher):'));
  assert.ok(enforcedResult.reason.endsWith('Stop reason: STALL STOP'));
  assert.equal(enforcedResult.reason.includes('(gate: merge_guard_pre)'), false);
  assert.equal(enforced.nextCalls, 0);
  assert.deepEqual(stopLogs(enforced.warnings), [{
    code: 'turn_stop_requested', boundary: 'tools/pre-execute', hook: mixedMeta.hook,
    gate: 'acceptance_stall_launcher', reason: 'STALL STOP', shadowed: false,
  }]);
  assert.equal(unattributedLogs(enforced.warnings).length, 0);

  // Shadow stop author: diagnostic only. The unrelated enforced deny remains
  // byte-for-byte its own reason with no appended guidance or stop authority.
  const shadowOrigin = makeWire(t, {
    mode: 'enforce',
    gates: { merge_guard_pre: 'enforce', acceptance_stall_launcher: 'shadow', stop_background_gate: 'enforce' },
    envelope: stopped('acceptance_stall_launcher'),
  });
  const shadowResult = (await shadowOrigin.pre()).result;
  assert.deepEqual(shadowResult, { kind: 'deny', reason: 'force-push needs approval' });
  assert.equal(shadowResult.reason.includes('PACT_TURN_STOP_GUIDANCE'), false);
  assert.equal(shadowOrigin.nextCalls, 0);
  assert.deepEqual(stopLogs(shadowOrigin.warnings), [{
    code: 'turn_stop_requested', boundary: 'tools/pre-execute', hook: mixedMeta.hook,
    gate: 'acceptance_stall_launcher', reason: 'STALL STOP', shadowed: true,
  }]);
  assert.equal(unattributedLogs(shadowOrigin.warnings).length, 0);

  // Off stop author: silent and inert even beside an unrelated enforced deny.
  const offOrigin = makeWire(t, {
    mode: 'enforce', gates: { merge_guard_pre: 'enforce', acceptance_stall_launcher: 'off', stop_background_gate: 'enforce' },
    envelope: stopped('acceptance_stall_launcher'),
  });
  assert.deepEqual((await offOrigin.pre()).result, { kind: 'deny', reason: 'force-push needs approval' });
  assert.equal(offOrigin.nextCalls, 0);
  assert.deepEqual(offOrigin.warnings, [], 'off stop produces no requested, unattributed or shadow diagnostic');
  const offAlone = makeWire(t, {
    mode: 'enforce', gates: { acceptance_stall_launcher: 'off' },
    envelope: v2([turnStop('OFF STOP', { gate: 'acceptance_stall_launcher' })], mixedMeta),
  });
  assert.deepEqual((await offAlone.pre()).result, ALLOW);
  assert.equal(offAlone.nextCalls, 1);
  assert.equal(offAlone.injected.length, 0);
  assert.deepEqual(offAlone.warnings, []);

  // Missing origin (wire-valid legacy) fails closed: the unrelated enforced
  // deny is unchanged, guidance is absent, and the diagnostic is distinct.
  const legacy = makeWire(t, {
    mode: 'enforce', envelope: v2([
      deny('force-push needs approval', 'merge_guard_pre'),
      deny('stall deny', 'acceptance_stall_launcher'),
      turnStop('LEGACY STOP'),
    ], mixedMeta),
  });
  assert.deepEqual((await legacy.pre()).result, { kind: 'deny', reason: 'force-push needs approval' });
  assert.equal(legacy.nextCalls, 0);
  assert.deepEqual(stopLogs(legacy.warnings), []);
  assert.deepEqual(unattributedLogs(legacy.warnings), [{
    code: 'turn_stop_unattributed', boundary: 'tools/pre-execute', hook: mixedMeta.hook, gate: null, reason: 'LEGACY STOP',
  }]);
  assert.deepEqual(Object.keys(unattributedLogs(legacy.warnings)[0]).sort(), ['boundary', 'code', 'gate', 'hook', 'reason']);
  const legacyAlone = makeWire(t, {
    mode: 'enforce', envelope: v2([turnStop('LEGACY STOP')], mixedMeta),
  });
  assert.deepEqual((await legacyAlone.pre()).result, ALLOW);
  assert.equal(legacyAlone.nextCalls, 1);
  assert.equal(legacyAlone.injected.length, 0);
  assert.equal(unattributedLogs(legacyAlone.warnings).length, 1);
  assert.equal(stopLogs(legacyAlone.warnings).length, 0);
  assert.equal(JSON.stringify(await legacyAlone.pre()).includes('PACT_TURN_STOP_GUIDANCE'), false);

  // An enforced stop is not authority to invent a denial: with no existing
  // deny, pre-execute continues to the next listener without guidance/logging.
  const noDeny = makeWire(t, {
    mode: 'enforce', envelope: v2([inject('ordinary advice'), turnStop('STALL STOP', { gate: 'acceptance_stall_launcher' })], mixedMeta),
  });
  assert.deepEqual((await noDeny.pre()).result, ALLOW);
  assert.equal(noDeny.nextCalls, 1);
  assert.equal(noDeny.injected.length, 1);
  assert.deepEqual(noDeny.warnings, []);
  assert.equal(JSON.stringify(noDeny.injected).includes('PACT_TURN_STOP_GUIDANCE'), false);
});

test('unattributed_pre_execute_reports_validated_gate_without_granting_invalid_mode_authority', async (t) => {
  const originGate = 'acceptance_stall_launcher';
  const meta = { hook: 'merge_guard_pre,acceptance_stall_launcher', event: 'tool.pre', adapter: 'dsh' };
  const stopReason = 'INVALID ORIGIN MODE STOP';
  const keys = ['boundary', 'code', 'gate', 'hook', 'reason'];

  // normalizeConfig rejects invalid gate modes, but wire() trusts the runtime
  // settings object it receives. Simulate an embedder/mutated settings object
  // where this origin's mode is explicitly null or an unrecognized string.
  for (const invalidMode of [null, 'bogus']) {
    const mixedEnvelope = v2([
      deny('force-push needs approval', 'merge_guard_pre'),
      turnStop(stopReason, { gate: originGate }),
    ], meta);
    const h = makeWire(t, {
      mode: 'enforce',
      gates: { merge_guard_pre: 'enforce' },
      envelope: mixedEnvelope,
    });
    h.settings.gates[originGate] = invalidMode;
    assert.strictEqual(decisions.modeOf(originGate, h.settings), invalidMode);
    const result = (await h.pre()).result;
    assert.deepEqual(result, { kind: 'deny', reason: 'force-push needs approval' });
    assert.equal(result.reason.includes('PACT_TURN_STOP_GUIDANCE'), false);
    assert.equal(h.nextCalls, 0);
    assert.equal(h.injected.length, 0);
    assert.equal(h.steered.length, 0);
    assert.deepEqual(stopLogs(h.warnings), []);
    const logs = unattributedLogs(h.warnings);
    assert.deepEqual(logs, [{
      code: 'turn_stop_unattributed', boundary: 'tools/pre-execute', hook: meta.hook,
      gate: originGate, reason: stopReason,
    }], 'invalid mode must diagnose the origin gate it actually received');
    assert.deepEqual(Object.keys(logs[0]).sort(), keys);

    // No existing refusal: the invalid origin still cannot fabricate a deny
    // or guidance, but its unattributed diagnostic remains provenance-truthful.
    const aloneReason = 'INVALID ORIGIN MODE ALONE';
    const alone = makeWire(t, {
      mode: 'enforce',
      envelope: v2([turnStop(aloneReason, { gate: originGate })], meta),
    });
    alone.settings.gates[originGate] = invalidMode;
    const aloneResult = (await alone.pre()).result;
    assert.deepEqual(aloneResult, ALLOW);
    assert.equal(alone.nextCalls, 1);
    assert.equal(alone.injected.length, 0);
    assert.equal(alone.steered.length, 0);
    assert.deepEqual(stopLogs(alone.warnings), []);
    assert.deepEqual(unattributedLogs(alone.warnings), [{
      code: 'turn_stop_unattributed', boundary: 'tools/pre-execute', hook: meta.hook,
      gate: originGate, reason: aloneReason,
    }]);
    assert.equal(JSON.stringify(aloneResult).includes('PACT_TURN_STOP_GUIDANCE'), false);
  }

  // The diagnostic uses the already-validated attribution's sanitizer/bound,
  // not raw directive text: controls are stripped at render time, a pure-control
  // origin renders as the sanitizer's empty string, and a valid 200-code-point
  // gate (including astral emoji) remains intact.
  const mixedGate = ' \uFEFFacceptance_stall_launcher\u200B😀\u001C ';
  const renderedMixed = ' \uFEFFacceptance_stall_launcher\u200B😀 ';
  const maxGate = '😀'.repeat(decisions.TURN_STOP_GATE_MAX_CHARS);
  const exotic = [
    ['MIXED ORIGIN STOP', mixedGate, renderedMixed],
    ['CONTROL ORIGIN STOP', '\u0001', ''],
    ['MAX ORIGIN STOP', maxGate, maxGate],
  ];
  for (const [reason, rawGate, renderedGate] of exotic) {
    const env = v2([
      deny('host refusal', 'merge_guard_pre'),
      turnStop(reason, { gate: rawGate }),
    ], meta);
    assert.equal(decisions.validateEnvelope(env).ok, true, reason);
    assert.equal(decisions.turnStopOf(env).gate, rawGate, 'policy key stays raw');
    assert.deepEqual(decisions.turnStopAttribution(env), { hook: meta.hook, gate: renderedGate });
    const h = makeWire(t, { mode: 'enforce', envelope: env });
    h.settings.gates[rawGate] = null;
    assert.strictEqual(decisions.modeOf(rawGate, h.settings), null);
    assert.deepEqual((await h.pre()).result, { kind: 'deny', reason: 'host refusal' });
    assert.deepEqual(stopLogs(h.warnings), []);
    const logs = unattributedLogs(h.warnings);
    assert.deepEqual(logs, [{
      code: 'turn_stop_unattributed', boundary: 'tools/pre-execute', hook: meta.hook,
      gate: renderedGate, reason,
    }], reason);
    assert.equal(logs[0].gate, decisions.turnStopAttribution(env).gate);
    assert.ok(Array.from(logs[0].gate).length <= decisions.TURN_STOP_GATE_MAX_CHARS);
    if (rawGate !== renderedGate) {
      assert.equal(h.warnings.some((line) => line.includes(rawGate)), false, 'raw controls are not logged');
    }
  }
  assert.equal(Array.from(decisions.turnStopAttribution(v2([turnStop('x', { gate: mixedGate })]), {}).gate).length < mixedGate.length, true);

  // Legacy missing/null origins still attest no gate and fail closed.
  for (const [label, extra] of [['missing', {}], ['null', { gate: null }]]) {
    const reason = 'LEGACY ' + label.toUpperCase();
    const envelope = v2([
      deny('force-push needs approval', 'merge_guard_pre'),
      turnStop(reason, extra),
    ], meta);
    assert.equal(decisions.turnStopOf(envelope).gate, null, label);
    const h = makeWire(t, { mode: 'enforce', envelope });
    assert.deepEqual((await h.pre()).result, { kind: 'deny', reason: 'force-push needs approval' });
    assert.deepEqual(stopLogs(h.warnings), []);
    const logs = unattributedLogs(h.warnings);
    assert.deepEqual(logs, [{
      code: 'turn_stop_unattributed', boundary: 'tools/pre-execute', hook: meta.hook,
      gate: null, reason,
    }], label);
    assert.deepEqual(Object.keys(logs[0]).sort(), keys);
  }
});

test('r17c_turn_stop_gate_blank_set_is_explicit_shared_and_preserves_raw_nonblank', async (t) => {
  const expected = [
    0x0009, 0x000A, 0x000B, 0x000C, 0x000D,
    0x001C, 0x001D, 0x001E, 0x001F, 0x0020,
    0x0085, 0x00A0, 0x1680,
    0x2000, 0x2001, 0x2002, 0x2003, 0x2004, 0x2005,
    0x2006, 0x2007, 0x2008, 0x2009, 0x200A,
    0x2028, 0x2029, 0x202F, 0x205F, 0x3000, 0xFEFF,
  ];
  assert.equal(expected.length, 30);
  assert.equal(Object.isFrozen(decisions.TURN_STOP_GATE_WHITESPACE_CODE_POINTS), true);
  assert.deepEqual([...decisions.TURN_STOP_GATE_WHITESPACE_CODE_POINTS], expected);
  assert.equal(decisions.isBlankTurnStopGate(''), true);
  for (const point of expected) {
    const gate = String.fromCodePoint(point);
    assert.equal(decisions.isBlankTurnStopGate(gate), true, 'blank U+' + point.toString(16).padStart(4, '0'));
    const checked = decisions.validateEnvelope(v2([turnStop('x', { gate })]));
    assert.equal(checked.ok, false, 'blank gate must reject U+' + point.toString(16).padStart(4, '0'));
    assert.match(checked.reason, /gate must not be blank/);
    assert.equal(decisions.turnStopOf(v2([turnStop('x', { gate })])), null);
  }
  const allBlank = expected.map((point) => String.fromCodePoint(point)).join('');
  assert.equal(decisions.isBlankTurnStopGate(allBlank), true);
  assert.equal(decisions.validateEnvelope(v2([turnStop('x', { gate: allBlank + '\n\t' })])).ok, false);
  assert.equal(decisions.isBlankTurnStopGate('\u200B'), false, 'zero-width space is not whitespace in the shared set');
  assert.equal(decisions.isBlankTurnStopGate(' \u200B '), false);
  assert.equal(decisions.isBlankTurnStopGate('\u0001'), false, 'non-whitespace controls are nonblank');

  const mixed = ' \uFEFFacceptance_stall_launcher\u200B😀\u001C ';
  const sanitized = ' \uFEFFacceptance_stall_launcher\u200B😀 ';
  for (const raw of ['\u200B', '\u0001', mixed, ' g'.repeat(100), '😀'.repeat(200)]) {
    const env = v2([turnStop('nonblank', { gate: raw })]);
    const checked = decisions.validateEnvelope(env);
    assert.equal(checked.ok, true, JSON.stringify(raw));
    assert.equal(decisions.turnStopOf(env).gate, raw, 'validated attribution is preserved byte-for-byte');
    assert.equal(decisions.boundAdvisoryText(mixed, decisions.TURN_STOP_GATE_MAX_CHARS), sanitized);
  }
  const mixedEnv = v2([turnStop('mixed stop', { gate: mixed })]);
  assert.deepEqual(decisions.turnStopAttribution(mixedEnv), { hook: hookMeta.hook, gate: sanitized });
  assert.ok(decisions.turnStopGuidance(mixed, decisions.turnStopAttribution(mixedEnv)).includes('(gate: ' + sanitized + ')'));
  // Admission is whitespace-only, while bounded advisory rendering keeps the
  // existing control-character sanitizer. A gate made only of non-whitespace
  // controls is policy-addressable by its raw value but sanitizes to empty.
  const controlEnv = v2([turnStop('control stop', { gate: '\u0001' })]);
  assert.deepEqual(decisions.turnStopOf(controlEnv), { continue: false, stopReason: 'control stop', gate: '\u0001' });
  assert.deepEqual(decisions.turnStopAttribution(controlEnv), { hook: hookMeta.hook, gate: '' });
  assert.equal(decisions.turnStopGuidance('control', decisions.turnStopAttribution(controlEnv)).includes('(gate:'), false);

  // Policy indexes the raw validated attribution, not a trimmed/sanitized gate.
  const hook = 'merge_guard_pre,acceptance_stall_launcher';
  const meta = { hook, event: 'tool.pre', adapter: 'dsh' };
  const rawEnv = v2([deny('merge denied'), turnStop('MIXED STOP', { gate: mixed })], meta);
  const adapter = makeWire(t, {
    mode: 'enforce',
    gates: { [mixed]: 'enforce', [sanitized]: 'shadow', acceptance_stall_launcher: 'shadow' },
    envelope: rawEnv,
  });
  assert.equal(decisions.modeOf(mixed, adapter.settings), 'enforce');
  assert.equal(decisions.modeOf(sanitized, adapter.settings), 'shadow');
  assert.equal(decisions.modeOf('acceptance_stall_launcher', adapter.settings), 'shadow');
  const result = (await adapter.pre()).result;
  assert.equal(result.kind, 'deny');
  assert.ok(result.reason.endsWith(decisions.withTurnStopGuidance('merge denied', 'MIXED STOP', { hook, gate: sanitized }).slice('merge denied'.length)));
  assert.ok(result.reason.includes('(gate: ' + sanitized + ')'));
  assert.equal(result.reason.includes(mixed), false, 'rendering uses the existing bounded sanitizer');
  assert.deepEqual(stopLogs(adapter.warnings), [{
    code: 'turn_stop_requested', boundary: 'tools/pre-execute', hook,
    gate: sanitized, reason: 'MIXED STOP', shadowed: false,
  }]);
});

test('r17c_turn_stop_gate_blank_vectors_match_python_contract', () => {
  const expected = [...decisions.TURN_STOP_GATE_WHITESPACE_CODE_POINTS];
  const allBlank = expected.map((point) => String.fromCodePoint(point)).join('');
  const mixed = ' \uFEFFacceptance_stall_launcher\u200B😀\u001C ';
  const gates = [
    ...expected.map((point) => String.fromCodePoint(point)),
    allBlank, '', ' \t\n', '\u200B', '\u0001', 'acceptance_stall_launcher', mixed,
    'g'.repeat(200), '😀'.repeat(200), 'g'.repeat(201), '😀'.repeat(201),
  ];
  const script = [
    'import json, sys',
    'from pact_harness.contract.directives import TURN_STOP_GATE_MAX_CHARS, TURN_STOP_GATE_WHITESPACE_CODE_POINTS, Directive, isBlankTurnStopGate',
    'from pact_harness.errors import ContractError',
    'gates = json.load(sys.stdin)',
    'out = {"points": sorted(TURN_STOP_GATE_WHITESPACE_CODE_POINTS), "max": TURN_STOP_GATE_MAX_CHARS, "vectors": []}',
    'for gate in gates:',
    '    valid = True',
    '    raw = None',
    '    try:',
    '        d = Directive.turn_stop("x", gate=gate)',
    '        raw = d.to_dict().get("gate")',
    '    except ContractError:',
    '        valid = False',
    '    out["vectors"].append({"blank": isBlankTurnStopGate(gate), "valid": valid, "raw": raw})',
    'print(json.dumps(out, ensure_ascii=False))',
  ].join('\n');
  const pySrc = path.join(path.resolve(import.meta.dirname, '..', '..', '..'), 'python', 'src');
  const probe = spawnSync(process.env.PACT_TEST_PYTHON ?? 'python3', ['-c', script], {
    input: JSON.stringify(gates), encoding: 'utf8', env: { ...process.env, PYTHONPATH: pySrc },
  });
  assert.equal(probe.status, 0, probe.stderr || probe.stdout);
  const python = JSON.parse(probe.stdout);
  assert.deepEqual(python.points, expected);
  assert.equal(python.max, decisions.TURN_STOP_GATE_MAX_CHARS);
  gates.forEach((gate, index) => {
    const env = v2([turnStop('x', { gate })]);
    const checked = decisions.validateEnvelope(env);
    const stop = decisions.turnStopOf(env);
    assert.equal(python.vectors[index].blank, decisions.isBlankTurnStopGate(gate), JSON.stringify(gate));
    assert.equal(python.vectors[index].valid, checked.ok, JSON.stringify(gate));
    assert.equal(python.vectors[index].raw, stop ? stop.gate : null, JSON.stringify(gate));
  });
});

test('r17c_turn_stopping_enforces_first_enforced_block_after_shadow_or_off', async (t) => {
  const meta = { hook: 'stop_background_gate,acceptance_stall_launcher', event: 'turn.stop', adapter: 'dsh' };
  const blockOf = (reason, gate) => ({ kind: 'block', reason, gate });
  const stopOf = (gate = 'stop_background_gate') => turnStop('shadow-origin stop', { gate });
  async function turnEnd(h) {
    const listener = h.listeners.get('agent/turn-stopping')?.[0];
    assert.equal(typeof listener, 'function');
    await listener({ agent: h.agent, turn: 'r17c-turn' });
  }

  // Cold F-R17-SEC-01: a shadow block first must not hide a later enforced
  // block. The shadow-origin stop is diagnostic-only and suppresses nothing.
  const shadowFirst = makeWire(t, {
    mode: 'enforce',
    gates: { stop_background_gate: 'shadow', acceptance_stall_launcher: 'enforce' },
    envelope: v2([
      blockOf('SHADOW FIRST', 'stop_background_gate'),
      stopOf(),
      blockOf('ENFORCED LATER', 'acceptance_stall_launcher'),
    ], meta),
  });
  await turnEnd(shadowFirst);
  assert.equal(shadowFirst.steered.length, 1);
  assert.deepEqual(shadowFirst.steered[0].content, [{ type: 'text', text: 'ENFORCED LATER' }]);
  assert.deepEqual(stopLogs(shadowFirst.warnings), [{
    code: 'turn_stop_requested', boundary: 'agent/turn-stopping', hook: meta.hook,
    gate: 'stop_background_gate', reason: 'shadow-origin stop', shadowed: true, hostAlreadyStopping: true,
  }]);
  assert.equal(shadowFirst.warnings.some((line) => line.includes('would have refused the turn end')), false);

  // Enforced-first stays unchanged.
  const enforcedFirst = makeWire(t, {
    mode: 'enforce',
    gates: { merge_guard_pre: 'enforce', stop_background_gate: 'shadow', acceptance_stall_launcher: 'enforce' },
    envelope: v2([
      blockOf('ENFORCED FIRST', 'merge_guard_pre'),
      blockOf('SHADOW AFTER', 'stop_background_gate'),
      stopOf(),
      blockOf('ENFORCED SECOND', 'acceptance_stall_launcher'),
    ], meta),
  });
  await turnEnd(enforcedFirst);
  assert.equal(enforcedFirst.steered.length, 1);
  assert.deepEqual(enforcedFirst.steered[0].content, [{ type: 'text', text: 'ENFORCED FIRST' }]);
  assert.equal(enforcedFirst.warnings.some((line) => line.includes('would have refused the turn end')), false);

  // All-shadow blocks: no steer, one diagnostic for the first visible block.
  const allShadow = makeWire(t, {
    mode: 'enforce',
    gates: { stop_background_gate: 'shadow', handoff_ordering_gate: 'shadow' },
    envelope: v1([
      blockOf('SHADOW FIRST', 'stop_background_gate'),
      blockOf('SHADOW SECOND', 'handoff_ordering_gate'),
    ], meta),
  });
  await turnEnd(allShadow);
  assert.equal(allShadow.steered.length, 0);
  assert.deepEqual(
    allShadow.warnings.filter((line) => line.includes('would have refused the turn end')),
    ['pact-dsh: PACT would have refused the turn end: SHADOW FIRST'],
  );

  // An off block is filtered before selection; a later enforced block steers.
  const offFirst = makeWire(t, {
    mode: 'enforce',
    gates: { stop_background_gate: 'off', acceptance_stall_launcher: 'enforce' },
    envelope: v1([
      blockOf('OFF FIRST', 'stop_background_gate'),
      blockOf('ENFORCED LATER', 'acceptance_stall_launcher'),
    ], meta),
  });
  await turnEnd(offFirst);
  assert.equal(offFirst.steered.length, 1);
  assert.deepEqual(offFirst.steered[0].content, [{ type: 'text', text: 'ENFORCED LATER' }]);
  assert.equal(offFirst.warnings.some((line) => line.includes('would have refused the turn end')), false);
  assert.equal(offFirst.warnings.some((line) => line.includes('OFF FIRST')), false);
});

test('r17c_post_execute_enforces_first_enforced_block_after_shadow_or_off', async (t) => {
  const meta = { hook: 'stop_background_gate,acceptance_stall_launcher', event: 'tool.post', adapter: 'dsh' };
  const blockOf = (reason, gate) => ({ kind: 'block', reason, gate });
  const POST_NEXT = { kind: 'post-next' };
  const value = (h) => ({
    kind: 'foreground', cwd: h.stateRoot, exitCode: 0, signal: null, timedOut: false, aborted: false,
    timeoutMs: 1, stdout: { text: 'ok', truncated: false }, stderr: { text: '', truncated: false },
  });
  async function post(h) {
    const listener = h.listeners.get('tools/post-execute')?.[0];
    assert.equal(typeof listener, 'function');
    let nextCalls = 0;
    const result = await listener({
      callId: 'r17c-post-1', name: 'bash', arguments: { command: 'true' }, agent: h.agent,
    }, { isError: false, value: value(h) }, async () => { nextCalls += 1; return POST_NEXT; });
    return { result, nextCalls };
  }

  // Shadow block first, then an enforced block: return the enforced block's
  // exact feedback while preserving additive contexts. No shadow diagnostic.
  const shadowFirst = makeWire(t, {
    mode: 'enforce',
    gates: { stop_background_gate: 'shadow', acceptance_stall_launcher: 'enforce' },
    envelope: v1([
      blockOf('SHADOW FIRST', 'stop_background_gate'),
      inject('keep visible context'),
      blockOf('ENFORCED LATER', 'acceptance_stall_launcher'),
    ], meta),
  });
  const enforcedResult = await post(shadowFirst);
  assert.deepEqual(enforcedResult.result, {
    kind: 'block',
    feedback: [{ type: 'text', text: 'ENFORCED LATER' }],
    additionalContexts: [{
      role: 'user', content: [{ type: 'text', text: 'keep visible context' }], source: { kind: 'pact-dsh' },
    }],
  });
  assert.equal(enforcedResult.nextCalls, 0);
  assert.equal(shadowFirst.warnings.some((line) => line.includes('would have blocked the tool result')), false);
  assert.equal(shadowFirst.warnings.some((line) => line.includes('SHADOW FIRST') || line.includes('ENFORCED LATER')), false);

  // Enforced-first stays unchanged.
  const enforcedFirst = makeWire(t, {
    mode: 'enforce',
    gates: { merge_guard_pre: 'enforce', acceptance_stall_launcher: 'enforce' },
    envelope: v1([
      blockOf('ENFORCED FIRST', 'merge_guard_pre'),
      blockOf('ENFORCED SECOND', 'acceptance_stall_launcher'),
    ], meta),
  });
  const firstResult = await post(enforcedFirst);
  assert.deepEqual(firstResult.result, {
    kind: 'block', feedback: [{ type: 'text', text: 'ENFORCED FIRST' }], additionalContexts: [],
  });
  assert.equal(firstResult.nextCalls, 0);
  assert.equal(enforcedFirst.warnings.some((line) => line.includes('would have blocked the tool result')), false);

  // All-shadow blocks: pass through and diagnose only the first visible block.
  const allShadow = makeWire(t, {
    mode: 'enforce',
    gates: { stop_background_gate: 'shadow', handoff_ordering_gate: 'shadow' },
    envelope: v1([
      blockOf('SHADOW FIRST', 'stop_background_gate'),
      blockOf('SHADOW SECOND', 'handoff_ordering_gate'),
    ], meta),
  });
  const shadowResult = await post(allShadow);
  assert.deepEqual(shadowResult.result, POST_NEXT);
  assert.equal(shadowResult.nextCalls, 1);
  assert.deepEqual(
    allShadow.warnings.filter((line) => line.includes('would have blocked the tool result')),
    ['pact-dsh: PACT would have blocked the tool result (stop_background_gate): SHADOW FIRST'],
  );

  // An off block is filtered before selection; a later enforced block wins.
  const offFirst = makeWire(t, {
    mode: 'enforce',
    gates: { stop_background_gate: 'off', acceptance_stall_launcher: 'enforce' },
    envelope: v1([
      blockOf('OFF FIRST', 'stop_background_gate'),
      blockOf('ENFORCED LATER', 'acceptance_stall_launcher'),
    ], meta),
  });
  const offResult = await post(offFirst);
  assert.deepEqual(offResult.result, {
    kind: 'block', feedback: [{ type: 'text', text: 'ENFORCED LATER' }], additionalContexts: [],
  });
  assert.equal(offResult.nextCalls, 0);
  assert.equal(offFirst.warnings.some((line) => line.includes('would have blocked the tool result')), false);
  assert.equal(offFirst.warnings.some((line) => line.includes('OFF FIRST')), false);
});

test('r17c_pre_step_rejects_for_any_enforced_deny_after_an_earlier_shadow_or_off_deny', async (t) => {
  const meta = { hook: 'stop_background_gate,handoff_ordering_gate', event: 'prompt.submit', adapter: 'dsh' };
  const denyOf = (reason, rule) => ({ kind: 'deny', reason, rule });
  const STEP_NEXT = { kind: 'step-next' };
  async function step(h) {
    const listener = h.listeners.get('agent/pre-step')?.[0];
    assert.equal(typeof listener, 'function');
    let nextCalls = 0;
    const result = await listener(
      { agent: h.agent, turn: 'r17c-step', step: 1, messages: [] },
      async () => { nextCalls += 1; return STEP_NEXT; },
    );
    return { result, nextCalls };
  }
  const rejectWarnings = (h) => h.warnings.filter((line) => line.includes('would have rejected the step'));

  // Cold shadow-deny-first: every enforced deny is authoritative, matching
  // decisions.decidePre (G-47). A shadow diagnostic must not become the verdict.
  const shadowFirstEnv = v1([
    denyOf('SHADOW DENY FIRST', 'stop_background_gate'),
    denyOf('ENFORCED DENY LATER', 'handoff_ordering_gate'),
  ], meta);
  const shadowFirst = makeWire(t, {
    mode: 'enforce',
    gates: { stop_background_gate: 'shadow', handoff_ordering_gate: 'enforce' },
    envelope: shadowFirstEnv,
  });
  const shadowResult = await step(shadowFirst);
  assert.deepEqual(shadowResult.result, { kind: 'reject' });
  assert.equal(shadowResult.nextCalls, 0);
  assert.deepEqual(rejectWarnings(shadowFirst), []);
  assert.deepEqual(
    decisions.decidePre(decisions.visibleDirectives(shadowFirstEnv.directives, shadowFirst.settings), shadowFirst.settings),
    { decision: { kind: 'deny', reason: 'ENFORCED DENY LATER' }, shadowed: null },
  );

  // All-shadow refusals remain diagnostic-only; next() runs, first is warned.
  const allShadowEnv = v1([
    denyOf('SHADOW DENY FIRST', 'stop_background_gate'),
    denyOf('SHADOW DENY SECOND', 'handoff_ordering_gate'),
  ], meta);
  const allShadow = makeWire(t, {
    mode: 'enforce',
    gates: { stop_background_gate: 'shadow', handoff_ordering_gate: 'shadow' },
    envelope: allShadowEnv,
  });
  const allShadowResult = await step(allShadow);
  assert.deepEqual(allShadowResult.result, STEP_NEXT);
  assert.equal(allShadowResult.nextCalls, 1);
  assert.deepEqual(rejectWarnings(allShadow), [
    'pact-dsh: PACT would have rejected the step (stop_background_gate): SHADOW DENY FIRST',
  ]);
  const allShadowPreview = decisions.decidePre(decisions.visibleDirectives(allShadowEnv.directives, allShadow.settings), allShadow.settings);
  assert.equal(allShadowPreview.decision, null);
  assert.equal(allShadowPreview.shadowed, 'PACT would have denied (stop_background_gate): SHADOW DENY FIRST');
  assert.equal(rejectWarnings(allShadow)[0].includes(allShadowPreview.shadowed.split('denied ')[1]), true);

  // Enforced-first stays unchanged.
  const enforcedFirst = makeWire(t, {
    mode: 'enforce',
    gates: { handoff_ordering_gate: 'enforce', stop_background_gate: 'shadow' },
    envelope: v1([
      denyOf('ENFORCED DENY FIRST', 'handoff_ordering_gate'),
      denyOf('SHADOW DENY AFTER', 'stop_background_gate'),
    ], meta),
  });
  const firstResult = await step(enforcedFirst);
  assert.deepEqual(firstResult.result, { kind: 'reject' });
  assert.equal(firstResult.nextCalls, 0);
  assert.deepEqual(rejectWarnings(enforcedFirst), []);

  // Off deny is filtered before selection; a later enforced deny still rejects.
  const offFirst = makeWire(t, {
    mode: 'enforce',
    gates: { stop_background_gate: 'off', handoff_ordering_gate: 'enforce' },
    envelope: v1([
      denyOf('OFF DENY FIRST', 'stop_background_gate'),
      denyOf('ENFORCED DENY LATER', 'handoff_ordering_gate'),
    ], meta),
  });
  const offResult = await step(offFirst);
  assert.deepEqual(offResult.result, { kind: 'reject' });
  assert.equal(offResult.nextCalls, 0);
  assert.deepEqual(rejectWarnings(offFirst), []);
  assert.equal(offFirst.warnings.some((line) => line.includes('OFF DENY FIRST')), false);
});
