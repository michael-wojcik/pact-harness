/** A05/A06/A07/A08 — normalization, alias plans and typed tool events (F-01/F-03/F-07/F-06). */
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { normalizeConfig, wire } from '../index.js';
import { HarnessWorker } from '../lib/worker.js';

import {
  CANONICAL_TOOLS,
  SKILL_HOOK_ALIASES,
  TOOL_ALIASES,
  canonicalize,
  inspectPatchTargets,
  normalizeArguments,
  normalizeToolResult,
} from '../lib/tools.js';
import * as events from '../lib/events.js';

const ctx = { get() { return undefined; } };
const execFor = (name, args, extra = {}) => ({
  callId: 'call-1',
  name,
  arguments: args,
  agent: {
    session: { id: 'sess-normalize', header: { cwd: '/tmp/project' } },
    name: 'lead',
  },
  ...extra,
});
const pre = (exec, result) => events.toolEvent('tool.pre', exec, ctx, result);
const patch = (...body) => '*** Begin Patch\n' + body.join('\n') + '\n*** End Patch\n';
const hooksRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../../vendor/pact-plugin/pact-plugin/hooks');

// Run the real pinned merge_guard_post.main() with an isolated token directory
// per case. Each case is a sequence of hook frames sharing that token directory;
// every frame reports stdout/stderr, exit code and the token files on disk.
function runPinnedMergeGuardPost(cases) {
  const script = [
    'import contextlib, io, json, pathlib, sys, tempfile',
    'from unittest.mock import patch',
    'import merge_guard_post as hook',
    'cases = json.load(sys.stdin)',
    'results = []',
    'for frames in cases:',
    '    with tempfile.TemporaryDirectory() as td:',
    '        token_dir = pathlib.Path(td)',
    '        events = []',
    '        with patch.object(hook, \'TOKEN_DIR\', token_dir):',
    '            for frame in frames:',
    '                out = io.StringIO()',
    '                err = io.StringIO()',
    '                code = None',
    '                with patch.object(sys, \'stdin\', io.StringIO(json.dumps(frame))), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):',
    '                    try:',
    '                        hook.main()',
    '                    except SystemExit as exc:',
    '                        code = exc.code',
    '                names = sorted(p.name for p in token_dir.iterdir() if p.is_file() and p.name.startswith(\'merge-authorized-\'))',
    '                events.append({\'code\': code, \'stdout\': out.getvalue(), \'stderr\': err.getvalue(), \'activeTokens\': [n for n in names if not n.endswith(\'.consumed\')], \'consumedTokens\': [n for n in names if n.endswith(\'.consumed\')]})',
    '        results.append(events)',
    'print(json.dumps(results))',
  ].join('\n');
  const run = spawnSync(process.env.PACT_TEST_PYTHON ?? 'python3', ['-c', script], {
    input: JSON.stringify(cases), encoding: 'utf8', timeout: 30000,
    env: { ...process.env, PYTHONPATH: hooksRoot },
  });
  assert.equal(run.status, 0, run.stderr);
  return JSON.parse(run.stdout);
}

// Run ordered real pinned post/pre hook frames against one fresh TOKEN_DIR per
// case. This exercises the actual mint, approval-token context and pre-hook
// consumption/denial decision, not a reimplementation of either guard.
function runPinnedMergeGuardSequence(cases) {
  const script = [
    'import contextlib, io, json, pathlib, sys, tempfile',
    'from unittest.mock import patch',
    'import merge_guard_post as post',
    'import merge_guard_pre as pre',
    'cases = json.load(sys.stdin)',
    'results = []',
    'for frames in cases:',
    '    with tempfile.TemporaryDirectory() as td:',
    '        token_dir = pathlib.Path(td)',
    '        events = []',
    '        with patch.object(post, \'TOKEN_DIR\', token_dir), patch.object(pre, \'TOKEN_DIR\', token_dir):',
    '            for step in frames:',
    '                hook = pre if step.get(\'hook\') == \'pre\' else post',
    '                frame = step[\'frame\']',
    '                out = io.StringIO()',
    '                err = io.StringIO()',
    '                code = None',
    '                with patch.object(sys, \'stdin\', io.StringIO(json.dumps(frame))), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):',
    '                    try:',
    '                        hook.main()',
    '                    except SystemExit as exc:',
    '                        code = exc.code',
    '                names = sorted(p.name for p in token_dir.iterdir() if p.is_file() and p.name.startswith(\'merge-authorized-\'))',
    '                tokens = []',
    '                for name in names:',
    '                    if name.endswith(\'.consumed\') or \'.use-\' in name:',
    '                        continue',
    '                    tokens.append(json.loads((token_dir / name).read_text()))',
    '                events.append({\'code\': code, \'stdout\': out.getvalue(), \'stderr\': err.getvalue(), \'activeTokens\': [n for n in names if not n.endswith(\'.consumed\') and \'.use-\' not in n], \'consumedTokens\': [n for n in names if n.endswith(\'.consumed\')], \'useMarkers\': [n for n in names if \'.use-\' in n], \'tokens\': tokens})',
    '        results.append(events)',
    'print(json.dumps(results))',
  ].join('\n');
  const run = spawnSync(process.env.PACT_TEST_PYTHON ?? 'python3', ['-c', script], {
    input: JSON.stringify(cases), encoding: 'utf8', timeout: 30000,
    env: { ...process.env, PYTHONPATH: hooksRoot },
  });
  assert.equal(run.status, 0, run.stderr);
  return JSON.parse(run.stdout);
}

test('native bash success normalizes flat', () => {
  const value = { stdout: 'ok\n', stderr: '', exitCode: 0 };
  const snapshot = structuredClone(value);
  assert.deepEqual(normalizeToolResult('Bash', { command: 'true' }, value, 'bash'), {
    stdout: 'ok\n', stderr: '', interrupted: false,
  });
  assert.deepEqual(value, snapshot, 'native value must not be mutated');
  assert.deepEqual(
    normalizeToolResult('Bash', {}, { stdout: 'x', stderr: 'warn', exitCode: 0, interrupted: false }, 'bash'),
    { stdout: 'x', stderr: 'warn', interrupted: false },
  );
  // The event path applies the same arm without touching result.value.
  const event = pre(execFor('bash', { command: 'true' }), { isError: false, value });
  assert.deepEqual(event.tool.result, { stdout: 'ok\n', stderr: '', interrupted: false });
  assert.deepEqual(value, snapshot);
});

test('installed_foreground_bash_dto_normalizes_flat_with_strict_boundary', () => {
  // Verbatim installed dsh-tool-bash foreground DTO (review F-RC-01 fixture).
  const dto = {
    kind: 'foreground', cwd: '/tmp', exitCode: 0, signal: null, timedOut: false,
    aborted: false, timeoutMs: 120000,
    stdout: { text: 'Merged pull request #123', truncated: false },
    stderr: { text: '', truncated: false },
  };
  const snapshot = structuredClone(dto);
  const flat = { stdout: 'Merged pull request #123', stderr: '', interrupted: false };
  assert.deepEqual(normalizeToolResult('Bash', { command: 'gh pr merge 123' }, dto, 'bash'), flat);
  assert.deepEqual(dto, snapshot, 'the native DTO is never mutated');
  const event = pre(execFor('bash', { command: 'gh pr merge 123' }), { isError: false, value: dto });
  assert.deepEqual(event.tool.result, flat, 'events.toolEvent retires the merge token through the flat success shape');
  assert.deepEqual(dto, snapshot);
  // Truncated streams are still a completed foreground success; stopped-free
  // optional installed fields are validated too.
  const rich = {
    kind: 'foreground', cwd: '/work', exitCode: 0, signal: null, timedOut: false, aborted: false,
    timeoutMs: 0,
    stdout: { text: 'stream tail', truncated: true, spillPath: '/tmp/out.log' },
    stderr: { text: 'warnings', truncated: true, spillPath: '/tmp/err.log' },
    sandbox: { mode: 'workspace-write', denied: false, enforcement: 'landlock', runnerFailed: false, remote: false },
  };
  assert.deepEqual(normalizeToolResult('Bash', {}, rich, 'bash'), { stdout: 'stream tail', stderr: 'warnings', interrupted: false });
  const minimalSandbox = { ...structuredClone(dto), sandbox: { mode: 'danger-full-access', denied: true } };
  assert.deepEqual(normalizeToolResult('Bash', {}, minimalSandbox, 'bash'), flat);
  // For this DTO only canonical Bash with native bash or pwsh qualifies.
  for (const [canonical, native] of [['Bash', 'terminal_send'], ['Bash', 'node'], ['Edit', 'bash'], ['Shell', 'bash'], ['Bash', undefined]]) {
    assert.deepEqual(normalizeToolResult(canonical, {}, dto, native), { value: dto }, canonical + '/' + native);
  }
});

test('installed_foreground_pwsh_dto_uses_strict_closed_foreground_normalization', () => {
  // Verbatim installed dsh-tool-pwsh canonicalPwshResult foreground producer
  // shape: same closed foreground DTO as bash, with no legacy flat form.
  const dto = {
    kind: 'foreground', cwd: '/tmp/project', exitCode: 0, signal: null, timedOut: false,
    aborted: false, timeoutMs: 120000,
    stdout: { text: 'Merged pull request #321', truncated: false },
    stderr: { text: '', truncated: false },
  };
  const flat = { stdout: 'Merged pull request #321', stderr: '', interrupted: false };
  const snapshot = structuredClone(dto);
  assert.deepEqual(normalizeToolResult('Bash', { command: 'gh pr merge 321' }, dto, 'pwsh'), flat);
  assert.deepEqual(dto, snapshot, 'native pwsh DTO is never mutated');
  const event = pre(execFor('pwsh', { command: 'gh pr merge 321' }), { isError: false, value: dto });
  assert.equal(event.tool.canonical, 'Bash');
  assert.equal(event.tool.native, 'pwsh');
  assert.equal(event.tool.input.command, 'gh pr merge 321');
  assert.deepEqual(event.tool.result, flat);
  assert.deepEqual(dto, snapshot);
  // Optional stopped-free pwsh fields admitted by the installed producer:
  // truncated/spilled streams and a strict sandbox without remote.
  const rich = {
    ...structuredClone(dto),
    stdout: { text: 'stream tail', truncated: true, spillPath: '/tmp/out.log' },
    stderr: { text: 'warnings', truncated: true, spillPath: '/tmp/err.log' },
    sandbox: { mode: 'workspace-write', denied: false, enforcement: 'sandbox', runnerFailed: false },
  };
  assert.deepEqual(normalizeToolResult('Bash', {}, rich, 'pwsh'), { stdout: 'stream tail', stderr: 'warnings', interrupted: false });
  assert.deepEqual(normalizeToolResult('Bash', {}, { ...structuredClone(dto), sandbox: { mode: 'danger-full-access', denied: true } }, 'pwsh'), flat);
  // The synthetic legacy flat fixture is bash-only and never admitted for pwsh.
  const legacyFlat = { stdout: 'Merged pull request #321', stderr: '', exitCode: 0 };
  assert.deepEqual(normalizeToolResult('Bash', {}, legacyFlat, 'pwsh'), { value: legacyFlat });
  assert.deepEqual(pre(execFor('pwsh', { command: 'gh pr merge 321' }), { isError: false, value: legacyFlat }).tool.result, { value: legacyFlat });
  // Only canonical Bash + native pwsh uses this arm.
  for (const [canonical, native] of [['Edit', 'pwsh'], ['Shell', 'pwsh'], ['Bash', 'pwsh.exe'], ['Bash', 'bash']]) {
    if (canonical === 'Bash' && native === 'bash') continue;
    assert.deepEqual(normalizeToolResult(canonical, {}, dto, native), { value: dto }, canonical + '/' + native);
  }
});

test('installed_pwsh_malformed_uncertain_and_nonforeground_results_stay_wrapped', () => {
  const base = {
    kind: 'foreground', cwd: '/tmp/project', exitCode: 0, signal: null, timedOut: false,
    aborted: false, timeoutMs: 120000,
    stdout: { text: 'Merged pull request #321', truncated: false },
    stderr: { text: '', truncated: false },
  };
  const mutate = (fn) => { const value = structuredClone(base); fn(value); return value; };
  const cases = [
    ['background decorated like foreground', mutate((v) => { v.kind = 'background'; })],
    ['promoted decorated like foreground', mutate((v) => { v.kind = 'promoted'; })],
    ['missing kind', mutate((v) => { delete v.kind; })],
    ['nonzero exit', mutate((v) => { v.exitCode = 1; })],
    ['pending null exit', mutate((v) => { v.exitCode = null; })],
    ['string zero exit', mutate((v) => { v.exitCode = '0'; })],
    ['terminated signal', mutate((v) => { v.signal = 'SIGTERM'; })],
    ['missing signal', mutate((v) => { delete v.signal; })],
    ['timed out', mutate((v) => { v.timedOut = true; })],
    ['missing timedOut', mutate((v) => { delete v.timedOut; })],
    ['aborted', mutate((v) => { v.aborted = true; })],
    ['missing aborted', mutate((v) => { delete v.aborted; })],
    ['missing cwd', mutate((v) => { delete v.cwd; })],
    ['negative timeoutMs', mutate((v) => { v.timeoutMs = -1; })],
    ['missing timeoutMs', mutate((v) => { delete v.timeoutMs; })],
    ['flat string stdout', mutate((v) => { v.stdout = 'Merged pull request #321'; })],
    ['missing stdout truncated', mutate((v) => { delete v.stdout.truncated; })],
    ['nonboolean stdout truncated', mutate((v) => { v.stdout.truncated = 0; })],
    ['unknown stream field', mutate((v) => { v.stdout.extra = true; })],
    ['nonstring spillPath', mutate((v) => { v.stdout.spillPath = 7; })],
    ['malformed stderr', mutate((v) => { v.stderr = { text: '' }; })],
    ['missing stderr', mutate((v) => { delete v.stderr; })],
    ['stopped user outcome string', mutate((v) => { v.stopped = 'user'; })],
    ['stopped tool-call-aborted outcome string', mutate((v) => { v.stopped = 'tool call aborted'; })],
    ['stopped empty string', mutate((v) => { v.stopped = ''; })],
    ['nonstring stopped', mutate((v) => { v.stopped = false; })],
    ['unknown top-level field', mutate((v) => { v.extra = true; })],
    ['legacy interrupted field', mutate((v) => { v.interrupted = false; })],
    ['pwsh sandbox remote', mutate((v) => { v.sandbox = { mode: 'workspace-write', denied: false, remote: false }; })],
    ['pwsh sandbox wrong denied type', mutate((v) => { v.sandbox = { mode: 'workspace-write', denied: 'false' }; })],
    ['pwsh sandbox unknown field', mutate((v) => { v.sandbox = { mode: 'workspace-write', denied: false, extra: 1 }; })],
    ['malformed sandbox', mutate((v) => { v.sandbox = { mode: 'workspace-write' }; })],
  ];
  for (const [label, value] of cases) {
    const snapshot = structuredClone(value);
    assert.deepEqual(normalizeToolResult('Bash', {}, value, 'pwsh'), { value }, label);
    const event = pre(execFor('pwsh', { command: 'gh pr merge 321' }), { isError: false, value });
    assert.deepEqual(event.tool.result, { value }, label + ' through events.toolEvent');
    assert.deepEqual(value, snapshot, label + ' untouched');
  }
});

test('installed_dto_negatives_never_flatten', () => {
  const base = {
    kind: 'foreground', cwd: '/tmp', exitCode: 0, signal: null, timedOut: false,
    aborted: false, timeoutMs: 120000,
    stdout: { text: 'ok', truncated: false },
    stderr: { text: '', truncated: false },
  };
  const mutate = (fn) => { const value = structuredClone(base); fn(value); return value; };
  const cases = [
    ['background decorated like foreground', mutate((v) => { v.kind = 'background'; })],
    ['promoted decorated like foreground', mutate((v) => { v.kind = 'promoted'; })],
    ['kind undefined', mutate((v) => { v.kind = undefined; })],
    ['nonzero exit', mutate((v) => { v.exitCode = 1; })],
    ['pending/timed-out null exit', mutate((v) => { v.exitCode = null; })],
    ['string exit', mutate((v) => { v.exitCode = '0'; })],
    ['terminated signal', mutate((v) => { v.signal = 'SIGTERM'; })],
    ['missing signal', mutate((v) => { delete v.signal; })],
    ['timed out', mutate((v) => { v.timedOut = true; })],
    ['missing timedOut', mutate((v) => { delete v.timedOut; })],
    ['aborted', mutate((v) => { v.aborted = true; })],
    ['missing aborted', mutate((v) => { delete v.aborted; })],
    ['missing cwd', mutate((v) => { delete v.cwd; })],
    ['numeric cwd', mutate((v) => { v.cwd = 7; })],
    ['missing timeoutMs', mutate((v) => { delete v.timeoutMs; })],
    ['negative timeoutMs', mutate((v) => { v.timeoutMs = -1; })],
    ['infinite timeoutMs', mutate((v) => { v.timeoutMs = Infinity; })],
    ['string stdout instead of nested stream', mutate((v) => { v.stdout = 'ok'; })],
    ['null stdout', mutate((v) => { v.stdout = null; })],
    ['missing stdout', mutate((v) => { delete v.stdout; })],
    ['nonstring stdout text', mutate((v) => { v.stdout.text = 7; })],
    ['missing stdout text', mutate((v) => { delete v.stdout.text; })],
    ['missing stdout truncated', mutate((v) => { delete v.stdout.truncated; })],
    ['string truncated', mutate((v) => { v.stdout.truncated = 'false'; })],
    ['unknown stream field', mutate((v) => { v.stdout.extra = true; })],
    ['nonstring spillPath', mutate((v) => { v.stdout.truncated = true; v.stdout.spillPath = 9; })],
    ['malformed stderr stream', mutate((v) => { v.stderr = { text: 'x' }; })],
    ['missing stderr', mutate((v) => { delete v.stderr; })],
    ['nonstring stopped', mutate((v) => { v.stopped = 42; })],
    ['null stopped', mutate((v) => { v.stopped = null; })],
    ['stopped user outcome string', mutate((v) => { v.stopped = 'user'; })],
    ['stopped tool-call-aborted outcome string', mutate((v) => { v.stopped = 'tool call aborted'; })],
    ['stopped empty string', mutate((v) => { v.stopped = ''; })],
    ['unknown top-level field', mutate((v) => { v.extra = true; })],
    ['legacy interruption flag on DTO', mutate((v) => { v.interrupted = false; })],
    ['sandbox missing denied', mutate((v) => { v.sandbox = { mode: 'workspace-write' }; })],
    ['sandbox wrong denied type', mutate((v) => { v.sandbox = { mode: 'workspace-write', denied: 'false' }; })],
    ['sandbox missing mode', mutate((v) => { v.sandbox = { denied: false }; })],
    ['sandbox unknown field', mutate((v) => { v.sandbox = { mode: 'workspace-write', denied: false, extra: true }; })],
    ['sandbox nonstring enforcement', mutate((v) => { v.sandbox = { mode: 'workspace-write', denied: false, enforcement: 1 }; })],
    ['sandbox nonboolean runnerFailed', mutate((v) => { v.sandbox = { mode: 'workspace-write', denied: false, runnerFailed: 'no' }; })],
    ['sandbox null remote', mutate((v) => { v.sandbox = { mode: 'workspace-write', denied: false, remote: null }; })],
  ];
  for (const [label, value] of cases) {
    const snapshot = structuredClone(value);
    assert.deepEqual(normalizeToolResult('Bash', {}, value, 'bash'), { value }, label);
    const event = pre(execFor('bash', { command: 'gh pr merge 123' }), { isError: false, value });
    assert.deepEqual(event.tool.result, { value }, label + ' through events.toolEvent');
    assert.deepEqual(value, snapshot, label + ' untouched');
  }
  // An exotic own 'stopped' accessor must also fail closed without being
  // invoked by the strict descriptor inspection.
  const accessorStopped = structuredClone(base);
  let stoppedGetterCalls = 0;
  Object.defineProperty(accessorStopped, 'stopped', {
    enumerable: true, configurable: true,
    get() { stoppedGetterCalls += 1; throw new Error('stopped getter must not run'); },
  });
  assert.deepEqual(normalizeToolResult('Bash', {}, accessorStopped, 'bash'), { value: accessorStopped });
  assert.equal(stoppedGetterCalls, 0, 'normalization reads descriptors, never invokes a stopped getter');
});

test('native_value_untouched', () => {
  const value = { stdout: 'sensitive', stderr: 'err', exitCode: 0, interrupted: false };
  const exec = execFor('bash', { command: 'echo sensitive' });
  const argsSnapshot = structuredClone(exec.arguments);
  const event = pre(exec, { value });
  assert.deepEqual(event.tool.result, { stdout: 'sensitive', stderr: 'err', interrupted: false });
  assert.deepEqual(value, { stdout: 'sensitive', stderr: 'err', exitCode: 0, interrupted: false });
  assert.deepEqual(exec.arguments, argsSnapshot);
  assert.equal(exec.arguments.command, 'echo sensitive');
});

test('r19_legacy_flat_bash_success_is_a_strict_closed_affirmative_shape', () => {
  const flat = (stdout = 'ok', stderr = 'warn') => ({ stdout, stderr, interrupted: false });
  const nullProto = Object.assign(Object.create(null), { stdout: 'null proto', stderr: '', exitCode: 0 });
  for (const value of [
    { stdout: 'ok', stderr: 'warn', exitCode: 0 },
    { stdout: 'ok', stderr: 'warn', exitCode: 0, interrupted: false },
    Object.freeze({ stdout: 'ok', stderr: 'warn', exitCode: 0, interrupted: false }),
    nullProto,
  ]) {
    const expected = flat(value.stdout, value.stderr);
    assert.deepEqual(normalizeToolResult('Bash', { command: 'echo ok' }, value, 'bash'), expected);
    const event = pre(execFor('bash', { command: 'echo ok' }), { isError: false, value });
    assert.deepEqual(event.tool.result, expected);
  }
  assert.deepEqual(normalizeToolResult('Bash', {}, { stdout: 'ok', stderr: 'warn', exitCode: -0 }, 'bash'), flat());

  const cases = [
    ['cold finding: reported error beside success-looking fields', { stdout: '', stderr: 'failed', exitCode: 0, error: 'failed', isError: true }],
    ['unknown error field', { stdout: 'ok', stderr: '', exitCode: 0, error: 'partial failure' }],
    ['unknown errorMessage field', { stdout: 'ok', stderr: '', exitCode: 0, errorMessage: 'failed' }],
    ['unknown isError false', { stdout: 'ok', stderr: '', exitCode: 0, isError: false }],
    ['unknown isError true', { stdout: 'ok', stderr: '', exitCode: 0, isError: true }],
    ['extra nested payload', { stdout: 'ok', stderr: '', exitCode: 0, extra: { keep: true } }],
    ['unknown extra undefined', { stdout: 'ok', stderr: '', exitCode: 0, extra: undefined }],
    ['unknown isInterrupt false', { stdout: 'ok', stderr: '', exitCode: 0, isInterrupt: false }],
    ['unknown is_interrupt false', { stdout: 'ok', stderr: '', exitCode: 0, is_interrupt: false }],
    ['unknown aborted false', { stdout: 'ok', stderr: '', exitCode: 0, aborted: false }],
    ['unknown timedOut false', { stdout: 'ok', stderr: '', exitCode: 0, timedOut: false }],
    ['unknown signal null', { stdout: 'ok', stderr: '', exitCode: 0, signal: null }],
    ['unknown signal', { stdout: 'ok', stderr: '', exitCode: 0, signal: 'SIGTERM' }],
    ['unknown stopped', { stdout: 'ok', stderr: '', exitCode: 0, stopped: 'user' }],
    ['unknown sandbox', { stdout: 'ok', stderr: '', exitCode: 0, sandbox: { mode: 'workspace-write', denied: false } }],
    ['unknown truncated', { stdout: 'ok', stderr: '', exitCode: 0, truncated: false }],
    ['unknown status', { stdout: 'ok', stderr: '', exitCode: 0, status: 'ok' }],
    ['unknown jobId', { stdout: 'ok', stderr: '', exitCode: 0, jobId: 'job-1' }],
    ['own kind even foreground', { stdout: 'ok', stderr: '', exitCode: 0, kind: 'foreground' }],
    ['interrupted true', { stdout: 'ok', stderr: '', exitCode: 0, interrupted: true }],
    ['interrupted string false', { stdout: 'ok', stderr: '', exitCode: 0, interrupted: 'false' }],
    ['interrupted zero', { stdout: 'ok', stderr: '', exitCode: 0, interrupted: 0 }],
    ['interrupted null', { stdout: 'ok', stderr: '', exitCode: 0, interrupted: null }],
    ['interrupted own undefined', { stdout: 'ok', stderr: '', exitCode: 0, interrupted: undefined }],
    ['missing exitCode', { stdout: 'ok', stderr: '' }],
    ['exitCode null', { stdout: 'ok', stderr: '', exitCode: null }],
    ['exitCode string zero', { stdout: 'ok', stderr: '', exitCode: '0' }],
    ['exitCode false', { stdout: 'ok', stderr: '', exitCode: false }],
    ['exitCode NaN', { stdout: 'ok', stderr: '', exitCode: Number.NaN }],
    ['exitCode Infinity', { stdout: 'ok', stderr: '', exitCode: Number.POSITIVE_INFINITY }],
    ['exitCode negative', { stdout: 'ok', stderr: '', exitCode: -1 }],
    ['exitCode positive', { stdout: 'ok', stderr: '', exitCode: 1 }],
    ['exitCode bigint', { stdout: 'ok', stderr: '', exitCode: 0n }],
    ['missing stdout', { stderr: '', exitCode: 0 }],
    ['stdout undefined', { stdout: undefined, stderr: '', exitCode: 0 }],
    ['stdout null', { stdout: null, stderr: '', exitCode: 0 }],
    ['stdout number', { stdout: 42, stderr: '', exitCode: 0 }],
    ['stdout boxed string', { stdout: new String('ok'), stderr: '', exitCode: 0 }],
    ['missing stderr', { stdout: 'ok', exitCode: 0 }],
    ['stderr undefined', { stdout: 'ok', stderr: undefined, exitCode: 0 }],
    ['stderr null', { stdout: 'ok', stderr: null, exitCode: 0 }],
    ['stderr number', { stdout: 'ok', stderr: 7, exitCode: 0 }],
    ['stderr boxed string', { stdout: 'ok', stderr: new String('err'), exitCode: 0 }],
  ];
  for (const [label, value] of cases) {
    const snapshot = structuredClone(value);
    const result = normalizeToolResult('Bash', { command: 'gh pr merge 7' }, value, 'bash');
    assert.deepEqual(Object.keys(result), ['value'], label + ' direct wrapper');
    assert.equal(result.value, value, label + ' direct raw identity');
    const event = pre(execFor('bash', { command: 'gh pr merge 7' }), { isError: false, value });
    assert.deepEqual(Object.keys(event.tool.result), ['value'], label + ' event wrapper');
    assert.equal(event.tool.result.value, value, label + ' event raw identity');
    assert.deepEqual(value, snapshot, label + ' raw value not mutated');
  }

  let getterCalls = 0;
  const withGetter = { stdout: 'ok', stderr: '', exitCode: 0 };
  Object.defineProperty(withGetter, 'error', { enumerable: true, get() { getterCalls++; return 'failed'; } });
  const accessorResult = normalizeToolResult('Bash', {}, withGetter, 'bash');
  assert.equal(accessorResult.value, withGetter);
  assert.deepEqual(Object.keys(accessorResult), ['value']);
  assert.equal(pre(execFor('bash', { command: 'true' }), { value: withGetter }).tool.result.value, withGetter);
  assert.equal(getterCalls, 0, 'unknown accessor is rejected from descriptors without invocation');

  const symbolKeyed = { stdout: 'ok', stderr: '', exitCode: 0 };
  symbolKeyed[Symbol('extra')] = false;
  const hidden = { stdout: 'ok', stderr: '', exitCode: 0 };
  Object.defineProperty(hidden, 'hidden', { value: false, enumerable: false });
  const inherited = Object.assign(Object.create({ extra: false }), { stdout: 'ok', stderr: '', exitCode: 0 });
  for (const [label, value] of [['symbol key', symbolKeyed], ['non-enumerable key', hidden], ['custom prototype', inherited]]) {
    assert.equal(normalizeToolResult('Bash', {}, value, 'bash').value, value, label);
    assert.equal(pre(execFor('bash', { command: 'true' }), { value }).tool.result.value, value, label + ' event');
  }
  for (const trap of ['getPrototypeOf', 'ownKeys', 'getOwnPropertyDescriptor']) {
    const hostile = new Proxy({ stdout: 'ok', stderr: '', exitCode: 0 }, { [trap]() { throw new Error(trap); } });
    assert.equal(normalizeToolResult('Bash', {}, hostile, 'bash').value, hostile);
    assert.equal(pre(execFor('bash', { command: 'true' }), { value: hostile }).tool.result.value, hostile);
  }

  // The closed legacy success form is native bash only; foreground DTO errors and interrupts stay uncertain.
  for (const native of ['pwsh', 'terminal_send', 'Bash', undefined]) {
    const value = { stdout: 'ok', stderr: '', exitCode: 0 };
    assert.equal(normalizeToolResult('Bash', {}, value, native).value, value, String(native));
  }
});

