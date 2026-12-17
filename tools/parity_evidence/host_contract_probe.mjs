#!/usr/bin/env node
// A28 installed-host and pinned-source boundary probe. Read-only outside the
// scratch directory supplied by boundaries.py. Emits one JSON object on stdout.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import crypto from 'node:crypto';
import { pathToFileURL } from 'node:url';

const [wtArg, scratchArg, pythonArg] = process.argv.slice(2);
if (!wtArg || !scratchArg) throw new Error('usage: host_contract_probe.mjs WORKTREE SCRATCH PYTHON');
const WT = path.resolve(wtArg);
const SCRATCH = path.resolve(scratchArg);
const PYTHON = pythonArg || process.execPath;
const ASAR = '/Applications/DeepSeek Harness.app/Contents/Resources/app.asar';
const sha256 = (data) => crypto.createHash('sha256').update(data).digest('hex');
const readText = (p) => fs.readFileSync(p, 'utf8');
const writeJson = (p, v) => { fs.mkdirSync(path.dirname(p), { recursive: true }); fs.writeFileSync(p, JSON.stringify(v, null, 2) + '\n'); };

export function parseAsar(file) {
  const fd = fs.openSync(file, 'r');
  {
    const sz = fs.fstatSync(fd).size;
    const prefix = Buffer.alloc(16);
    if (fs.readSync(fd, prefix, 0, 16, 0) !== 16 || prefix.readUInt32LE(0) !== 4) throw new Error('invalid asar pickle header');
    const headerPickle = prefix.readUInt32LE(4);
    const headerPayload = prefix.readUInt32LE(12);
    if (headerPayload + 4 > headerPickle || headerPayload < 2 || headerPayload > 64 * 1024 * 1024) throw new Error('invalid asar header sizes');
    const headerBuf = Buffer.alloc(headerPayload);
    if (fs.readSync(fd, headerBuf, 0, headerPayload, 16) !== headerPayload) throw new Error('short asar header read');
    const header = JSON.parse(headerBuf.toString('utf8'));
    const base = 8 + headerPickle;
    if (!Number.isSafeInteger(base) || base > sz) throw new Error('asar data base outside file');
    const lookup = (name) => {
      let node = header;
      for (const part of String(name).split('/')) {
        if (!node || !node.files || !Object.prototype.hasOwnProperty.call(node.files, part)) throw new Error('asar entry missing: ' + name);
        node = node.files[part];
      }
      return node;
    };
    const read = (name) => {
      const node = lookup(name);
      if (!node || typeof node !== 'object' || node.files || node.unpacked) throw new Error('asar entry is not a packed file: ' + name);
      const offset = Number(node.offset), size = Number(node.size);
      if (!Number.isSafeInteger(offset) || !Number.isSafeInteger(size) || offset < 0 || size < 0 || base + offset + size > sz) throw new Error('asar entry bounds invalid: ' + name);
      const buf = Buffer.alloc(size);
      if (size > 0 && fs.readSync(fd, buf, 0, size, base + offset) !== size) throw new Error('short asar entry read: ' + name);
      return buf;
    };
    return { header, read, fileSize: sz, close() { fs.closeSync(fd); } };
  }
}

function sha256File(file) {
  const h = crypto.createHash('sha256'); const fd = fs.openSync(file, 'r'); const buf = Buffer.alloc(1024 * 1024);
  try { let n; while ((n = fs.readSync(fd, buf, 0, buf.length, null)) > 0) h.update(buf.subarray(0, n)); return h.digest('hex'); } finally { fs.closeSync(fd); }
}

const asar = parseAsar(ASAR);
const asarSha256 = sha256File(ASAR);
const DSH_SRC = 'dsh/node_modules/@deepseek-ai/';
const sourceNames = [
  DSH_SRC + 'dsh-tools/src/contracts.ts',
  DSH_SRC + 'dsh-tools/src/events.ts',
  DSH_SRC + 'dsh-tools/src/pipeline.ts',
  DSH_SRC + 'dsh-agent/src/runtime-types.ts',
  DSH_SRC + 'dsh-agent-loop/src/agent.ts',
  DSH_SRC + 'dsh-jobs/src/index.ts',
  DSH_SRC + 'dsh-jobs/src/view.ts',
  DSH_SRC + 'dsh-subagent/src/index.ts',
  DSH_SRC + 'dsh-subagent/src/types.ts',
];
const hostSources = {};
for (const name of sourceNames) {
  const bytes = asar.read(name);
  hostSources[name] = { bytes: bytes.length, sha256: sha256(bytes) };
}
// The full extracted type/API sources are returned to Python for fail-closed
// hash and literal validation; this script itself never trusts a cached path.
function entryText(name) { return asar.read(name).toString('utf8'); }
const contracts = {
  'dsh-tools/src/contracts.ts': entryText(DSH_SRC + 'dsh-tools/src/contracts.ts'),
  'dsh-tools/src/events.ts': entryText(DSH_SRC + 'dsh-tools/src/events.ts'),
  'dsh-tools/src/pipeline.ts': entryText(DSH_SRC + 'dsh-tools/src/pipeline.ts'),
  'dsh-agent/src/runtime-types.ts': entryText(DSH_SRC + 'dsh-agent/src/runtime-types.ts'),
  'dsh-agent-loop/src/agent.ts': entryText(DSH_SRC + 'dsh-agent-loop/src/agent.ts'),
  'dsh-jobs/src/index.ts': entryText(DSH_SRC + 'dsh-jobs/src/index.ts'),
  'dsh-jobs/src/view.ts': entryText(DSH_SRC + 'dsh-jobs/src/view.ts'),
  'dsh-subagent/src/index.ts': entryText(DSH_SRC + 'dsh-subagent/src/index.ts'),
  'dsh-subagent/src/types.ts': entryText(DSH_SRC + 'dsh-subagent/src/types.ts'),
};

