#!/usr/bin/env node
// Runtime witness driver for F-01 (A05/A08/A10 + D2) and D7 (A11-A14).
// Drives the REAL adapter bridge (wire) over the REAL Node HarnessWorker ->
// Python worker -> pinned vendor hooks, against fresh scratch state only.
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const [mode, scratchArg, wtArg] = process.argv.slice(2);
if (!['f01', 'd7'].includes(mode) || !scratchArg || !wtArg) {
  throw new Error('usage: runtime_witness_driver.mjs <f01|d7> <scratch> <worktree>');
}
const scratch = path.resolve(scratchArg);
const WT = path.resolve(wtArg);
const modUrl = (rel) => pathToFileURL(path.join(WT, rel)).href;
const { wire, normalizeConfig, dependenciesFor } = await import(modUrl('adapters/dsh/index.js'));
const decisions = await import(modUrl('adapters/dsh/lib/decisions.js'));
const { HarnessWorker } = await import(modUrl('adapters/dsh/lib/worker.js'));

const pluginRoot = path.join(WT, 'vendor/pact-plugin/pact-plugin');
const python = 'python3';
const LEARN_SESSION = 'aaaaaaaa-0000-4000-8000-000000000101';
const STALL_TEAM = 'session-acceptance-stall';

function mkdirp(dir) { fs.mkdirSync(dir, { recursive: true }); }
function writeJson(file, value) { mkdirp(path.dirname(file)); fs.writeFileSync(file, JSON.stringify(value, null, 2) + '\n'); }
function readJson(file) { try { return JSON.parse(fs.readFileSync(file, 'utf8')); } catch { return null; } }
function listing(root) {
  const out = [];
  const walk = (dir) => {
    let entries = [];
    try { entries = fs.readdirSync(dir, { withFileTypes: true }); } catch { return; }
    for (const entry of entries.sort((a, b) => a.name.localeCompare(b.name))) {
      const p = path.join(dir, entry.name);
      if (entry.isDirectory()) walk(p);
      else if (entry.name.startsWith('merge-authorized')) out.push(path.relative(root, p));
    }
  };
  walk(root);
  return out.sort();
}
function clone(v) { return JSON.parse(JSON.stringify(v)); }

function makeContext() {
  const handlers = new Map();
  const logs = [];
  const logger = {
    info: (m) => logs.push({ level: 'info', message: String(m) }),
    warn: (m) => logs.push({ level: 'warn', message: String(m) }),
    error: (m) => logs.push({ level: 'error', message: String(m) }),
  };
  const ctx = {
    logger,
    on(event, fn) {
      if (!handlers.has(event)) handlers.set(event, []);
      handlers.get(event).push(fn);
      return () => {};
    },
    get() { return undefined; },
  };
  return { ctx, handlers, logs };
}

async function setupBridge({ stateRoot, config }) {
  const settings = normalizeConfig({
    python, pluginRoot, stateRoot, timeoutMs: 60000, ...config,
  });
  // Production apply() calls exportHarvestRoot before constructing the worker:
  // when the host did not configure CLAUDE_CONFIG_DIR it exports the resolved
  // state root into process.env before the worker snapshots its environment.
  // The evidence harness itself deliberately runs under an isolated scratch
  // CLAUDE_CONFIG_DIR (13-key forwarded env), so for each fresh state root we
  // launch the real worker with that exported state root in its environment.
  // Otherwise warm_import() in the worker parent snapshots pinned TOKEN_DIR at
  // import time from the harness-wide scratch directory and cross-contaminates
  // arms. Only CLAUDE_CONFIG_DIR is exported here; the remaining host env is
  // forwarded unchanged.
  const workerEnv = { ...process.env, CLAUDE_CONFIG_DIR: stateRoot };
  const worker = new HarnessWorker({
    python, pluginRoot, stateRoot, timeoutMs: 60000, startTimeoutMs: 20000, env: workerEnv,
  });
  const cap = makeContext();
  const deps = dependenciesFor(cap.ctx, worker);
  const baseEvaluate = deps.evaluate;
  const evaluations = [];
  deps.evaluate = async (event) => {
    const envelope = await baseEvaluate(event);
    evaluations.push({ event: clone(event), envelope: clone(envelope) });
    return envelope;
  };
  wire(cap.ctx, settings, deps);
  const preFn = cap.handlers.get('tools/pre-execute')?.[0];
  const postFn = cap.handlers.get('tools/post-execute')?.[0];
  if (typeof preFn !== 'function' || typeof postFn !== 'function') {
    throw new Error('wire did not register tools/pre-execute and tools/post-execute');
  }
  const next = async () => ({ kind: '__next__' });
  return {
    settings, worker, deps, cap, evaluations,
    async pre(exec) { return preFn(exec, next); },
    async post(exec, result) { return postFn(exec, result, next); },
    async stop() { try { await worker.stop(); } catch { /* already stopped */ } },
  };
}

