import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';

import { normalizeConfig, wire } from '../index.js';
import * as decisions from '../lib/decisions.js';
import { HarnessWorker } from '../lib/worker.js';

const RAW_SID = 'session-stop-test-0001';
const SID = 'stop-test-0001';
const PROJECT = path.resolve(import.meta.dirname, '..', '..', '..');
const PY_SRC = path.join(PROJECT, 'python', 'src');
const PLUGIN = path.join(PROJECT, 'vendor', 'pact-plugin', 'pact-plugin');

function fakeCtx(services = {}) {
  const listeners = new Map();
  const warnings = [];
  return {
    warnings, listeners, services,
    logger: { info() {}, warn(m) { warnings.push(String(m)); }, error() {} },
    get(name) { return services[name]; },
    on(event, listener) {
      if (!listeners.has(event)) listeners.set(event, []);
      listeners.get(event).push(listener);
      return () => {};
    },
    async emit(event, ...args) {
      const out = [];
      for (const l of (listeners.get(event) ?? [])) out.push(await l(...args));
      return out;
    },
  };
}

function envelope(directives, extra = {}) {
  return { v: 1, directives, meta: { hook: 'test', event: 'turn.stop', adapter: 'dsh' }, ...extra };
}
const block = (reason = 'Background work is still running') =>
  envelope([{ kind: 'block', reason, gate: 'stop_background_gate' }]);
const empty = () => envelope([]);

// AF_UNIX socket paths are length-bounded; macOS os.tmpdir() is a long
// per-user /var/folders path, so keep fixture state roots and worker sockets
// under a short OS temp root.
function shortTempDir(prefix) {
  const candidates = process.platform === 'darwin' ? ['/private/tmp', '/tmp'] : ['/tmp', '/private/tmp'];
  for (const base of candidates) {
    try {
      fs.accessSync(base, fs.constants.W_OK | fs.constants.X_OK);
      if (fs.statSync(base).isDirectory()) return fs.mkdtempSync(path.join(base, prefix));
    } catch { /* try next short root */ }
  }
  return fs.mkdtempSync(path.join(os.tmpdir(), prefix));
}

function makeHarness(t, opts = {}) {
  const root = shortTempDir('pact-turn-stopping-');
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const cwd = opts.cwd ?? root;
  const services = opts.services ?? {};
  const ctx = fakeCtx(services);
  const seen = [];
  const steered = [];
  const listCalls = [];
  const warnings = [];
  const logger = { warn(m) { warnings.push(String(m)); }, info() {}, error() {} };
  const agent = opts.agent ?? {
    session: { id: RAW_SID, header: { cwd } },
    name: 'lead',
    steer: opts.steer ?? (async (message) => { steered.push(message); }),
  };
  const config = normalizeConfig({ mode: 'enforce', stateRoot: root, ...(opts.config ?? {}) });
  const deps = {
    logger,
    makeMessage: (text) => ({ role: 'user', content: [{ type: 'text', text }], fixture: true }),
    evaluate: async (event) => {
      seen.push(event);
      return typeof opts.envelope === 'function' ? opts.envelope(event, seen.length - 1) : (opts.envelope ?? empty());
    },
  };
  wire(ctx, config, deps);
  return {
    root, ctx, agent, seen, steered, listCalls, warnings, deps, settings: config,
    async stop(payload = {}) {
      return ctx.emit('agent/turn-stopping', { agent, turn: 11, ...payload });
    },
    async preStep() {
      return ctx.emit('agent/pre-step', { agent, turn: 12, step: 1, messages: [] }, async () => ({ kind: 'from-next' }));
    },
  };
}

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

async function waitUntil(predicate, label) {
  for (let attempt = 0; attempt < 100; attempt += 1) {
    if (predicate()) return;
    await new Promise((resolve) => setImmediate(resolve));
  }
  assert.fail('timed out waiting for ' + label);
}

test('safe_service_cordis_proxy_get_only', async (t) => {
  const calls = [];
  const jobs = {
    async list(sessionId) {
      calls.push(sessionId);
      return [{ id: 'job-1', kind: 'bash', label: 'long build', owner: RAW_SID, status: 'running', output: 'MUST NOT BE READ' }];
    },
  };
  const h = makeHarness(t, { services: { jobs } });
  // A raw ctx.jobs property read on a Cordis-style context would throw or be
  // illegal; the adapter must reach the service only through ctx.get().
  Object.defineProperty(h.ctx, 'jobs', { get() { throw new Error('raw ctx.jobs read'); } });
  await h.stop();
  assert.deepEqual(calls, [RAW_SID]);
  assert.equal(h.seen.length, 1);
  assert.deepEqual(h.seen[0].payload.background_tasks, [
    { id: 'job-1', type: 'shell', status: 'running', command: 'long build' },
  ]);
  assert.equal(h.warnings.some((w) => w.includes('JOBS_SERVICE_UNAVAILABLE')), false);
});

test('plain_ctx_fallback_and_throwing_get_are_diagnosed', async (t) => {
  // No get(): the plain-object fallback reads own 'jobs' inside the guarded accessor.
  const h = makeHarness(t);
  delete h.ctx.get;
  h.ctx.jobs = { list: async () => [{ id: 'p', kind: 'pty-send', label: 'x', owner: RAW_SID, status: 'running' }] };
  await h.stop();
  assert.equal(h.seen[0].payload.background_tasks[0].id, 'p');
  assert.equal(h.seen[0].payload.background_tasks[0].type, 'shell', 'installed terminal pty-send maps to hook shell');
  // A throwing get is a diagnosed absence, never an invented empty list.
  const h2 = makeHarness(t);
  let getCalls = 0;
  h2.ctx.get = (name) => { if (name === 'jobs') getCalls += 1; throw new Error('cordis exploded'); };
  await h2.stop();
  assert.equal(getCalls, 1);
  assert.equal('background_tasks' in h2.seen[0].payload, false);
  assert.ok(h2.warnings.some((w) => w.includes('JOBS_SERVICE_UNAVAILABLE') && w.includes('jobs-service-threw: cordis exploded')));
});

test('absent_service_operator_logging_not_fake_pass', async (t) => {
  const cases = [
    ['absent', {}, 'jobs-service-unavailable'],
    ['wrong-shape', { jobs: {} }, 'jobs-service-unavailable'],
    ['non-object', { jobs: 'nope' }, 'jobs-service-unavailable'],
  ];
  for (const [label, services, reason] of cases) {
    const h = makeHarness(t, { services, envelope: block() });
    await h.stop();
    const event = h.seen[0];
    assert.equal('background_tasks' in event.payload, false, label);
    assert.equal(event.payload.stop_hook_active, false, label);
    const warning = h.warnings.find((w) => w.startsWith('pact-dsh: JOBS_SERVICE_UNAVAILABLE '));
    assert.ok(warning, label + ' must warn; got ' + JSON.stringify(h.warnings));
    const detail = JSON.parse(warning.slice('pact-dsh: JOBS_SERVICE_UNAVAILABLE '.length));
    assert.equal(detail.code, 'JOBS_SERVICE_UNAVAILABLE');
    assert.equal(detail.boundary, 'agent/turn-stopping');
    assert.equal(detail.reason, reason);
    // Absence never becomes a fake, healthy empty result.
    assert.equal(h.warnings.some((w) => w.includes('CRON_COVERAGE_UNSUPPORTED')), false);
  }
});

test('list_rejection_throw_nonarray_and_timeout_are_diagnosed', async (t) => {
  const cases = [
    ['reject', () => Promise.reject(new Error('list rejected')), 'jobs-list-threw: list rejected'],
    ['throw', () => { throw new Error('list sync throw'); }, 'jobs-list-threw: list sync throw'],
    ['nonarray', async () => ({ 0: 'fake' }), 'jobs-list-invalid-shape'],
    ['hang', () => new Promise(() => {}), 'jobs-list-timeout'],
  ];
  for (const [label, list, expected] of cases) {
    const h = makeHarness(t, { services: { jobs: { list } } });
    const started = Date.now();
    await h.stop();
    if (label === 'hang') assert.ok(Date.now() - started < 4000, 'jobs list wait is bounded');
    assert.equal('background_tasks' in h.seen[0].payload, false, label);
    assert.ok(h.warnings.some((w) => w.includes('JOBS_SERVICE_UNAVAILABLE') && w.includes(expected)), label + ': ' + h.warnings.join(' | '));
    // The hook is still asked, with the failure visible and no fake task data.
    assert.equal(h.seen.length, 1, label);
  }
});

