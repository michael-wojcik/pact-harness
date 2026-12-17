/** A05/A06/A07/A08 — normalization, alias plans and typed tool events (F-01/F-03/F-07/F-06). */
import assert from 'node:assert/strict';
import { test } from 'node:test';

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
  // Only native bash + canonical Bash qualify.
  for (const [canonical, native] of [['Bash', 'pwsh'], ['Bash', 'terminal_send'], ['Edit', 'bash'], ['Shell', 'bash']]) {
    assert.deepEqual(normalizeToolResult(canonical, {}, dto, native), { value: dto }, canonical + '/' + native);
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
  const value = { kind: 'foreground', viewport: 'done', sessionId: 't1' };
  assert.deepEqual(
    normalizeToolResult('Bash', { text: 'git status' }, value, 'terminal_send'),
    { stdout: 'done', stderr: '', interrupted: false },
  );
  assert.deepEqual(value, { kind: 'foreground', viewport: 'done', sessionId: 't1' });
  const event = pre(execFor('terminal_send', { sessionId: 't1', text: 'true' }), { value });
  assert.equal(event.tool.native, 'terminal_send');
  assert.equal(event.tool.input.command, 'true');
  assert.deepEqual(event.tool.result, { stdout: 'done', stderr: '', interrupted: false });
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
  for (const explicit of ['PACT:pin-memory', 'PACT:other', 'pinned-custom']) {
    const out = normalizeArguments('Skill', { name: 'pact-pin-memory', skill: explicit }, 'skill');
    assert.equal(out.skill, explicit);
    assert.equal(out.name, 'pact-pin-memory');
  }
  // Canonical Skill input and non-skill natives are never rewritten.
  assert.deepEqual(normalizeArguments('Skill', { name: 'pact-pin-memory' }, 'Skill'), { name: 'pact-pin-memory' });
  assert.deepEqual(normalizeArguments('Skill', { name: 'pact-pin-memory' }, undefined), { name: 'pact-pin-memory' });
  assert.deepEqual(normalizeArguments('Other', { name: 'pact-pin-memory' }, 'skill'), { name: 'pact-pin-memory' });
});

test('unrelated_skill_not_mapped', () => {
  for (const name of ['pact-memory', 'pact-bootstrap', 'pact-pin-memory-evil', 'PIN pact-pin-memory', '', undefined]) {
    const raw = { name };
    const out = normalizeArguments('Skill', raw, 'skill');
    assert.deepEqual(out, raw);
    assert.equal(Object.hasOwn(out, 'skill'), false);
  }
  const prompt = normalizeArguments('Skill', { name: 'pact-bootstrap', prompt: 'pact-pin-memory PACT:pin-memory' }, 'skill');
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
  const editArgs = { path: 'src/a.js', old_string: 'a', new_string: 'b' };
  const snapshot = structuredClone(editArgs);
  assert.deepEqual(normalizeArguments('Edit', editArgs, 'str_replace_editor'), {
    path: 'src/a.js', old_string: 'a', new_string: 'b', file_path: 'src/a.js',
  });
  assert.deepEqual(editArgs, snapshot);
  assert.deepEqual(normalizeArguments('Edit', { file_path: '/x', path: '/y' }, 'str_replace_editor'), {
    file_path: '/x', path: '/y',
  });
  const ev = pre(execFor('apply_patch', { patch: patch('*** Update File: src/a.js', '@@', '-a', '+b') }));
  assert.equal(ev.tool.canonical, 'Edit');
  assert.equal(ev.tool.native, 'apply_patch');
  assert.equal(ev.tool.input.file_path, 'src/a.js');
  assert.match(ev.tool.input.patch, /^\*\*\* Begin Patch/);
});