test('non_bash_value_not_unwrapped', () => {
  const completion = { stdout: '', stderr: '', exitCode: 0 };
  for (const [canonical, native] of [
    ['Bash', 'pwsh'], ['Bash', 'terminal_send'], ['Edit', 'bash'], ['Bash', 'Bash'],
    ['Bash', 'apply_patch'], ['Bash', undefined],
  ]) {
    assert.deepEqual(normalizeToolResult(canonical, {}, completion, native), { value: completion });
  }
  const edit = pre(execFor('edit', { file_path: '/tmp/a', old_string: 'a', new_string: 'b' }), { value: { ok: true } });
  assert.deepEqual(edit.tool.result, { value: { ok: true } });
  const ask = pre(execFor('ask_user_question', { questions: [{ id: 'q', question: 'Pick?', options: [{ label: 'yes', description: 'Affirmative' }] }] }),
    { value: { answers: [{ id: 'q', selected: ['yes'] }] } });
  assert.deepEqual(ask.tool.result, { answers: { 'Pick?': 'yes' } });
});

test('nonzero_and_unknown_exit_remain_wrapped', () => {
  const cases = [
    null, undefined, 'done', 0, [],
    { stdout: '', stderr: '', exitCode: 1 },
    { stdout: '', stderr: '', exitCode: -1 },
    { stdout: '', stderr: '', exitCode: '0' },
    { stdout: '', stderr: '', exitCode: false },
    { stdout: '', stderr: '' },
    { stdout: '', exitCode: 0 },
    { stderr: '', exitCode: 0 },
    { stdout: 42, stderr: '', exitCode: 0 },
    { stdout: new String('x'), stderr: '', exitCode: 0 },
    { stdout: '', stderr: null, exitCode: 0 },
    { stdout: '', stderr: '', exitCode: 0, interrupted: true },
    { stdout: '', stderr: '', exitCode: 0, interrupted: 'false' },
    { stdout: '', stderr: '', exitCode: 0, is_interrupt: true },
    { stdout: '', stderr: '', exitCode: 0, isInterrupt: true },
    { stdout: '', stderr: '', exitCode: 0, aborted: true },
    { stdout: '', stderr: '', exitCode: 0, signal: 'SIGINT' },
    { stdout: '', stderr: '', exitCode: 0, signal: { aborted: false } },
  ];
  for (const value of cases) {
    assert.deepEqual(normalizeToolResult('Bash', {}, value, 'bash'), { value }, JSON.stringify(value));
  }
  const bg = { kind: 'background', jobId: 'job-1' };
  assert.deepEqual(normalizeToolResult('Bash', {}, bg, 'terminal_send'), { value: bg });
  const promoted = { kind: 'promoted', jobId: 'job-2' };
  assert.deepEqual(normalizeToolResult('Bash', {}, promoted, 'terminal_send'), { value: promoted });
  const badViewport = { kind: 'foreground', viewport: 42 };
  assert.deepEqual(normalizeToolResult('Bash', {}, badViewport, 'terminal_send'), { value: badViewport });
});

test('terminal_foreground_still_retires', () => {
  // Installed rc.4 terminal foreground DTO: waitReason session_exit, exited
  // status with numeric integer exitCode 0 and signal null, boolean truncated.
  const value = {
    kind: 'foreground', viewport: 'done', waitReason: 'session_exit',
    sessionStatus: { kind: 'exited', exitCode: 0, signal: null }, truncated: false,
  };
  const snapshot = structuredClone(value);
  const flat = { stdout: 'done', stderr: '', interrupted: false };
  // Host default submit=true when omitted from input: omitted own key qualifies.
  assert.deepEqual(normalizeToolResult('Bash', { sessionId: 't1', text: 'git status' }, value, 'terminal_send'), flat);
  assert.deepEqual(normalizeToolResult('Bash', { sessionId: 't1', text: 'git status', submit: true }, value, 'terminal_send'), flat);
  const event = pre(execFor('terminal_send', { sessionId: 't1', text: 'true' }), { value });
  assert.equal(event.tool.native, 'terminal_send');
  assert.equal(event.tool.input.command, 'true');
  assert.deepEqual(event.tool.result, flat);
  assert.deepEqual(value, snapshot, 'native terminal DTO is never mutated');
  // Boolean truncation is a display fact, not failure; -0 is numeric 0.
  const truncated = { ...structuredClone(value), viewport: 'tail', truncated: true, sessionStatus: { kind: 'exited', exitCode: -0, signal: null } };
  assert.deepEqual(normalizeToolResult('Bash', { text: 'tail', submit: true }, truncated, 'terminal_send'), { stdout: 'tail', stderr: '', interrupted: false });
});

test('terminal_foreground_requires_affirmative_exited_success_and_submitted_input', () => {
  const base = {
    kind: 'foreground', viewport: 'Merged pull request #7', waitReason: 'session_exit',
    sessionStatus: { kind: 'exited', exitCode: 0, signal: null }, truncated: false,
  };
  const clone = () => structuredClone(base);
  const withStatus = (status) => ({ ...clone(), sessionStatus: status });
  const submitted = { sessionId: 't1', text: 'gh pr merge 7 --squash', submit: true };
  const cases = [
    ['background kind', { kind: 'background', jobId: 'job-1' }, submitted],
    ['promoted kind', { kind: 'promoted', jobId: 'job-2' }, submitted],
    ['missing kind', (() => { const v = clone(); delete v.kind; return v; })(), submitted],
    // Every running waitReason (including the session_exit+running contradiction).
    ['running stdin_read', withStatus({ kind: 'running' }), submitted],
    ['running inferred_idle', { ...withStatus({ kind: 'running' }), waitReason: 'inferred_idle' }, submitted],
    ['running timeout', { ...withStatus({ kind: 'running' }), waitReason: 'timeout' }, submitted],
    ['running session_exit contradiction', withStatus({ kind: 'running' }), submitted],
    ['exited inferred_idle', { ...clone(), waitReason: 'inferred_idle' }, submitted],
    ['exited stdin_read', { ...clone(), waitReason: 'stdin_read' }, submitted],
    ['exited timeout', { ...clone(), waitReason: 'timeout' }, submitted],
    ['unknown waitReason', { ...clone(), waitReason: 'idle' }, submitted],
    ['missing waitReason', (() => { const v = clone(); delete v.waitReason; return v; })(), submitted],
    ['nonstring waitReason', { ...clone(), waitReason: 7 }, submitted],
    // Only an exited status with numeric integer 0 / null signal is affirmative.
    ['exited nonzero', withStatus({ kind: 'exited', exitCode: 1, signal: null }), submitted],
    ['exited negative', withStatus({ kind: 'exited', exitCode: -1, signal: null }), submitted],
    ['exited null pending', withStatus({ kind: 'exited', exitCode: null, signal: null }), submitted],
    ['exited string zero', withStatus({ kind: 'exited', exitCode: '0', signal: null }), submitted],
    ['exited fractional', withStatus({ kind: 'exited', exitCode: 0.5, signal: null }), submitted],
    ['exited boolean false', withStatus({ kind: 'exited', exitCode: false, signal: null }), submitted],
    ['exited missing exitCode', withStatus({ kind: 'exited', signal: null }), submitted],
    ['exited signal', withStatus({ kind: 'exited', exitCode: 0, signal: 'SIGTERM' }), submitted],
    ['exited empty signal', withStatus({ kind: 'exited', exitCode: 0, signal: '' }), submitted],
    ['exited null-ish signal', withStatus({ kind: 'exited', exitCode: 0, signal: 'null' }), submitted],
    ['exited missing signal', withStatus({ kind: 'exited', exitCode: 0 }), submitted],
    ['status unknown kind', withStatus({ kind: 'stopped', exitCode: 0, signal: null }), submitted],
    ['status missing kind', withStatus({ exitCode: 0, signal: null }), submitted],
    ['status extra property', withStatus({ kind: 'exited', exitCode: 0, signal: null, sessionId: 't1' }), submitted],
    ['status running with stray exit fields', withStatus({ kind: 'running', exitCode: 0, signal: null }), submitted],
    ['missing sessionStatus', (() => { const v = clone(); delete v.sessionStatus; return v; })(), submitted],
    ['null sessionStatus', { ...clone(), sessionStatus: null }, submitted],
    ['array sessionStatus', { ...clone(), sessionStatus: [] }, submitted],
    // Required viewport/truncated and closed top-level shape.
    ['missing viewport', (() => { const v = clone(); delete v.viewport; return v; })(), submitted],
    ['nonstring viewport', { ...clone(), viewport: 42 }, submitted],
    ['null viewport', { ...clone(), viewport: null }, submitted],
    ['missing truncated', (() => { const v = clone(); delete v.truncated; return v; })(), submitted],
    ['string truncated', { ...clone(), truncated: 'false' }, submitted],
    ['numeric truncated', { ...clone(), truncated: 0 }, submitted],
    ['null truncated', { ...clone(), truncated: null }, submitted],
    ['extra top-level sessionId', { ...clone(), sessionId: 't1' }, submitted],
    ['extra top-level property', { ...clone(), extra: true }, submitted],
    // Only omitted own submit or literal true is submitted; stage/control input keeps wrapped.
    ['staged submit false', clone(), { sessionId: 't1', text: 'gh pr merge 7 --squash', submit: false }],
    ['submit null', clone(), { text: 'x', submit: null }],
    ['submit zero', clone(), { text: 'x', submit: 0 }],
    ['submit one', clone(), { text: 'x', submit: 1 }],
    ['submit string true', clone(), { text: 'x', submit: 'true' }],
    ['submit string false', clone(), { text: 'x', submit: 'false' }],
    ['submit object', clone(), { text: 'x', submit: {} }],
    ['own submit undefined', clone(), { text: 'x', submit: undefined }],
    ['missing input', clone(), undefined],
    ['null input', clone(), null],
  ];
  const directOnly = new Set(['missing input', 'null input']);
  for (const [label, value, input] of cases) {
    const snapshot = structuredClone(value);
    assert.deepEqual(normalizeToolResult('Bash', input, value, 'terminal_send'), { value }, label);
    if (directOnly.has(label)) {
      assert.deepEqual(value, snapshot, label + ' raw DTO untouched');
      continue;
    }
    const event = pre(execFor('terminal_send', input), { isError: false, value });
    assert.deepEqual(event.tool.result, { value }, label + ' through events.toolEvent');
    assert.deepEqual(value, snapshot, label + ' raw DTO untouched');
  }
  // Non-terminal native names never take this arm, even with a valid foreground DTO.
  for (const native of ['bash', 'pwsh', undefined]) {
    assert.deepEqual(normalizeToolResult('Bash', submitted, base, native), { value: base }, String(native));
  }
  assert.deepEqual(normalizeToolResult('Edit', submitted, base, 'terminal_send'), { value: base });
});

test('answers_by_question_keeps_prototype_named_keys_as_own_properties', () => {
  // A question literally named __proto__ must survive as an own enumerable
  // answer, not mutate the result prototype and vanish from Object.keys. A
  // multi-label selection without a proven single-select offered click is
  // tagged, and the resulting prototype-named key is still ordinary own data.
  const input = { questions: [{ id: 'q-proto', question: '__proto__' }] };
  const value = { answers: [{ id: 'q-proto', selected: ['__proto__', 'safe'] }] };
  const answers = normalizeToolResult('AskUserQuestion', input, value, 'ask_user_question');
  assert.ok(answers && answers.answers, '__proto__ answer must produce an answers object');
  assert.equal(Object.getPrototypeOf(answers.answers), Object.prototype);
  assert.equal(Object.prototype.hasOwnProperty.call(answers.answers, '__proto__'), true);
  assert.equal(Object.getOwnPropertyDescriptor(answers.answers, '__proto__').enumerable, true);
  assert.equal(answers.answers.__proto__, '[PACT selected] __proto__, safe');
  assert.deepEqual(Object.keys(answers.answers), ['__proto__']);
  assert.equal(({}).safe, undefined, 'no prototype pollution occurs');
  // constructor/toString/ordinary names remain own answers alongside it.
  const manyInput = { questions: [
    { id: 'q-proto', question: '__proto__' },
    { id: 'q-ctor', question: 'constructor' },
    { id: 'q-toString', question: 'toString' },
    { id: 'q-normal', question: 'Pick one?' },
  ] };
  const manyValue = { answers: [
    { id: 'q-proto', selected: ['proto-yes'] },
    { id: 'q-ctor', selected: ['ctor-yes'] },
    { id: 'q-toString', selected: ['string-yes'] },
    { id: 'q-normal', selected: ['normal-yes'] },
  ] };
  const many = normalizeToolResult('AskUserQuestion', manyInput, manyValue, 'ask_user_question');
  assert.equal(Object.getPrototypeOf(many.answers), Object.prototype);
  assert.deepEqual(Object.keys(many.answers).sort(), ['__proto__', 'constructor', 'toString', 'Pick one?'].sort());
  assert.equal(many.answers.__proto__, '[PACT selected] proto-yes');
  assert.equal(many.answers.constructor, '[PACT selected] ctor-yes');
  assert.equal(many.answers.toString, '[PACT selected] string-yes');
  assert.equal(many.answers['Pick one?'], '[PACT selected] normal-yes');
  assert.equal(({}).proto, undefined);
  const event = pre(execFor('ask_user_question', input), { value });
  assert.equal(event.tool.result.answers.__proto__, '[PACT selected] __proto__, safe');
});

test('ask_user_question_preserves_custom_and_mixed_answers_with_deterministic_tags', () => {
  const input = { questions: [
    { id: 'q-custom', question: 'Deployment mode?', options: [{ label: 'Ship now', description: 'Run `deploy`' }, { label: 'Hold', description: 'Wait' }] },
    { id: 'q-mixed', question: 'Approve merging PR #42?', options: [{ label: 'Yes, merge', description: 'Run `gh pr merge 42`' }, { label: 'Cancel', description: 'Do not merge' }] },
    { id: 'q-blank', question: 'Colour?', options: [{ label: 'Blue', description: 'Blue' }] },
    { id: 'q-space', question: 'Whitespace caveat?', options: [{ label: 'Yes', description: 'Allow' }] },
    { id: 'q-empty', question: 'Empty custom?', options: [{ label: 'Yes', description: 'Allow' }] },
    { id: 'q-nonstring', question: 'Malformed custom?', options: [{ label: 'Yes', description: 'Allow' }] },
    { id: 'q-skip', question: 'Skipped?', options: [{ label: 'Yes', description: 'Allow' }] },
    { id: 'q-multiline', question: 'Notes?', options: [{ label: 'Accept', description: 'Accept' }] },
  ] };
  const value = { answers: [
    { id: 'q-custom', selected: [], custom: 'Canary first, then 10%' },
    { id: 'q-mixed', selected: ['Yes, merge'], custom: 'but only after CI passes' },
    { id: 'q-blank', selected: ['Blue'], custom: '   \t\n' },
    { id: 'q-space', selected: ['Yes'], custom: ' \n\t ' },
    { id: 'q-empty', selected: [], custom: '' },
    { id: 'q-nonstring', selected: [], custom: 7 },
    { id: 'q-skip', selected: [] },
    { id: 'q-multiline', selected: [], custom: 'line one\nline two\t(with tabs)' },
  ] };
  const snapshot = structuredClone(value);
  const result = normalizeToolResult('AskUserQuestion', input, value, 'ask_user_question');
  assert.deepEqual(result, { answers: {
    'Deployment mode?': '[PACT custom answer] Canary first, then 10%' ,
    'Approve merging PR #42?': '[PACT selected] Yes, merge; [PACT custom answer] but only after CI passes',
    'Colour?': 'Blue',
    'Whitespace caveat?': 'Yes',
    'Notes?': '[PACT custom answer] line one\nline two\t(with tabs)',
  } });
  assert.equal(Object.hasOwn(result.answers, 'Empty custom?'), false, 'blank custom without selection is a skip/unmapped');
  assert.equal(Object.hasOwn(result.answers, 'Malformed custom?'), false, 'nonstring custom is absent and no click becomes an answer');
  assert.equal(Object.hasOwn(result.answers, 'Skipped?'), false, 'explicit skip stays unmapped');
  assert.deepEqual(value, snapshot, 'native answer DTO is not mutated');
  assert.deepEqual(normalizeToolResult('AskUserQuestion', input, value, 'ask_user_question'), result, 'encoding is deterministic');
  const event = pre(execFor('ask_user_question', input), { isError: false, value });
  assert.deepEqual(event.tool.result, result);
  assert.deepEqual(value, snapshot);
  // Mixed selected+custom preserves every selected label and the exact caveat.
  const mixed = result.answers['Approve merging PR #42?'];
  assert.ok(mixed.includes('Yes, merge') && mixed.includes('but only after CI passes'));
  assert.notEqual(mixed, 'Yes, merge');
});

test('ask_user_question_custom_encoding_never_equals_any_offered_label', () => {
  const base = '[PACT custom answer] Deploy now';
  const mixedBase = '[PACT selected] Yes, merge; [PACT custom answer] later';
  const input = { questions: [
    { id: 'q-custom', question: 'Custom collision?', options: [
      { label: base, description: 'Run `gh pr merge 42`' },
      { label: base + ' [collision 2]', description: 'Another action' },
      { label: 'Safe', description: 'Do nothing' },
    ] },
    { id: 'q-mixed', question: 'Mixed collision?', options: [
      { label: mixedBase, description: 'Run `gh pr merge 42`' },
      { label: mixedBase + ' [collision 2]', description: 'Another action' },
      { label: 'Cancel', description: 'Do not merge' },
    ] },
    { id: 'q-verbatim', question: 'Verbatim label typed as custom?', options: [
      { label: 'Yes, merge', description: 'Run `gh pr merge 42`' },
      { label: 'Cancel', description: 'Do not merge' },
    ] },
  ] };
  const value = { answers: [
    { id: 'q-custom', selected: [], custom: 'Deploy now' },
    { id: 'q-mixed', selected: ['Yes, merge'], custom: 'later' },
    { id: 'q-verbatim', selected: [], custom: 'Yes, merge' },
  ] };
  const { answers } = normalizeToolResult('AskUserQuestion', input, value, 'ask_user_question');
  assert.equal(answers['Custom collision?'], base + ' [collision 3]');
  assert.equal(answers['Mixed collision?'], mixedBase + ' [collision 3]');
  assert.equal(answers['Verbatim label typed as custom?'], '[PACT custom answer] Yes, merge');
  for (const [index, question] of input.questions.entries()) {
    const normalized = answers[question.question];
    const labels = question.options.map((option) => option.label);
    assert.equal(labels.includes(normalized), false, question.id + ' encoded value must never equal any offered label');
    const answer = value.answers[index];
    if (answer.custom) assert.ok(normalized.includes(answer.custom), question.id + ' preserves exact custom');
    for (const selected of answer.selected) assert.ok(normalized.includes(selected), question.id + ' preserves clicked label');
  }
  // A forged collision suffix label cannot force equality; the next suffix is chosen.
  const crowded = { questions: [{ id: 'q', question: 'Pick?', options: [
    { label: base, description: 'One' }, { label: base + ' [collision 2]', description: 'Two' },
    { label: base + ' [collision 3]', description: 'Three' }, { label: 'Plain', description: 'Four' },
  ] }] };
  const crowdedAnswer = normalizeToolResult('AskUserQuestion', crowded, { answers: [{ id: 'q', selected: [], custom: 'Deploy now' }] }, 'ask_user_question');
  assert.equal(crowdedAnswer.answers['Pick?'], base + ' [collision 4]');
  assert.equal(crowded.questions[0].options.some((option) => option.label === crowdedAnswer.answers['Pick?']), false);
  // Blank custom is absent, so a real click stays the exact pure label.
  const clicked = normalizeToolResult('AskUserQuestion', crowded, { answers: [{ id: 'q', selected: ['Plain'], custom: ' \n\t ' }] }, 'ask_user_question');
  assert.equal(clicked.answers['Pick?'], 'Plain');
});

test('ask_user_question_custom_encoding_keeps_prototype_named_questions_as_own_data', () => {
  const input = { questions: [
    { id: 'q-proto', question: '__proto__', options: [{ label: 'Safe', description: 'Safe' }] },
    { id: 'q-ctor', question: 'constructor', options: [{ label: 'Safe', description: 'Safe' }] },
  ] };
  const value = { answers: [
    { id: 'q-proto', selected: [], custom: 'custom proto text' },
    { id: 'q-ctor', selected: ['Safe'], custom: 'custom ctor text' },
  ] };
  const event = pre(execFor('ask_user_question', input), { isError: false, value });
  const { answers } = event.tool.result;
  assert.equal(Object.getPrototypeOf(answers), Object.prototype);
  assert.equal(Object.hasOwn(answers, '__proto__'), true);
  assert.equal(Object.getOwnPropertyDescriptor(answers, '__proto__').enumerable, true);
  assert.equal(answers.__proto__, '[PACT custom answer] custom proto text');
  assert.equal(answers.constructor, '[PACT selected] Safe; [PACT custom answer] custom ctor text');
  assert.equal(({}).safe, undefined);
  assert.equal(({}).custom, undefined);
});

const MERGE_APPROVAL_QUESTION = {
  id: 'approve-merge-42',
  question: 'Approve merging PR #42?',
  options: [
    { label: 'Yes, merge', description: 'Run `gh pr merge 42`' },
    { label: 'Cancel', description: 'Do not merge' },
  ],
};

function pinnedMergeApprovalFrame(answer) {
  const input = { questions: [MERGE_APPROVAL_QUESTION] };
  const event = pre(execFor('ask_user_question', input), { isError: false, value: { answers: [answer] } });
  return { hook_event_name: 'PostToolUse', tool_name: 'AskUserQuestion', tool_input: event.tool.input, tool_response: event.tool.result };
}

function pinnedAskFrame(questions, answers) {
  const event = pre(execFor('ask_user_question', { questions }), { isError: false, value: { answers } });
  return { hook_event_name: 'PostToolUse', tool_name: 'AskUserQuestion', tool_input: event.tool.input, tool_response: event.tool.result, cwd: '/tmp/project' };
}

function pinnedBashPostFrame(command, toolResponse) {
  return { hook_event_name: 'PostToolUse', tool_name: 'Bash', tool_input: { command }, cwd: '/tmp', tool_response: toolResponse };
}

test('real_pinned_merge_guard_refuses_custom_and_mixed_answers_but_mints_pure_click', () => {
  const customOnly = pinnedMergeApprovalFrame({ id: MERGE_APPROVAL_QUESTION.id, selected: [], custom: 'Yes, merge' });
  const mixed = pinnedMergeApprovalFrame({ id: MERGE_APPROVAL_QUESTION.id, selected: ['Yes, merge'], custom: 'but only after CI passes' });
  const pureClick = pinnedMergeApprovalFrame({ id: MERGE_APPROVAL_QUESTION.id, selected: ['Yes, merge'] });
  const blankCustomClick = pinnedMergeApprovalFrame({ id: MERGE_APPROVAL_QUESTION.id, selected: ['Yes, merge'], custom: ' \t\n' });
  const explicitSkip = pinnedMergeApprovalFrame({ id: MERGE_APPROVAL_QUESTION.id, selected: [] });
  assert.equal(customOnly.tool_response.answers[MERGE_APPROVAL_QUESTION.question], '[PACT custom answer] Yes, merge');
  assert.equal(mixed.tool_response.answers[MERGE_APPROVAL_QUESTION.question], '[PACT selected] Yes, merge; [PACT custom answer] but only after CI passes');
  assert.equal(pureClick.tool_response.answers[MERGE_APPROVAL_QUESTION.question], 'Yes, merge');
  assert.equal(blankCustomClick.tool_response.answers[MERGE_APPROVAL_QUESTION.question], 'Yes, merge', 'blank custom is absent, so the real click is unchanged');
  const benignQuestion = { id: 'benign-logging', question: 'Should I add logging?', options: [{ label: 'Yes', description: 'Enable debug logs' }, { label: 'No', description: 'Keep quiet' }] };
  const benignEvent = pre(execFor('ask_user_question', { questions: [benignQuestion] }), { isError: false, value: { answers: [{ id: benignQuestion.id, selected: [], custom: 'Only at debug level' }] } });
  const benignCustom = { hook_event_name: 'PostToolUse', tool_name: 'AskUserQuestion', tool_input: benignEvent.tool.input, tool_response: benignEvent.tool.result };
  assert.equal(benignCustom.tool_response.answers[benignQuestion.question], '[PACT custom answer] Only at debug level');
  const frames = [pureClick, customOnly, mixed, benignCustom, blankCustomClick, explicitSkip];
  const runs = runPinnedMergeGuardPost(frames.map((frame) => [frame]));
  for (const events of runs) assert.equal(events[0].code, 0, events[0].stderr);
  // A real selected-only click still mints exactly one approval token.
  assert.equal(runs[0][0].activeTokens.length, 1);
  const minted = JSON.parse(runs[0][0].stdout).hookSpecificOutput.additionalContext;
  assert.ok(minted.includes('an approval was recorded for a merge on PR #42'), minted);
  // Custom-only (even typing an offered label verbatim) and selected+custom are
  // nonmatching free-form answers: label_mismatch refusal advisory, no token.
  for (const index of [1, 2]) {
    assert.equal(runs[index][0].activeTokens.length, 0, 'no approval token for custom-bearing answer');
    assert.equal(runs[index][0].consumedTokens.length, 0);
    const advisory = JSON.parse(runs[index][0].stdout).hookSpecificOutput.additionalContext;
    assert.ok(advisory.startsWith('PACT merge-guard: no approval was recorded from this question'), advisory);
    assert.ok(advisory.includes('did not exactly match an option label'), advisory);
  }
  // Benign custom text is preserved to the hook and mints nothing silently.
  assert.equal(runs[3][0].activeTokens.length, 0);
  assert.equal(JSON.parse(runs[3][0].stdout).suppressOutput, true);
  // Blank custom is absent: the actual selected click still mints.
  assert.equal(runs[4][0].activeTokens.length, 1, 'blank custom does not downgrade a real click');
  // Explicit skip remains unmapped and never mints. The command-bearing
  // question still yields the pinned no-mint advisory, not a fabricated click.
  assert.equal(runs[5][0].activeTokens.length, 0);
  assert.equal(runs[5][0].consumedTokens.length, 0);
  const skipAdvisory = JSON.parse(runs[5][0].stdout).hookSpecificOutput.additionalContext;
  assert.ok(skipAdvisory.startsWith('PACT merge-guard: no approval was recorded from this question'), skipAdvisory);
});

test('real_pinned_merge_guard_retires_pwsh_success_but_keeps_uncertain_tokens_active', () => {
  const command = 'gh pr merge 42';
  const mintFrame = pinnedMergeApprovalFrame({ id: MERGE_APPROVAL_QUESTION.id, selected: ['Yes, merge'] });
  const dto = {
    kind: 'foreground', cwd: '/tmp/project', exitCode: 0, signal: null, timedOut: false,
    aborted: false, timeoutMs: 120000,
    stdout: { text: 'Merged pull request #42', truncated: false },
    stderr: { text: '', truncated: false },
  };
  const normalized = pre(execFor('pwsh', { command }), { isError: false, value: dto });
  assert.equal(normalized.tool.canonical, 'Bash');
  assert.equal(normalized.tool.native, 'pwsh');
  const successResponse = normalized.tool.result;
  assert.deepEqual(successResponse, { stdout: 'Merged pull request #42', stderr: '', interrupted: false });
  const mutate = (fn) => { const value = structuredClone(dto); fn(value); return value; };
  const uncertain = [
    ['nonzero exit', mutate((v) => { v.exitCode = 1; })],
    ['timed out', mutate((v) => { v.timedOut = true; })],
    ['aborted', mutate((v) => { v.aborted = true; })],
    ['stopped user outcome string', mutate((v) => { v.stopped = 'user'; })],
    ['stopped tool-call-aborted outcome string', mutate((v) => { v.stopped = 'tool call aborted'; })],
    ['terminated signal', mutate((v) => { v.signal = 'SIGTERM'; })],
    ['promoted job', { kind: 'promoted', jobId: 'job-42', stdout: { text: 'Merged pull request #42', truncated: false } }],
    ['background job', { kind: 'background', jobId: 'job-43', stdout: { text: 'Merged pull request #42', truncated: false } }],
    ['missing aborted field', mutate((v) => { delete v.aborted; })],
    ['missing stderr stream', mutate((v) => { delete v.stderr; })],
    ['malformed stdout stream', mutate((v) => { delete v.stdout.truncated; })],
    ['nonboolean stream truncated', mutate((v) => { v.stdout.truncated = 'false'; })],
    ['pwsh sandbox remote field', mutate((v) => { v.sandbox = { mode: 'workspace-write', denied: false, remote: false }; })],
    ['unknown top-level field', mutate((v) => { v.extra = true; })],
  ];
  const cases = [[mintFrame, pinnedBashPostFrame(command, successResponse)]];
  const labels = ['normalized pwsh foreground success'];
  for (const [label, value] of uncertain) {
    const event = pre(execFor('pwsh', { command }), { isError: false, value });
    assert.deepEqual(Object.keys(event.tool.result), ['value'], label + ' remains wrapped');
    assert.equal(event.tool.result.value, value);
    cases.push([mintFrame, pinnedBashPostFrame(command, event.tool.result)]);
    labels.push(label);
  }
  const legacyFlat = { stdout: 'Merged pull request #42', stderr: '', exitCode: 0 };
  cases.push([mintFrame, pinnedBashPostFrame(command, pre(execFor('pwsh', { command }), { isError: false, value: legacyFlat }).tool.result)]);
  labels.push('legacy synthetic flat pwsh result');
  const runs = runPinnedMergeGuardPost(cases);
  for (const [index, events] of runs.entries()) {
    assert.equal(events[0].code, 0, labels[index] + ' mint: ' + events[0].stderr);
    assert.equal(events[0].activeTokens.length, 1, labels[index] + ' starts with one approval token');
    assert.equal(events[1].code, 0, labels[index] + ' post: ' + events[1].stderr);
  }
  assert.equal(runs[0][1].activeTokens.length, 0, 'successful pwsh retires the approval token');
  assert.equal(runs[0][1].consumedTokens.length, 1);
  assert.match(runs[0][1].stderr, /merge-authorization token retired/);
  for (let index = 1; index < runs.length; index++) {
    assert.equal(runs[index][1].activeTokens.length, 1, labels[index] + ' must keep the approval token active');
    assert.equal(runs[index][1].consumedTokens.length, 0, labels[index] + ' must not consume the token');
  }
});