test('running_stopping_mapped_unknown_active_terminal_excluded_and_scoped', async (t) => {
  const rawJobs = [
    // Installed DSH rc.4 job producers: tool-bash emits 'bash', tool-pwsh emits
    // 'pwsh', tool-terminal emits 'pty-send', and tool-workflow emits 'workflow'.
    { id: 'run', kind: 'bash', label: 'run build\nwith controls\u0007', owner: RAW_SID, status: 'running', output: 'SECRET OUTPUT' },
    { id: 'pwsh', kind: 'pwsh', label: 'pwsh build with controls\u0007', owner: RAW_SID, status: 'running', output: { total: 0, earliest: 0 } },
    { id: 'stop', kind: 'pty-send', label: 'stopping', owner: RAW_SID, status: 'stopping' },
    { id: 'weird', kind: 'workflow', label: 'odd', owner: RAW_SID, status: 'mystery-state' },
    { id: 'blank', kind: 'bash', label: 'blank', owner: RAW_SID, status: '' },
    { id: 'done', kind: 'bash', label: 'done', owner: RAW_SID, status: 'completed' },
    { id: 'killed', kind: 'pty-send', label: 'killed', owner: RAW_SID, status: 'killed' },
    { id: 'failed', kind: 'bash', label: 'failed', owner: RAW_SID, status: 'failed' },
    { id: 'foreign', kind: 'bash', label: 'foreign', owner: 'session-other', status: 'running' },
    // Genuine upstream canonical vocabulary (hook-frame fixture): unchanged.
    { id: 'upstream-shell', kind: 'shell', label: 'upstream shell', owner: RAW_SID, status: 'running' },
    { id: 'upstream-subagent', kind: 'subagent', label: 'upstream subagent', owner: RAW_SID, status: 'running' },
    { id: 'upstream-monitor', kind: 'monitor', label: 'upstream monitor', owner: RAW_SID, status: 'running' },
    { id: 'upstream-mcp', kind: 'MCP task', label: 'upstream mcp', owner: RAW_SID, status: 'running' },
    // Unknown/custom kind is reported raw and stays uncounted by pinned hooks.
    { id: 'unknown-kind', kind: 'custom-job', label: 'custom', owner: RAW_SID, status: 'running' },
    { id: 'long', kind: 'bash', label: 'x'.repeat(800), owner: RAW_SID, status: 'running' },
    null, 'not-a-job', ['array'],
  ];
  const rawSnapshot = structuredClone(rawJobs);
  const jobs = {
    async list(sessionId) {
      assert.equal(sessionId, RAW_SID);
      return rawJobs;
    },
  };
  const h = makeHarness(t, { services: { jobs }, envelope: empty() });
  await h.stop();
  const payload = h.seen[0].payload;
  assert.equal(h.seen[0].kind, 'turn.stop');
  assert.equal(payload.stop_hook_active, false);
  assert.deepEqual(payload.background_tasks.map((j) => [j.id, j.status, j.type]), [
    ['run', 'running', 'shell'],
    ['pwsh', 'running', 'shell'],
    ['stop', 'running', 'shell'],
    ['weird', 'mystery-state', 'workflow'],
    ['blank', 'unknown', 'shell'],
    ['upstream-shell', 'running', 'shell'],
    ['upstream-subagent', 'running', 'subagent'],
    ['upstream-monitor', 'running', 'monitor'],
    ['upstream-mcp', 'running', 'MCP task'],
    ['unknown-kind', 'running', 'custom-job'],
    ['long', 'running', 'shell'],
  ]);
  assert.deepEqual(Object.keys(payload.background_tasks[0]).sort(), ['command', 'id', 'status', 'type']);
  assert.equal(payload.background_tasks[0].command, 'run build with controls');
  assert.equal(payload.background_tasks[1].command, 'pwsh build with controls');
  assert.equal(JSON.stringify(payload).includes('SECRET OUTPUT'), false);
  assert.equal(payload.background_tasks.at(-1).command.length, 512);
  assert.ok(payload.background_tasks.at(-1).command.endsWith('…'));
  // No synthesized schedule data, and the cron coverage limit is visible once.
  assert.equal(Object.prototype.hasOwnProperty.call(payload, 'session_crons'), false);
  assert.equal(h.warnings.filter((w) => w.includes('CRON_COVERAGE_UNSUPPORTED')).length, 1);
  assert.ok(h.warnings.some((w) => w.includes('CRON_COVERAGE_UNSUPPORTED') && w.includes('"activeJobs":11')));
  // Mapping is hook-facing only: every raw host JobView (including pwsh and its
  // output object) is untouched.
  assert.deepEqual(rawJobs, rawSnapshot);
});

test('bounded_task_fields_never_split_an_astral_surrogate_at_the_ellipsis_boundary', async (t) => {
  const emoji = '\u{1F600}';
  const rawJobs = [
    { id: 'boundary-high', kind: 'bash', label: 'a'.repeat(510) + emoji + 'tail', owner: RAW_SID, status: 'running' },
    { id: 'boundary-pair', kind: 'bash', label: 'a'.repeat(509) + emoji + 'tail', owner: RAW_SID, status: 'running' },
    { id: 'all-astral', kind: 'bash', label: emoji.repeat(257), owner: RAW_SID, status: 'running' },
    { id: 'i'.repeat(510) + emoji + 'tail', kind: 'bash', label: 'long id', owner: RAW_SID, status: 'running' },
    { id: 'long-status', kind: 'bash', label: 'long status', owner: RAW_SID, status: 's'.repeat(510) + emoji + 'tail' },
  ];
  const h = makeHarness(t, { services: { jobs: { list: async () => rawJobs } }, envelope: empty() });
  await h.stop();
  const mapped = h.seen[0].payload.background_tasks;
  assert.equal(mapped.length, 5);
  assert.equal(mapped[0].command, 'a'.repeat(510) + '…');
  assert.equal(mapped[0].command.length, 511, 'dangling high surrogate is dropped, not replaced or counted as a character');
  assert.equal(mapped[1].command, 'a'.repeat(509) + emoji + '…');
  assert.equal(mapped[1].command.length, 512, 'a complete astral pair fits before the ellipsis');
  assert.equal(mapped[2].command, emoji.repeat(255) + '…');
  assert.equal(mapped[2].command.length, 511);
  assert.equal(mapped[3].id, 'i'.repeat(510) + '…');
  assert.equal(mapped[4].status, 's'.repeat(510) + '…');
  const loneSurrogate = (text) => {
    for (let i = 0; i < text.length; i += 1) {
      const code = text.charCodeAt(i);
      if (code >= 0xd800 && code <= 0xdbff) {
        const next = text.charCodeAt(i + 1);
        if (!(next >= 0xdc00 && next <= 0xdfff)) return true;
        i += 1;
      } else if (code >= 0xdc00 && code <= 0xdfff) {
        return true;
      }
    }
    return false;
  };
  for (const job of mapped) {
    for (const key of ['id', 'type', 'status', 'command']) {
      assert.equal(typeof job[key], 'string');
      assert.ok(job[key].length <= 512, key + ' preserves the 512-code-unit bound');
      assert.equal(loneSurrogate(job[key]), false, key + ' has no lone surrogate: ' + JSON.stringify(job[key].slice(-8)));
    }
  }
});

test('installed_stopping_maps_to_pinned_running_only_for_installed_kinds', async (t) => {
  const rawJobs = [
    { id: 'bash-stopping', kind: 'bash', label: 'bash stopping', owner: RAW_SID, status: 'stopping', output: 'SECRET' },
    { id: 'pwsh-stopping', kind: 'pwsh', label: 'pwsh stopping', owner: RAW_SID, status: 'stopping', output: { total: 0, earliest: 0 } },
    { id: 'pty-stopping', kind: 'pty-send', label: 'pty stopping', owner: RAW_SID, status: 'stopping' },
    { id: 'workflow-stopping', kind: 'workflow', label: 'workflow stopping', owner: RAW_SID, status: 'stopping' },
    // Only the one installed active transition is translated: queued/other
    // statuses remain verbatim and observable.
    { id: 'bash-queued', kind: 'bash', label: 'queued', owner: RAW_SID, status: 'queued' },
    { id: 'bash-mystery', kind: 'bash', label: 'mystery', owner: RAW_SID, status: 'mystery-state' },
    { id: 'bash-stopped', kind: 'bash', label: 'stopped', owner: RAW_SID, status: 'stopped' },
    { id: 'terminal-completed', kind: 'bash', label: 'done', owner: RAW_SID, status: 'completed' },
    { id: 'terminal-killed', kind: 'pty-send', label: 'killed', owner: RAW_SID, status: 'killed' },
    { id: 'terminal-failed', kind: 'workflow', label: 'failed', owner: RAW_SID, status: 'failed' },
    // Upstream canonical vocabulary and unknown kinds stay raw even with the
    // installed 'stopping' status; neither is fabricated into a countable kind.
    { id: 'upstream-shell-stopping', kind: 'shell', label: 'upstream shell', owner: RAW_SID, status: 'stopping' },
    { id: 'upstream-workflow-stopping', kind: 'workflow', label: 'upstream workflow', owner: RAW_SID, status: 'running' },
    { id: 'unknown-stopping', kind: 'custom-job', label: 'custom stopping', owner: RAW_SID, status: 'stopping' },
    { id: 'foreign-stopping', kind: 'bash', label: 'other owner', owner: 'session-other', status: 'stopping' },
  ];
  const rawSnapshot = structuredClone(rawJobs);
  const h = makeHarness(t, { services: { jobs: { list: async () => rawJobs } }, envelope: empty() });
  await h.stop({ turn: 5 });
  const payload = h.seen[0].payload;
  assert.deepEqual(payload.background_tasks.map((j) => [j.id, j.status, j.type]), [
    ['bash-stopping', 'running', 'shell'],
    ['pwsh-stopping', 'running', 'shell'],
    ['pty-stopping', 'running', 'shell'],
    ['workflow-stopping', 'running', 'workflow'],
    ['bash-queued', 'queued', 'shell'],
    ['bash-mystery', 'mystery-state', 'shell'],
    ['bash-stopped', 'stopped', 'shell'],
    ['upstream-shell-stopping', 'stopping', 'shell'],
    ['upstream-workflow-stopping', 'running', 'workflow'],
    ['unknown-stopping', 'stopping', 'custom-job'],
  ]);
  // Ten non-terminal owned entries were reported before the hook mapping; the
  // cron coverage warning counts those entries once and never reads output.
  assert.equal(h.warnings.filter((w) => w.includes('CRON_COVERAGE_UNSUPPORTED')).length, 1);
  assert.ok(h.warnings.some((w) => w.includes('CRON_COVERAGE_UNSUPPORTED') && w.includes('"activeJobs":10')));
  assert.equal(JSON.stringify(payload).includes('SECRET'), false);
  assert.deepEqual(rawJobs, rawSnapshot, 'raw installed JobViews including stopping are untouched');
});

