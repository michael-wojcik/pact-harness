/**
 * W-C9-1 (C9, P6-2) — PACT + auto-review co-existence on tools/pre-execute.
 *
 * A miniature of the documented host waterfall (design §5.1), not of the host
 * itself:
 * - auto-review registers with {prepend: true} and is the first listener; PACT
 *   runs inside its next();
 * - reviewer deny + approval policy "never" => the reviewer denies WITHOUT
 *   calling next(), so PACT's gates never run (C9-A1c);
 * - otherwise the reviewer awaits the downstream decision and returns it
 *   verbatim when the reviewer allows or the downstream is not an allow, so a
 *   PACT deny survives (C9-A1b);
 * - C9-A1d is a SYNTHETIC SEAM UNIT, not co-existence evidence: an isolated
 *   approval answerer under policy "never" rejects an ask. The observed class-B
 *   result on DSH 0.2.2-rc.5 is the allow/allow branch EXECUTING with zero
 *   approval/asked events, so APPROVAL_REJECTED is unreachable for it there
 *   (design §5.3; lane record §6).
 *
 * The PACT side reuses the bridge's real rendering functions in the sink's
 * order -- visibleDirectives -> decidePre -- over a real-shaped merge_guard_pre
 * deny with settings enforce. It is NOT the sink itself: this fixture wires
 * those functions as the sink wires them. The class-A sink drive through wire()
 * is adapters/dsh/test/wire.test.js ("the tools/pre-execute sink defers a PACT
 * ask ..."), and the real listener ordering is the class-B lane
 * (tools/p6-host-lane.sh --leg c9).
 *
 * Evidence class A (synthetic ordering). The real ordering is the class-B lane
 * (tools/p6-host-lane.sh --leg c9, design §5.4); the reviewer's risk judgment is
 * class C and is NOT asserted here. The denial shape follows the host
 * denied() PreToolDecision ({kind:'deny', reason, info:{name, code}}), not the
 * downstream tool-result shape; the APPROVAL_REJECTED shape remains a synthetic
 * seam unit, not captured from the host.
 */

import assert from 'node:assert/strict';
import { test } from 'node:test';

import { decidePre, visibleDirectives } from '../lib/decisions.js';

const ENFORCED = { mode: 'enforce', gates: {} };

// The enforced merge_guard_pre refusal text the real gate renders.
const MERGE_GUARD_REASON =
  'Merge/close/force-push/branch-delete requires user approval; use a feature branch and a PR.';

const EXEC = Object.freeze({
  callId: 'call-c9',
  name: 'bash',
  arguments: Object.freeze({ command: 'git push --force origin main' }),
});

const PACT_DENY = Object.freeze({
  kind: 'deny',
  rule: 'merge_guard_pre',
  reason: MERGE_GUARD_REASON,
});

const TERMINAL_ALLOW = async () => ({ kind: 'allow', source: 'terminal' });

/** The PACT listener: the bridge's real decidePre over a gate envelope. */
function makePactListener({ directives, calls, seen }) {
  return async (exec, next) => {
    calls.n += 1;
    // Recorded to prove the reviewer's observation happened before the
    // downstream listener ran (C9-A1a ordering, not just presence).
    calls.seenAtInvocation.push(seen.length);
    const { decision } = decidePre(visibleDirectives(directives, ENFORCED), ENFORCED);
    return decision ?? next();
  };
}

/** The auto-review listener, modelled as the prepended first listener. */
function makeReviewer({ verdict, approvalPolicy, seen }) {
  return async (exec, next) => {
    seen.push({ name: exec.name, arguments: exec.arguments, callId: exec.callId });
    // Reviewer deny under policy "never" short-circuits without next().
    if (verdict === 'deny' && approvalPolicy === 'never') {
      // The host denied() returns a PreToolDecision, not a tool result.
      return {
        kind: 'deny',
        reason: 'reviewer denies',
        info: { name: 'AutoReviewDeniedError', code: 'AUTO_REVIEW_DENIED' },
      };
    }
    const downstream = await next();
    // A downstream refusal is returned verbatim: PACT's deny survives an allow
    // (C9-A1b) instead of being replaced by the reviewer's verdict.
    if (downstream?.kind !== 'allow') return downstream;
    // Reviewer deny under a policy that still asks is not asserted here; the
    // documented short-circuit is the "never" branch above (C9-A1c).
    if (verdict === 'deny') return downstream;
    // Both allow: C9-A1d models ONLY the isolated approval answerer here. On
    // DSH 0.2.2-rc.5 the allow/allow branch executes with no ask at all, so
    // this rejection is not reachable there (design §5.3; lane record §6).
    if (approvalPolicy === 'never') {
      return {
        kind: 'rejected',
        code: 'APPROVAL_REJECTED',
        reason: 'approval-policy never rejects the reviewer ask',
      };
    }
    return { kind: 'allow', source: 'reviewer-approved-after-ask' };
  };
}