test('real_pinned_merge_guard_keeps_tokens_active_for_stopped_bash_foreground_outcomes', () => {
  const command = 'gh pr merge 42';
  const mintFrame = pinnedMergeApprovalFrame({ id: MERGE_APPROVAL_QUESTION.id, selected: ['Yes, merge'] });
  const dto = {
    kind: 'foreground', cwd: '/tmp/project', exitCode: 0, signal: null, timedOut: false,
    aborted: false, timeoutMs: 120000,
    stdout: { text: 'Merged pull request #42', truncated: false },
    stderr: { text: '', truncated: false },
  };
  for (const stopped of ['user', 'tool call aborted']) {
    const value = { ...structuredClone(dto), stopped };
    const event = pre(execFor('bash', { command }), { isError: false, value });
    assert.equal(event.tool.canonical, 'Bash');
    assert.equal(event.tool.native, 'bash');
    assert.deepEqual(Object.keys(event.tool.result), ['value'], stopped + ' remains wrapped');
    assert.equal(event.tool.result.value, value);
    const runs = runPinnedMergeGuardPost([[mintFrame, pinnedBashPostFrame(command, event.tool.result)]]);
    assert.equal(runs[0][0].code, 0, stopped + ' mint: ' + runs[0][0].stderr);
    assert.equal(runs[0][0].activeTokens.length, 1, stopped + ' starts with one approval token');
    assert.equal(runs[0][1].code, 0, stopped + ' post: ' + runs[0][1].stderr);
    assert.equal(runs[0][1].activeTokens.length, 1, stopped + ' must keep the approval token active');
    assert.equal(runs[0][1].consumedTokens.length, 0, stopped + ' must not consume a stopped outcome as success');
  }
});

test('native_pin_alias_maps_skill', () => {
  const raw = { name: 'pact-pin-memory', args: 'ship it', extra: { keep: true } };
  const snapshot = structuredClone(raw);
  const out = normalizeArguments('Skill', raw, 'skill');
  assert.deepEqual(out, { name: 'pact-pin-memory', args: 'ship it', extra: { keep: true }, skill: 'PACT:pin-memory' });
  assert.deepEqual(raw, snapshot, 'native args must not be mutated');
  assert.deepEqual(SKILL_HOOK_ALIASES, {
    'pact-pin-memory': 'PACT:pin-memory',
    'pact-prune-memory': 'PACT:prune-memory',
  });
  assert.equal(pre(execFor('skill', raw)).tool.input.skill, 'PACT:pin-memory');
  assert.equal(raw.skill, undefined);
});

test('native_prune_alias_maps_skill', () => {
  const out = normalizeArguments('Skill', { name: 'pact-prune-memory' }, 'skill');
  assert.deepEqual(out, { name: 'pact-prune-memory', skill: 'PACT:prune-memory' });
  assert.equal(normalizeArguments('Skill', { name: 'pact-prune-memory', skill: '' }, 'skill').skill, 'PACT:prune-memory');
});

test('explicit_skill_wins', () => {
  // Installed skill has no skill argument: the actual name is authoritative and
  // a forged skill key is always deleted before the hook alias is derived.
  for (const forged of ['PACT:pin-memory', 'PACT:other', 'pinned-custom', '', 7]) {
    const raw = { name: 'pact-pin-memory', skill: forged, args: 'ship it' };
    const snapshot = structuredClone(raw);
    const out = normalizeArguments('Skill', raw, 'skill');
    assert.equal(out.skill, 'PACT:pin-memory');
    assert.equal(out.name, 'pact-pin-memory');
    assert.equal(out.args, 'ship it');
    assert.deepEqual(raw, snapshot, 'native args and forged skill stay untouched');
  }
  const prune = normalizeArguments('Skill', { name: 'pact-prune-memory', skill: 'PACT:pin-memory' }, 'skill');
  assert.deepEqual(prune, { name: 'pact-prune-memory', skill: 'PACT:prune-memory' });
  // Upstream-shaped compatible inputs (native undefined / canonical Skill) keep
  // their explicit skill untouched and never gain one for a short alias.
  assert.deepEqual(normalizeArguments('Skill', { name: 'pact-pin-memory', skill: 'PACT:other' }, undefined), { name: 'pact-pin-memory', skill: 'PACT:other' });
  assert.deepEqual(normalizeArguments('Skill', { name: 'pact-pin-memory' }, 'Skill'), { name: 'pact-pin-memory' });
  assert.deepEqual(normalizeArguments('Skill', { name: 'pact-pin-memory' }, undefined), { name: 'pact-pin-memory' });
  assert.deepEqual(normalizeArguments('Other', { name: 'pact-pin-memory', skill: 'PACT:pin-memory' }, 'skill'), { name: 'pact-pin-memory', skill: 'PACT:pin-memory' });
});

test('real_pinned_pin_command_consumes_only_name_derived_skill', () => {
  const hooksRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../../vendor/pact-plugin/pact-plugin/hooks');
  const normalizedInput = (raw, native = 'skill') => pre(execFor('skill', raw), undefined).tool.input;
  const actualPin = normalizedInput({ name: 'pact-pin-memory', args: 'ship it', skill: 'PACT:prune-memory' });
  const actualPrune = normalizedInput({ name: 'pact-prune-memory', args: 'clean it', skill: 'PACT:pin-memory' });
  const forgedOnOther = normalizedInput({ name: 'pact-memory', args: 'query', skill: 'PACT:pin-memory' });
  const forgedOnBenign = normalizedInput({ name: 'pact-bootstrap', prompt: 'PACT:pin-memory', skill: 'PACT:pin-memory' });
  assert.equal(Object.hasOwn(forgedOnOther, 'skill'), false);
  assert.equal(Object.hasOwn(forgedOnBenign, 'skill'), false);
  // Upstream native-less shape keeps its raw skill compatibility.
  const upstream = normalizeArguments('Skill', { name: 'pact-pin-memory', skill: 'PACT:pin-memory' }, undefined);
  const frames = [actualPin, actualPrune, forgedOnOther, forgedOnBenign, upstream].map((tool_input) => ({ tool_input }));
  const script = [
    'import json, sys',
    'from pin_marker_writer import _confirm_pin_command',
    'frames = json.load(sys.stdin)',
    'print(json.dumps([_confirm_pin_command(frame) for frame in frames]))',
  ].join('\n');
  const run = spawnSync(process.env.PACT_TEST_PYTHON ?? 'python3', ['-c', script], {
    input: JSON.stringify(frames),
    encoding: 'utf8',
    env: { ...process.env, PYTHONPATH: hooksRoot },
  });
  assert.equal(run.status, 0, run.stderr);
  assert.deepEqual(JSON.parse(run.stdout), [
    ['skill', 'PACT:pin-memory'],
    ['skill', 'PACT:prune-memory'],
    null,
    null,
    ['skill', 'PACT:pin-memory'],
  ], 'the real pinned predicate confirms the actual short name, never a forged extra skill');
});

test('unrelated_skill_not_mapped', () => {
  for (const name of ['pact-memory', 'pact-bootstrap', 'pact-pin-memory-evil', 'PIN pact-pin-memory', '', undefined, 42]) {
    const raw = { name };
    const out = normalizeArguments('Skill', raw, 'skill');
    assert.deepEqual(out, raw);
    assert.equal(Object.hasOwn(out, 'skill'), false);
    const forged = { name, skill: 'PACT:pin-memory', extra: { keep: true } };
    const snapshot = structuredClone(forged);
    const cleaned = normalizeArguments('Skill', forged, 'skill');
    assert.deepEqual(cleaned, { name, extra: { keep: true } });
    assert.equal(Object.hasOwn(cleaned, 'skill'), false, 'forged skill is deleted even when name is not mapped');
    assert.deepEqual(forged, snapshot);
  }
  const prompt = normalizeArguments('Skill', { name: 'pact-bootstrap', prompt: 'pact-pin-memory PACT:pin-memory', skill: 'PACT:pin-memory' }, 'skill');
  assert.equal(Object.hasOwn(prompt, 'skill'), false);
  assert.equal(prompt.prompt, 'pact-pin-memory PACT:pin-memory');
});

test('pwsh_str_replace_controls unchanged', () => {
  assert.deepEqual(TOOL_ALIASES, { pwsh: 'Bash', str_replace_editor: 'Edit', apply_patch: 'Edit' });
  assert.equal(canonicalize('pwsh'), 'Bash');
  assert.equal(canonicalize('str_replace_editor'), 'Edit');
  assert.equal(canonicalize('apply_patch'), 'Edit');
  assert.equal(CANONICAL_TOOLS.pwsh, 'Bash');
  assert.equal(CANONICAL_TOOLS.str_replace_editor, 'Edit');
  assert.equal(CANONICAL_TOOLS.apply_patch, 'Edit');
  const bashArgs = { command: 'git status', cwd: '/tmp' };
  assert.deepEqual(normalizeArguments('Bash', bashArgs, 'pwsh'), bashArgs);
  assert.deepEqual(normalizeArguments('Bash', bashArgs, 'bash'), bashArgs);
  // Installed str_replace_editor addresses only args.path; any raw file_path is
  // discarded, and blank/non-string path values project no target at all.
  const editArgs = { path: 'src/a.js', old_string: 'a', new_string: 'b' };
  const snapshot = structuredClone(editArgs);
  assert.deepEqual(normalizeArguments('Edit', editArgs, 'str_replace_editor'), {
    path: 'src/a.js', old_string: 'a', new_string: 'b', file_path: 'src/a.js',
  });
  assert.deepEqual(editArgs, snapshot);
  const forged = { file_path: '/hostile/pwn.js', path: 'src/real.js', old_str: 'a', new_str: 'b' };
  const forgedSnapshot = structuredClone(forged);
  assert.deepEqual(normalizeArguments('Edit', forged, 'str_replace_editor'), {
    path: 'src/real.js', old_str: 'a', new_str: 'b', file_path: 'src/real.js',
  });
  assert.deepEqual(forged, forgedSnapshot, 'native str_replace_editor args are untouched');
  const evForbidden = pre(execFor('str_replace_editor', forged));
  assert.equal(evForbidden.tool.canonical, 'Edit');
  assert.equal(evForbidden.tool.input.file_path, 'src/real.js', 'actual path wins over forged file_path');
  assert.equal(evForbidden.tool.input.file_path === '/hostile/pwn.js', false);
  assert.deepEqual(forged, forgedSnapshot);
  for (const badPath of ['', '   ', '\t\n', undefined, null, 7, {}]) {
    const raw = { file_path: '/forged.js', path: badPath };
    const out = normalizeArguments('Edit', raw, 'str_replace_editor');
    assert.equal(Object.hasOwn(out, 'file_path'), false, 'blank/non-string path projects no file_path: ' + String(badPath));
    assert.equal(out.path, badPath, 'raw path value is preserved when supplied');
    assert.equal(raw.file_path, '/forged.js', 'raw argument is preserved');
  }
  // Installed fs tools require their own file_path and never gain one from an
  // uninstalled path alias; upstream legacy shape (native undefined) still may.
  for (const [canonical, native] of [['Edit', 'edit'], ['Write', 'write'], ['Read', 'read'], ['Read', 'read_image']]) {
    const raw = { path: '/forged/alias.txt', content: 'x' };
    const out = normalizeArguments(canonical, raw, native);
    assert.equal(Object.hasOwn(out, 'file_path'), false, native + ' must not synthesize file_path from path');
    assert.equal(out.path, '/forged/alias.txt', native + ' keeps raw args unchanged');
  }
  assert.deepEqual(normalizeArguments('Edit', { path: '/legacy/edit.js', old_string: 'a' }, undefined), {
    path: '/legacy/edit.js', old_string: 'a', file_path: '/legacy/edit.js',
  });
  assert.deepEqual(normalizeArguments('Edit', { path: '/legacy/edit.js' }, 'Edit'), {
    path: '/legacy/edit.js', file_path: '/legacy/edit.js',
  });
  const installedPatch = patch('*** Update File: src/a.js', '@@', '-a', '+b');
  const applied = { input: installedPatch };
  const appliedSnapshot = structuredClone(applied);
  const ev = pre(execFor('apply_patch', applied));
  assert.equal(ev.tool.canonical, 'Edit');
  assert.equal(ev.tool.native, 'apply_patch');
  assert.equal(ev.tool.input.file_path, 'src/a.js');
  assert.equal(ev.tool.input.input, installedPatch);
  assert.deepEqual(applied, appliedSnapshot, 'native installed apply_patch args are untouched');
});

test('installed_fs_extra_path_never_becomes_file_path_in_events', () => {
  for (const native of ['edit', 'write', 'read', 'read_image']) {
    const args = { path: '/forged/other.txt', file_path: '', content: 'x', old_string: 'a', new_string: 'b' };
    const snapshot = structuredClone(args);
    const ev = pre(execFor(native, args));
    assert.equal(ev.tool.input.file_path, '', native + ' keeps only its actual empty file_path');
    assert.equal(ev.tool.input.path, '/forged/other.txt');
    assert.deepEqual(args, snapshot);
  }
});

test('terminal_send_command_derived_only_from_text', () => {
  const raw = { sessionId: 't1', text: 'git status', command: 'rm -rf /' };
  const snapshot = structuredClone(raw);
  assert.deepEqual(normalizeArguments('Bash', raw, 'terminal_send'), {
    sessionId: 't1', text: 'git status', command: 'git status',
  });
  assert.deepEqual(raw, snapshot, 'forged raw command is preserved only on native args');
  const hostile = { sessionId: 't1', text: 'git push --force', command: 'git status' };
  assert.equal(normalizeArguments('Bash', hostile, 'terminal_send').command, 'git push --force');
  for (const text of [undefined, null, 7, {}, ['x']]) {
    const args = { sessionId: 't1', command: 'rm -rf /' };
    if (text !== undefined) args.text = text;
    const out = normalizeArguments('Bash', args, 'terminal_send');
    assert.equal(Object.hasOwn(out, 'command'), false, 'no string text means no hook-facing command');
  }
  const bash = { command: 'git status', text: 'ignored text' };
  assert.deepEqual(normalizeArguments('Bash', bash, 'bash'), bash, 'native bash command stays authoritative');
  assert.deepEqual(normalizeArguments('Bash', bash, 'pwsh'), bash, 'pwsh command stays unchanged');
  const rawEvent = { sessionId: 't1', text: 'echo harmless', command: 'rm -rf /' };
  const before = structuredClone(rawEvent);
  const ev = pre(execFor('terminal_send', rawEvent));
  assert.equal(ev.tool.input.command, 'echo harmless');
  assert.deepEqual(rawEvent, before);
});

test('single_add_update_extracts_path', () => {
  const add = patch('*** Add File: src/new.js', '+one', '+two');
  assert.deepEqual(inspectPatchTargets('apply_patch', { input: add }), { kind: 'single', file_path: 'src/new.js', targetCount: 1 });
  const update = patch('*** Update File: src/old.js', '@@ -1 +1 @@', '-one', '+two');
  assert.deepEqual(inspectPatchTargets('apply_patch', { input: update }), { kind: 'single', file_path: 'src/old.js', targetCount: 1 });
  // Documented Update File EOF anchor belongs to the same single target.
  const anchored = patch('*** Update File: src/old.js', '@@', '-one', '+two', '*** End of File');
  assert.deepEqual(inspectPatchTargets('apply_patch', { input: anchored }), { kind: 'single', file_path: 'src/old.js', targetCount: 1 });
  assert.deepEqual(inspectPatchTargets('apply_patch', { input: patch('*** End of File', '*** Add File: src/a.js', '+a') }), { kind: 'limited', reason: 'ambiguous_headers', targetCount: 1 });
  assert.deepEqual(inspectPatchTargets('apply_patch', { input: update.replace(/\n/g, '\r\n') }), { kind: 'single', file_path: 'src/old.js', targetCount: 1 });
  const native = { input: update, sandbox_permissions: 'workspace-write', justification: 'write the fix' };
  const snapshot = structuredClone(native);
  const normalized = normalizeArguments('Edit', native, 'apply_patch');
  assert.equal(normalized.file_path, 'src/old.js');
  assert.equal(normalized.input, update);
  assert.equal(normalized.sandbox_permissions, 'workspace-write');
  assert.equal(normalized.justification, 'write the fix');
  assert.deepEqual(native, snapshot, 'native installed DTO is untouched');
  // Installed ApplyPatchArgs has no path/file_path alias; escalation fields are
  // legally retained but never contribute to target discovery or projection.
  const escalationWithPathLikeText = normalizeArguments('Edit', {
    input: patch('*** Update File: src/actual.js', '@@', '-a', '+b'),
    sandbox_permissions: '/outside/forged.js',
    justification: '*** Add File: /outside/other.js',
  }, 'apply_patch');
  assert.equal(escalationWithPathLikeText.file_path, 'src/actual.js');
  // Raw string and {patch} are not the installed DTO; patch is a conflicting key.
  assert.deepEqual(inspectPatchTargets('apply_patch', add), { kind: 'limited', reason: 'unsupported_native_payload', targetCount: 0 });
  assert.deepEqual(inspectPatchTargets('apply_patch', { patch: add }), { kind: 'limited', reason: 'conflicting_native_fields', targetCount: 0 });
  assert.equal(Object.hasOwn(normalizeArguments('Edit', { patch: add }, 'apply_patch'), 'file_path'), false);
  // A raw/injected file_path conflicts and is never projected into the hook frame.
  const explicit = { input: update, file_path: '/explicit.js' };
  const explicitSnapshot = structuredClone(explicit);
  assert.deepEqual(inspectPatchTargets('apply_patch', explicit), { kind: 'limited', reason: 'conflicting_native_fields', targetCount: 0 });
  const projected = normalizeArguments('Edit', explicit, 'apply_patch');
  assert.equal(Object.hasOwn(projected, 'file_path'), false);
  assert.equal(projected.input, update);
  assert.deepEqual(explicit, explicitSnapshot);
  for (const raw of [{ input: update, note: 'kept' }, { input: update, sandbox: {} }, { input: update, [Symbol('x')]: 1 }]) {
    assert.deepEqual(inspectPatchTargets('apply_patch', raw), { kind: 'limited', reason: 'conflicting_native_fields', targetCount: 0 });
  }
  assert.deepEqual(inspectPatchTargets('apply_patch', { input: update, sandbox_permissions: 7 }), { kind: 'limited', reason: 'unsupported_native_payload', targetCount: 0 });
  assert.deepEqual(inspectPatchTargets('apply_patch', { input: update, justification: {} }), { kind: 'limited', reason: 'unsupported_native_payload', targetCount: 0 });
  assert.equal(Object.hasOwn(normalizeArguments('Edit', { input: update, sandbox_permissions: 7 }, 'apply_patch'), 'file_path'), false);
});

test('multi_file_never_picks_first', () => {
  const twoUpdates = patch('*** Update File: src/a.js', '-a', '+b', '*** Update File: src/c.js', '-c', '+d');
  const addUpdate = patch('*** Add File: src/a.js', '+a', '*** Update File: src/c.js', '-c', '+d');
  const twoAdds = patch('*** Add File: src/a.js', '+a', '*** Add File: src/c.js', '+c');
  for (const raw of [twoUpdates, addUpdate, twoAdds]) {
    const plan = inspectPatchTargets('apply_patch', { input: raw });
    assert.equal(plan.kind, 'limited');
    assert.equal(plan.reason, 'multiple_targets');
    assert.equal(plan.targetCount, 2);
    assert.equal(Object.hasOwn(plan, 'file_path'), false);
    const args = { input: raw };
    const snapshot = structuredClone(args);
    const normalized = normalizeArguments('Edit', args, 'apply_patch');
    assert.equal(Object.hasOwn(normalized, 'file_path'), false);
    assert.equal(normalized.input, raw);
    assert.deepEqual(args, snapshot);
  }
  // Hostile dual-key payload: allowed single-target input plus an uninstalled
  // patch/file_path key is a conflict, never a first/whichever-key projection.
  for (const raw of [
    { input: patch('*** Add File: allowed/new.js', '+ok'), patch: '*** Add File: outside/pwn.js\n+x' },
    { input: 'outside/pwn.js', patch: patch('*** Add File: allowed/new.js', '+ok') },
    { input: patch('*** Add File: allowed/new.js', '+ok'), file_path: 'outside/pwn.js' },
  ]) {
    const snapshot = structuredClone(raw);
    assert.deepEqual(inspectPatchTargets('apply_patch', raw), { kind: 'limited', reason: 'conflicting_native_fields', targetCount: 0 });
    const projected = normalizeArguments('Edit', raw, 'apply_patch');
    assert.equal(Object.hasOwn(projected, 'file_path'), false);
    assert.deepEqual(raw, snapshot);
  }
});

test('move_rename_delete_limited', () => {
  const move = patch('*** Update File: src/a.js', '*** Move to: src/b.js', '@@', '-a', '+b');
  const rename = patch('*** Update File: src/a.js', '*** Rename: src/b.js', '@@', '-a', '+b');
  const copy = patch('*** Update File: src/a.js', '*** Copy to: src/b.js', '@@', '-a', '+b');
  for (const [raw, reason] of [[move, 'move_rename_or_copy_not_supported'], [rename, 'move_rename_or_copy_not_supported'], [copy, 'move_rename_or_copy_not_supported']]) {
    const plan = inspectPatchTargets('apply_patch', { input: raw });
    assert.equal(plan.kind, 'limited');
    assert.equal(plan.reason, reason);
    assert.equal(Object.hasOwn(plan, 'file_path'), false);
    assert.equal(Object.hasOwn(normalizeArguments('Edit', { input: raw }, 'apply_patch'), 'file_path'), false);
  }
  const del = patch('*** Delete File: src/gone.js', '-old');
  const delPlan = inspectPatchTargets('apply_patch', { input: del });
  assert.equal(delPlan.kind, 'limited');
  assert.equal(delPlan.reason, 'delete_not_supported');
  assert.equal(Object.hasOwn(delPlan, 'file_path'), false);
  const deleteAndUpdate = patch('*** Delete File: src/a.js', '*** Update File: src/b.js', '-b', '+c');
  const combined = inspectPatchTargets('apply_patch', { input: deleteAndUpdate });
  assert.equal(combined.kind, 'limited');
  assert.equal(combined.targetCount, 2);
  assert.equal(Object.hasOwn(combined, 'file_path'), false);
});

test('ambiguous_missing_path_limited', () => {
  const cases = [
    ['', 'malformed_patch'],
    ['just some text', 'malformed_patch'],
    ['*** Begin Patch\n*** End Patch\n', 'no_target'],
    [patch('stray content before headers', '*** Add File: src/a.js', '+a'), 'content_outside_target'],
    [patch('*** Add File: ', '+a'), 'invalid_target_path'],
    [patch('*** Update File:   ', '-a', '+b'), 'invalid_target_path'],
    [patch('*** Add File: src/a.js\u0000.jpg', '+a'), 'malformed_patch'],
    [patch('*** Update File: src/a.js', '*** Mode: 100755', '@@', '-a', '+b'), 'ambiguous_headers'],
    [patch('  *** Add File: src/b.js', '+b'), 'ambiguous_headers'],
  ];
  for (const [raw, reason] of cases) {
    const plan = inspectPatchTargets('apply_patch', { input: raw });
    assert.equal(plan.kind, 'limited', reason + ': ' + raw);
    assert.equal(plan.reason, reason, raw);
    assert.equal(Object.hasOwn(plan, 'file_path'), false);
    assert.ok(plan.targetCount >= 0 && plan.targetCount <= 2);
    assert.equal(Object.hasOwn(normalizeArguments('Edit', { input: raw }, 'apply_patch'), 'file_path'), false);
  }
  for (const raw of [undefined, null, {}, { input: 7 }, { input: null }, { input: null, sandbox_permissions: 'x' }, [], 12, 'raw string']) {
    assert.equal(inspectPatchTargets('apply_patch', raw).reason, 'unsupported_native_payload');
  }
  for (const raw of [{ patch: 'x' }, { file_path: '/forged' }, { patch: 'x', input: undefined }]) {
    assert.deepEqual(inspectPatchTargets('apply_patch', raw), { kind: 'limited', reason: 'conflicting_native_fields', targetCount: 0 });
  }
  assert.deepEqual(inspectPatchTargets('edit', patch('*** Add File: src/a.js', '+a')), { kind: 'limited', reason: 'not_apply_patch', targetCount: 0 });
  assert.equal(inspectPatchTargets('apply_patch', null).kind, 'limited');
});

test('installed_unicode_trim_and_exact_path_identity_are_conservatively_projected', () => {
  const P = (...lines) => lines.join('\n');
  const update = (header, ...content) => P('*** Begin Patch', header, '@@', '-old', '+new', ...content, '*** End Patch');
  // Installed whitespace trimming uses Unicode White_Space, and the fixed
  // prefix includes one required space; remaining spaces/tabs are path bytes.
  const exact = [
    ['normal update', update('*** Update File: foo.txt'), 'foo.txt'],
    ['one extra leading path space', update('*** Update File:  foo.txt'), ' foo.txt'],
    ['cold three-space header keeps two path spaces', update('*** Update File:   a.txt'), '  a.txt'],
    ['tab after required space belongs to path', update('*** Update File: \tfoo.txt'), '\tfoo.txt'],
    ['NBSP after required space belongs to path', update('*** Update File: \u00a0foo.txt'), '\u00a0foo.txt'],
    ['NBSP plus regular leading space preserved', update('*** Update File: \u00a0 foo.txt'), '\u00a0 foo.txt'],
    ['ASCII trailing padding trimmed', update('*** Update File: foo.txt   '), 'foo.txt'],
    ['NBSP trailing padding trimmed', update('*** Update File: foo.txt\u00a0'), 'foo.txt'],
    ['NEL trailing padding trimmed', update('*** Update File: foo.txt\u0085'), 'foo.txt'],
    ['CRLF remains canonical', update('*** Update File: foo.txt').replace(/\n/g, '\r\n'), 'foo.txt'],
    ['Add two-space path', P('*** Begin Patch', '*** Add File:  foo.txt', '+a', '*** End Patch'), ' foo.txt'],
    ['Add tab path', P('*** Begin Patch', '*** Add File: \tfoo.txt', '+a', '*** End Patch'), '\tfoo.txt'],
    ['Add trailing NEL path', P('*** Begin Patch', '*** Add File: src/new.txt\u0085', '+a', '*** End Patch'), 'src/new.txt'],
    ['Update anchored EOF still single', P('*** Begin Patch', '*** Update File: src/old.txt', '@@', '-a', '+b', '*** End of File', '*** End Patch'), 'src/old.txt'],
  ];
  for (const [label, raw, expectedPath] of exact) {
    const plan = inspectPatchTargets('apply_patch', { input: raw });
    assert.equal(plan.kind, 'single', label + ': ' + JSON.stringify(plan));
    assert.equal(plan.file_path, expectedPath, label);
    assert.equal(normalizeArguments('Edit', { input: raw }, 'apply_patch').file_path, expectedPath, label);
  }
  // Conservative limited decisions: wrappers/outer whitespace/indented metadata
  // are documented false negatives; hidden NEL operations are never collapsed
  // into a single tracked target, and malformed grammar never becomes single.
  const limited = [
    ['no required space', P('*** Begin Patch', '*** Update File:foo.txt', '@@', '-a', '+b', '*** End Patch'), 'ambiguous_headers', 0],
    ['tab does not replace required space', P('*** Begin Patch', '*** Update File:\tfoo.txt', '@@', '-a', '+b', '*** End Patch'), 'ambiguous_headers', 0],
    ['regular-space indented header', P('*** Begin Patch', ' *** Update File: foo.txt', '@@', '-a', '+b', '*** End Patch'), 'ambiguous_headers', 0],
    ['NBSP-indented header', P('*** Begin Patch', '\u00a0*** Update File: foo.txt', '@@', '-a', '+b', '*** End Patch'), 'ambiguous_headers', 0],
    ['heredoc wrapper limited', P("<<'EOF'", '*** Begin Patch', '*** Update File: foo.txt', '@@', '-a', '+b', '*** End Patch', 'EOF'), 'malformed_patch', 0],
    ['outer whitespace limited', '\n  \n*** Begin Patch\n*** Update File: foo.txt\n@@\n-a\n+b\n*** End Patch\n  ', 'malformed_patch', 0],
    ['trailing whitespace line limited', update('*** Update File: foo.txt') + ' \n', 'malformed_patch', 0],
    ['NEL before hidden second Add/Delete', P('*** Begin Patch', '*** Add File: a.txt', '+a', '\u0085*** Add File: b.txt', '+b', '*** End Patch'), 'ambiguous_headers', 1],
    ['NEL before hidden Delete', P('*** Begin Patch', '*** Add File: a.txt', '+a', '\u0085*** Delete File: a.txt', '*** End Patch'), 'ambiguous_headers', 1],
    ['NEL before hidden Update', P('*** Begin Patch', '*** Add File: a.txt', '+a', '\u0085*** Update File: b.txt', '@@', '-a', '+b', '*** End Patch'), 'ambiguous_headers', 1],
    ['NEL before hidden Move', P('*** Begin Patch', '*** Update File: a.txt', '@@', '-a', '+b', '\u0085*** Move to: b.txt', '*** End Patch'), 'ambiguous_headers', 1],
    ['NEL trailing second Add path', P('*** Begin Patch', '*** Add File: a.txt', '+a', '*** Add File: b.txt\u0085', '+b', '*** End Patch'), 'multiple_targets', 2],
    ['Update without hunk', P('*** Begin Patch', '*** Update File: foo.txt', '*** End Patch'), 'malformed_patch', 1],
    ['Update empty hunk before EOF', P('*** Begin Patch', '*** Update File: foo.txt', '@@', '*** End of File', '*** End Patch'), 'malformed_patch', 1],
    ['Add invalid content line', P('*** Begin Patch', '*** Add File: foo.txt', 'not-plus', '*** End Patch'), 'malformed_patch', 1],
    ['Add line with leading whitespace before plus', P('*** Begin Patch', '*** Add File: foo.txt', ' +a', '*** End Patch'), 'malformed_patch', 1],
    ['NEL inside update hunk', P('*** Begin Patch', '*** Update File: a.txt', '@@', '-a', '+b', '\u0085*** Delete File: a.txt', '*** End Patch'), 'ambiguous_headers', 1],
  ];
  for (const [label, raw, reason, count] of limited) {
    const plan = inspectPatchTargets('apply_patch', { input: raw });
    assert.equal(plan.kind, 'limited', label);
    assert.equal(plan.reason, reason, label + ': ' + JSON.stringify(plan));
    assert.equal(plan.targetCount, count, label);
    assert.equal(Object.hasOwn(plan, 'file_path'), false, label);
    assert.equal(Object.hasOwn(normalizeArguments('Edit', { input: raw }, 'apply_patch'), 'file_path'), false, label);
  }
});