test('host_session_crons_preserved_and_payload_not_mutated', async (t) => {
  const crons = [{ id: 'cron-1', schedule: '* * * * *' }];
  const jobs = { list: async () => [{ id: 'j', kind: 'bash', label: 'l', owner: RAW_SID, status: 'running' }] };
  const h = makeHarness(t, { services: { jobs }, envelope: empty() });
  const hostPayload = { agent: h.agent, turn: 3, session_crons: crons, signal: { aborted: false } };
  const before = { keys: Object.keys(hostPayload), crons: JSON.stringify(hostPayload.session_crons), agentKeys: Object.keys(h.agent) };
  await h.ctx.emit('agent/turn-stopping', hostPayload);
  assert.deepEqual(h.seen[0].payload.session_crons, crons);
  assert.equal(h.seen[0].payload.background_tasks.length, 1);
  assert.equal(h.seen[0].payload.background_tasks[0].type, 'shell');
  assert.equal(h.warnings.some((w) => w.includes('CRON_COVERAGE_UNSUPPORTED')), false);
  assert.deepEqual(Object.keys(hostPayload), before.keys);
  assert.equal('background_tasks' in hostPayload, false);
  assert.equal('stop_hook_active' in hostPayload, false);
  assert.equal(JSON.stringify(hostPayload.session_crons), before.crons);
  assert.deepEqual(Object.keys(h.agent), before.agentKeys);
});

test('enforced_steer_once_and_loop_guard', async (t) => {
  const jobs = { list: async () => [] };
  const reason = 'Background work is still running in this session and nothing is scheduled';
  const h = makeHarness(t, { services: { jobs }, envelope: block(reason) });
  await h.stop({ turn: 7 });
  assert.equal(h.steered.length, 1);
  assert.deepEqual(h.steered[0], { role: 'user', content: [{ type: 'text', text: reason }], fixture: true });
  assert.equal(h.seen[0].payload.stop_hook_active, false);
  assert.deepEqual(h.seen[0].payload.background_tasks, []);
  // Same turn again: stop_hook_active is true and the bounded guard prevents a second steer.
  await h.stop({ turn: 7 });
  assert.equal(h.seen[1].payload.stop_hook_active, true);
  assert.equal(h.steered.length, 1);
  assert.ok(h.warnings.some((w) => w.includes('TURN_STEER_LOOP_GUARD')));
  // A new turn resets the guard: the hook sees false and steer is allowed again.
  await h.stop({ turn: 8 });
  assert.equal(h.seen[2].payload.stop_hook_active, false);
  assert.equal(h.steered.length, 2);
});

test('session_disposal_drops_only_its_own_retained_turn_steer_guard', async (t) => {
  const jobs = { list: async () => [] };
  const h = makeHarness(t, {
    services: { jobs },
    envelope: (event) => (event.kind === 'turn.stop' ? block('continue the turn') : empty()),
  });
  // This live session's id starts with the disposed session's id, so a prefix
  // sweep would incorrectly remove its guard along with the disposed entry.
  const liveSteered = [];
  const liveAgent = {
    session: { id: RAW_SID + '-live', header: { cwd: h.root } },
    name: 'other',
    steer: async (message) => { liveSteered.push(message); },
  };
  await h.stop({ turn: 7 });
  await h.ctx.emit('agent/turn-stopping', { agent: liveAgent, turn: 7 });
  assert.equal(h.steered.length, 1);
  assert.equal(liveSteered.length, 1);
  assert.equal(h.seen[0].payload.stop_hook_active, false);
  assert.equal(h.seen[1].payload.stop_hook_active, false);
  // Both sessions are guarded within their live turn until disposal.
  await h.stop({ turn: 7 });
  await h.ctx.emit('agent/turn-stopping', { agent: liveAgent, turn: 7 });
  assert.equal(h.seen[2].payload.stop_hook_active, true);
  assert.equal(h.seen[3].payload.stop_hook_active, true);
  assert.equal(h.steered.length, 1);
  assert.equal(liveSteered.length, 1);
  await h.ctx.emit('session/disposed', { id: RAW_SID, header: { cwd: h.root } });
  assert.equal(h.seen.at(-1).kind, 'session.end');
  // The disposed session carries no retained guard: its next stop is fresh
  // even for the same old turn id, and an enforced block can steer again.
  await h.stop({ turn: 7 });
  assert.equal(h.seen.at(-1).payload.stop_hook_active, false);
  assert.equal(h.steered.length, 2);
  // The other live session still retains its own guard within that turn.
  await h.ctx.emit('agent/turn-stopping', { agent: liveAgent, turn: 7 });
  assert.equal(h.seen.at(-1).payload.stop_hook_active, true);
  assert.equal(liveSteered.length, 1);
});


test('disposal_during_inflight_jobs_lookup_cancels_stale_steer_and_fresh_same_id_is_independent', async (t) => {
  const jobsGate = deferred();
  let jobLookups = 0;
  const jobs = {
    list: async (sessionId) => {
      assert.equal(sessionId, RAW_SID);
      jobLookups += 1;
      return jobLookups === 1 ? jobsGate.promise : [];
    },
  };
  const h = makeHarness(t, {
    services: { jobs },
    envelope: (event) => (event.kind === 'turn.stop' ? block('continue after jobs disposal') : empty()),
  });
  const oldStop = h.stop({ turn: 5 });
  await waitUntil(() => jobLookups === 1, 'old jobs lookup');
  await h.ctx.emit('session/disposed', { id: RAW_SID, header: { cwd: h.root } });
  assert.equal(h.seen.at(-1).kind, 'session.end');
  jobsGate.resolve([]);
  await oldStop;
  assert.equal(jobLookups, 1, 'a disposed continuation must not proceed to another lookup');
  assert.equal(h.steered.length, 0, 'a disposed continuation must not steer after awaiting jobs');
  assert.equal(h.seen.filter((event) => event.kind === 'turn.stop').length, 0);
  // A fresh session reusing the same raw id and turn is independent: it sees
  // no stale stop_hook_active guard and may be steered for its own turn.
  await h.stop({ turn: 5 });
  assert.equal(h.seen.at(-1).payload.stop_hook_active, false);
  assert.equal(h.steered.length, 1);
  assert.equal(jobLookups, 2);
});

test('disposal_while_old_turn_stop_awaits_ask_prevents_stale_steer_and_guard_resurrection', async (t) => {
  const askGate = deferred();
  let oldAsked = false;
  const h = makeHarness(t, {
    services: { jobs: { list: async () => [] } },
    envelope: block('continue after ask disposal'),
  });
  h.deps.evaluate = async (event) => {
    h.seen.push(event);
    if (event.kind === 'turn.stop' && !oldAsked) {
      oldAsked = true;
      return askGate.promise;
    }
    return event.kind === 'turn.stop' ? block('continue after ask disposal') : empty();
  };
  const oldStop = h.stop({ turn: 7 });
  await waitUntil(() => oldAsked, 'old ask entered');
  await h.ctx.emit('session/disposed', { id: RAW_SID, header: { cwd: h.root } });
  askGate.resolve(block('late old hook reply'));
  await oldStop;
  assert.equal(h.steered.length, 0, 'a disposed continuation must discard the late ask reply without steering');
  await h.stop({ turn: 7 });
  assert.equal(h.seen.at(-1).payload.stop_hook_active, false, 'the old completion must not resurrect a guard');
  assert.equal(h.steered.length, 1, 'a fresh same-id session can steer for the same raw turn id');
});

test('disposal_while_old_steer_is_awaited_cannot_retract_it_but_prevents_guard_reinsertion', async (t) => {
  const steerGate = deferred();
  const steered = [];
  const h = makeHarness(t, {
    services: { jobs: { list: async () => [] } },
    envelope: (event) => (event.kind === 'turn.stop' ? block('continue while steer pending') : empty()),
    steer: async (message) => {
      steered.push(message);
      if (steered.length === 1) return steerGate.promise;
      return undefined;
    },
  });
  const oldStop = h.stop({ turn: 9 });
  await waitUntil(() => steered.length === 1, 'old steer entered');
  await h.ctx.emit('session/disposed', { id: RAW_SID, header: { cwd: h.root } });
  // The host-visible steer was already dispatched before disposal and cannot
  // be retracted, but completing it must not reintroduce a guard for the id.
  steerGate.resolve();
  await oldStop;
  assert.equal(steered.length, 1, 'only the pre-disposal steer was dispatched');
  await h.stop({ turn: 9 });
  assert.equal(h.seen.at(-1).payload.stop_hook_active, false, 'old steer completion did not reinsert a guard');
  assert.equal(steered.length, 2, 'fresh same-id turn steers normally after the old completion');
  assert.equal(h.warnings.some((line) => line.includes('TURN_STEER_LOOP_GUARD')), false);
});