// Scan every JS/TS/JSON/Markdown entry up to 3 MB for Claude-Code hook-channel
// literals. (The installed SDK may contain other Subagent* identifiers; only
// whole-token occurrences of the Claude-Code channel names are counted.)
const sourceTokens = ['SubagentStop', 'transcript_path', 'last_assistant_message', 'background_tasks', 'stop_hook_active', 'hook_event_name'];
const tokenCounts = Object.fromEntries(sourceTokens.map((t) => [t, 0]));
const tokenFiles = Object.fromEntries(sourceTokens.map((t) => [t, []]));
let scannedFiles = 0, scannedBytes = 0, skippedOversize = 0;
const textExt = new Set(['.ts', '.js', '.mjs', '.cjs', '.json', '.md']);
function scanNode(node, prefix) {
  if (!node || typeof node !== 'object' || node.files) return;
  const size = Number(node.size);
  if (!Number.isSafeInteger(size) || node.unpacked || !textExt.has(path.extname(prefix))) return;
  if (size > 3_000_000) { skippedOversize += 1; return; }
  const text = asar.read(prefix).toString('utf8'); scannedFiles += 1; scannedBytes += size;
  for (const token of sourceTokens) {
    const hits = (text.match(new RegExp('\\b' + token + '\\b', 'g')) || []).length;
    if (hits) { tokenCounts[token] += hits; if (tokenFiles[token].length < 10) tokenFiles[token].push(prefix); }
  }
}
function walkTree(node, prefix) {
  if (!node || typeof node !== 'object') return;
  if (node.files) { for (const [name, child] of Object.entries(node.files)) walkTree(child, prefix ? prefix + '/' + name : name); return; }
  scanNode(node, prefix);
}
walkTree(asar.header, '');
asar.close();

// Pinned hook source is read from the worktree, never from ~/.pact or vendor-installed live state.
const HOOKS = path.join(WT, 'vendor/pact-plugin/pact-plugin/hooks');
const pinnedNames = ['hooks.json', 'track_files.py', 'file_tracker.py', 'validate_handoff.py', 'acceptance_stall_gate.py', 'acceptance_stall_launcher.py'];
const pinnedSources = {};
for (const name of pinnedNames) {
  const p = path.join(HOOKS, name); const bytes = fs.readFileSync(p);
  pinnedSources[name] = { path: p, bytes: bytes.length, sha256: sha256(bytes) };
}

const result = {
  schemaVersion: 1,
  tool: { node: process.execPath, nodeVersion: process.version, script: path.basename(new URL(import.meta.url).pathname), scriptSha256: sha256File(new URL(import.meta.url).pathname), python: PYTHON },
  timestampUtc: new Date().toISOString(),
  installedHost: { asarPath: ASAR, asarSha256, asarBytes: asar.fileSize, sources: hostSources, contracts },
  tokenScan: { tokens: sourceTokens, counts: tokenCounts, files: tokenFiles, scannedFiles, scannedBytes, skippedOversize, extensions: [...textExt], maxEntryBytes: 3_000_000 },
  pinned: { hooksRoot: HOOKS, sources: pinnedSources },
};

// The real worker and adapter imports happen only in the live-control lane.
const adapter = await import(pathToFileURL(path.join(WT, 'adapters/dsh/index.js')).href);
const { HarnessWorker } = await import(pathToFileURL(path.join(WT, 'adapters/dsh/lib/worker.js')).href);
const decisions = await import(pathToFileURL(path.join(WT, 'adapters/dsh/lib/decisions.js')).href);
const toolsLib = await import(pathToFileURL(path.join(WT, 'adapters/dsh/lib/tools.js')).href);
const adapterRoot = path.join(WT, 'adapters/dsh');
const adapterRelFiles = ['package.json', 'index.js', ...fs.readdirSync(path.join(adapterRoot, 'lib')).filter((n) => n.endsWith('.js')).sort().map((n) => 'lib/' + n)];
const adapterFiles = {};
for (const rel of adapterRelFiles) { const fp = path.join(adapterRoot, rel); adapterFiles[rel] = { bytes: fs.statSync(fp).size, sha256: sha256File(fp) }; }
result.adapter = { index: path.join(adapterRoot, 'index.js'), indexSha256: adapterFiles['index.js'].sha256, packageVersion: JSON.parse(readText(path.join(adapterRoot, 'package.json'))).version, files: adapterFiles };

function makeCtx(services = {}) {
  const listeners = new Map(); const logs = { info: [], warn: [], error: [], debug: [] };
  const logger = { info: (...a) => logs.info.push(a.map(String).join(' ')), warn: (...a) => logs.warn.push(a.map(String).join(' ')), error: (...a) => logs.error.push(a.map(String).join(' ')), debug: (...a) => logs.debug.push(a.map(String).join(' ')) };
  return {
    logs,
    ctx: {
      logger, get(name) { return services[name]; },
      on(event, fn) { if (!listeners.has(event)) listeners.set(event, []); listeners.get(event).push(fn); return () => {}; },
      listenersFor(event) { return [...(listeners.get(event) || [])]; },
      async emit(event, ...args) { const out = []; for (const fn of listeners.get(event) || []) out.push(await fn(...args)); return out; },
    },
  };
}

function workerEnv() {
  const env = { ...process.env };
  env.PYTHONPATH = path.join(WT, 'python/src');
  env.PACT_PLUGIN_ROOT = path.join(WT, 'vendor/pact-plugin/pact-plugin');
  env.PACT_DISPATCH_VARIETY_MODE = 'deny';
  env.PYTHONDONTWRITEBYTECODE = '1';
  return env;
}