function execFor(name, args, projectDir, callId, extra = {}) {
  return {
    callId, name, arguments: clone(args),
    agent: { session: { id: LEARN_SESSION, header: { cwd: projectDir } }, name: 'lead' },
    ...extra,
  };
}

async function recordCall(bridge, trace, call) {
  const mark = bridge.cap.logs.length;
  const evalMark = bridge.evaluations.length;
  let result; let error = null;
  try { result = await call(bridge); }
  catch (e) { error = { name: e?.name ?? 'Error', message: String(e?.message ?? e), code: e?.code ?? null }; }
  const captured = bridge.evaluations.slice(evalMark);
  const evaluations = captured.map((e) => e.envelope);
  // The normalized EventV1 actually handed to worker.evaluate is evidence for
  // A05/A08 tool.result/tool.error shapes, not merely an implementation detail.
  const events = captured.map((e) => clone(e.event));
  const logs = bridge.cap.logs.slice(mark);
  trace.calls.push({ label: trace.calls.length + 1, result: result === undefined ? null : clone(result), error, events, evaluations, logs: clone(logs) });
  return { result, evaluations, logs };
}

function envelopeError(env) { return env?.tool?.error ?? null; }
function envelopeResult(env) { return env?.tool?.result ?? null; }

async function runF01Arm(spec, index) {
  // Short physical per-arm root: the worker socket is a UNIX socket inside
  // stateRoot, and the full descriptive arm name exceeds the path length bound.
  const armRoot = path.join(scratch, 'a' + String(index + 1).padStart(2, '0'));
  const projectDir = path.join(armRoot, 'project');
  const stateRoot = path.join(armRoot, 'config');
  mkdirp(projectDir); mkdirp(stateRoot);
  const bridge = await setupBridge({
    stateRoot, config: { mode: 'enforce', enforceGates: ['merge_guard_pre'], gates: {} },
  });
  const trace = {
    arm: spec.name, description: spec.description, command: spec.command, expectRetired: spec.expectRetired,
    root: path.basename(armRoot), projectSlug: path.basename(projectDir),
    workerEnvExport: { CLAUDE_CONFIG_DIR: 'stateRoot' },
    calls: [], tokens: {}, logs: [], finalState: null,
  };
  const snapshot = (label) => { trace.tokens[label] = listing(stateRoot); };
  const askQuestion = {
    id: 'merge-confirm', question: 'Confirm merge of PR #42 to main?', header: 'Merge',
    options: [
      { label: 'Yes, merge', description: 'Run \`' + spec.command + '\`' },
      { label: 'Cancel', description: 'Abort the merge' },
    ],
    multiSelect: false,
  };
  try {
    snapshot('initial');
    // Baseline: without any approval the pinned merge guard denies.
    await recordCall(bridge, trace, (b) => b.pre(execFor('bash', { command: spec.command }, projectDir, 'baseline-pre')));
    snapshot('afterBaselinePre');
    // AskUserQuestion: real DSH native question/answers go through normalizeToolResult.
    const askExec = execFor('ask_user_question', { questions: [askQuestion] }, projectDir, 'ask-1');
    const askResult = { value: { answers: [{ id: 'merge-confirm', selected: [spec.answer || 'Yes, merge'] }] } };
    await recordCall(bridge, trace, (b) => b.post(askExec, askResult));
    snapshot('afterAsk');
    if (spec.askNegativeControl) {
      // No approval -> no token -> pre still denied. No merge call needed.
      await recordCall(bridge, trace, (b) => b.pre(execFor(spec.preTool, clone(spec.preArgs), projectDir, 'after-negative-control-pre')));
      snapshot('afterNegativeControlPre');
      return trace;
    }
    // Pre with freshly minted approval token.
    await recordCall(bridge, trace, (b) => b.pre(execFor(spec.preTool, clone(spec.preArgs), projectDir, 'approved-pre', spec.execExtra || {})));
    snapshot('afterApprovedPre');
    // Post (success or typed failure) for the same native tool call.
    const postExec = execFor(spec.preTool, clone(spec.preArgs), projectDir, 'approved-pre', spec.execExtra || {});
    await recordCall(bridge, trace, (b) => b.post(postExec, clone(spec.postResult)));
    snapshot('afterPost');
    // Next identical call: denied iff the token was retired; allowed iff still active.
    await recordCall(bridge, trace, (b) => b.pre(execFor(spec.preTool, clone(spec.preArgs), projectDir, 'next-identical-pre', spec.execExtra || {})));
    snapshot('afterNextPre');
    trace.finalState = readJson(path.join(stateRoot, 'pact-filler-state', LEARN_SESSION + '.json'));
    return trace;
  } finally {
    trace.logs = clone(bridge.cap.logs);
    await bridge.stop();
  }
}

