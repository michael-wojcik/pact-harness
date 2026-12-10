/**
 * G-16 (P5) — per-gate approval-surface fixtures.
 *
 * Every row of docs/conformance/gate-matrix.json gets a fixture asserting its
 * REAL rendered-control class and its ACTUAL mode: a deny-control row refuses
 * only when its gate is enforced, and a shadow row is logged as a would-deny
 * rather than denied (the design explicitly forbids crediting enforcement to
 * shadow gates). Only bootstrap_gate emits an ask; no other row claims one.
 *
 * The matrix is read as the single source of truth: a fixture family that drifts
 * from the matrix fails the coverage test, and the default configuration's mode
 * for each gate is asserted equal to the matrix's recorded mode.
 */

import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';

import {
  decidePre,
  directiveGate,
  modeOf,
  policyRefusal,
  POLICY_RULES,
  shouldEnforce,
  visibleDirectives,
} from '../lib/decisions.js';
import * as events from '../lib/events.js';
import { DEFAULT_ENFORCE_GATES, normalizeConfig, wire } from '../index.js';

const here = path.dirname(new URL(import.meta.url).pathname);
const repoRoot = path.resolve(here, '..', '..', '..');
const matrixPath = path.join(repoRoot, 'docs', 'conformance', 'gate-matrix.json');
const matrix = JSON.parse(fs.readFileSync(matrixPath, 'utf8'));
const rows = Array.isArray(matrix.rows) ? matrix.rows : [];

const settings = (overrides = {}) =>
  normalizeConfig({
    mode: 'shadow',
    enforceGates: [...DEFAULT_ENFORCE_GATES],
    ...overrides,
  });
const defaults = settings();

const envelope = (directives) => ({
  v: 1,
  directives,
  meta: { hook: 'test', event: 'tool.pre', adapter: 'dsh' },
});

const nextAllow = async () => ({ kind: 'allow-from-next' });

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

function depsFor(evaluate, ctx) {
  return {
    logger: ctx.logger,
    evaluate,
    makeMessage: (text) => ({ role: 'user', content: [{ type: 'text', text }], source: { kind: 'pact-dsh' } }),
  };
}

const leadAgent = () => ({
  name: 'lead',
  session: { id: 'session-9e8b24c7-lead', header: { cwd: '/tmp/project' } },
  inject: () => {},
});

const execFor = (name, args) => ({
  callId: 'call-' + name,
  name,
  arguments: args,
  agent: leadAgent(),
});

/**
 * The fixture family per matrix row. 'deny+ask' is bootstrap_gate alone (the
 * only row that emits an ask); 'policy' rows render through policyRefusal
 * before the hook round; 'block' rows render at the post-execute sink.
 */
const FIXTURE_SPECS = Object.freeze({
  merge_guard_pre: 'deny',
  git_commit_check: 'deny',
  bootstrap_gate: 'deny+ask',
  wait_filler_gate: 'deny',
  dispatch_gate: 'deny',
  worktree_guard: 'deny',
  pin_staleness_gate: 'deny',
  pin_caps_gate: 'deny',
  task_claim_gate: 'none',
  handoff_ordering_gate: 'deny',
  stop_background_gate: 'block',
  validate_handoff: 'block',
  acceptance_stall_launcher: 'deny',
  run_code_capability: 'policy',
  native_dispatch: 'policy',
});

const CONTROL_OF_SPEC = Object.freeze({
  deny: 'deny',
  'deny+ask': 'deny',
  policy: 'deny',
  block: 'block',
  none: 'none',
});

test('W-APR-0: the fixture family covers every matrix row, its control, and its real mode', () => {
  assert.equal(rows.length, 15, 'the gate matrix has 15 rows');
  assert.deepEqual(
    Object.keys(FIXTURE_SPECS).sort(),
    rows.map((row) => row.gate).sort(),
    'every matrix row has exactly one fixture family',
  );
  for (const row of rows) {
    const spec = FIXTURE_SPECS[row.gate];
    assert.equal(
      CONTROL_OF_SPEC[spec],
      row.control,
      row.gate + ': fixture class matches the matrix control',
    );
    assert.equal(
      modeOf(row.gate, defaults),
      row.mode,
      row.gate + ': the bridge default mode matches the matrix mode',
    );
  }
});

