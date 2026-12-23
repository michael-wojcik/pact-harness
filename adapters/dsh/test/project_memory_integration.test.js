import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';
import { pathToFileURL } from 'node:url';

import { normalizeConfig, wire } from '../index.js';
import * as guard from '../lib/project-memory-guard.js';
import { HarnessWorker } from '../lib/worker.js';

const REPO = path.resolve(import.meta.dirname, '..', '..', '..');
const PY_SRC = path.join(REPO, 'python', 'src');
const PLUGIN = path.join(REPO, 'vendor', 'pact-plugin', 'pact-plugin');
const RESOLVER = {
  module: 'shared.claude_md_manager', function: 'resolve_managed_document', pluginRoot: PLUGIN,
  baselineConstant: 'claude-md-baseline.json',
};
const OWNER_A = { raw: 'session-aaaaaaaa-1111-4000-8000-000000000001', sid: 'aaaaaaaa-1111-4000-8000-000000000001', team: 'session-aaaaaaaa' };
const OWNER_B = { raw: 'session-bbbbbbbb-2222-4000-8000-000000000002', sid: 'bbbbbbbb-2222-4000-8000-000000000002', team: 'session-bbbbbbbb' };

function scratch(t) {
  // Workers bind AF_UNIX sockets below stateRoot. On macOS os.tmpdir() is long
  // enough to exceed sun_path, so this test owns a short root directly in /tmp.
  const root = fs.realpathSync(fs.mkdtempSync('/tmp/pact-a18-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const home = path.join(root, 'home');
  const stateRoot = path.join(root, 'claude');
  const project = path.join(root, 'project');
  fs.mkdirSync(home, { recursive: true, mode: 0o700 });
  fs.mkdirSync(stateRoot, { recursive: true, mode: 0o700 });
  fs.mkdirSync(path.join(project, '.claude'), { recursive: true });
  const target = path.join(project, '.claude', 'CLAUDE.md');
  const sessionsRoot = path.join(stateRoot, 'pact-sessions', 'project');
  const baselinePath = path.join(sessionsRoot, 'claude-md-baseline.json');
  return { root, home, stateRoot, project, target, sessionsRoot, baselinePath };
}

function rpcFor(fx, owner = OWNER_B) {
  const base = fs.realpathSync(fx.project);
  const exists = fs.existsSync(fx.target);
  const realpath = exists ? fs.realpathSync(fx.target) : path.join(fs.realpathSync(path.join(fx.project, '.claude')), 'CLAUDE.md');
  return {
    type: 'resolve_project_memory', status: 'ok', ok: true,
    target: { path: fx.target, base, realpath, exists, canonicalProjectRoot: base },
    baselinePath: fx.baselinePath, sessionDir: path.join(fx.sessionsRoot, owner.sid), resolverSource: RESOLVER,
  };
}

function makeBlock({ owner = OWNER_A, sessionDir = path.join('/state/pact-sessions/project', OWNER_A.sid), started = '2026-12-17T00:00:00.000Z' } = {}) {
  const tick = String.fromCharCode(96);
  return [
    '<!-- SESSION_START -->', '## Current Session',
    '<!-- Auto-managed by session_init hook. Overwritten each session. -->',
    '- Resume: ' + tick + 'claude --agent PACT:pact-orchestrator --resume ' + owner.sid + tick,
    '- Team: ' + tick + owner.team + tick,
    '- Session dir: ' + tick + sessionDir + tick,
    '- Plugin root: ' + tick + PLUGIN + tick,
    '- Started: ' + started, '<!-- SESSION_END -->',
  ].join('\n');
}

function liveProcessKey(pid = process.pid) {
  const observed = guard.observeProcessStartToken(pid);
  assert.equal(observed.ok, true, 'real process start observation for fixture: ' + JSON.stringify(observed));
  return pid + ':' + observed.startText;
}

function writeSession(fx, owner, { journal = '{"type":"session_start"}\n', processKey = liveProcessKey() } = {}) {
  const dir = path.join(fx.sessionsRoot, owner.sid);
  fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
  fs.writeFileSync(path.join(dir, 'pact-session-context.json'), JSON.stringify({
    team_name: owner.team, session_id: owner.sid, project_dir: fx.project, process_key: processKey,
  }));
  fs.writeFileSync(path.join(dir, 'session-journal.jsonl'), journal);
  return dir;
}

function seedManaged(fx, { owner = OWNER_A, hostPrefix = '# Host project memory\n\nHost-owned notes stay.\n', hostSuffix = '\nHost-owned tail stays.\n', mode = 0o640, extraBaseline = { unrelatedNote: 'keep-me' }, live = true } = {}) {
  const sessionDir = live ? writeSession(fx, owner) : path.join(fx.sessionsRoot, owner.sid);
  const block = makeBlock({ owner, sessionDir });
  const document = hostPrefix + '\n' + block + hostSuffix;
  fs.writeFileSync(fx.target, document, { mode });
  fs.chmodSync(fx.target, mode);
  const baseline = { ...guard.computeBaseline({ document, base: fs.realpathSync(fx.project), path: fx.target, prior: { count: null, state: 'not_found' } }), ...extraBaseline };
  fs.mkdirSync(fx.sessionsRoot, { recursive: true, mode: 0o700 });
  fs.writeFileSync(fx.baselinePath, JSON.stringify(baseline) + '\n', { mode: 0o600 });
  fs.chmodSync(fx.baselinePath, 0o600);
  return { block, document, baseline, sessionDir };
}

function fakeCtx() {
  const listeners = new Map();
  const warnings = [];
  return {
    warnings,
    logger: { info() {}, warn(m) { warnings.push(String(m)); }, error() {} },
    get() { return undefined; },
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

function upstreamFor(fx, owner, options = {}) {
  return async (event) => {
    options.calls?.push(event);
    const sessionDir = writeSession(fx, owner, options.session ?? {});
    const block = makeBlock({ owner, sessionDir, started: options.started ?? '2026-12-17T01:00:00.000Z' });
    const existing = fs.existsSync(fx.target) ? fs.readFileSync(fx.target, 'utf8') : '';
    const parsed = guard.parseManagedOwnership(existing);
    let updated;
    if (parsed.ok) updated = parsed.before + block + parsed.after;
    else updated = existing + (existing && !existing.endsWith('\n') ? '\n' : '') + (existing ? '\n' : '') + block + '\n';
    fs.writeFileSync(fx.target, updated, 'utf8');
    const baseline = guard.computeBaseline({
      document: updated, base: fs.realpathSync(fx.project), path: fx.target,
      prior: { count: null, state: 'not_found', ...(options.extraBaseline ?? {}) },
    });
    fs.mkdirSync(fx.sessionsRoot, { recursive: true, mode: 0o700 });
    fs.writeFileSync(fx.baselinePath, JSON.stringify(baseline) + '\n', { mode: 0o600 });
    fs.chmodSync(fx.baselinePath, 0o600);
    if (options.afterWrite) await options.afterWrite({ updated, baseline, block, sessionDir });
    return options.envelope ?? {
      v: 1,
      directives: [{ kind: 'inject', gate: 'bootstrap_gate', text: 'bootstrap context for ' + owner.team, target: 'step', source: 'pact' }],
      meta: { hook: 'session_init', event: 'session.start', adapter: 'dsh' },
    };
  };
}

function makeHarness(t, opts = {}) {
  const fx = opts.fx ?? scratch(t);
  const ctx = fakeCtx();
  const injected = [];
  const calls = [];
  const owner = opts.owner ?? OWNER_B;
  const agent = {
    name: opts.role ?? 'lead',
    session: { id: owner.raw, header: { cwd: fx.project, ...(opts.role === 'teammate' ? { origin: 'subagent' } : {}) } },
    inject(message) { injected.push(message); },
  };
  const worker = opts.worker ?? { resolveProjectMemory: async () => rpcFor(fx, owner) };
  const evaluate = opts.evaluate ?? (async (event) => {
    calls.push(event);
    return { v: 1, directives: [], meta: { hook: 'session_init', event: 'session.start', adapter: 'dsh' } };
  });
  const deps = {
    logger: ctx.logger, home: fx.home, worker, evaluate,
    makeMessage: (text) => ({ role: 'user', content: [{ type: 'text', text }], fixture: true }),
  };
  if (opts.guard) deps.projectMemoryGuard = opts.guard;
  if (opts.resolveProjectMemory) deps.resolveProjectMemory = opts.resolveProjectMemory;
  wire(ctx, normalizeConfig({ mode: 'shadow', enforceGates: [], stateRoot: fx.stateRoot, ...(opts.config ?? {}) }), deps);
  return {
    fx, ctx, agent, injected, calls, worker,
    texts: () => injected.map((m) => m.content[0].text),
    emit: (payload = {}) => ctx.emit('agent/created', { agent, source: 'startup', ...payload }),
  };
}

function warningPayload(warnings, code) {
  const prefix = 'pact-dsh: ' + code + ' ';
  const line = warnings.find((w) => w.startsWith(prefix));
  assert.ok(line, 'expected structured warning ' + code + ' in ' + JSON.stringify(warnings.map((w) => w.slice(0, 160))));
  return JSON.parse(line.slice(prefix.length));
}

test('lead_solo_initializes_and_preserves_host', async (t) => {
  const fx = scratch(t);
  const host = '# Host project memory\n\nHost note before any PACT session.\n';
  const mode = 0o640;
  fs.writeFileSync(fx.target, host, { mode });
  fs.chmodSync(fx.target, mode);
  const calls = [];
  const h = makeHarness(t, { fx, evaluate: upstreamFor(fx, OWNER_B, { calls }) });
  await h.emit();
  assert.equal(calls.length, 1);
  const finalDoc = fs.readFileSync(fx.target, 'utf8');
  assert.ok(finalDoc.startsWith(host), 'host bytes before the managed block are preserved');
  const parsed = guard.parseManagedOwnership(finalDoc);
  assert.equal(parsed.ok, true);
  assert.equal(parsed.team, OWNER_B.team);
  assert.equal(parsed.sessionId, OWNER_B.sid);
  const baseline = JSON.parse(fs.readFileSync(fx.baselinePath, 'utf8'));
  assert.equal(baseline.hash, guard.sha256Hex(finalDoc));
  assert.equal(baseline.path, fx.target);
  assert.equal(baseline.base, fs.realpathSync(fx.project));
  assert.equal(fs.statSync(fx.target).mode & 0o777, mode);
  assert.ok(h.texts().some((text) => text.includes('bootstrap context for ' + OWNER_B.team)));
  assert.equal(h.ctx.warnings.some((w) => w.includes('PACT_PROJECT_MEMORY_CONFLICT')), false);
  assert.equal(h.ctx.warnings.some((w) => w.includes('PACT_PROJECT_MEMORY_GUARD_UNAVAILABLE')), false);
});

test('live_A_then_B_keeps_A_exact_and_B_warned', async (t) => {
  const fx = scratch(t);
  const seed = seedManaged(fx, { owner: OWNER_A, mode: 0o640, extraBaseline: { unrelatedNote: 'keep-me' } });
  const calls = [];
  const h = makeHarness(t, { fx, evaluate: upstreamFor(fx, OWNER_B, { calls, extraBaseline: { upstreamOnly: 'discarded' } }) });
  await h.emit();
  assert.equal(calls.length, 1, 'upstream ran so B artifacts and directives exist');
  const finalDoc = fs.readFileSync(fx.target, 'utf8');
  assert.equal(finalDoc, seed.document, 'A managed block is restored exact and non-managed host bytes are unchanged');
  const parsed = guard.parseManagedOwnership(finalDoc);
  assert.equal(parsed.ok, true);
  assert.equal(parsed.block, seed.block);
  assert.equal(parsed.team, OWNER_A.team);
  assert.equal(parsed.sessionId, OWNER_A.sid);
  const bDir = path.join(fx.sessionsRoot, OWNER_B.sid);
  const bContext = JSON.parse(fs.readFileSync(path.join(bDir, 'pact-session-context.json'), 'utf8'));
  assert.equal(bContext.team_name, OWNER_B.team);
  assert.equal(bContext.session_id, OWNER_B.sid);
  assert.match(fs.readFileSync(path.join(bDir, 'session-journal.jsonl'), 'utf8'), /session_start/);
  const baseline = JSON.parse(fs.readFileSync(fx.baselinePath, 'utf8'));
  assert.equal(baseline.hash, guard.sha256Hex(finalDoc));
  assert.equal(baseline.path, fx.target);
  assert.equal(baseline.base, fs.realpathSync(fx.project));
  assert.equal(baseline.state, 'not_found');
  assert.equal(baseline.count, null);
  assert.equal(baseline.unrelatedNote, 'keep-me');
  assert.equal(baseline.upstreamOnly, 'discarded'); // B's unrelated baseline metadata survives the merge
  assert.equal(fs.statSync(fx.target).mode & 0o777, 0o640);
  assert.equal(fs.statSync(fx.baselinePath).mode & 0o777, 0o600);
  const text = h.texts().find((value) => value.startsWith('PACT_PROJECT_MEMORY_CONFLICT:'));
  assert.ok(text, 'B receives a visible non-destructive conflict notice');
  assert.match(text, new RegExp(OWNER_A.team));
  assert.match(text, new RegExp(OWNER_A.sid));
  assert.match(text, /session directory, journal, context and activation/i);
  assert.match(text, /separate checkout or state root/i);
  assert.ok(h.texts().some((value) => value.includes('bootstrap context for ' + OWNER_B.team)));
  const conflict = warningPayload(h.ctx.warnings, 'PACT_PROJECT_MEMORY_CONFLICT');
  assert.equal(conflict.code, 'PACT_PROJECT_MEMORY_CONFLICT');
  assert.equal(conflict.action, 'preserved_foreign_owner');
  assert.deepEqual(conflict.preservedOwner, { team: OWNER_A.team, sessionId: OWNER_A.sid });
  assert.deepEqual(conflict.currentOwner, { team: OWNER_B.team, sessionId: OWNER_B.sid });
  assert.equal(conflict.bSessionArtifacts, 'preserved');
  assert.equal(h.ctx.warnings.some((w) => w.includes('PACT_PROJECT_MEMORY_RESTORE_FAILED')), false);
});

test('B_then_A_symmetric', async (t) => {
  const fx = scratch(t);
  const seed = seedManaged(fx, { owner: OWNER_B, mode: 0o604 });
  const calls = [];
  const h = makeHarness(t, { fx, owner: OWNER_A, evaluate: upstreamFor(fx, OWNER_A, { calls }) });
  await h.emit();
  assert.equal(calls.length, 1);
  const finalDoc = fs.readFileSync(fx.target, 'utf8');
  assert.equal(finalDoc, seed.document);
  const parsed = guard.parseManagedOwnership(finalDoc);
  assert.equal(parsed.team, OWNER_B.team);
  assert.equal(parsed.sessionId, OWNER_B.sid);
  assert.equal(parsed.block, seed.block);
  assert.equal(fs.statSync(fx.target).mode & 0o777, 0o604);
  const baseline = JSON.parse(fs.readFileSync(fx.baselinePath, 'utf8'));
  assert.equal(baseline.hash, guard.sha256Hex(finalDoc));
  const conflict = warningPayload(h.ctx.warnings, 'PACT_PROJECT_MEMORY_CONFLICT');
  assert.equal(conflict.preservedOwner.team, OWNER_B.team);
  assert.equal(conflict.currentOwner.team, OWNER_A.team);
  assert.ok(h.texts().some((value) => value.includes('bootstrap context for ' + OWNER_A.team)));
  assert.ok(fs.existsSync(path.join(fx.sessionsRoot, OWNER_A.sid, 'session-journal.jsonl')));
});

test('dead_or_ended_takeover_diagnosed', async (t) => {
  for (const mode of ['ended', 'dead']) {
    const fx = scratch(t);
    let seed;
    if (mode === 'ended') {
      seed = seedManaged(fx, { owner: OWNER_A });
      fs.appendFileSync(path.join(seed.sessionDir, 'session-journal.jsonl'), '{"type":"session_end"}\n');
    } else {
      seed = seedManaged(fx, { owner: OWNER_A, live: false });
      const dead = spawnSync(process.execPath, ['-e', '']).pid;
      writeSession(fx, OWNER_A, { processKey: dead + ':gone', journal: '{"type":"session_start"}\n' });
    }
    const calls = [];
    const h = makeHarness(t, { fx, evaluate: upstreamFor(fx, OWNER_B, { calls }) });
    await h.emit();
    assert.equal(calls.length, 1, mode + ' owner allows normal takeover upstream flow');
    const parsed = guard.parseManagedOwnership(fs.readFileSync(fx.target, 'utf8'));
    assert.equal(parsed.team, OWNER_B.team, mode + ' takeover writes B ownership');
    assert.notEqual(parsed.block, seed.block);
    assert.equal(h.ctx.warnings.some((w) => w.includes('PACT_PROJECT_MEMORY_CONFLICT')), false, mode + ' has no conflict warning');
    assert.equal(h.ctx.warnings.some((w) => w.includes('PACT_PROJECT_MEMORY_GUARD_UNAVAILABLE')), false);
    assert.equal(JSON.parse(fs.readFileSync(fx.baselinePath, 'utf8')).hash, guard.sha256Hex(fs.readFileSync(fx.target, 'utf8')));
  }
});

test('resolver_or_lock_failure_no_unguarded_write', async (t) => {
  const cases = [
    { name: 'resolver typed error', setup: () => ({ worker: { resolveProjectMemory: async () => ({ type: 'resolve_project_memory', status: 'error', ok: false, code: 'resolver_unavailable', error: 'unavailable', message: 'resolver unavailable' }) } }) },
    { name: 'resolver throws', setup: () => ({ worker: { resolveProjectMemory: async () => { throw new Error('rpc socket closed'); } } }) },
    { name: 'lock timeout', setup: (fx) => ({ guard: { ...guard, acquireOwnershipLock: () => ({ ok: false, code: 'PROJECT_MEMORY_LOCK_TIMEOUT', reason: 'held by live startup', attempts: 7 }) } }), cause: 'PROJECT_MEMORY_LOCK_TIMEOUT' },
    { name: 'unsafe target', setup: (fx) => ({ worker: { resolveProjectMemory: async () => { const rpc = rpcFor(fx); rpc.target.path = path.join(fx.home, 'CLAUDE.md'); rpc.target.realpath = rpc.target.path; return rpc; } } }), cause: 'user_global_document_refused' },
  ];
  for (const entry of cases) {
    const fx = scratch(t);
    const seed = seedManaged(fx, { owner: OWNER_A });
    const beforeBaseline = fs.readFileSync(fx.baselinePath, 'utf8');
    const calls = [];
    const opts = { fx, evaluate: upstreamFor(fx, OWNER_B, { calls }), ...entry.setup(fx) };
    const h = makeHarness(t, opts);
    await h.emit();
    assert.equal(calls.length, 0, entry.name + ': mutating upstream is skipped');
    assert.equal(fs.readFileSync(fx.target, 'utf8'), seed.document, entry.name + ': project memory unchanged');
    assert.equal(fs.readFileSync(fx.baselinePath, 'utf8'), beforeBaseline, entry.name + ': baseline unchanged');
    const payload = warningPayload(h.ctx.warnings, 'PACT_PROJECT_MEMORY_GUARD_UNAVAILABLE');
    assert.equal(payload.code, 'PACT_PROJECT_MEMORY_GUARD_UNAVAILABLE');
    assert.equal(payload.upstreamHookSkipped, true);
    assert.equal(payload.projectMemoryChanged, false);
    if (entry.cause) assert.equal(payload.cause, entry.cause, entry.name + ': cause');
    const notice = h.texts().find((value) => value.startsWith('PACT_PROJECT_MEMORY_GUARD_UNAVAILABLE'));
    assert.ok(notice, entry.name + ': visible guard-unavailable notice');
    assert.match(notice, /skipped/i);
    assert.equal(h.ctx.warnings.some((w) => w.includes('PACT_PROJECT_MEMORY_CONFLICT')), false);
  }
});

test('concurrent_host_edit_outside_markers_preserved', async (t) => {
  const fx = scratch(t);
  const seed = seedManaged(fx, { owner: OWNER_A, mode: 0o660 });
  const concurrent = '\n## Concurrent host edit\nAdded outside markers while B startup ran.\n';
  let sawB = false;
  const upstream = upstreamFor(fx, OWNER_B, {
    afterWrite: ({ updated }) => {
      const withEdit = updated + concurrent;
      fs.appendFileSync(fx.target, concurrent);
      assert.notEqual(withEdit, seed.document);
      sawB = true;
    },
  });
  const h = makeHarness(t, { fx, evaluate: upstream });
  await h.emit();
  assert.equal(sawB, true);
  const finalDoc = fs.readFileSync(fx.target, 'utf8');
  const expected = seed.document + concurrent;
  assert.equal(finalDoc, expected, 'latest non-managed host bytes written during upstream survive alongside A exact block');
  assert.equal(guard.parseManagedOwnership(finalDoc).block, seed.block);
  assert.equal(fs.statSync(fx.target).mode & 0o777, 0o660);
  const baseline = JSON.parse(fs.readFileSync(fx.baselinePath, 'utf8'));
  assert.equal(baseline.hash, guard.sha256Hex(finalDoc));
  assert.equal(baseline.hash, guard.sha256Hex(expected));
  warningPayload(h.ctx.warnings, 'PACT_PROJECT_MEMORY_CONFLICT');
});

test('restore_fault_surfaced_not_silent', async (t) => {
  const fx = scratch(t);
  seedManaged(fx, { owner: OWNER_A });
  const calls = [];
  const realUpstream = upstreamFor(fx, OWNER_B, { calls });
  const h = makeHarness(t, {
    fx,
    guard: {
      ...guard,
      mergeOwnership(input) {
        const merged = guard.mergeOwnership(input);
        return { ...merged, baseline: { ...merged.baseline, hash: '0'.repeat(64) } };
      },
    },
    evaluate: realUpstream,
  });
  await h.emit();
  assert.equal(calls.length, 1);
  const finalDoc = fs.readFileSync(fx.target, 'utf8');
  const parsed = guard.parseManagedOwnership(finalDoc);
  assert.equal(parsed.ok, true);
  assert.equal(parsed.team, OWNER_B.team, 'no whole old document snapshot is restored after a failed merge check');
  assert.equal(JSON.parse(fs.readFileSync(fx.baselinePath, 'utf8')).hash, guard.sha256Hex(finalDoc));
  const failure = warningPayload(h.ctx.warnings, 'PACT_PROJECT_MEMORY_RESTORE_FAILED');
  assert.equal(failure.code, 'PACT_PROJECT_MEMORY_RESTORE_FAILED');
  assert.equal(failure.restored, false);
  assert.equal(failure.reasonCode, 'baseline_incoherent');
  assert.equal(failure.preservedOwner.team, OWNER_A.team);
  const notice = h.texts().find((value) => value.startsWith('PACT_PROJECT_MEMORY_RESTORE_FAILED'));
  assert.ok(notice);
  assert.match(notice, /baseline_incoherent/);
  assert.equal(h.texts().some((value) => value.startsWith('PACT_PROJECT_MEMORY_CONFLICT')), false);
});

test('next_prompt_baseline_no_stale_alarm', async (t) => {
  const fx = scratch(t);
  const seed = seedManaged(fx, { owner: OWNER_A });
  const h = makeHarness(t, { fx, evaluate: upstreamFor(fx, OWNER_B) });
  await h.emit();
  assert.equal(fs.readFileSync(fx.target, 'utf8'), seed.document);
  const baselineBefore = fs.readFileSync(fx.baselinePath, 'utf8');
  const script = [
    'import json, os, sys',
    'from shared.claude_md_drift import drift_advisory',
    'sid = sys.argv[1]',
    'frame = {"hook_event_name": "UserPromptSubmit", "agent_type": "pact-orchestrator", "session_id": sid}',
    'print(json.dumps({"advisory": drift_advisory(frame)}))',
  ].join('\n');
  const env = {
    ...process.env, PYTHONPATH: path.join(PLUGIN, 'hooks'), PYTHONDONTWRITEBYTECODE: '1',
    CLAUDE_CONFIG_DIR: fx.stateRoot, CLAUDE_PROJECT_DIR: fx.project, PACT_PLUGIN_ROOT: PLUGIN,
  };
  delete env.PACT_CONTEXT_FILE;
  const run = spawnSync('python3', ['-c', script, OWNER_A.sid], { cwd: fx.project, env, encoding: 'utf8', timeout: 15000 });
  assert.equal(run.status, 0, 'pinned drift check runs: ' + run.stderr);
  const line = run.stdout.trim().split('\n').pop();
  const result = JSON.parse(line);
  assert.equal(result.advisory, null, 'coherent restored baseline produces no stale next-prompt alarm');
  assert.equal(fs.readFileSync(fx.baselinePath, 'utf8'), baselineBefore, 'unchanged baseline is not rewritten by the next prompt');
});

test('non_lead_never_runs_ownership_guard', async (t) => {
  const fx = scratch(t);
  fs.writeFileSync(fx.target, '# Host only\n');
  let resolverCalls = 0;
  const h = makeHarness(t, {
    fx,
    role: 'teammate',
    worker: { resolveProjectMemory: async () => { resolverCalls += 1; return rpcFor(fx); } },
  });
  await h.emit();
  assert.equal(resolverCalls, 0);
  assert.equal(h.ctx.warnings.some((w) => w.includes('PACT_PROJECT_MEMORY')), false);
});

test('malformed_managed_owner_is_preserved_and_guard_unavailable', async (t) => {
  const fx = scratch(t);
  const malformed = '# Host\n\n<!-- SESSION_START -->\nthis block is malformed and must not be rewritten\n';
  fs.writeFileSync(fx.target, malformed, { mode: 0o640 });
  fs.chmodSync(fx.target, 0o640);
  const calls = [];
  const h = makeHarness(t, { fx, evaluate: upstreamFor(fx, OWNER_B, { calls }) });
  await h.emit();
  assert.equal(calls.length, 0);
  assert.equal(fs.readFileSync(fx.target, 'utf8'), malformed);
  assert.equal(fs.statSync(fx.target).mode & 0o777, 0o640);
  assert.equal(fs.existsSync(fx.baselinePath), false);
  const payload = warningPayload(h.ctx.warnings, 'PACT_PROJECT_MEMORY_GUARD_UNAVAILABLE');
  assert.equal(payload.upstreamHookSkipped, true);
});

test('real_resolver_rpc_drives_solo_guard_and_records_baseline', async (t) => {
  const fx = scratch(t);
  const host = '# Host real resolver\n';
  fs.writeFileSync(fx.target, host, { mode: 0o640 });
  fs.chmodSync(fx.target, 0o640);
  const worker = new HarnessWorker({
    python: 'python3', pluginRoot: PLUGIN, stateRoot: fx.stateRoot,
    env: { ...process.env, PYTHONPATH: PY_SRC, PACT_PLUGIN_ROOT: PLUGIN }, timeoutMs: 30000,
  });
  t.after(() => worker.stop());
  const rpc = await worker.resolveProjectMemory({ cwd: fx.project, projectDir: fx.project, sessionId: OWNER_B.sid, stateRoot: fx.stateRoot, teamName: OWNER_B.team });
  assert.equal(rpc.status, 'ok', JSON.stringify(rpc));
  assert.equal(rpc.ok, true);
  assert.equal(rpc.type, 'resolve_project_memory');
  assert.equal(rpc.target.path, fx.target);
  assert.equal(rpc.target.base, fs.realpathSync(fx.project));
  assert.equal(path.basename(rpc.baselinePath), 'claude-md-baseline.json');
  assert.equal(rpc.resolverSource.function, 'resolve_managed_document');
  const knownRpc = { ...rpc, baselinePath: fx.baselinePath };
  const h = makeHarness(t, { fx, worker: { resolveProjectMemory: async (request) => { assert.equal(request.stateRoot, fx.stateRoot); return knownRpc; } }, evaluate: upstreamFor(fx, OWNER_B) });
  await h.emit();
  const finalDoc = fs.readFileSync(fx.target, 'utf8');
  assert.ok(finalDoc.startsWith(host));
  const parsed = guard.parseManagedOwnership(finalDoc);
  assert.equal(parsed.ok, true);
  assert.equal(parsed.team, OWNER_B.team);
  const baseline = JSON.parse(fs.readFileSync(fx.baselinePath, 'utf8'));
  assert.equal(baseline.base, rpc.target.base);
  assert.equal(baseline.path, rpc.target.path);
  assert.equal(baseline.hash, guard.sha256Hex(finalDoc));
  assert.equal(h.ctx.warnings.some((w) => w.includes('PACT_PROJECT_MEMORY_GUARD_UNAVAILABLE')), false);
  await worker.stop();
});

test('real_two_process_startups_one_coherent_owner', async (t) => {
  const fx = scratch(t);
  const host = '# Shared host memory\n\nConcurrent startup fixture.\n';
  fs.writeFileSync(fx.target, host, { mode: 0o640 });
  fs.chmodSync(fx.target, 0o640);
  const coord = path.join(fx.root, 'coord');
  fs.mkdirSync(coord, { mode: 0o700 });
  const releaseFile = path.join(coord, 'release');
  const childScript = path.join(coord, 'child.mjs');
  const indexUrl = pathToFileURL(path.join(REPO, 'adapters', 'dsh', 'index.js')).href;
  const workerUrl = pathToFileURL(path.join(REPO, 'adapters', 'dsh', 'lib', 'worker.js')).href;
  const guardUrl = pathToFileURL(path.join(REPO, 'adapters', 'dsh', 'lib', 'project-memory-guard.js')).href;
  fs.writeFileSync(childScript, [
    "import fs from 'node:fs';",
    "import path from 'node:path';",
    "import { normalizeConfig, wire } from " + JSON.stringify(indexUrl) + ";",
    "import { HarnessWorker } from " + JSON.stringify(workerUrl) + ";",
    "import * as guard from " + JSON.stringify(guardUrl) + ";",
    'const cfg = JSON.parse(process.argv[2]);',
    'const tick = String.fromCharCode(96);',
    'const NL = String.fromCharCode(10);',
    'const keepAlive = setInterval(() => {}, 1000);',
    'let worker = null;',
    'try {',
    '  worker = new HarnessWorker({ python: "python3", pluginRoot: cfg.plugin, stateRoot: cfg.stateRoot, env: { ...process.env, PYTHONPATH: cfg.pySrc, PACT_PLUGIN_ROOT: cfg.plugin }, timeoutMs: 30000 });',
    '  const sessionId = cfg.owner.sid;',
    '  const rpc = await worker.resolveProjectMemory({ cwd: cfg.project, projectDir: cfg.project, sessionId, stateRoot: cfg.stateRoot, teamName: cfg.owner.team });',
    '  if (!rpc || rpc.status !== "ok" || rpc.ok !== true) throw new Error("resolver failed: " + JSON.stringify(rpc));',
    '  await worker.stop(); worker = null;',
    '  const sessionsRoot = path.dirname(rpc.baselinePath);',
    '  const sessionDir = path.join(sessionsRoot, sessionId);',
    '  const block = ["<!-- SESSION_START -->", "## Current Session", "<!-- Auto-managed by session_init hook. Overwritten each session. -->", "- Resume: " + tick + "claude --agent PACT:pact-orchestrator --resume " + sessionId + tick, "- Team: " + tick + cfg.owner.team + tick, "- Session dir: " + tick + sessionDir + tick, "- Plugin root: " + tick + cfg.plugin + tick, "- Started: 2026-12-17T02:00:00.000Z", "<!-- SESSION_END -->"].join(NL);',
    '  const listeners = new Map(); let injected = []; let upstreamCalls = 0; const warnings = [];',
    '  const logger = { info() {}, error() {}, warn(m) { warnings.push(String(m)); } };',
    '  const ctx = { logger, get() { return undefined; }, on(ev, fn) { if (!listeners.has(ev)) listeners.set(ev, []); listeners.get(ev).push(fn); return () => {}; }, async emit(ev, ...args) { const out = []; for (const fn of (listeners.get(ev) || [])) out.push(await fn(...args)); return out; } };',
    '  const agent = { name: "lead", session: { id: "session-" + sessionId, header: { cwd: cfg.project } }, inject(message) { injected.push(message); } };',
    '  const evaluate = async () => {',
    '    upstreamCalls += 1;',
    '    fs.mkdirSync(sessionDir, { recursive: true, mode: 0o700 });',
    '    const observed = guard.observeProcessStartToken(process.pid); if (!observed.ok) throw new Error("child start observation failed: " + JSON.stringify(observed));',
    '    fs.writeFileSync(path.join(sessionDir, "pact-session-context.json"), JSON.stringify({ team_name: cfg.owner.team, session_id: sessionId, project_dir: cfg.project, process_key: process.pid + ":" + observed.startText }));',
    '    fs.writeFileSync(path.join(sessionDir, "session-journal.jsonl"), JSON.stringify({ type: "session_start" }) + NL);',
    '    const existing = fs.existsSync(rpc.target.path) ? fs.readFileSync(rpc.target.path, "utf8") : "";',
    '    const parsed = guard.parseManagedOwnership(existing);',
    '    const updated = parsed.ok ? parsed.before + block + parsed.after : existing + (existing && !existing.endsWith(NL) ? NL : "") + (existing ? NL : "") + block + NL;',
    '    fs.writeFileSync(rpc.target.path, updated, "utf8");',
    '    const baseline = guard.computeBaseline({ document: updated, base: rpc.target.base, path: rpc.target.path, prior: { count: null, state: "not_found" } });',
    '    fs.mkdirSync(path.dirname(rpc.baselinePath), { recursive: true, mode: 0o700 });',
    '    fs.writeFileSync(rpc.baselinePath, JSON.stringify(baseline) + NL, { mode: 0o600 });',
    '    return { v: 1, directives: [{ kind: "inject", gate: "bootstrap_gate", text: "bootstrap context for " + cfg.owner.team, target: "step", source: "pact" }], meta: { hook: "session_init", event: "session.start", adapter: "dsh" } };',
    '  };',
    '  wire(ctx, normalizeConfig({ mode: "shadow", enforceGates: [], stateRoot: cfg.stateRoot }), { logger, home: cfg.home, worker: { resolveProjectMemory: async () => rpc }, evaluate, makeMessage: (text) => ({ role: "user", content: [{ type: "text", text }] }) });',
    '  await ctx.emit("agent/created", { agent, source: "startup" });',
    '  clearInterval(keepAlive);',
    '  fs.writeFileSync(cfg.marker, JSON.stringify({ ok: true, pid: process.pid, upstreamCalls, block, sessionDir, injected: injected.map((m) => m.content[0].text), warnings }));',
    '  const started = Date.now(); while (!fs.existsSync(cfg.release)) { if (Date.now() - started > 25000) throw new Error("release timeout"); await new Promise((r) => setTimeout(r, 25)); }',
    '  process.exit(0);',
    '} catch (error) {',
    '  clearInterval(keepAlive);',
    '  try { if (worker) await worker.stop(); } catch {}',
    '  try { fs.writeFileSync(cfg.marker, JSON.stringify({ ok: false, error: String(error && error.stack || error) })); } catch {}',
    '  process.exit(1);',
    '}',
  ].join('\n'));
  const { spawn } = await import('node:child_process');
  const children = [];
  const childEnv = { ...process.env, PYTHONPATH: PY_SRC, PACT_PLUGIN_ROOT: PLUGIN };
  for (const owner of [OWNER_A, OWNER_B]) {
    const marker = path.join(coord, owner.sid + '.json');
    const child = spawn(process.execPath, [childScript, JSON.stringify({
      project: fx.project, stateRoot: fx.stateRoot, home: fx.home, plugin: PLUGIN, pySrc: PY_SRC,
      owner, marker, release: releaseFile,
    })], { cwd: fx.project, env: childEnv, stdio: ['ignore', 'pipe', 'pipe'] });
    let stderr = '';
    child.stderr.on('data', (d) => { stderr += String(d); });
    const exited = new Promise((resolve) => child.on('exit', (code, signal) => resolve({ code, signal, stderr })));
    children.push({ owner, marker, child, exited });
  }
  t.after(() => { for (const c of children) { try { c.child.kill('SIGKILL'); } catch {} } });
  const waitFor = async (predicate, timeoutMs = 30000) => {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      if (predicate()) return true;
      await new Promise((r) => setTimeout(r, 30));
    }
    return false;
  };
  try {
    const reached = await waitFor(() => children.every((c) => fs.existsSync(c.marker)));
    if (!reached) {
      const diagnostics = children.map((c) => ({ sid: c.owner.sid, exitCode: c.child.exitCode, marker: fs.existsSync(c.marker) ? fs.readFileSync(c.marker, 'utf8') : null, stderr: c.stderr }));
      assert.fail('child startups did not reach marker: ' + JSON.stringify(diagnostics));
    }
    const results = children.map((c) => JSON.parse(fs.readFileSync(c.marker, 'utf8')));
    fs.writeFileSync(releaseFile, 'go');
    const exits = await Promise.all(children.map((c) => c.exited));
    for (const [i, result] of results.entries()) assert.equal(result.ok, true, JSON.stringify(result));
    for (const exit of exits) assert.equal(exit.code, 0, exit.stderr);
    assert.equal(results.every((r) => r.upstreamCalls === 1), true, 'both real processes ran upstream under the cross-process lock: ' + JSON.stringify(results.map((r) => ({ upstreamCalls: r.upstreamCalls, warnings: r.warnings }))));
    const conflicted = results.filter((r) => r.warnings.some((w) => w.startsWith('pact-dsh: PACT_PROJECT_MEMORY_CONFLICT ')));
    assert.equal(conflicted.length, 1, 'exactly one starter observed the live winner and preserved it: ' + JSON.stringify(results.map((r) => ({ upstreamCalls: r.upstreamCalls, warnings: r.warnings }))));
    const winner = results.find((r) => r !== conflicted[0]);
    const finalDoc = fs.readFileSync(fx.target, 'utf8');
    assert.ok(finalDoc.startsWith(host), 'host prefix survives both startups');
    const parsed = guard.parseManagedOwnership(finalDoc);
    assert.equal(parsed.ok, true, 'one coherent managed owner block');
    assert.equal(finalDoc.split('<!-- SESSION_START -->').length, 2, 'exactly one managed block in the final document');
    assert.equal(parsed.block, winner.block, 'the lock winner remains the exact final owner');
    const baseline = JSON.parse(fs.readFileSync(fx.baselinePath, 'utf8'));
    assert.equal(baseline.hash, guard.sha256Hex(finalDoc), 'baseline hash matches the one coherent final document');
    assert.equal(baseline.path, fx.target);
    assert.equal(baseline.base, fs.realpathSync(fx.project));
    assert.equal(guard.parseManagedOwnership(finalDoc).team, winner.block.match(/- Team: \x60([^\x60]+)\x60/)[1]);
    assert.ok(finalDoc.includes(winner.sessionDir), 'winner block names its real session dir');
  } finally {
    try { fs.writeFileSync(releaseFile, 'go'); } catch {}
    for (const c of children) { try { c.child.kill('SIGKILL'); } catch {} }
  }
});

test('real_pinned_resolver_paired_checkouts_share_foreign_owner_evidence', async (t) => {
  // Two distinct project roots resolved by the real pinned Python resolver
  // produce sibling per-slug session directories under one shared container.
  // The foreign managed owner lives only in checkout A's slug; B must find it.
  for (const mode of ['ended', 'live']) {
    const fx = scratch(t);
    const projectB = path.join(fx.root, 'checkout-b');
    fs.mkdirSync(path.join(projectB, '.claude'), { recursive: true });
    const worker = new HarnessWorker({
      python: 'python3', pluginRoot: PLUGIN, stateRoot: fx.stateRoot,
      env: { ...process.env, PYTHONPATH: PY_SRC, PACT_PLUGIN_ROOT: PLUGIN }, timeoutMs: 30000,
    });
    t.after(() => worker.stop());
    try {
      const rpcA = await worker.resolveProjectMemory({ cwd: fx.project, projectDir: fx.project, sessionId: OWNER_A.sid, stateRoot: fx.stateRoot, teamName: OWNER_A.team });
      let rpcB = await worker.resolveProjectMemory({ cwd: projectB, projectDir: projectB, sessionId: OWNER_B.sid, stateRoot: fx.stateRoot, teamName: OWNER_B.team });
      assert.equal(rpcA.status, 'ok', JSON.stringify(rpcA));
      assert.equal(rpcB.status, 'ok', JSON.stringify(rpcB));
      const sessionsA = path.dirname(rpcA.baselinePath);
      const sessionsB = path.dirname(rpcB.baselinePath);
      assert.notEqual(sessionsA, sessionsB, mode + ': paired checkouts have distinct per-slug roots');
      assert.equal(path.dirname(sessionsA), path.dirname(sessionsB), mode + ': paired checkouts share one sessions container');
      assert.equal(path.basename(rpcA.baselinePath), 'claude-md-baseline.json');
      assert.equal(path.basename(rpcB.baselinePath), 'claude-md-baseline.json');
      const sessionDirA = path.join(sessionsA, OWNER_A.sid);
      assert.equal(path.resolve(rpcA.sessionDir), sessionDirA);
      fs.mkdirSync(sessionDirA, { recursive: true, mode: 0o700 });
      fs.writeFileSync(path.join(sessionDirA, 'pact-session-context.json'), JSON.stringify({
        team_name: OWNER_A.team, session_id: OWNER_A.sid, project_dir: fs.realpathSync(fx.project),
        started_at: '2026-12-17T00:00:00Z', process_key: liveProcessKey(),
      }));
      fs.writeFileSync(path.join(sessionDirA, 'session-journal.jsonl'), mode === 'ended'
        ? '{"type":"session_start"}\n{"type":"session_end"}\n'
        : '{"type":"session_start"}\n');
      const hostPrefix = '# Paired checkout host memory\n\nHost note before the managed block.\n';
      const hostSuffix = '\nHost-owned trailing note.\n';
      const blockA = makeBlock({ owner: OWNER_A, sessionDir: sessionDirA });
      const initialDoc = hostPrefix + blockA + hostSuffix;
      fs.writeFileSync(rpcB.target.path, initialDoc, { mode: 0o640 });
      fs.chmodSync(rpcB.target.path, 0o640);
      const initialBaseline = guard.computeBaseline({ document: initialDoc, base: rpcB.target.base, path: rpcB.target.path, prior: { count: null, state: 'not_found' } });
      fs.mkdirSync(path.dirname(rpcB.baselinePath), { recursive: true, mode: 0o700 });
      fs.writeFileSync(rpcB.baselinePath, JSON.stringify(initialBaseline) + '\n', { mode: 0o600 });
      fs.chmodSync(rpcB.baselinePath, 0o600);
      // Resolve again after the foreign document exists: this is the real
      // startup RPC result the guard sees (exists:true for checkout B).
      rpcB = await worker.resolveProjectMemory({ cwd: projectB, projectDir: projectB, sessionId: OWNER_B.sid, stateRoot: fx.stateRoot, teamName: OWNER_B.team });
      assert.equal(rpcB.status, 'ok', JSON.stringify(rpcB));
      assert.equal(rpcB.target.exists, true, mode + ': resolver reports the seeded document exists');
      assert.equal(path.dirname(rpcB.baselinePath), sessionsB);
      assert.equal(fs.existsSync(rpcA.target.path), false, mode + ': checkout A document was never created by the resolver');
      const fxB = { ...fx, project: projectB, target: rpcB.target.path, sessionsRoot: sessionsB, baselinePath: rpcB.baselinePath };
      const calls = [];
      let observedRequest = null;
      const h = makeHarness(t, {
        fx: fxB, owner: OWNER_B,
        worker: { resolveProjectMemory: async (request) => { observedRequest = request; return rpcB; } },
        evaluate: upstreamFor(fxB, OWNER_B, { calls }),
      });
      await h.emit();
      assert.equal(observedRequest.projectDir, projectB, mode + ': guard RPC used the trusted checkout B root');
      assert.equal(calls.length, 1, mode + ': upstream ran once warnings=' + JSON.stringify(h.ctx.warnings) + ' texts=' + JSON.stringify(h.texts()));
      const finalDoc = fs.readFileSync(rpcB.target.path, 'utf8');
      const parsed = guard.parseManagedOwnership(finalDoc);
      assert.equal(parsed.ok, true);
      const baseline = JSON.parse(fs.readFileSync(rpcB.baselinePath, 'utf8'));
      assert.equal(baseline.hash, guard.sha256Hex(finalDoc));
      assert.equal(baseline.path, rpcB.target.path);
      assert.equal(baseline.base, rpcB.target.base);
      if (mode === 'ended') {
        // The alive-PID owner's terminal journal lives in the OTHER slug root.
        // Cross-slug evidence allows normal takeover; nothing is preserved as foreign.
        assert.equal(parsed.team, OWNER_B.team, JSON.stringify(parsed.metadata));
        assert.equal(parsed.sessionId, OWNER_B.sid);
        assert.ok(finalDoc.startsWith(hostPrefix) && finalDoc.endsWith(hostSuffix));
        assert.equal(h.ctx.warnings.some((w) => w.includes('PACT_PROJECT_MEMORY_CONFLICT')), false, JSON.stringify(h.ctx.warnings));
        assert.equal(h.ctx.warnings.some((w) => w.includes('PACT_PROJECT_MEMORY_GUARD_UNAVAILABLE')), false, JSON.stringify(h.ctx.warnings));
        assert.ok(h.texts().some((text) => text.includes('bootstrap context for ' + OWNER_B.team)));
        assert.ok(fs.existsSync(path.join(sessionsB, OWNER_B.sid, 'pact-session-context.json')));
        assert.equal(JSON.parse(fs.readFileSync(path.join(sessionDirA, 'pact-session-context.json'), 'utf8')).session_id, OWNER_A.sid);
      } else {
        // The open live owner in the other slug is discovered and preserved.
        assert.equal(finalDoc, initialDoc, 'A exact block and all host bytes survive B startup');
        assert.equal(parsed.block, blockA);
        assert.equal(parsed.team, OWNER_A.team);
        assert.equal(parsed.sessionId, OWNER_A.sid);
        const conflict = warningPayload(h.ctx.warnings, 'PACT_PROJECT_MEMORY_CONFLICT');
        assert.equal(conflict.action, 'preserved_foreign_owner');
        assert.deepEqual(conflict.preservedOwner, { team: OWNER_A.team, sessionId: OWNER_A.sid });
        assert.ok(fs.existsSync(path.join(sessionsB, OWNER_B.sid, 'session-journal.jsonl')), 'B artifacts were still produced under the lock');
      }
    } finally {
      await worker.stop();
    }
  }
});

test('forged_resolver_baseline_claims_cannot_overwrite_document_artifacts_or_baseline', async (t) => {
  const cases = [
    {
      name: 'project document masquerading as baseline', expectedReason: 'baseline_path_invalid',
      forge: (fx, rpc) => { rpc.baselinePath = fx.target; },
      watch: (fx) => [fx.target],
    },
    {
      name: 'unrelated task artifact', expectedReason: 'baseline_path_invalid',
      forge: (fx, rpc) => { rpc.baselinePath = path.join(fx.stateRoot, 'tasks', 'other-team', 'task-99.json'); },
      watch: (fx) => [path.join(fx.stateRoot, 'tasks', 'other-team', 'task-99.json')],
    },
    {
      name: 'sibling project baseline', expectedReason: 'baseline_path_mismatch',
      forge: (fx, rpc) => { rpc.baselinePath = path.join(fx.stateRoot, 'pact-sessions', 'other-project', 'claude-md-baseline.json'); },
      watch: (fx) => [path.join(fx.stateRoot, 'pact-sessions', 'other-project', 'claude-md-baseline.json')],
    },
    {
      name: 'traversal spelling of baseline', expectedReason: 'baseline_path_invalid',
      forge: (fx, rpc) => { rpc.baselinePath = fx.baselinePath.replace(/claude-md-baseline\.json$/, '../project/claude-md-baseline.json'); },
      watch: () => [],
    },
  ];
  for (const entry of cases) {
    const fx = scratch(t);
    const seed = seedManaged(fx, { owner: OWNER_A, mode: 0o640 });
    const baselineBefore = fs.readFileSync(fx.baselinePath, 'utf8');
    const watched = entry.watch(fx).map((artifact) => {
      fs.mkdirSync(path.dirname(artifact), { recursive: true, mode: 0o700 });
      if (!fs.existsSync(artifact)) fs.writeFileSync(artifact, '{"hostArtifact":"keep-bytes"}\n', { mode: 0o640 });
      return { artifact, bytes: fs.readFileSync(artifact), mode: fs.statSync(artifact).mode & 0o777 };
    });
    // For the sibling case ensure the forged target is an existing victim baseline file.
    if (entry.name === 'sibling project baseline') {
      const artifact = watched[0].artifact;
      fs.writeFileSync(artifact, watched[0].bytes, { mode: 0o640 });
      watched[0] = { artifact, bytes: fs.readFileSync(artifact), mode: fs.statSync(artifact).mode & 0o777 };
    }
    const calls = [];
    const h = makeHarness(t, {
      fx,
      worker: { resolveProjectMemory: async () => { const rpc = rpcFor(fx, OWNER_B); entry.forge(fx, rpc); return rpc; } },
      evaluate: upstreamFor(fx, OWNER_B, { calls }),
    });
    await h.emit();
    assert.equal(calls.length, 0, entry.name + ': ownership-mutating upstream skipped');
    assert.equal(fs.readFileSync(fx.target, 'utf8'), seed.document, entry.name + ': managed document untouched');
    assert.equal(fs.readFileSync(fx.baselinePath, 'utf8'), baselineBefore, entry.name + ': canonical baseline untouched');
    assert.equal(fs.statSync(fx.target).mode & 0o777, 0o640, entry.name + ': document mode untouched');
    for (const { artifact, bytes, mode } of watched) {
      assert.deepEqual(fs.readFileSync(artifact), bytes, entry.name + ': ' + artifact + ' untouched');
      assert.equal(fs.statSync(artifact).mode & 0o777, mode, entry.name + ': victim mode untouched');
    }
    assert.deepEqual(fs.existsSync(path.join(fx.sessionsRoot, OWNER_B.sid)), false, entry.name + ': no B session artifact written');
    const lockDir = path.join(fs.realpathSync(fx.stateRoot), 'project-memory-locks');
    assert.equal(fs.existsSync(lockDir), false, entry.name + ': refused before any lock directory or lock was created');
    const payload = warningPayload(h.ctx.warnings, 'PACT_PROJECT_MEMORY_GUARD_UNAVAILABLE');
    assert.equal(payload.cause, entry.expectedReason, entry.name + ': ' + JSON.stringify(payload));
    assert.equal(payload.upstreamHookSkipped, true);
    assert.equal(payload.projectMemoryChanged, false);
    assert.equal('diagnostic' in payload, false);
    const notice = h.texts().find((value) => value.startsWith('PACT_PROJECT_MEMORY_GUARD_UNAVAILABLE'));
    assert.ok(notice, entry.name + ': visible warning notice');
    assert.match(notice, new RegExp(entry.expectedReason));
    assert.equal(h.ctx.warnings.some((w) => w.includes('PACT_PROJECT_MEMORY_CONFLICT')), false);
  }
  // A symlinked canonical baseline is refused before lock/read; victim and link stay intact.
  const fx = scratch(t);
  const seed = seedManaged(fx, { owner: OWNER_A });
  const victim = path.join(fx.root, 'forged-baseline-victim.json');
  const victimBytes = '{"victim":"baseline"}\n';
  fs.writeFileSync(victim, victimBytes, { mode: 0o644 });
  fs.unlinkSync(fx.baselinePath);
  fs.symlinkSync(victim, fx.baselinePath);
  const calls = [];
  const h = makeHarness(t, { fx, evaluate: upstreamFor(fx, OWNER_B, { calls }) });
  await h.emit();
  assert.equal(calls.length, 0);
  assert.equal(fs.readFileSync(fx.target, 'utf8'), seed.document);
  assert.equal(fs.readFileSync(victim, 'utf8'), victimBytes);
  assert.equal(fs.lstatSync(fx.baselinePath).isSymbolicLink(), true);
  const refused = warningPayload(h.ctx.warnings, 'PACT_PROJECT_MEMORY_GUARD_UNAVAILABLE');
  assert.equal(refused.cause, 'baseline_symlink_refused');
  assert.equal(refused.projectMemoryChanged, false);
});

test('orphan_reclaim_guard_blocks_with_bounded_manual_diagnostic_then_operator_recovery_succeeds', async (t) => {
  const fx = scratch(t);
  const seed = seedManaged(fx, { owner: OWNER_A, mode: 0o640 });
  const baselineBefore = fs.readFileSync(fx.baselinePath, 'utf8');
  const canonicalTarget = fs.realpathSync(fx.target);
  const canonicalState = fs.realpathSync(fx.stateRoot);
  const lockDir = path.join(canonicalState, 'project-memory-locks');
  fs.mkdirSync(lockDir, { recursive: true, mode: 0o700 });
  fs.chmodSync(lockDir, 0o700);
  const lockFile = path.join(lockDir, crypto.createHash('sha256').update(canonicalTarget, 'utf8').digest('hex') + '.lock');
  const dead = spawnSync(process.execPath, ['-e', '']);
  assert.equal(dead.status, 0);
  const privateDeadToken = 'dead-owner-token-must-not-leak';
  const deadBytes = JSON.stringify({
    token: privateDeadToken, pid: dead.pid, start: 'previous-process-start', identityKind: 'process-start',
    targetPath: canonicalTarget, createdAt: '2026-01-01T00:00:00.000Z',
  }) + '\n';
  fs.writeFileSync(lockFile, deadBytes, { mode: 0o600 });
  const orphanGuard = lockFile + '.reclaim';
  fs.writeFileSync(orphanGuard, '', { mode: 0o600 });
  const boundedGuard = {
    ...guard,
    acquireOwnershipLock: (args) => guard.acquireOwnershipLock({ ...args, timeoutMs: 240, pollMs: 20 }),
  };
  const calls = [];
  const h = makeHarness(t, { fx, guard: boundedGuard, evaluate: upstreamFor(fx, OWNER_B, { calls }) });
  await h.emit();
  assert.equal(calls.length, 0, 'mutating upstream skipped while reclaim guard is unproven');
  assert.equal(fs.readFileSync(fx.target, 'utf8'), seed.document, 'managed document untouched');
  assert.equal(fs.readFileSync(fx.baselinePath, 'utf8'), baselineBefore, 'baseline untouched');
  assert.equal(fs.readFileSync(lockFile, 'utf8'), deadBytes, 'stale lock bytes and owner token preserved');
  assert.equal(fs.existsSync(orphanGuard), true, 'unknown reclaim guard preserved');
  assert.equal(fs.statSync(orphanGuard).mode & 0o777, 0o600);
  assert.equal(fs.readFileSync(orphanGuard, 'utf8'), '', 'guard not tampered with');
  assert.deepEqual(fs.readdirSync(lockDir).sort(), [path.basename(lockFile), path.basename(orphanGuard)].sort(), 'no leaked staging files');
  assert.equal(fs.existsSync(path.join(fx.sessionsRoot, OWNER_B.sid)), false, 'no B artifacts produced');
  const payload = warningPayload(h.ctx.warnings, 'PACT_PROJECT_MEMORY_GUARD_UNAVAILABLE');
  assert.equal(payload.code, 'PACT_PROJECT_MEMORY_GUARD_UNAVAILABLE');
  assert.equal(payload.boundary, 'agent/created');
  assert.equal(payload.cause, 'LOCK_TIMEOUT');
  assert.equal(payload.reason, 'stale_reclaim_in_progress');
  assert.equal(payload.upstreamHookSkipped, true);
  assert.equal(payload.projectMemoryChanged, false);
  assert.ok(payload.diagnostic, 'structured manual-recovery diagnostic present: ' + JSON.stringify(payload));
  assert.equal(payload.diagnostic.kind, 'reclaim_guard_present');
  assert.equal(payload.diagnostic.lockPath, fs.realpathSync(lockFile));
  assert.equal(payload.diagnostic.guardPath, fs.realpathSync(lockFile) + '.reclaim');
  assert.equal(payload.diagnostic.automaticRecovery, false);
  assert.equal(payload.diagnostic.operatorAction, 'verify_no_active_reclaimer_then_remove_leftover_reclaim_guard');
  assert.ok(payload.diagnostic.manualRecovery.includes(orphanGuard));
  assert.match(payload.diagnostic.manualRecovery, /no stale-lock reclaim process is active/i);
  assert.match(payload.diagnostic.manualRecovery, /remove only the leftover reclaim guard/i);
  assert.match(payload.diagnostic.manualRecovery, /did not automatically remove or recover/i);
  assert.match(payload.diagnostic.manualRecovery, /retry startup/i);
  assert.equal(h.ctx.warnings.join('\n').includes(privateDeadToken), false, 'dead owner token never logged');
  const notice = h.texts().find((value) => value.startsWith('PACT_PROJECT_MEMORY_GUARD_UNAVAILABLE'));
  assert.ok(notice, 'operator notice is user visible');
  assert.match(notice, /PACT_PROJECT_MEMORY_GUARD_UNAVAILABLE \(LOCK_TIMEOUT\)/);
  assert.ok(notice.includes(payload.diagnostic.guardPath));
  assert.ok(notice.includes(payload.diagnostic.lockPath));
  assert.match(notice, /Recovery is manual only/i);
  assert.match(notice, /no stale-lock reclaim process is active/i);
  assert.match(notice, /remove only the leftover reclaim guard/i);
  assert.match(notice, /did not automatically remove or recover/i);
  assert.match(notice, /retry startup/i);
  assert.equal(notice.includes(privateDeadToken), false, 'dead owner token never reaches the notice');
  assert.equal(h.ctx.warnings.some((w) => w.includes('PACT_PROJECT_MEMORY_CONFLICT')), false);
  // Operator verifies no reclaimer is active and removes only the leftover guard.
  // The adapter recovers on the next healthy startup without manual lock deletion.
  fs.unlinkSync(orphanGuard);
  assert.equal(fs.readFileSync(lockFile, 'utf8'), deadBytes, 'operator did not touch the stale lock');
  const callsAfter = [];
  const h2 = makeHarness(t, { fx, guard: boundedGuard, evaluate: upstreamFor(fx, OWNER_B, { calls: callsAfter }) });
  await h2.emit();
  assert.equal(callsAfter.length, 1, 'healthy startup resumes after operator recovery: ' + JSON.stringify(h2.ctx.warnings));
  const finalDoc = fs.readFileSync(fx.target, 'utf8');
  assert.equal(finalDoc, seed.document, 'A exact block and host bytes preserved across dead lock reclaim and B startup');
  const parsed = guard.parseManagedOwnership(finalDoc);
  assert.equal(parsed.ok, true);
  assert.equal(parsed.block, seed.block);
  assert.equal(parsed.team, OWNER_A.team);
  assert.equal(parsed.sessionId, OWNER_A.sid);
  assert.equal(fs.statSync(fx.target).mode & 0o777, 0o640);
  const baseline = JSON.parse(fs.readFileSync(fx.baselinePath, 'utf8'));
  assert.equal(baseline.hash, guard.sha256Hex(finalDoc));
  assert.equal(baseline.path, fx.target);
  assert.equal(baseline.base, fs.realpathSync(fx.project));
  assert.equal(fs.statSync(fx.baselinePath).mode & 0o777, 0o600);
  const conflict = warningPayload(h2.ctx.warnings, 'PACT_PROJECT_MEMORY_CONFLICT');
  assert.equal(conflict.action, 'preserved_foreign_owner');
  assert.deepEqual(conflict.preservedOwner, { team: OWNER_A.team, sessionId: OWNER_A.sid });
  assert.equal(h2.ctx.warnings.some((w) => w.includes('PACT_PROJECT_MEMORY_GUARD_UNAVAILABLE')), false);
  assert.ok(fs.existsSync(path.join(fx.sessionsRoot, OWNER_B.sid, 'session-journal.jsonl')), 'B artifacts were produced under its recovered lock');
  assert.equal(fs.existsSync(orphanGuard), false, 'own reclaim guard cleaned up');
  assert.deepEqual(fs.readdirSync(lockDir), [], 'lock directory empty after release');
  assert.equal(fs.readFileSync(fx.target, 'utf8').includes(privateDeadToken), false);
});