async function runF01() {
  const merge = 'gh pr merge 42 --squash';
  const notify = merge + ' && ./notify.sh';
  const okLine = '\u2713 Merged pull request #42 (Fix things)';
  const bashPre = { preTool: 'bash', preArgs: { command: merge } };
  const terminalPre = { preTool: 'terminal_send', preArgs: { text: merge } };
  const specs = [
    { name: 'native-success-retires', description: 'Native DSH bash completed-success shape normalizes and pinned post retires token.', command: merge,
      ...bashPre, postResult: { value: { stdout: okLine, stderr: '', exitCode: 0 } }, expectRetired: true },
    { name: 'compound-merge-success-notify-failure-retires', description: 'Compound command merge succeeded then notify step failed: typed error message string + typed is_interrupt:false reaches pinned PostToolUseFailure and retires.', command: notify,
      preTool: 'bash', preArgs: { command: notify },
      postResult: { isError: true, error: { message: 'Exit code 1\n' + okLine + '\nnotify: failed', info: { name: 'CommandFailedError' } } }, expectRetired: true },
    { name: 'conflict-failed-call-keeps-token', description: 'Failed merge with typed non-interrupt error showing op failure keeps token for retry.', command: merge,
      ...bashPre,
      postResult: { isError: true, error: { message: 'Exit code 1\nX Pull request #42 is not mergeable: checks failing', info: { name: 'CommandFailedError' } } }, expectRetired: false },
    { name: 'known-interruption-keeps-token', description: 'Known interruption (AbortError + aborted signal, is_interrupt:true) keeps token even when message carries a merge success line.', command: merge,
      ...bashPre, execExtra: { signal: AbortSignal.abort() },
      postResult: { isError: true, error: { message: 'Aborted after command output:\n' + okLine, info: { name: 'AbortError' } } }, expectRetired: false },
    { name: 'unknown-interruption-fails-closed-keeps-token', description: 'Unknown interruption: event emits is_interrupt:null; adapter must fail closed as legacy is_interrupt:true, so token stays even with success-looking message.', command: merge,
      ...bashPre,
      postResult: { isError: true, error: { message: 'Killed after command output:\n' + okLine } }, expectRetired: false },
    { name: 'foreground-terminal-send-retires', description: 'DSH terminal_send foreground viewport normalizes to Bash success shape and retires token.', command: merge,
      ...terminalPre, postResult: { value: { kind: 'foreground', viewport: okLine + '\r\n[exit 0]' } }, expectRetired: true },
    { name: 'background-terminal-send-keeps-token', description: 'DSH terminal_send background is dispatched, not completed; passthrough {value} does not retire token.', command: merge,
      ...terminalPre, postResult: { value: { kind: 'background', jobId: 'job-42' } }, expectRetired: false },
    { name: 'promoted-terminal-send-keeps-token', description: 'DSH terminal_send promoted is dispatched, not completed; passthrough {value} does not retire token.', command: merge,
      ...terminalPre, postResult: { value: { kind: 'promoted', jobId: 'job-42', output: '' } }, expectRetired: false },
    { name: 'ask-user-question-positive-mint-control', description: 'Positive control: affirmative answers still mint a token; foreground success then retires it.', command: merge,
      ...bashPre, postResult: { value: { stdout: okLine, stderr: '', exitCode: 0 } }, expectRetired: true },
    { name: 'negative-ask-cancel-does-not-mint', description: 'Negative control: a Cancel answer does not mint a merge approval; pre denied and no token exists.', command: merge,
      ...bashPre, answer: 'Cancel', askNegativeControl: true, postResult: null, expectRetired: true },
    { name: 'negative-unormalized-exitCode-1-keeps-token', description: 'Discriminating negative shape: native bash result with exitCode 1 keeps {value} wrapper, pinned post sees no normalized stdout, token stays active.', command: merge,
      ...bashPre, postResult: { value: { stdout: okLine, stderr: '', exitCode: 1 } }, expectRetired: false },
    { name: 'negative-unormalized-string-exitCode-keeps-token', description: 'Discriminating negative shape: exitCode "0" string is not literal 0, keeps {value} wrapper, token stays active.', command: merge,
      ...bashPre, postResult: { value: { stdout: okLine, stderr: '', exitCode: '0' } }, expectRetired: false },
    { name: 'negative-unormalized-missing-stderr-keeps-token', description: 'Discriminating negative shape: missing string stderr keeps {value} wrapper, token stays active.', command: merge,
      ...bashPre, postResult: { value: { stdout: okLine, exitCode: 0 } }, expectRetired: false },
    { name: 'negative-unormalized-signal-present-keeps-token', description: 'Discriminating negative shape: present signal even with exitCode 0 keeps {value} wrapper, token stays active.', command: merge,
      ...bashPre, postResult: { value: { stdout: okLine, stderr: '', exitCode: 0, signal: 'SIGTERM' } }, expectRetired: false },
  ];
  const arms = [];
  for (let index = 0; index < specs.length; index += 1) arms.push(await runF01Arm(specs[index], index));
  return { mode: 'f01', environment: envInfo(), worktree: WT, scratch, arms };
}