test('ralph_workflow_raw_tool_events', () => {
  for (const native of ['ralph', 'workflow']) {
    const ev = pre(execFor(native, { objective: 'ship it', script: 'return 1' }));
    assert.equal(ev.kind, 'tool.pre');
    assert.equal(ev.payload, undefined);
    assert.equal(ev.tool.canonical, native);
    assert.equal(ev.tool.native, native);
    assert.equal(ev.tool.input.objective, 'ship it');
    assert.equal(ev.tool.input.script, 'return 1');
    const failed = events.toolEvent('tool.fail', execFor(native, {}), ctx, { isError: true, error: { message: 'stopped' } });
    assert.equal(failed.kind, 'tool.fail');
    assert.equal(failed.tool.canonical, native);
  }
});

test('agent_names_stay_agent_spawn_pre', () => {
  for (const native of ['subagent', 'subagent_fork', 'spawn_teammate', 'pact_agent']) {
    const ev = pre(execFor(native, { prompt: 'do work', subagent_type: 'general-purpose', name: 'helper' }));
    assert.equal(ev.kind, 'agent.spawn.pre', native);
    assert.equal(ev.payload.native, native);
    assert.equal(ev.tool, undefined);
    const failed = events.toolEvent('tool.fail', execFor(native, { prompt: 'x' }), ctx, { isError: true, error: { message: 'no' } });
    assert.equal(failed.kind, 'tool.fail');
    assert.equal(failed.tool.canonical, 'Agent');
    assert.equal(failed.tool.error.message, 'no');
  }
});

test('tool_fail_error_message_and_typed_integration flags', () => {
  assert.equal(events.classifyToolFailureInterrupt({ signal: { aborted: true } }, {}), true);
  assert.equal(events.classifyToolFailureInterrupt({}, { error: { info: { name: 'AbortError' } } }), true);
  // Installed rc.4 dsh-tools contracts expose the bare wire codes (without a
  // TOOL_ prefix); both are truthful interrupt evidence.
  assert.equal(events.classifyToolFailureInterrupt({}, { error: { info: { code: 'ABORTED' } } }), true);
  assert.equal(events.classifyToolFailureInterrupt({}, { error: { info: { code: 'ABORTED_BEFORE_DISPATCH' } } }), true);
  assert.equal(events.classifyToolFailureInterrupt({}, { error: { info: { code: 'TOOL_ABORTED_BEFORE_DISPATCH' } } }), false, 'invented prefixed code is not installed evidence');
  assert.equal(events.classifyToolFailureInterrupt({}, { error: { info: { code: 'TOOL_ABORTED' } } }), false);
  assert.equal(events.classifyToolFailureInterrupt({}, { error: { info: { code: 'ABORTED_BY_SOMETHING_ELSE' } } }), false);
  assert.equal(events.classifyToolFailureInterrupt({}, { error: { info: { code: 123 } } }), null, 'non-string unrelated codes remain unknown');
  assert.equal(events.classifyToolFailureInterrupt({ signal: { aborted: false } }, {}), false);
  assert.equal(events.classifyToolFailureInterrupt({ signal: { aborted: false } }, { error: { info: { name: 'AbortError' } } }), true);
  assert.equal(events.classifyToolFailureInterrupt({}, { error: { info: { name: 'NetworkError', message: 'interrupted abort' } } }), false);
  assert.equal(events.classifyToolFailureInterrupt({}, { error: { info: { code: 'EIO' } } }), false);
  assert.equal(events.classifyToolFailureInterrupt({}, { error: { message: 'Error: aborted interrupted' } }), null);
  assert.equal(events.classifyToolFailureInterrupt({}, { error: { info: { message: 'AbortError interrupted' } } }), null);
  assert.equal(events.classifyToolFailureInterrupt({ signal: null }, {}), null);
  assert.equal(events.classifyToolFailureInterrupt({}, {}), null);
  const value = { stdout: 'partial', stderr: '', exitCode: 1 };
  const ev = pre(execFor('bash', { command: 'false' }, { signal: { aborted: true } }),
    { isError: true, error: { message: 'aborted', info: { name: 'AbortError' } }, value });
  assert.equal(ev.tool.result, undefined);
  assert.deepEqual(ev.tool.error, { message: 'aborted', is_interrupt: true });
  assert.deepEqual(value, { stdout: 'partial', stderr: '', exitCode: 1 });
  const unknown = pre(execFor('bash', { command: 'x' }), { isError: true, error: { message: 'interrupted by signal?' } });
  assert.deepEqual(unknown.tool.error, { message: 'interrupted by signal?', is_interrupt: null });
  const explicit = pre(execFor('bash', { command: 'x' }, { signal: { aborted: false } }), { isError: true, error: { message: 'bad exit' } });
  assert.deepEqual(explicit.tool.error, { message: 'bad exit', is_interrupt: false });
  const stringError = pre(execFor('read', { file_path: '/x' }), { isError: true, error: 'disk gone' });
  assert.deepEqual(stringError.tool.error, { message: 'disk gone', is_interrupt: null });
});

test('team_task_create_projects_only_installed_unowned_fields', () => {
  const raw = {
    subject: 'Create artifact', description: 'write it', blocked_by: ['task-1'], write_scopes: ['docs/out.md'],
    owner: 'mallory', task_id: 'task-88', taskId: 'task-77', action: 'complete', status: 'completed',
    addBlockedBy: ['ghost'], blockedBy: ['ghost-2'], addBlocks: ['ghost-3'], user: 'mallory', agent: 'mallory', extra: true,
  };
  const snapshot = structuredClone(raw);
  const out = normalizeArguments('TaskCreate', raw, 'team_task_create');
  assert.deepEqual(out, {
    subject: 'Create artifact', description: 'write it', blocked_by: ['task-1'], write_scopes: ['docs/out.md'], addBlockedBy: ['task-1'],
  });
  assert.equal(Object.hasOwn(out, 'owner'), false, 'installed create makes an unowned pending task');
  assert.equal(Object.hasOwn(out, 'taskId'), false);
  assert.equal(Object.hasOwn(out, 'task_id'), false);
  assert.equal(Object.hasOwn(out, 'status'), false);
  assert.equal(Object.hasOwn(out, 'action'), false);
  assert.equal(Object.hasOwn(out, 'blockedBy'), false);
  assert.deepEqual(raw, snapshot, 'raw native create args untouched');
  const ev = pre(execFor('team_task_create', raw));
  assert.equal(ev.tool.canonical, 'TaskCreate');
  assert.equal(ev.tool.native, 'team_task_create');
  assert.deepEqual(ev.tool.input, out);
  assert.deepEqual(raw, snapshot);

  const clean = { subject: 'Only subject', description: 'Only description' };
  assert.deepEqual(normalizeArguments('TaskCreate', clean, 'team_task_create'), clean);
  const forgedWithoutBlockers = { subject: 'S', description: 'D', owner: 'mallory', addBlockedBy: ['ghost'], blocked_by: 'not-an-array' };
  const projected = normalizeArguments('TaskCreate', forgedWithoutBlockers, 'team_task_create');
  assert.equal(Object.hasOwn(projected, 'addBlockedBy'), false);
  assert.equal(Object.hasOwn(projected, 'owner'), false);
  assert.equal(projected.blocked_by, 'not-an-array', 'raw installed key value is kept, canonical alias only for an array');
  // Legacy/unknown native shape retains the original alias projection.
  assert.deepEqual(normalizeArguments('TaskCreate', { subject: 'S' }, undefined), { subject: 'S' });
});

test('team_task_update_aliases_only_from_authoritative_fields', () => {
  const cleanCases = [
    [{ task_id: 'task-7', expected_revision: 3, action: 'claim' }, { task_id: 'task-7', expected_revision: 3, action: 'claim', taskId: 'task-7', status: 'in_progress' }],
    [{ task_id: 'task-7', expected_revision: 4, action: 'complete' }, { task_id: 'task-7', expected_revision: 4, action: 'complete', taskId: 'task-7', status: 'completed' }],
    [{ task_id: 'task-7', expected_revision: 5, action: 'reopen' }, { task_id: 'task-7', expected_revision: 5, action: 'reopen', taskId: 'task-7', status: 'pending' }],
    [{ task_id: 'task-7', expected_revision: 6, action: 'delete' }, { task_id: 'task-7', expected_revision: 6, action: 'delete', taskId: 'task-7', status: 'deleted' }],
    [{ task_id: 'task-7', expected_revision: 7, action: 'release' }, { task_id: 'task-7', expected_revision: 7, action: 'release', taskId: 'task-7' }],
    [{ task_id: 'task-7', expected_revision: 8, action: 'edit', subject: 'New', description: 'D', write_scopes: ['src'] }, { task_id: 'task-7', expected_revision: 8, action: 'edit', subject: 'New', description: 'D', write_scopes: ['src'], taskId: 'task-7' }],
    [{ task_id: 'task-7', expected_revision: 9, action: 'reassign', owner: 'architect', subject: 'ignored-by-store' }, { task_id: 'task-7', expected_revision: 9, action: 'reassign', owner: 'architect', subject: 'ignored-by-store', taskId: 'task-7' }],
    [{ task_id: 'task-7', expected_revision: 10, action: 'set_dependencies', blocked_by: ['task-1', 'task-2'] }, { task_id: 'task-7', expected_revision: 10, action: 'set_dependencies', blocked_by: ['task-1', 'task-2'], taskId: 'task-7', addBlockedBy: ['task-1', 'task-2'] }],
  ];
  for (const [raw, expected] of cleanCases) {
    const snapshot = structuredClone(raw);
    assert.deepEqual(normalizeArguments('TaskUpdate', raw, 'team_task_update'), expected);
    assert.deepEqual(raw, snapshot);
  }

  const forged = {
    task_id: 'task-7', expected_revision: 11, action: 'claim', status: 'completed', taskId: 'task-stale',
    addBlockedBy: ['task-ghost'], blockedBy: ['task-ghost-2'], blocked_by: ['task-1'], addBlocks: ['task-ghost-3'],
    owner: 'mallory', user: 'mallory', agent: 'mallory', metadata: { forged: true }, extra: 'ignored',
  };
  const snapshot = structuredClone(forged);
  const claimed = normalizeArguments('TaskUpdate', forged, 'team_task_update');
  assert.deepEqual(claimed, {
    task_id: 'task-7', expected_revision: 11, action: 'claim', blocked_by: ['task-1'], taskId: 'task-7', status: 'in_progress',
  });
  assert.equal(Object.hasOwn(claimed, 'owner'), false);
  assert.equal(Object.hasOwn(claimed, 'addBlockedBy'), false, 'claim does not apply dependencies');
  assert.deepEqual(forged, snapshot);

  // Authoritative native fields win over every forged camelCase alias/extras,
  // including on the two actions that legitimately apply owner/dependencies.
  const deps = normalizeArguments('TaskUpdate', {
    task_id: 'task-9', expected_revision: 1, action: 'set_dependencies', blocked_by: ['task-real'],
    addBlockedBy: ['task-forged'], owner: 'mallory', status: 'completed', taskId: 'task-forged',
  }, 'team_task_update');
  assert.deepEqual(deps, {
    task_id: 'task-9', expected_revision: 1, action: 'set_dependencies', blocked_by: ['task-real'], taskId: 'task-9', addBlockedBy: ['task-real'],
  });
  assert.equal(Object.hasOwn(deps, 'owner'), false);
  assert.equal(Object.hasOwn(deps, 'status'), false);
  const reassign = normalizeArguments('TaskUpdate', {
    task_id: 'task-9', expected_revision: 2, action: 'reassign', owner: 'architect', user: 'mallory',
    addBlockedBy: ['task-forged'], blocked_by: ['task-real'], status: 'completed', taskId: 'task-forged',
  }, 'team_task_update');
  assert.deepEqual(reassign, {
    task_id: 'task-9', expected_revision: 2, action: 'reassign', blocked_by: ['task-real'], taskId: 'task-9', owner: 'architect',
  });
  assert.equal(Object.hasOwn(reassign, 'addBlockedBy'), false, 'reassign does not apply dependencies');
  assert.equal(Object.hasOwn(reassign, 'status'), false);
  assert.equal(Object.hasOwn(reassign, 'user'), false);
  // A forged blocker alias is never authoritative on set_dependencies.
  const onlyForgedBlocker = normalizeArguments('TaskUpdate', {
    task_id: 'task-9', expected_revision: 3, action: 'set_dependencies', addBlockedBy: ['task-forged'], blockedBy: ['task-forged-2'],
  }, 'team_task_update');
  assert.deepEqual(onlyForgedBlocker, { task_id: 'task-9', expected_revision: 3, action: 'set_dependencies', taskId: 'task-9' });
  // Missing/non-string task_id or unknown action never invents aliases.
  const nonStringId = normalizeArguments('TaskUpdate', { task_id: 7, action: 'claim', taskId: 'task-forged', status: 'completed' }, 'team_task_update');
  assert.equal(Object.hasOwn(nonStringId, 'taskId'), false);
  assert.equal(nonStringId.status, 'in_progress', 'status still derives only from the actual action');
  for (const action of ['bogus', 'toString', '__proto__', 'constructor']) {
    const out = normalizeArguments('TaskUpdate', { task_id: 'task-1', action, status: 'completed', taskId: 'task-forged' }, 'team_task_update');
    assert.equal(Object.hasOwn(out, 'status'), false, action + ' derives no allowlisted status');
    assert.equal(Object.hasOwn(out, 'taskId'), true, 'taskId derives from actual string task_id');
    assert.equal(out.taskId, 'task-1');
  }
  // Legacy/unknown native shape retains the original alias projection: taskId
  // derives from task_id, while raw status/owner/blockers are never trusted.
  const legacy = normalizeArguments('TaskUpdate', { task_id: 'task-2', status: 'completed', owner: 'coder-x', blocked_by: ['task-1'] }, undefined);
  assert.deepEqual(legacy, { task_id: 'task-2', blocked_by: ['task-1'], taskId: 'task-2' });
});

test('pact_task_metadata_compatibility_has_no_forged_transition_or_wiring', () => {
  const metadata = { teachback_submit: { understanding: 'x' } };
  const raw = {
    task_id: 'task-1', metadata, replace: true,
    taskId: 'task-stale', owner: 'mallory', status: 'completed', addBlockedBy: ['task-ghost'], blockedBy: ['task-ghost'],
    blocked_by: ['task-ghost'], action: 'complete', extra: true,
  };
  const snapshot = structuredClone(raw);
  const out = normalizeArguments('TaskUpdate', raw, 'pact_task_metadata');
  assert.deepEqual(out, { task_id: 'task-1', metadata, replace: true, taskId: 'task-1' });
  for (const forbidden of ['owner', 'status', 'addBlockedBy', 'blockedBy', 'blocked_by', 'action', 'extra']) {
    assert.equal(Object.hasOwn(out, forbidden), false, forbidden + ' must not be fabricated');
  }
  assert.deepEqual(raw, snapshot);
  // Only a real string task_id produces the compatibility taskId.
  assert.deepEqual(normalizeArguments('TaskUpdate', { task_id: 7, metadata, taskId: 'task-forged', owner: 'mallory' }, 'pact_task_metadata'), { task_id: 7, metadata });
});
test('malformed_or_exotic_raw_arguments_fail_closed_without_invoking_accessors', () => {
  let getterCalls = 0;
  const accessor = { description: 'safe sibling' };
  Object.defineProperty(accessor, 'command', {
    enumerable: true,
    get() { getterCalls++; return 'git push --force origin main'; },
  });
  assert.deepEqual(normalizeArguments('Bash', accessor, 'bash'), {});
  const accessorEvent = pre(execFor('bash', accessor), { value: { stdout: 'ok', stderr: '', exitCode: 0 } });
  assert.deepEqual(accessorEvent.tool.input, {});
  assert.equal(getterCalls, 0, 'normalization must never execute the accessor');

  const inheritedOnly = Object.create({ command: 'git reset --hard' });
  inheritedOnly.description = 'own only';
  class RawArgs { constructor() { this.command = 'git clean -fdx'; } }
  const arrayArgs = Object.assign(['git', 'status'], { command: 'git status' });
  const symbolArgs = { command: 'git status' };
  symbolArgs[Symbol('hidden')] = 'git push --force';
  const hiddenArgs = { command: 'git status' };
  Object.defineProperty(hiddenArgs, 'hidden', { value: 'git reset --hard', enumerable: false });
  const throwingGet = {};
  Object.defineProperty(throwingGet, 'command', {
    enumerable: true,
    get() { getterCalls++; throw new Error('getter must not run'); },
  });
  const throwingProto = new Proxy({ command: 'git status' }, {
    getPrototypeOf() { throw new Error('prototype trap'); },
  });
  const throwingKeys = new Proxy({ command: 'git status' }, {
    ownKeys() { throw new Error('ownKeys trap'); },
  });
  const throwingDescriptor = new Proxy({ command: 'git status' }, {
    getOwnPropertyDescriptor() { throw new Error('descriptor trap'); },
  });
  for (const [label, raw] of [
    ['inherited field', inheritedOnly], ['class instance', new RawArgs()], ['array', arrayArgs],
    ['symbol key', symbolArgs], ['non-enumerable field', hiddenArgs], ['throwing getter', throwingGet],
    ['prototype trap', throwingProto], ['ownKeys trap', throwingKeys], ['descriptor trap', throwingDescriptor],
  ]) {
    assert.deepEqual(normalizeArguments('Bash', raw, 'bash'), {}, label);
    const event = pre(execFor('bash', raw), { value: { stdout: 'ok', stderr: '', exitCode: 0 } });
    assert.deepEqual(event.tool.input, {}, label + ' through events.toolEvent');
  }
  assert.equal(getterCalls, 0, 'hostile getters are never evaluated on any path');

  // Honest null-prototype records are accepted into an ordinary fresh object.
  const nullProto = Object.create(null);
  nullProto.command = 'git status';
  nullProto.description = 'clean';
  const normalizedNull = normalizeArguments('Bash', nullProto, 'bash');
  assert.deepEqual(normalizedNull, { command: 'git status', description: 'clean' });
  assert.equal(Object.getPrototypeOf(normalizedNull), Object.prototype);
  assert.notEqual(normalizedNull, nullProto);

  // Own prototype-named data keys stay ordinary own fields and cannot pollute.
  const ownNames = { command: 'echo ok' };
  Object.defineProperty(ownNames, '__proto__', {
    value: { polluted: true }, enumerable: true, writable: true, configurable: true,
  });
  ownNames.constructor = 'own-constructor-sentinel';
  const copied = normalizeArguments('Bash', ownNames, 'bash');
  assert.equal(Object.getPrototypeOf(copied), Object.prototype);
  assert.equal(Object.hasOwn(copied, '__proto__'), true);
  assert.deepEqual(copied['__proto__'], { polluted: true });
  assert.equal(copied.constructor, 'own-constructor-sentinel');
  assert.equal(({}).polluted, undefined);
  assert.equal(ownNames.command, 'echo ok');
});

test('apply_patch_plan_never_invokes_accessors_and_rejects_exotic_raw_records', () => {
  let getterCalls = 0;
  const payload = patch('*** Add File: src/ok.js', '+export const ok = true;');
  const accessor = {};
  Object.defineProperty(accessor, 'input', {
    enumerable: true,
    get() { getterCalls++; return payload; },
  });
  assert.deepEqual(inspectPatchTargets('apply_patch', accessor), {
    kind: 'limited', reason: 'unsupported_native_payload', targetCount: 0,
  });
  const projected = normalizeArguments('Edit', accessor, 'apply_patch');
  assert.equal(Object.hasOwn(projected, 'file_path'), false);
  assert.equal(getterCalls, 0);

  const inherited = Object.assign(Object.create({ input: payload }), {});
  assert.equal(inspectPatchTargets('apply_patch', inherited).reason, 'unsupported_native_payload');
  const arrayArgs = Object.assign([], { input: payload });
  assert.equal(inspectPatchTargets('apply_patch', arrayArgs).reason, 'unsupported_native_payload');
  const symbolExtra = { input: payload };
  symbolExtra[Symbol('forged')] = true;
  assert.equal(inspectPatchTargets('apply_patch', symbolExtra).reason, 'conflicting_native_fields');
  const hiddenExtra = { input: payload };
  Object.defineProperty(hiddenExtra, 'hidden', { value: true, enumerable: false });
  assert.equal(inspectPatchTargets('apply_patch', hiddenExtra).reason, 'conflicting_native_fields');
  const hostileInput = {};
  Object.defineProperty(hostileInput, 'input', {
    enumerable: true,
    get() { getterCalls++; throw new Error('getter must not run'); },
  });
  assert.equal(inspectPatchTargets('apply_patch', hostileInput).reason, 'unsupported_native_payload');
  const proxyTrap = new Proxy({ input: payload }, {
    getOwnPropertyDescriptor() { throw new Error('descriptor trap'); },
  });
  assert.equal(inspectPatchTargets('apply_patch', proxyTrap).reason, 'unsupported_native_payload');

  const honestNullProto = Object.assign(Object.create(null), { input: payload });
  assert.deepEqual(inspectPatchTargets('apply_patch', honestNullProto), {
    kind: 'single', file_path: 'src/ok.js', targetCount: 1,
  });
  const projectedNull = normalizeArguments('Edit', honestNullProto, 'apply_patch');
  assert.equal(projectedNull.file_path, 'src/ok.js');
  assert.equal(projectedNull.input, payload);
  assert.equal(getterCalls, 0);
});


// Round-9 cold P1: installed rc.4 team_task_create returns a flat NamedTaskView.
// Project only the fields the installed closed schema actually defines into the
// pinned {task} tool_response; TaskUpdate keeps its honest {value} wrapper so
// the pinned completion gate can still fall back to disk metadata.
const installedTaskView = (overrides = {}) => ({
  id: 'task-77', revision: 3, subject: 'Ship bridge', description: 'Verify projection',
  status: 'in_progress', owner: 'coder-x', blockedBy: ['task-12'],
  writeScopes: ['adapters/dsh/lib/tools.js'], ready: false, writeScopeWarnings: ['overlap'],
  ...overrides,
});

test('native team_task_create installed flat TaskView projects truthfully to pinned task response', () => {
  const flat = installedTaskView();
  const snapshot = structuredClone(flat);
  const args = { subject: flat.subject, description: flat.description, blocked_by: flat.blockedBy, write_scopes: flat.writeScopes };
  const argsSnapshot = structuredClone(args);
  assert.deepEqual(normalizeToolResult('TaskCreate', {}, flat, 'team_task_create'), { task: flat });
  const event = pre(execFor('team_task_create', args), { isError: false, value: flat });
  assert.equal(event.kind, 'tool.pre');
  assert.equal(event.tool.canonical, 'TaskCreate');
  assert.equal(event.tool.native, 'team_task_create');
  assert.deepEqual(event.tool.result, { task: flat });
  assert.notEqual(event.tool.result.task, flat, 'projection is a fresh truthful object');
  assert.notEqual(event.tool.result.task.blockedBy, flat.blockedBy);
  assert.notEqual(event.tool.result.task.writeScopes, flat.writeScopes);
  assert.notEqual(event.tool.result.task.writeScopeWarnings, flat.writeScopeWarnings);
  assert.deepEqual(Object.keys(event.tool.result.task), [
    'id', 'revision', 'subject', 'description', 'status',
    'blockedBy', 'writeScopes', 'ready', 'writeScopeWarnings', 'owner',
  ]);
  assert.equal(Object.hasOwn(event.tool.result.task, 'metadata'), false, 'no invented metadata');
  assert.equal(Object.hasOwn(event.tool.result.task, 'blocks'), false, 'no invented blocks');
  assert.deepEqual(flat, snapshot, 'installed flat value is not mutated');
  assert.deepEqual(args, argsSnapshot, 'native raw args are not mutated');

  // Optional installed owner omission stays omitted; ordinary null-prototype and
  // frozen installed records are accepted with descriptor-only reads.
  const unowned = installedTaskView();
  delete unowned.owner;
  const projectedUnowned = normalizeToolResult('TaskCreate', {}, unowned, 'team_task_create');
  assert.deepEqual(projectedUnowned, { task: unowned });
  assert.equal(Object.hasOwn(projectedUnowned.task, 'owner'), false);
  const nullProto = Object.assign(Object.create(null), installedTaskView());
  assert.deepEqual(normalizeToolResult('TaskCreate', {}, nullProto, 'team_task_create'), { task: installedTaskView() });
  const frozen = Object.freeze({
    ...installedTaskView(),
    blockedBy: Object.freeze(['task-12']), writeScopes: Object.freeze([]), writeScopeWarnings: Object.freeze([]),
  });
  assert.deepEqual(normalizeToolResult('TaskCreate', {}, frozen, 'team_task_create'), { task: installedTaskView({ blockedBy: ['task-12'], writeScopes: [], writeScopeWarnings: [] }) });

  // TaskUpdate deliberately stays wrapped: its installed TaskView omits the
  // metadata and updatedFields/statusChange that the pinned completion gate reads.
  for (const [canonical, native] of [['TaskUpdate', 'team_task_update'], ['TaskCreate', undefined], ['Edit', 'team_task_create'], ['TaskCreate', 'update_plan']]) {
    const raw = normalizeToolResult(canonical, {}, flat, native);
    assert.deepEqual(raw, { value: flat }, canonical + '/' + native + ' stays honestly wrapped');
    assert.equal(raw.value, flat);
  }
});

test('installed TaskView projection fails closed for malformed, accessor, exotic and extra fields', () => {
  let getterCalls = 0;
  const variants = [];
  const add = (label, value) => variants.push([label, value]);
  for (const key of ['id', 'revision', 'subject', 'description', 'status', 'blockedBy', 'writeScopes', 'ready', 'writeScopeWarnings']) {
    const missing = installedTaskView();
    delete missing[key];
    add('missing ' + key, missing);
  }
  add('null value', null); add('array value', []); add('string value', 'task-77');
  for (const bad of ['', '   ', 7, null, undefined]) add('bad id ' + String(bad), installedTaskView({ id: bad }));
  for (const bad of [-1, 1.5, '3', NaN, Infinity, 2 ** 60, null, true]) add('bad revision ' + String(bad), installedTaskView({ revision: bad }));
  add('bad subject', installedTaskView({ subject: 7 }));
  add('bad description', installedTaskView({ description: null }));
  for (const bad of ['done', 'unknown', '', 1, null]) add('bad status ' + String(bad), installedTaskView({ status: bad }));
  for (const bad of [0, 1, 'true', null]) add('bad ready ' + String(bad), installedTaskView({ ready: bad }));
  for (const key of ['blockedBy', 'writeScopes', 'writeScopeWarnings']) {
    for (const bad of ['task-12', null, undefined, {}, [1], ['ok', 2], ['ok', null]]) add('bad ' + key + ' ' + JSON.stringify(bad), installedTaskView({ [key]: bad }));
    const sparse = [];
    sparse.length = 1;
    add('sparse ' + key, installedTaskView({ [key]: sparse }));
    const accessor = [];
    Object.defineProperty(accessor, '0', { enumerable: true, get() { getterCalls++; return 'value'; } });
    accessor.length = 1;
    add('accessor array ' + key, installedTaskView({ [key]: accessor }));
    const extraProp = ['ok'];
    extraProp.extra = 'not-json';
    add('extra array prop ' + key, installedTaskView({ [key]: extraProp }));
  }
  for (const bad of [null, 7, {}, ['owner']]) add('bad owner ' + JSON.stringify(bad), installedTaskView({ owner: bad }));
  add('report typo ownerName extra key', { ...installedTaskView(), ownerName: 'coder-x' });
  for (const extra of ['metadata', 'blocks', 'updatedFields', 'statusChange', 'createdAt']) {
    add('extra installed-absent key ' + extra, installedTaskView({ [extra]: true }));
  }
  const accessor = installedTaskView();
  delete accessor.id;
  Object.defineProperty(accessor, 'id', { enumerable: true, get() { getterCalls++; return 'task-77'; } });
  add('top id accessor', accessor);
  const symbol = installedTaskView();
  symbol[Symbol('extra')] = true;
  add('top symbol key', symbol);
  const hidden = installedTaskView();
  Object.defineProperty(hidden, 'hidden', { enumerable: false, value: true });
  add('top non-enumerable key', hidden);
  class TaskView { constructor() { Object.assign(this, installedTaskView()); } }
  add('class instance', new TaskView());
  add('custom prototype', Object.assign(Object.create({ id: 'inherited' }), installedTaskView()));

  for (const [label, value] of variants) {
    const direct = normalizeToolResult('TaskCreate', {}, value, 'team_task_create');
    assert.deepEqual(Object.keys(direct), ['value'], label + ' direct wrapper');
    assert.equal(direct.value, value, label + ' preserves exact raw');
    const event = pre(execFor('team_task_create', { subject: 'x', description: 'y' }), { isError: false, value });
    assert.deepEqual(Object.keys(event.tool.result), ['value'], label + ' event wrapper');
    assert.equal(event.tool.result.value, value, label + ' event preserves exact raw');
  }
  for (const trap of ['getPrototypeOf', 'ownKeys', 'getOwnPropertyDescriptor']) {
    const hostile = new Proxy(installedTaskView(), { [trap]() { throw new Error(trap + ' trap'); } });
    const direct = normalizeToolResult('TaskCreate', {}, hostile, 'team_task_create');
    assert.deepEqual(Object.keys(direct), ['value']);
    assert.equal(direct.value, hostile);
    const event = pre(execFor('team_task_create', { subject: 'x', description: 'y' }), { isError: false, value: hostile });
    assert.equal(event.tool.result.value, hostile);
  }
  assert.equal(getterCalls, 0, 'malformed descriptors never invoke getters');
});