test('multiple_pending_old_continuations_are_cancelled_while_fresh_same_id_tracking_is_independent', async (t) => {
  const oldGates = [deferred(), deferred()];
  const freshGate = deferred();
  let turnCalls = 0;
  const h = makeHarness(t, {
    services: { jobs: { list: async () => [] } },
    envelope: block('continue tracked turn'),
  });
  h.deps.evaluate = async (event) => {
    h.seen.push(event);
    if (event.kind !== 'turn.stop') return empty();
    turnCalls += 1;
    if (turnCalls <= 2) return oldGates[turnCalls - 1].promise;
    if (turnCalls === 3) return freshGate.promise;
    return block('continue tracked turn');
  };
  const oldOne = h.stop({ turn: 4 });
  const oldTwo = h.stop({ turn: 4 });
  await waitUntil(() => turnCalls === 2, 'both old asks entered');
  await h.ctx.emit('session/disposed', { id: RAW_SID, header: { cwd: h.root } });
  // A fresh host session reuses the same raw id+turn while both old handlers
  // remain pending. Old completion must neither steer nor drop fresh tracking.
  const freshStop = h.stop({ turn: 4 });
  await waitUntil(() => turnCalls === 3, 'fresh ask entered');
  oldGates[0].resolve(block('late first old reply'));
  oldGates[1].resolve(block('late second old reply'));
  await Promise.all([oldOne, oldTwo]);
  assert.equal(h.steered.length, 0, 'both disposed old handlers discard their late replies');
  await h.ctx.emit('session/disposed', { id: RAW_SID, header: { cwd: h.root } });
  freshGate.resolve(block('late fresh reply after its own disposal'));
  await freshStop;
  assert.equal(h.steered.length, 0, 'the fresh session still had its own in-flight tracking for its disposal');
  await h.stop({ turn: 4 });
  assert.equal(h.seen.at(-1).payload.stop_hook_active, false, 'no tombstone or resurrected guard suppresses the next session');
  assert.equal(h.steered.length, 1, 'a later fresh same-id turn steers normally');
});

test('finishing_one_inflight_turn_stop_keeps_another_same_session_continuation_tracked', async (t) => {
  const pendingGate = deferred();
  let turnCalls = 0;
  const h = makeHarness(t, {
    services: { jobs: { list: async () => [] } },
    envelope: block('continue tracked turn'),
  });
  h.deps.evaluate = async (event) => {
    h.seen.push(event);
    if (event.kind !== 'turn.stop') return empty();
    turnCalls += 1;
    if (turnCalls === 1) return pendingGate.promise;
    if (turnCalls === 2) return empty();
    return block('continue fresh after sibling cleanup');
  };
  const pendingOld = h.stop({ turn: 8 });
  await waitUntil(() => turnCalls === 1, 'pending old ask entered');
  // A sibling same-session invocation completes and runs its cleanup while
  // the first invocation is still awaiting its hook reply.
  await h.stop({ turn: 9 });
  await h.ctx.emit('session/disposed', { id: RAW_SID, header: { cwd: h.root } });
  pendingGate.resolve(block('late reply for still-tracked old turn'));
  await pendingOld;
  assert.equal(h.steered.length, 0, 'completing a sibling must not untrack a still-pending continuation');
  await h.stop({ turn: 10 });
  assert.equal(h.seen.at(-1).payload.stop_hook_active, false);
  assert.equal(h.steered.length, 1);
});

test('shadow_logs_no_steer', async (t) => {
  const jobs = { list: async () => [] };
  const h = makeHarness(t, { services: { jobs }, envelope: block('shadow reason'), config: { mode: 'shadow', enforceGates: [], gates: { stop_background_gate: 'shadow' } } });
  await h.stop({ turn: 1 });
  await h.stop({ turn: 1 });
  assert.equal(h.steered.length, 0);
  assert.equal(h.seen[1].payload.stop_hook_active, false);
  assert.ok(h.warnings.some((w) => w.includes('PACT would have refused the turn end: shadow reason')));
});

test('turn_stopping_with_stop_intent_no_steer', async (t) => {
  const jobs = { list: async () => [] };
  const env = {
    v: 2,
    directives: [
      { kind: 'block', reason: 'job still running', gate: 'stop_background_gate' },
      { kind: 'turn_stop', continue: false, stop_reason: 'Stop the turn now; the job will wake you.', gate: 'stop_background_gate' },
    ],
    meta: { hook: 'stop_background_gate', event: 'turn.stop', adapter: 'dsh' },
  };
  const h = makeHarness(t, { services: { jobs }, envelope: env });
  await h.stop({ turn: 2 });
  assert.equal(h.steered.length, 0, 'a turn_stop intent at the stopping boundary must not steer');
  const warning = h.warnings.find((w) => w.includes('turn_stop_requested'));
  assert.ok(warning);
  const detail = JSON.parse(warning.slice('pact-dsh: turn_stop_requested '.length));
  assert.equal(detail.code, 'turn_stop_requested');
  assert.equal(detail.boundary, 'agent/turn-stopping');
  assert.equal(detail.hook, 'stop_background_gate');
  assert.equal(detail.gate, 'stop_background_gate');
  assert.equal('shadowed' in detail, false);
  assert.equal(detail.hostAlreadyStopping, true);
  assert.equal(detail.reason, 'Stop the turn now; the job will wake you.');
  assert.equal(h.warnings.some((w) => w.includes('TURN_STEER_LOOP_GUARD')), false);
});

