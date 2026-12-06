/**
 * p6-lane-harness -- the DISCLOSED scripted user for the P6 host lane.
 *
 * Location: tools/p6_lane_harness/index.js, mounted as a bundle by
 * tools/p6-host-lane.sh (leg g16) through `dsh plugin --profile <name> add`.
 *
 * REAL vs SCRIPTED (design docs/architecture/p6-design.md section 3, lane
 * design section 2): the host plan-mode plugin, its admission rule, the
 * user-questions/request waterfall, the durability of plan/mode and the tool
 * events are REAL. This plugin only plays the person who would be sitting at
 * the GUI. It does two disclosed things and records both to $P6_LANE_LOG:
 *
 *   1. Enters plan mode at agent/created with the public planMode.set. That is
 *      the only reliable point: entering at agent/pre-step is one step too
 *      late, because admission reads the LOGGED plan state while exposure uses
 *      the pending selection, and the first exit_plan_mode call then fails with
 *      "exit_plan_mode is only available in plan mode" (lane design section 7,
 *      probe P2). The pre-step fallback below is kept only so a run that
 *      enters late is RECORDED as such instead of silently diverging.
 *
 *   2. Answers the native plan-review ask: on user-questions/request with a
 *      question carrying intent.kind === 'plan-review' it returns the approve
 *      label, exactly as the GUI user clicking Approve would. Without an
 *      answerer the headless host fails the tool with UserQuestionError
 *      NO_PROVIDER (probe P1), so the ask is real but unanswerable.
 *
 * The record entries are the lane's evidence:
 *   {kind:'plan-enter', where, outcome, active}
 *   {kind:'user-questions-request', questions:[{id,intent,options}], answered}
 *   {kind:'plan-review-answer', callId, approved}
 *   {kind:'scripted-error', where, error}
 *
 * Nothing here asserts. tools/p6-host-lane.sh reads this log and the session
 * log; a missing entry becomes a named NOT RUN/FAIL, never a pass.
 */

import { appendFileSync } from 'node:fs';

export const name = 'p6-lane-harness';

/**
 * The harness needs the public plan-mode service. Declaring it (rather than
 * reading `ctx.get('planMode')` opportunistically at apply) defers apply until
 * the service is actually provided by @deepseek-ai/dsh-plan-mode. The probe's
 * first build read it opportunistically and found it absent because the
 * plan-mode plugin's own apply had not yet run; declaring the dependency
 * removes that race (and the old record is gone, not merely unreachable).
 */
export const inject = ['planMode'];

/** Append one JSON line to the lane log named by $P6_LANE_LOG (best effort). */
function record(entry) {
  const path = process.env.P6_LANE_LOG || '';
  if (!path) return;
  try {
    appendFileSync(path, JSON.stringify({ ...entry, at: new Date().toISOString() }) + '\n');
  } catch {
    // The lane treats a missing log entry as evidence failure; never throw here.
  }
}

function planModeOf(ctx) {
  const service = typeof ctx.get === 'function' ? ctx.get('planMode') : undefined;
  if (!service || typeof service.set !== 'function') return null;
  return service;
}

function isActive(service, agent) {
  try {
    const state = service.get?.(agent);
    return state?.active === true;
  } catch {
    return false;
  }
}

function enterPlanMode(service, agent, where) {
  if (!service || !agent) {
    record({ kind: 'plan-enter', where, outcome: 'unavailable', active: false });
    return 'unavailable';
  }
  try {
    const outcome = service.set(agent, true);
    record({ kind: 'plan-enter', where, outcome, active: isActive(service, agent) });
    return outcome;
  } catch (error) {
    record({ kind: 'plan-enter-error', where, error: String(error?.message ?? error) });
    return 'error';
  }
}

/** The plan-review question in a request, or undefined when this is another ask. */
function findPlanReview(request) {
  const questions = Array.isArray(request?.questions) ? request.questions : [];
  return questions.find((question) => question?.intent?.kind === 'plan-review');
}

export function apply(ctx) {
  // The `inject` declaration above means apply runs only after planMode is
  // provided, so a service-missing record here would be unreachable. A
  // composition without the plugin never reaches apply; the lane then sees no
  // log entries and reports its named NOT RUN checks.
  const service = planModeOf(ctx);

  ctx.on('agent/created', (payload) => {
    enterPlanMode(service, payload?.agent, 'agent/created');
  });

  // Fallback only: reaching admission through this path is the documented
  // timing hazard (probe P2). It is recorded with where='agent/pre-step' so the
  // lane can tell a late entry apart from the reliable one.
  ctx.on('agent/pre-step', (payload, next) => {
    try {
      if (service && !isActive(service, payload?.agent)) {
        enterPlanMode(service, payload?.agent, 'agent/pre-step');
      }
    } catch (error) {
      record({ kind: 'scripted-error', where: 'agent/pre-step', error: String(error?.message ?? error) });
    }
    return next();
  });

  ctx.on('user-questions/request', async (request, next) => {
    const questions = Array.isArray(request?.questions) ? request.questions : [];
    const review = findPlanReview(request);
    record({
      kind: 'user-questions-request',
      questions: questions.map((question) => ({
        id: question?.id,
        intent: question?.intent ?? null,
        options: (question?.options ?? []).map((option) => option?.label),
        detailHead: String(question?.detail ?? '').slice(0, 40),
      })),
      answered: Boolean(review),
    });
    if (!review) return next();
    const approved = review.intent.approve;
    record({ kind: 'plan-review-answer', callId: review.intent.callId ?? null, approved });
    return {
      answers: questions.map((question) => ({ id: question.id, selected: [approved] })),
    };
  });
}