test('W-APR-1: every deny-control hook row denies only when its gate is enforced', () => {
  const denyRows = rows.filter(
    (row) => row.control === 'deny' && row.kind === 'hook',
  );
  assert.ok(denyRows.length > 0);
  for (const row of denyRows) {
    const reason = 'fixture deny for ' + row.gate;
    const directives = [{ kind: 'deny', reason, rule: row.gate }];
    const base = settings();
    const outcome = decidePre(visibleDirectives(directives, base), base);
    if (row.mode === 'enforce') {
      assert.deepEqual(
        outcome.decision,
        { kind: 'deny', reason },
        row.gate + ': an enforced gate renders deny',
      );
    } else {
      assert.equal(outcome.decision, null, row.gate + ': a shadow gate must not deny');
      assert.match(
        String(outcome.shadowed),
        new RegExp(row.gate),
        row.gate + ': a shadow gate logs a would-deny naming the gate',
      );
    }
    // The mapping is reachable per gate without claiming enforcement today.
    const forced = settings({ gates: { [row.gate]: 'enforce' } });
    assert.deepEqual(
      decidePre(visibleDirectives(directives, forced), forced).decision,
      { kind: 'deny', reason },
      row.gate + ': a per-gate enforce entry renders deny',
    );
    // An off gate renders nothing at all (no deny, no log).
    const off = settings({ gates: { [row.gate]: 'off' } });
    const offOutcome = decidePre(visibleDirectives(directives, off), off);
    assert.equal(offOutcome.decision, null, row.gate + ': off renders no deny');
    assert.equal(offOutcome.shadowed, null, row.gate + ': off renders no log');
  }
});

test('W-APR-1/G-47: a shadowed deny cannot neutralise an enforced deny in any order', () => {
  const base = settings();
  // Reachable: bootstrap_gate has a null matcher and its degraded/load-failure
  // path denies every non-read-only tool, so its SHADOW deny can sit next to a
  // tool gate's ENFORCED deny in one folded envelope.
  const bootstrapDeny = { kind: 'deny', reason: 'bootstrap degraded deny', rule: 'bootstrap_gate' };
  const enforcedDeny = { kind: 'deny', reason: 'staged secret', rule: 'git_commit_check' };
  for (const order of [
    [bootstrapDeny, enforcedDeny],
    [enforcedDeny, bootstrapDeny],
  ]) {
    const outcome = decidePre(visibleDirectives(order, base), base);
    assert.deepEqual(
      outcome.decision,
      { kind: 'deny', reason: 'staged secret' },
      'the enforced deny is authoritative in either order',
    );
    assert.equal(outcome.shadowed, null, 'no would-deny log when an enforced deny renders');
  }
  // All-shadow: the FIRST refusal still drives the would-deny text.
  const allShadow = decidePre(
    visibleDirectives(
      [bootstrapDeny, { kind: 'deny', reason: 'other shadow deny', rule: 'wait_filler_gate' }],
      base,
    ),
    base,
  );
  assert.equal(allShadow.decision, null);
  assert.match(String(allShadow.shadowed), /bootstrap degraded deny/);
});

test('W-APR-1: the policy rows render through policyRefusal and their own mode', () => {
  const runExec = execFor('run_code', { code: 'return 1' });
  const runEvent = events.toolEvent('tool.pre', runExec, {});
  const sandboxPolicy = { mode: 'workspace-write' };

  const runRefusal = policyRefusal(runEvent, { settings: defaults, sandboxPolicy });
  assert.equal(runRefusal.rule, POLICY_RULES.RUN_CODE, 'run_code_capability is the refusing rule');
  assert.equal(shouldEnforce(runRefusal.rule, defaults), false, 'shadow: logged, never denied');
  const runForced = settings({ gates: { [POLICY_RULES.RUN_CODE]: 'enforce' } });
  assert.equal(
    shouldEnforce(POLICY_RULES.RUN_CODE, runForced),
    true,
    'run_code_capability renders deny when enforced',
  );
  const runOff = settings({ gates: { [POLICY_RULES.RUN_CODE]: 'off' } });
  assert.equal(
    policyRefusal(runEvent, { settings: runOff, sandboxPolicy }),
    null,
    'an off policy row is skipped before rendering',
  );

  const spawnExec = execFor('subagent', {
    name: 'architect',
    prompt: 'YOUR PACT ROLE: architect',
  });
  const spawnEvent = events.toolEvent('tool.pre', spawnExec, {});
  const playbook = { personas: [{ name: 'pact-architect' }] };
  const dispatchRefusal = policyRefusal(spawnEvent, { settings: defaults, playbook });
  assert.equal(
    dispatchRefusal.rule,
    POLICY_RULES.NATIVE_DISPATCH,
    'native_dispatch is the refusing rule for a PACT-shaped native spawn',
  );
  assert.equal(shouldEnforce(dispatchRefusal.rule, defaults), false, 'shadow: logged, never denied');
  const dispatchForced = settings({ gates: { [POLICY_RULES.NATIVE_DISPATCH]: 'enforce' } });
  assert.equal(
    shouldEnforce(POLICY_RULES.NATIVE_DISPATCH, dispatchForced),
    true,
    'native_dispatch renders deny when enforced',
  );
  const anonymous = events.toolEvent(
    'tool.pre',
    // The anonymous cold-reviewer lane: no name, no preset, no PACT token.
    execFor('subagent', { prompt: 'Review the working diff; no PACT semantics.' }),
    {},
  );
  assert.equal(
    policyRefusal(anonymous, { settings: defaults, playbook }),
    null,
    'the anonymous cold-reviewer lane stays allowed',
  );
});