test('turn_stopping_stop_origin_policy_matrix_r17b_b1', async (t) => {
  const stopReason = 'Stop the turn now; the job will wake you.';
  const blockReason = 'Background work is still running';
  const meta = { hook: 'stop_background_gate,acceptance_stall_launcher', event: 'turn.stop', adapter: 'dsh' };
  const blockDirective = { kind: 'block', reason: blockReason, gate: 'stop_background_gate' };
  const stopDirective = (extra = {}) => ({ kind: 'turn_stop', continue: false, stop_reason: stopReason, ...extra });
  const makeEnvelope = (directives, envMeta = meta) => ({ v: 2, directives, meta: envMeta });
  const requested = (warnings) => warnings
    .filter((line) => line.startsWith('pact-dsh: turn_stop_requested '))
    .map((line) => JSON.parse(line.slice('pact-dsh: turn_stop_requested '.length)));
  const unattributed = (warnings) => warnings
    .filter((line) => line.startsWith('pact-dsh: turn_stop_unattributed '))
    .map((line) => JSON.parse(line.slice('pact-dsh: turn_stop_unattributed '.length)));

  // Enforced origin is the only stop authority at turn-stopping: it logs the
  // honored stop with its own gate and suppresses steering.
  const enforced = makeHarness(t, {
    services: { jobs: { list: async () => [] } },
    config: { gates: { stop_background_gate: 'enforce', acceptance_stall_launcher: 'enforce' } },
    envelope: makeEnvelope([blockDirective, stopDirective({ gate: 'acceptance_stall_launcher' })]),
  });
  await enforced.stop({ turn: 2 });
  assert.equal(enforced.steered.length, 0, 'enforced stop origin suppresses the enforced block steer');
  assert.deepEqual(requested(enforced.warnings), [{
    code: 'turn_stop_requested', boundary: 'agent/turn-stopping', hook: meta.hook,
    gate: 'acceptance_stall_launcher', reason: stopReason, hostAlreadyStopping: true,
  }]);
  assert.equal(unattributed(enforced.warnings).length, 0);
  assert.equal(enforced.warnings.some((w) => w.includes('TURN_STEER_LOOP_GUARD')), false);
  assert.equal(enforced.warnings.some((w) => w.includes('PACT would have refused')), false);
  assert.equal(enforced.seen[0].payload.stop_hook_active, false);
  assert.equal(enforced.warnings.some((w) => w.includes('PACT_TURN_STOP_GUIDANCE')), false);

  // Shadow stop origin beside an enforced unrelated block: log structured
  // shadow diagnostic only, and the enforced block still steers exactly once.
  const shadowMixed = makeHarness(t, {
    services: { jobs: { list: async () => [] } },
    config: {
      mode: 'enforce',
      gates: { stop_background_gate: 'enforce', acceptance_stall_launcher: 'shadow' },
    },
    envelope: makeEnvelope([
      { kind: 'deny', reason: 'stall deny', rule: 'acceptance_stall_launcher' },
      blockDirective,
      stopDirective({ gate: 'acceptance_stall_launcher' }),
    ]),
  });
  await shadowMixed.stop({ turn: 2 });
  assert.equal(shadowMixed.steered.length, 1, 'a shadowed stop never suppresses the enforced block steer');
  assert.deepEqual(shadowMixed.steered[0].content, [{ type: 'text', text: blockReason }]);
  assert.deepEqual(requested(shadowMixed.warnings), [{
    code: 'turn_stop_requested', boundary: 'agent/turn-stopping', hook: meta.hook,
    gate: 'acceptance_stall_launcher', reason: stopReason, shadowed: true, hostAlreadyStopping: true,
  }]);
  assert.equal(unattributed(shadowMixed.warnings).length, 0);
  assert.equal(JSON.stringify(shadowMixed.steered).includes('PACT_TURN_STOP_GUIDANCE'), false);
  // Control: the same envelope without the shadow stop has identical steering.
  const shadowControl = makeHarness(t, {
    services: { jobs: { list: async () => [] } },
    config: {
      mode: 'enforce',
      gates: { stop_background_gate: 'enforce', acceptance_stall_launcher: 'shadow' },
    },
    envelope: makeEnvelope([
      { kind: 'deny', reason: 'stall deny', rule: 'acceptance_stall_launcher' },
      blockDirective,
    ]),
  });
  await shadowControl.stop({ turn: 2 });
  assert.equal(shadowControl.steered.length, 1);
  assert.deepEqual(shadowControl.steered, shadowMixed.steered);
  assert.equal(requested(shadowControl.warnings).length, 0);

  // Shadow stop origin and shadow block: both stay diagnostic-only; no steer.
  const shadowBoth = makeHarness(t, {
    services: { jobs: { list: async () => [] } },
    config: {
      mode: 'enforce',
      gates: { stop_background_gate: 'shadow', acceptance_stall_launcher: 'shadow' },
    },
    envelope: makeEnvelope([blockDirective, stopDirective({ gate: 'acceptance_stall_launcher' })]),
  });
  await shadowBoth.stop({ turn: 2 });
  assert.equal(shadowBoth.steered.length, 0);
  assert.deepEqual(requested(shadowBoth.warnings), [{
    code: 'turn_stop_requested', boundary: 'agent/turn-stopping', hook: meta.hook,
    gate: 'acceptance_stall_launcher', reason: stopReason, shadowed: true, hostAlreadyStopping: true,
  }]);
  assert.equal(shadowBoth.warnings.some((w) => w.includes('PACT would have refused the turn end: ' + blockReason)), true);
  assert.equal(shadowBoth.warnings.some((w) => w.includes('PACT_TURN_STOP_GUIDANCE')), false);

  // Off stop origin: no diagnostic/noise and no authority; enforced block
  // steers identically to the control without any turn_stop directive.
  const offMixed = makeHarness(t, {
    services: { jobs: { list: async () => [] } },
    config: {
      mode: 'enforce',
      gates: { stop_background_gate: 'enforce', acceptance_stall_launcher: 'off' },
    },
    envelope: makeEnvelope([blockDirective, stopDirective({ gate: 'acceptance_stall_launcher' })]),
  });
  await offMixed.stop({ turn: 2 });
  assert.equal(offMixed.steered.length, 1);
  assert.deepEqual(offMixed.steered[0].content, [{ type: 'text', text: blockReason }]);
  assert.deepEqual(offMixed.warnings, [], 'off stop yields no requested/unattributed/shadow warning');
  const offAlone = makeHarness(t, {
    services: { jobs: { list: async () => [] } },
    config: { mode: 'enforce', gates: { acceptance_stall_launcher: 'off' } },
    envelope: makeEnvelope([stopDirective({ gate: 'acceptance_stall_launcher' })]),
  });
  await offAlone.stop({ turn: 2 });
  assert.equal(offAlone.steered.length, 0);
  assert.deepEqual(offAlone.warnings, []);

  // Legacy stop missing origin: fail closed. It cannot suppress the enforced
  // block's steer; diagnostic is distinct, structured, bounded and truthful.
  const legacyMixed = makeHarness(t, {
    services: { jobs: { list: async () => [] } },
    config: { mode: 'enforce' },
    envelope: makeEnvelope([blockDirective, stopDirective()]),
  });
  await legacyMixed.stop({ turn: 2 });
  assert.equal(legacyMixed.steered.length, 1, 'unattributed stop cannot suppress an enforced block steer');
  assert.deepEqual(legacyMixed.steered[0].content, [{ type: 'text', text: blockReason }]);
  assert.deepEqual(requested(legacyMixed.warnings), []);
  assert.deepEqual(unattributed(legacyMixed.warnings), [{
    code: 'turn_stop_unattributed', boundary: 'agent/turn-stopping', hook: meta.hook, gate: null, reason: stopReason,
  }]);
  assert.deepEqual(Object.keys(unattributed(legacyMixed.warnings)[0]).sort(), ['boundary', 'code', 'gate', 'hook', 'reason']);
  assert.equal(JSON.stringify(legacyMixed.steered).includes('PACT_TURN_STOP_GUIDANCE'), false);
  const legacyAlone = makeHarness(t, {
    services: { jobs: { list: async () => [] } },
    config: { mode: 'enforce' },
    envelope: makeEnvelope([stopDirective()]),
  });
  await legacyAlone.stop({ turn: 2 });
  assert.equal(legacyAlone.steered.length, 0);
  assert.equal(requested(legacyAlone.warnings).length, 0);
  assert.equal(unattributed(legacyAlone.warnings).length, 1);

  // Malformed attribution invalidates the whole envelope: the embedded block
  // is untrusted, no steering/no stop attribution, and rejection is visible.
  for (const gate of ['   ', 7, 'g'.repeat(201)]) {
    const malformed = makeHarness(t, {
      services: { jobs: { list: async () => [] } },
      config: { mode: 'enforce' },
      envelope: makeEnvelope([blockDirective, stopDirective({ gate })]),
    });
    await malformed.stop({ turn: 2 });
    assert.equal(malformed.steered.length, 0, JSON.stringify(gate));
    assert.equal(requested(malformed.warnings).length, 0);
    assert.equal(unattributed(malformed.warnings).length, 0);
    assert.ok(malformed.warnings.some((w) => w.includes('ENVELOPE_REJECTED') && w.includes('"event":"turn.stop"')));
    assert.equal(malformed.warnings.some((w) => w.includes(blockReason) || w.includes(stopReason)), false);
  }
});

test('unattributed_turn_stopping_reports_validated_gate_without_suppressing_enforced_steer', async (t) => {
  const originGate = 'acceptance_stall_launcher';
  const meta = { hook: 'stop_background_gate,acceptance_stall_launcher', event: 'turn.stop', adapter: 'dsh' };
  const blockReason = 'Background work is still running';
  const blockDirective = { kind: 'block', reason: blockReason, gate: 'stop_background_gate' };
  const makeEnvelope = (directives) => ({ v: 2, directives, meta });
  const requested = (warnings) => warnings
    .filter((line) => line.startsWith('pact-dsh: turn_stop_requested '))
    .map((line) => JSON.parse(line.slice('pact-dsh: turn_stop_requested '.length)));
  const unattributed = (warnings) => warnings
    .filter((line) => line.startsWith('pact-dsh: turn_stop_unattributed '))
    .map((line) => JSON.parse(line.slice('pact-dsh: turn_stop_unattributed '.length)));
  const keys = ['boundary', 'code', 'gate', 'hook', 'reason'];
  const jobs = { list: async () => [] };

  // normalizeConfig rejects invalid gate modes, so mutate the normalized
  // settings object wire() holds to reproduce explicit null/unrecognized mode.
  for (const invalidMode of [null, 'bogus']) {
    const stopReason = 'INVALID ORIGIN MODE STOP';
    const h = makeHarness(t, {
      services: { jobs },
      config: { mode: 'enforce', gates: {} },
      envelope: makeEnvelope([
        blockDirective,
        { kind: 'turn_stop', continue: false, stop_reason: stopReason, gate: originGate },
      ]),
    });
    h.settings.gates[originGate] = invalidMode;
    assert.strictEqual(decisions.modeOf(originGate, h.settings), invalidMode);
    await h.stop({ turn: 2 });
    assert.equal(h.steered.length, 1, 'invalid origin mode cannot suppress the unrelated enforced block steer');
    assert.deepEqual(h.steered[0].content, [{ type: 'text', text: blockReason }]);
    assert.equal(JSON.stringify(h.steered).includes('PACT_TURN_STOP_GUIDANCE'), false);
    assert.deepEqual(requested(h.warnings), []);
    const logs = unattributed(h.warnings);
    assert.deepEqual(logs, [{
      code: 'turn_stop_unattributed', boundary: 'agent/turn-stopping', hook: meta.hook,
      gate: originGate, reason: stopReason,
    }], 'invalid mode must diagnose the validated origin gate it received');
    assert.deepEqual(Object.keys(logs[0]).sort(), keys);

    const aloneReason = 'INVALID ORIGIN MODE ALONE';
    const alone = makeHarness(t, {
      services: { jobs },
      config: { mode: 'enforce', gates: {} },
      envelope: makeEnvelope([
        { kind: 'turn_stop', continue: false, stop_reason: aloneReason, gate: originGate },
      ]),
    });
    alone.settings.gates[originGate] = invalidMode;
    await alone.stop({ turn: 2 });
    assert.equal(alone.steered.length, 0, 'invalid origin mode cannot fabricate a steer');
    assert.deepEqual(requested(alone.warnings), []);
    assert.deepEqual(unattributed(alone.warnings), [{
      code: 'turn_stop_unattributed', boundary: 'agent/turn-stopping', hook: meta.hook,
      gate: originGate, reason: aloneReason,
    }]);
    assert.equal(alone.warnings.some((w) => w.includes('PACT_TURN_STOP_GUIDANCE')), false);
  }

  // Rendering stays truthful to decisions.turnStopAttribution: raw controls
  // are stripped, pure-control gate renders as '', and a valid max-size emoji
  // gate stays intact within the code-point bound.
  const mixedGate = ' \uFEFFacceptance_stall_launcher\u200B😀\u001C ';
  const renderedMixed = ' \uFEFFacceptance_stall_launcher\u200B😀 ';
  const maxGate = '😀'.repeat(decisions.TURN_STOP_GATE_MAX_CHARS);
  const exotic = [
    ['MIXED ORIGIN STOP', mixedGate, renderedMixed],
    ['CONTROL ORIGIN STOP', '\u0001', ''],
    ['MAX ORIGIN STOP', maxGate, maxGate],
  ];
  for (const [reason, rawGate, renderedGate] of exotic) {
    const env = makeEnvelope([
      blockDirective,
      { kind: 'turn_stop', continue: false, stop_reason: reason, gate: rawGate },
    ]);
    assert.equal(decisions.validateEnvelope(env).ok, true, reason);
    assert.equal(decisions.turnStopOf(env).gate, rawGate, 'policy key stays raw');
    assert.deepEqual(decisions.turnStopAttribution(env), { hook: meta.hook, gate: renderedGate });
    const h = makeHarness(t, { services: { jobs }, config: { mode: 'enforce', gates: {} }, envelope: env });
    h.settings.gates[rawGate] = null;
    assert.strictEqual(decisions.modeOf(rawGate, h.settings), null);
    await h.stop({ turn: 2 });
    assert.equal(h.steered.length, 1, reason);
    assert.deepEqual(h.steered[0].content, [{ type: 'text', text: blockReason }], reason);
    assert.deepEqual(requested(h.warnings), [], reason);
    const logs = unattributed(h.warnings);
    assert.deepEqual(logs, [{
      code: 'turn_stop_unattributed', boundary: 'agent/turn-stopping', hook: meta.hook,
      gate: renderedGate, reason,
    }], reason);
    assert.equal(logs[0].gate, decisions.turnStopAttribution(env).gate);
    assert.ok(Array.from(logs[0].gate).length <= decisions.TURN_STOP_GATE_MAX_CHARS);
    if (rawGate !== renderedGate) {
      assert.equal(h.warnings.some((line) => line.includes(rawGate)), false, 'raw controls are not logged');
    }
  }

  // Legacy missing/null origins remain gate:null diagnostics and cannot stop
  // the enforced block from steering.
  for (const [label, extra] of [['missing', {}], ['null', { gate: null }]]) {
    const reason = 'LEGACY ' + label.toUpperCase();
    const env = makeEnvelope([
      blockDirective,
      { kind: 'turn_stop', continue: false, stop_reason: reason, ...extra },
    ]);
    assert.equal(decisions.turnStopOf(env).gate, null, label);
    const h = makeHarness(t, { services: { jobs }, config: { mode: 'enforce' }, envelope: env });
    await h.stop({ turn: 2 });
    assert.equal(h.steered.length, 1, label);
    assert.deepEqual(h.steered[0].content, [{ type: 'text', text: blockReason }], label);
    assert.deepEqual(requested(h.warnings), [], label);
    const logs = unattributed(h.warnings);
    assert.deepEqual(logs, [{
      code: 'turn_stop_unattributed', boundary: 'agent/turn-stopping', hook: meta.hook,
      gate: null, reason,
    }], label);
    assert.deepEqual(Object.keys(logs[0]).sort(), keys, label);
    assert.equal(JSON.stringify(h.steered).includes('PACT_TURN_STOP_GUIDANCE'), false, label);
  }
});

