/**
 * W-APR-3 (G-16, P6-1) — native-ask defer vs ask-render, and deny precedence.
 *
 * The seven cases are docs/architecture/p6-design.md §4.4. The fixture calls
 * the same three functions in the sink's order (visibleDirectives -> decidePre
 * -> deferNativeAsk); it is NOT the sink itself. The real tools/pre-execute
 * sink case is adapters/dsh/test/wire.test.js. The fixture synthesises
 * envelopes (the Python fold's output) rather than host calls, so it is
 * evidence class A: it proves the bridge's rendering decision.
 *
 * RED-before-GREEN controls (documented here; TEST/QA executes them):
 * - return {decision: null} for every ask (drop the tool check) => case 2
 *   fails, the web_fetch ask disappears;
 * - make deferNativeAsk fire on denies => case 3 fails, the enforced deny is
 *   downgraded to a defer;
 * - remove exit_plan_mode from NATIVE_ASK_TOOLS => case 1 fails AND the
 *   catalog binding test (tool_catalog.test.js) fails.
 *
 * Honest limit: the host's own plan review is not exercised here and the GUI
 * rendering is class C (lane design §5); case 4 is synthetic because the fold
 * drops an ask when a refusal is present today.
 */

import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  decidePre,
  deferNativeAsk,
  NATIVE_ASK_TOOLS,
  visibleDirectives,
} from '../lib/decisions.js';

const ENFORCED = { mode: 'enforce', gates: {} };
const SHADOW = { mode: 'shadow', gates: {} };

// The envelope is the decoded directive list the harness returns.
const envelope = (directives) => ({ directives });

const ask = { kind: 'ask', reason: 'approval needed' };
const deny = (rule) => ({ kind: 'deny', reason: 'hard deny', rule });

/** Run one row of the precedence table through the real sink pipeline. */
function run(directives, settings, native) {
  const decision = decidePre(visibleDirectives(envelope(directives).directives, settings), settings);
  const deferred = deferNativeAsk(decision.decision, native);
  return { ...decision, deferred };
}

test('G-16 case 1: an ask on a native-ask tool defers to the host ask', () => {
  const outcome = run([ask], ENFORCED, 'exit_plan_mode');
  assert.deepEqual(outcome.decision, { kind: 'ask', reason: 'approval needed' });
  assert.deepEqual(outcome.deferred, {
    decision: null,
    shadowed: null,
    deferred: { tool: 'exit_plan_mode', reason: 'native-ask' },
  });
  // The final sink outcome is "no pre-execute decision", so the tool body runs
  // and renders the host's own plan review.
  assert.equal(outcome.deferred.decision, null);
  assert.equal(NATIVE_ASK_TOOLS.includes('exit_plan_mode'), true);
  assert.equal(Object.isFrozen(NATIVE_ASK_TOOLS), true);
});

test('G-16 case 2: the same ask on an ordinary tool still renders', () => {
  const outcome = run([ask], ENFORCED, 'web_fetch');
  assert.equal(outcome.deferred, null, 'the defer keys on the tool, not on every ask');
  assert.deepEqual(outcome.decision, { kind: 'ask', reason: 'approval needed' });
});

test('G-16 case 3: an enforced deny on a native-ask tool stays a deny', () => {
  const outcome = run([deny('merge_guard_pre')], ENFORCED, 'exit_plan_mode');
  assert.deepEqual(outcome.decision, { kind: 'deny', reason: 'hard deny' });
  assert.equal(outcome.deferred, null, 'a deny is never an ask and never becomes a defer');
});

test('G-16 case 4: an enforced deny outranks a co-present ask (synthetic)', () => {
  // Not host-reachable today: the Python fold drops an ask when a refusal is
  // present (decisions.js:225-230, the NB-2 guard). The fixture keeps the
  // promise anyway.
  const outcome = run([deny('merge_guard_pre'), ask], ENFORCED, 'exit_plan_mode');
  assert.deepEqual(outcome.decision, { kind: 'deny', reason: 'hard deny' });
  assert.equal(outcome.deferred, null, 'the deny is not seen by the defer');
});

test('G-16 case 5: an ask whose gate is off is dropped before the defer', () => {
  const gateAttributedAsk = { kind: 'ask', reason: 'approval needed', gate: 'bootstrap_gate' };
  const outcome = run(
    [gateAttributedAsk],
    { mode: 'shadow', gates: { bootstrap_gate: 'off' } },
    'exit_plan_mode',
  );
  assert.equal(outcome.decision, null, 'visibleDirectives drops the off gate');
  assert.equal(outcome.deferred, null, 'no defer marker without an ask decision');
});

test('G-16 case 6: a shadowed deny keeps the allow-plus-shadow path', () => {
  const outcome = run([deny('merge_guard_pre')], SHADOW, 'exit_plan_mode');
  assert.equal(outcome.decision, null);
  assert.match(String(outcome.shadowed), /PACT would have denied/);
  assert.equal(outcome.deferred, null);
});

test('G-16 case 7: no directives means no decision and no defer', () => {
  const outcome = run([], ENFORCED, 'exit_plan_mode');
  assert.equal(outcome.decision, null);
  assert.equal(outcome.shadowed, null);
  assert.equal(outcome.deferred, null);
});