test('W-APR-1: run_code_capability renders through the real pre-execute sink', async () => {
  // The matrix's policy-row witness says 'shadow logs, enforce denies'. This
  // drives the row through the SINK policy pre-pass in index.js (not just
  // policyRefusal): shadow falls through with a would-deny warning, enforce
  // refuses before the hook round.
  const sandboxPolicy = { resolve: () => ({ mode: 'workspace-write' }) };

  const shadowCtx = fakeCtx({ sandboxPolicy });
  let shadowEvaluations = 0;
  wire(
    shadowCtx,
    settings(),
    depsFor(async () => {
      shadowEvaluations += 1;
      return envelope([]);
    }, shadowCtx),
  );
  const [shadowResult] = await shadowCtx.emit(
    'tools/pre-execute',
    execFor('run_code', { code: 'return 1' }),
    nextAllow,
  );
  assert.deepEqual(shadowResult, { kind: 'allow-from-next' }, 'shadow mode renders allow');
  assert.match(
    shadowCtx.warnings.join('\n'),
    /PACT would have denied \(run_code_capability\)/,
    'the shadowed policy denial is logged with its rule',
  );
  assert.match(
    shadowCtx.warnings.join('\n'),
    /PTC transport can execute commands/,
    'the log carries the policy reason',
  );
  assert.equal(shadowEvaluations, 1, 'a shadowed policy still runs the hook round');

  const enforcedCtx = fakeCtx({ sandboxPolicy });
  let enforcedEvaluations = 0;
  wire(
    enforcedCtx,
    settings({ gates: { [POLICY_RULES.RUN_CODE]: 'enforce' } }),
    depsFor(async () => {
      enforcedEvaluations += 1;
      return envelope([]);
    }, enforcedCtx),
  );
  const [denied] = await enforcedCtx.emit(
    'tools/pre-execute',
    execFor('run_code', { code: 'return 1' }),
    nextAllow,
  );
  assert.equal(denied.kind, 'deny', 'enforce mode renders deny');
  assert.match(denied.reason, /PTC transport can execute commands/);
  assert.doesNotMatch(
    enforcedCtx.warnings.join('\n'),
    /PACT would have denied/,
    'an enforced refusal returns before the shadow log',
  );
  assert.equal(enforcedEvaluations, 0, 'the refused transport never reaches the hook round');
});

test('W-APR-1: block-control rows render a block only when enforced', async () => {
  const blockRows = rows.filter((row) => row.control === 'block');
  assert.equal(blockRows.length, 2, 'stop_background_gate and validate_handoff');
  for (const row of blockRows) {
    const reason = 'fixture block for ' + row.gate;
    const directives = [{ kind: 'block', reason: 'fixture block for ' + row.gate, gate: row.gate }];

    const shadowCtx = fakeCtx();
    wire(shadowCtx, settings(), depsFor(async () => envelope(directives), shadowCtx));
    const [shadowed] = await shadowCtx.emit(
      'tools/post-execute',
      execFor('bash', { command: 'ls' }),
      { isError: false },
      nextAllow,
    );
    assert.deepEqual(
      shadowed,
      { kind: 'allow-from-next' },
      row.gate + ': a shadow gate must not block the tool result',
    );
    assert.ok(
      shadowCtx.warnings.some((line) => line.includes(row.gate)),
      row.gate + ': the shadowed block is logged with its gate',
    );

    const forcedCtx = fakeCtx();
    wire(
      forcedCtx,
      settings({ gates: { [row.gate]: 'enforce' } }),
      depsFor(async () => envelope(directives), forcedCtx),
    );
    const [blocked] = await forcedCtx.emit(
      'tools/post-execute',
      execFor('bash', { command: 'ls' }),
      { isError: false },
      nextAllow,
    );
    assert.equal(blocked.kind, 'block', row.gate + ': enforced rows render a block');
    assert.equal(blocked.feedback[0].text, 'fixture block for ' + row.gate);
  }
});