function envInfo() { return { cwd: process.cwd(), envKeys: Object.keys(process.env).sort() }; }

const STALL_REASON_ACCOUNT = '2 non-resolution calls were already allowed while these valid teachbacks await acceptance, and every further one is denied until the pending set changes or the user types a new prompt. Pending: ';
const STALL_SUFFIX = '. Accept or reject each pending teachback and send its paired wake, or delete the task. Only calls to these tools are counted: Edit, MultiEdit, Write, NotebookEdit, Bash, TaskCreate, TaskUpdate, TaskStop, SendMessage, Agent, Task, CronCreate, CronDelete, Workflow, RemoteTrigger, PushNotification, EnterWorktree, ExitWorktree and KillShell. A call to any other tool is never counted or denied, and neither is a foreground shell command made only of read-only commands. One metadata write per teammate task that leaves a pending teachback\'s submission, revision, owner, subject and status as they are, one shutdown request or TaskStop per teammate, and one HALT message per teammate are allowed and do not clear this stop; so are a HALT or blocker signal task, the blocking edges to it and closing it. Confirms, nudges, dispatch and watcher arming wait until nothing is pending.';

function submission(marker = 'original') {
  return {
    understanding: 'understanding ' + marker,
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
}

function seedStallFixture(stateRoot, projectDir) {
  mkdirp(projectDir);
  const members = [];
  for (let i = 1; i <= 5; i++) members.push({ name: 'coder-' + i, agentId: 'coder-' + i + '@' + STALL_TEAM, agentType: 'pact-backend-coder' });
  members.push({ name: 'secretary', agentId: 'secretary@' + STALL_TEAM, agentType: 'pact-secretary' });
  writeJson(path.join(stateRoot, 'teams', STALL_TEAM, 'config.json'), { leadSessionId: LEARN_SESSION, members });
  writeJson(path.join(stateRoot, 'pact-sessions', path.basename(projectDir), LEARN_SESSION, 'pact-session-context.json'), {
    session_id: LEARN_SESSION, project_dir: projectDir, team_name: STALL_TEAM,
  });
  for (let n = 1; n <= 5; n++) {
    const owner = 'coder-' + n;
    const gate = { id: String(100 + n), subject: owner + ': TEACHBACK for safeguards', status: 'in_progress', owner, blocks: [String(200 + n)], metadata: { teachback_submit: submission() } };
    const work = { id: String(200 + n), subject: owner + ': implement safeguards', status: 'pending', owner, blockedBy: [gate.id], metadata: {} };
    writeJson(path.join(stateRoot, 'tasks', STALL_TEAM, gate.id + '.json'), gate);
    writeJson(path.join(stateRoot, 'tasks', STALL_TEAM, work.id + '.json'), work);
  }
}

function stallOf(state) {
  if (!state || typeof state !== 'object') return null;
  for (const [key, section] of Object.entries(state)) {
    if (section && typeof section === 'object' && section.acceptance_stall) return { stateKey: key, ...clone(section.acceptance_stall) };
  }
  return null;
}

async function runStallScenario(modeName) {
  const root = path.join(scratch, 'stall-' + modeName);
  const stateRoot = path.join(root, 'config');
  const projectDir = path.join(root, 'project');
  seedStallFixture(stateRoot, projectDir);
  const statePath = path.join(stateRoot, 'pact-filler-state', LEARN_SESSION + '.json');
  const bridge = await setupBridge({
    stateRoot,
    config: { mode: 'shadow', enforceGates: [], gates: { acceptance_stall_launcher: modeName } },
  });
  const trace = { scenario: modeName, settings: { mode: bridge.settings.mode, gates: bridge.settings.gates, enforceGates: bridge.settings.enforceGates }, workerEnvExport: { CLAUDE_CONFIG_DIR: 'stateRoot' }, calls: [], logs: [], initialFixture: { team: STALL_TEAM, leadSession: LEARN_SESSION, pendingGateIds: ['101', '102', '103', '104', '105'], projectSlug: path.basename(projectDir) } };
  try {
    // Calls 1-5 cross the pinned threshold (allow, allow, deny, deny, deny+turn_stop).
    // Call 6 is an extra persistence probe beyond the threshold: with no changed
    // pending set or user message the pinned launcher must keep denying with intent.
    for (let i = 1; i <= 6; i++) {
      const beforeState = readJson(statePath);
      const markEval = bridge.evaluations.length;
      const markLogs = bridge.cap.logs.length;
      const exec = execFor('write', { file_path: path.join(projectDir, 'unrelated-call-' + i + '.txt'), content: 'call ' + i }, projectDir, 'stall-call-' + i);
      let result = null; let error = null;
      try { result = await bridge.pre(exec); } catch (e) { error = { name: e?.name ?? 'Error', message: String(e?.message ?? e), code: e?.code ?? null }; }
      const afterState = readJson(statePath);
      trace.calls.push({
        index: i, nativeTool: 'write', canonicalTool: 'Write', input: exec.arguments,
        result: result === undefined ? null : clone(result), error,
        events: bridge.evaluations.slice(markEval).map((e) => clone(e.event)),
        evaluations: bridge.evaluations.slice(markEval).map((e) => clone(e.envelope)),
        logs: clone(bridge.cap.logs.slice(markLogs)),
        stateBefore: beforeState, stateAfter: afterState, stallAfter: stallOf(afterState),
      });
    }
    return trace;
  } finally {
    trace.logs = clone(bridge.cap.logs);
    await bridge.stop();
  }
}

async function runD7() {
  const enforce = await runStallScenario('enforce');
  const shadow = await runStallScenario('shadow');
  return { mode: 'd7', environment: envInfo(), worktree: WT, scratch, scenarios: { enforce, shadow } };
}

const out = mode === 'f01' ? await runF01() : await runD7();
process.stdout.write(JSON.stringify(out, null, 2) + '\n');
