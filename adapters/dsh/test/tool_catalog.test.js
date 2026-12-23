import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';

import {
  DISPATCH_CHANNELS,
  GATE_MODES,
  MATRIX_GATE_IDS,
  NATIVE_ASK_TOOLS,
  POLICY_RULES,
} from '../lib/decisions.js';
import { canonicalize } from '../lib/tools.js';

const here = path.dirname(new URL(import.meta.url).pathname);
const repoRoot = path.resolve(here, '..', '..', '..');
const matrixPath = path.join(repoRoot, 'docs', 'conformance', 'gate-matrix.json');
const catalogPath = path.join(here, '..', 'lib', 'tool-catalog.json');
const catalog = JSON.parse(fs.readFileSync(catalogPath, 'utf8'));

const CHANNELS = ['tool', 'dispatch', 'ptc-transport', 'bridge'];
const AVAILABILITIES = ['live', 'packaged', 'bridge'];
const EVIDENCE = ['witness', 'source', 'unverified'];
// runtime/vocabulary.py::MUTATING_TOOLS plus RunCode, the bridge's transport
// canonical (F9). A row may cover a canonical directly or list it as unsupported.
const MUTATING_CANONICALS = [
  'Agent', 'Edit', 'NotebookEdit', 'Write', 'Bash', 'TaskCreate', 'TaskUpdate', 'TaskStop', 'SendMessage',
  'RunCode',
];
// docs/conformance/gate-matrix.json rows plus the two P2 policy rules (§4).
const KNOWN_GATES = new Set([
  'merge_guard_pre', 'git_commit_check', 'bootstrap_gate', 'wait_filler_gate',
  'dispatch_gate', 'worktree_guard', 'pin_staleness_gate', 'pin_caps_gate',
  'task_claim_gate', 'handoff_ordering_gate', 'stop_background_gate',
  'validate_handoff', 'run_code_capability', 'native_dispatch',
]);

const rows = Array.isArray(catalog.tools) ? catalog.tools : [];
const rowsByNative = new Map(rows.map((row) => [row.native, row]));
const snapshotNames = catalog.snapshot?.tools ?? [];
const unsupported = catalog.unsupportedCanonical ?? [];

test('the catalog carries the declared schema and observation block', () => {
  assert.equal(catalog.schemaVersion, 1);
  assert.equal(typeof catalog.observed?.dshVersion, 'string');
  assert.equal(typeof catalog.observed?.profile, 'string');
  assert.match(String(catalog.observed?.at), /^\d{4}-\d{2}-\d{2}$/);
  // The observation block records the composition the snapshot came from: the
  // capture scope enum is what keeps a live claim from silently describing a
  // different profile (P6-0 §2.5).
  assert.ok(
    ['sdk-bindings', 'global', 'agent'].includes(catalog.observed?.captureScope),
    'captureScope is one of the documented scopes',
  );
  assert.ok(
    catalog.observed?.agentPreset === null || typeof catalog.observed?.agentPreset === 'string',
    'agentPreset is null (deployment-scoped) or a preset name',
  );
  assert.equal(typeof catalog.snapshot?.source, 'string');
  assert.ok(catalog.snapshot.source.length > 0);
});

test('the snapshot is the observed live list and every name is rowed', () => {
  assert.equal(snapshotNames.length, 52);
  assert.equal(new Set(snapshotNames).size, snapshotNames.length);
  const missing = snapshotNames.filter((native) => !rowsByNative.has(native));
  assert.deepEqual(missing, []);
});

test('every row is well formed and classified', () => {
  assert.ok(rows.length > snapshotNames.length, 'rows cover the packaged and bridge channels too');
  assert.equal(rowsByNative.size, rows.length, 'native names are unique');
  for (const row of rows) {
    assert.equal(typeof row.native, 'string', 'native is a string');
    assert.ok(row.native.length > 0);
    assert.ok(row.canonical === null || typeof row.canonical === 'string');
    assert.equal(typeof row.mutating, 'boolean');
    assert.ok(CHANNELS.includes(row.channel), row.native + ' channel ' + row.channel);
    assert.ok(AVAILABILITIES.includes(row.availability), row.native + ' availability');
    assert.ok(EVIDENCE.includes(row.evidence), row.native + ' evidence');
    assert.ok(Array.isArray(row.appliesTo) && row.appliesTo.includes('dsh'));
    assert.ok(row.policy === 'gated' || row.policy === 'exempt');
    if (row.policy === 'gated') {
      assert.ok(KNOWN_GATES.has(row.gate), row.native + ' declares unknown gate ' + row.gate);
    } else {
      assert.equal(row.gate, null, row.native + ' exempt row carries no gate');
      assert.equal(typeof row.reason, 'string', row.native + ' exempt row needs a reason');
      assert.ok(row.reason.trim().length > 0, row.native + ' exempt reason is empty');
    }
    if (row.mutating && row.canonical === null) {
      assert.ok(typeof row.reason === 'string' && row.reason.trim().length > 0,
        row.native + ' mutating row needs a canonical mapping or a declared reason');
    }
  }
});