test('steer_failure_is_awaited_logged_and_does_not_mark_guard', async (t) => {
  const jobs = { list: async () => [] };
  let attempts = 0;
  const h = makeHarness(t, {
    services: { jobs }, envelope: block('retry me'),
    steer: async () => { attempts += 1; if (attempts === 1) throw new Error('steer transport failed'); },
  });
  await h.stop({ turn: 3 });
  assert.equal(attempts, 1);
  assert.ok(h.warnings.some((w) => w.includes('STEER_SINK_FAILED') && w.includes('steer transport failed')));
  // No guard was recorded for an undelivered steer: the next boundary may retry.
  await h.stop({ turn: 3 });
  assert.equal(attempts, 2);
  assert.equal(h.seen[1].payload.stop_hook_active, false);
});

test('missing_steer_sink_is_visible_not_delivered', async (t) => {
  const jobs = { list: async () => [] };
  const h = makeHarness(t, { services: { jobs }, envelope: block('needs delivery') });
  delete h.agent.steer;
  await h.stop({ turn: 4 });
  assert.ok(h.warnings.some((w) => w.includes('STEER_SINK_UNAVAILABLE') && w.includes('not_delivered')));
  h.agent.steer = async () => {};
  await h.stop({ turn: 4 });
  const detail = h.warnings.filter((w) => w.includes('STEER_SINK_UNAVAILABLE')).at(-1);
  assert.ok(detail);
});

test('missing_or_unverified_session_id_warns_explicitly_no_jobs_lookup', async (t) => {
  let lookups = 0;
  const services = { jobs: { list: async () => { lookups += 1; return []; } } };
  const h = makeHarness(t, { services, envelope: empty() });
  h.agent.session.id = '';
  await h.stop({ turn: 1 });
  assert.equal(lookups, 0);
  assert.equal('background_tasks' in h.seen[0].payload, false);
  const w = h.warnings.find((x) => x.startsWith('pact-dsh: JOBS_SERVICE_UNAVAILABLE '));
  assert.ok(w);
  const detail = JSON.parse(w.slice('pact-dsh: JOBS_SERVICE_UNAVAILABLE '.length));
  assert.equal(detail.reason, 'caller-session-id-unverified');
  assert.equal(h.seen[0].payload.stop_hook_active, false);
});

test('turnless_guard_resets_on_pre_step', async (t) => {
  const jobs = { list: async () => [] };
  const h = makeHarness(t, {
    services: { jobs },
    envelope: (event) => (event.kind === 'turn.stop' ? block('continue the turn') : empty()),
  });
  await h.stop({ turn: undefined });
  assert.equal(h.steered.length, 1);
  assert.equal(h.seen[0].payload.stop_hook_active, false);
  await h.stop({ turn: undefined });
  assert.equal(h.seen.at(-1).payload.stop_hook_active, true);
  assert.equal(h.steered.length, 1);
  const pre = await h.preStep();
  assert.deepEqual(pre[0], { kind: 'from-next' });
  await h.stop({ turn: undefined });
  assert.equal(h.seen.at(-1).payload.stop_hook_active, false);
  assert.equal(h.steered.length, 2);
});

function realEngineAvailable() {
  if (!fs.existsSync(PLUGIN)) return false;
  const probe = spawnSync(process.env.PACT_TEST_PYTHON ?? 'python3', ['-c', 'import pact_harness'], {
    encoding: 'utf8', env: { ...process.env, PYTHONPATH: PY_SRC },
  });
  return probe.status === 0;
}

test('test_turn_stopping_real_worker_pinned_hook', { skip: !realEngineAvailable() }, async (t) => {
  const root = shortTempDir('pact-stop-real-');
  const project = shortTempDir('pact-stop-proj-');
  const stateRoot = path.join(root, 'state');
  const worker = new HarnessWorker({
    python: process.env.PACT_TEST_PYTHON ?? 'python3',
    pluginRoot: PLUGIN,
    stateRoot,
    env: { ...process.env, PYTHONPATH: PY_SRC, PACT_PLUGIN_ROOT: PLUGIN },
    timeoutMs: 60000,
  });
  t.after(() => {
    worker.stop();
    fs.rmSync(root, { recursive: true, force: true });
    fs.rmSync(project, { recursive: true, force: true });
  });
  const teamName = 'session-' + SID.replace(/[^a-f0-9-]/g, '').slice(0, 8);
  const contextDir = path.join(stateRoot, 'pact-sessions', path.basename(project), SID);
  fs.mkdirSync(contextDir, { recursive: true });
  fs.writeFileSync(path.join(contextDir, 'pact-session-context.json'), JSON.stringify({
    team_name: teamName, session_id: SID, project_dir: project,
  }));
  fs.mkdirSync(path.join(stateRoot, 'teams', teamName), { recursive: true });
  fs.writeFileSync(path.join(stateRoot, 'teams', teamName, 'config.json'), JSON.stringify({
    name: teamName, leadSessionId: SID, members: [{ name: 'lead', agentType: 'pact-orchestrator' }],
  }));

  const ctx = fakeCtx({
    jobs: { list: async (sessionId) => sessionId === RAW_SID ? [{
      // Installed Bash producer emits job kind 'bash'; the adapter maps it to the
      // pinned hook's 'shell' vocabulary before the real worker evaluates it.
      id: 'real-bash-job', kind: 'bash', label: 'long running build', owner: RAW_SID, status: 'running', output: 'private log',
    }] : [] },
  });
  const warnings = [];
  const steered = [];
  const seen = [];
  const agent = {
    session: { id: RAW_SID, header: { cwd: project } }, name: 'lead',
    steer: async (message) => { steered.push(message); },
  };
  const config = normalizeConfig({ mode: 'enforce', stateRoot });
  wire(ctx, config, {
    logger: { warn(m) { warnings.push(String(m)); }, info() {}, error() {} },
    makeMessage: (text) => ({ role: 'user', content: [{ type: 'text', text }], fixture: true }),
    evaluate: async (event) => { seen.push(event); return worker.evaluate(event); },
  });
  await ctx.emit('agent/turn-stopping', { agent, turn: 'real-turn-1' });
  assert.equal(seen[0].kind, 'turn.stop');
  assert.deepEqual(seen[0].payload.background_tasks, [{
    id: 'real-bash-job', type: 'shell', status: 'running', command: 'long running build',
  }]);
  assert.equal(steered.length, 1, 'real pinned stop_background_gate refusal should steer once; warnings: ' + warnings.join(' | '));
  assert.match(steered[0].content[0].text, /Background work|still running/i);
  // Second boundary in the same turn: the adapter sends stop_hook_active=true; the
  // pinned gate's once-per-job guard allows it and the adapter steers no further.
  await ctx.emit('agent/turn-stopping', { agent, turn: 'real-turn-1' });
  assert.equal(seen[1].payload.stop_hook_active, true);
  assert.equal(steered.length, 1);
});