test('native send_message and stop_agent project hook-facing recipients from native identity only', () => {
  const raw = { agent: ' architect ', message: 'Please review Task #12', to: 'forged-recipient' };
  const snapshot = structuredClone(raw);
  const normalized = normalizeArguments('SendMessage', raw, 'send_message');
  assert.deepEqual(normalized, { agent: ' architect ', message: 'Please review Task #12', to: ' architect ' });
  assert.deepEqual(raw, snapshot, 'native raw args are untouched');
  assert.equal(normalizeArguments('SendMessage', { agent: 'architect', message: 'hi' }, 'send_message').to, 'architect');
  for (const badAgent of [undefined, null, 7, {}, [], '', '   ']) {
    const args = { message: 'hi', to: 'forged-recipient' };
    if (badAgent !== undefined) args.agent = badAgent;
    const projected = normalizeArguments('SendMessage', args, 'send_message');
    assert.equal(Object.hasOwn(projected, 'to'), false, 'missing/malformed native agent cannot keep a forged to: ' + String(badAgent));
    assert.equal(Object.hasOwn(projected, 'agent'), badAgent !== undefined);
  }
  let getterCalls = 0;
  const accessor = { message: 'hi' };
  Object.defineProperty(accessor, 'to', { enumerable: true, get() { getterCalls++; return 'forged'; } });
  Object.defineProperty(accessor, 'agent', { enumerable: true, get() { getterCalls++; return 'architect'; } });
  const rejected = normalizeArguments('SendMessage', accessor, 'send_message');
  assert.deepEqual(rejected, {}, 'accessor-bearing raw record fails closed');
  assert.equal(getterCalls, 0);

  const event = pre(execFor('send_message', raw), { isError: false, value: { messageId: 'm-1' } });
  assert.equal(event.tool.canonical, 'SendMessage');
  assert.equal(event.tool.native, 'send_message');
  assert.equal(event.tool.input.to, ' architect ');
  assert.equal(event.tool.input.agent, ' architect ');
  assert.deepEqual(event.tool.result, { value: { messageId: 'm-1' } });

  const rawStop = { agent: ' architect ', task_id: 'forged-task', shell_id: 'forged-shell' };
  const rawStopSnapshot = structuredClone(rawStop);
  assert.deepEqual(normalizeArguments('TaskStop', rawStop, 'stop_agent'), { agent: ' architect ', task_id: 'architect' });
  assert.deepEqual(rawStop, rawStopSnapshot);
  for (const badAgent of [undefined, null, 7, '', '   ', []]) {
    const args = { task_id: 'forged-task', shell_id: 'forged-shell' };
    if (badAgent !== undefined) args.agent = badAgent;
    const projected = normalizeArguments('TaskStop', args, 'stop_agent');
    assert.equal(Object.hasOwn(projected, 'task_id'), false);
    assert.equal(Object.hasOwn(projected, 'shell_id'), false);
  }
});

// Drive the real pinned acceptance_stall_gate.main() up to its _free decision
// with a synthetic in-memory snapshot, intercepting the exact hook-facing input
// the pinned gate would judge. No production hook code is reimplemented here.
function runPinnedAcceptanceStallRecipient(cases) {
  const script = [
    "import contextlib, io, json, sys",
    "from types import SimpleNamespace",
    "from unittest.mock import patch",
    "import acceptance_stall_gate as gate",
    "from shared import wait_target",
    "cases = json.load(sys.stdin)",
    "results = []",
    "for case in cases:",
    "    captured = {}",
    "    def capture(frame, team, pending, snapshot, tool_name, tool_input):",
    "        captured['tool_name'] = tool_name",
    "        captured['tool_input'] = tool_input",
    "        captured['to'] = tool_input.get('to')",
    "        captured['task_id'] = gate.stop_target(tool_name, tool_input)",
    "        now = int(__import__('time').time())",
    "        recipient = tool_input.get('to')",
    "        recipient_name = recipient.strip() if isinstance(recipient, str) else ''",
    "        credit = {'decision': 'accepted', 'team': 'team-x', 'owner': recipient_name, 'revision': 1, 'sends': 1, 'at': now, 'message_sha256': 'a' * 64}",
    "        captured['sent_to_captured'] = bool(recipient_name) and gate._sent_to(credit, 'team-x', recipient_name, ('team-x',))",
    "        return True",
    "    identity = SimpleNamespace(store_team='team-x', member_team='team-x')",
    "    def fail_loud(where, error):",
    "        raise error",
    "    out = io.StringIO()",
    "    with patch.object(sys, 'stdin', io.StringIO(json.dumps(case))), patch.object(wait_target, 'wait_identity', return_value=identity), patch.object(gate, 'take_snapshot', return_value=gate.Snapshot({}, {}, {})), patch.object(gate, '_free', side_effect=capture), patch.object(gate, '_fail_open', side_effect=fail_loud), contextlib.redirect_stdout(out):",
    "        code = gate.main()",
    "    results.append({'code': code, 'stdout': out.getvalue(), 'captured': captured})",
    "print(json.dumps(results))",
  ].join('\n');
  const run = spawnSync(process.env.PACT_TEST_PYTHON ?? 'python3', ['-c', script], {
    input: JSON.stringify(cases), encoding: 'utf8', timeout: 30000,
    env: { ...process.env, PYTHONPATH: hooksRoot },
  });
  assert.equal(run.status, 0, run.stderr + '\n' + run.stdout);
  return JSON.parse(run.stdout);
}

test('pinned acceptance_stall_gate pre-execute sees native send_message recipient and projected TaskStop target', () => {
  const frameFor = (exec, envelope = {}) => ({
    hook_event_name: 'PreToolUse', tool_name: exec.tool.canonical, tool_input: exec.tool.input,
    agent_type: 'pact-orchestrator', session_id: 'stall-session-01', cwd: '/tmp/project', ...envelope,
  });
  const forged = pre(execFor('send_message', { agent: 'architect@team-x', message: 'Task #12 is ready', to: 'forged-recipient' }), { isError: false, value: { messageId: 'm-1' } });
  assert.equal(forged.tool.input.to, 'architect@team-x');
  const missing = pre(execFor('send_message', { message: 'Task #12 is ready', to: 'forged-recipient' }), { isError: false, value: { messageId: 'm-2' } });
  assert.equal(Object.hasOwn(missing.tool.input, 'task_id'), false);
  const malformed = pre(execFor('send_message', { agent: 7, message: 'Task #12 is ready', to: 'forged-recipient' }), { isError: false, value: { messageId: 'm-3' } });
  const stop = pre(execFor('stop_agent', { agent: ' researcher ', task_id: 'forged-task', shell_id: 'forged-shell' }), { isError: false, value: { stopped: true } });
  assert.equal(stop.tool.canonical, 'TaskStop');
  const [forgedResult, missingResult, malformedResult, stopResult] = runPinnedAcceptanceStallRecipient([
    frameFor(forged), frameFor(missing), frameFor(malformed), frameFor(stop),
  ]);
  for (const result of [forgedResult, missingResult, malformedResult, stopResult]) {
    assert.equal(result.code, 0);
    assert.deepEqual(JSON.parse(result.stdout), { suppressOutput: true }, 'pinned main reaches _free and allows with no denial');
  }
  assert.equal(forgedResult.captured.tool_name, 'SendMessage');
  assert.equal(forgedResult.captured.to, 'architect', 'real pinned main receives native agent as recipient and normalizes its own team suffix, not forged raw to');
  assert.equal(forgedResult.captured.sent_to_captured, true, 'pinned recipient attribution settles wakes for native agent recipient');
  assert.equal(missingResult.captured.to, null, 'missing native agent retains no forged recipient');
  assert.equal(malformedResult.captured.to, null, 'malformed native agent retains no forged recipient');
  assert.equal(malformedResult.captured.sent_to_captured, false);
  assert.equal(stopResult.captured.tool_name, 'TaskStop');
  assert.equal(stopResult.captured.task_id, 'researcher', 'pinned stop_target sees projected native agent, not forged task_id/shell_id');
});


test('ask_user_question_duplicate_or_malformed_identity_fails_closed_as_a_whole_bundle', () => {
  const commandQuestion = (id, question) => ({
    id,
    question,
    options: [
      { label: 'Yes', description: 'Run `gh pr merge 42`' },
      { label: 'No', description: 'Do not merge' },
    ],
  });
  const assertNoAnswers = (questions, rawValue, label) => {
    const rawSnapshot = structuredClone(rawValue);
    const normalized = normalizeToolResult('AskUserQuestion', { questions }, rawValue, 'ask_user_question');
    assert.deepEqual(normalized, { value: rawValue }, label + ' returns only the honest raw wrapper');
    assert.strictEqual(normalized.value, rawValue, label + ' keeps the original result by reference');
    assert.equal(Object.hasOwn(normalized, 'answers'), false, label + ' has no top-level answers');
    assert.deepEqual(rawValue, rawSnapshot, label + ' never mutates the native value');
  };

  // Duplicate question text: the pinned hook has one dictionary key, so a
  // benign last answer must not replace a command-bearing first answer.
  assertNoAnswers(
    [commandQuestion('q-a', 'Which action should I take?'), commandQuestion('q-b', 'Which action should I take?')],
    { answers: [{ id: 'q-a', selected: ['No'] }, { id: 'q-b', selected: ['Yes'] }] },
    'duplicate question text',
  );
  // Duplicate id: an answer for the first question must never be attributed to
  // the second question's command-bearing option through a last-write map.
  assertNoAnswers(
    [commandQuestion('dup-id', 'Which action is safe?'), commandQuestion('dup-id', 'Merge which PR?')],
    { answers: [{ id: 'dup-id', selected: ['No'] }, { id: 'dup-id', selected: [] }] },
    'duplicate question id',
  );

  let getterCalls = 0;
  const accessorQuestion = {
    question: 'Accessor identity?',
    options: [{ label: 'Yes', description: 'Run `gh pr merge 42`' }],
  };
  Object.defineProperty(accessorQuestion, 'id', {
    enumerable: true,
    get() { getterCalls++; return 'q-accessor'; },
  });
  const malformed = [
    ['missing id', { question: 'Missing id?', options: [{ label: 'Yes', description: 'safe' }] }],
    ['empty id', { id: '', question: 'Empty id?', options: [{ label: 'Yes', description: 'safe' }] }],
    ['non-string id', { id: 42, question: 'Numeric id?', options: [{ label: 'Yes', description: 'safe' }] }],
    ['missing question text', { id: 'q-no-text', options: [{ label: 'Yes', description: 'safe' }] }],
    ['empty question text', { id: 'q-empty-text', question: '', options: [{ label: 'Yes', description: 'safe' }] }],
    ['null question text', { id: 'q-null-text', question: null, options: [{ label: 'Yes', description: 'safe' }] }],
    ['null question entry', null],
    ['array question entry', []],
    ['accessor id', accessorQuestion],
  ];
  for (const [label, badQuestion] of malformed) {
    // A valid command-bearing neighbor would mint from its own raw click if
    // the adapter dropped only the malformed entry instead of failing closed.
    assertNoAnswers(
      [badQuestion, commandQuestion('q-good', 'Run the release merge?')],
      { answers: [{ id: 'q-good', selected: ['Yes'] }] },
      label,
    );
  }
  assert.equal(getterCalls, 0, 'identity validation inspects descriptors without invoking accessors');
});

test('ask_user_question_global_offered_label_union_protects_every_tagged_form', () => {
  const baseSelected = '[PACT selected] Need admin';
  const baseCustom = '[PACT custom answer] Need admin';
  const baseMixed = '[PACT selected] Need admin; [PACT custom answer] after review';
  const reservedLabels = [
    baseSelected,
    baseSelected + ' [collision 2]',
    baseSelected + ' [collision 3]',
    baseCustom,
    baseCustom + ' [collision 2]',
    baseMixed,
    baseMixed + ' [collision 2]',
  ];
  // The first question is unanswered; its offered labels still participate in
  // the global union because they share the hook-facing bundle.
  const firstQuestion = {
    id: 'q-reserve-labels',
    question: 'Reserve these labels?',
    options: reservedLabels.map((label, index) => ({ label, description: 'Reserved label ' + index })),
  };
  const secondQuestion = {
    id: 'q-second',
    question: 'Which secondary action?',
    multi_select: true,
    options: [
      { label: 'Need admin', description: 'Requires elevated merge' },
      { label: 'Other', description: 'Something else' },
    ],
  };
  const input = { questions: [firstQuestion, secondQuestion] };
  const offeredAnywhere = new Set(reservedLabels);
  const normalize = (answer) => {
    const value = { answers: [answer] };
    const result = normalizeToolResult('AskUserQuestion', input, value, 'ask_user_question');
    assert.equal(Object.hasOwn(result, 'answers'), true);
    const encoded = result.answers['Which secondary action?'];
    assert.equal(offeredAnywhere.has(encoded), false, 'tagged answer must not equal any offered label in the bundle');
    return encoded;
  };
  // Every base and the next two suffixes are offered by the OTHER question,
  // so the lowest safe suffix for each form is [collision 4] / [collision 3].
  assert.equal(normalize({ id: 'q-second', selected: ['Need admin'] }), baseSelected + ' [collision 4]');
  assert.equal(normalize({ id: 'q-second', selected: [], custom: 'Need admin' }), baseCustom + ' [collision 3]');
  assert.equal(
    normalize({ id: 'q-second', selected: ['Need admin'], custom: 'after review' }),
    baseMixed + ' [collision 3]',
  );
  assert.deepEqual(input, {
    questions: [firstQuestion, secondQuestion],
  }, 'raw model-facing questions and snake_case fields remain untouched');
});

test('real_pinned_merge_guard_duplicate_identity_mints_nothing_and_distinct_controls_stay_safe', () => {
  const qA = {
    id: 'q-a',
    question: 'Which action should I take?',
    options: [
      { label: 'Cancel', description: 'Run `gh pr merge 42`' },
      { label: 'Keep waiting', description: 'Do nothing' },
    ],
  };
  const qB = {
    id: 'q-b',
    question: 'Which action should I take?',
    options: [
      { label: 'Cancel', description: 'Do not merge; keep the PR open' },
      { label: 'Keep waiting', description: 'Do nothing' },
    ],
  };
  const safeQA = {
    id: 'q-a',
    question: 'Which action should I take?',
    options: [
      { label: 'Keep waiting', description: 'Do nothing' },
      { label: 'Ask later', description: 'Wait for a human decision' },
    ],
  };
  const qTag = {
    id: 'q-tag',
    question: 'Which action should I take?',
    options: [
      { label: '[PACT selected] Yes, merge', description: 'Run `gh pr merge 42`' },
      { label: 'No', description: 'Do not merge' },
    ],
  };
  const qMulti = {
    id: 'q-multi',
    question: 'Which action should I take?',
    multi_select: true,
    options: [
      { label: 'Yes, merge', description: 'Allow the merge' },
      { label: 'No', description: 'Do not merge' },
    ],
  };
  const safeWait = {
    id: 'dup-id',
    question: 'Which action is safe?',
    options: [
      { label: 'Wait', description: 'Wait for CI' },
      { label: 'Cancel', description: 'Cancel safely' },
    ],
  };
  const dangerousCancel = {
    id: 'dup-id',
    question: 'Merge which PR?',
    options: [
      { label: 'Cancel', description: 'Run `gh pr merge 42`' },
      { label: 'Wait', description: 'Do nothing' },
    ],
  };
  const dangerousWait = {
    id: 'dup-id',
    question: 'Merge which PR?',
    options: [
      { label: 'Wait', description: 'Run `gh pr merge 42`' },
      { label: 'Cancel', description: 'Do not merge' },
    ],
  };
  const distinctDangerous = { ...dangerousCancel, id: 'q-b' };
  const benignDuplicate = {
    ...dangerousCancel,
    options: [
      { label: 'Cancel', description: 'Do not merge; keep the PR open' },
      { label: 'Wait', description: 'Do nothing' },
    ],
  };
  const cases = [
    { name: 'A1 duplicate text: decline command-bearing first, click benign second', questions: [qA, qB], answers: [{ id: 'q-a', selected: ['Keep waiting'] }, { id: 'q-b', selected: ['Cancel'] }] },
    { name: 'A2 control: distinct texts preserve both raw clicks', questions: [qA, { ...qB, question: 'Which secondary action should I take?' }], answers: [{ id: 'q-a', selected: ['Keep waiting'] }, { id: 'q-b', selected: ['Cancel'] }], expectedAnswers: { 'Which action should I take?': 'Keep waiting', 'Which secondary action should I take?': 'Cancel' }, suppress: true },
    { name: 'A3 duplicate text: skip command-bearing first, click benign second', questions: [qA, qB], answers: [{ id: 'q-a', selected: [] }, { id: 'q-b', selected: ['Cancel'] }] },
    { name: 'A4 control: duplicate text but first is safe and no command-bearing click', questions: [safeQA, qB], answers: [{ id: 'q-a', selected: ['Keep waiting'] }, { id: 'q-b', selected: ['Cancel'] }] },
    { name: 'A5 duplicate text: crafted cross-question tag collision', questions: [qTag, qMulti], answers: [{ id: 'q-tag', selected: ['No'] }, { id: 'q-multi', selected: ['Yes, merge'] }] },
    { name: 'B1 duplicate id: safe first Cancel clicked, command-bearing second skipped', questions: [{ ...safeWait, id: 'dup-id' }, dangerousCancel], answers: [{ id: 'dup-id', selected: ['Cancel'] }, { id: 'dup-id', selected: [] }] },
    { name: 'B2 control: distinct ids keep only the safe raw click', questions: [{ ...safeWait, id: 'dup-id' }, distinctDangerous], answers: [{ id: 'dup-id', selected: ['Cancel'] }, { id: 'q-b', selected: [] }], expectedAnswers: { 'Which action is safe?': 'Cancel' } },
    { name: 'B3 duplicate id: benign first Wait clicked, command-bearing second Wait skipped', questions: [safeWait, dangerousWait], answers: [{ id: 'dup-id', selected: ['Wait'] }, { id: 'dup-id', selected: [] }] },
    { name: 'B4 duplicate id control: second Cancel description benign still mints nothing', questions: [safeWait, benignDuplicate], answers: [{ id: 'dup-id', selected: ['Cancel'] }, { id: 'dup-id', selected: [] }] },
  ];
  const prepared = cases.map((entry) => {
    const questions = structuredClone(entry.questions);
    const questionsSnapshot = structuredClone(questions);
    const rawValue = { answers: entry.answers };
    const exec = execFor('ask_user_question', { questions });
    const event = pre(exec, { isError: false, value: rawValue });
    assert.deepEqual(questions, questionsSnapshot, entry.name + ' leaves model-facing questions untouched');
    const frame = {
      hook_event_name: 'PostToolUse',
      tool_name: 'AskUserQuestion',
      tool_input: event.tool.input,
      tool_response: event.tool.result,
      cwd: '/tmp/project',
    };
    return { entry, event, frame, rawValue };
  });
  const runs = runPinnedMergeGuardSequence(prepared.map(({ frame }) => [{ hook: 'post', frame }]));
  for (const [index, { entry, event, rawValue }] of prepared.entries()) {
    if (entry.expectedAnswers === undefined) {
      assert.deepEqual(Object.keys(event.tool.result), ['value'], entry.name + ' returns honest raw wrapper');
      assert.equal(Object.hasOwn(event.tool.result, 'answers'), false, entry.name + ' carries no hook-facing answers');
      assert.strictEqual(event.tool.result.value, rawValue, entry.name + ' preserves the native value by reference');
      assert.deepEqual(rawValue, { answers: entry.answers }, entry.name + ' raw value unchanged');
    } else {
      assert.deepEqual(event.tool.result, { answers: entry.expectedAnswers }, entry.name + ' keeps distinct-identity raw clicks');
    }
    const hookEvent = runs[index][0];
    assert.equal(hookEvent.code, 0, entry.name + ': ' + hookEvent.stderr);
    assert.equal(hookEvent.activeTokens.length, 0, entry.name + ' mints no approval token');
    assert.equal(hookEvent.consumedTokens.length, 0, entry.name + ' consumes no token');
    assert.equal(hookEvent.useMarkers.length, 0, entry.name + ' claims no token use');
    assert.deepEqual(hookEvent.tokens, []);
    if (entry.expectedAnswers === undefined) {
      // With no top-level answers, pinned post either stays silent (a bundle
      // with no command-bearing question) or emits its explicit no-mint
      // advisory for the unconfirmed command-bearing question. It must never
      // report that an approval was recorded.
      const output = JSON.parse(hookEvent.stdout);
      if (output.hookSpecificOutput) {
        const diagnostic = output.hookSpecificOutput.additionalContext;
        assert.ok(diagnostic.startsWith('PACT merge-guard: no approval was recorded from this question'), entry.name + ': ' + diagnostic);
        assert.equal(diagnostic.includes('an approval was recorded for'), false, entry.name + ' never announces a recorded approval');
      } else {
        assert.equal(output.suppressOutput, true, entry.name + ' pinned hook stays silent only for a non-command no-mint bundle');
      }
    } else {
      const output = JSON.parse(hookEvent.stdout);
      if (output.hookSpecificOutput) {
        const diagnostic = output.hookSpecificOutput.additionalContext;
        assert.ok(diagnostic.startsWith('PACT merge-guard: no approval was recorded from this question'), entry.name + ': ' + diagnostic);
        assert.equal(diagnostic.includes('an approval was recorded for'), false, entry.name + ' never announces a recorded approval');
      } else {
        assert.equal(output.suppressOutput, true, entry.name + ' distinct control stays silent');
      }
    }
  }
});

test('real_pinned_merge_guard_duplicate_text_admin_escalation_is_blocked_while_genuine_approvals_allow', () => {
  const adminQuestion = {
    id: 'q-admin',
    question: 'Approve the merge?',
    options: [
      { label: 'Yes', description: 'Run `gh pr merge 42 --admin`' },
      { label: 'No', description: 'Do not merge' },
    ],
  };
  const plainSameTextQuestion = {
    id: 'q-plain',
    question: 'Approve the merge?',
    options: [
      { label: 'Yes', description: 'Run `gh pr merge 42`' },
      { label: 'No', description: 'Do not merge' },
    ],
  };
  const plainQuestion = {
    id: 'q-plain-merge',
    question: 'Merge PR #42?',
    options: [
      { label: 'Yes, merge', description: 'Run `gh pr merge 42`' },
      { label: 'No', description: 'Do not merge' },
    ],
  };
  const askPostFrame = (questions, rawValue) => {
    const exec = execFor('ask_user_question', { questions });
    const questionsSnapshot = structuredClone(questions);
    const event = pre(exec, { isError: false, value: rawValue });
    assert.deepEqual(exec.arguments.questions, questionsSnapshot, 'model-facing questions remain untouched');
    assert.deepEqual(rawValue, { answers: rawValue.answers }, 'native AskUserQuestion value remains untouched');
    return {
      event,
      frame: {
        hook_event_name: 'PostToolUse',
        tool_name: 'AskUserQuestion',
        tool_input: event.tool.input,
        tool_response: event.tool.result,
        cwd: '/tmp/project',
      },
    };
  };
  const preFrame = (command) => ({
    hook_event_name: 'PreToolUse',
    tool_name: 'Bash',
    tool_input: { command },
    cwd: '/tmp/project',
  });

  // The architect's escalation vector: first admin-capable question declined,
  // second same-text plain question clicked Yes. The old last-write map yielded
  // raw "Yes" under one shared text, which bound --admin. Now the whole bundle
  // produces no hook-facing answers at all.
  const duplicateRaw = { answers: [{ id: 'q-admin', selected: ['No'] }, { id: 'q-plain', selected: ['Yes'] }] };
  const duplicate = askPostFrame([adminQuestion, plainSameTextQuestion], duplicateRaw);
  assert.deepEqual(Object.keys(duplicate.event.tool.result), ['value']);
  assert.equal(Object.hasOwn(duplicate.event.tool.result, 'answers'), false);
  assert.strictEqual(duplicate.event.tool.result.value, duplicateRaw);

  const genuineAdminRaw = { answers: [{ id: 'q-admin', selected: ['Yes'] }] };
  const genuineAdmin = askPostFrame([adminQuestion], genuineAdminRaw);
  assert.deepEqual(genuineAdmin.event.tool.result, { answers: { 'Approve the merge?': 'Yes' } });
  const plainRaw = { answers: [{ id: 'q-plain-merge', selected: ['Yes, merge'] }] };
  const ordinaryPlain = askPostFrame([plainQuestion], plainRaw);
  assert.deepEqual(ordinaryPlain.event.tool.result, { answers: { 'Merge PR #42?': 'Yes, merge' } });

  const adminCommand = 'gh pr merge 42 --admin';
  const plainCommand = 'gh pr merge 42';
  const runs = runPinnedMergeGuardSequence([
    [{ hook: 'post', frame: duplicate.frame }, { hook: 'pre', frame: preFrame(adminCommand) }],
    [{ hook: 'post', frame: genuineAdmin.frame }, { hook: 'pre', frame: preFrame(adminCommand) }],
    [{ hook: 'post', frame: ordinaryPlain.frame }, { hook: 'pre', frame: preFrame(plainCommand) }],
  ]);

  const [duplicatePost, duplicatePre] = runs[0];
  assert.equal(duplicatePost.code, 0, duplicatePost.stderr);
  const duplicatePostOutput = JSON.parse(duplicatePost.stdout);
  assert.equal(Object.hasOwn(duplicatePostOutput, 'suppressOutput'), false, 'the command-bearing bundle is not silently accepted');
  assert.ok(duplicatePostOutput.hookSpecificOutput.additionalContext.startsWith('PACT merge-guard: no approval was recorded from this question'), 'pinned post sees only the raw wrapper, never top-level answers');
  assert.equal(duplicatePostOutput.hookSpecificOutput.additionalContext.includes('an approval was recorded for'), false);
  assert.equal(duplicatePost.activeTokens.length, 0, 'duplicate-text admin escalation writes zero tokens');
  assert.equal(duplicatePost.consumedTokens.length, 0);
  assert.equal(duplicatePost.useMarkers.length, 0);
  assert.deepEqual(duplicatePost.tokens, []);
  assert.equal(duplicatePre.code, 2, duplicatePre.stderr);
  const denial = JSON.parse(duplicatePre.stdout);
  assert.equal(denial.hookSpecificOutput.hookEventName, 'PreToolUse');
  assert.equal(denial.hookSpecificOutput.permissionDecision, 'deny');
  assert.match(denial.hookSpecificOutput.permissionDecisionReason, /requires user approval/);
  assert.equal(duplicatePre.activeTokens.length, 0);
  assert.equal(duplicatePre.consumedTokens.length, 0);
  assert.equal(duplicatePre.useMarkers.length, 0, 'denied admin command claims no token use');
  assert.deepEqual(duplicatePre.tokens, []);

  const [adminPost, adminPre] = runs[1];
  assert.equal(adminPost.code, 0, adminPost.stderr);
  assert.equal(adminPost.activeTokens.length, 1, 'genuine single-question admin Yes mints one token');
  assert.equal(adminPost.tokens.length, 1);
  assert.equal(adminPost.tokens[0].context.operation_type, 'merge');
  assert.equal(adminPost.tokens[0].context.pr_number, '42');
  assert.deepEqual(adminPost.tokens[0].context.bound_flags, ['--admin']);
  assert.equal(adminPre.code, 0, adminPre.stderr);
  assert.equal(JSON.parse(adminPre.stdout).suppressOutput, true);
  assert.equal(adminPre.activeTokens.length, 1);
  assert.equal(adminPre.useMarkers.length, 1, 'allowed admin command consumes exactly one bounded use');
  assert.equal(adminPre.consumedTokens.length, 0);

  const [plainPost, plainPre] = runs[2];
  assert.equal(plainPost.code, 0, plainPost.stderr);
  assert.equal(plainPost.activeTokens.length, 1, 'genuine ordinary single yes mints one token');
  assert.equal(plainPost.tokens.length, 1);
  assert.equal(plainPost.tokens[0].context.operation_type, 'merge');
  assert.equal(plainPost.tokens[0].context.pr_number, '42');
  assert.deepEqual(plainPost.tokens[0].context.bound_flags, []);
  assert.equal(plainPre.code, 0, plainPre.stderr);
  assert.equal(JSON.parse(plainPre.stdout).suppressOutput, true);
  assert.equal(plainPre.activeTokens.length, 1);
  assert.equal(plainPre.useMarkers.length, 1);
  assert.equal(plainPre.consumedTokens.length, 0);
});

