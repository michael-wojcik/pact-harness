/**
 * Location: adapters/dsh/test/v4912_absorption.test.js
 * Summary: Behavioral absorption witnesses for upstream PACT v4.9.12 on the
 * DSH adapter (Unit U2, Contracts C1/C4 and Decisions D-01, D-06, D-10, D-13).
 * Used by: `node --test adapters/dsh/test/v4912_absorption.test.js` and the
 * full DSH test suite (`adapters/dsh/test/*.test.js`).
 *
 * Witnessed here against the real vendored v4.9.12 tree and real HarnessWorker:
 *   1. D-06 (Contract C4): `pact_agent` keeps its fail-closed JSON schema
 *      (`additionalProperties: false`, strictly `{subagent_type, prompt, name,
 *      description}` with no `run_in_background` property), valid invocations
 *      succeed, and `DSH_NAMING_NOTES` explicitly tells callers to omit
 *      `run_in_background` on DSH.
 *   2. D-01 (Contract C1): real v4.9.12 `wait_filler_gate.py` Tier-3 lead
 *      denial (> 4,700 chars) passes through `HarnessWorker`,
 *      `decisions.decidePre`, and wired `tools/pre-execute` without 4,000-char
 *      truncation, preserving all tail instructions (`schedule_wakeup`,
 *      `never delivery evidence`, `CronCreate`, `own_write`, `other`).
 *   3. D-10: real v4.9.12 `task_lifecycle_gate.py` `_wait_arm_advisory`
 *      (~4,174 chars) passes through `HarnessWorker` and wired DSH
 *      `tools/post-execute` without 4,000-char truncation while
 *      `decisions.ADVISORY_TEXT_MAX_CHARS === 4000` remains intact.
 *   4. D-13: vendored v4.9.12 `scripts/review_scratch.py` (`--help` and
 *      `sweep --dry-run`) exits 0 in a private `0700` temp parent emitting
 *      valid JSON, refuses a non-sticky group/world-writable parent (exit 2),
 *      and accepts a sticky parent (`01777`).
 */

import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

import {
  normalizeConfig,
  registerPactAgent,
  registerPersona,
  wire,
} from '../index.js';
import * as decisions from '../lib/decisions.js';
import * as events from '../lib/events.js';
import * as handoff from '../lib/handoff.js';
import { HarnessWorker } from '../lib/worker.js';

const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, '../../..');
const pluginRoot = path.join(repoRoot, 'vendor', 'pact-plugin', 'pact-plugin');
const pythonRoot = path.join(repoRoot, 'python', 'src');
const reviewScratchScript = path.join(pluginRoot, 'scripts', 'review_scratch.py');
const TEST_PYTHON = process.env.PACT_TEST_PYTHON ?? 'python3';

const LEAD_UUID = '49120000-a5c7-4472-be0d-942542750912';
const LEAD_SESSION = 'session-' + LEAD_UUID;
const TEAM = events.teamNameForSession(LEAD_UUID);
const OWNER = 'architect';
const ALLOW = { kind: 'allow-from-next' };

/** True when vendored pact-plugin and importable pact_harness are present. */
function engineAvailable() {
  if (!fs.existsSync(pluginRoot)) return false;
  const probe = spawnSync(TEST_PYTHON, ['-c', 'import pact_harness'], {
    encoding: 'utf8',
    env: { ...process.env, PYTHONPATH: pythonRoot },
  });
  return probe.status === 0;
}

/** Scrub ambient PACT_* / CLAUDE_* so tests stay isolated from host state. */
function scrubbedEnv(extra = {}) {
  const env = Object.fromEntries(
    Object.entries(process.env).filter(
      ([key]) => !key.startsWith('PACT_') && !key.startsWith('CLAUDE_'),
    ),
  );
  return { ...env, ...extra };
}

function makeWorker(stateRoot) {
  return new HarnessWorker({
    python: TEST_PYTHON,
    pluginRoot,
    stateRoot,
    env: scrubbedEnv({
      PYTHONPATH: pythonRoot,
      PACT_DISPATCH_VARIETY_MODE: 'deny',
    }),
    timeoutMs: 60000,
  });
}

// Keep AF_UNIX socket paths below the 104/108-byte sun_path limit.
function shortTempDir(prefix) {
  const candidates = process.platform === 'darwin'
    ? ['/private/tmp', '/tmp']
    : ['/tmp', '/private/tmp'];
  for (const base of candidates) {
    try {
      if (fs.statSync(base).isDirectory()) {
        return fs.mkdtempSync(path.join(base, prefix));
      }
    } catch { /* try next candidate */ }
  }
  return fs.mkdtempSync(path.join(os.tmpdir(), prefix));
}

