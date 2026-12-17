/** A05/A06/A07/A08 — normalization, alias plans and typed tool events (F-01/F-03/F-07/F-06). */
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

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
  // Truncated streams are still a completed foreground success; optional installed fields are validated too.
  const rich = {
    kind: 'foreground', cwd: '/work', exitCode: 0, signal: null, timedOut: false, aborted: false,
    timeoutMs: 0, stopped: 'user',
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
  // Optional pwsh fields admitted by the installed producer: truncated/spilled
  // streams, stopped outcome string, and a strict sandbox without remote.
  const rich = {
    ...structuredClone(dto), stopped: 'user',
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
});

test('native_value_untouched', () => {
  const value = { stdout: 'sensitive', stderr: 'err', exitCode: 0, extra: { keep: true } };
  const exec = execFor('bash', { command: 'echo sensitive' });
  const argsSnapshot = structuredClone(exec.arguments);
  const event = pre(exec, { value });
  assert.deepEqual(event.tool.result, { stdout: 'sensitive', stderr: 'err', interrupted: false });
  assert.deepEqual(value, { stdout: 'sensitive', stderr: 'err', exitCode: 0, extra: { keep: true } });
  assert.deepEqual(exec.arguments, argsSnapshot);
  assert.equal(exec.arguments.command, 'echo sensitive');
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
  const ask = pre(execFor('ask_user_question', { questions: [{ id: 'q', question: 'Pick?' }] }),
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
  // answer, not mutate the result prototype and vanish from Object.keys.
  const input = { questions: [{ id: 'q-proto', question: '__proto__' }] };
  const value = { answers: [{ id: 'q-proto', selected: ['__proto__', 'safe'] }] };
  const answers = normalizeToolResult('AskUserQuestion', input, value, 'ask_user_question');
  assert.ok(answers && answers.answers, '__proto__ answer must produce an answers object');
  assert.equal(Object.getPrototypeOf(answers.answers), Object.prototype);
  assert.equal(Object.prototype.hasOwnProperty.call(answers.answers, '__proto__'), true);
  assert.equal(Object.getOwnPropertyDescriptor(answers.answers, '__proto__').enumerable, true);
  assert.equal(answers.answers.__proto__, '__proto__, safe');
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
  assert.equal(many.answers.__proto__, 'proto-yes');
  assert.equal(many.answers.constructor, 'ctor-yes');
  assert.equal(many.answers.toString, 'string-yes');
  assert.equal(many.answers['Pick one?'], 'normal-yes');
  assert.equal(({}).proto, undefined);
  const event = pre(execFor('ask_user_question', input), { value });
  assert.equal(event.tool.result.answers.__proto__, '__proto__, safe');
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