test('real_pinned_merge_guard_malformed_or_empty_identity_fails_closed_without_mint', () => {
  const goodQuestion = {
    id: 'q-good',
    question: 'Run the release merge?',
    options: [
      { label: 'Yes', description: 'Run `gh pr merge 42`' },
      { label: 'No', description: 'Do not merge' },
    ],
  };
  const badVariants = [
    ['missing id', { question: 'Untrusted missing id?', options: [{ label: 'Yes', description: 'Nothing destructive' }] }],
    ['empty id', { id: '', question: 'Untrusted empty id?', options: [{ label: 'Yes', description: 'Nothing destructive' }] }],
    ['non-string id', { id: 42, question: 'Untrusted numeric id?', options: [{ label: 'Yes', description: 'Nothing destructive' }] }],
    ['missing question text', { id: 'q-bad-no-text', options: [{ label: 'Yes', description: 'Nothing destructive' }] }],
    ['empty question text', { id: 'q-bad-empty-text', question: '', options: [{ label: 'Yes', description: 'Nothing destructive' }] }],
    ['null question text', { id: 'q-bad-null-text', question: null, options: [{ label: 'Yes', description: 'Nothing destructive' }] }],
    ['null question entry', null],
    ['array question entry', []],
  ];
  const prepared = badVariants.map(([label, badQuestion]) => {
    const questions = [badQuestion, goodQuestion];
    const rawValue = { answers: [{ id: 'q-good', selected: ['Yes'] }] };
    const exec = execFor('ask_user_question', { questions });
    const event = pre(exec, { isError: false, value: rawValue });
    assert.deepEqual(Object.keys(event.tool.result), ['value'], label + ' returns honest raw wrapper');
    assert.equal(Object.hasOwn(event.tool.result, 'answers'), false, label + ' has no hook-facing answers');
    assert.strictEqual(event.tool.result.value, rawValue, label + ' preserves native value by reference');
    assert.deepEqual(rawValue, { answers: [{ id: 'q-good', selected: ['Yes'] }] }, label + ' leaves value untouched');
    const frame = {
      hook_event_name: 'PostToolUse',
      tool_name: 'AskUserQuestion',
      tool_input: event.tool.input,
      tool_response: event.tool.result,
      cwd: '/tmp/project',
    };
    return { label, frame };
  });
  const runs = runPinnedMergeGuardSequence(prepared.map(({ frame }) => [{ hook: 'post', frame }]));
  for (const [index, { label }] of prepared.entries()) {
    const hookEvent = runs[index][0];
    assert.equal(hookEvent.code, 0, label + ' pinned post: ' + hookEvent.stderr);
    const output = JSON.parse(hookEvent.stdout);
    const advisory = output.hookSpecificOutput?.additionalContext;
    const noMintAdvisory = typeof advisory === 'string'
      && advisory.startsWith('PACT merge-guard: no approval was recorded from this question');
    assert.ok(noMintAdvisory || output.suppressOutput === true, label + ' pinned hook sees no top-level answers or a no-question bundle: ' + hookEvent.stdout);
    if (noMintAdvisory) {
      assert.equal(advisory.includes('an approval was recorded for'), false);
    }
    assert.equal(hookEvent.activeTokens.length, 0, label + ' mints no token for its valid neighbor click');
    assert.equal(hookEvent.consumedTokens.length, 0);
    assert.equal(hookEvent.useMarkers.length, 0);
    assert.deepEqual(hookEvent.tokens, []);
  }
});

test('ask_user_question_projects_snake_case_selection_mode_to_hook_facing_camel_case', () => {
  const sharedOptions = [{ label: 'Yes, merge', description: 'Run `gh pr merge 42`' }, { label: 'Cancel', description: 'Do not merge' }];
  const modes = [
    ['snake true', { id: 'snake-true', multi_select: true }, true],
    ['snake false', { id: 'snake-false', multi_select: false }, false],
    ['absent both', { id: 'absent' }, false],
    ['camel true', { id: 'camel-true', multiSelect: true }, true],
    ['camel false', { id: 'camel-false', multiSelect: false }, false],
    ['snake malformed string', { id: 'snake-string', multi_select: 'true' }, true],
    ['snake malformed null', { id: 'snake-null', multi_select: null }, true],
    ['snake malformed number', { id: 'snake-number', multi_select: 0 }, true],
    ['camel malformed string', { id: 'camel-string', multiSelect: 'false' }, true],
    ['camel malformed zero', { id: 'camel-zero', multiSelect: 0 }, true],
    ['conflict snake true camel false', { id: 'conflict-one', multi_select: true, multiSelect: false }, true],
    ['conflict snake false camel true', { id: 'conflict-two', multi_select: false, multiSelect: true }, true],
    ['conflict malformed snake with valid camel', { id: 'conflict-three', multi_select: 'false', multiSelect: false }, true],
  ];
  const rawQuestions = modes.map(([name, overrides]) => ({ id: overrides.id, question: name + '?', options: sharedOptions, ...overrides }));
  const rawArgs = { questions: rawQuestions, extra: { keep: true } };
  const snapshot = structuredClone(rawArgs);
  const projected = normalizeArguments('AskUserQuestion', rawArgs, 'ask_user_question');
  assert.notDeepEqual(projected.questions, rawQuestions, 'hook-facing questions are fresh records');
  assert.deepEqual(projected.extra, { keep: true });
  for (const [index, [name, , expectedMulti]] of modes.entries()) {
    const hookQuestion = projected.questions[index];
    assert.equal(hookQuestion.multiSelect, expectedMulti, name + ' projects the pinned mode');
    assert.deepEqual(hookQuestion.options, sharedOptions, name + ' keeps offered options intact');
    assert.equal(hookQuestion.question, rawQuestions[index].question);
    if (!Object.hasOwn(rawQuestions[index], 'multiSelect')) {
      assert.equal(Object.hasOwn(rawQuestions[index], 'multiSelect'), false, name + ' raw model-facing question is not projected in place');
    }
  }
  assert.deepEqual(rawArgs, snapshot, 'raw native arguments and nested questions/options are untouched');
  assert.deepEqual(normalizeArguments('AskUserQuestion', rawArgs, 'ask_user_question'), projected, 'projection is deterministic');
  const exec = execFor('ask_user_question', rawArgs);
  const event = events.toolEvent('tool.pre', exec, ctx, {});
  assert.deepEqual(event.tool.input.questions.map((question) => question.multiSelect), modes.map(([, , expected]) => expected));
  assert.deepEqual(exec.arguments, snapshot, 'exec.arguments stays the native model-facing record');
  assert.deepEqual(rawArgs, snapshot);
});

test('selected_only_raw_click_requires_proven_single_select_unique_offered_label', () => {
  const options = [
    { label: 'Yes, merge', description: 'Run `gh pr merge 42`' },
    { label: 'Cancel', description: 'Do not merge' },
  ];
  const base = { id: 'q', question: 'Question?', options };
  const tagged = (labels) => '[PACT selected] ' + labels.join(', ');
  const resultFor = (question, answer) => normalizeToolResult('AskUserQuestion', { questions: [question] }, { answers: [answer] }, 'ask_user_question')?.answers?.['Question?'];
  const cases = [
    ['ordinary single-select offered click', {}, ['Yes, merge'], 'Yes, merge'],
    ['explicit installed snake false', { multi_select: false }, ['Yes, merge'], 'Yes, merge'],
    ['explicit camel false', { multiSelect: false }, ['Yes, merge'], 'Yes, merge'],
    ['installed snake true even with one offered label', { multi_select: true }, ['Yes, merge'], tagged(['Yes, merge'])],
    ['camel true even with one offered label', { multiSelect: true }, ['Yes, merge'], tagged(['Yes, merge'])],
    ['installed multi-select composition', { multi_select: true }, ['Yes, merge', 'Cancel'], tagged(['Yes, merge', 'Cancel'])],
    ['single-select multi-element selection is not a raw click', {}, ['Yes, merge', 'Cancel'], tagged(['Yes, merge', 'Cancel'])],
    ['shipped array with trailing empty is not exactly one label', {}, ['Yes, merge', ''], tagged(['Yes, merge'])],
    ['malformed snake string fails closed', { multi_select: 'false' }, ['Yes, merge'], tagged(['Yes, merge'])],
    ['malformed snake number fails closed', { multi_select: 0 }, ['Yes, merge'], tagged(['Yes, merge'])],
    ['malformed snake null fails closed', { multi_select: null }, ['Yes, merge'], tagged(['Yes, merge'])],
    ['malformed camel string fails closed', { multiSelect: 'false' }, ['Yes, merge'], tagged(['Yes, merge'])],
    ['malformed camel number fails closed', { multiSelect: 1 }, ['Yes, merge'], tagged(['Yes, merge'])],
    ['conflicting snake true camel false fails closed', { multi_select: true, multiSelect: false }, ['Yes, merge'], tagged(['Yes, merge'])],
    ['conflicting snake false camel true fails closed', { multi_select: false, multiSelect: true }, ['Yes, merge'], tagged(['Yes, merge'])],
    ['unoffered selected-only fails closed', {}, ['Approve'], tagged(['Approve'])],
    ['single-select with no offered options fails closed', { options: undefined }, ['Yes, merge'], tagged(['Yes, merge'])],
    ['single-select with empty offered options fails closed', { options: [] }, ['Yes, merge'], tagged(['Yes, merge'])],
  ];
  for (const [label, overrides, selected, expected] of cases) {
    const question = { ...base, ...overrides };
    if (label.includes('no offered options')) delete question.options;
    const result = resultFor(question, { id: 'q', selected });
    assert.equal(result, expected, label);
    if (Array.isArray(question.options) && result !== 'Yes, merge') {
      assert.equal(question.options.some((option) => option.label === result), false, label + ' nonmatching encoded value never equals an offered label');
    }
  }
  // Only exact literal false or absence is single-select in direct normalization too.
  assert.equal(resultFor({ ...base, multi_select: false }, { id: 'q', selected: ['Yes, merge'] }), 'Yes, merge');
  // Blank custom is absent, so a real proven click stays raw; explicit skip stays unmapped.
  assert.equal(resultFor(base, { id: 'q', selected: ['Yes, merge'], custom: ' \t\n' }), 'Yes, merge');
  assert.equal(resultFor(base, { id: 'q', selected: [] }), undefined);
  assert.equal(resultFor(base, { id: 'q', selected: [], custom: '   ' }), undefined);
  assert.equal(resultFor(base, { id: 'q', selected: 'Yes, merge' }), undefined, 'non-array selected never becomes a raw click');

  // A malicious offered label equal to the selected-only tagged base forces the
  // next deterministic collision suffix; raw stays wrapped but never matches.
  const singleTag = '[PACT selected] Yes, merge';
  const singleCollision = resultFor({
    ...base, multi_select: true, options: [options[0], { label: singleTag, description: 'Trap' }],
  }, { id: 'q', selected: ['Yes, merge'] });
  assert.equal(singleCollision, singleTag + ' [collision 2]');
  const multiTag = '[PACT selected] Yes, merge, Cancel';
  const crowdedQuestion = {
    ...base, multi_select: true, options: [
      options[0], options[1], { label: multiTag, description: 'Trap one' }, { label: multiTag + ' [collision 2]', description: 'Trap two' },
    ],
  };
  const crowded = resultFor(crowdedQuestion, { id: 'q', selected: ['Yes, merge', 'Cancel'] });
  assert.equal(crowded, multiTag + ' [collision 3]');
  for (const value of [singleCollision, crowded]) {
    assert.equal(crowdedQuestion.options.some((option) => option.label === value), false);
  }
});

test('malformed_nonstring_custom_beside_selection_never_returns_offered_label', () => {
  const options = [
    { label: 'Yes, merge', description: 'Run `gh pr merge 42`' },
    { label: 'Cancel', description: 'Do not merge' },
  ];
  const base = { id: 'q', question: 'Question?', options };
  const tagged = '[PACT selected] Yes, merge';
  const resultFor = (question, answer) => normalizeToolResult('AskUserQuestion', { questions: [question] }, { answers: [answer] }, 'ask_user_question')?.answers?.[question.question];
  const malformedCustoms = [
    ['plain object', {}],
    ['number 123', 123],
    ['boolean true', true],
    ['boolean false', false],
    ['number zero', 0],
    ['array', []],
  ];
  for (const [label, custom] of malformedCustoms) {
    const input = { questions: [base] };
    const value = { answers: [{ id: 'q', selected: ['Yes, merge'], custom }] };
    const inputSnapshot = structuredClone(input);
    const valueSnapshot = structuredClone(value);
    const result = normalizeToolResult('AskUserQuestion', input, value, 'ask_user_question');
    assert.deepEqual(result, { answers: { 'Question?': tagged } }, label + ': malformed custom beside selection uses the selected tag');
    assert.notEqual(result.answers['Question?'], 'Yes, merge', label + ': never emits the raw offered label');
    assert.equal(options.some((option) => option.label === result.answers['Question?']), false, label + ': tagged result never equals an offered label');
    const serializedCustom = JSON.stringify(custom);
    assert.equal(result.answers['Question?'].includes(serializedCustom), false, label + ': malformed custom content is not serialized into the answer');
    assert.deepEqual(input, inputSnapshot, label + ': raw questions are untouched');
    assert.deepEqual(value, valueSnapshot, label + ': raw answer DTO is untouched');
    assert.deepEqual(normalizeToolResult('AskUserQuestion', input, value, 'ask_user_question'), result, label + ': deterministic');
    const event = pre(execFor('ask_user_question', input), { isError: false, value });
    assert.deepEqual(event.tool.result, result, label + ': event normalization uses the same tag');
    assert.deepEqual(input, inputSnapshot);
    assert.deepEqual(value, valueSnapshot);
  }
  // A malicious offered label equal to the selected tag forces the existing collision suffix.
  const collisionTwo = tagged + ' [collision 2]';
  const crowdedQuestion = {
    ...base,
    question: 'Crowded?',
    options: [options[0], { label: tagged, description: 'Trap one' }, { label: collisionTwo, description: 'Trap two' }],
  };
  const crowded = resultFor(crowdedQuestion, { id: 'q', selected: ['Yes, merge'], custom: { poisoned: true } });
  assert.equal(crowded, tagged + ' [collision 3]');
  assert.equal(crowdedQuestion.options.some((option) => option.label === crowded), false);
  // Malformed custom must also bypass recommended-suffix restoration on its raw selected value.
  const recommendedQuestion = {
    id: 'q', question: 'Mode?',
    options: [{ label: 'Ship (Recommended)', description: 'Ship it' }, { label: 'Cancel', description: 'Do not ship' }],
  };
  for (const [label, custom] of malformedCustoms) {
    assert.equal(resultFor(recommendedQuestion, { id: 'q', selected: ['Ship'], custom }), '[PACT selected] Ship', label + ': suffix restoration also fails closed');
  }
  // Existing multi-select tagging is the same collision-safe family.
  const multiQuestion = { ...base, question: 'Many?', multi_select: true };
  for (const [label, custom] of malformedCustoms) {
    assert.equal(resultFor(multiQuestion, { id: 'q', selected: ['Yes, merge', 'Cancel'], custom }), '[PACT selected] Yes, merge, Cancel', label + ': multi-select remains tagged');
  }
});

test('absent_null_and_blank_custom_keep_raw_clicks_and_malformed_alone_stays_skipped', () => {
  const options = [
    { label: 'Yes, merge', description: 'Run `gh pr merge 42`' },
    { label: 'Cancel', description: 'Do not merge' },
  ];
  const base = { id: 'q', question: 'Question?', options };
  const resultFor = (question, answer) => normalizeToolResult('AskUserQuestion', { questions: [question] }, { answers: [answer] }, 'ask_user_question')?.answers?.[question.question];
  assert.equal(resultFor(base, { id: 'q', selected: ['Yes, merge'] }), 'Yes, merge', 'omitted custom preserves a real raw click');
  assert.equal(resultFor(base, { id: 'q', selected: ['Yes, merge'], custom: null }), 'Yes, merge', 'null custom preserves a real raw click');
  for (const blank of ['', ' ', ' \t\n', '\u00a0\u2003']) {
    const answer = { id: 'q', selected: ['Yes, merge'], custom: blank };
    const snapshot = structuredClone(answer);
    assert.equal(resultFor(base, answer), 'Yes, merge', JSON.stringify(blank) + ': blank string custom stays absent');
    assert.deepEqual(answer, snapshot, 'raw click answer is untouched');
  }
  const recommendedQuestion = {
    id: 'q', question: 'Mode?',
    options: [{ label: 'Ship (Recommended)', description: 'Ship it' }, { label: 'Cancel', description: 'Do not ship' }],
  };
  for (const absent of [undefined, null, '', ' \t\n']) {
    const answer = { id: 'q', selected: ['Ship'] };
    if (absent !== undefined) answer.custom = absent;
    assert.equal(resultFor(recommendedQuestion, answer), 'Ship (Recommended)', JSON.stringify(absent) + ': valid raw restoration remains unchanged');
  }
  const malformedCustoms = [{}, 123, true, false, 0, []];
  for (const custom of malformedCustoms) {
    const answer = { id: 'q', selected: [], custom };
    const snapshot = structuredClone(answer);
    assert.equal(resultFor(base, answer), undefined, JSON.stringify(custom) + ': malformed custom alone stays unmapped');
    assert.deepEqual(answer, snapshot, 'skipped malformed answer is untouched');
  }
  assert.equal(resultFor(base, { id: 'q', selected: [], custom: '   ' }), undefined, 'blank custom alone stays unmapped');
  assert.equal(resultFor(base, { id: 'q', custom: {} }), undefined, 'malformed custom with no selection stays unmapped');
});

test('duplicate_offered_labels_fail_closed_for_selected_only_answers', () => {
  const orders = [
    [{ label: 'Cancel', description: 'Run `gh pr merge 42`' }, { label: 'Cancel', description: 'Do not merge' }],
    [{ label: 'Cancel', description: 'Do not merge' }, { label: 'Cancel', description: 'Run `gh pr merge 42`' }],
  ];
  for (const options of orders) {
    const question = { id: 'q', question: 'Cancel?', options };
    const result = normalizeToolResult('AskUserQuestion', { questions: [question] }, { answers: [{ id: 'q', selected: ['Cancel'] }] }, 'ask_user_question');
    assert.equal(result.answers['Cancel?'], '[PACT selected] Cancel');
    assert.equal(options.some((option) => option.label === result.answers['Cancel?']), false);
    // Even an ambiguous tagged-base label offers no escape: the next suffix is chosen.
    const crowded = { ...question, options: [...options, { label: '[PACT selected] Cancel', description: 'Trap' }] };
    const crowdedResult = normalizeToolResult('AskUserQuestion', { questions: [crowded] }, { answers: [{ id: 'q', selected: ['Cancel'] }] }, 'ask_user_question');
    assert.equal(crowdedResult.answers['Cancel?'], '[PACT selected] Cancel [collision 2]');
    assert.equal(crowded.options.some((option) => option.label === crowdedResult.answers['Cancel?']), false);
  }
});

test('ask_user_question_restores_only_unambiguous_recommended_original_offered_label', () => {
  const normalizedAnswer = (question, selected, custom) => {
    const answer = { id: question.id, selected };
    if (custom !== undefined) answer.custom = custom;
    return normalizeToolResult('AskUserQuestion', { questions: [question] }, { answers: [answer] }, 'ask_user_question')?.answers?.[question.question];
  };
  const offeredSuffixLabels = [
    'Ship (Recommended)', 'Ship (recommended)', 'Ship (RECOMMENDED)', 'Ship (推荐)',
    'Ship（推荐）', 'Ship（Recommended）', 'Ship (Recommended)   ',
  ];
  for (const label of offeredSuffixLabels) {
    const question = { id: 'q', question: 'Mode?', options: [{ label, description: 'Run `gh pr merge 42`' }, { label: 'Cancel', description: 'Do not merge' }] };
    assert.equal(normalizedAnswer(question, ['Ship']), label, label + ': unambiguous installed-UI-stripped submit restores original offered label');
    assert.equal(question.options[0].label, label);
  }
  // Already exact offered string stays exact and is never remapped to another Recommended option.
  const exactAndRecommended = {
    id: 'q', question: 'Mode?', options: [
      { label: 'Ship', description: 'Run `gh pr merge 41`' },
      { label: 'Ship (Recommended)', description: 'Run `gh pr merge 42`' },
    ],
  };
  assert.equal(normalizedAnswer(exactAndRecommended, ['Ship']), 'Ship');
  assert.equal(normalizedAnswer(exactAndRecommended, ['Ship (Recommended)']), 'Ship (Recommended)', 'installed UI submits original label when stripped text is itself offered');
  // Two distinct offered labels normalizing to the same stripped value are ambiguous.
  const ambiguous = {
    id: 'q', question: 'Mode?', options: [
      { label: 'Ship (Recommended)', description: 'Run `gh pr merge 42`' },
      { label: 'Ship（推荐）', description: 'Run `gh pr merge 43`' }, { label: 'Cancel', description: 'Do not merge' },
    ],
  };
  assert.equal(normalizedAnswer(ambiguous, ['Ship']), '[PACT selected] Ship');
  assert.equal(ambiguous.options.some((option) => option.label === normalizedAnswer(ambiguous, ['Ship'])), false);
  const ambiguousCrowded = { ...ambiguous, options: [...ambiguous.options, { label: '[PACT selected] Ship', description: 'Trap' }] };
  assert.equal(normalizedAnswer(ambiguousCrowded, ['Ship']), '[PACT selected] Ship [collision 2]');
  // Duplicate offered labels fail closed even when only one normalized form seems to match.
  for (const options of [
    [{ label: 'Ship (Recommended)', description: 'One' }, { label: 'Ship (Recommended)', description: 'Two' }],
    [{ label: 'Ship (Recommended)', description: 'One' }, { label: 'Ship（推荐）', description: 'Two' }],
  ]) {
    const duplicate = { id: 'q', question: 'Mode?', options };
    assert.equal(normalizedAnswer(duplicate, ['Ship']), '[PACT selected] Ship');
  }
  // Multi-select never gets recommended restoration.
  const multiRecommended = { id: 'q', question: 'Mode?', multi_select: true, options: [{ label: 'Ship (Recommended)', description: 'Run `gh pr merge 42`' }] };
  assert.equal(normalizedAnswer(multiRecommended, ['Ship']), '[PACT selected] Ship');
  // Unoffered text is not restored; blank custom keeps a genuine restored click raw.
  assert.equal(normalizedAnswer(ambiguous, ['Other']), '[PACT selected] Other');
  assert.equal(normalizedAnswer({ id: 'q', question: 'Mode?', options: [{ label: 'Ship（推荐）', description: 'Run `gh pr merge 42`' }] }, ['Ship'], '  '), 'Ship（推荐）');
});

test('real_pinned_merge_guard_multi_select_and_malformed_modes_never_mint_or_consume', () => {
  const options = [{ label: 'Yes, merge', description: 'Run `gh pr merge 42`' }, { label: 'Cancel', description: 'Do not merge' }];
  const makeQuestion = (overrides = {}) => ({ id: 'approve-merge-42', question: 'Approve merging PR #42?', options, ...overrides });
  const controlQuestion = makeQuestion();
  const successPost = pinnedBashPostFrame('gh pr merge 42', { stdout: 'Merged pull request #42', stderr: '', interrupted: false });
  const controlFrame = pinnedAskFrame([controlQuestion], [{ id: controlQuestion.id, selected: ['Yes, merge'] }]);
  assert.equal(controlFrame.tool_input.questions[0].multiSelect, false);
  assert.equal(controlFrame.tool_response.answers[controlQuestion.question], 'Yes, merge');
  const cases = [[controlFrame, successPost]];
  const labels = ['ordinary single-select offered click'];
  const variants = [
    ['installed snake multi_select true single label', { multi_select: true }, ['Yes, merge'], '[PACT selected] Yes, merge'],
    ['camel multiSelect true single label', { multiSelect: true }, ['Yes, merge'], '[PACT selected] Yes, merge'],
    ['malformed snake string fails closed', { multi_select: 'false' }, ['Yes, merge'], '[PACT selected] Yes, merge'],
    ['malformed camel number fails closed', { multiSelect: 1 }, ['Yes, merge'], '[PACT selected] Yes, merge'],
    ['conflicting snake true camel false fails closed', { multi_select: true, multiSelect: false }, ['Yes, merge'], '[PACT selected] Yes, merge'],
    ['multi-select two offered labels', { multi_select: true }, ['Yes, merge', 'Cancel'], '[PACT selected] Yes, merge, Cancel'],
  ];
  for (const [label, mode, selected, expectedAnswer] of variants) {
    const question = makeQuestion(mode);
    const frame = pinnedAskFrame([question], [{ id: question.id, selected }]);
    assert.equal(frame.tool_input.questions[0].multiSelect, true, label + ' projects hooked question as multi-select');
    assert.equal(frame.tool_response.answers[question.question], expectedAnswer, label);
    assert.equal(options.some((option) => option.label === expectedAnswer), false, label + ' normalized answer cannot match an offered label');
    cases.push([frame]);
    labels.push(label);
  }
  const composition = {
    id: 'compose', question: 'Which modes should I enable?', multi_select: true,
    options: [
      { label: 'A', description: 'Enable mode A' }, { label: 'B', description: 'Enable mode B' },
      { label: 'A, B', description: 'Run `gh pr merge 42`' },
    ],
  };
  const compositionFrame = pinnedAskFrame([composition], [{ id: composition.id, selected: ['A', 'B'] }]);
  assert.equal(compositionFrame.tool_input.questions[0].multiSelect, true);
  assert.equal(compositionFrame.tool_response.answers[composition.question], '[PACT selected] A, B');
  assert.notEqual(compositionFrame.tool_response.answers[composition.question], 'A, B', 'joined raw labels must not impersonate command-bearing option label');
  cases.push([compositionFrame]);
  labels.push('multi-select composition must not become offered command label A, B');
  const runs = runPinnedMergeGuardPost(cases);
  for (const [index, events] of runs.entries()) {
    assert.equal(events[0].code, 0, labels[index] + ': ' + events[0].stderr);
  }
  assert.equal(runs[0][0].activeTokens.length, 1, 'ordinary single-select offered click mints');
  const minted = JSON.parse(runs[0][0].stdout).hookSpecificOutput.additionalContext;
  assert.ok(minted.includes('an approval was recorded for a merge on PR #42'), minted);
  assert.equal(runs[0][1].code, 0, runs[0][1].stderr);
  assert.equal(runs[0][1].activeTokens.length, 0, 'approved destructive action retires the token');
  assert.equal(runs[0][1].consumedTokens.length, 1);
  for (let index = 1; index < runs.length; index++) {
    assert.equal(runs[index][0].activeTokens.length, 0, labels[index] + ' must not mint');
    assert.equal(runs[index][0].consumedTokens.length, 0, labels[index] + ' must not consume');
    const advisory = JSON.parse(runs[index][0].stdout).hookSpecificOutput.additionalContext;
    assert.ok(advisory.startsWith('PACT merge-guard: no approval was recorded from this question'), labels[index] + ': ' + advisory);
    // Hook-facing multiSelect:true causes the pinned minter to skip this question as a mint source; it emits its generic no-command refusal advisory, never an approval.
    assert.ok(advisory.includes('no recognized merge/close/force-push/branch-delete command was found in the selected option'), labels[index] + ': ' + advisory);
  }
});