function makeFixture(t, prefix = 'pact-v4912') {
  const stateRoot = shortTempDir(prefix + '-');
  const projectDir = shortTempDir(prefix + '-p-');
  t.after(() => {
    fs.rmSync(stateRoot, { recursive: true, force: true });
    fs.rmSync(projectDir, { recursive: true, force: true });
  });
  return { stateRoot, projectDir };
}

function seedTeamConfig(stateRoot, { teamName = TEAM, leadSessionId = LEAD_UUID } = {}) {
  const dir = path.join(stateRoot, 'teams', teamName);
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(
    path.join(dir, 'config.json'),
    JSON.stringify(
      {
        name: teamName,
        createdAt: 0,
        leadSessionId,
        leadAgentId: 'team-lead',
        members: [
          { name: 'team-lead', agentType: 'pact-orchestrator' },
          { name: OWNER, agentType: 'pact-architect' },
        ],
      },
      null,
      2,
    ),
  );
}

function writePersistedContext(
  stateRoot,
  projectDir,
  { sessionId = LEAD_UUID, teamName = TEAM } = {},
) {
  const dir = handoff.sessionDirFor({ stateRoot, projectDir, sessionId });
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(
    path.join(dir, 'pact-session-context.json'),
    JSON.stringify(
      {
        team_name: teamName,
        session_id: sessionId,
        project_dir: projectDir,
        plugin_root: pluginRoot,
      },
      null,
      2,
    ),
  );
}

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
      for (const listener of this.listenersFor(event)) {
        results.push(await listener(...args));
      }
      return results;
    },
    effect() {},
  };
}

function makeMessage(text) {
  return {
    role: 'user',
    content: [{ type: 'text', text }],
    source: { kind: 'pact-dsh' },
  };
}

function leadAgentFor(projectDir) {
  return {
    session: { id: LEAD_SESSION, header: { cwd: projectDir } },
    name: 'lead',
  };
}

function wireWithWorker(t, prefix, configOverrides = {}) {
  const fx = makeFixture(t, prefix);
  const worker = makeWorker(fx.stateRoot);
  t.after(() => worker.stop());

  seedTeamConfig(fx.stateRoot);
  writePersistedContext(fx.stateRoot, fx.projectDir);

  const ctx = fakeCtx();
  const settings = normalizeConfig({
    mode: 'shadow',
    stateRoot: fx.stateRoot,
    ...configOverrides,
  });
  const envelopes = [];
  wire(ctx, settings, {
    logger: ctx.logger,
    evaluate: async (event) => {
      const envelope = await worker.evaluate(event);
      envelopes.push(envelope);
      return envelope;
    },
    makeMessage,
  });
  return { fx, ctx, settings, envelopes, lead: leadAgentFor(fx.projectDir) };
}

function runReviewScratch(args, env) {
  return spawnSync(TEST_PYTHON, [reviewScratchScript, ...args], {
    encoding: 'utf8',
    env,
  });
}

