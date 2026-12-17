import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';

import { normalizeConfig, wire } from '../index.js';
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
    root, ctx, agent, seen, steered, listCalls, warnings, deps,
    async stop(payload = {}) {
      return ctx.emit('agent/turn-stopping', { agent, turn: 11, ...payload });
    },
    async preStep() {
      return ctx.emit('agent/pre-step', { agent, turn: 12, step: 1, messages: [] }, async () => ({ kind: 'from-next' }));
    },
  };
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

test('absent_service_visible_not_fake_pass', async (t) => {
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
    // Installed DSH rc.3 job producers: tool-bash emits 'bash', tool-pwsh emits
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
      { kind: 'turn_stop', continue: false, stop_reason: 'Stop the turn now; the job will wake you.' },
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
  assert.equal(detail.hostAlreadyStopping, true);
  assert.equal(detail.reason, 'Stop the turn now; the job will wake you.');
  assert.equal(h.warnings.some((w) => w.includes('TURN_STEER_LOOP_GUARD')), false);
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