function seedAcceptanceStall(stateRoot, project) {
  const TEAM = 'session-acceptance-stall';
  const LEAD = 'aaaaaaaa-0000-4000-8000-000000000101';
  fs.mkdirSync(project, { recursive: true });
  const members = Array.from({ length: 5 }, (_, i) => ({ name: `coder-${i + 1}`, agentId: `coder-${i + 1}@${TEAM}`, agentType: 'pact-backend-coder' }));
  members.push({ name: 'secretary', agentId: `secretary@${TEAM}`, agentType: 'pact-secretary' });
  writeJson(path.join(stateRoot, 'teams', TEAM, 'config.json'), { leadSessionId: LEAD, members });
  writeJson(path.join(stateRoot, 'pact-sessions', path.basename(project), LEAD, 'pact-session-context.json'), { session_id: LEAD, project_dir: project, team_name: TEAM });
  for (let i = 1; i <= 5; i += 1) {
    const sub = { understanding: 'probe fixture', most_likely_wrong: 'fixture arity', least_confident_item: 'fixture shape', first_action: 'invoke counted call', variety_acknowledgment: { rationale_articulates_this_dispatch: 'yes' }, reasoning_reconstruction: { decision_attribution: 'measured terminal seam', assumption_trace: 'dynamic revisions', contingency_clause: 'report a source contradiction' } };
    writeJson(path.join(stateRoot, 'tasks', TEAM, `${100 + i}.json`), { id: String(100 + i), subject: `coder-${i}: TEACHBACK for boundary probe`, status: 'in_progress', owner: `coder-${i}`, blocks: [String(200 + i)], metadata: { teachback_submit: sub } });
    writeJson(path.join(stateRoot, 'tasks', TEAM, `${200 + i}.json`), { id: String(200 + i), subject: `coder-${i}: boundary probe work`, status: 'pending', owner: `coder-${i}`, blockedBy: [String(100 + i)], metadata: {} });
  }
  return { TEAM, LEAD };
}

// ─── F05: real pinned launcher through the real Python worker and adapter wire ───
async function f05Control() {
  const root = path.join(SCRATCH, 'f05'); const project = path.join(root, 'project'); const stateRoot = path.join(root, 'state');
  fs.mkdirSync(root, { recursive: true });
  const { TEAM, LEAD } = seedAcceptanceStall(stateRoot, project);
  const worker = new HarnessWorker({ python: PYTHON, pluginRoot: path.join(WT, 'vendor/pact-plugin/pact-plugin'), stateRoot, env: workerEnv(), logger: { warn: (...a) => (result.f05WorkerWarnings ||= []).push(a.join(' ')) } });
  try {
    const { ctx, logs } = makeCtx({});
    const settings = adapter.normalizeConfig({ mode: 'enforce', stateRoot });
    const deps = adapter.dependenciesFor(ctx, worker);
    const evaluations = [];
    const evaluate = deps.evaluate;
    deps.evaluate = async (event) => { const env = await evaluate(event); evaluations.push({ event, envelope: env }); return env; };
    await adapter.wire(ctx, settings, deps);
    const agent = { session: { id: LEAD, header: { cwd: project, origin: 'root' } }, name: 'lead' };
    const calls = [];
    for (let i = 1; i <= 5; i += 1) {
      const beforeWarnings = logs.warn.length;
      const exec = { callId: `probe-write-${i}`, name: 'Write', arguments: { file_path: path.join(project, `probe-write-${i}.txt`), content: '' }, agent };
      const outcomes = await ctx.emit('tools/pre-execute', exec, async () => ({ kind: 'allow' }));
      const decision = outcomes.length ? outcomes[outcomes.length - 1] : undefined;
      const captured = evaluations[evaluations.length - 1];
      calls.push({ call: i, decision: decision === undefined ? null : decision, decisionKeys: decision && typeof decision === 'object' ? Object.keys(decision) : [], envelope: captured?.envelope ?? null, eventKind: captured?.event?.kind ?? null, newWarnings: logs.warn.slice(beforeWarnings), envelopeDirectiveKinds: (captured?.envelope?.directives || []).map((d) => d.kind), envelopeDenyRules: (captured?.envelope?.directives || []).filter((d) => d.kind === 'deny').map((d) => d.rule ?? null) });
    }
    const fifth = calls[4];
    const turnStop = fifth.envelope?.directives?.find((d) => d.kind === 'turn_stop');
    const deny = fifth.envelope?.directives?.find((d) => d.kind === 'deny');
    const reason = typeof fifth.decision?.reason === 'string' ? fifth.decision.reason : '';
    const checks = {
      realWorkerEnvelopeVersion2: fifth.envelope?.v === 2,
      call5EnvelopeHasDenyAndTurnStop: Boolean(deny) && Boolean(turnStop) && turnStop?.continue === false && typeof turnStop?.stop_reason === 'string' && turnStop.stop_reason.length > 0,
      call5HostKindDeny: fifth.decision?.kind === 'deny',
      strictHostKeysOnly: JSON.stringify([...fifth.decisionKeys].sort()) === JSON.stringify(['kind', 'reason']),
      noUnsupportedHostFields: !('continue' in (fifth.decision || {})) && !('stopReason' in (fifth.decision || {})) && !('continue' in (fifth.decision || {})) && !('stop_reason' in (fifth.decision || {})) && !('concludeTurn' in (fifth.decision || {})),
      visibleGuidancePresent: reason.includes('PACT_TURN_STOP_GUIDANCE') && reason.includes('Stop now instead of retrying or calling more tools.') && reason.includes('host cannot end the turn automatically'),
      originalStopReasonVisible: Boolean(turnStop?.stop_reason) && reason.includes(turnStop.stop_reason),
      warningLogTurnStopRequested: logs.warn.some((line) => line.includes('turn_stop_requested') && line.includes('"shadowed":false')),
      earlierCallsCarryNoTurnStop: calls.slice(0, 4).every((c) => !decisions.turnStopOf(c.envelope)),
      call5TurnStopFromPinnedAcceptanceStall: deny?.rule === 'acceptance_stall_launcher' && reason.includes('(gate: acceptance_stall_launcher)'),
      call5AcceptanceStallDirectivePresent: fifth.envelope?.directives?.some((d) => d.kind === 'deny' && d.rule === 'acceptance_stall_launcher') === true,
      observedBootstrapGateCoDenialReportedNotHidden: calls.every((c) => c.envelope?.directives?.some((d) => d.kind === 'deny' && d.rule === 'bootstrap_gate') === true),
    };
    return { boundary: 'installed-host + real pinned-hook worker control', realWorkerProcess: true, workerProtocol: 'pact_harness serve over private unix socket', hookSource: pinnedSources['acceptance_stall_gate.py'], launcherSource: pinnedSources['acceptance_stall_launcher.py'], commandDescription: 'adapter.wire(tools/pre-execute) -> HarnessWorker.evaluate(tool.pre Write) x5 -> pinned acceptance_stall_launcher.py/gate', settings: { mode: settings.mode }, calls, checks, pass: Object.values(checks).every(Boolean), warningText: reason, hostObservation: { preExecuteContract: 'PreToolDecision kinds allow|deny|cancel|ask only; deny materializes a failed canonical result. concludeTurn exists only on ToolExecutionSuccess; PreToolDecision cannot end a turn gracefully.', operatorInstruction: 'The adapter appends explicit PACT_TURN_STOP_GUIDANCE to the deny reason; the model/operator must stop. This is visible text, not host-enforced turn termination.' }, warnings: logs.warn };
  } finally { await worker.stop(); }
}