test('D-06: pact_agent stays fail-closed without run_in_background and DSH_NAMING_NOTES documents omitting it', async (t) => {
  const fx = makeFixture(t, 'pact-v4912-d06');
  const registered = [];
  const activations = [];
  const sections = [];
  const ctx = fakeCtx({
    tools: { register: (definition) => registered.push(definition) },
    subagents: {
      startActivation: async (spec) => {
        activations.push(spec);
        return { name: spec.name, childId: 'child-v4912' };
      },
    },
    systemPrompt: { section: (section) => sections.push(section) },
  });

  const count = await registerPactAgent(
    ctx,
    normalizeConfig({ stateRoot: fx.stateRoot }),
    ctx.logger,
    { defineTool: (options) => options },
  );
  assert.equal(count, 1);
  assert.equal(registered.length, 1);

  const definition = registered[0];
  assert.equal(definition.name, 'pact_agent');
  assert.equal(definition.parameters.type, 'object');
  assert.equal(
    definition.parameters.additionalProperties,
    false,
    'pact_agent must stay strictly fail-closed (additionalProperties: false)',
  );
  assert.deepEqual(
    Object.keys(definition.parameters.properties).sort(),
    ['description', 'name', 'prompt', 'subagent_type'],
  );
  assert.equal(
    'run_in_background' in definition.parameters.properties,
    false,
    'pact_agent must not admit an ignored run_in_background parameter',
  );
  assert.deepEqual(definition.parameters.required, ['subagent_type', 'prompt']);

  // Valid invocation without run_in_background succeeds cleanly.
  const spawned = await definition.execute(
    {
      subagent_type: 'pact-architect',
      prompt: 'Design the v4.9.12 contract',
      name: 'architect',
    },
    { agent: leadAgentFor(fx.projectDir), signal: 'sig' },
  );
  assert.deepEqual(spawned, { name: 'architect', child_id: 'child-v4912' });
  assert.equal(activations.length, 1);

  // DSH_NAMING_NOTES appended to the orchestrator persona explicitly documents
  // omitting run_in_background per upstream PACT v4.9.12's schema rule.
  const playbookPath = path.join(fx.stateRoot, 'playbook.json');
  fs.writeFileSync(
    playbookPath,
    JSON.stringify({
      v: 1,
      platform: 'dsh',
      platform_notes: ['DSH notes'],
      personas: [{ name: 'pact-orchestrator', body: 'You are the PACT orchestrator.' }],
      commands: [],
      skills: [],
    }),
  );
  const rendered = registerPersona(ctx, { playbook: playbookPath }, ctx.logger);
  assert.ok(rendered);
  assert.equal(sections.length, 1);
  assert.match(rendered, /pact_agent accepts only\s+\{subagent_type, prompt, name, description\}/);
  assert.match(rendered, /no `run_in_background` parameter/);
  assert.match(rendered, /omit `run_in_background` on DSH/);
  assert.match(rendered, /additionalProperties: false/);
});

test(
  'D-01: real v4.9.12 wait_filler_gate Tier-3 lead denial passes through DSH decidePre untruncated',
  { skip: !engineAvailable() },
  async (t) => {
    const { fx, ctx, settings, envelopes, lead } = wireWithWorker(t, 'pact-v4912-d01', {
      enforceGates: ['wait_filler_gate'],
    });
    // wait_identity requires the team's live task store directory to exist
    // before emitting the lead PACT-WAIT-OUTLET arm command instead of no_team.
    fs.mkdirSync(path.join(fx.stateRoot, 'tasks', TEAM), { recursive: true });

    let lastResult;
    for (let attempt = 1; attempt <= 3; attempt += 1) {
      const [result] = await ctx.emit(
        'tools/pre-execute',
        {
          callId: `call-filler-${attempt}`,
          name: 'bash',
          arguments: { command: 'sleep 10' },
          agent: lead,
        },
        async () => ALLOW,
      );
      lastResult = result;
    }

    assert.equal(envelopes.length, 3);
    const direct = decisions.decidePre(envelopes[2].directives ?? [], settings);
    assert.equal(direct.decision?.kind, 'deny');
    assert.equal(lastResult?.kind, 'deny');
    assert.equal(lastResult.reason, direct.decision.reason);

    const reason = lastResult.reason;
    assert.ok(
      reason.length > 4000,
      `expected v4.9.12 Tier-3 lead denial > 4000 chars without truncation, got ${reason.length}`,
    );
    assert.equal(
      reason.includes('[text truncated;'),
      false,
      'Tier-3 lead denial must not carry a truncation marker',
    );
    assert.match(reason, /FILLER-LOCK:/);
    assert.match(reason, /PACT-WAIT-OUTLET:/);
    assert.match(reason, /schedule_wakeup/);
    assert.match(reason, /never delivery evidence/);
    assert.match(reason, /CronCreate/);
    assert.match(reason, /something only YOU can write/);
    assert.match(reason, /anything else \(a user reply, a message\)/);
  },
);