test('installed_bash_pwsh_pty_send_and_workflow_reach_real_pinned_guard_with_controls', { skip: !realEngineAvailable() }, async (t) => {
  const variants = [
    // Installed job kinds: bash, pwsh and background pty-send map to hook shell
    // and reach the real pinned stop_background_gate, which refuses and steers once.
    { label: 'installed bash', kind: 'bash', expectedType: 'shell', refused: true },
    { label: 'installed pwsh', kind: 'pwsh', expectedType: 'shell', refused: true },
    { label: 'installed pty-send', kind: 'pty-send', expectedType: 'shell', refused: true },
    // Installed workflow retains its pinned name; the lead counts only shell.
    { label: 'installed workflow', kind: 'workflow', expectedType: 'workflow', refused: false },
    // Genuine upstream canonical shell frame: preserved unchanged and countable.
    { label: 'upstream canonical shell frame', kind: 'shell', expectedType: 'shell', refused: true },
    // Unknown kind is kept raw, stays uncounted by the pinned vocabulary, no steer.
    { label: 'unknown custom kind', kind: 'custom-job', expectedType: 'custom-job', refused: false },
  ];
  for (const variant of variants) {
    const root = shortTempDir('pact-stop-kind-');
    const project = shortTempDir('pact-stop-kind-proj-');
    const stateRoot = path.join(root, 'state');
    const worker = new HarnessWorker({
      python: process.env.PACT_TEST_PYTHON ?? 'python3',
      pluginRoot: PLUGIN,
      stateRoot,
      env: { ...process.env, PYTHONPATH: PY_SRC, PACT_PLUGIN_ROOT: PLUGIN },
      timeoutMs: 60000,
    });
    try {
      const teamName = 'session-' + SID.replace(/[^a-f0-9-]/g, '').slice(0, 8);
      const contextDir = path.join(stateRoot, 'pact-sessions', path.basename(project), SID);
      fs.mkdirSync(contextDir, { recursive: true });
      fs.writeFileSync(path.join(contextDir, 'pact-session-context.json'), JSON.stringify({
        team_name: teamName, session_id: SID, project_dir: project,
      }));
      fs.mkdirSync(path.join(stateRoot, 'teams', teamName), { recursive: true });
      fs.writeFileSync(path.join(stateRoot, 'teams', teamName, 'config.json'), JSON.stringify({
        name: teamName, leadSessionId: SID, members: [{ name: 'lead', agentType: 'pact-orchestrator' }],
      }));
      const jobId = 'real-job-' + variant.kind.replace(/[^a-z-]/g, '');
      const ctx = fakeCtx({
        jobs: { list: async (sessionId) => sessionId === RAW_SID ? [{
          id: jobId, kind: variant.kind, label: 'long running build', owner: RAW_SID, status: 'running', output: { total: 0, earliest: 0 },
        }] : [] },
      });
      const warnings = [];
      const steered = [];
      const seen = [];
      const agent = {
        session: { id: RAW_SID, header: { cwd: project } }, name: 'lead',
        steer: async (message) => { steered.push(message); },
      };
      const config = normalizeConfig({ mode: 'enforce', stateRoot });
      wire(ctx, config, {
        logger: { warn(m) { warnings.push(String(m)); }, info() {}, error() {} },
        makeMessage: (text) => ({ role: 'user', content: [{ type: 'text', text }], fixture: true }),
        evaluate: async (event) => { seen.push(event); return worker.evaluate(event); },
      });
      await ctx.emit('agent/turn-stopping', { agent, turn: 'real-kind-turn-' + variant.kind });
      assert.equal(seen.length, 1, variant.label);
      assert.equal(seen[0].kind, 'turn.stop', variant.label);
      assert.deepEqual(seen[0].payload.background_tasks, [{
        id: jobId, type: variant.expectedType, status: 'running', command: 'long running build',
      }], variant.label + ': hook-facing kind projection');
      assert.equal(Object.prototype.hasOwnProperty.call(seen[0].payload, 'session_crons'), false, variant.label);
      if (variant.refused) {
        assert.equal(steered.length, 1, variant.label + ' should reach the pinned refusal and steer once; warnings: ' + warnings.join(' | '));
        assert.match(steered[0].content[0].text, /Background work|still running/i, variant.label);
      } else {
        assert.equal(steered.length, 0, variant.label + ' must not be counted or steered by the pinned guard');
        assert.equal(warnings.some((line) => /PACT would have refused/.test(line)), false, variant.label);
      }
      // Emitting again in the same turn must not steer a second time for refused
      // jobs (adapter guard sends stop_hook_active=true); an uncounted job never
      // steers and never records the guard.
      await ctx.emit('agent/turn-stopping', { agent, turn: 'real-kind-turn-' + variant.kind });
      assert.equal(seen.length, 2, variant.label + ' second emission');
      assert.equal(seen[1].payload.stop_hook_active, variant.refused, variant.label + ' stop_hook_active');
      assert.equal(steered.length, variant.refused ? 1 : 0, variant.label + ' steer count after repeat');
    } finally {
      try { await worker.stop(); } catch {}
      fs.rmSync(root, { recursive: true, force: true });
      fs.rmSync(project, { recursive: true, force: true });
    }
  }
});

test('installed_stopping_jobs_reach_real_pinned_guard_with_untranslated_controls', { skip: !realEngineAvailable() }, async (t) => {
  const variants = [
    // Installed active owned jobs may legitimately report status 'stopping'.
    // For the installed countable kinds the adapter maps stopping -> running so
    // the real pinned stop_background_gate refuses and steers once.
    { label: 'installed bash stopping', kind: 'bash', status: 'stopping', expectedType: 'shell', expectedStatus: 'running', refused: true },
    { label: 'installed pwsh stopping', kind: 'pwsh', status: 'stopping', expectedType: 'shell', expectedStatus: 'running', refused: true },
    { label: 'installed pty-send stopping', kind: 'pty-send', status: 'stopping', expectedType: 'shell', expectedStatus: 'running', refused: true },
    // Workflow keeps its kind; the pinned lead gate counts shell only.
    { label: 'installed workflow stopping', kind: 'workflow', status: 'stopping', expectedType: 'workflow', expectedStatus: 'running', refused: false },
    // Upstream canonical shell status is not an installed status; preserved
    // verbatim as stopping so pinned running_jobs does not count it.
    { label: 'upstream canonical shell stopping', kind: 'shell', status: 'stopping', expectedType: 'shell', expectedStatus: 'stopping', refused: false },
    // Unknown kind/status pairs remain raw and uncounted by pinned hooks.
    { label: 'unknown custom kind stopping', kind: 'custom-job', status: 'stopping', expectedType: 'custom-job', expectedStatus: 'stopping', refused: false },
    { label: 'unknown status keeps raw value', kind: 'bash', status: 'paused-custom', expectedType: 'shell', expectedStatus: 'paused-custom', refused: false },
  ];
  for (const variant of variants) {
    const root = shortTempDir('pact-stop-state-');
    const project = shortTempDir('pact-stop-state-proj-');
    const stateRoot = path.join(root, 'state');
    const worker = new HarnessWorker({
      python: process.env.PACT_TEST_PYTHON ?? 'python3',
      pluginRoot: PLUGIN,
      stateRoot,
      env: { ...process.env, PYTHONPATH: PY_SRC, PACT_PLUGIN_ROOT: PLUGIN },
      timeoutMs: 60000,
    });
    try {
      const teamName = 'session-' + SID.replace(/[^a-f0-9-]/g, '').slice(0, 8);
      const contextDir = path.join(stateRoot, 'pact-sessions', path.basename(project), SID);
      fs.mkdirSync(contextDir, { recursive: true });
      fs.writeFileSync(path.join(contextDir, 'pact-session-context.json'), JSON.stringify({
        team_name: teamName, session_id: SID, project_dir: project,
      }));
      fs.mkdirSync(path.join(stateRoot, 'teams', teamName), { recursive: true });
      fs.writeFileSync(path.join(stateRoot, 'teams', teamName, 'config.json'), JSON.stringify({
        name: teamName, leadSessionId: SID, members: [{ name: 'lead', agentType: 'pact-orchestrator' }],
      }));
      const jobId = 'real-state-' + variant.kind.replace(/[^a-z-]/g, '') + '-' + variant.status.replace(/[^a-z-]/g, '');
      const ctx = fakeCtx({
        jobs: { list: async (sessionId) => sessionId === RAW_SID ? [{
          id: jobId, kind: variant.kind, label: 'long running build', owner: RAW_SID, status: variant.status, output: { total: 0, earliest: 0 },
        }] : [] },
      });
      const warnings = [];
      const steered = [];
      const seen = [];
      const agent = {
        session: { id: RAW_SID, header: { cwd: project } }, name: 'lead',
        steer: async (message) => { steered.push(message); },
      };
      const config = normalizeConfig({ mode: 'enforce', stateRoot });
      wire(ctx, config, {
        logger: { warn(m) { warnings.push(String(m)); }, info() {}, error() {} },
        makeMessage: (text) => ({ role: 'user', content: [{ type: 'text', text }], fixture: true }),
        evaluate: async (event) => { seen.push(event); return worker.evaluate(event); },
      });
      const turn = 'real-state-turn-' + variant.kind + '-' + variant.status;
      await ctx.emit('agent/turn-stopping', { agent, turn });
      assert.equal(seen.length, 1, variant.label);
      assert.deepEqual(seen[0].payload.background_tasks, [{
        id: jobId, type: variant.expectedType, status: variant.expectedStatus, command: 'long running build',
      }], variant.label + ': hook-facing kind/status projection');
      if (variant.refused) {
        assert.equal(steered.length, 1, variant.label + ' should be refused by the real pinned hook and steer once; warnings: ' + warnings.join(' | '));
        assert.match(steered[0].content[0].text, /Background work|still running/i, variant.label);
      } else {
        assert.equal(steered.length, 0, variant.label + ' must not be counted or steered by the pinned guard; warnings: ' + warnings.join(' | '));
      }
      // Same turn again: refused jobs receive stop_hook_active=true (adapter
      // loop guard); uncounted controls keep false and never steer at all.
      await ctx.emit('agent/turn-stopping', { agent, turn });
      assert.equal(seen.length, 2, variant.label + ' second emission');
      assert.equal(seen[1].payload.stop_hook_active, variant.refused, variant.label + ' stop_hook_active');
      assert.equal(steered.length, variant.refused ? 1 : 0, variant.label + ' steer count after repeat');
    } finally {
      try { await worker.stop(); } catch {}
      fs.rmSync(root, { recursive: true, force: true });
      fs.rmSync(project, { recursive: true, force: true });
    }
  }
});