test('single_add_update_extracts_path', () => {
  const add = patch('*** Add File: src/new.js', '+one', '+two');
  assert.deepEqual(inspectPatchTargets('apply_patch', add), { kind: 'single', file_path: 'src/new.js', targetCount: 1 });
  assert.deepEqual(inspectPatchTargets('apply_patch', { patch: add }), { kind: 'single', file_path: 'src/new.js', targetCount: 1 });
  const update = patch('*** Update File: src/old.js', '@@ -1 +1 @@', '-one', '+two');
  assert.deepEqual(inspectPatchTargets('apply_patch', { patch: update }), { kind: 'single', file_path: 'src/old.js', targetCount: 1 });
  // Documented Update File EOF anchor belongs to the same single target.
  const anchored = patch('*** Update File: src/old.js', '@@', '-one', '+two', '*** End of File');
  assert.deepEqual(inspectPatchTargets('apply_patch', anchored), { kind: 'single', file_path: 'src/old.js', targetCount: 1 });
  assert.deepEqual(inspectPatchTargets('apply_patch', patch('*** End of File', '*** Add File: src/a.js', '+a')), { kind: 'limited', reason: 'ambiguous_headers', targetCount: 1 });
  assert.deepEqual(inspectPatchTargets('apply_patch', update.replace(/\n/g, '\r\n')), { kind: 'single', file_path: 'src/old.js', targetCount: 1 });
  const native = { patch: update, note: 'kept' };
  const normalized = normalizeArguments('Edit', native, 'apply_patch');
  assert.equal(normalized.file_path, 'src/old.js');
  assert.equal(normalized.patch, update);
  assert.equal(normalized.note, 'kept');
  assert.deepEqual(native, { patch: update, note: 'kept' });
  // An explicit hook-facing path is not overwritten.
  const explicit = normalizeArguments('Edit', { patch: update, file_path: '/explicit.js' }, 'apply_patch');
  assert.equal(explicit.file_path, '/explicit.js');
});

test('multi_file_never_picks_first', () => {
  const twoUpdates = patch('*** Update File: src/a.js', '-a', '+b', '*** Update File: src/c.js', '-c', '+d');
  const addUpdate = patch('*** Add File: src/a.js', '+a', '*** Update File: src/c.js', '-c', '+d');
  const twoAdds = patch('*** Add File: src/a.js', '+a', '*** Add File: src/c.js', '+c');
  for (const raw of [twoUpdates, addUpdate, twoAdds]) {
    const plan = inspectPatchTargets('apply_patch', { patch: raw });
    assert.equal(plan.kind, 'limited');
    assert.equal(plan.reason, 'multiple_targets');
    assert.equal(plan.targetCount, 2);
    assert.equal(Object.hasOwn(plan, 'file_path'), false);
    const normalized = normalizeArguments('Edit', { patch: raw }, 'apply_patch');
    assert.equal(Object.hasOwn(normalized, 'file_path'), false);
    assert.equal(normalized.patch, raw);
  }
});

test('move_rename_delete_limited', () => {
  const move = patch('*** Update File: src/a.js', '*** Move to: src/b.js', '@@', '-a', '+b');
  const rename = patch('*** Update File: src/a.js', '*** Rename: src/b.js', '@@', '-a', '+b');
  const copy = patch('*** Update File: src/a.js', '*** Copy to: src/b.js', '@@', '-a', '+b');
  for (const [raw, reason] of [[move, 'move_rename_or_copy_not_supported'], [rename, 'move_rename_or_copy_not_supported'], [copy, 'move_rename_or_copy_not_supported']]) {
    const plan = inspectPatchTargets('apply_patch', raw);
    assert.equal(plan.kind, 'limited');
    assert.equal(plan.reason, reason);
    assert.equal(Object.hasOwn(plan, 'file_path'), false);
    assert.equal(Object.hasOwn(normalizeArguments('Edit', { patch: raw }, 'apply_patch'), 'file_path'), false);
  }
  const del = patch('*** Delete File: src/gone.js', '-old');
  const delPlan = inspectPatchTargets('apply_patch', del);
  assert.equal(delPlan.kind, 'limited');
  assert.equal(delPlan.reason, 'delete_not_supported');
  assert.equal(Object.hasOwn(delPlan, 'file_path'), false);
  const deleteAndUpdate = patch('*** Delete File: src/a.js', '*** Update File: src/b.js', '-b', '+c');
  const combined = inspectPatchTargets('apply_patch', deleteAndUpdate);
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
    const plan = inspectPatchTargets('apply_patch', raw);
    assert.equal(plan.kind, 'limited', reason + ': ' + raw);
    assert.equal(plan.reason, reason, raw);
    assert.equal(Object.hasOwn(plan, 'file_path'), false);
    assert.ok(plan.targetCount >= 0 && plan.targetCount <= 2);
    assert.equal(Object.hasOwn(normalizeArguments('Edit', { patch: raw }, 'apply_patch'), 'file_path'), false);
  }
  for (const raw of [undefined, null, {}, { patch: 7 }, [], 12]) {
    assert.equal(inspectPatchTargets('apply_patch', raw).reason, 'unsupported_native_payload');
  }
  assert.equal(inspectPatchTargets('edit', patch('*** Add File: src/a.js', '+a')).reason, 'not_apply_patch');
  assert.equal(inspectPatchTargets('apply_patch', null).kind, 'limited');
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
  assert.equal(events.classifyToolFailureInterrupt({}, { error: { info: { code: 'TOOL_ABORTED_BEFORE_DISPATCH' } } }), true);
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