test(
  'D-10: real v4.9.12 task_lifecycle_gate _wait_arm_advisory passes DSH tools/post-execute untruncated while ADVISORY_TEXT_MAX_CHARS stays 4000',
  { skip: !engineAvailable() },
  async (t) => {
    // Frozen pre-execute additive advisory bound must remain intact.
    assert.equal(decisions.ADVISORY_TEXT_MAX_CHARS, 4000);

    const { ctx, envelopes, lead } = wireWithWorker(t, 'pact-v4912-d10');
    const exec = {
      callId: 'call-wait-arm-1',
      name: 'team_task_update',
      arguments: {
        task_id: 'task-10',
        expected_revision: 1,
        action: 'reassign',
        owner: OWNER,
      },
      agent: lead,
    };
    const result = {
      isError: false,
      value: {
        id: 'task-10',
        revision: 2,
        subject: 'CODE: implement DSH v4.9.12 witness',
        description: 'Deliver the v4.9.12 DSH behavioral witnesses',
        status: 'pending',
        owner: OWNER,
        blockedBy: [],
        writeScopes: [],
        ready: true,
        writeScopeWarnings: [],
      },
    };

    const [outcome] = await ctx.emit('tools/post-execute', exec, result, async () => ALLOW);
    assert.equal(envelopes.length, 1);
    assert.equal(outcome?.kind, 'accept');
    assert.ok(Array.isArray(outcome.additionalContexts));
    assert.ok(outcome.additionalContexts.length >= 1);

    const texts = outcome.additionalContexts.map((msg) => msg.content[0].text);
    const advisory = texts.find((text) => text.includes('PACT task_lifecycle_gate: work task wired'));
    assert.ok(
      advisory,
      'expected task_lifecycle_gate wait_arm_supply advisory in tools/post-execute additionalContexts',
    );
    assert.ok(
      advisory.length > 4000,
      `expected v4.9.12 _wait_arm_advisory > 4000 chars without truncation, got ${advisory.length}`,
    );
    assert.equal(
      advisory.includes('[text truncated;'),
      false,
      '_wait_arm_advisory must not be truncated',
    );
    assert.match(advisory, /pact_wait\.py/);
    assert.match(advisory, /--task task-10/);
    assert.match(advisory, /--predicate handoff/);
    assert.match(advisory, /never delivery evidence/);
    assert.match(advisory, /recurring `CronCreate` check keyed on the deliverable/);
    assert.match(advisory, /delete it when the wait resolves\./);
  },
);

test('D-13: vendored v4.9.12 review_scratch.py --help and sweep --dry-run honor parent permissions', (t) => {
  assert.ok(
    fs.existsSync(reviewScratchScript),
    `expected vendored review_scratch.py at ${reviewScratchScript}`,
  );

  const outerDir = shortTempDir('pact-v4912-rs-');
  fs.chmodSync(outerDir, 0o700);
  t.after(() => fs.rmSync(outerDir, { recursive: true, force: true }));

  const homeDir = path.join(outerDir, 'home');
  fs.mkdirSync(homeDir, { mode: 0o700 });
  const env = scrubbedEnv({ HOME: homeDir });

  // 1. --help exits 0 and documents the v4.9.12 subcommand surface including sweep.
  const help = runReviewScratch(['--help'], env);
  assert.equal(help.status, 0, `review_scratch.py --help failed: ${help.stderr}`);
  assert.match(help.stdout, /\bbegin\b/);
  assert.match(help.stdout, /\bend\b/);
  assert.match(help.stdout, /\bprune\b/);
  assert.match(help.stdout, /\bsweep\b/);

  // 2. sweep --dry-run in a private 0700 parent exits 0 with valid JSON output.
  const privateParent = path.join(outerDir, 'private-parent');
  fs.mkdirSync(privateParent, { mode: 0o700 });
  fs.chmodSync(privateParent, 0o700);
  const dryRun = runReviewScratch(
    ['sweep', '--dry-run', '--session', '3f2a9c1e', '--parent', privateParent],
    env,
  );
  assert.equal(dryRun.status, 0, `sweep --dry-run failed: ${dryRun.stderr}`);
  assert.deepEqual(JSON.parse(dryRun.stdout.trim()), {
    swept: [],
    skipped: [],
    failed: [],
    dry_run: true,
  });

  // 3. A group/world-writable non-sticky parent is refused (exit 2), while adding
  //    the sticky bit (01777, matching /tmp) passes safely.
  const permParent = path.join(outerDir, 'perm-parent');
  fs.mkdirSync(permParent, { mode: 0o700 });
  fs.chmodSync(permParent, 0o777);
  const refused = runReviewScratch(
    ['sweep', '--dry-run', '--session', '3f2a9c1e', '--parent', permParent],
    env,
  );
  assert.equal(refused.status, 2, `expected exit 2 on unsafe parent, got ${refused.status}: ${refused.stderr}`);
  assert.match(refused.stderr, /sticky or not group\/other-writable/);

  fs.chmodSync(permParent, 0o1777);
  const stickyOk = runReviewScratch(
    ['sweep', '--dry-run', '--session', '3f2a9c1e', '--parent', permParent],
    env,
  );
  assert.equal(stickyOk.status, 0, `expected exit 0 on sticky parent: ${stickyOk.stderr}`);
  assert.equal(JSON.parse(stickyOk.stdout.trim()).dry_run, true);
});