result.f05 = await f05Control();

function parseDiagnostic(line, prefix) {
  if (!line.startsWith(prefix)) return null;
  try { return JSON.parse(line.slice(prefix.length)); } catch { return { unparsed: line.slice(prefix.length) }; }
}
function makeWorker(stateRoot, loggerWarnings) {
  return new HarnessWorker({ python: PYTHON, pluginRoot: path.join(WT, 'vendor/pact-plugin/pact-plugin'), stateRoot, env: workerEnv(), logger: { warn: (...a) => loggerWarnings.push(a.map(String).join(' ')) } });
}

// ─── F04: installed optional-jobs contract and real adapter/worker controls ───
async function f04Control() {
  const root = path.join(SCRATCH, 'f04'); const stateRoot = path.join(root, 'state'); const project = path.join(root, 'project');
  fs.mkdirSync(project, { recursive: true });
  const SESSION = 'bbbbbbbb-0000-4000-8000-000000000202';
  const workerWarnings = [];
  const jobs = [
    { id: 'job-running', kind: 'terminal', label: 'npm test --watch', owner: SESSION, status: 'running', output: { total: 1, earliest: 0 } },
    { id: 'job-stopping', kind: 'agent', label: 'coder subagent', owner: SESSION, status: 'stopping', output: { total: 2, earliest: 0 } },
    { id: 'job-completed', kind: 'terminal', label: 'finished build', owner: SESSION, status: 'completed', output: { total: 0, earliest: 0 } },
    { id: 'job-killed', kind: 'terminal', label: 'killed build', owner: SESSION, status: 'killed', output: { total: 0, earliest: 0 } },
    { id: 'job-failed', kind: 'terminal', label: 'failed build', owner: SESSION, status: 'failed', output: { total: 0, earliest: 0 } },
    { id: 'job-other-owner', kind: 'terminal', label: 'foreign owned', owner: 'another-session', status: 'running', output: { total: 0, earliest: 0 } },
    { id: 'job-unowned', kind: 'terminal', label: 'unowned', status: 'running', output: { total: 0, earliest: 0 } },
    { id: 'job-unknown-status', kind: 'custom', label: '  queued\nlabel  ', owner: SESSION, status: 'queued', output: { total: 0, earliest: 0 } },
  ];
  const worker = makeWorker(stateRoot, workerWarnings);
  async function runCase(name, services, callerSink = []) {
    const { ctx, logs } = makeCtx(services);
    const settings = adapter.normalizeConfig({ mode: 'enforce', stateRoot });
    const deps = adapter.dependenciesFor(ctx, worker);
    const evaluate = deps.evaluate; const evaluations = [];
    deps.evaluate = async (event) => { const envelope = await evaluate(event); evaluations.push({ event, envelope }); return envelope; };
    await adapter.wire(ctx, settings, deps);
    const steered = [];
    const agent = { session: { id: SESSION, header: { cwd: project, origin: 'root' } }, name: 'lead', steer: async (msg) => { steered.push(msg); } };
    const started = Date.now();
    const outcomes = await ctx.emit('agent/turn-stopping', { agent, turn: 7, signal: new AbortController().signal });
    const elapsedMs = Date.now() - started;
    const turnEvent = evaluations.find((e) => e.event?.kind === 'turn.stop') || null;
    const diagnostics = logs.warn.map((line) => parseDiagnostic(line, 'pact-dsh: JOBS_SERVICE_UNAVAILABLE ')).filter(Boolean);
    return { name, callerSeen: callerSink, elapsedMs, warnings: logs.warn, jobsDiagnostics: diagnostics, evaluatedKinds: evaluations.map((e) => e.event?.kind), evaluatedPayload: turnEvent?.event?.payload ?? null, payloadOwnKeys: turnEvent ? Object.keys(turnEvent.event.payload || {}).sort() : [], envelopeDirectiveKinds: (turnEvent?.envelope?.directives || []).map((d) => d.kind), steeredCount: steered.length, listenerReturnsUndefined: outcomes.every((v) => v === undefined) };
  }
  try {
    const seen = [];
    const cases = {};
    cases.absent = await runCase('absent', {});
    cases.present = await runCase('present', { jobs: { async list(caller) { seen.push(caller); return jobs; } } }, seen);
    cases.rejecting = await runCase('rejecting', { jobs: { async list() { throw new Error('jobs offline'); } } });
    cases.invalidShape = await runCase('invalidShape', { jobs: { async list() { return { not: 'an array' }; } } });
    cases.hanging = await runCase('hanging', { jobs: { list() { return new Promise(() => {}); } } });
    const expected = [
      { id: 'job-running', type: 'terminal', status: 'running', command: 'npm test --watch' },
      { id: 'job-stopping', type: 'agent', status: 'stopping', command: 'coder subagent' },
      { id: 'job-unknown-status', type: 'custom', status: 'queued', command: 'queued label' },
    ];
    const checks = {
      presentListsCallerSessionExactly: JSON.stringify(seen) === JSON.stringify([SESSION]),
      presentMapsOnlyActiveOwnedJobsInOrder: JSON.stringify(cases.present.evaluatedPayload?.background_tasks) === JSON.stringify(expected),
      presentTerminalAndForeignAndUnownedExcluded: Array.isArray(cases.present.evaluatedPayload?.background_tasks) && cases.present.evaluatedPayload.background_tasks.length === 3,
      presentDoesNotSynthesizeSessionCrons: !cases.present.payloadOwnKeys.includes('session_crons'),
      absentHasVisibleWarningAndNoEmptySuccess: cases.absent.jobsDiagnostics.length === 1 && cases.absent.jobsDiagnostics[0].code === 'JOBS_SERVICE_UNAVAILABLE' && cases.absent.jobsDiagnostics[0].reason === 'jobs-service-unavailable' && !cases.absent.payloadOwnKeys.includes('background_tasks'),
      rejectingFailsVisible: cases.rejecting.jobsDiagnostics.some((d) => d.reason.includes('jobs-list-threw') && d.reason.includes('jobs offline')) && !cases.rejecting.payloadOwnKeys.includes('background_tasks'),
      invalidShapeFailsVisible: cases.invalidShape.jobsDiagnostics.some((d) => d.reason === 'jobs-list-invalid-shape') && !cases.invalidShape.payloadOwnKeys.includes('background_tasks'),
      hangingIsBoundedTimeoutWarning: cases.hanging.jobsDiagnostics.some((d) => d.reason === 'jobs-list-timeout') && !cases.hanging.payloadOwnKeys.includes('background_tasks') && cases.hanging.elapsedMs >= 900 && cases.hanging.elapsedMs < 2500,
      realWorkerSawTurnStopEvent: cases.present.evaluatedKinds.includes('turn.stop') && cases.absent.evaluatedKinds.includes('turn.stop'),
    };
    return { boundary: 'installed-host type/API surface + real adapter handler and real worker with plain injected services', installedStatic: 'ctx.jobs is optional; JobRegistry.list(caller?: SessionId): JobView[]; JobView.label is the producer-supplied one-line label; output is its metadata shape.', adapterControls: cases, expectedMappedJobs: expected, checks, pass: Object.values(checks).every(Boolean), reachability: { livePactPluginContextJobsService: 'not-observed', liveLlmTurnSteering: 'not-observed', reason: 'This probe invokes the real adapter handler with plain fixture services and a real worker; it cannot inspect the live PACT profile Cordis context or steer a live LLM turn.' }, warningText: cases.absent.warnings.find((w) => w.includes('JOBS_SERVICE_UNAVAILABLE')) || '', workerWarnings };
  } finally { await worker.stop(); }
}

