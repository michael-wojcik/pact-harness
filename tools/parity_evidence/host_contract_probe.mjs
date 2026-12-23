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
const PINNED_PACT_VERSION = String(JSON.parse(readText(path.join(WT, 'harness/pact-pin.json'))).pactVersion);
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
const pinnedNames = ['hooks.json', 'track_files.py', 'file_tracker.py', 'validate_handoff.py', 'acceptance_stall_gate.py', 'acceptance_stall_launcher.py', 'stop_background_gate.py', 'shared/turn_end_jobs.py', 'shared/turn_end_gate.py'];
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
    const warningPrefix = 'pact-dsh: turn_stop_requested ';
    const structuredWarnings = (fifth.newWarnings || [])
      .filter((line) => typeof line === 'string' && line.startsWith(warningPrefix))
      .map((line) => parseDiagnostic(line, warningPrefix));
    const structuredWarning = structuredWarnings.length === 1 ? structuredWarnings[0] : null;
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
      call5TurnStopGateAttributionExact: typeof turnStop?.gate === 'string' && turnStop.gate.length > 0 && turnStop.gate.length <= 200 && turnStop.gate.trim() === turnStop.gate && turnStop.gate === 'acceptance_stall_launcher',
      call5StructuredWarningGateAndShadowExact: structuredWarnings.length === 1 && structuredWarning?.gate === 'acceptance_stall_launcher' && structuredWarning?.shadowed === false,
    };
    return { boundary: 'controlled synthetic canonical tools/pre-execute event through the real adapter wire and real pinned-hook worker; NOT a live installed-host invocation', realWorkerProcess: true, liveInstalledHostInvocation: false, controlledSyntheticToolName: 'Write', controlKind: 'direct ctx.emit of a controlled synthetic canonical uppercase Write event (hook-frame-shaped fixture), evaluated by the real adapter listener and real pinned-hook worker', controlDisclosure: 'This control calls ctx.emit("tools/pre-execute", syntheticUppercaseWriteExec, next) directly with a hand-built uppercase Write fixture. It does not invoke the installed DSH tool pipeline, does not write a file, and does not claim an installed-host invocation or live host turn termination. The real adapter wire listener and real pinned Python worker evaluate the synthetic event; the worker invokes the pinned acceptance_stall_launcher.py -> acceptance_stall_gate.py chain.', workerProtocol: 'pact_harness serve over private unix socket', hookSource: pinnedSources['acceptance_stall_gate.py'], launcherSource: pinnedSources['acceptance_stall_launcher.py'], commandDescription: 'adapter.wire(tools/pre-execute) listener -> direct synthetic canonical Write event x5 -> HarnessWorker.evaluate(tool.pre) -> pinned acceptance_stall_launcher.py/gate', settings: { mode: settings.mode }, calls, checks, pass: Object.values(checks).every(Boolean), warningText: reason, hostObservation: { preExecuteContract: 'PreToolDecision kinds allow|deny|cancel|ask only; deny materializes a failed canonical result. concludeTurn exists only on ToolExecutionSuccess; PreToolDecision cannot end a turn gracefully.', operatorInstruction: 'The adapter appends explicit PACT_TURN_STOP_GUIDANCE to the deny reason; the model/operator must stop. This is visible text, not host-enforced turn termination.' }, warnings: logs.warn };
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
  const root = path.join(SCRATCH, 'f04');
  const SESSION = 'bbbbbbbb-0000-4000-8000-000000000202';
  // These are controlled installed-shaped JobView fixtures injected through a
  // plain ctx.get('jobs') adapter service. They are not read from a live host
  // profile and the real worker is the pinned Python worker run under scratch.
  const installedJobs = [
    { id: 'bash-running', kind: 'bash', label: 'npm test --watch', owner: SESSION, status: 'running', output: 'PRIVATE_JOB_OUTPUT_SENTINEL' },
    { id: 'bash-stopping', kind: 'bash', label: 'stopping shell job', owner: SESSION, status: 'stopping' },
    { id: 'pwsh-stopping', kind: 'pwsh', label: 'stopping pwsh build', owner: SESSION, status: 'stopping' },
    { id: 'pty-send-stopping', kind: 'pty-send', label: 'stopping interactive pty session', owner: SESSION, status: 'stopping' },
    { id: 'pwsh-running', kind: 'pwsh', label: 'pwsh -File build.ps1', owner: SESSION, status: 'running', output: 'PRIVATE_JOB_OUTPUT_SENTINEL' },
    { id: 'pty-send-running', kind: 'pty-send', label: 'interactive pty session', owner: SESSION, status: 'running', output: 'PRIVATE_JOB_OUTPUT_SENTINEL' },
    { id: 'workflow-running', kind: 'workflow', label: 'release workflow', owner: SESSION, status: 'running', output: 'PRIVATE_JOB_OUTPUT_SENTINEL' },
    { id: 'workflow-stopping', kind: 'workflow', label: 'stopping workflow job', owner: SESSION, status: 'stopping' },
    { id: 'upstream-shell', kind: 'shell', label: 'upstream shell command', owner: SESSION, status: 'stopping' },
    { id: 'upstream-subagent', kind: 'subagent', label: 'upstream subagent job', owner: SESSION, status: 'running' },
    { id: 'upstream-monitor', kind: 'monitor', label: 'upstream monitor job', owner: SESSION, status: 'running' },
    { id: 'upstream-mcp-task', kind: 'MCP task', label: 'upstream MCP task job', owner: SESSION, status: 'running' },
    { id: 'unknown-custom', kind: 'custom-job', label: 'unknown custom job', owner: SESSION, status: 'running' },
    { id: 'unknown-stopping', kind: 'custom-job', label: 'stopping custom job', owner: SESSION, status: 'stopping' },
    { id: 'bash-queued', kind: 'bash', label: 'unknown future status shell', owner: SESSION, status: 'queued' },
    { id: 'bash-completed', kind: 'bash', label: 'finished build', owner: SESSION, status: 'completed' },
    { id: 'pwsh-killed', kind: 'pwsh', label: 'killed build', owner: SESSION, status: 'killed' },
    { id: 'pty-send-failed', kind: 'pty-send', label: 'failed build', owner: SESSION, status: 'failed' },
    { id: 'foreign-bash', kind: 'bash', label: 'foreign owned', owner: 'another-session', status: 'running' },
    { id: 'unowned-pwsh', kind: 'pwsh', label: 'unowned', status: 'running' },
  ];
  const expectedMappedJobs = [
    { id: 'bash-running', type: 'shell', status: 'running', command: 'npm test --watch' },
    { id: 'bash-stopping', type: 'shell', status: 'running', command: 'stopping shell job' },
    { id: 'pwsh-stopping', type: 'shell', status: 'running', command: 'stopping pwsh build' },
    { id: 'pty-send-stopping', type: 'shell', status: 'running', command: 'stopping interactive pty session' },
    { id: 'pwsh-running', type: 'shell', status: 'running', command: 'pwsh -File build.ps1' },
    { id: 'pty-send-running', type: 'shell', status: 'running', command: 'interactive pty session' },
    { id: 'workflow-running', type: 'workflow', status: 'running', command: 'release workflow' },
    { id: 'workflow-stopping', type: 'workflow', status: 'running', command: 'stopping workflow job' },
    { id: 'upstream-shell', type: 'shell', status: 'stopping', command: 'upstream shell command' },
    { id: 'upstream-subagent', type: 'subagent', status: 'running', command: 'upstream subagent job' },
    { id: 'upstream-monitor', type: 'monitor', status: 'running', command: 'upstream monitor job' },
    { id: 'upstream-mcp-task', type: 'MCP task', status: 'running', command: 'upstream MCP task job' },
    { id: 'unknown-custom', type: 'custom-job', status: 'running', command: 'unknown custom job' },
    { id: 'unknown-stopping', type: 'custom-job', status: 'stopping', command: 'stopping custom job' },
    { id: 'bash-queued', type: 'shell', status: 'queued', command: 'unknown future status shell' },
  ];
  const workflowOnlyJob = { id: 'workflow-only', kind: 'workflow', label: 'release workflow', owner: SESSION, status: 'stopping' };
  const unknownOnlyJob = { id: 'unknown-only', kind: 'custom-job', label: 'custom background work', owner: SESSION, status: 'stopping' };
  const expectedWorkflowOnly = [{ id: 'workflow-only', type: 'workflow', status: 'running', command: 'release workflow' }];
  const expectedUnknownOnly = [{ id: 'unknown-only', type: 'custom-job', status: 'stopping', command: 'custom background work' }];
  const timing = {
    clock: 'performance.now() monotonic milliseconds',
    elapsedMsScope: 'single agent/turn-stopping ctx.emit per case after explicit await worker.start() readiness resolved; excludes cold worker spawn/readiness',
    workerStartupMsScope: 'explicit worker.start() spawn plus Python worker readiness/ping before emit timing begins',
    coldStartupIncludedInElapsedMs: false,
    adapterJobsListTimeoutMs: 1000,
    hangingElapsedMsBoundsMs: { lowerInclusive: 900, upperExclusive: 2500 },
    liveHostTimingMeasured: false,
  };
  const equalJson = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  const roundMs = (value) => Math.round(value * 1000) / 1000;

  function seedLeadTurnContext(stateRoot, project) {
    const teamName = 'session-' + SESSION.replace(/[^a-f0-9-]/g, '').slice(0, 8);
    writeJson(path.join(stateRoot, 'pact-sessions', path.basename(project), SESSION, 'pact-session-context.json'), { team_name: teamName, session_id: SESSION, project_dir: project });
    writeJson(path.join(stateRoot, 'teams', teamName, 'config.json'), { name: teamName, leadSessionId: SESSION, members: [{ name: 'lead', agentType: 'pact-orchestrator' }] });
  }

  async function runCase(name, listMode, jobsFixture = []) {
    const caseRoot = path.join(root, name); const stateRoot = path.join(caseRoot, 'state'); const project = path.join(caseRoot, 'project');
    fs.mkdirSync(project, { recursive: true });
    seedLeadTurnContext(stateRoot, project);
    const workerWarnings = [];
    const worker = makeWorker(stateRoot, workerWarnings);
    const rawFixtureSnapshot = jobsFixture.map((job) => JSON.stringify(job));
    // The adapter's jobs timeout is unref()'d. This probe owns a referenced
    // harness timer only while awaiting the handler, so an unresolved fixture
    // list still reaches the adapter's real bounded timeout instead of letting
    // Node abandon the top-level await before the worker has started.
    let keepAlive = null;
    try {
      keepAlive = setInterval(() => {}, 1000);
      // Production evaluate() awaits worker.start() itself. Prestarting here
      // moves the one-time interpreter spawn/readiness ping out of the timed
      // emit window so elapsedMs measures the emit path, not cold process load.
      const workerStartupStarted = performance.now();
      await worker.start();
      const workerReadyBeforeMeasure = true;
      const workerStartupMs = roundMs(performance.now() - workerStartupStarted);
      const seen = [];
      const services = {};
      if (listMode === 'present') services.jobs = { async list(caller) { seen.push(caller); return jobsFixture; } };
      else if (listMode === 'rejecting') services.jobs = { async list(caller) { seen.push(caller); throw new Error('jobs offline'); } };
      else if (listMode === 'invalidShape') services.jobs = { async list(caller) { seen.push(caller); return { not: 'an array' }; } };
      else if (listMode === 'hanging') services.jobs = { list(caller) { seen.push(caller); return new Promise(() => {}); } };
      const { ctx, logs } = makeCtx(services);
      const settings = adapter.normalizeConfig({ mode: 'enforce', stateRoot });
      const deps = adapter.dependenciesFor(ctx, worker);
      const evaluate = deps.evaluate; const evaluations = [];
      deps.evaluate = async (event) => { const envelope = await evaluate(event); evaluations.push({ event, envelope }); return envelope; };
      await adapter.wire(ctx, settings, deps);
      const steered = [];
      const agent = { session: { id: SESSION, header: { cwd: project, origin: 'root' } }, name: 'lead', steer: async (msg) => { steered.push({ role: msg?.role ?? null, text: String(msg?.content?.[0]?.text ?? '') }); } };
      const started = performance.now();
      const outcomes = await ctx.emit('agent/turn-stopping', { agent, turn: 'probe-turn-' + name, signal: new AbortController().signal });
      const elapsedMs = roundMs(performance.now() - started);
      const rawServiceFixturesUnchanged = jobsFixture.length === rawFixtureSnapshot.length && jobsFixture.every((job, index) => JSON.stringify(job) === rawFixtureSnapshot[index]);
      const turnRecord = evaluations.find((e) => e.event?.kind === 'turn.stop') || null;
      const turnEvent = turnRecord?.event || null;
      const payload = turnEvent?.payload || null;
      const diagnostics = logs.warn.map((line) => parseDiagnostic(line, 'pact-dsh: JOBS_SERVICE_UNAVAILABLE ')).filter(Boolean);
      const directives = turnRecord?.envelope?.directives || [];
      return {
        name, controlKind: 'controlled-installed-shaped-job-fixture-through-real-adapter-and-real-pinned-worker',
        callerSeen: [...seen], elapsedMs, workerReadyBeforeMeasure, workerStartupMs, rawServiceFixturesUnchanged, warnings: logs.warn.slice(), jobsDiagnostics: diagnostics,
        evaluatedKinds: evaluations.map((e) => e.event?.kind), evaluatedPayload: payload,
        payloadOwnKeys: payload ? Object.keys(payload).sort() : [], backgroundTasks: payload?.background_tasks ?? null,
        envelope: turnRecord?.envelope ?? null, envelopeDirectiveKinds: directives.map((d) => d.kind),
        envelopeBlockReasons: directives.filter((d) => d.kind === 'block').map((d) => d.reason || ''),
        steeredCount: steered.length, steeredTexts: steered,
        wouldHaveRefusedWarning: logs.warn.some((l) => l.includes('PACT would have refused')),
        listenerReturnsUndefined: outcomes.every((v) => v === undefined), workerWarnings: workerWarnings.slice(),
      };
    } finally { if (keepAlive) clearInterval(keepAlive); await worker.stop(); }
  }

  const cases = {};
  cases.absent = await runCase('absent', 'absent');
  cases.present = await runCase('present', 'present', installedJobs);
  cases.workflowOnly = await runCase('workflowOnly', 'present', [workflowOnlyJob]);
  cases.unknownOnly = await runCase('unknownOnly', 'present', [unknownOnlyJob]);
  cases.rejecting = await runCase('rejecting', 'rejecting');
  cases.invalidShape = await runCase('invalidShape', 'invalidShape');
  cases.hanging = await runCase('hanging', 'hanging');
  const byJob = (caseValue, id) => (caseValue.backgroundTasks || []).find((j) => j.id === id) || null;
  const present = cases.present;
  const presentText = present.steeredTexts.map((s) => s.text).join('\n');
  const successfulPayloadCases = [present, cases.workflowOnly, cases.unknownOnly];
  const installedStoppingShellIds = ['bash-stopping', 'pwsh-stopping', 'pty-send-stopping'];
  const rawStatusExpectations = [['upstream-shell', 'shell', 'stopping'], ['unknown-custom', 'custom-job', 'running'], ['unknown-stopping', 'custom-job', 'stopping'], ['bash-queued', 'shell', 'queued']];
  const firstFiveCountableShellJobs = ['bash-running', 'bash-stopping', 'pwsh-stopping', 'pty-send-stopping', 'pwsh-running'];
  const checks = {
    presentListsCallerSessionExactly: equalJson(present.callerSeen, [SESSION]),
    presentMapsInstalledAndUpstreamKindsExactly: equalJson(present.backgroundTasks, expectedMappedJobs),
    installedBashMapsToPinnedShell: byJob(present, 'bash-running')?.type === 'shell',
    installedPwshMapsToPinnedShell: byJob(present, 'pwsh-running')?.type === 'shell',
    installedPtySendMapsToPinnedShell: byJob(present, 'pty-send-running')?.type === 'shell',
    installedWorkflowMapsToWorkflowPreserved: byJob(present, 'workflow-running')?.type === 'workflow',
    upstreamVocabularyPreservedUnchanged: ['upstream-shell:shell', 'upstream-subagent:subagent', 'upstream-monitor:monitor', 'upstream-mcp-task:MCP task'].every((pair) => { const [id, kind] = pair.split(':'); return byJob(present, id)?.type === kind; }),
    unknownKindKeptRawNoFabricatedCountableKind: byJob(present, 'unknown-custom')?.type === 'custom-job' && byJob(cases.unknownOnly, 'unknown-only')?.type === 'custom-job',
    installedStoppingShellKindsNormalizeToPinnedShellRunning: installedStoppingShellIds.every((id) => byJob(present, id)?.type === 'shell' && byJob(present, id)?.status === 'running'),
    installedWorkflowStoppingNormalizesRunningAndKeepsWorkflowType: byJob(present, 'workflow-stopping')?.type === 'workflow' && byJob(present, 'workflow-stopping')?.status === 'running',
    upstreamUnknownAndQueuedStatusesRemainRaw: rawStatusExpectations.every(([id, type, status]) => byJob(present, id)?.type === type && byJob(present, id)?.status === status),
    rawServiceFixturesRemainUnchanged: Object.values(cases).every((c) => c.rawServiceFixturesUnchanged === true),
    terminalForeignAndUnownedExcluded: present.backgroundTasks?.length === expectedMappedJobs.length && ['bash-completed', 'pwsh-killed', 'pty-send-failed', 'foreign-bash', 'unowned-pwsh'].every((id) => byJob(present, id) === null),
    mappedEntriesOnlyFourCanonicalKeysAndNoOutputLeak: present.backgroundTasks?.every((j) => equalJson(Object.keys(j).sort(), ['command', 'id', 'status', 'type'])) && !JSON.stringify(present.backgroundTasks).includes('PRIVATE_JOB_OUTPUT_SENTINEL') && !JSON.stringify(present.evaluatedPayload).includes('PRIVATE_JOB_OUTPUT_SENTINEL'),
    noSessionCronsSynthesized: successfulPayloadCases.every((c) => !c.payloadOwnKeys.includes('session_crons')),
    presentEnvelopeCarriesPinnedBlockDirective: present.envelopeDirectiveKinds.includes('block') && present.envelopeBlockReasons.some((r) => /Background work|still running/i.test(r)),
    realPinnedWorkerSteersOnceForMappedShellKinds: present.steeredCount === 1 && present.steeredTexts.length === 1 && /Background work is still running|still running/i.test(presentText),
    pinnedSteerNamesCountableMappedShellLabels: firstFiveCountableShellJobs.every((id) => presentText.includes('`' + id + '` (shell):')) && ['npm test --watch', 'stopping shell job', 'stopping pwsh build', 'stopping interactive pty session', 'pwsh -File build.ps1'].every((cmd) => presentText.includes(cmd)) && presentText.includes(', and 1 more'),
    installedWorkflowOnlyMapsButNotCountedByLeadPinnedGuard: equalJson(cases.workflowOnly.backgroundTasks, expectedWorkflowOnly) && cases.workflowOnly.steeredCount === 0 && !cases.workflowOnly.envelopeDirectiveKinds.includes('block') && cases.workflowOnly.wouldHaveRefusedWarning === false,
    unknownOnlyStaysRawButUncountedByPinnedGuard: equalJson(cases.unknownOnly.backgroundTasks, expectedUnknownOnly) && cases.unknownOnly.steeredCount === 0 && !cases.unknownOnly.envelopeDirectiveKinds.includes('block') && cases.unknownOnly.wouldHaveRefusedWarning === false,
    absentHasVisibleWarningAndNoEmptySuccess: cases.absent.jobsDiagnostics.length === 1 && cases.absent.jobsDiagnostics[0].code === 'JOBS_SERVICE_UNAVAILABLE' && cases.absent.jobsDiagnostics[0].reason === 'jobs-service-unavailable' && !cases.absent.payloadOwnKeys.includes('background_tasks'),
    rejectingFailsVisible: cases.rejecting.jobsDiagnostics.some((d) => d.reason.includes('jobs-list-threw') && d.reason.includes('jobs offline')) && !cases.rejecting.payloadOwnKeys.includes('background_tasks'),
    invalidShapeFailsVisible: cases.invalidShape.jobsDiagnostics.some((d) => d.reason === 'jobs-list-invalid-shape') && !cases.invalidShape.payloadOwnKeys.includes('background_tasks'),
    hangingIsBoundedTimeoutWarning: cases.hanging.jobsDiagnostics.some((d) => d.reason === 'jobs-list-timeout') && !cases.hanging.payloadOwnKeys.includes('background_tasks') && cases.hanging.elapsedMs >= 900 && cases.hanging.elapsedMs < 2500,
    realWorkerSawTurnStopForEveryCase: Object.values(cases).every((c) => c.evaluatedKinds.includes('turn.stop')),
    everyCaseSteeredAtMostOnce: Object.values(cases).every((c) => c.steeredCount <= 1),
  };
  const workerWarnings = Object.values(cases).flatMap((c) => c.workerWarnings || []);
  return {
    boundary: 'installed-host optional-jobs static contract + real adapter wire and real pinned-hook worker controls with controlled installed-shaped jobs fixtures; not a live host ctx.jobs observation or live LLM turn steering; each control explicitly awaits worker.start() before performance.now() timing of the single emit, with cold worker startup reported separately as workerStartupMs',
    controlKind: 'controlled installed-shaped JobView fixtures injected as plain ctx.get("jobs") services through the real adapter wire and real Python HarnessWorker with pinned hooks',
    installedJobProducerKinds: ['bash', 'pwsh', 'pty-send', 'workflow'],
    hookFacingKinds: { bash: 'shell', pwsh: 'shell', 'pty-send': 'shell', workflow: 'workflow', shell: 'shell', subagent: 'subagent', monitor: 'monitor', 'MCP task': 'MCP task', 'custom-job': 'custom-job (raw; uncounted)' },
    pinnedLeadCountableTypes: ['shell'],
    installedStatic: 'ctx.jobs is optional; JobRegistry.list(caller?: SessionId): JobView[]; JobView.label is the producer-supplied one-line label; output is its metadata shape. Installed built-in producer kinds are bash, pwsh, pty-send, workflow. The adapter projects bash/pwsh/pty-send to the pinned hook vocabulary shell, keeps workflow as workflow, preserves upstream canonical types, and leaves unknown kinds raw. For installed owned active stopping jobs, hook-facing status is normalized to running for bash/pwsh/pty-send/workflow without mutating raw host JobViews: stopping bash/pwsh/pty-send become countable shell and are steered/blocked once; stopping workflow maps to type workflow, status running but is not counted/steered here by the pinned lead guard. Upstream shell stopping, queued or other unknown statuses, and unknown kinds remain raw and uncounted; terminal, foreign-owned and unowned jobs are excluded. Pinned turn_end_jobs.LEAD_JOB_TYPES counts only shell.',
    timing,
    adapterControls: cases, expectedMappedJobs, checks, pass: Object.values(checks).every(Boolean),
    reachability: { livePactPluginContextJobsService: 'not-observed', liveLlmTurnSteering: 'not-observed', reason: 'This probe injects controlled installed-shaped jobs through plain fixture services and invokes the real adapter handler with a real pinned-hook worker in scratch; it cannot inspect the live PACT profile Cordis context or steer a live LLM turn.' },
    warningText: cases.absent.warnings.find((w) => w.includes('JOBS_SERVICE_UNAVAILABLE ')) || '', workerWarnings,
  };
}

