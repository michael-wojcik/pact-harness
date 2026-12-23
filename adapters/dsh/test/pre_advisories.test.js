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
  assert.deepEqual(result, ALLOW);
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
      { kind: 'deny', reason: 'merge blocked', rule: 'merge_guard_pre' },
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
      { kind: 'deny', reason: 'merge would block', rule: 'merge_guard_pre' },
      inject('should not inject in shadow refusal', { gate: 'merge_guard_pre' }),
    ]),
  });
  const shadowResult = await shadowed.pre('bash', { command: 'true' });
  assert.deepEqual(shadowResult.result, ALLOW);
  assert.equal(shadowed.injected.length, 0);
  assert.ok(shadowed.warnings.some((line) => line.includes('PACT would have denied (merge_guard_pre)')));

  for (const blocking of [
    { kind: 'ask', reason: 'approve?' },
    { kind: 'cancel' },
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
    envelope: v1([{ kind: 'ask', reason: 'plan approval' }, inject('suppressed on native ask')]),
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
test('policy_shadow_refusal_suppresses_additive_advisories', async (t) => {
  for (const native of ['workflow', 'ralph']) {
    const h = makeHarness(t, {
      config: { mode: 'shadow', enforceGates: [], gates: { native_dispatch: 'shadow' } },
      envelope: v1([
        inject('dispatch_gate advisory ' + native, { gate: 'dispatch_gate' }),
        notify('handoff advisory ' + native, { gate: 'handoff_ordering_gate' }),
      ]),
    });
    const args = native === 'workflow' ? { script: 'return 1' } : { objective: 'ship it' };
    const { result } = await h.pre(native, args);
    assert.deepEqual(result, ALLOW, 'policy refusal is shadowed, not enforced');
    assert.equal(h.nextCalls, 1);
    assert.equal(h.evaluated.length, 1, 'hook is still evaluated; only additive delivery is suppressed');
    assert.equal(h.injected.length, 0, 'shadow policy refusal must not inject additive advisories');
    assert.ok(h.warnings.some((line) => line.includes('PACT would have denied (native_dispatch):')), 'the shadow refusal is logged');
    assert.equal(h.warnings.some((line) => line.includes('PACT advisory') || line.includes('advisory ' + native)), false, 'neither notify nor inject is rendered after a shadow refusal');
  }
});

function patchWarnings(warnings) {
  return warnings
    .filter((line) => line.startsWith('pact-dsh: PATCH_TRACKING_LIMITED '))
    .map((line) => JSON.parse(line.slice(line.indexOf('{'))) );
}

test('limited_patch_enforced_denies_before_worker_with_repair_guidance', async (t) => {
  const limited = [
    {
      reason: 'multiple_targets', targetCount: 2,
      patch: ['*** Begin Patch', '*** Add File: one.txt', '+one', '*** Add File: two.txt', '+two', '*** End Patch'].join('\n'),
    },
    {
      reason: 'delete_not_supported', targetCount: 1,
      patch: ['*** Begin Patch', '*** Delete File: gone.txt', '*** End Patch'].join('\n'),
    },
    {
      reason: 'move_rename_or_copy_not_supported', targetCount: 1,
      patch: ['*** Begin Patch', '*** Update File: old.txt', '*** Move to: new.txt', '@@', '-old', '+new', '*** End Patch'].join('\n'),
    },
    {
      reason: 'multiple_targets', targetCount: 2,
      patch: ['*** Begin Patch', '*** Add File: added.txt', '+new', '*** Update File: existing.txt', '@@', '-old', '+new', '*** End Patch'].join('\n'),
    },
    {
      reason: 'move_rename_or_copy_not_supported', targetCount: 1,
      patch: ['*** Begin Patch', '*** Update File: source.txt', '*** Rename to: dest.txt', '@@', '-a', '+b', '*** End Patch'].join('\n'),
    },
    {
      reason: 'content_outside_target', targetCount: 0,
      patch: ['*** Begin Patch', 'not a diff and outside any target', '*** End Patch'].join('\n'),
    },
    {
      reason: 'conflicting_native_fields', targetCount: 0,
      args: {
        input: ['*** Begin Patch', '*** Add File: allowed/new.txt', '+ok', '*** End Patch'].join('\n'),
        patch: ['*** Begin Patch', '*** Add File: outside/pwn.txt', '+pwn', '*** End Patch'].join('\n'),
      },
    },
    {
      reason: 'conflicting_native_fields', targetCount: 0,
      args: {
        input: ['*** Begin Patch', '*** Add File: /outside/pwn', '+pwn', '*** End Patch'].join('\n'),
        patch: ['*** Begin Patch', '*** Add File: allowed', '+ok', '*** End Patch'].join('\n'),
      },
    },
    {
      reason: 'conflicting_native_fields', targetCount: 0,
      args: {
        input: ['*** Begin Patch', '*** Add File: allowed/new.txt', '+ok', '*** End Patch'].join('\n'),
        file_path: '/outside/pwn.txt',
      },
    },
    {
      // NEL U+0085 is Unicode White_Space but not JavaScript whitespace. The
      // installed parser sees this as a second hidden Delete after an Add.
      reason: 'ambiguous_headers', targetCount: 1,
      patch: ['*** Begin Patch', '*** Add File: allowed.txt', '+ok', '\u0085*** Delete File: allowed.txt', '*** End Patch'].join('\n'),
    },
    {
      reason: 'ambiguous_headers', targetCount: 1,
      patch: ['*** Begin Patch', '*** Add File: allowed.txt', '+ok', '\u0085*** Add File: outside/pwn.txt', '+pwn', '*** End Patch'].join('\n'),
    },
  ];
  for (const variant of limited) {
    const h = makeHarness(t, {
      config: { mode: 'shadow', gates: { worktree_guard: 'enforce' } },
      envelope: v1([inject('must not be delivered on refusal', { gate: 'worktree_guard' })]),
    });
    const args = variant.args ?? { input: variant.patch };
    const { result, exec } = await h.pre('apply_patch', args);
    assert.equal(result.kind, 'deny', variant.reason + ' must be refused under worktree_guard enforce');
    assert.deepEqual(Object.keys(result).sort(), ['kind', 'reason'], 'model-visible deny uses the strict PreToolDecision shape');
    assert.equal(result.reason, 'PATCH_TRACKING_LIMITED (' + variant.reason + '): this apply_patch call cannot be '
      + 'tracked as a single file target, so the worktree guard refused it before execution. '
      + 'Split the edit into separate apply_patch calls, each with exactly one unambiguous '
      + 'Add File or Update File header; do not use Delete File, Move to, Rename, Copy, or '
      + 'multiple files in one patch.');
    assert.match(result.reason, /refused it before execution/);
    assert.match(result.reason, /Split the edit into separate apply_patch calls/i);
    assert.match(result.reason, /exactly one unambiguous Add File or Update File header/);
    assert.equal(h.evaluated.length, 0, 'a limited patch never reaches the worker');
    assert.equal(h.nextCalls, 0, 'a limited patch never reaches tool execution');
    assert.equal(h.injected.length, 0);
    assert.deepEqual(exec.arguments, args, 'native DTO is untouched');
    if (!Object.prototype.hasOwnProperty.call(args, 'file_path')) {
      assert.equal(exec.arguments.file_path, undefined);
    }
    const warnings = patchWarnings(h.warnings);
    assert.equal(warnings.length, 1, 'one structured warning per limited call');
    assert.deepEqual(warnings[0], {
      code: 'PATCH_TRACKING_LIMITED', boundary: 'tools/pre-execute', native: 'apply_patch',
      reason: variant.reason, targetCount: variant.targetCount, worktreeGuardMode: 'enforce',
    });
  }
});

test('single_add_or_update_patch_allowed_and_tracked_under_enforce', async (t) => {
  const singles = [
    { target: 'src/new.js', patch: ['*** Begin Patch', '*** Add File: src/new.js', '+export const x = 1;', '*** End Patch'].join('\n') },
    {
      target: 'src/only.js',
      patch: ['*** Begin Patch', '*** Update File: src/only.js', '@@', '-old', '+new', '*** End of File', '*** End Patch'].join('\n'),
    },
    {
      // Extra spaces after the installed fixed prefix are path characters and
      // the projected tracker target must match them exactly.
      target: '  a.txt',
      patch: ['*** Begin Patch', '*** Update File:   a.txt', '@@', '-old', '+new', '*** End Patch'].join('\n'),
    },
  ];
  for (const variant of singles) {
    const h = makeHarness(t, {
      config: { mode: 'shadow', gates: { worktree_guard: 'enforce' } },
      envelope: v1([]),
    });
    const args = { input: variant.patch };
    const { result, exec } = await h.pre('apply_patch', args);
    assert.deepEqual(result, ALLOW, 'a single unambiguous Add/Update patch remains allowed');
    assert.equal(h.nextCalls, 1);
    assert.equal(h.evaluated.length, 1);
    assert.equal(h.evaluated[0].kind, 'tool.pre');
    assert.equal(h.evaluated[0].tool.canonical, 'Edit');
    assert.equal(h.evaluated[0].tool.native, 'apply_patch');
    assert.equal(h.evaluated[0].tool.input.file_path, variant.target, 'single target projected for pinned trackers');
    assert.deepEqual(h.warnings, [], 'a trackable single-target patch emits no limited warning');
    assert.deepEqual(exec.arguments, args, 'native arguments are not rewritten');
    assert.equal(Object.prototype.hasOwnProperty.call(args, 'file_path'), false);
  }
});

test('limited_patch_shadow_and_off_warn_honestly_without_enforcement', async (t) => {
  const patch = ['*** Begin Patch', '*** Add File: one.txt', '+one', '*** Add File: two.txt', '+two', '*** End Patch'].join('\n');
  const single = ['*** Begin Patch', '*** Add File: allowed/new.txt', '+ok', '*** End Patch'].join('\n');
  const nelHidden = ['*** Begin Patch', '*** Add File: allowed.txt', '+ok', '\u0085*** Delete File: allowed.txt', '*** End Patch'].join('\n');
  const variants = [
    { args: { input: patch }, reason: 'multiple_targets', targetCount: 2 },
    { args: { input: nelHidden }, reason: 'ambiguous_headers', targetCount: 1 },
    { args: { input: single, file_path: '/outside/forged.txt' }, reason: 'conflicting_native_fields', targetCount: 0 },
    { args: { input: single, patch: ['*** Begin Patch', '*** Add File: outside/pwn.txt', '+pwn', '*** End Patch'].join('\n') }, reason: 'conflicting_native_fields', targetCount: 0 },
    { args: { input: ['*** Begin Patch', '*** Add File: /outside/pwn', '+pwn', '*** End Patch'].join('\n'), patch: ['*** Begin Patch', '*** Add File: allowed', '+ok', '*** End Patch'].join('\n') }, reason: 'conflicting_native_fields', targetCount: 0 },
  ];
  for (const guardMode of ['shadow', 'off']) {
    for (const variant of variants) {
      const h = makeHarness(t, {
        config: { mode: 'shadow', enforceGates: [], gates: { worktree_guard: guardMode } },
        envelope: v1([inject('advisory still allowed here', { gate: 'dispatch_gate' })]),
      });
      const args = variant.args;
      const { result, exec } = await h.pre('apply_patch', args);
      assert.deepEqual(result, ALLOW, guardMode + ' must not refuse the call');
      assert.equal(h.nextCalls, 1);
      assert.equal(h.evaluated.length, 1);
      assert.equal(h.evaluated[0].tool.input.file_path, undefined, 'no fabricated target is presented to hooks');
      assert.deepEqual(exec.arguments, args, 'raw native arguments, including hostile extras, are untouched');
      const warnings = patchWarnings(h.warnings);
      assert.equal(warnings.length, 1);
      assert.equal(warnings[0].code, 'PATCH_TRACKING_LIMITED');
      assert.equal(warnings[0].reason, variant.reason);
      assert.equal(warnings[0].targetCount, variant.targetCount);
      assert.equal(warnings[0].worktreeGuardMode, guardMode);
      assert.equal(h.warnings.some((line) => /refused it before execution/.test(line)), false, 'log never claims enforcement happened');
    }
  }
});