// ─── F07: pinned single-path trackers + real adapter/worker patch controls ───
async function f07Control() {
  const root = path.join(SCRATCH, 'f07'); const stateRoot = path.join(root, 'state'); const project = path.join(root, 'project');
  fs.mkdirSync(project, { recursive: true });
  const SESSION = 'cccccccc-0000-4000-8000-000000000303';
  const workerWarnings = []; const worker = makeWorker(stateRoot, workerWarnings);
  const patchCases = [
    { name: 'single-add', patch: '*** Begin Patch\n*** Add File: src/only.txt\n+one\n*** End Patch', expectKind: 'single', expectPath: 'src/only.txt' },
    { name: 'single-update', patch: '*** Begin Patch\n*** Update File: src/existing.txt\n@@\n-old\n+new\n*** End Patch', expectKind: 'single', expectPath: 'src/existing.txt' },
    { name: 'multi-add-two-targets', patch: '*** Begin Patch\n*** Add File: src/a.txt\n+a\n*** Add File: src/b.txt\n+b\n*** End Patch', expectKind: 'limited' },
    { name: 'single-delete', patch: '*** Begin Patch\n*** Delete File: src/old.txt\n*** End Patch', expectKind: 'limited' },
    { name: 'move-and-update', patch: '*** Begin Patch\n*** Update File: src/a.txt\n*** Move to: src/b.txt\n@@\n-x\n+y\n*** End Patch', expectKind: 'limited' },
  ];
  try {
    const cases = [];
    for (const c of patchCases) {
      const { ctx, logs } = makeCtx({}); const settings = adapter.normalizeConfig({ mode: 'enforce', stateRoot });
      const deps = adapter.dependenciesFor(ctx, worker); const evaluate = deps.evaluate; const evaluations = [];
      deps.evaluate = async (event) => { const envelope = await evaluate(event); evaluations.push({ event, envelope }); return envelope; };
      await adapter.wire(ctx, settings, deps);
      const rawArgs = { patch: c.patch }; const beforeArgs = JSON.stringify(rawArgs);
      const exec = { callId: `patch-${c.name}`, name: 'apply_patch', arguments: rawArgs, agent: { session: { id: SESSION, header: { cwd: project, origin: 'root' } }, name: 'lead' } };
      const planPure = toolsLib.inspectPatchTargets('apply_patch', rawArgs);
      const outcomes = await ctx.emit('tools/pre-execute', exec, async () => ({ kind: 'allow' }));
      const hostDecision = outcomes.length ? outcomes[0] : null;
      const patchDiagnostics = logs.warn.map((line) => parseDiagnostic(line, 'pact-dsh: PATCH_TRACKING_LIMITED ')).filter(Boolean);
      const toolEvent = evaluations.find((e) => e.event?.kind === 'tool.pre')?.event || null;
      cases.push({ name: c.name, purePlan: planPure, nativeNameAfter: exec.name, nativeArgsUnchanged: JSON.stringify(exec.arguments) === beforeArgs, nativeArgsStillOnlyPatch: JSON.stringify(Object.keys(exec.arguments)) === JSON.stringify(['patch']), hostDecision: hostDecision ?? null, hostDecisionKeys: hostDecision && typeof hostDecision === 'object' ? Object.keys(hostDecision).sort() : [], hostDecisionKind: hostDecision && typeof hostDecision === 'object' ? hostDecision.kind ?? null : null, normalizedInput: toolEvent?.tool?.input ?? null, canonical: toolEvent?.tool?.canonical ?? null, patchDiagnostics, warningLines: logs.warn.filter((l) => l.includes('PATCH_TRACKING_LIMITED')), evaluatedKinds: evaluations.map((e) => e.event?.kind), envelopeDirectiveKinds: (evaluations.find((e) => e.event?.kind === 'tool.pre')?.envelope?.directives || []).map((d) => d.kind) });
    }
    const by = Object.fromEntries(cases.map((c) => [c.name, c]));
    const limited = cases.filter((c) => c.purePlan.kind === 'limited');
    // Non-enforced controls: shadow and off must warn honestly and must NOT
    // claim/return refusal. They reach the real worker boundary with no partial
    // file_path; native args remain untouched. Only enforce refuses.
    const nonEnforcedControls = [];
    for (const guardMode of ['shadow', 'off']) {
      const { ctx, logs } = makeCtx({});
      const settings = adapter.normalizeConfig({ mode: 'shadow', enforceGates: [], gates: { worktree_guard: guardMode }, stateRoot });
      const deps = adapter.dependenciesFor(ctx, worker); const evaluate = deps.evaluate; const evaluations = [];
      deps.evaluate = async (event) => { const envelope = await evaluate(event); evaluations.push({ event, envelope }); return envelope; };
      await adapter.wire(ctx, settings, deps);
      const rawArgs = { patch: patchCases.find((c) => c.name === 'multi-add-two-targets').patch }; const beforeArgs = JSON.stringify(rawArgs);
      const exec = { callId: `patch-limited-${guardMode}`, name: 'apply_patch', arguments: rawArgs, agent: { session: { id: SESSION, header: { cwd: project, origin: 'root' } }, name: 'lead' } };
      const outcomes = await ctx.emit('tools/pre-execute', exec, async () => ({ kind: 'allow' }));
      const hostDecision = outcomes.length ? outcomes[0] : null;
      const diagnostics = logs.warn.map((line) => parseDiagnostic(line, 'pact-dsh: PATCH_TRACKING_LIMITED ')).filter(Boolean);
      const toolEvent = evaluations.find((e) => e.event?.kind === 'tool.pre')?.event || null;
      const warningLines = logs.warn.filter((l) => l.includes('PATCH_TRACKING_LIMITED'));
      nonEnforcedControls.push({ name: `limited-${guardMode}`, guardMode, purePlan: toolsLib.inspectPatchTargets('apply_patch', rawArgs), hostDecision: hostDecision ?? null, hostDecisionKeys: hostDecision && typeof hostDecision === 'object' ? Object.keys(hostDecision).sort() : [], hostDecisionKind: hostDecision && typeof hostDecision === 'object' ? hostDecision.kind ?? null : null, nativeNameAfter: exec.name, nativeArgsUnchanged: JSON.stringify(exec.arguments) === beforeArgs, nativeArgsStillOnlyPatch: JSON.stringify(Object.keys(exec.arguments)) === JSON.stringify(['patch']), normalizedInput: toolEvent?.tool?.input ?? null, canonical: toolEvent?.tool?.canonical ?? null, warnings: diagnostics, warningLines, evaluatedKinds: evaluations.map((e) => e.event?.kind), envelopeDirectiveKinds: (evaluations.find((e) => e.event?.kind === 'tool.pre')?.envelope?.directives || []).map((d) => d.kind) });
    }
    const repairGuidance = 'Split the edit into separate apply_patch calls, each with exactly one unambiguous Add File or Update File header; do not use Delete File, Move to, Rename, Copy, or multiple files in one patch.';
    const strictLimitedDenial = (c) => !!c.hostDecision && c.hostDecisionKind === 'deny'
      && JSON.stringify(c.hostDecisionKeys) === JSON.stringify(['kind', 'reason'])
      && typeof c.hostDecision.reason === 'string'
      && c.hostDecision.reason.includes('PATCH_TRACKING_LIMITED (' + c.purePlan.reason + ')')
      && c.hostDecision.reason.includes('worktree guard refused it before execution')
      && c.hostDecision.reason.includes(repairGuidance);
    const shadowOffWarningsHonest = nonEnforcedControls.length === 2 && nonEnforcedControls.every((c) => c.guardMode === c.name.replace('limited-', '') && c.warnings.length === 1 && c.warnings[0].code === 'PATCH_TRACKING_LIMITED' && c.warnings[0].reason === 'multiple_targets' && c.warnings[0].targetCount === 2 && c.warnings[0].worktreeGuardMode === c.guardMode && c.warningLines.length === 1 && c.warningLines[0].includes('"worktreeGuardMode":"' + c.guardMode + '"') && !c.warningLines[0].includes('refused it before execution'));
    const shadowOffNotRefusedReachesWorker = nonEnforcedControls.length === 2 && nonEnforcedControls.every((c) => c.hostDecisionKind !== 'deny' && !c.hostDecisionKeys.includes('reason') && c.purePlan.kind === 'limited' && c.evaluatedKinds.includes('tool.pre') && c.envelopeDirectiveKinds.length > 0);
    const shadowOffNoPartialPathOrMutation = nonEnforcedControls.length === 2 && nonEnforcedControls.every((c) => !!c.normalizedInput && !('file_path' in c.normalizedInput) && JSON.stringify(Object.keys(c.normalizedInput)) === JSON.stringify(['patch']) && c.nativeNameAfter === 'apply_patch' && c.nativeArgsUnchanged && c.nativeArgsStillOnlyPatch);
    const checks = {
      singleAddTrackedForOneTarget: by['single-add'].purePlan.kind === 'single' && by['single-add'].purePlan.file_path === 'src/only.txt' && by['single-add'].normalizedInput?.file_path === 'src/only.txt' && by['single-add'].patchDiagnostics.length === 0,
      singleUpdateTrackedForOneTarget: by['single-update'].purePlan.kind === 'single' && by['single-update'].normalizedInput?.file_path === 'src/existing.txt' && by['single-update'].patchDiagnostics.length === 0,
      multiTargetLimitedWithWarning: by['multi-add-two-targets'].purePlan.kind === 'limited' && by['multi-add-two-targets'].purePlan.targetCount === 2 && by['multi-add-two-targets'].patchDiagnostics.length === 1 && by['multi-add-two-targets'].patchDiagnostics[0].code === 'PATCH_TRACKING_LIMITED' && by['multi-add-two-targets'].patchDiagnostics[0].targetCount === 2,
      multiTargetNoPartialFilePath: !('file_path' in (by['multi-add-two-targets'].normalizedInput || {})) && !('file_path' in (by['multi-add-two-targets'].purePlan || {})),
      deleteAndMoveLimitedNoPartialTracking: ['single-delete', 'move-and-update'].every((n) => by[n].purePlan.kind === 'limited' && by[n].patchDiagnostics.length === 1 && !('file_path' in (by[n].normalizedInput || {}))),
      nativeToolNameAndArgumentsUntouched: cases.every((c) => c.nativeNameAfter === 'apply_patch' && c.nativeArgsUnchanged && c.nativeArgsStillOnlyPatch),
      everyLimitedCaseWarned: limited.length === 3 && limited.every((c) => c.patchDiagnostics[0]?.code === 'PATCH_TRACKING_LIMITED' && typeof c.patchDiagnostics[0]?.reason === 'string' && c.patchDiagnostics[0]?.worktreeGuardMode === 'enforce' && c.warningLines.length === 1),
      singleTargetWorkerSawToolPreEvents: ['single-add', 'single-update'].every((n) => by[n].evaluatedKinds.includes('tool.pre') && by[n].envelopeDirectiveKinds.length > 0),
      limitedCasesRefusedBeforeWorkerOrAsk: limited.length === 3 && limited.every((c) => c.hostDecisionKind === 'deny' && c.evaluatedKinds.length === 0 && c.envelopeDirectiveKinds.length === 0 && c.normalizedInput === null && c.canonical === null),
      limitedCasesStrictHostDenyWithRepairGuidance: limited.every(strictLimitedDenial),
      limitedDiagnosticEnforcementVisible: limited.every((c) => c.patchDiagnostics[0]?.worktreeGuardMode === 'enforce') && ['single-add', 'single-update'].every((n) => by[n].hostDecisionKind !== 'deny'),
      shadowOffWarningsHonest,
      shadowOffNotRefusedReachesWorker,
      shadowOffNoPartialPathOrMutation,
    };
    const resultF07 = { boundary: 'pinned hook source contract + real adapter and worker controls', enforcement: 'worktree_guard mode enforce: a limited native apply_patch receives a strict host PreToolDecision {kind:"deny",reason:<PATCH_TRACKING_LIMITED + repair guidance>} before the worker/ask path; the worker is not called for refused limited cases. Single unambiguous Add/Update targets still reach the real worker and pinned hook boundary.', limitedRepairGuidance: repairGuidance, nonEnforcedControls, shadowOffWarningText: nonEnforcedControls.map((c) => c.warningLines[0] || '').join('\n'), enforcementScope: 'Enforce controls (cases) use mode enforce. nonEnforcedControls separately use mode shadow with gates.worktree_guard shadow/off; they are not refused and are not claimed to prevent execution.', pinnedTrackerContract: { track_files: 'extract_file_path(tool_input) reads one file_path string; track_file(file_path, tool_name) records one path; main tracks only when that single extracted path is non-empty.', file_tracker: 'main reads input_data.tool_input.file_path as one path and track_edit records that one edit.', note: 'Pinned hooks accept one path per invocation; they cannot represent a multi-file apply_patch call.' }, cases, checks, pass: Object.values(checks).every(Boolean), warningText: limited.map((c) => c.warningLines[0] || '').join('\n') + '\n\nModel-visible host denial reasons:\n' + limited.map((c) => c.hostDecision?.reason || '').join('\n') + '\n\nNon-enforced (shadow/off) structured warnings (honest, no enforcement claimed):\n' + nonEnforcedControls.map((c) => c.warningLines[0] || '').join('\n'), logWarningText: limited.map((c) => c.warningLines[0] || '').join('\n'), modelVisibleDenialText: limited.map((c) => c.hostDecision?.reason || '').join('\n'), visibleDiagnosticLiteral: 'PATCH_TRACKING_LIMITED', workerWarnings };
    return resultF07;
  } finally { await worker.stop(); }
}