test('the bridge-owned agent-memory append row is declared and scoped (G-52)', () => {
  const row = rowsByNative.get('pact_agent_memory_append');
  assert.ok(row, 'the host-process append tool is catalogued');
  assert.equal(row.canonical, null, 'it is a bridge tool, not a platform-tool mapping');
  assert.equal(row.mutating, true);
  assert.equal(row.channel, 'bridge');
  assert.equal(row.policy, 'exempt');
  assert.equal(row.gate, null);
  assert.equal(row.availability, 'bridge');
  assert.equal(row.evidence, 'source');
  assert.ok(row.appliesTo.includes('dsh'));
  assert.match(row.reason, /compat-#4/);
  assert.match(row.reason, /host-process/);
  assert.match(row.reason, /no shell or sandbox/);
  assert.match(row.reason, /no PACT gate models memory appends/);
});

test('a live row is observed in the snapshot, and every mutating canonical is covered', () => {
  const stray = rows
    .filter((row) => row.availability === 'live' && !snapshotNames.includes(row.native))
    .map((row) => row.native);
  assert.deepEqual(stray, []);

  const covered = new Set(rows.map((row) => row.canonical).filter(Boolean));
  for (const entry of unsupported) covered.add(entry.canonical);
  const unmapped = MUTATING_CANONICALS.filter((canonical) => !covered.has(canonical));
  assert.deepEqual(unmapped, []);
  for (const entry of unsupported) {
    assert.ok(Array.isArray(entry.appliesTo) && entry.appliesTo.length > 0);
    assert.ok(typeof entry.reason === 'string' && entry.reason.trim().length > 0);
  }
});

test('the runtime dispatch set is exactly the catalog channel:dispatch rows (A8)', () => {
  const declared = rows
    .filter((row) => row.channel === 'dispatch')
    .map((row) => row.native)
    .sort();
  assert.deepEqual(declared, [...DISPATCH_CHANNELS].sort());
});

test('the runtime native-ask set is exactly the catalog nativeAsk rows (G-16)', () => {
  const declared = rows
    .filter((row) => row.nativeAsk === true)
    .map((row) => row.native)
    .sort();
  assert.deepEqual(declared, [...NATIVE_ASK_TOOLS].sort(), 'no row without runtime rule');
  for (const name of declared) {
    assert.equal(rowsByNative.get(name)?.channel, 'tool', name + ' is a tool channel');
    assert.equal(rowsByNative.get(name)?.canonical !== null, true, name + ' has a canonical mapping');
    // A gated native-ask row would silently drop a gate's approval ask: the
    // host owns the ask, so the row must be exempt and gateless.
    assert.equal(rowsByNative.get(name)?.policy, 'exempt', name + ' is exempt');
    assert.equal(rowsByNative.get(name)?.gate, null, name + ' is gateless');
  }
});

test('the exit_plan_mode row declares the native plan-review surface honestly (P6-0)', () => {
  const row = rowsByNative.get('exit_plan_mode');
  assert.ok(row, 'the host plan-review tool is rowed');
  assert.equal(row.native, 'exit_plan_mode');
  assert.equal(row.canonical, 'ExitPlanMode');
  assert.equal(row.mutating, false);
  assert.equal(row.channel, 'tool');
  assert.equal(row.policy, 'exempt');
  assert.equal(row.gate, null);
  assert.deepEqual(row.appliesTo, ['dsh']);
  // An SDK-binding snapshot cannot witness a preset-scoped host tool, so the
  // row is packaged until a recorded agent-scope capture exists (design §2.1).
  assert.equal(row.availability, 'packaged');
  assert.equal(row.evidence, 'source');
  assert.equal(row.nativeAsk, true);
  assert.match(row.reason ?? '', /native plan review/);
  assert.match(row.reason ?? '', /G-16/);
});

test('the runtime gate-id list is bound to the in-tree gate matrix', (t) => {
  // MATRIX_GATE_IDS is a declared copy the P5 helper iterates; the matrix is
  // its single source of truth. A wheel-style checkout ships no docs tree, so
  // the binding is skipped there rather than failing on an absent file.
  if (!fs.existsSync(matrixPath)) {
    t.skip('docs/conformance/gate-matrix.json is absent from this checkout; binding not asserted');
    return;
  }
  const matrix = JSON.parse(fs.readFileSync(matrixPath, 'utf8'));
  const hookIds = (Array.isArray(matrix.rows) ? matrix.rows : [])
    .filter((row) => row.kind === 'hook')
    .map((row) => row.gate)
    .sort();
  assert.deepEqual([...MATRIX_GATE_IDS].sort(), hookIds);
});

test('the two policy rows are declared where the policy applies', () => {
  const runCode = rows.find((row) => row.native === 'run_code');
  assert.ok(runCode, 'run_code is rowed');
  assert.equal(runCode.channel, 'ptc-transport');
  assert.equal(runCode.canonical, 'RunCode');
  assert.equal(runCode.mutating, true);
  assert.equal(runCode.policy, 'gated');
  assert.equal(runCode.gate, POLICY_RULES.RUN_CODE);
  assert.ok(GATE_MODES.includes('enforce'));

  const dispatchRows = rows.filter((row) => row.channel === 'dispatch');
  for (const row of dispatchRows) {
    assert.equal(row.gate, POLICY_RULES.NATIVE_DISPATCH, row.native + ' names native_dispatch');
  }
});

test('packaged and bridge channels are declared as such', () => {
  assert.equal(rowsByNative.get('pact_agent')?.availability, 'bridge');
  assert.equal(rowsByNative.get('pact_task_metadata')?.availability, 'bridge');
  assert.equal(rowsByNative.get('pact_task_metadata')?.canonical, 'TaskUpdate');
  for (const native of ['office_render', 'office_convert', 'office_recalculate']) {
    assert.equal(rowsByNative.get(native)?.availability, 'packaged', native + ' is packaged');
  }
  // A10 as corrected by the updated §3: render is read-only/source, and the
  // convert/recalculate rows are exempt because no bridge canonical mapping
  // exists -- the frame carries the native name and the copy into place is a
  // gated Bash call. Their unverified state is still declared.
  assert.equal(rowsByNative.get('office_render')?.mutating, false);
  assert.equal(rowsByNative.get('office_render')?.evidence, 'source');
  for (const native of ['office_convert', 'office_recalculate']) {
    const row = rowsByNative.get(native);
    assert.equal(row?.evidence, 'unverified', native + ' carries its unverified state');
    assert.equal(row?.mutating, true, native + ' still writes a temp artifact');
    assert.equal(row?.canonical, null, native + ' has no bridge canonical mapping');
    assert.equal(row?.declaredOnly, true, native + ' is declarative classification only');
    assert.equal(row?.policy, 'exempt');
    assert.equal(row?.gate, null);
    assert.match(row?.reason ?? '', /gated Bash call/);
    // Runtime proof that no Write mapping exists: canonicalize passes the
    // native name through, so office_convert never masquerades as Write.
    assert.equal(canonicalize(native), native);
  }
});

test('send_message is declared exempt: no PACT gate refuses it', () => {
  const row = rowsByNative.get('send_message');
  assert.equal(row?.policy, 'exempt');
  assert.equal(row?.gate, null);
  assert.equal(row?.canonical, 'SendMessage');
  // bootstrap_gate runs matcher-less but its _BLOCKED_TOOLS excludes
  // SendMessage, so naming it as the refusing gate would be a false claim.
  assert.match(row?.reason ?? '', /_BLOCKED_TOOLS/);
});

test('stop_agent binds TaskStop and TaskStop is no longer declared unsupported (G-09)', () => {
  const row = rowsByNative.get('stop_agent');
  assert.ok(row, 'stop_agent is rowed as a bridge tool');
  assert.equal(row.canonical, 'TaskStop');
  assert.equal(row.mutating, true);
  assert.equal(row.channel, 'bridge');
  assert.equal(row.availability, 'bridge');
  assert.equal(row.policy, 'exempt');
  assert.equal(row.gate, null);
  assert.match(row.reason ?? '', /tombstoned-send refusal/);
  // The runtime translation must honour the declaration (B1 style), and the
  // unsupported list must stop claiming TaskStop has no DSH spelling.
  assert.equal(canonicalize('stop_agent'), 'TaskStop');
  assert.deepEqual(unsupported.map((entry) => entry.canonical), ['NotebookEdit']);
});

test('every non-dispatch canonical row is bound to the live canonicalizer (B1)', () => {
  // canonicalize() is the runtime translation; a row that claims a canonical in
  // any other bucket would be a declaration the frame cannot honour. Dispatch
  // rows are excluded because they do not travel through the tool canonicalizer;
  // declaredOnly:true is the ONLY other exemption marker (A10's declarative claim).
  // Bridge and packaged rows are NOT exempt: their claims must bind too -- that
  // is what catches a deleted mapping (run_code, pact_agent, pact_task_metadata).
  const declaredOnly = new Set(rows.filter((row) => row.declaredOnly).map((row) => row.native));
  const mismatched = [];
  for (const row of rows) {
    if (row.canonical === null) continue;
    if (row.channel === 'dispatch' || declaredOnly.has(row.native)) continue;
    if (canonicalize(row.native) !== row.canonical) {
      mismatched.push(row.native + ': ' + canonicalize(row.native) + ' != ' + row.canonical);
    }
  }
  assert.deepEqual(mismatched, []);
  // The three cross-bucket claims the test-integrity review named must bind.
  assert.equal(canonicalize('run_code'), 'RunCode');
  assert.equal(canonicalize('pact_agent'), 'Agent');
  assert.equal(canonicalize('pact_task_metadata'), 'TaskUpdate');
});

test('every snapshot name is rowed live except any bridge or declaredOnly row (S2)', () => {
  // A snapshot name's row must be live unless the row declares availability
  // bridge (the bridge registers its own tools) or declaredOnly (declarative
  // classification only). This mirrors the Python checker, which accepts ANY
  // bridge row rather than a hardcoded native name -- otherwise a future
  // snapshot name marked bridge could pass Python and false-red this test.
  const stray = [];
  for (const native of snapshotNames) {
    const row = rowsByNative.get(native);
    assert.ok(row, native + ' has a row');
    if (row.availability === 'live') continue;
    if (row.availability === 'bridge' || row.declaredOnly === true) continue;
    // A09 narrow honest exception: ralph is in the observed binding snapshot,
    // but its catalog row is packaged/source-or-witness classification for the
    // raw runtime tool event, not a claim that the host exposes a native tool.
    if (native === 'ralph' && row.availability === 'packaged' && row.evidence === 'witness'
      && row.canonical === 'ralph' && row.channel === 'tool' && row.policy === 'gated'
      && row.gate === 'native_dispatch') continue;
    stray.push(native + '=' + row.availability);
  }
  assert.deepEqual(stray, []);
});

test('the plugin market and manager host tools are rowed and classified (F1)', () => {
  // The two installed host tools that had no row before F1. The snapshot stays
  // 52: it is an observation of the pact profile's PTC bindings, not a wish
  // list, so these rows are packaged/source rather than live.
  assert.equal(rows.length, 64, 'the declared catalog has 64 unique rows');
  assert.equal(rowsByNative.size, rows.length, 'native names stay unique');
  assert.equal(snapshotNames.length, 52, 'the observed snapshot is unchanged');
  assert.equal(snapshotNames.includes('plugin_market'), false);
  assert.equal(snapshotNames.includes('plugin_manager'), false);

  const market = rowsByNative.get('plugin_market');
  assert.ok(market, 'plugin_market is rowed');
  assert.equal(market.channel, 'tool');
  assert.equal(market.canonical, null);
  assert.equal(market.mutating, false, 'listing is read-only');
  assert.equal(market.policy, 'exempt');
  assert.equal(market.gate, null);
  assert.equal(market.availability, 'packaged');
  assert.equal(market.evidence, 'source');
  assert.match(market.reason ?? '', /read-only/);

  const manager = rowsByNative.get('plugin_manager');
  assert.ok(manager, 'plugin_manager is rowed');
  assert.equal(manager.channel, 'tool');
  assert.equal(manager.canonical, null);
  assert.equal(manager.mutating, true, 'profile changes are mutations');
  assert.equal(manager.policy, 'exempt', 'no PACT gate models plugin management');
  assert.equal(manager.gate, null);
  assert.equal(manager.availability, 'packaged');
  assert.equal(manager.evidence, 'source');
  assert.match(manager.reason ?? '', /no PACT gate model/);
});