test('W-APR-1: task_claim_gate is a no-deny row and renders nothing by itself', () => {
  const row = rows.find((entry) => entry.gate === 'task_claim_gate');
  assert.equal(row?.control, 'none', 'the matrix declares no control for task_claim_gate');
  const additive = [
    { kind: 'inject', text: 'claim the task', gate: 'task_claim_gate' },
    { kind: 'notify', level: 'info', text: 'task claim guidance', gate: 'task_claim_gate' },
  ];
  const outcome = decidePre(visibleDirectives(additive, defaults), defaults);
  assert.equal(outcome.decision, null, 'additive directives never produce a pre decision');
  assert.equal(outcome.shadowed, null);
});

test('W-APR-2: the decoded gate-less ask round-trips as ask and is never downgraded', async () => {
  // The decoded ask carries NO gate: python/src/pact_harness/runtime/decode.py
  // builds Directive.ask(reason) and contract/directives.py's ask() has no gate
  // parameter. decisions.js therefore resolves it against the GLOBAL mode, and
  // a per-gate entry cannot target it. (An earlier fixture tagged the ask with
  // gate:'bootstrap_gate' and asserted a per-gate drop -- a shape the decoder
  // never emits, so it passed while the real path still asked.)
  const reason = 'degraded mode: outbound tool needs approval';
  const directives = [{ kind: 'ask', reason }];
  assert.equal(directiveGate(directives[0]), undefined, 'a decoded ask is gate-less');

  // The default (global shadow) configuration keeps the ask...
  assert.deepEqual(decidePre(visibleDirectives(directives, defaults), defaults).decision, {
    kind: 'ask',
    reason,
  });
  // ...and the real pre-execute sink renders DSH's ask surface.
  const ctx = fakeCtx();
  wire(ctx, settings(), depsFor(async () => envelope(directives), ctx));
  const [askDecision] = await ctx.emit(
    'tools/pre-execute',
    execFor('web_fetch', { url: 'https://example.invalid' }),
    nextAllow,
  );
  assert.deepEqual(askDecision, { kind: 'ask', reason }, 'the sink returns DSH ask');

  // Per-gate entries cannot control a gate-less ask: neither off nor enforce
  // changes the rendered decision -- only the GLOBAL mode governs it.
  for (const perGateMode of ['off', 'enforce']) {
    const perGate = settings({ gates: { bootstrap_gate: perGateMode } });
    assert.deepEqual(
      decidePre(visibleDirectives(directives, perGate), perGate).decision,
      { kind: 'ask', reason },
      'a per-gate ' + perGateMode + ' entry does not target the decoded ask',
    );
  }

  // The GLOBAL off mode is the only switch that drops it (no ask, no denial)...
  const globalOff = settings({ mode: 'off' });
  const offOutcome = decidePre(visibleDirectives(directives, globalOff), globalOff);
  assert.equal(offOutcome.decision, null);
  assert.equal(offOutcome.shadowed, null);
  // ...and at the sink level the GLOBAL off mode disables the bridge entirely:
  // wire() returns before registering any listener, so no bridge decision is
  // produced and the host's own pipeline continues (not an allow-from-next
  // render -- there is no listener at all).
  const offCtx = fakeCtx();
  wire(offCtx, settings({ mode: 'off' }), depsFor(async () => envelope(directives), offCtx));
  assert.equal(
    offCtx.listenersFor('tools/pre-execute').length,
    0,
    'global off wires no pre-execute listener',
  );
  const offResults = await offCtx.emit(
    'tools/pre-execute',
    execFor('web_fetch', { url: 'https://example.invalid' }),
    nextAllow,
  );
  assert.deepEqual(offResults, [], 'global off produces no bridge decision');
});

test('W-APR-2: a shadowed deny does not swallow a later ask (never downgraded to allow)', () => {
  const directives = [
    { kind: 'deny', reason: 'would deny', rule: 'bootstrap_gate' },
    // The decoded ask is gate-less; the deny keeps its real hook attribution.
    { kind: 'ask', reason: 'approval needed' },
  ];
  const { decision, shadowed } = decidePre(visibleDirectives(directives, defaults), defaults);
  assert.deepEqual(
    decision,
    { kind: 'ask', reason: 'approval needed' },
    'a shadowed deny must not downgrade the ask to allow',
  );
  assert.match(String(shadowed), /would have denied/, 'the would-deny is still surfaced');

  // An ENFORCED deny is authoritative and outranks the ask.
  const enforced = settings({ gates: { merge_guard_pre: 'enforce' } });
  const enforcedDirectives = [
    { kind: 'deny', reason: 'hard deny', rule: 'merge_guard_pre' },
    { kind: 'ask', reason: 'approval needed' },
  ];
  assert.deepEqual(
    decidePre(visibleDirectives(enforcedDirectives, enforced), enforced).decision,
    { kind: 'deny', reason: 'hard deny' },
  );
});