// ─── D08: installed channel absence and real adapter/worker subagent/end control ───
async function d08Control() {
  const root = path.join(SCRATCH, 'd08'); const stateRoot = path.join(root, 'state'); const project = path.join(root, 'project');
  fs.mkdirSync(project, { recursive: true });
  const SESSION = 'dddddddd-0000-4000-8000-000000000404'; const CHILD = 'eeeeeeee-0000-4000-8000-000000000505';
  const workerWarnings = []; const worker = makeWorker(stateRoot, workerWarnings);
  try {
    const { ctx, logs } = makeCtx({}); const settings = adapter.normalizeConfig({ mode: 'enforce', stateRoot });
    const deps = adapter.dependenciesFor(ctx, worker); const evaluate = deps.evaluate; const evaluations = [];
    deps.evaluate = async (event) => { const envelope = await evaluate(event); evaluations.push({ event, envelope }); return envelope; };
    await adapter.wire(ctx, settings, deps);
    const transcriptSentinel = 'UNIQUE_TRANSCRIPT_PATH_SENTINEL'; const messageSentinel = 'UNIQUE_LAST_ASSISTANT_MESSAGE_SENTINEL'; const tasksSentinel = 'UNIQUE_BACKGROUND_TASKS_SENTINEL';
    const richInfo = { runId: 'run-1', id: CHILD, provider: 'pact-backend-coder', parentSessionId: SESSION, local: false, stopReason: 'end_turn', transcript_path: transcriptSentinel, last_assistant_message: [{ type: 'text', text: messageSentinel }], lastAssistantMessage: [{ type: 'text', text: messageSentinel }], background_tasks: [tasksSentinel], session_crons: [tasksSentinel], stop_hook_active: true, hook_event_name: 'SubagentStop', agent_type: 'pact-backend-coder', transcript: transcriptSentinel };
    const inputSnapshot = JSON.stringify(richInfo);
    const outcomes = await ctx.emit('subagent/end', richInfo);
    const evaluated = evaluations.find((e) => e.event?.kind === 'agent.stop') || evaluations[evaluations.length - 1] || null;
    const event = evaluated?.event ?? null; const payload = event?.payload ?? {};
    const payloadText = JSON.stringify(payload);
    const discarded = Object.keys(richInfo).filter((key) => !Object.prototype.hasOwnProperty.call(payload, key));
    const checks = {
      realWorkerSawAgentStopEvent: event?.kind === 'agent.stop',
      payloadOnlyProviderStopReason: JSON.stringify(Object.keys(payload).sort()) === JSON.stringify(['provider', 'stopReason']),
      providerAndStopReasonPreserved: payload.provider === 'pact-backend-coder' && payload.stopReason === 'end_turn',
      allClaudeCodeHookInputFieldsDiscarded: ['transcript_path', 'last_assistant_message', 'background_tasks', 'session_crons', 'stop_hook_active', 'hook_event_name', 'agent_type', 'transcript'].every((k) => !Object.prototype.hasOwnProperty.call(payload, k)),
      noDiscardedSentinelReachedWorker: !payloadText.includes('UNIQUE_') && !JSON.stringify(event || {}).includes('UNIQUE_'),
      camelCaseLastAssistantMessageAlsoNotForwarded: !Object.prototype.hasOwnProperty.call(payload, 'lastAssistantMessage'),
      inputObjectNotMutatedByAdapter: JSON.stringify(richInfo) === inputSnapshot,
      installedTokenScanZeroForClaudeCodeChannelFields: Object.values(result.tokenScan.counts).every((n) => n === 0),
    };
    return { boundary: 'installed-host API surface absence + pinned v4.9.5 source + real adapter handler and real worker', event: event, sentInputKeys: Object.keys(richInfo), forwardedPayloadKeys: Object.keys(payload), discardedFields: discarded, discardedValues: { transcript_path: transcriptSentinel, last_assistant_message: [messageSentinel], backgroundTasks: [tasksSentinel] }, evaluationEnvelope: evaluated?.envelope ?? null, warnings: logs.warn, checks, pass: Object.values(checks).every(Boolean), warningText: 'External DSH boundary (documented product limit): the installed host exposes no Claude-Code SubagentStop hook-control channel or hook_event_name/stop_hook_active/transcript/last_assistant_message/background_tasks inputs. DSH subagent/end is observe-only; PACT validates only the forwarded provider/stopReason declaration boundary and does not receive those inputs. validate_handoff cannot inspect the discarded transcript, last message or background jobs on DSH. Keep HANDOFF validation as an explicit adapter boundary; do not claim transcript, last-assistant-message, background-task or stop-loop inputs reach validate_handoff.', workerWarnings };
  } finally { await worker.stop(); }
}

result.f04 = await f04Control();
result.f07 = await f07Control();
result.d08 = await d08Control();
process.stdout.write(JSON.stringify(result) + '\n');