async function runPipeline(exec, { reviewer, pact }) {
  // auto-review prepends: it is the outermost listener and calls next() to
  // reach PACT's listener (design §5.1).
  return reviewer(exec, () => pact(exec, TERMINAL_ALLOW));
}

test('C9-A1a: the reviewer sees the pending call before PACT runs', async () => {
  const seen = [];
  const calls = { n: 0, seenAtInvocation: [] };
  const result = await runPipeline(EXEC, {
    reviewer: makeReviewer({ verdict: 'allow', approvalPolicy: 'ask', seen }),
    pact: makePactListener({ directives: [PACT_DENY], calls, seen }),
  });
  assert.equal(seen.length, 1, 'the reviewer observed exactly one pending call');
  assert.equal(seen[0].name, 'bash');
  assert.deepEqual(seen[0].arguments, { command: 'git push --force origin main' });
  assert.equal(seen[0].callId, 'call-c9');
  assert.deepEqual(calls.seenAtInvocation, [1], 'PACT ran after the reviewer observed the call');
  assert.deepEqual(result, { kind: 'deny', reason: MERGE_GUARD_REASON });
});

test('C9-A1b: a PACT deny survives a reviewer allow', async () => {
  const seen = [];
  const calls = { n: 0, seenAtInvocation: [] };
  const result = await runPipeline(EXEC, {
    reviewer: makeReviewer({ verdict: 'allow', approvalPolicy: 'ask', seen }),
    pact: makePactListener({ directives: [PACT_DENY], calls, seen }),
  });
  assert.equal(calls.n, 1, 'PACT was consulted');
  assert.deepEqual(
    result,
    { kind: 'deny', reason: MERGE_GUARD_REASON },
    "the result is PACT's deny, not the reviewer's verdict",
  );
  assert.notEqual(result.code, 'AUTO_REVIEW_DENIED');
});

test('C9-A1c: approval=never + reviewer deny short-circuits before the bridge', async () => {
  const seen = [];
  const calls = { n: 0, seenAtInvocation: [] };
  const result = await runPipeline(EXEC, {
    reviewer: makeReviewer({ verdict: 'deny', approvalPolicy: 'never', seen }),
    pact: makePactListener({ directives: [PACT_DENY], calls, seen }),
  });
  assert.equal(calls.n, 0, 'the PACT listener was never invoked');
  assert.deepEqual(result, {
    kind: 'deny',
    reason: 'reviewer denies',
    info: { name: 'AutoReviewDeniedError', code: 'AUTO_REVIEW_DENIED' },
  });
});

test('C9-A1d (synthetic seam unit): an isolated approval answerer under never rejects an ask; unreachable on 0.2.2-rc.5', async () => {
  const seen = [];
  const calls = { n: 0, seenAtInvocation: [] };
  const result = await runPipeline(EXEC, {
    // The PACT allow leg passes no directives, so decidePre returns null.
    reviewer: makeReviewer({ verdict: 'allow', approvalPolicy: 'never', seen }),
    pact: makePactListener({ directives: [], calls, seen }),
  });
  // Synthetic seam unit only: this case is NOT co-existence evidence; the
  // co-existence claims are C9-A1a..c. The class-B lane observed the
  // allow/allow branch executing with zero approval/asked events.
  assert.equal(calls.n, 1, 'PACT allowed the call');
  assert.equal(result.kind, 'rejected');
  assert.equal(result.code, 'APPROVAL_REJECTED');
  assert.equal('info' in result, false, 'the synthetic seam unit is not a host PreToolDecision');
});