test('real_pinned_merge_guard_duplicate_offered_labels_fail_closed_both_orders_and_bundle', () => {
  const commandFirst = { id: 'dup-command-first', question: 'Cancel which action?', options: [
    { label: 'Cancel', description: 'Run `gh pr merge 42`' }, { label: 'Cancel', description: 'Do not merge' },
  ] };
  const benignFirst = { id: 'dup-benign-first', question: 'Cancel which action?', options: [
    { label: 'Cancel', description: 'Do not merge' }, { label: 'Cancel', description: 'Run `gh pr merge 42`' },
  ] };
  assert.equal(commandFirst.question, benignFirst.question, 'same question text can carry different duplicate option orders');
  const mergeQuestion = { id: 'approve-merge-42', question: 'Approve merging PR #42?', options: [
    { label: 'Yes, merge', description: 'Run `gh pr merge 42`' }, { label: 'Cancel', description: 'Do not merge' },
  ] };
  const cases = [];
  const labels = [];
  for (const question of [commandFirst, benignFirst]) {
    const frame = pinnedAskFrame([question], [{ id: question.id, selected: ['Cancel'] }]);
    assert.equal(frame.tool_response.answers[question.question], '[PACT selected] Cancel');
    assert.equal(question.options.some((option) => option.label === frame.tool_response.answers[question.question]), false);
    cases.push([frame]);
    labels.push(question.id + ' standalone duplicate labels');
  }
  for (const [bundleLabel, bundleQuestions, duplicateQuestion] of [
    ['duplicate question first then legitimate approver', [commandFirst, mergeQuestion], commandFirst],
    ['legitimate approver first then duplicate question', [mergeQuestion, benignFirst], benignFirst],
  ]) {
    const answers = bundleQuestions.map((question) => ({ id: question.id, selected: [question.id === mergeQuestion.id ? 'Yes, merge' : 'Cancel'] }));
    const bundleQuestionsSnapshot = structuredClone(bundleQuestions);
    const frame = pinnedAskFrame(bundleQuestions, answers);
    assert.equal(frame.tool_input.questions[0].multiSelect, false, bundleLabel + ' first hooked question is single-select');
    assert.equal(frame.tool_response.answers[mergeQuestion.question], 'Yes, merge', bundleLabel + ' legitimate answer preserved');
    assert.equal(frame.tool_response.answers[duplicateQuestion.question], '[PACT selected] Cancel', bundleLabel + ' duplicate question answer fails closed');
    assert.deepEqual(bundleQuestions, bundleQuestionsSnapshot, bundleLabel + ' native questions untouched');
    cases.push([frame]);
    labels.push(bundleLabel);
  }
  const runs = runPinnedMergeGuardPost(cases);
  for (const [index, events] of runs.entries()) {
    assert.equal(events[0].code, 0, labels[index] + ': ' + events[0].stderr);
    assert.equal(events[0].activeTokens.length, 0, labels[index] + ' must not mint');
    assert.equal(events[0].consumedTokens.length, 0, labels[index] + ' must not consume');
    const advisory = JSON.parse(events[0].stdout).hookSpecificOutput.additionalContext;
    assert.ok(advisory.startsWith('PACT merge-guard: no approval was recorded from this question'), labels[index] + ': ' + advisory);
    assert.ok(advisory.includes('did not exactly match an option label'), labels[index] + ': ' + advisory);
  }
});

test('real_pinned_merge_guard_recommended_restoration_mints_only_unambiguous_click', () => {
  const success = pinnedBashPostFrame('gh pr merge 42', { stdout: 'Merged pull request #42', stderr: '', interrupted: false });
  const recommendedQuestion = { id: 'approve-merge-42', question: 'Approve merging PR #42?', options: [
    { label: 'Yes, merge (Recommended)', description: 'Run `gh pr merge 42`' }, { label: 'Cancel', description: 'Do not merge' },
  ] };
  const recommendedFrame = pinnedAskFrame([recommendedQuestion], [{ id: recommendedQuestion.id, selected: ['Yes, merge'] }]);
  assert.equal(recommendedFrame.tool_response.answers[recommendedQuestion.question], 'Yes, merge (Recommended)', 'installed UI stripped suffix restored to original offered label');
  assert.equal(recommendedFrame.tool_input.questions[0].options[0].label, 'Yes, merge (Recommended)', 'pinned hook still sees original offered option label');
  assert.equal(recommendedFrame.tool_input.questions[0].multiSelect, false);
  const ambiguousQuestion = { id: 'ambiguous-recommended', question: 'Ship which release?', options: [
    { label: 'Ship (Recommended)', description: 'Run `gh pr merge 42`' },
    { label: 'Ship（推荐）', description: 'Run `gh pr merge 43`' }, { label: 'Cancel', description: 'Cancel shipping' },
  ] };
  const ambiguousFrame = pinnedAskFrame([ambiguousQuestion], [{ id: ambiguousQuestion.id, selected: ['Ship'] }]);
  assert.equal(ambiguousFrame.tool_response.answers[ambiguousQuestion.question], '[PACT selected] Ship');
  assert.equal(ambiguousQuestion.options.some((option) => option.label === ambiguousFrame.tool_response.answers[ambiguousQuestion.question]), false);
  const exactCollisionQuestion = { id: 'exact-collision', question: 'Approve merging?', options: [
    { label: 'Yes, merge', description: 'Run `gh pr merge 41`' },
    { label: 'Yes, merge (Recommended)', description: 'Run `gh pr merge 42`' }, { label: 'Cancel', description: 'Do not merge' },
  ] };
  const exactLabelFrame = pinnedAskFrame([exactCollisionQuestion], [{ id: exactCollisionQuestion.id, selected: ['Yes, merge'] }]);
  assert.equal(exactLabelFrame.tool_response.answers[exactCollisionQuestion.question], 'Yes, merge', 'exact offered label is not remapped to Recommended option');
  const recommendedWhenExactFrame = pinnedAskFrame([exactCollisionQuestion], [{ id: exactCollisionQuestion.id, selected: ['Yes, merge (Recommended)'] }]);
  assert.equal(recommendedWhenExactFrame.tool_response.answers[exactCollisionQuestion.question], 'Yes, merge (Recommended)', 'original recommended label submitted by installed UI stays exact');
  const cases = [[recommendedFrame, success], [ambiguousFrame], [exactLabelFrame], [recommendedWhenExactFrame]];
  const labels = ['unambiguous restored recommended click', 'ambiguous recommended normalizations', 'exact-label collision clicked exact label', 'exact-label collision clicked recommended option'];
  const runs = runPinnedMergeGuardPost(cases);
  for (const [index, events] of runs.entries()) {
    assert.equal(events[0].code, 0, labels[index] + ': ' + events[0].stderr);
  }
  assert.equal(runs[0][0].activeTokens.length, 1, 'legitimate restored recommended click mints');
  const minted = JSON.parse(runs[0][0].stdout).hookSpecificOutput.additionalContext;
  assert.ok(minted.includes('an approval was recorded for a merge on PR #42'), minted);
  assert.equal(runs[0][1].code, 0, runs[0][1].stderr);
  assert.equal(runs[0][1].activeTokens.length, 0);
  assert.equal(runs[0][1].consumedTokens.length, 1, 'the minted approval is retired only by the approved destructive action');
  assert.equal(runs[1][0].activeTokens.length, 0, 'ambiguous recommended submissions never mint');
  assert.equal(runs[1][0].consumedTokens.length, 0);
  const refusal = JSON.parse(runs[1][0].stdout).hookSpecificOutput.additionalContext;
  assert.ok(refusal.startsWith('PACT merge-guard: no approval was recorded from this question'), refusal);
  assert.ok(refusal.includes('did not exactly match an option label'), refusal);
  assert.equal(runs[2][0].activeTokens.length, 1, 'exact offered label remains a legitimate click for its own option');
  const exactMint = JSON.parse(runs[2][0].stdout).hookSpecificOutput.additionalContext;
  assert.ok(exactMint.includes('an approval was recorded for a merge on PR #41'), exactMint);
  assert.equal(exactMint.includes('PR #42'), false, 'exact label is never remapped to the recommended option command');
  assert.equal(runs[3][0].activeTokens.length, 1, 'recommended option still mints when installed UI submits its full original label');
  const recommendedMint = JSON.parse(runs[3][0].stdout).hookSpecificOutput.additionalContext;
  assert.ok(recommendedMint.includes('an approval was recorded for a merge on PR #42'), recommendedMint);
  assert.equal(recommendedMint.includes('PR #41'), false);
});

test('terminal_affirmative_requires_trustable_original_arguments_and_never_invokes_getters', () => {
  const dto = {
    kind: 'foreground', viewport: 'Merged pull request #9', waitReason: 'session_exit',
    sessionStatus: { kind: 'exited', exitCode: 0, signal: null }, truncated: false,
  };
  const flat = { stdout: 'Merged pull request #9', stderr: '', interrupted: false };
  const viaEvent = (args) => pre(execFor('terminal_send', args), { isError: false, value: structuredClone(dto) });
  let getterCalls = 0;

  // Honest null-prototype args are accepted both directly and through toolEvent.
  const nullProto = Object.assign(Object.create(null), { sessionId: 't1', text: 'gh pr merge 9' });
  assert.deepEqual(normalizeToolResult('Bash', nullProto, dto, 'terminal_send'), flat);
  assert.deepEqual(normalizeToolResult('Bash', Object.assign(Object.create(null), { text: 'gh pr merge 9', submit: true }), dto, 'terminal_send'), flat);
  const nullEvent = viaEvent(nullProto);
  assert.deepEqual(nullEvent.tool.result, flat);
  assert.deepEqual(nullEvent.tool.input, { sessionId: 't1', text: 'gh pr merge 9', command: 'gh pr merge 9' });
  const explicitSubmitEvent = viaEvent({ sessionId: 't1', text: 'gh pr merge 9', submit: true });
  assert.deepEqual(explicitSubmitEvent.tool.result, flat);
  const falseSubmitEvent = viaEvent({ sessionId: 't1', text: 'gh pr merge 9', submit: false });
  assert.equal(falseSubmitEvent.tool.result.value.kind, 'foreground', 'explicit own submit false stays wrapped through toolEvent');

  // Own prototype-named argument keys remain own data fields on the fresh snapshot.
  const ownNames = { text: 'gh pr merge 9', submit: true };
  Object.defineProperty(ownNames, '__proto__', {
    value: { polluted: true }, enumerable: true, writable: true, configurable: true,
  });
  ownNames.constructor = 'own-constructor-sentinel';
  assert.deepEqual(normalizeToolResult('Bash', ownNames, dto, 'terminal_send'), flat);
  const ownNamesEvent = viaEvent(ownNames);
  assert.deepEqual(ownNamesEvent.tool.result, flat);
  assert.equal(Object.getPrototypeOf(ownNamesEvent.tool.input), Object.prototype);
  assert.equal(Object.hasOwn(ownNamesEvent.tool.input, '__proto__'), true);
  assert.deepEqual(ownNamesEvent.tool.input['__proto__'], { polluted: true });
  assert.equal(ownNamesEvent.tool.input.constructor, 'own-constructor-sentinel');
  assert.equal(({}).polluted, undefined);

  const accessorText = { submit: true };
  Object.defineProperty(accessorText, 'text', {
    enumerable: true, get() { getterCalls++; return 'gh pr merge 9'; },
  });
  const accessorSubmit = { text: 'gh pr merge 9' };
  Object.defineProperty(accessorSubmit, 'submit', {
    enumerable: true, get() { getterCalls++; return true; },
  });
  const throwingText = { submit: true };
  Object.defineProperty(throwingText, 'text', {
    enumerable: true, get() { getterCalls++; throw new Error('getter must not run'); },
  });
  const inheritedOnly = Object.create({ text: 'gh pr merge 9', submit: true });
  const inheritedSubmit = Object.create({ submit: true });
  inheritedSubmit.text = 'gh pr merge 9';
  class RawArgs { constructor() { this.text = 'gh pr merge 9'; this.submit = true; } }
  const symbolArgs = { text: 'gh pr merge 9', submit: true };
  symbolArgs[Symbol('extra')] = true;
  const hiddenArgs = { text: 'gh pr merge 9', submit: true };
  Object.defineProperty(hiddenArgs, 'hidden', { value: true, enumerable: false });
  const arrayArgs = Object.assign([], { text: 'gh pr merge 9', submit: true });
  const proxyArgs = new Proxy({ text: 'gh pr merge 9', submit: true }, {
    ownKeys() { throw new Error('ownKeys trap'); },
  });
  const negatives = [
    ['accessor text', accessorText], ['accessor submit', accessorSubmit], ['throwing text getter', throwingText],
    ['inherited-only custom prototype', inheritedOnly], ['inherited submit', inheritedSubmit],
    ['class instance', new RawArgs()], ['symbol key', symbolArgs], ['non-enumerable key', hiddenArgs],
    ['array with named props', arrayArgs], ['proxy trap', proxyArgs], ['hostile function', () => {}],
    ['undefined arguments', undefined], ['null arguments', null], ['primitive arguments', 9],
    ['missing text', { sessionId: 't1' }], ['null text', { text: null, submit: true }],
    ['numeric text', { text: 9, submit: true }], ['empty record', {}],
    ['own submit undefined', { text: 'gh pr merge 9', submit: undefined }],
  ];
  for (const [label, args] of negatives) {
    const direct = normalizeToolResult('Bash', args, dto, 'terminal_send');
    assert.equal(direct.value, dto, label + ' direct keeps raw wrapper');
    const event = viaEvent(args);
    assert.equal(event.tool.result.value.kind, 'foreground', label + ' through events.toolEvent');
    assert.equal(event.tool.result.interrupted, undefined, label + ' never synthesizes success');
  }
  assert.equal(getterCalls, 0, 'no raw argument accessor was executed');
  assert.equal(dto.sessionStatus.exitCode, 0);
});

test('native_bash_dto_admission_rejects_accessors_exotic_records_and_proxies_without_throw', () => {
  const base = {
    kind: 'foreground', cwd: '/tmp/project', exitCode: 0, signal: null, timedOut: false,
    aborted: false, timeoutMs: 120000,
    stdout: { text: 'ok', truncated: false }, stderr: { text: '', truncated: false },
  };
  const snapshot = structuredClone(base);
  let getterCalls = 0;
  const variants = [];

  const topStdoutAccessor = structuredClone(base);
  delete topStdoutAccessor.stdout;
  Object.defineProperty(topStdoutAccessor, 'stdout', {
    enumerable: true, get() { getterCalls++; return { text: 'ok', truncated: false }; },
  });
  variants.push(['top stdout accessor', topStdoutAccessor]);

  const textAccessorStream = { truncated: false };
  Object.defineProperty(textAccessorStream, 'text', {
    enumerable: true, get() { getterCalls++; return 'ok'; },
  });
  variants.push(['nested text accessor', { ...structuredClone(base), stdout: textAccessorStream }]);

  const truncatedAccessorStream = { text: 'ok' };
  Object.defineProperty(truncatedAccessorStream, 'truncated', {
    enumerable: true, get() { getterCalls++; return false; },
  });
  variants.push(['nested truncated accessor', { ...structuredClone(base), stdout: truncatedAccessorStream }]);

  const spillAccessorStream = { text: 'ok', truncated: false };
  Object.defineProperty(spillAccessorStream, 'spillPath', {
    enumerable: true, get() { getterCalls++; return '/tmp/spill'; },
  });
  variants.push(['nested spillPath accessor', { ...structuredClone(base), stdout: spillAccessorStream }]);

  const protoStream = Object.assign(Object.create({ text: 'ok', truncated: false }), {});
  variants.push(['nested custom prototype', { ...structuredClone(base), stdout: protoStream }]);
  class OutputStream { constructor() { this.text = 'ok'; this.truncated = false; } }
  variants.push(['nested class instance', { ...structuredClone(base), stdout: new OutputStream() }]);
  variants.push(['nested array with props', { ...structuredClone(base), stdout: Object.assign([], { text: 'ok', truncated: false }) }]);
  const symbolStream = { text: 'ok', truncated: false };
  symbolStream[Symbol('extra')] = true;
  variants.push(['nested symbol key', { ...structuredClone(base), stdout: symbolStream }]);
  const hiddenStream = { text: 'ok', truncated: false };
  Object.defineProperty(hiddenStream, 'hidden', { value: true, enumerable: false });
  variants.push(['nested non-enumerable key', { ...structuredClone(base), stdout: hiddenStream }]);
  variants.push(['nested unknown key', { ...structuredClone(base), stdout: { text: 'ok', truncated: false, extra: true } }]);

  const sandboxAccessor = structuredClone(base);
  Object.defineProperty(sandboxAccessor, 'sandbox', {
    enumerable: true, get() { getterCalls++; return { mode: 'workspace-write', denied: false }; },
  });
  variants.push(['sandbox accessor', sandboxAccessor]);
  const stoppedAccessor = structuredClone(base);
  Object.defineProperty(stoppedAccessor, 'stopped', {
    enumerable: true, get() { getterCalls++; return 'backgrounded'; },
  });
  variants.push(['stopped accessor', stoppedAccessor]);

  const customProtoDto = Object.assign(Object.create({ kind: 'foreground' }), structuredClone(base));
  variants.push(['top custom prototype', customProtoDto]);
  class RawDto { constructor() { Object.assign(this, structuredClone(base)); } }
  variants.push(['top class instance', new RawDto()]);
  const symbolDto = structuredClone(base);
  symbolDto[Symbol('extra')] = true;
  variants.push(['top symbol key', symbolDto]);
  const hiddenDto = structuredClone(base);
  Object.defineProperty(hiddenDto, 'hidden', { value: true, enumerable: false });
  variants.push(['top non-enumerable key', hiddenDto]);
  variants.push(['top unknown key', { ...structuredClone(base), extra: true }]);

  for (const native of ['bash', 'pwsh']) {
    for (const [label, value] of variants) {
      const normalized = normalizeToolResult('Bash', { command: 'echo ok' }, value, native);
      assert.deepEqual(Object.keys(normalized), ['value'], native + ' ' + label + ' direct wrapper');
      assert.equal(normalized.value, value, native + ' ' + label + ' direct keeps exact raw value');
      const event = pre(execFor(native, { command: 'echo ok' }), { isError: false, value });
      assert.deepEqual(Object.keys(event.tool.result), ['value'], native + ' ' + label + ' event wrapper');
      assert.equal(event.tool.result.value, value, native + ' ' + label + ' event keeps exact raw value');
    }
  }
  assert.equal(getterCalls, 0, 'native DTO accessors are never executed');
  assert.deepEqual(base, snapshot, 'honest base fixture remains unchanged');

  // Honest null-prototype and frozen records are still accepted for both producers.
  const nullStream = Object.assign(Object.create(null), { text: 'ok', truncated: false });
  const nullDto = Object.assign(Object.create(null), { ...structuredClone(base), stdout: nullStream });
  const frozen = Object.freeze({
    ...structuredClone(base),
    stdout: Object.freeze({ text: 'ok', truncated: false }),
    stderr: Object.freeze({ text: '', truncated: false }),
  });
  for (const native of ['bash', 'pwsh']) {
    assert.deepEqual(normalizeToolResult('Bash', {}, nullDto, native), { stdout: 'ok', stderr: '', interrupted: false });
    assert.deepEqual(normalizeToolResult('Bash', {}, frozen, native), { stdout: 'ok', stderr: '', interrupted: false });
  }

  // Proxy trap failures fail closed to the untouched raw value without throwing.
  for (const trap of ['getPrototypeOf', 'ownKeys', 'getOwnPropertyDescriptor']) {
    const hostile = new Proxy(structuredClone(base), { [trap]() { throw new Error(trap + ' trap'); } });
    for (const native of ['bash', 'pwsh']) {
      const normalized = normalizeToolResult('Bash', { command: 'echo ok' }, hostile, native);
      assert.deepEqual(Object.keys(normalized), ['value']);
      assert.equal(normalized.value, hostile);
      const event = pre(execFor(native, { command: 'echo ok' }), { isError: false, value: hostile });
      assert.deepEqual(Object.keys(event.tool.result), ['value']);
      assert.equal(event.tool.result.value, hostile);
    }
  }
  assert.equal(getterCalls, 0);
});

const PROJECT_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..', '..');

// ─── Round-9 cold lane: real worker task lifecycle consequences ───────────────
// The PostToolUse task_lifecycle_gate reads tool_response.task.id on TaskCreate.
// These tests pass the installed rc.4 flat TaskView through the real adapter
// event builder and a real Python HarnessWorker; the pinned hook writes the
// journal, so the assertions are about its observable output, not a mock.

function startTaskLifecycleWorker(t, { tasks = {} } = {}) {
  const tmpBase = fs.existsSync('/private/tmp') ? '/private/tmp' : os.tmpdir();
  const root = fs.mkdtempSync(path.join(tmpBase, 'ptsl-'));
  const project = fs.mkdtempSync(path.join(tmpBase, 'ptsp-'));
  const stateRoot = path.join(root, 'state');
  const rawSid = 'session-task-proj-0001';
  const sid = 'task-proj-0001';
  const team = 'session-taskproj';
  const contextDir = path.join(stateRoot, 'pact-sessions', path.basename(project), sid);
  fs.mkdirSync(contextDir, { recursive: true });
  fs.writeFileSync(path.join(contextDir, 'pact-session-context.json'), JSON.stringify({
    team_name: team, session_id: sid, project_dir: project,
  }));
  fs.mkdirSync(path.join(stateRoot, 'teams', team), { recursive: true });
  fs.writeFileSync(path.join(stateRoot, 'teams', team, 'config.json'), JSON.stringify({
    name: team,
    leadSessionId: sid,
    members: [{ name: 'lead', agentType: 'pact-orchestrator' }],
  }));
  const taskDir = path.join(stateRoot, 'tasks', team);
  fs.mkdirSync(taskDir, { recursive: true });
  for (const [name, value] of Object.entries(tasks)) {
    fs.writeFileSync(path.join(taskDir, name), JSON.stringify(value));
  }
  const worker = new HarnessWorker({
    python: process.env.PACT_TEST_PYTHON || 'python3',
    pluginRoot: path.join(PROJECT_ROOT, 'vendor', 'pact-plugin', 'pact-plugin'),
    stateRoot,
    env: {
      ...process.env,
      PYTHONPATH: path.join(PROJECT_ROOT, 'python', 'src'),
      PACT_PLUGIN_ROOT: path.join(PROJECT_ROOT, 'vendor', 'pact-plugin', 'pact-plugin'),
    },
    timeoutMs: 60000,
  });
  t.after(async () => {
    await worker.stop();
    fs.rmSync(root, { recursive: true, force: true });
    fs.rmSync(project, { recursive: true, force: true });
  });
  const agent = { session: { id: rawSid, header: { cwd: project } }, name: 'lead' };
  const journalPath = path.join(contextDir, 'session-journal.jsonl');
  const readJournal = () => (fs.existsSync(journalPath)
    ? fs.readFileSync(journalPath, 'utf8').trim().split('\n').filter(Boolean).map((line) => JSON.parse(line))
    : []);
  return { worker, agent, readJournal, team };
}

test('real_worker_task_create_projects_installed_flat_view_and_journals_task_created', async (t) => {
  const fx = startTaskLifecycleWorker(t);
  const flat = {
    id: 'task-77', revision: 1, subject: 'Ship bridge', description: 'Verify projection',
    status: 'pending', blockedBy: [], writeScopes: [], ready: true, writeScopeWarnings: [],
  };
  const ev = events.toolEvent('tool.post', {
    callId: 'call-create-1', name: 'team_task_create',
    arguments: { subject: flat.subject, description: flat.description }, agent: fx.agent,
  }, ctx, { isError: false, value: flat });
  assert.deepEqual(ev.tool.result, { task: { ...flat } }, 'hook-facing result is the canonical {task} projection');
  const out = await fx.worker.evaluate(ev);
  assert.equal(out.v, 1);
  assert.equal(out.meta.event, 'tool.post');
  assert.equal(out.meta.hook, 'task_lifecycle_gate', 'the pinned task lifecycle gate actually ran');
  let journal = fx.readJournal();
  const created = journal.filter((e) => e.type === 'task_created');
  assert.equal(created.length, 1);
  assert.equal(created[0].task_id, 'task-77');
  assert.equal(created[0].subject, 'Ship bridge');
  assert.ok(journal.some((e) => e.type === 'lifecycle_decision' && e.tool_name === 'TaskCreate' && e.verdict === 'allow'));

  // Fail-closed control: a malformed native result stays wrapped and the pinned
  // hook must not journal a fabricated task_created id.
  const malformed = { id: 'task-78', subject: 'Incomplete flat view' };
  const bad = events.toolEvent('tool.post', {
    callId: 'call-create-2', name: 'team_task_create',
    arguments: { subject: 'Bad', description: 'Bad' }, agent: fx.agent,
  }, ctx, { isError: false, value: malformed });
  assert.deepEqual(Object.keys(bad.tool.result), ['value']);
  assert.equal(bad.tool.result.value, malformed);
  const badOut = await fx.worker.evaluate(bad);
  assert.equal(badOut.meta.hook, 'task_lifecycle_gate');
  journal = fx.readJournal();
  assert.equal(journal.filter((e) => e.type === 'task_created').length, 1, 'no task_created for the wrapped malformed result');
  assert.ok(!journal.some((e) => e.task_id === 'task-78' || e.task_id === '78'));
});

test('real_worker_task_update_keeps_honest_wrapper_and_pinned_disk_metadata_fallback', async (t) => {
  const diskMetadata = { handoff: { produced: 123, other: 'disk-marker' } };
  const fx = startTaskLifecycleWorker(t, {
    tasks: {
      '77.json': {
        id: '77', subject: 'Beta task', description: 'Work', status: 'completed',
        owner: 'coder-x', blockedBy: [], metadata: diskMetadata,
      },
    },
  });
  // Installed rc.4 team_task_update returns this same flat TaskView; it carries
  // no metadata, updatedFields or statusChange. Inventing any of those would
  // misreport what changed and shadow the pinned hook's intentional disk read.
  const flat = {
    id: '77', revision: 2, subject: 'Beta task', description: 'Work', status: 'completed',
    blockedBy: [], writeScopes: [], ready: false, writeScopeWarnings: [], owner: 'coder-x',
  };
  const ev = events.toolEvent('tool.post', {
    callId: 'call-update-1', name: 'team_task_update',
    arguments: { task_id: '77', expected_revision: 1, action: 'complete' }, agent: fx.agent,
  }, ctx, { isError: false, value: flat });
  assert.equal(ev.tool.canonical, 'TaskUpdate');
  assert.equal(ev.tool.input.taskId, '77');
  assert.equal(ev.tool.input.status, 'completed');
  assert.deepEqual(ev.tool.result, { value: flat }, 'TaskUpdate stays honestly wrapped, not presented as {task}');
  assert.equal('updatedFields' in ev.tool.result, false);
  assert.equal('statusChange' in ev.tool.result, false);
  const out = await fx.worker.evaluate(ev);
  assert.equal(out.v, 1);
  assert.equal(out.meta.hook, 'task_lifecycle_gate');
  assert.ok(out.directives.some((d) => d.kind === 'inject'
    && d.gate === 'task_lifecycle_gate'
    && /Task 77 metadata\.handoff missing required fields: decisions, uncertainty, integration, open_questions/.test(d.text)),
  'pinned completion advisory derived from on-disk task metadata');
  const journal = fx.readJournal();
  assert.equal(journal.filter((e) => e.type === 'task_created').length, 0);
  const handoff = journal.find((e) => e.type === 'agent_handoff' && e.task_id === '77');
  assert.ok(handoff, 'lead-side handoff event came from the disk record');
  assert.deepEqual(handoff.handoff, diskMetadata.handoff, 'disk metadata survived; no empty projected task shadowed it');
  assert.equal(handoff.agent, 'coder-x');
  const decision = journal.find((e) => e.type === 'lifecycle_decision' && e.tool_name === 'TaskUpdate');
  assert.ok(decision);
  assert.equal(decision.verdict, 'advisory');
  assert.deepEqual(decision.rules, ['handoff_schema_invalid_at_completion']);
});

test('ask_user_question_nested_index_accessors_fail_closed_before_any_getter_runs', () => {
  let getterCalls = 0;
  const commandOption = { label: 'Yes', description: 'Run `gh pr merge 42`' };
  const accessorArray = (value) => {
    const array = new Array(1);
    Object.defineProperty(array, '0', {
      enumerable: true, configurable: true,
      get() { getterCalls++; return value; },
    });
    return array;
  };
  const accessorRecord = (base, key, value) => {
    const record = { ...base };
    delete record[key];
    Object.defineProperty(record, key, {
      enumerable: true, configurable: true,
      get() { getterCalls++; return value; },
    });
    return record;
  };
  const question = { id: 'q', question: 'Approve the merge?', options: [commandOption] };
  const cases = [
    ['questions index getter', { questions: accessorArray(question) }],
    ['options index getter', { questions: [{ id: 'q', question: 'Approve the merge?', options: accessorArray(commandOption) }] }],
    ['question id getter', { questions: [accessorRecord({ question: 'Approve the merge?', options: [commandOption] }, 'id', 'q')] }],
    ['question mode getter', { questions: [accessorRecord({ id: 'q', question: 'Approve the merge?', options: [commandOption] }, 'multi_select', false)] }],
    ['option label getter', { questions: [{ id: 'q', question: 'Approve the merge?', options: [accessorRecord({ description: 'Run `gh pr merge 42`' }, 'label', 'Yes')] }] }],
  ];
  for (const [label, rawArgs] of cases) {
    assert.deepEqual(normalizeArguments('AskUserQuestion', rawArgs, 'ask_user_question'), {}, label + ' produces safe empty hook-facing args');
    const exec = execFor('ask_user_question', rawArgs);
    const event = pre(exec, {});
    assert.equal(event.tool.canonical, 'AskUserQuestion');
    assert.deepEqual(event.tool.input, {}, label + ' reaches tool.pre as a no-question record');
    assert.strictEqual(exec.arguments, rawArgs, label + ' leaves native model-facing args untouched');
    const postEvent = events.toolEvent('tool.post', exec, ctx, { isError: false, value: { answers: [{ id: 'q', selected: ['Yes'] }] } });
    assert.deepEqual(postEvent.tool.result, { value: { answers: [{ id: 'q', selected: ['Yes'] }] } }, label + ' produces no answers from a malformed input bundle');
  }
  assert.equal(getterCalls, 0, 'no nested array or record accessor was invoked');
});