// ─── F07: pinned single-path trackers + real adapter/worker patch controls ───
async function f07Control() {
  const root = path.join(SCRATCH, 'f07'); const stateRoot = path.join(root, 'state'); const project = path.join(root, 'project');
  fs.mkdirSync(project, { recursive: true });
  const SESSION = 'cccccccc-0000-4000-8000-000000000303';
  const workerWarnings = []; const worker = makeWorker(stateRoot, workerWarnings);
  const singleAdd = '*** Begin Patch\n*** Add File: src/only.txt\n+one\n*** End Patch';
  const singleUpdate = '*** Begin Patch\n*** Update File: src/existing.txt\n@@\n-old\n+new\n*** End Patch';
  const multiAdd = '*** Begin Patch\n*** Add File: src/a.txt\n+a\n*** Add File: src/b.txt\n+b\n*** End Patch';
  const outsidePwn = '*** Begin Patch\n*** Add File: /outside/pwn\n+pwn\n*** End Patch';
  const equality = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  // Authoritative installed rc.4 apply_patch DTO: input:string, optional
  // non-addressing sandbox_permissions/justification strings, and NO other keys.
  // These are controlled synthetic calls through adapter.wire; no live host
  // tool execution or file edit is performed or claimed.
  const patchCases = [
    { name: 'single-add', category: 'allowed-single', rawArgs: () => ({ input: singleAdd }), expectedPlan: { kind: 'single', file_path: 'src/only.txt', targetCount: 1 }, expectedNormalizedKeys: ['file_path', 'input'] },
    { name: 'single-update', category: 'allowed-single', rawArgs: () => ({ input: singleUpdate }), expectedPlan: { kind: 'single', file_path: 'src/existing.txt', targetCount: 1 }, expectedNormalizedKeys: ['file_path', 'input'] },
    { name: 'legitimate-escalation', category: 'allowed-single', rawArgs: () => ({ input: singleUpdate, sandbox_permissions: 'workspace-write', justification: 'write the fix' }), expectedPlan: { kind: 'single', file_path: 'src/existing.txt', targetCount: 1 }, expectedNormalizedKeys: ['file_path', 'input', 'justification', 'sandbox_permissions'] },
    { name: 'multi-add-two-targets', category: 'limited-enforced', rawArgs: () => ({ input: multiAdd }), expectedPlan: { kind: 'limited', reason: 'multiple_targets', targetCount: 2 } },
    { name: 'single-delete', category: 'limited-enforced', rawArgs: () => ({ input: '*** Begin Patch\n*** Delete File: src/old.txt\n*** End Patch' }), expectedPlan: { kind: 'limited', reason: 'delete_not_supported', targetCount: 1 } },
    { name: 'move-and-update', category: 'limited-enforced', rawArgs: () => ({ input: '*** Begin Patch\n*** Update File: src/a.txt\n*** Move to: src/b.txt\n@@\n-x\n+y\n*** End Patch' }), expectedPlan: { kind: 'limited', reason: 'move_rename_or_copy_not_supported', targetCount: 1 } },
    { name: 'hostile-dual-key-input-outside', category: 'limited-enforced', rawArgs: () => ({ input: outsidePwn, patch: singleAdd }), expectedPlan: { kind: 'limited', reason: 'conflicting_native_fields', targetCount: 0 } },
    { name: 'conflicting-forged-file-path', category: 'limited-enforced', rawArgs: () => ({ input: singleAdd, file_path: '/outside/forged.txt' }), expectedPlan: { kind: 'limited', reason: 'conflicting_native_fields', targetCount: 0 } },
    { name: 'conflicting-extra-raw-key', category: 'limited-enforced', rawArgs: () => ({ input: singleAdd, note: 'installed-unrecognized extra key' }), expectedPlan: { kind: 'limited', reason: 'conflicting_native_fields', targetCount: 0 } },
    { name: 'conflicting-legacy-patch-only', category: 'limited-enforced', rawArgs: () => ({ patch: singleAdd }), expectedPlan: { kind: 'limited', reason: 'conflicting_native_fields', targetCount: 0 } },
    { name: 'unsupported-missing-input', category: 'limited-enforced', rawArgs: () => ({}), expectedPlan: { kind: 'limited', reason: 'unsupported_native_payload', targetCount: 0 } },
    { name: 'unsupported-nonstring-input-number', category: 'limited-enforced', rawArgs: () => ({ input: 7 }), expectedPlan: { kind: 'limited', reason: 'unsupported_native_payload', targetCount: 0 } },
    { name: 'unsupported-wrong-typed-sandbox', category: 'limited-enforced', rawArgs: () => ({ input: singleUpdate, sandbox_permissions: 7 }), expectedPlan: { kind: 'limited', reason: 'unsupported_native_payload', targetCount: 0 } },
    { name: 'unsupported-wrong-typed-justification', category: 'limited-enforced', rawArgs: () => ({ input: singleUpdate, justification: { text: 'write the fix' } }), expectedPlan: { kind: 'limited', reason: 'unsupported_native_payload', targetCount: 0 } },
  ];
  const repairGuidance = 'Split the edit into separate apply_patch calls, each with exactly one unambiguous Add File or Update File header; do not use Delete File, Move to, Rename, Copy, or multiple files in one patch.';
  const expectedLimitedReason = (reason) => 'PATCH_TRACKING_LIMITED (' + reason + '): this apply_patch call cannot be tracked as a single file target, so the worktree guard refused it before execution. ' + repairGuidance;
  const expectedDiagnostic = (reason, targetCount, mode) => ({ code: 'PATCH_TRACKING_LIMITED', boundary: 'tools/pre-execute', native: 'apply_patch', reason, targetCount, worktreeGuardMode: mode });
  const diagnosticPrefix = 'pact-dsh: PATCH_TRACKING_LIMITED ';
  try {
    const cases = [];
    for (const c of patchCases) {
      const { ctx, logs } = makeCtx({}); const settings = adapter.normalizeConfig({ mode: 'enforce', stateRoot });
      const deps = adapter.dependenciesFor(ctx, worker); const evaluate = deps.evaluate; const evaluations = [];
      deps.evaluate = async (event) => { const envelope = await evaluate(event); evaluations.push({ event, envelope }); return envelope; };
      await adapter.wire(ctx, settings, deps);
      const rawArgs = c.rawArgs(); const beforeArgs = JSON.stringify(rawArgs); const beforeKeys = Object.keys(rawArgs);
      const exec = { callId: 'patch-' + c.name, name: 'apply_patch', arguments: rawArgs, agent: { session: { id: SESSION, header: { cwd: project, origin: 'root' } }, name: 'lead' } };
      const planPure = toolsLib.inspectPatchTargets('apply_patch', rawArgs);
      let nextCalls = 0;
      const outcomes = await ctx.emit('tools/pre-execute', exec, async () => { nextCalls += 1; return { kind: 'allow' }; });
      const hostDecision = outcomes.length ? outcomes[outcomes.length - 1] : null;
      const patchDiagnostics = logs.warn.map((line) => parseDiagnostic(line, diagnosticPrefix)).filter(Boolean);
      const warningLines = logs.warn.filter((l) => l.includes('PATCH_TRACKING_LIMITED'));
      const toolRecord = evaluations.find((e) => e.event?.kind === 'tool.pre') || null;
      const toolEvent = toolRecord?.event || null;
      const normalizedInput = toolEvent?.tool?.input ?? null;
      cases.push({
        name: c.name, category: c.category, expectation: c.expectedPlan, purePlan: planPure,
        nativeNameAfter: exec.name, nativeArgsUnchanged: JSON.stringify(exec.arguments) === beforeArgs,
        nativeArgKeysBefore: beforeKeys, nativeArgKeysAfter: Object.keys(exec.arguments),
        rawArgsAfter: JSON.parse(JSON.stringify(exec.arguments)),
        hostDecision: hostDecision ?? null,
        hostDecisionKeys: hostDecision && typeof hostDecision === 'object' ? Object.keys(hostDecision).sort() : [],
        hostDecisionKind: hostDecision && typeof hostDecision === 'object' ? hostDecision.kind ?? null : null,
        nextCalls, normalizedInput, normalizedInputKeys: normalizedInput && typeof normalizedInput === 'object' ? Object.keys(normalizedInput).sort() : [],
        canonical: toolEvent?.tool?.canonical ?? null,
        patchDiagnostics, warningLines, evaluatedKinds: evaluations.map((e) => e.event?.kind),
        envelopeDirectiveKinds: (toolRecord?.envelope?.directives || []).map((d) => d.kind),
      });
    }
    const by = Object.fromEntries(cases.map((c) => [c.name, c]));
    const allowed = cases.filter((c) => c.category === 'allowed-single');
    const limited = cases.filter((c) => c.purePlan.kind === 'limited');
    const limitedExpected = patchCases.filter((c) => c.category === 'limited-enforced');

    // Non-enforced controls: separately wired shadow and off modes must warn
    // honestly and must not claim/return enforcement. They reach the real worker
    // and next() with raw args untouched and no projected file_path. Both a
    // multi-target patch and the hostile dual-key payload are covered per mode.
    const nonEnforcedControls = [];
    for (const guardMode of ['shadow', 'off']) {
      for (const variant of ['multi-target', 'hostile-dual-key']) {
        const { ctx, logs } = makeCtx({});
        const settings = adapter.normalizeConfig({ mode: 'shadow', enforceGates: [], gates: { worktree_guard: guardMode }, stateRoot });
        const deps = adapter.dependenciesFor(ctx, worker); const evaluate = deps.evaluate; const evaluations = [];
        deps.evaluate = async (event) => { const envelope = await evaluate(event); evaluations.push({ event, envelope }); return envelope; };
        await adapter.wire(ctx, settings, deps);
        const rawArgs = variant === 'multi-target' ? { input: multiAdd } : { input: outsidePwn, patch: singleAdd };
        const beforeArgs = JSON.stringify(rawArgs); const beforeKeys = Object.keys(rawArgs);
        const exec = { callId: 'patch-' + variant + '-' + guardMode, name: 'apply_patch', arguments: rawArgs, agent: { session: { id: SESSION, header: { cwd: project, origin: 'root' } }, name: 'lead' } };
        const purePlan = toolsLib.inspectPatchTargets('apply_patch', rawArgs);
        let nextCalls = 0;
        const outcomes = await ctx.emit('tools/pre-execute', exec, async () => { nextCalls += 1; return { kind: 'allow' }; });
        const hostDecision = outcomes.length ? outcomes[0] : null;
        const diagnostics = logs.warn.map((line) => parseDiagnostic(line, diagnosticPrefix)).filter(Boolean);
        const warningLines = logs.warn.filter((l) => l.includes('PATCH_TRACKING_LIMITED'));
        const toolRecord = evaluations.find((e) => e.event?.kind === 'tool.pre') || null;
        const toolEvent = toolRecord?.event || null;
        const normalizedInput = toolEvent?.tool?.input ?? null;
        const expectedReason = variant === 'multi-target' ? 'multiple_targets' : 'conflicting_native_fields';
        const expectedTargetCount = variant === 'multi-target' ? 2 : 0;
        nonEnforcedControls.push({
          name: variant + '-' + guardMode, variant, guardMode, purePlan,
          expectedDiagnostic: expectedDiagnostic(expectedReason, expectedTargetCount, guardMode),
          expectedNormalizedKeys: Object.keys(rawArgs).sort(),
          hostDecision: hostDecision ?? null, hostDecisionKeys: hostDecision && typeof hostDecision === 'object' ? Object.keys(hostDecision).sort() : [],
          hostDecisionKind: hostDecision && typeof hostDecision === 'object' ? hostDecision.kind ?? null : null,
          nextCalls, nativeNameAfter: exec.name, nativeArgsUnchanged: JSON.stringify(exec.arguments) === beforeArgs,
          nativeArgKeysBefore: beforeKeys, nativeArgKeysAfter: Object.keys(exec.arguments),
          rawArgsAfter: JSON.parse(JSON.stringify(exec.arguments)),
          normalizedInput, normalizedInputKeys: normalizedInput && typeof normalizedInput === 'object' ? Object.keys(normalizedInput).sort() : [],
          canonical: toolEvent?.tool?.canonical ?? null,
          warnings: diagnostics, warningLines, evaluatedKinds: evaluations.map((e) => e.event?.kind),
          envelopeDirectiveKinds: (toolRecord?.envelope?.directives || []).map((d) => d.kind),
        });
      }
    }
    const strictAllowedNormalization = allowed.every((c) => {
      const raw = patchCases.find((p) => p.name === c.name).rawArgs();
      if (!equality(c.normalizedInputKeys, c.expectation && patchCases.find((p) => p.name === c.name).expectedNormalizedKeys)) return false;
      if (c.normalizedInput.file_path !== c.expectation.file_path) return false;
      return Object.keys(raw).every((k) => equality(c.normalizedInput[k], raw[k]));
    });
    const denialReasons = limited.map((c) => c.hostDecision?.reason || '');
    const diagnosticsByCase = Object.fromEntries(limited.map((c) => [c.name, c.patchDiagnostics]));
    const checks = {
      allInstalledDtoCasesMatchExpectedPlans: cases.length === patchCases.length && cases.every((c) => equality(c.purePlan, c.expectation)),
      singleAddInputDtoTracksExactlyOneTarget: equality(by['single-add'].purePlan, { kind: 'single', file_path: 'src/only.txt', targetCount: 1 }) && by['single-add'].normalizedInput?.file_path === 'src/only.txt' && by['single-add'].canonical === 'Edit' && by['single-add'].patchDiagnostics.length === 0,
      singleUpdateInputDtoTracksExactlyOneTarget: equality(by['single-update'].purePlan, { kind: 'single', file_path: 'src/existing.txt', targetCount: 1 }) && by['single-update'].normalizedInput?.file_path === 'src/existing.txt' && by['single-update'].canonical === 'Edit' && by['single-update'].patchDiagnostics.length === 0,
      legitimateEscalationAllowedAndTargetTracked: by['legitimate-escalation'].hostDecisionKind === 'allow' && by['legitimate-escalation'].purePlan.kind === 'single' && by['legitimate-escalation'].normalizedInput?.file_path === 'src/existing.txt' && by['legitimate-escalation'].normalizedInput?.sandbox_permissions === 'workspace-write' && by['legitimate-escalation'].normalizedInput?.justification === 'write the fix' && by['legitimate-escalation'].patchDiagnostics.length === 0,
      everyAllowedSingleReachesWorkerAndNext: allowed.length === 3 && allowed.every((c) => c.hostDecisionKind === 'allow' && equality(c.hostDecision, { kind: 'allow' }) && c.nextCalls === 1 && equality(c.evaluatedKinds, ['tool.pre']) && c.envelopeDirectiveKinds.length > 0 && c.canonical === 'Edit' && c.patchDiagnostics.length === 0 && c.warningLines.length === 0),
      everyAllowedSingleNormalizesOnlyItsDtoPlusOneFilePath: strictAllowedNormalization,
      multiAddLimitedMultipleTargetsCountTwo: equality(by['multi-add-two-targets'].purePlan, { kind: 'limited', reason: 'multiple_targets', targetCount: 2 }),
      deleteLimitedDeleteNotSupportedCountOne: equality(by['single-delete'].purePlan, { kind: 'limited', reason: 'delete_not_supported', targetCount: 1 }),
      moveLimitedMoveRenameNotSupportedCountOne: equality(by['move-and-update'].purePlan, { kind: 'limited', reason: 'move_rename_or_copy_not_supported', targetCount: 1 }),
      hostileDualKeyInputOutsideLimitedConflictingNoTarget: equality(by['hostile-dual-key-input-outside'].purePlan, { kind: 'limited', reason: 'conflicting_native_fields', targetCount: 0 }) && equality(by['hostile-dual-key-input-outside'].rawArgsAfter, { input: outsidePwn, patch: singleAdd }),
      forgedFilePathExtraKeyLimitedConflictingNoTarget: equality(by['conflicting-forged-file-path'].purePlan, { kind: 'limited', reason: 'conflicting_native_fields', targetCount: 0 }),
      extraRawKeyLimitedConflictingNoTarget: equality(by['conflicting-extra-raw-key'].purePlan, { kind: 'limited', reason: 'conflicting_native_fields', targetCount: 0 }),
      legacyPatchOnlyPayloadLimitedConflictingNoTarget: equality(by['conflicting-legacy-patch-only'].purePlan, { kind: 'limited', reason: 'conflicting_native_fields', targetCount: 0 }),
      missingAndNonstringInputLimitedUnsupportedPayload: ['unsupported-missing-input', 'unsupported-nonstring-input-number'].every((n) => equality(by[n].purePlan, { kind: 'limited', reason: 'unsupported_native_payload', targetCount: 0 })),
      wrongTypedEscalationLimitedUnsupportedPayload: ['unsupported-wrong-typed-sandbox', 'unsupported-wrong-typed-justification'].every((n) => equality(by[n].purePlan, { kind: 'limited', reason: 'unsupported_native_payload', targetCount: 0 })),
      everyLimitedCaseEnforcedStrictHostDenyBeforeWorkerAndNext: limited.length === limitedExpected.length && limited.length === 11 && limited.every((c) => c.hostDecisionKind === 'deny' && equality(c.hostDecisionKeys, ['kind', 'reason']) && c.hostDecision?.reason === expectedLimitedReason(c.purePlan.reason) && c.nextCalls === 0 && c.evaluatedKinds.length === 0 && c.envelopeDirectiveKinds.length === 0 && c.normalizedInput === null && c.canonical === null),
      strictDenialReasonsCarryVisibleLiteralAndRepairGuidance: denialReasons.every((r) => r.includes('PATCH_TRACKING_LIMITED (') && r.includes('worktree guard refused it before execution') && r.includes(repairGuidance)),
      everyLimitedCaseEmitsOneExactStructuredEnforcementWarning: limited.every((c) => c.patchDiagnostics.length === 1 && equality(c.patchDiagnostics[0], expectedDiagnostic(c.purePlan.reason, c.purePlan.targetCount, 'enforce')) && c.warningLines.length === 1 && c.warningLines[0] === diagnosticPrefix + JSON.stringify(expectedDiagnostic(c.purePlan.reason, c.purePlan.targetCount, 'enforce')) && c.patchDiagnostics[0].worktreeGuardMode === 'enforce'),
      everyCasePreservesNativeNameRawArgumentsAndKeys: cases.every((c) => c.nativeNameAfter === 'apply_patch' && c.nativeArgsUnchanged && equality(c.nativeArgKeysAfter, c.nativeArgKeysBefore)),
      shadowOffWarningsHonestModeLabelledNonEnforcement: nonEnforcedControls.length === 4 && nonEnforcedControls.every((c) => c.warnings.length === 1 && equality(c.warnings[0], c.expectedDiagnostic) && c.warningLines.length === 1 && c.warningLines[0] === diagnosticPrefix + JSON.stringify(c.expectedDiagnostic) && c.warnings[0].worktreeGuardMode === c.guardMode && !c.warningLines[0].includes('refused it before execution') && !c.warningLines[0].includes('PACT would have refused')),
      shadowOffNotRefusedReachesRealWorkerAndNext: nonEnforcedControls.every((c) => c.hostDecisionKind === 'allow' && equality(c.hostDecision, { kind: 'allow' }) && c.nextCalls === 1 && equality(c.evaluatedKinds, ['tool.pre']) && c.envelopeDirectiveKinds.length > 0 && c.canonical === 'Edit'),
      shadowOffNoPartialFilePathOrNativeMutation: nonEnforcedControls.every((c) => c.normalizedInput && !Object.prototype.hasOwnProperty.call(c.normalizedInput, 'file_path') && equality(c.normalizedInputKeys, c.expectedNormalizedKeys) && equality(c.normalizedInput, c.rawArgsAfter) && c.nativeNameAfter === 'apply_patch' && c.nativeArgsUnchanged && equality(c.nativeArgKeysAfter, c.nativeArgKeysBefore)),
    };
    const logWarningText = limited.map((c) => c.warningLines[0] || '').join('\n');
    const modelVisibleDenialText = denialReasons.join('\n');
    const shadowOffWarningText = nonEnforcedControls.map((c) => c.warningLines[0] || '').join('\n');
    const resultF07 = {
      boundary: 'installed/pinned source contracts + real adapter wire and real pinned Python worker controls using controlled synthetic installed-shaped apply_patch tool.pre events; NOT a live installed-host tool invocation or file edit',
      controlKind: 'controlled synthetic canonical apply_patch inputs using the installed rc.4 DTO shape, passed directly to ctx.emit("tools/pre-execute") on the real adapter wire listener with the real HarnessWorker and pinned hooks',
      liveInstalledHostToolInvocation: false, liveFileEdits: false,
      installedRc4ApplyPatchDto: { authoritativeInput: 'input: string (patch grammar)', optionalNonAddressingEscalation: ['sandbox_permissions', 'justification'], additionalOwnKeys: 'ANY other own key, including legacy patch or file_path, is conflicting_native_fields with targetCount 0 and no file_path', invalidShape: 'missing/nonstring input or wrong-typed escalation is unsupported_native_payload with targetCount 0' },
      enforcement: 'worktree_guard mode enforce: every limited native apply_patch case in cases (including hostile dual-key, forged file_path, extra raw key, missing/nonstring input and wrong-typed escalation) receives a strict host PreToolDecision {kind:"deny",reason:<PATCH_TRACKING_LIMITED + repair guidance>} before the worker/ask path; the worker is not called and next() is not called for refused limited cases. Allowed single unambiguous Add/Update input DTOs, including one with legitimate sandbox_permissions and justification strings, still reach the real worker and pinned hook boundary with exactly one normalized file_path.',
      limitedRepairGuidance: repairGuidance,
      nonEnforcedControls, shadowOffWarningText,
      enforcementScope: 'Enforce controls (cases) use mode enforce for every installed apply_patch DTO case, including allowed singles, legitimate escalation, unsupported/malformed payloads, hostile dual-key and extra-key inputs. nonEnforcedControls separately use mode shadow with gates.worktree_guard shadow and off for multi-target and hostile dual-key inputs; they are not refused, reach the real worker and next boundary with raw args untouched, emit only honest mode-labelled warnings, and are not claimed to prevent execution.',
      pinnedTrackerContract: { track_files: 'extract_file_path(tool_input) reads one file_path string; track_file(file_path, tool_name) records one path; main tracks only when that single extracted path is non-empty.', file_tracker: 'main reads input_data.tool_input.file_path as one path and track_edit records that one edit.', note: 'Pinned hooks accept one path per invocation; they cannot represent a multi-file apply_patch call.' },
      cases, checks, pass: Object.values(checks).every(Boolean),
      warningText: logWarningText + '\n\nModel-visible host denial reasons:\n' + modelVisibleDenialText + '\n\nNon-enforced (shadow/off) structured warnings (honest, no enforcement claimed):\n' + shadowOffWarningText,
      logWarningText, modelVisibleDenialText, visibleDiagnosticLiteral: 'PATCH_TRACKING_LIMITED', workerWarnings,
    };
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
    return { boundary: `installed-host API surface absence + pinned PACT v${PINNED_PACT_VERSION} source + real adapter handler and real worker`, event: event, sentInputKeys: Object.keys(richInfo), forwardedPayloadKeys: Object.keys(payload), discardedFields: discarded, discardedValues: { transcript_path: transcriptSentinel, last_assistant_message: [messageSentinel], backgroundTasks: [tasksSentinel] }, evaluationEnvelope: evaluated?.envelope ?? null, warnings: logs.warn, checks, pass: Object.values(checks).every(Boolean), warningText: 'External DSH boundary (documented product limit): the installed host exposes no Claude-Code SubagentStop hook-control channel or hook_event_name/stop_hook_active/transcript/last_assistant_message/background_tasks inputs. DSH subagent/end is observe-only; PACT validates only the forwarded provider/stopReason declaration boundary and does not receive those inputs. validate_handoff cannot inspect the discarded transcript, last message or background jobs on DSH. Keep HANDOFF validation as an explicit adapter boundary; do not claim transcript, last-assistant-message, background-task or stop-loop inputs reach validate_handoff.', workerWarnings };
  } finally { await worker.stop(); }
}

result.f04 = await f04Control();
result.f07 = await f07Control();
result.d08 = await d08Control();
process.stdout.write(JSON.stringify(result) + '\n');
