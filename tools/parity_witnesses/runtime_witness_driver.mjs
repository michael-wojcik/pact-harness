#!/usr/bin/env node
// Runtime witness driver for F-01 (A05/A08/A10 + D2) and D7 (A11-A14).
// Drives the REAL adapter bridge (wire) over the REAL Node HarnessWorker ->
// Python worker -> pinned vendor hooks, against fresh scratch state only.
import { createHash } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

// Bounded structured progress to stderr only. stdout remains one JSON trace.
// Fixed-volume per-run/arm/evaluate/worker-teardown lines let the parent
// runner and test fixtures distinguish forward progress from a wedged worker.
const PROGRESS_PREFIX = 'PACT_RUNTIME_PROGRESS ';
const progressStart = performance.now();
let progressSeq = 0;
function progress(event, fields = {}) {
  const record = { event, seq: ++progressSeq, pid: process.pid, elapsedMs: Math.round(performance.now() - progressStart), ...fields };
  try { process.stderr.write(PROGRESS_PREFIX + JSON.stringify(record) + '\n'); } catch { /* stderr closed */ }
  return record;
}
const WORKER_EXIT_WAIT_MS = 5000;
const WORKER_SIGKILL_WAIT_MS = 5000;
const SOCKET_REMOVAL_WAIT_MS = 2000;
function waitForChildExit(child, timeoutMs) {
  return new Promise((resolve) => {
    const started = performance.now();
    if (child.exitCode !== null || child.signalCode !== null) {
      resolve({ exitObserved: true, exitCode: child.exitCode, signal: child.signalCode, waitedMs: 0 });
      return;
    }
    let settled = false;
    const finish = (exitObserved) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      resolve({ exitObserved, exitCode: child.exitCode, signal: child.signalCode, waitedMs: Math.round(performance.now() - started) });
    };
    const timer = setTimeout(() => finish(false), timeoutMs);
    child.once('exit', () => finish(true));
  });
}
async function waitForSocketRemoval(socketPath, timeoutMs) {
  if (!socketPath) return { checked: false, removed: true, waitedMs: 0 };
  const started = performance.now();
  while (fs.existsSync(socketPath)) {
    if (performance.now() - started >= timeoutMs) return { checked: true, removed: false, waitedMs: Math.round(performance.now() - started) };
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
  return { checked: true, removed: true, waitedMs: Math.round(performance.now() - started) };
}

const [mode, scratchArg, wtArg, legacyToolsArg] = process.argv.slice(2);
if (!['f01', 'd7'].includes(mode) || !scratchArg || !wtArg) {
  throw new Error('usage: runtime_witness_driver.mjs <f01|d7> <scratch> <worktree> [archived-old-tools-mjs-for-f01]');
}
const scratch = path.resolve(scratchArg);
const WT = path.resolve(wtArg);
progress('run-start', { mode, scratch: path.basename(scratch), worktree: WT });
const modUrl = (rel) => pathToFileURL(path.join(WT, rel)).href;
const { wire, normalizeConfig, dependenciesFor } = await import(modUrl('adapters/dsh/index.js'));
const decisions = await import(modUrl('adapters/dsh/lib/decisions.js'));
const events = await import(modUrl('adapters/dsh/lib/events.js'));
const { HarnessWorker } = await import(modUrl('adapters/dsh/lib/worker.js'));
let legacyTools = null;
if (mode === 'f01') {
  if (!legacyToolsArg) throw new Error('f01 requires the runner-provided archived old tools.mjs path');
  legacyTools = await import(pathToFileURL(path.resolve(legacyToolsArg)).href);
  if (typeof legacyTools.normalizeToolResult !== 'function') throw new Error('archived old tools module has no normalizeToolResult export');
}
progress('imports-loaded', { mode });

const pluginRoot = path.join(WT, 'vendor/pact-plugin/pact-plugin');
const python = 'python3';
const LEARN_SESSION = 'aaaaaaaa-0000-4000-8000-000000000101';
const STALL_TEAM = 'session-acceptance-stall';
const OK_LINE = '\u2713 Merged pull request #42 (Fix things)';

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
function installedForegroundBashResult(cwd, text = OK_LINE) {
  // Installed @deepseek-ai/dsh-tool-bash 0.3.0-rc.4 foreground return shape.
  // This is the real nested DTO, NOT a synthetic flat {stdout,stderr,exitCode}.
  return {
    kind: 'foreground', cwd, exitCode: 0, signal: null, timedOut: false, aborted: false, timeoutMs: 120000,
    stdout: { text, truncated: false }, stderr: { text: '', truncated: false },
  };
}
function installedTerminalForegroundResult() {
  // Installed @deepseek-ai/dsh-tool-terminal 0.3.0-rc.4 output schema:
  // kind, viewport, waitReason (enum), sessionStatus (required), truncated.
  // All five are required; additionalProperties is false. In this rc.4
  // terminal_send schema, background registers a job of kind 'pty-send' and
  // returns {kind:'background',jobId}; foreground returns this shape. The tool
  // has no promoted output (rc.4 promoted is only a bash/pwsh foreground-
  // timeout tool-output kind, not a JobStatus or terminal_send output kind).
  // Round-4 affirmative
  // completion fixture: the session exited normally (numeric exitCode 0, no
  // signal), so waitReason is session_exit rather than an uncertain idle/running
  // wait. terminal_send is called with the submitted-input default (no submit).
  return {
    kind: 'foreground', viewport: OK_LINE + '\r\n[exit 0]',
    waitReason: 'session_exit',
    sessionStatus: { kind: 'exited', exitCode: 0, signal: null }, truncated: false,
  };
}

function uncertainTerminalForegroundResult(kind) {
  // Negative controls still satisfy the installed foreground output schema
  // where applicable (or deliberately contradict waitReason/sessionStatus for
  // the malformed control). They carry success-looking viewport text, but are
  // not affirmative normal completion and must remain wrapped {value}.
  const dto = installedTerminalForegroundResult();
  switch (kind) {
    case 'exited-nonzero':
      dto.sessionStatus.exitCode = 1;
      break;
    case 'running-inferred-idle':
      dto.waitReason = 'inferred_idle';
      dto.sessionStatus = { kind: 'running' };
      break;
    case 'timeout-running':
      dto.waitReason = 'timeout';
      dto.sessionStatus = { kind: 'running' };
      break;
    case 'timeout-exited-zero':
      // Structurally completed but waitReason says the foreground wait timed out.
      dto.waitReason = 'timeout';
      break;
    case 'nonnull-signal':
      dto.sessionStatus.signal = 'SIGTERM';
      break;
    case 'submit-false':
      // Raw result is identical to affirmative completion; only the submitted
      // input differs (submit:false means the text was not submitted).
      break;
    case 'exited-running-contradiction':
      dto.sessionStatus = { kind: 'running' };
      break;
    default:
      throw new Error('unknown uncertain terminal fixture: ' + kind);
  }
  return dto;
}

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

async function setupBridge({ stateRoot, config, scope = 'unscoped' }) {
  progress('worker-create', { scope, stateRoot: path.relative(scratch, stateRoot) });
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
  let evaluateSeq = 0;
  deps.evaluate = async (event) => {
    const seq = ++evaluateSeq;
    const evalStarted = performance.now();
    progress('worker-evaluate-begin', { scope, seq, kind: event?.kind ?? null });
    try {
      const envelope = await baseEvaluate(event);
      evaluations.push({ event: clone(event), envelope: clone(envelope) });
      progress('worker-evaluate-end', { scope, seq, ok: true, envelopeVersion: envelope?.v ?? null, elapsedMs: Math.round(performance.now() - evalStarted) });
      return envelope;
    } catch (error) {
      progress('worker-evaluate-end', { scope, seq, ok: false, errorName: error?.name ?? 'Error', elapsedMs: Math.round(performance.now() - evalStarted) });
      throw error;
    }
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
    // HarnessWorker.stop() is a synchronous kill request whose contract returns
    // undefined. Teardown is deterministic here: retain the child reference
    // before stop() clears it, await its real exit event (SIGKILL only if the
    // bounded graceful wait expires), then await removal of the private socket.
    async stop() {
      const child = worker.child;
      const socketPath = worker.socketPath ?? null;
      const pid = child?.pid ?? null;
      const stopStarted = performance.now();
      let stopError = null;
      try { worker.stop(); } catch (error) { stopError = String(error?.message ?? error); try { child?.kill('SIGTERM'); } catch { /* already gone */ } }
      let exit = child
        ? await waitForChildExit(child, WORKER_EXIT_WAIT_MS)
        : { exitObserved: true, exitCode: null, signal: null, waitedMs: 0, noChildHandle: true };
      let forcedKill = false;
      if (child && !exit.exitObserved) {
        forcedKill = true;
        try { child.kill('SIGKILL'); } catch { /* already gone */ }
        exit = await waitForChildExit(child, WORKER_SIGKILL_WAIT_MS);
      }
      const socket = await waitForSocketRemoval(socketPath, SOCKET_REMOVAL_WAIT_MS);
      const teardown = {
        scope, pid, exitObserved: exit.exitObserved, exitCode: exit.exitCode ?? null, signal: exit.signal ?? null,
        exitWaitMs: exit.waitedMs, forcedKill, stopError,
        socketPath: socketPath ? path.relative(scratch, socketPath) : null,
        socketChecked: socket.checked, socketRemoved: socket.removed, socketWaitMs: socket.waitedMs,
        elapsedMs: Math.round(performance.now() - stopStarted),
      };
      progress('worker-teardown', teardown);
      if (!teardown.exitObserved) throw new Error('worker did not exit after bounded SIGKILL wait: ' + scope + ' pid=' + pid);
      if (!teardown.socketRemoved) throw new Error('worker private socket was not removed after exit: ' + scope);
      return teardown;
    },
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

async function runF01Arm(spec, index, total) {
  progress('arm-begin', { arm: spec.name, index: index + 1, total });
  // Short physical per-arm root: the worker socket is a UNIX socket inside
  // stateRoot, and the full descriptive arm name exceeds the path length bound.
  const armRoot = path.join(scratch, 'a' + String(index + 1).padStart(2, '0'));
  const projectDir = path.join(armRoot, 'project');
  const stateRoot = path.join(armRoot, 'config');
  mkdirp(projectDir); mkdirp(stateRoot);
  const bridge = await setupBridge({
    stateRoot, scope: 'f01:' + spec.name, config: { mode: 'enforce', enforceGates: ['merge_guard_pre'], gates: {} },
  });
  const trace = {
    arm: spec.name, description: spec.description, command: spec.command, expectRetired: spec.expectRetired,
    root: path.basename(armRoot), projectSlug: path.basename(projectDir),
    workerEnvExport: { CLAUDE_CONFIG_DIR: 'stateRoot' },
    calls: [], tokens: {}, logs: [], rawPostResult: null, finalState: null,
  };
  const snapshot = (label) => { trace.tokens[label] = listing(stateRoot); };
  const askQuestion = {
    id: 'merge-confirm', question: 'Confirm merge of PR #42 to main?', header: 'Merge',
    options: [
      { label: 'Yes, merge', description: 'Run \`' + spec.command + '\`' },
      { label: 'Cancel', description: 'Abort the merge' },
    ],
    multi_select: false,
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
    if (spec.unrelatedFailureControl) {
      // The approval token is live. An unrelated non-merge Bash command is
      // allowed by pinned pre (not destructive), then fails with a typed
      // non-interrupt error. Pinned post must not retire a merge token for a
      // failed command that is not a merge/close operation. The next identical
      // merge call must still be allowed by the same live token.
      const unrelatedArgs = { command: './unrelated.sh' };
      await recordCall(bridge, trace, (b) => b.pre(execFor('bash', clone(unrelatedArgs), projectDir, 'unrelated-pre')));
      snapshot('afterUnrelatedPre');
      const unresolvedRaw = { isError: true, error: { message: 'Exit code 1\n./unrelated.sh: command failed (not a merge operation)', info: { name: 'CommandFailedError' } } };
      trace.rawPostResult = clone(unresolvedRaw);
      await recordCall(bridge, trace, (b) => b.post(execFor('bash', clone(unrelatedArgs), projectDir, 'unrelated-pre'), clone(unresolvedRaw)));
      snapshot('afterPost');
      await recordCall(bridge, trace, (b) => b.pre(execFor(spec.preTool, clone(spec.preArgs), projectDir, 'next-identical-pre')));
      snapshot('afterNextPre');
      trace.finalState = readJson(path.join(stateRoot, 'pact-filler-state', LEARN_SESSION + '.json'));
      return trace;
    }
    // Pre with freshly minted approval token.
    await recordCall(bridge, trace, (b) => b.pre(execFor(spec.preTool, clone(spec.preArgs), projectDir, 'approved-pre', spec.execExtra || {})));
    snapshot('afterApprovedPre');
    // Post (success or typed failure) for the same native tool call.
    const postExec = execFor(spec.preTool, clone(spec.preArgs), projectDir, 'approved-pre', spec.execExtra || {});
    const resolvedPostResult = typeof spec.postResult === 'function' ? spec.postResult(projectDir) : clone(spec.postResult);
    trace.rawPostResult = clone(resolvedPostResult);
    await recordCall(bridge, trace, (b) => b.post(postExec, clone(resolvedPostResult)));
    snapshot('afterPost');
    // Next identical call: denied iff the token was retired; allowed iff still active.
    await recordCall(bridge, trace, (b) => b.pre(execFor(spec.preTool, clone(spec.preArgs), projectDir, 'next-identical-pre', spec.execExtra || {})));
    snapshot('afterNextPre');
    trace.finalState = readJson(path.join(stateRoot, 'pact-filler-state', LEARN_SESSION + '.json'));
    return trace;
  } finally {
    trace.logs = clone(bridge.cap.logs);
    trace.teardown = await bridge.stop();
  }
}

async function runF01() {
  const merge = 'gh pr merge 42 --squash';
  const notify = merge + ' && ./notify.sh';
  const bashPre = { preTool: 'bash', preArgs: { command: merge } };
  const terminalPre = { preTool: 'terminal_send', preArgs: { text: merge } };
  const realDtoSuccess = (projectDir) => ({ value: installedForegroundBashResult(projectDir) });
  const dtoVariant = (mutate) => (projectDir) => {
    const dto = installedForegroundBashResult(projectDir);
    mutate(dto);
    return { value: dto };
  };
  // rc.4 installed @deepseek-ai/dsh-tool-bash and dsh-tool-terminal fixtures.
  // Positive arms use installed-shaped affirmative results (dynamic cwd is
  // each scratch project). Negative DTO arms each change ONE completion,
  // submission, or structural factor so the discriminator proves each guard
  // independently, not just generic failure.
  const specs = [
    { name: 'native-foreground-dto-success-retires', description: 'Installed DSH tool-bash foreground canonical DTO with nested stdout/stderr streams, kind foreground, exitCode 0, signal null, timedOut/aborted false normalizes to flat completed-success shape; pinned post retires token immediately.', command: merge,
      ...bashPre, postResult: realDtoSuccess, expectRetired: true },
    { name: 'compound-merge-success-notify-failure-retires', description: 'Compound command merge succeeded then notify step failed: typed error message string + typed is_interrupt:false reaches pinned PostToolUseFailure and retires.', command: notify,
      preTool: 'bash', preArgs: { command: notify },
      postResult: { isError: true, error: { message: 'Exit code 1\n' + OK_LINE + '\nnotify: failed', info: { name: 'CommandFailedError' } } }, expectRetired: true },
    { name: 'conflict-failed-call-keeps-token', description: 'Failed merge with typed non-interrupt error showing op failure keeps token for retry.', command: merge,
      ...bashPre,
      postResult: { isError: true, error: { message: 'Exit code 1\nX Pull request #42 is not mergeable: checks failing', info: { name: 'CommandFailedError' } } }, expectRetired: false },
    { name: 'unrelated-failed-call-keeps-token', description: 'After mint, a separate unrelated non-merge Bash command ./unrelated.sh fails with typed CommandFailedError; pinned failure hook does not retire the merge token, and the next identical merge pre remains allowed by the still-live token.', command: merge,
      ...bashPre, unrelatedFailureControl: true, postResult: null, expectRetired: false },
    { name: 'known-interruption-keeps-token', description: 'Known interruption (AbortError + aborted signal, is_interrupt:true) keeps token even when message carries a merge success line.', command: merge,
      ...bashPre, execExtra: { signal: AbortSignal.abort() },
      postResult: { isError: true, error: { message: 'Aborted after command output:\n' + OK_LINE, info: { name: 'AbortError' } } }, expectRetired: false },
    { name: 'unknown-interruption-fails-closed-keeps-token', description: 'Unknown interruption: event emits is_interrupt:null; adapter must fail closed as legacy is_interrupt:true, so token stays even with success-looking message.', command: merge,
      ...bashPre,
      postResult: { isError: true, error: { message: 'Killed after command output:\n' + OK_LINE } }, expectRetired: false },
    { name: 'foreground-terminal-send-retires', description: 'Round-4 truthful affirmative completion: installed-schema rc.4 DSH terminal_send foreground result with waitReason session_exit and sessionStatus exited/exitCode 0/signal null, submitted input (submit omitted), full required fields. Only this affirmative completion normalizes its viewport to flat Bash success and retires the token.', command: merge,
      ...terminalPre, postResult: () => ({ value: installedTerminalForegroundResult() }), expectRetired: true },
    { name: 'negative-terminal-exited-nonzero-keeps-token', description: 'Uncertain/failed terminal completion: foreground session_exit result reports sessionStatus exited with exitCode 1 and signal null. Success-looking viewport must stay wrapped {value}; pinned post sees no completed success and the token stays active until next pre consumes a use.', command: merge,
      ...terminalPre, postResult: () => ({ value: uncertainTerminalForegroundResult('exited-nonzero') }), expectRetired: false },
    { name: 'negative-terminal-running-inferred-idle-keeps-token', description: 'Uncertain terminal completion: foreground result has waitReason inferred_idle and sessionStatus running; the command is still running and must stay wrapped {value}; token stays active.', command: merge,
      ...terminalPre, postResult: () => ({ value: uncertainTerminalForegroundResult('running-inferred-idle') }), expectRetired: false },
    { name: 'negative-terminal-timeout-running-keeps-token', description: 'Uncertain terminal completion: foreground wait timed out (waitReason timeout) while sessionStatus is still running; must stay wrapped {value} and keep the token active.', command: merge,
      ...terminalPre, postResult: () => ({ value: uncertainTerminalForegroundResult('timeout-running') }), expectRetired: false },
    { name: 'negative-terminal-timeout-exited-zero-keeps-token', description: 'Waits on an uncertain timeout result: sessionStatus reports exited 0 but waitReason is timeout, not session_exit. Even with success-looking viewport and exitCode 0, not affirmative completion; must stay wrapped {value} and keep token active.', command: merge,
      ...terminalPre, postResult: () => ({ value: uncertainTerminalForegroundResult('timeout-exited-zero') }), expectRetired: false },
    { name: 'negative-terminal-nonnull-signal-keeps-token', description: 'Abnormal terminal exit: waitReason session_exit, sessionStatus exited reports numeric exitCode 0 but non-null signal SIGTERM; not affirmative clean completion, must stay wrapped {value} and keep token active.', command: merge,
      ...terminalPre, postResult: () => ({ value: uncertainTerminalForegroundResult('nonnull-signal') }), expectRetired: false },
    { name: 'negative-terminal-submit-false-keeps-token', description: 'Unsubmitted input control: identical affirmative-looking foreground DTO waitReason session_exit/exited exitCode 0/signal null, but terminal_send input explicitly has submit:false. Text was not submitted, so normalization must stay wrapped {value} and token stays active.', command: merge,
      ...terminalPre, preArgs: { text: merge, submit: false }, postResult: () => ({ value: uncertainTerminalForegroundResult('submit-false') }), expectRetired: false },
    { name: 'negative-terminal-exited-running-contradiction-keeps-token', description: 'Malformed contradictory terminal result: waitReason session_exit claims the wait ended but sessionStatus is still running. Must fail toward keeping wrapped {value}; token stays active.', command: merge,
      ...terminalPre, postResult: () => ({ value: uncertainTerminalForegroundResult('exited-running-contradiction') }), expectRetired: false },
    { name: 'background-terminal-send-keeps-token', description: 'DSH rc.4 terminal_send background returns {kind:background,jobId} and registers a job of kind pty-send; dispatched, not completed, so passthrough {value} does not retire token.', command: merge,
      ...terminalPre, postResult: { value: { kind: 'background', jobId: 'job-42' } }, expectRetired: false },
    { name: 'promoted-terminal-send-keeps-token', description: 'Synthetic unknown-kind terminal control: installed rc.4 terminal_send emits only foreground or background (background registers a pty-send job), never promoted; rc.4 promoted is a bash/pwsh foreground-timeout tool-output kind, not a JobStatus and not a terminal_send output kind. This synthetic terminal value is deliberately not a valid rc.4 bash/pwsh promoted DTO (which requires cwd and timeoutMs). An unknown/dispatched non-foreground kind stays wrapped {value} and does not retire token.', command: merge,
      ...terminalPre, postResult: { value: { kind: 'promoted', jobId: 'job-42', output: '' } }, expectRetired: false },
    { name: 'ask-user-question-positive-mint-control', description: 'Positive control: affirmative answers still mint a token; a real installed foreground Bash DTO success then retires it.', command: merge,
      ...bashPre, postResult: realDtoSuccess, expectRetired: true },
    { name: 'negative-ask-cancel-does-not-mint', description: 'Negative control: a Cancel answer does not mint a merge approval; pre denied and no token exists.', command: merge,
      ...bashPre, answer: 'Cancel', askNegativeControl: true, postResult: null, expectRetired: true },
    { name: 'negative-dto-nonzero-exitCode-keeps-token', description: 'Malformed/failed foreground DTO mutant: exitCode 1 with success-looking nested stdout must stay wrapped {value}, so pinned post sees no completed success and token stays active until next pre consumes a use.', command: merge,
      ...bashPre, postResult: dtoVariant((dto) => { dto.exitCode = 1; }), expectRetired: false },
    { name: 'negative-dto-timedOut-keeps-token', description: 'Foreground DTO mutant: timedOut true even with exitCode 0 and nested success stdout must stay wrapped {value}; token stays active.', command: merge,
      ...bashPre, postResult: dtoVariant((dto) => { dto.timedOut = true; }), expectRetired: false },
    { name: 'negative-dto-aborted-keeps-token', description: 'Foreground DTO mutant: aborted true even with exitCode 0 and nested success stdout must stay wrapped {value}; token stays active.', command: merge,
      ...bashPre, postResult: dtoVariant((dto) => { dto.aborted = true; }), expectRetired: false },
    { name: 'negative-dto-signal-keeps-token', description: 'Foreground DTO mutant: non-null signal SIGTERM even with exitCode 0 and nested success stdout must stay wrapped {value}; token stays active.', command: merge,
      ...bashPre, postResult: dtoVariant((dto) => { dto.signal = 'SIGTERM'; }), expectRetired: false },
    { name: 'negative-dto-wrong-stdout-shape-keeps-token', description: 'Malformed nested DTO mutant: stdout is a bare string instead of the installed {text,truncated} stream object; must stay wrapped {value}, token stays active.', command: merge,
      ...bashPre, postResult: dtoVariant((dto) => { dto.stdout = OK_LINE; }), expectRetired: false },
    { name: 'negative-dto-wrong-stderr-shape-keeps-token', description: 'Malformed nested DTO mutant: stderr is a bare string instead of the installed {text,truncated} stream object; must stay wrapped {value}, token stays active.', command: merge,
      ...bashPre, postResult: dtoVariant((dto) => { dto.stderr = ''; }), expectRetired: false },
    { name: 'negative-dto-missing-stderr-keeps-token', description: 'Malformed partial DTO mutant: stderr stream is absent; must stay wrapped {value}, token stays active.', command: merge,
      ...bashPre, postResult: dtoVariant((dto) => { delete dto.stderr; }), expectRetired: false },
    { name: 'negative-dto-string-exitCode-keeps-token', description: 'Malformed DTO mutant: exitCode is string "0" instead of numeric literal 0; must stay wrapped {value}, token stays active.', command: merge,
      ...bashPre, postResult: dtoVariant((dto) => { dto.exitCode = '0'; }), expectRetired: false },
    { name: 'negative-dto-background-kind-keeps-token', description: 'Non-success kind mutant: otherwise-success nested DTO with kind background is dispatched-not-complete and must stay wrapped {value}; token stays active.', command: merge,
      ...bashPre, postResult: dtoVariant((dto) => { dto.kind = 'background'; }), expectRetired: false },
  ];
  const arms = [];
  for (let index = 0; index < specs.length; index += 1) {
    const armStarted = performance.now();
    const arm = await runF01Arm(specs[index], index, specs.length);
    arms.push(arm);
    progress('arm-complete', { arm: specs[index].name, index: index + 1, total: specs.length, elapsedMs: Math.round(performance.now() - armStarted), exitCode: arm.teardown?.exitCode ?? null, forcedKill: arm.teardown?.forcedKill ?? null });
  }
  progress('legacy-control-begin', { arm: 'archived-pre-fix-d5ae-normalizer' });
  const legacyStarted = performance.now();
  const legacyNormalizerControl = await runLegacyNormalizerControl();
  progress('legacy-control-complete', { arm: 'archived-pre-fix-d5ae-normalizer', elapsedMs: Math.round(performance.now() - legacyStarted), exitCode: legacyNormalizerControl.teardown?.exitCode ?? null });
  progress('run-complete', { mode });
  return { mode: 'f01', environment: envInfo(), worktree: WT, scratch, arms, legacyNormalizerControl };
}

// Negative discriminator for F-RC-01: load the archived pre-fix normalizer
// (git d5ae tools.js bytes, sha256 verified by the runner) from an isolated
// scratch copy. Feed its output into the REAL worker for the same installed
// foreground DTO that the current arm normalizes. The old shape is {value:DTO},
// so pinned post must leave the token active; only the current normalized
// flat result retires. No product file is changed or hot-patched.
async function runLegacyNormalizerControl() {
  const merge = 'gh pr merge 42 --squash';
  const root = path.join(scratch, 'old');
  const projectDir = path.join(root, 'project');
  const stateRoot = path.join(root, 'config');
  mkdirp(projectDir); mkdirp(stateRoot);
  const legacyPath = path.resolve(legacyToolsArg);
  const loadedSha256 = createHash('sha256').update(fs.readFileSync(legacyPath)).digest('hex');
  const bridge = await setupBridge({
    stateRoot, scope: 'f01:legacy-normalizer-control', config: { mode: 'enforce', enforceGates: ['merge_guard_pre'], gates: {} },
  });
  const nativeResult = installedForegroundBashResult(projectDir);
  const control = {
    kind: 'archived_pre_fix_normalizer_output_into_real_worker',
    oldNormalizerLoadedSha256: loadedSha256, nativeResult: clone(nativeResult),
    currentNormalizerOnSameDto: null, oldNormalizedOutput: null, eventSentToWorker: null,
    legacyPost: null, calls: [], tokens: {}, logs: [], finalState: null,
  };
  const snapshot = (label) => { control.tokens[label] = listing(stateRoot); };
  const askQuestion = {
    id: 'merge-confirm', question: 'Confirm merge of PR #42 to main?', header: 'Merge',
    options: [
      { label: 'Yes, merge', description: 'Run `' + merge + '`' },
      { label: 'Cancel', description: 'Abort the merge' },
    ],
    multi_select: false,
  };
  try {
    snapshot('initial');
    await recordCall(bridge, control, (b) => b.pre(execFor('bash', { command: merge }, projectDir, 'legacy-baseline-pre')));
    snapshot('afterBaselinePre');
    const askExec = execFor('ask_user_question', { questions: [askQuestion] }, projectDir, 'legacy-ask');
    await recordCall(bridge, control, (b) => b.post(askExec, { value: { answers: [{ id: 'merge-confirm', selected: ['Yes, merge'] }] } }));
    snapshot('afterAsk');
    const args = { command: merge };
    await recordCall(bridge, control, (b) => b.pre(execFor('bash', clone(args), projectDir, 'legacy-approved-pre')));
    snapshot('afterApprovedPre');
    const postExec = execFor('bash', clone(args), projectDir, 'legacy-approved-pre');
    // Build the EventV1 wrapper with current events.js, then replace its
    // normalized tool.result with the archived old normalizer's output. This
    // isolates the old normalization behavior while keeping the real current
    // worker/Python adapter/pinned hook downstream.
    const currentEvent = events.toolEvent('tool.post', postExec, bridge.cap.ctx, { value: clone(nativeResult) });
    control.currentNormalizerOnSameDto = currentEvent.tool?.result === undefined ? null : clone(currentEvent.tool.result);
    const oldOutput = legacyTools.normalizeToolResult('Bash', clone(args), clone(nativeResult), 'bash');
    control.oldNormalizedOutput = oldOutput === undefined ? null : clone(oldOutput);
    const oldEvent = JSON.parse(JSON.stringify(currentEvent));
    oldEvent.tool.result = oldOutput === undefined ? null : clone(oldOutput);
    control.eventSentToWorker = clone(oldEvent);
    const evalMark = bridge.evaluations.length;
    const logMark = bridge.cap.logs.length;
    let envelope = null; let error = null;
    try { envelope = await bridge.deps.evaluate(oldEvent); }
    catch (e) { error = { name: e?.name ?? 'Error', message: String(e?.message ?? e), code: e?.code ?? null }; }
    const captured = bridge.evaluations.slice(evalMark);
    control.legacyPost = {
      envelope: envelope === undefined || envelope === null ? null : clone(envelope),
      error, events: captured.map((e) => clone(e.event)), evaluations: captured.map((e) => clone(e.envelope)),
      logs: clone(bridge.cap.logs.slice(logMark)),
    };
    control.calls.push({ label: 'archived-old-normalizer-post', result: envelope ? clone(envelope) : null, error, events: captured.map((e) => clone(e.event)), evaluations: captured.map((e) => clone(e.envelope)), logs: clone(bridge.cap.logs.slice(logMark)) });
    snapshot('afterLegacyPost');
    await recordCall(bridge, control, (b) => b.pre(execFor('bash', clone(args), projectDir, 'legacy-next-identical-pre')));
    snapshot('afterNextPre');
    control.finalState = readJson(path.join(stateRoot, 'pact-filler-state', LEARN_SESSION + '.json'));
    return control;
  } finally {
    control.logs = clone(bridge.cap.logs);
    control.teardown = await bridge.stop();
  }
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
  const scenarioScope = 'd7:' + modeName;
  progress('scenario-begin', { scope: scenarioScope });
  const root = path.join(scratch, 'stall-' + modeName);
  const stateRoot = path.join(root, 'config');
  const projectDir = path.join(root, 'project');
  seedStallFixture(stateRoot, projectDir);
  const statePath = path.join(stateRoot, 'pact-filler-state', LEARN_SESSION + '.json');
  const bridge = await setupBridge({
    stateRoot, scope: scenarioScope,
    config: { mode: 'shadow', enforceGates: [], gates: { acceptance_stall_launcher: modeName } },
  });
  const trace = { scenario: modeName, settings: { mode: bridge.settings.mode, gates: bridge.settings.gates, enforceGates: bridge.settings.enforceGates }, workerEnvExport: { CLAUDE_CONFIG_DIR: 'stateRoot' }, calls: [], logs: [], initialFixture: { team: STALL_TEAM, leadSession: LEARN_SESSION, pendingGateIds: ['101', '102', '103', '104', '105'], projectSlug: path.basename(projectDir) } };
  try {
    // Calls 1-5 cross the pinned threshold (allow, allow, deny, deny, deny+turn_stop).
    // Call 6 is an extra persistence probe beyond the threshold: with no changed
    // pending set or user message the pinned launcher must keep denying with intent.
    for (let i = 1; i <= 6; i++) {
      progress('call-begin', { scope: scenarioScope, call: i });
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
      progress('call-complete', { scope: scenarioScope, call: i, returned: result?.kind ?? null, error: error?.name ?? null });
    }
    return trace;
  } finally {
    trace.logs = clone(bridge.cap.logs);
    trace.teardown = await bridge.stop();
  }
}

async function runD7() {
  const started = performance.now();
  const enforce = await runStallScenario('enforce');
  progress('scenario-complete', { scope: 'd7:enforce', elapsedMs: Math.round(performance.now() - started), exitCode: enforce.teardown?.exitCode ?? null, forcedKill: enforce.teardown?.forcedKill ?? null });
  const shadowStarted = performance.now();
  const shadow = await runStallScenario('shadow');
  progress('scenario-complete', { scope: 'd7:shadow', elapsedMs: Math.round(performance.now() - shadowStarted), exitCode: shadow.teardown?.exitCode ?? null, forcedKill: shadow.teardown?.forcedKill ?? null });
  progress('run-complete', { mode: 'd7' });
  return { mode: 'd7', environment: envInfo(), worktree: WT, scratch, scenarios: { enforce, shadow } };
}

const out = mode === 'f01' ? await runF01() : await runD7();
// No process.exit(): with every real worker exited, socket removed and all
// timers cleared above, Node drains stdout and exits naturally.
process.stdout.write(JSON.stringify(out, null, 2) + '\n');