// Round-17b B-1: the real pinned acceptance_stall_launcher, reached through
// wire -> real HarnessWorker -> Python worker, must carry its own hook name on
// the emitted v2 turn_stop. Calls 5 and 6 still return the pinned strict deny
// with bounded guidance naming that origin, even though the global mode is
// shadow and only this origin gate is explicitly enforced.
test('r17b_real_pinned_acceptance_stall_calls5_and_6_guide_with_authored_gate', { skip: !realEngineAvailable() }, async () => {
  const root = shortTempDir('pact-stall-real-');
  const stateRoot = path.join(root, 'state');
  const project = path.join(root, 'project');
  fs.mkdirSync(project, { recursive: true });
  const session = 'aaaaaaaa-0000-4000-8000-000000000101';
  const teamName = 'session-acceptance-stall';
  const writeJson = (file, value) => {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, JSON.stringify(value, null, 2) + '\n');
  };
  const members = [];
  for (let i = 1; i <= 5; i++) members.push({ name: 'coder-' + i, agentId: 'coder-' + i + '@' + teamName, agentType: 'pact-backend-coder' });
  members.push({ name: 'secretary', agentId: 'secretary@' + teamName, agentType: 'pact-secretary' });
  writeJson(path.join(stateRoot, 'teams', teamName, 'config.json'), { leadSessionId: session, members });
  writeJson(path.join(stateRoot, 'pact-sessions', path.basename(project), session, 'pact-session-context.json'), {
    session_id: session, project_dir: project, team_name: teamName,
  });
  const submission = {
    understanding: 'real pinned acceptance-stall fixture',
    most_likely_wrong: 'role resolution',
    least_confident_item: 'state interleaving',
    first_action: 'claim the work task',
    variety_acknowledgment: { rationale_articulates_this_dispatch: 'yes' },
    reasoning_reconstruction: {
      decision_attribution: 'measured terminal seam',
      assumption_trace: 'dynamic revisions',
      contingency_clause: 'report a source contradiction',
    },
  };
  for (let n = 1; n <= 5; n++) {
    const owner = 'coder-' + n;
    const gateId = String(100 + n);
    const workId = String(200 + n);
    writeJson(path.join(stateRoot, 'tasks', teamName, gateId + '.json'), {
      id: gateId, subject: owner + ': TEACHBACK for safeguards', status: 'in_progress', owner, blocks: [workId],
      metadata: { teachback_submit: submission },
    });
    writeJson(path.join(stateRoot, 'tasks', teamName, workId + '.json'), {
      id: workId, subject: owner + ': implement safeguards', status: 'pending', owner, blockedBy: [gateId], metadata: {},
    });
  }
  const worker = new HarnessWorker({
    python: process.env.PACT_TEST_PYTHON ?? 'python3',
    pluginRoot: PLUGIN,
    stateRoot,
    env: { ...process.env, PYTHONPATH: PY_SRC, PACT_PLUGIN_ROOT: PLUGIN, CLAUDE_CONFIG_DIR: stateRoot },
    timeoutMs: 60000,
  });
  const ctx = fakeCtx();
  const warnings = [];
  const seen = [];
  const envelopes = [];
  const agent = { session: { id: session, header: { cwd: project } }, name: 'lead' };
  // Driver D7 uses this exact plan: global shadow, only the acceptance-stall
  // origin enforced. Unrelated pinned hooks may only yield diagnostic noise.
  const config = normalizeConfig({
    python: process.env.PACT_TEST_PYTHON ?? 'python3', pluginRoot: PLUGIN, stateRoot,
    mode: 'shadow', gates: { acceptance_stall_launcher: 'enforce' },
  });
  wire(ctx, config, {
    logger: { warn(m) { warnings.push(String(m)); }, info() {}, error() {} },
    makeMessage: (text) => ({ role: 'user', content: [{ type: 'text', text }], fixture: true }),
    evaluate: async (event) => {
      seen.push(event);
      const envelope = await worker.evaluate(event);
      envelopes.push(envelope);
      return envelope;
    },
  });
  const statePath = path.join(stateRoot, 'pact-filler-state', session + '.json');
  const parsedWarnings = (slice, prefix) => slice
    .filter((line) => line.startsWith(prefix))
    .map((line) => JSON.parse(line.slice(line.indexOf('{'))));
  try {
    for (let call = 1; call <= 6; call++) {
      const mark = warnings.length;
      const exec = {
        callId: 'stall-call-' + call, name: 'write',
        arguments: { file_path: path.join(project, 'unrelated-call-' + call + '.txt'), content: 'call ' + call },
        agent,
      };
      const outcomes = await ctx.emit('tools/pre-execute', exec, async () => ({ kind: 'next' }));
      assert.equal(outcomes.length, 1, 'one adapter pre-execute result');
      const result = outcomes[0];
      const envelope = envelopes.at(-1);
      assert.equal(seen.length, call, 'one real evaluation per call');
      const stops = (envelope?.directives ?? []).filter((d) => d.kind === 'turn_stop');
      const slice = warnings.slice(mark);
      const requested = parsedWarnings(slice, 'pact-dsh: turn_stop_requested ');
      const unattributed = parsedWarnings(slice, 'pact-dsh: turn_stop_unattributed ');
      const state = JSON.parse(fs.readFileSync(statePath, 'utf8'));
      const stall = state['pact-orchestrator']?.acceptance_stall;
      assert.equal(stall?.count, Math.min(call, 5), 'real pinned stall count after call ' + call);
      assert.equal(stall?.stopped, call >= 3, 'real pinned stopped latch after call ' + call);
      if (call <= 2) {
        assert.equal(envelope.v, 1);
        assert.equal(stops.length, 0);
        assert.deepEqual(result, { kind: 'next' });
        assert.equal(requested.length + unattributed.length, 0);
      } else if (call <= 4) {
        assert.equal(envelope.v, 1);
        assert.equal(stops.length, 0);
        assert.deepEqual(Object.keys(result).sort(), ['kind', 'reason'], 'pinned v1 deny keeps strict host keys');
        assert.equal(result.kind, 'deny');
        assert.match(result.reason, /^PACT acceptance-stall: this Write call was denied and did not run\. The turn goes on/);
        assert.equal(result.reason.includes('PACT_TURN_STOP_GUIDANCE'), false, 'threshold not reached before call 5');
        assert.equal(requested.length + unattributed.length, 0);
      } else {
        assert.equal(envelope.v, 2);
        assert.equal(stops.length, 1);
        const stop = stops[0];
        assert.deepEqual(stop, {
          kind: 'turn_stop', continue: false, stop_reason: stop.stop_reason, gate: 'acceptance_stall_launcher',
        }, 'real decoder attributes v2 stop to its actual emitting hook');
        assert.equal(typeof stop.stop_reason, 'string');
        assert.ok(stop.stop_reason.length > 0 && [...stop.stop_reason].length <= 2000);
        assert.deepEqual(Object.keys(result).sort(), ['kind', 'reason'], 'guided deny keeps strict host keys');
        assert.equal(result.kind, 'deny');
        assert.match(result.reason, /^PACT acceptance-stall: this Write call was denied and did not run, and this turn is ended\. /);
        const attribution = decisions.turnStopAttribution(envelope);
        assert.equal(attribution.gate, 'acceptance_stall_launcher');
        assert.ok(attribution.hook.includes('acceptance_stall_launcher'));
        const guidance = decisions.turnStopGuidance(stop.stop_reason, attribution);
        assert.ok(guidance.includes('PACT_TURN_STOP_GUIDANCE (gate: acceptance_stall_launcher):'));
        assert.ok(result.reason.endsWith('\n\n' + guidance), 'guidance is appended intact to the real pinned deny');
        assert.equal(requested.length, 1);
        assert.deepEqual(requested[0], {
          code: 'turn_stop_requested', boundary: 'tools/pre-execute', hook: attribution.hook,
          gate: 'acceptance_stall_launcher', reason: stop.stop_reason, shadowed: false,
        });
        assert.equal(unattributed.length, 0);
      }
    }
  } finally {
    try { await worker.stop(); } catch { /* already stopped */ }
    fs.rmSync(root, { recursive: true, force: true });
  }
});
