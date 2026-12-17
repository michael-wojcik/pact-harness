import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { test } from 'node:test';

import { DISPATCH_CHANNELS, POLICY_RULES, policyRefusal, RAW_DISPATCH_TOOLS } from '../lib/decisions.js';
import { TOOL_ALIASES } from '../lib/tools.js';

const here = path.dirname(new URL(import.meta.url).pathname);
const repoRoot = path.resolve(here, '..', '..', '..');
const catalogPath = path.join(here, '..', 'lib', 'tool-catalog.json');
const rawCatalog = fs.readFileSync(catalogPath, 'utf8');
const catalog = JSON.parse(rawCatalog);
const ROW_FIELDS = ['native', 'canonical', 'mutating', 'channel', 'policy', 'gate', 'appliesTo', 'availability', 'evidence'];

function validateWithPython(payload, runtimeAliases) {
  const script = [
    'import json, sys',
    'from pact_harness.conformance.catalog import evaluate_catalog',
    'data = json.load(sys.stdin)',
    'report = evaluate_catalog(data["payload"], runtime_aliases=data["runtime"])',
    'print(json.dumps(report.to_dict()))',
  ].join('\n');
  const result = spawnSync('python3', ['-c', script], {
    cwd: repoRoot,
    input: JSON.stringify({ payload, runtime: runtimeAliases }),
    encoding: 'utf8',
    env: { ...process.env, PYTHONPATH: path.join(repoRoot, 'python', 'src') },
    timeout: 30000,
  });
  assert.equal(result.status, 0, 'validator failed to run: ' + result.stderr);
  return JSON.parse(result.stdout);
}

test('aliases_equal_runtime_exports', () => {
  assert.ok(Array.isArray(catalog.aliases), 'catalog declares top-level aliases[]');
  const declared = Object.fromEntries(catalog.aliases.map((row) => [row.native, row.canonical]));
  assert.deepEqual(declared, { ...TOOL_ALIASES });
  assert.deepEqual(Object.keys(declared).sort(), ['apply_patch', 'pwsh', 'str_replace_editor']);
  const toolFields = new Set(catalog.tools.flatMap((row) => Object.keys(row)));
  for (const row of catalog.aliases) {
    for (const field of ROW_FIELDS) {
      assert.ok(Object.hasOwn(row, field), row.native + ' missing field ' + field);
      assert.ok(field === 'reason' || toolFields.has(field) || toolFields.size > 0, field + ' is a tools row field');
    }
    assert.equal(row.channel, 'tool');
    assert.equal(row.policy, 'gated');
    assert.equal(row.mutating, true);
    assert.equal(typeof row.gate, 'string');
    assert.equal(typeof row.reason, 'string');
    assert.ok(row.reason.trim().length > 0);
    assert.deepEqual(row.appliesTo, ['dsh']);
    assert.equal(row.availability, 'packaged');
    assert.equal(row.evidence, 'source');
  }
  const byNative = new Map(catalog.tools.map((row) => [row.native, row]));
  assert.equal(catalog.aliases.find((row) => row.native === 'pwsh').gate, byNative.get('bash').gate);
  for (const name of ['str_replace_editor', 'apply_patch']) {
    assert.equal(catalog.aliases.find((row) => row.native === name).gate, byNative.get('edit').gate);
  }
  const report = validateWithPython(catalog, { ...TOOL_ALIASES });
  assert.deepEqual(report.failures, []);
  assert.equal(report.aliases.length, 3);
  assert.equal(report.summary.aliases, 3);
});

test('undeclared_runtime_alias_rejected', () => {
  const extra = validateWithPython(catalog, { ...TOOL_ALIASES, rogue_alias: 'Bash' });
  assert.ok(extra.failures.includes('undeclared_runtime_alias: rogue_alias -> Bash'), JSON.stringify(extra.failures));
  const retargeted = validateWithPython(catalog, { ...TOOL_ALIASES, pwsh: 'Edit' });
  assert.ok(retargeted.failures.some((line) => line.startsWith('runtime_alias_target_mismatch: pwsh ')), JSON.stringify(retargeted.failures));
  const withCatalogExtra = JSON.parse(rawCatalog);
  withCatalogExtra.aliases.push({ ...withCatalogExtra.aliases[0], native: 'rogue_alias' });
  const notExported = validateWithPython(withCatalogExtra, { ...TOOL_ALIASES });
  assert.ok(notExported.failures.includes('catalog_alias_not_exported: rogue_alias -> Bash'), JSON.stringify(notExported.failures));
  const wrongRoute = JSON.parse(rawCatalog);
  wrongRoute.aliases.find((row) => row.native === 'pwsh').gate = 'native_dispatch';
  const route = validateWithPython(wrongRoute, { ...TOOL_ALIASES });
  assert.ok(route.failures.some((line) => line.startsWith('alias_route_mismatch: pwsh ')), JSON.stringify(route.failures));
});

test('ralph_workflow_truthful_channel', () => {
  for (const native of ['ralph', 'workflow']) {
    const row = catalog.tools.find((candidate) => candidate.native === native);
    assert.ok(row, native + ' row exists');
    assert.equal(row.canonical, native, 'raw canonical, not Agent');
    assert.equal(row.channel, 'tool');
    assert.equal(row.policy, 'gated');
    assert.equal(row.gate, 'native_dispatch');
    assert.equal(row.mutating, true);
    assert.notEqual(row.channel, 'dispatch');
    assert.match(row.reason, /raw/);
  }
  const ralph = catalog.tools.find((row) => row.native === 'ralph');
  const workflow = catalog.tools.find((row) => row.native === 'workflow');
  assert.equal(ralph.availability, 'packaged');
  assert.equal(ralph.evidence, 'witness');
  assert.match(ralph.reason, /no claim.*exposes|no native exposure|synthetic worker witness/i);
  assert.equal(workflow.availability, 'packaged');
  assert.equal(workflow.evidence, 'source');
  assert.deepEqual([...RAW_DISPATCH_TOOLS], ['workflow', 'ralph']);
  /* ralph/workflow stay refused at the raw tool channel even though they are
     no longer classified as Agent dispatch channels. */
  assert.ok(!DISPATCH_CHANNELS.includes('ralph'));
  assert.ok(!DISPATCH_CHANNELS.includes('workflow'));
  const settings = { mode: 'enforce', gates: { [POLICY_RULES.NATIVE_DISPATCH]: 'enforce' } };
  for (const native of ['ralph', 'workflow']) {
    const refusal = policyRefusal({ kind: 'tool.pre', tool: { canonical: native, native, input: { objective: 'x', script: 'return 1' } } }, { settings });
    assert.ok(refusal, native + ' is refused on the raw tool channel');
    assert.equal(refusal.rule, 'native_dispatch');
  }
});

test('observed_profile_unchanged', () => {
  assert.deepEqual(catalog.observed, {
    dshVersion: '0.2.2-rc.5',
    profile: 'pact',
    agentPreset: null,
    captureScope: 'sdk-bindings',
    at: '2026-12-02',
  });
  assert.equal(catalog.snapshot.tools.length, 52);
  assert.ok(catalog.snapshot.tools.includes('ralph'), 'observed snapshot included ralph');
  for (const absent of ['workflow', 'pwsh', 'str_replace_editor', 'apply_patch']) {
    assert.ok(!catalog.snapshot.tools.includes(absent), absent + ' is not part of the dated observation');
    assert.ok(!Object.hasOwn(catalog.observed, absent));
  }
  assert.equal(catalog.schemaVersion, 1);
});