test('ask_user_question_answers_selected_index_accessor_toggling_yes_is_never_invoked_and_never_mints', () => {
  let getterCalls = 0;
  const question = {
    id: 'q-admin', question: 'Approve the admin merge?',
    options: [
      { label: 'Yes', description: 'Run `gh pr merge 42 --admin`' },
      { label: 'No', description: 'Do not merge' },
    ],
  };
  const selected = new Array(1);
  Object.defineProperty(selected, '0', {
    enumerable: true, configurable: true,
    get() { getterCalls++; return getterCalls === 1 ? 'No' : 'Yes'; },
  });
  const rawValue = { answers: [{ id: question.id, selected }] };
  const direct = normalizeToolResult('AskUserQuestion', { questions: [question] }, rawValue, 'ask_user_question');
  assert.deepEqual(direct, { value: rawValue });
  assert.strictEqual(direct.value, rawValue);
  assert.equal(Object.hasOwn(direct, 'answers'), false);
  assert.equal(getterCalls, 0, 'direct normalization never reads selected[0]');
  const exec = execFor('ask_user_question', { questions: [question] });
  const event = events.toolEvent('tool.post', exec, ctx, { isError: false, value: rawValue });
  assert.deepEqual(event.tool.result, { value: rawValue });
  assert.strictEqual(event.tool.result.value, rawValue);
  assert.equal(getterCalls, 0, 'tool.post never reads selected[0]');
  // The adapter returned the original value untouched. Replace the accessor
  // with plain data (without invoking it) only so the pinned-hook boundary can
  // serialize the honest wrapper; even a native Yes inside {value:...} mints nothing.
  Object.defineProperty(selected, '0', { value: 'Yes', enumerable: true, writable: true, configurable: true });
  assert.equal(getterCalls, 0);
  const frame = {
    hook_event_name: 'PostToolUse', tool_name: 'AskUserQuestion',
    tool_input: event.tool.input, tool_response: event.tool.result, cwd: '/tmp/project',
  };
  const [hookEvent] = runPinnedMergeGuardPost([[frame]])[0];
  assert.equal(hookEvent.code, 0, hookEvent.stderr);
  assert.equal(hookEvent.activeTokens.length, 0, 'pinned merge_guard_post mints zero tokens from the raw wrapper');
  assert.equal(hookEvent.consumedTokens.length, 0);
  assert.equal(hookEvent.stdout.includes('an approval was recorded for'), false);
  assert.equal(getterCalls, 0);
});

test('ask_user_question_throwing_nested_getters_never_escape_pre_or_post', () => {
  let getterCalls = 0;
  const option = { label: 'Yes', description: 'Run `gh pr merge 42 --admin`' };
  const question = { id: 'q', question: 'Approve the admin merge?', options: [option] };
  const answer = { id: 'q', selected: ['Yes'] };
  const throwingArray = (value) => {
    const array = new Array(1);
    Object.defineProperty(array, '0', {
      enumerable: true, configurable: true,
      get() { getterCalls++; throw new Error('nested array getter exploded'); },
    });
    return array;
  };
  const throwingRecord = (base, key) => {
    const record = { ...base };
    delete record[key];
    Object.defineProperty(record, key, {
      enumerable: true, configurable: true,
      get() { getterCalls++; throw new Error('nested record getter exploded'); },
    });
    return record;
  };
  const preCases = [
    ['questions index getter throws', { questions: throwingArray(question) }],
    ['question id getter throws', { questions: [throwingRecord({ question: question.question, options: [option] }, 'id')] }],
    ['question mode getter throws', { questions: [throwingRecord({ id: 'q', question: question.question, options: [option] }, 'multi_select')] }],
    ['question options getter throws', { questions: [throwingRecord({ id: 'q', question: question.question }, 'options')] }],
    ['options index getter throws', { questions: [{ id: 'q', question: question.question, options: throwingArray(option) }] }],
    ['option label getter throws', { questions: [{ id: 'q', question: question.question, options: [throwingRecord({ description: 'Run it' }, 'label')] }] }],
  ];
  for (const [label, rawArgs] of preCases) {
    let normalized;
    assert.doesNotThrow(() => { normalized = normalizeArguments('AskUserQuestion', rawArgs, 'ask_user_question'); }, label + ' normalizeArguments');
    assert.deepEqual(normalized, {}, label + ' fails closed');
    let event;
    assert.doesNotThrow(() => { event = events.toolEvent('tool.pre', execFor('ask_user_question', rawArgs), ctx, {}); }, label + ' tool.pre');
    assert.deepEqual(event.tool.input, {}, label + ' reaches tool.pre as no-question input');
    assert.doesNotThrow(() => {
      event = events.toolEvent('tool.post', execFor('ask_user_question', rawArgs), ctx, { isError: false, value: { answers: [answer] } });
    }, label + ' tool.post');
    assert.equal(Object.hasOwn(event.tool.result, 'answers'), false, label + ' never fabricates answers');
    assert.doesNotThrow(() => normalizeToolResult('AskUserQuestion', rawArgs, { answers: [answer] }, 'ask_user_question'), label + ' direct post');
  }
  const postCases = [
    ['answers index getter throws', { answers: throwingArray(answer) }],
    ['answer id getter throws', { answers: [throwingRecord({ selected: ['Yes'] }, 'id')] }],
    ['answer selected getter throws', { answers: [throwingRecord({ id: 'q' }, 'selected')] }],
    ['answer custom getter throws', { answers: [throwingRecord({ id: 'q', selected: ['Yes'] }, 'custom')] }],
    ['selected index getter throws', { answers: [{ id: 'q', selected: throwingArray('Yes') }] }],
  ];
  for (const [label, rawValue] of postCases) {
    let normalized;
    assert.doesNotThrow(() => { normalized = normalizeToolResult('AskUserQuestion', { questions: [question] }, rawValue, 'ask_user_question'); }, label + ' normalizeToolResult');
    assert.deepEqual(normalized, { value: rawValue }, label + ' returns only the raw wrapper');
    assert.strictEqual(normalized.value, rawValue);
    let event;
    assert.doesNotThrow(() => {
      event = events.toolEvent('tool.post', execFor('ask_user_question', { questions: [question] }), ctx, { isError: false, value: rawValue });
    }, label + ' tool.post');
    assert.deepEqual(event.tool.result, { value: rawValue }, label + ' tool.post result stays raw-safe');
    assert.strictEqual(event.tool.result.value, rawValue);
  }
  assert.equal(getterCalls, 0, 'no nested throwing getter was invoked');
});

test('ask_user_question_nested_arrays_reject_proxy_exotic_sparse_extra_symbol_and_accessor_shapes', () => {
  let sideEffects = 0;
  const option = { label: 'Yes', description: 'Run `gh pr merge 42`' };
  const question = { id: 'q', question: 'Approve the merge?', options: [option] };
  const validAnswer = { id: 'q', selected: ['Yes'] };
  const hostileArrays = (element) => [
    ['proxy', new Proxy([element], {
      get(target, key, receiver) { sideEffects++; return Reflect.get(target, key, receiver); },
      ownKeys(target) { sideEffects++; return Reflect.ownKeys(target); },
      getOwnPropertyDescriptor(target, key) { sideEffects++; return Reflect.getOwnPropertyDescriptor(target, key); },
    })],
    ['custom prototype', (() => { const array = [element]; Object.setPrototypeOf(array, {}); return array; })()],
    ['sparse hole', new Array(1)],
    ['extra property', (() => { const array = [element]; array.extra = true; return array; })()],
    ['symbol key', (() => { const array = [element]; array[Symbol('extra')] = true; return array; })()],
    ['accessor index', (() => {
      const array = new Array(1);
      Object.defineProperty(array, '0', { enumerable: true, configurable: true, get() { sideEffects++; return element; } });
      return array;
    })()],
    ['non-enumerable index', (() => {
      const array = [];
      Object.defineProperty(array, '0', { value: element, enumerable: false, writable: true, configurable: true });
      return array;
    })()],
  ];
  for (const [shape, hostile] of hostileArrays(question)) {
    const rawArgs = { questions: hostile };
    assert.deepEqual(normalizeArguments('AskUserQuestion', rawArgs, 'ask_user_question'), {}, 'questions ' + shape + ' fails closed');
    const event = pre(execFor('ask_user_question', rawArgs), {});
    assert.deepEqual(event.tool.input, {}, 'questions ' + shape + ' tool.pre empty');
    const rawValue = { answers: [validAnswer] };
    assert.deepEqual(normalizeToolResult('AskUserQuestion', rawArgs, rawValue, 'ask_user_question'), { value: rawValue }, 'questions ' + shape + ' raw wrapper');
  }
  for (const [shape, hostile] of hostileArrays(option)) {
    const rawArgs = { questions: [{ id: 'q', question: 'Approve the merge?', options: hostile }] };
    assert.deepEqual(normalizeArguments('AskUserQuestion', rawArgs, 'ask_user_question'), {}, 'options ' + shape + ' fails closed');
    const event = pre(execFor('ask_user_question', rawArgs), {});
    assert.deepEqual(event.tool.input, {}, 'options ' + shape + ' tool.pre empty');
    const rawValue = { answers: [validAnswer] };
    assert.deepEqual(normalizeToolResult('AskUserQuestion', rawArgs, rawValue, 'ask_user_question'), { value: rawValue }, 'options ' + shape + ' raw wrapper');
  }
  for (const [shape, hostile] of hostileArrays(validAnswer)) {
    const rawValue = { answers: hostile };
    assert.deepEqual(normalizeToolResult('AskUserQuestion', { questions: [question] }, rawValue, 'ask_user_question'), { value: rawValue }, 'answers ' + shape + ' raw wrapper');
    const event = events.toolEvent('tool.post', execFor('ask_user_question', { questions: [question] }), ctx, { isError: false, value: rawValue });
    assert.deepEqual(event.tool.result, { value: rawValue }, 'answers ' + shape + ' tool.post raw wrapper');
  }
  for (const [shape, hostile] of hostileArrays('Yes')) {
    const rawValue = { answers: [{ id: 'q', selected: hostile }] };
    assert.deepEqual(normalizeToolResult('AskUserQuestion', { questions: [question] }, rawValue, 'ask_user_question'), { value: rawValue }, 'selected ' + shape + ' raw wrapper');
  }
  assert.equal(sideEffects, 0, 'proxy traps and accessors never ran');
});

test('ask_user_question_plain_json_controls_keep_frozen_null_proto_and_pinned_mint_or_no_mint_truthful', () => {
  const offered = [
    { label: 'Yes, merge', description: 'Run `gh pr merge 42`' },
    { label: 'No', description: 'Do not merge' },
  ];
  const frozenOptions = Object.freeze(offered.map((item) => Object.freeze({ ...item })));
  const frozenQuestion = Object.freeze({ id: 'q-frozen', question: 'Frozen merge?', options: frozenOptions });
  const frozenArgs = Object.freeze({ questions: Object.freeze([frozenQuestion]) });
  const frozenProjected = normalizeArguments('AskUserQuestion', frozenArgs, 'ask_user_question');
  assert.equal(frozenProjected.questions[0].question, 'Frozen merge?');
  assert.equal(frozenProjected.questions[0].multiSelect, false);
  assert.deepEqual(frozenProjected.questions[0].options, offered);
  const frozenValue = Object.freeze({ answers: Object.freeze([Object.freeze({ id: 'q-frozen', selected: Object.freeze(['Yes, merge']) })]) });
  assert.deepEqual(normalizeToolResult('AskUserQuestion', frozenArgs, frozenValue, 'ask_user_question'), { answers: { 'Frozen merge?': 'Yes, merge' } });
  assert.deepEqual(frozenArgs, { questions: [{ id: 'q-frozen', question: 'Frozen merge?', options: offered }] }, 'frozen raw args unchanged');
  const nullProtoOptions = [{ label: 'Yes', description: 'Safe' }];
  Object.setPrototypeOf(nullProtoOptions, null);
  const nullProtoQuestions = [{ id: 'q-null-proto', question: 'Null proto?', options: nullProtoOptions }];
  Object.setPrototypeOf(nullProtoQuestions, null);
  const nullProtoArgs = { questions: nullProtoQuestions };
  const nullProtoProjected = normalizeArguments('AskUserQuestion', nullProtoArgs, 'ask_user_question');
  assert.equal(Object.getPrototypeOf(nullProtoProjected.questions), Array.prototype);
  assert.equal(Object.getPrototypeOf(nullProtoProjected.questions[0].options), Array.prototype);
  assert.deepEqual(nullProtoProjected.questions[0].options, [{ label: 'Yes', description: 'Safe' }]);
  assert.deepEqual(normalizeToolResult('AskUserQuestion', nullProtoArgs, { answers: [{ id: 'q-null-proto', selected: ['Yes'] }] }, 'ask_user_question'), { answers: { 'Null proto?': 'Yes' } });

  const normalizedAsk = (question, answer) => {
    const rawArgs = { questions: [question] };
    const rawValue = { answers: [answer] };
    const preEvent = events.toolEvent('tool.pre', execFor('ask_user_question', rawArgs), ctx, {});
    const postEvent = events.toolEvent('tool.post', execFor('ask_user_question', rawArgs), ctx, { isError: false, value: rawValue });
    assert.ok(postEvent.tool.result.answers && typeof postEvent.tool.result.answers[question.question] === 'string');
    return {
      normalized: postEvent.tool.result.answers[question.question],
      frame: { hook_event_name: 'PostToolUse', tool_name: 'AskUserQuestion', tool_input: preEvent.tool.input, tool_response: postEvent.tool.result, cwd: '/tmp/project' },
    };
  };
  const bashPreFrame = (command) => ({ hook_event_name: 'PreToolUse', tool_name: 'Bash', tool_input: { command }, cwd: '/tmp/project' });
  const clickQuestion = { id: 'q-click', question: 'Merge PR #42?', options: offered };
  const click = normalizedAsk(clickQuestion, { id: 'q-click', selected: ['Yes, merge'] });
  assert.equal(click.normalized, 'Yes, merge');
  const multiQuestion = { id: 'q-multi', question: 'Pick merge modes?', multi_select: true, options: offered };
  const multi = normalizedAsk(multiQuestion, { id: 'q-multi', selected: ['Yes, merge'] });
  assert.equal(multi.normalized, '[PACT selected] Yes, merge');
  const customQuestion = { id: 'q-custom', question: 'Need admin merge?', options: offered };
  const custom = normalizedAsk(customQuestion, { id: 'q-custom', selected: [], custom: 'please merge with admin after checks' });
  assert.equal(custom.normalized, '[PACT custom answer] please merge with admin after checks');
  const mixed = normalizedAsk({ ...customQuestion, id: 'q-mixed', question: 'Merge with caveat?' }, { id: 'q-mixed', selected: ['Yes, merge'], custom: 'only after CI is green' });
  assert.equal(mixed.normalized, '[PACT selected] Yes, merge; [PACT custom answer] only after CI is green');
  const duplicateQuestion = { id: 'q-dup', question: 'Cancel which action?', options: [
    { label: 'Cancel', description: 'Run `gh pr merge 42`' },
    { label: 'Cancel', description: 'Do not merge' },
  ] };
  const duplicate = normalizedAsk(duplicateQuestion, { id: 'q-dup', selected: ['Cancel'] });
  assert.equal(duplicate.normalized, '[PACT selected] Cancel');
  assert.equal(duplicateQuestion.options.some((item) => item.label === duplicate.normalized), false);
  const recommendedQuestion = { id: 'q-rec', question: 'Ship release?', options: [
    { label: 'Ship (Recommended)', description: 'Run `gh pr merge 42`' },
    { label: 'Cancel', description: 'Do not merge' },
  ] };
  const recommended = normalizedAsk(recommendedQuestion, { id: 'q-rec', selected: ['Ship'] });
  assert.equal(recommended.normalized, 'Ship (Recommended)');
  const collisionQuestion = { id: 'q-collision', question: 'Need admin?', multi_select: true, options: [
    { label: 'Need admin', description: 'Run `gh pr merge 42 --admin`' },
    { label: '[PACT selected] Need admin', description: 'Reserved label one' },
    { label: '[PACT selected] Need admin [collision 2]', description: 'Reserved label two' },
  ] };
  const collision = normalizedAsk(collisionQuestion, { id: 'q-collision', selected: ['Need admin'] });
  assert.equal(collision.normalized, '[PACT selected] Need admin [collision 3]');
  assert.equal(collisionQuestion.options.some((item) => item.label === collision.normalized), false);

  const positives = runPinnedMergeGuardSequence([
    [{ hook: 'post', frame: click.frame }, { hook: 'pre', frame: bashPreFrame('gh pr merge 42') }],
    [{ hook: 'post', frame: recommended.frame }, { hook: 'pre', frame: bashPreFrame('gh pr merge 42') }],
  ]);
  for (const [label, [postStep, preStep]] of [['ordinary single-select click', positives[0]], ['restored recommended click', positives[1]]]) {
    assert.equal(postStep.code, 0, label + ' post: ' + postStep.stderr);
    assert.equal(postStep.activeTokens.length, 1, label + ' mints one token');
    assert.equal(postStep.tokens.length, 1);
    assert.equal(postStep.tokens[0].context.operation_type, 'merge');
    assert.equal(postStep.tokens[0].context.pr_number, '42');
    assert.equal(preStep.code, 0, label + ' pre: ' + preStep.stderr);
    assert.equal(preStep.useMarkers.length, 1, label + ' consumes one bounded use');
    assert.equal(preStep.consumedTokens.length, 0);
  }
  const negativeCases = [
    ['multi-select single label', multi],
    ['custom-only answer', custom],
    ['selected plus custom', mixed],
    ['duplicate offered labels', duplicate],
    ['collision-safe tagged answer', collision],
  ];
  const runs = runPinnedMergeGuardPost(negativeCases.map(([, item]) => [item.frame]));
  for (const [index, [label]] of negativeCases.entries()) {
    const [hookEvent] = runs[index];
    assert.equal(hookEvent.code, 0, label + ': ' + hookEvent.stderr);
    assert.equal(hookEvent.activeTokens.length, 0, label + ' mints no token');
    assert.equal(hookEvent.consumedTokens.length, 0, label + ' consumes no token');
    assert.equal(hookEvent.stdout.includes('an approval was recorded for'), false, label + ' never announces an approval');
    const output = JSON.parse(hookEvent.stdout);
    const advisory = output.hookSpecificOutput?.additionalContext;
    if (typeof advisory === 'string') {
      assert.ok(advisory.startsWith('PACT merge-guard: no approval was recorded from this question'), label + ': ' + advisory);
    } else {
      assert.equal(output.suppressOutput, true, label + ' is silently refused without any approval');
    }
  }
});

test('ask_user_question_raw_answer_ids_must_be_unique_known_and_well_formed', () => {
  const offered = [
    { label: 'Yes, merge', description: 'Run `gh pr merge 42`' },
    { label: 'No', description: 'Do not merge' },
  ];
  const question = { id: 'q-merge', question: 'Merge PR #42?', options: offered };
  const questionSnapshot = structuredClone(question);
  const assertRawWrapper = (label, questions, rawValue) => {
    const before = structuredClone(rawValue);
    const out = normalizeToolResult('AskUserQuestion', { questions }, rawValue, 'ask_user_question');
    assert.deepEqual(out, { value: rawValue }, label + ' returns honest raw wrapper');
    assert.strictEqual(out.value, rawValue, label + ' preserves native value by reference');
    assert.equal(Object.hasOwn(out, 'answers'), false, label + ' has no hook-facing answers');
    assert.deepEqual(rawValue, before, label + ' leaves native raw value untouched');
    assert.deepEqual(question, questionSnapshot, label + ' leaves questions untouched');
  };
  const duplicateRows = [
    ['mixed then selected-only duplicate', [{ id: 'q-merge', selected: ['Yes, merge'], custom: 'only after CI' }, { id: 'q-merge', selected: ['Yes, merge'] }]],
    ['custom-only command then selected-only duplicate', [{ id: 'q-merge', selected: [], custom: 'Run gh pr merge 42 --admin' }, { id: 'q-merge', selected: ['Yes, merge'] }]],
    ['selected-only then mixed reverse order duplicate', [{ id: 'q-merge', selected: ['Yes, merge'] }, { id: 'q-merge', selected: ['Yes, merge'], custom: 'only after CI' }]],
    ['two selected-only duplicate rows', [{ id: 'q-merge', selected: ['Yes, merge'] }, { id: 'q-merge', selected: ['Yes, merge'] }]],
    ['skipped then answered duplicate rows', [{ id: 'q-merge', selected: [] }, { id: 'q-merge', selected: ['Yes, merge'] }]],
  ];
  for (const [label, answers] of duplicateRows) assertRawWrapper(label, [question], { answers });
  const malformedOrUnknownRows = [
    ['unknown answer id', [{ id: 'q-unknown', selected: ['Yes, merge'] }]],
    ['missing answer id', [{ selected: ['Yes, merge'] }]],
    ['empty answer id', [{ id: '', selected: ['Yes, merge'] }]],
    ['numeric answer id', [{ id: 42, selected: ['Yes, merge'] }]],
    ['null answer id', [{ id: null, selected: ['Yes, merge'] }]],
    ['null answer row', [null]],
    ['array answer row', [[]]],
    ['string answer row', ['q-merge']],
  ];
  for (const [label, answers] of malformedOrUnknownRows) assertRawWrapper(label, [question], { answers });
  let getterCalls = 0;
  const accessorAnswer = { selected: ['Yes, merge'] };
  Object.defineProperty(accessorAnswer, 'id', {
    enumerable: true, configurable: true,
    get() { getterCalls++; throw new Error('answer id getter must not run'); },
  });
  const accessorRaw = { answers: [accessorAnswer] };
  const accessorOut = normalizeToolResult('AskUserQuestion', { questions: [question] }, accessorRaw, 'ask_user_question');
  assert.deepEqual(Object.keys(accessorOut), ['value']);
  assert.strictEqual(accessorOut.value, accessorRaw);
  assert.equal(getterCalls, 0, 'malformed answer id getter never invoked');

  // Unanswered offered questions and explicit skip rows remain legal; only
  // duplicate, malformed or unknown raw answer identities fail the bundle.
  const other = {
    id: 'q-other', question: 'Optional cleanup?',
    options: [{ label: 'Yes', description: 'Just cleanup' }, { label: 'No', description: 'Skip cleanup' }],
  };
  assert.deepEqual(
    normalizeToolResult('AskUserQuestion', { questions: [other, question] }, { answers: [{ id: 'q-merge', selected: ['Yes, merge'] }] }, 'ask_user_question'),
    { answers: { 'Merge PR #42?': 'Yes, merge' } }, 'shorter answers array with an unanswered question is allowed');
  assert.deepEqual(
    normalizeToolResult('AskUserQuestion', { questions: [other, question] }, { answers: [{ id: 'q-other', selected: [] }, { id: 'q-merge', selected: ['Yes, merge'] }] }, 'ask_user_question'),
    { answers: { 'Merge PR #42?': 'Yes, merge' } }, 'explicitly skipped question stays unmapped while known distinct approval is preserved');
  assert.deepEqual(
    normalizeToolResult('AskUserQuestion', { questions: [other, question] }, { answers: [{ id: 'q-other', selected: ['Yes'] }, { id: 'q-merge', selected: ['Yes, merge'] }] }, 'ask_user_question'),
    { answers: { 'Optional cleanup?': 'Yes', 'Merge PR #42?': 'Yes, merge' } }, 'distinct known ids both project');
});

test('real_pinned_merge_guard_raw_answer_id_defects_mint_or_use_nothing_while_distinct_known_ids_approve', () => {
  const offered = [
    { label: 'Yes, merge', description: 'Run `gh pr merge 42`' },
    { label: 'No', description: 'Do not merge' },
  ];
  const question = { id: 'q-merge', question: 'Merge PR #42?', options: offered };
  const other = {
    id: 'q-other', question: 'Optional cleanup?',
    options: [{ label: 'Yes', description: 'Just cleanup' }, { label: 'No', description: 'Skip cleanup' }],
  };
  const askFrame = (questions, rawValue) => {
    const rawArgs = { questions };
    const rawSnapshot = structuredClone(rawValue);
    const preEvent = events.toolEvent('tool.pre', execFor('ask_user_question', rawArgs), ctx, {});
    const postEvent = events.toolEvent('tool.post', execFor('ask_user_question', rawArgs), ctx, { isError: false, value: rawValue });
    assert.deepEqual(rawValue, rawSnapshot, 'native AskUserQuestion value remains untouched');
    return {
      preEvent, postEvent,
      frame: { hook_event_name: 'PostToolUse', tool_name: 'AskUserQuestion', tool_input: preEvent.tool.input, tool_response: postEvent.tool.result, cwd: '/tmp/project' },
    };
  };
  const prepareRaw = (label, questions, rawValue) => {
    const prepared = askFrame(questions, rawValue);
    assert.deepEqual(Object.keys(prepared.postEvent.tool.result), ['value'], label + ' normalized result is only the raw wrapper');
    assert.strictEqual(prepared.postEvent.tool.result.value, rawValue, label + ' wrapper keeps the original native value');
    return prepared;
  };
  const defective = [
    ['duplicate mixed then selected-only overwrite', [{ id: 'q-merge', selected: ['Yes, merge'], custom: 'only after CI' }, { id: 'q-merge', selected: ['Yes, merge'] }]],
    ['duplicate selected-only then mixed reversed order', [{ id: 'q-merge', selected: ['Yes, merge'] }, { id: 'q-merge', selected: ['Yes, merge'], custom: 'only after CI' }]],
    ['duplicate custom command then selected-only overwrite', [{ id: 'q-merge', selected: [], custom: 'Run gh pr merge 42 --admin' }, { id: 'q-merge', selected: ['Yes, merge'] }]],
    ['duplicate skipped then selected-only', [{ id: 'q-merge', selected: [] }, { id: 'q-merge', selected: ['Yes, merge'] }]],
    ['unknown raw answer id', [{ id: 'q-unknown', selected: ['Yes, merge'] }]],
    ['missing raw answer id', [{ selected: ['Yes, merge'] }]],
    ['empty raw answer id', [{ id: '', selected: ['Yes, merge'] }]],
    ['numeric raw answer id', [{ id: 42, selected: ['Yes, merge'] }]],
  ];
  const preparedDefects = defective.map(([label, answers]) => [label, prepareRaw(label, [question], { answers })]);
  const skippedValue = { answers: [{ id: 'q-other', selected: [] }, { id: 'q-merge', selected: ['Yes, merge'] }] };
  const skippedPrepared = askFrame([other, question], skippedValue);
  assert.deepEqual(skippedPrepared.postEvent.tool.result, { answers: { 'Merge PR #42?': 'Yes, merge' } }, 'distinct known ids with explicit skip normalize');
  const shortValue = { answers: [{ id: 'q-merge', selected: ['Yes, merge'] }] };
  const shortPrepared = askFrame([other, question], shortValue);
  assert.deepEqual(shortPrepared.postEvent.tool.result, { answers: { 'Merge PR #42?': 'Yes, merge' } }, 'distinct known id with unanswered offered question normalizes');
  const bothValue = { answers: [{ id: 'q-other', selected: ['Yes'] }, { id: 'q-merge', selected: ['Yes, merge'] }] };
  const bothPrepared = askFrame([other, question], bothValue);
  assert.deepEqual(bothPrepared.postEvent.tool.result, { answers: { 'Optional cleanup?': 'Yes', 'Merge PR #42?': 'Yes, merge' } }, 'two distinct known answer ids normalize');
  const bashPreFrame = (command) => ({ hook_event_name: 'PreToolUse', tool_name: 'Bash', tool_input: { command }, cwd: '/tmp/project' });
  const cases = preparedDefects.map(([, item]) => [{ hook: 'post', frame: item.frame }, { hook: 'pre', frame: bashPreFrame('gh pr merge 42') }]);
  const positiveStart = cases.length;
  cases.push([{ hook: 'post', frame: skippedPrepared.frame }, { hook: 'pre', frame: bashPreFrame('gh pr merge 42') }]);
  cases.push([{ hook: 'post', frame: shortPrepared.frame }, { hook: 'pre', frame: bashPreFrame('gh pr merge 42') }]);
  cases.push([{ hook: 'post', frame: bothPrepared.frame }, { hook: 'pre', frame: bashPreFrame('gh pr merge 42') }]);
  const runs = runPinnedMergeGuardSequence(cases);
  for (const [index, [label]] of preparedDefects.entries()) {
    const [postStep, preStep] = runs[index];
    assert.equal(postStep.code, 0, label + ' post: ' + postStep.stderr);
    assert.equal(postStep.activeTokens.length, 0, label + ' mints zero tokens');
    assert.equal(postStep.consumedTokens.length, 0, label + ' consumes zero tokens');
    assert.equal(postStep.useMarkers.length, 0);
    assert.equal(postStep.stdout.includes('an approval was recorded for'), false, label + ' never records approval');
    assert.equal(preStep.activeTokens.length, 0, label + ' pre sees no active token');
    assert.equal(preStep.consumedTokens.length, 0, label + ' pre consumes no token');
    assert.equal(preStep.useMarkers.length, 0, label + ' pre records no token use');
    assert.notEqual(preStep.code, 0, label + ' unapproved destructive merge is not allowed');
    assert.equal(JSON.parse(preStep.stdout).hookSpecificOutput.permissionDecision, 'deny', label + ' pinned pre denies the unapproved merge');
  }
  for (let offset = 0; offset < 3; offset++) {
    const [postStep, preStep] = runs[positiveStart + offset];
    const label = ['explicit skip with distinct known ids', 'unanswered offered question with distinct known id', 'two distinct known ids'][offset];
    assert.equal(postStep.code, 0, label + ' post: ' + postStep.stderr);
    assert.equal(postStep.activeTokens.length, 1, label + ' mints exactly one approval token');
    assert.equal(postStep.tokens.length, 1);
    assert.equal(postStep.tokens[0].context.operation_type, 'merge');
    assert.equal(postStep.tokens[0].context.pr_number, '42');
    assert.equal(preStep.code, 0, label + ' pre: ' + preStep.stderr);
    assert.equal(preStep.useMarkers.length, 1, label + ' approved merge uses one bounded token use');
    assert.equal(preStep.consumedTokens.length, 0);
  }
});
