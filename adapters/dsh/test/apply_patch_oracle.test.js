/**
 * Round-4 NB-2: one-sided differential coverage against the real installed
 * DSH fs-patch parser (current installed rc.4 parsePatch, byte-identical to
 * the historical rc.3 parser), with honest skip when the host app artifact is
 * absent. This file is test-only; it never writes to the app.
 *
 * Safety property checked: whenever the adapter admits an apply_patch input
 * as kind='single', the installed oracle must accept the exact input and yield
 * exactly one add/update operation whose sole target path equals the adapter's
 * file_path (no move destination). Adapter limited decisions include deliberate
 * conservative false negatives, so the implication is deliberately one-sided.
 */
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { inspectPatchTargets } from '../lib/tools.js';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ASAR_ENV = 'PACT_DSH_ASAR';
const ABSENCE_PROBE_ENV = 'PACT_DSH_ORACLE_ABSENCE_PROBE';
const DEFAULT_ASAR_PATH = '/Applications/DeepSeek Harness.app/Contents/Resources/app.asar';
const PATCH_PACKAGE = 'dsh/node_modules/@deepseek-ai/dsh-fs-patch';
const PACKAGE_ENTRY = PATCH_PACKAGE + '/package.json';
const PARSER_ENTRY = PATCH_PACKAGE + '/lib/index.js';
const MAX_HEADER_BYTES = 64 * 1024 * 1024;
const MAX_ENTRY_BYTES = 16 * 1024 * 1024;

function readExact(fd, buffer, position) {
  let done = 0;
  while (done < buffer.length) {
    const count = fs.readSync(fd, buffer, done, buffer.length - done, position + done);
    if (count <= 0) throw new Error('short read at byte ' + (position + done));
    done += count;
  }
}

/** Read only one selected regular entry from an ASAR archive; never unpack it. */
function readAsarEntry(archivePath, entryPath) {
  const fd = fs.openSync(archivePath, 'r');
  try {
    const stat = fs.fstatSync(fd);
    if (!stat.isFile()) throw new Error('archive is not a regular file');
    const sizes = Buffer.alloc(8);
    readExact(fd, sizes, 0);
    if (sizes.readUInt32LE(0) !== 4) throw new Error('unexpected ASAR size-pickle prefix');
    const headerPickleSize = sizes.readUInt32LE(4);
    if (headerPickleSize < 16 || headerPickleSize > MAX_HEADER_BYTES) {
      throw new Error('unreasonable ASAR header size ' + headerPickleSize);
    }
    const headerPickle = Buffer.alloc(headerPickleSize);
    readExact(fd, headerPickle, 8);
    const jsonLength = headerPickle.readUInt32LE(4);
    if (jsonLength === 0 || 8 + jsonLength > headerPickleSize) {
      throw new Error('invalid ASAR header JSON length ' + jsonLength);
    }
    const header = JSON.parse(headerPickle.toString('utf8', 8, 8 + jsonLength));
    let node = header;
    for (const segment of entryPath.split('/')) {
      if (!node || typeof node.files !== 'object' || node.files === null
        || !Object.prototype.hasOwnProperty.call(node.files, segment)) {
        throw new Error('missing ASAR entry ' + entryPath);
      }
      node = node.files[segment];
    }
    if (node.unpacked) throw new Error('ASAR entry is stored unpacked: ' + entryPath);
    const sizeIsValid = (typeof node.size === 'number' && Number.isSafeInteger(node.size))
      || (typeof node.size === 'string' && /^\d+$/.test(node.size));
    if (!sizeIsValid || typeof node.offset !== 'string' || !/^\d+$/.test(node.offset)) {
      throw new Error('invalid ASAR entry bounds for ' + entryPath);
    }
    const entrySize = Number(node.size);
    const entryOffset = Number(node.offset);
    const dataBase = 8 + headerPickleSize;
    const position = dataBase + entryOffset;
    if (!Number.isSafeInteger(entrySize) || !Number.isSafeInteger(position)
      || entrySize <= 0 || entrySize > MAX_ENTRY_BYTES
      || position < dataBase || position + entrySize > stat.size) {
      throw new Error('ASAR entry out of bounds: ' + entryPath);
    }
    const content = Buffer.alloc(entrySize);
    readExact(fd, content, position);
    return content;
  } finally {
    fs.closeSync(fd);
  }
}

async function loadInstalledPatchOracle() {
  const configured = (process.env[ASAR_ENV] || '').trim();
  const asarPath = configured ? path.resolve(configured) : DEFAULT_ASAR_PATH;
  const origin = configured ? ASAR_ENV : 'default installed path';
  let stat;
  try {
    stat = fs.statSync(asarPath);
  } catch (error) {
    return {
      available: false,
      asarPath,
      reason: 'installed DSH ASAR unavailable at ' + asarPath + ' (' + origin + '): '
        + (error.code || error.message) + '; real-oracle differential skipped',
    };
  }
  if (!stat.isFile()) {
    return { available: false, asarPath, reason: 'installed DSH ASAR is not a regular file at ' + asarPath + '; real-oracle differential skipped' };
  }
  try {
    const packageInfo = JSON.parse(readAsarEntry(asarPath, PACKAGE_ENTRY).toString('utf8'));
    const parserSource = readAsarEntry(asarPath, PARSER_ENTRY);
    const parserSha256 = crypto.createHash('sha256').update(parserSource).digest('hex');
    const module = await import('data:text/javascript;base64,' + parserSource.toString('base64'));
    if (typeof module.parsePatch !== 'function') {
      throw new Error('installed fs-patch module has no parsePatch export');
    }
    return {
      available: true,
      asarPath,
      archiveBytes: stat.size,
      archiveMtimeMs: stat.mtimeMs,
      version: String(packageInfo.version || 'unknown'),
      entryPath: PARSER_ENTRY,
      parserBytes: parserSource.length,
      parserSha256,
      parsePatch: module.parsePatch,
    };
  } catch (error) {
    return {
      available: false,
      asarPath,
      reason: 'installed DSH parser could not be loaded read-only from ' + asarPath + ': '
        + (error.code || error.message) + '; real-oracle differential skipped',
    };
  }
}

const ORACLE = await loadInstalledPatchOracle();

function requireOracle(t) {
  if (ORACLE.available) return true;
  t.skip(ORACLE.reason);
  return false;
}

// All Unicode White_Space code points that can sit inside a single header line
// (line feeds and carriage return are line separators and handled separately).
const WHITE_SPACE = [
  ['TAB', '\t'],
  ['VT', '\u000b'],
  ['FF', '\u000c'],
  ['SPACE', ' '],
  ['NEL', '\u0085'],
  ['NBSP', '\u00a0'],
  ['OGHAM_SPACE', '\u1680'],
  ['EN_QUAD', '\u2000'],
  ['EM_QUAD', '\u2001'],
  ['EN_SPACE', '\u2002'],
  ['EM_SPACE', '\u2003'],
  ['THREE_PER_EM_SPACE', '\u2004'],
  ['FOUR_PER_EM_SPACE', '\u2005'],
  ['SIX_PER_EM_SPACE', '\u2006'],
  ['FIGURE_SPACE', '\u2007'],
  ['PUNCTUATION_SPACE', '\u2008'],
  ['THIN_SPACE', '\u2009'],
  ['HAIR_SPACE', '\u200a'],
  ['LINE_SEPARATOR', '\u2028'],
  ['PARAGRAPH_SEPARATOR', '\u2029'],
  ['NARROW_NBSP', '\u202f'],
  ['MEDIUM_MATH_SPACE', '\u205f'],
  ['IDEOGRAPHIC_SPACE', '\u3000'],
];

function patch(...body) {
  return ['*** Begin Patch', ...body, '*** End Patch'].join('\n');
}

function buildDifferentialCorpus() {
  const cases = [];
  const addCase = (category, label, raw) => cases.push({ category, label, raw });

  for (const [name, ws] of WHITE_SPACE) {
    addCase('unicode-header-trailing-update', 'trailing ' + name + ' after Update path',
      patch('*** Update File: foo.txt' + ws, '@@', '-old', '+new'));
    addCase('unicode-header-trailing-add', 'trailing ' + name + ' after Add path',
      patch('*** Add File: new.txt' + ws, '+x'));
    addCase('unicode-path-leading-padding', name + ' immediately after required prefix space',
      patch('*** Update File: ' + ws + 'foo.txt', '@@', '-old', '+new'));
    addCase('unicode-leading-metadata-indent', name + '-indented Update metadata',
      patch(ws + '*** Update File: foo.txt', '@@', '-old', '+new'));
    addCase('unicode-leading-begin-indent', name + '-indented Begin line',
      ws + patch('*** Update File: foo.txt', '@@', '-old', '+new'));
    const ending = patch('*** Update File: foo.txt', '@@', '-old', '+new');
    addCase('unicode-leading-end-indent', name + '-indented End line',
      ending.slice(0, -'*** End Patch'.length) + ws + '*** End Patch');
    addCase('hostile-hidden-multi-op', name + '-hidden second Add after Add content',
      patch('*** Add File: a.txt', '+a', ws + '*** Add File: b.txt', '+b'));
    addCase('hostile-hidden-multi-op', name + '-hidden Delete after Add content',
      patch('*** Add File: a.txt', '+a', ws + '*** Delete File: a.txt'));
    addCase('hostile-hidden-multi-op', name + '-hidden Update after Add content',
      patch('*** Add File: a.txt', '+a', ws + '*** Update File: b.txt', '@@', '-old', '+new'));
  }

  for (const name of ['SPACE', 'TAB', 'NBSP', 'NEL', 'IDEOGRAPHIC_SPACE']) {
    const ws = WHITE_SPACE.find(([n]) => n === name)[1];
    addCase('unicode-header-trailing-crlf', name + ' trailing padding with CRLF',
      patch('*** Update File: crlf.txt' + ws, '@@', '-old', '+new').replace(/\n/g, '\r\n'));
  }

  addCase('hostile-hidden-multi-op', 'trailing NEL on a second Add path',
    patch('*** Add File: a.txt', '+a', '*** Add File: b.txt\u0085', '+b'));

  const valid = [
    ['simple Update', patch('*** Update File: foo.txt', '@@', '-old', '+new')],
    ['Update with context lines', patch('*** Update File: foo.txt', '@@', ' ctx', '-old', '+new', ' ctx2')],
    ['Update added lines only', patch('*** Update File: foo.txt', '@@', '+new')],
    ['Update removed lines only', patch('*** Update File: foo.txt', '@@', '-old')],
    ['Update empty context line', patch('*** Update File: foo.txt', '@@', '', '+new')],
    ['Update section context marker', patch('*** Update File: foo.txt', '@@ function heading', '-old', '+new')],
    ['Update multiple hunks', patch('*** Update File: foo.txt', '@@', '-old', '+new', '@@ second', '-left', '+right')],
    ['Update anchored EOF', patch('*** Update File: src/old.txt', '@@', '-a', '+b', '*** End of File')],
    ['Update anchored EOF then blank', patch('*** Update File: src/old.txt', '@@', '-a', '+b', '*** End of File', '')],
    ['Update anchored EOF then new hunk', patch('*** Update File: src/old.txt', '@@', '-a', '+b', '*** End of File', '@@', '-x', '+y')],
    ['Update anchored EOF then blank then new hunk', patch('*** Update File: src/old.txt', '@@', '-a', '+b', '*** End of File', '', '@@', '-x', '+y')],
    ['Update new hunk anchored EOF on final hunk', patch('*** Update File: src/old.txt', '@@', '-a', '+b', '@@', '-x', '+y', '*** End of File')],
    ['simple Add', patch('*** Add File: src/new.txt', '+hello')],
    ['Add multiple lines', patch('*** Add File: src/new.txt', '+a', '+b', '+c')],
    ['Add empty added line', patch('*** Add File: src/new.txt', '+')],
    ['Add with no content lines', patch('*** Add File: empty.txt')],
    ['Unicode path Update', patch('*** Update File: 目录/文件.txt', '@@', '-旧', '+新')],
    ['path containing internal spaces', patch('*** Add File: dir/with space.txt', '+x')],
    ['dot-relative path', patch('*** Update File: ./nested/file.txt', '@@', '-old', '+new')],
  ];
  for (const [label, raw] of valid) {
    addCase('canonical-valid', label, raw);
    addCase('canonical-valid', label + ' with trailing LF', raw + '\n');
    addCase('canonical-valid', label + ' with two trailing LFs', raw + '\n\n');
    addCase('canonical-valid', label + ' with CRLF', raw.replace(/\n/g, '\r\n'));
  }

  addCase('hostile-malformed', 'missing required prefix space on Add',
    patch('*** Add File:foo.txt', '+x'));
  addCase('hostile-malformed', 'tab does not replace required prefix space on Update',
    patch('*** Update File:\tfoo.txt', '@@', '-old', '+new'));
  addCase('hostile-malformed', 'Update without hunk', patch('*** Update File: foo.txt'));
  addCase('hostile-malformed', 'empty hunk before EOF marker',
    patch('*** Update File: foo.txt', '@@', '*** End of File'));
  // F-R6-RT-01: installed readUpdate accepts at most one End of File marker
  // per hunk and rejects a second one. These are not conservative false
  // negatives: both the installed oracle and the adapter must refuse them.
  addCase('hostile-repeated-eof', 'repeated End of File in the same hunk',
    patch('*** Update File: foo.txt', '@@', '-old', '+new', '*** End of File', '*** End of File'));
  addCase('hostile-repeated-eof', 'repeated End of File with trailing whitespace on second marker',
    patch('*** Update File: foo.txt', '@@', '-old', '+new', '*** End of File', '*** End of File   '));
  addCase('hostile-repeated-eof', 'repeated End of File separated by a blank line',
    patch('*** Update File: foo.txt', '@@', '-old', '+new', '*** End of File', '', '*** End of File'));
  addCase('hostile-malformed', 'Add content line not starting plus',
    patch('*** Add File: foo.txt', 'not-plus'));
  addCase('hostile-malformed', 'bad Update hunk line',
    patch('*** Update File: foo.txt', '@@', '?bad'));
  addCase('hostile-malformed', 'trailing junk after End',
    patch('*** Update File: foo.txt', '@@', '-old', '+new') + '\njunk');
  addCase('hostile-malformed', 'missing End line',
    ['*** Begin Patch', '*** Update File: foo.txt', '@@', '-old', '+new'].join('\n'));
  addCase('hostile-malformed', 'empty patch envelope', patch());
  addCase('hostile-malformed', 'not a patch', 'plain text');
  addCase('hostile-malformed', 'missing Begin line',
    ['*** Update File: foo.txt', '@@', '-old', '+new', '*** End Patch'].join('\n'));

  for (const marker of ['<<EOF', "<<'EOF'", '<<"EOF"']) {
    addCase('oracle-wrapper-false-negative', 'heredoc wrapper ' + marker,
      marker + '\n' + patch('*** Update File: src/wrapped.txt', '@@', '-old', '+new') + '\nEOF');
  }
  addCase('oracle-wrapper-false-negative', 'leading newline before Begin',
    '\n' + patch('*** Update File: foo.txt', '@@', '-old', '+new'));
  addCase('oracle-wrapper-false-negative', 'leading newline and space before Begin',
    '\n ' + patch('*** Update File: foo.txt', '@@', '-old', '+new'));
  addCase('oracle-wrapper-false-negative', 'trailing whitespace-only line',
    patch('*** Update File: foo.txt', '@@', '-old', '+new') + '\n   ');
  addCase('oracle-wrapper-false-negative', 'trailing spaces after End marker',
    patch('*** Update File: foo.txt', '@@', '-old', '+new') + '   ');

  addCase('oracle-other-false-negative', 'two canonical Adds',
    patch('*** Add File: a.txt', '+a', '*** Add File: b.txt', '+b'));
  addCase('oracle-other-false-negative', 'canonical Add then Delete',
    patch('*** Add File: a.txt', '+a', '*** Delete File: a.txt'));
  addCase('oracle-other-false-negative', 'two canonical Updates',
    patch('*** Update File: a.txt', '@@', '-a', '+b', '*** Update File: c.txt', '@@', '-c', '+d'));
  addCase('oracle-other-false-negative', 'Delete only', patch('*** Delete File: a.txt'));
  addCase('oracle-other-false-negative', 'Update with Move destination',
    patch('*** Update File: a.txt', '*** Move to: b.txt', '@@', '-old', '+new'));
  addCase('oracle-other-false-negative', 'NUL code unit in target path',
    patch('*** Update File: foo\u0000.txt', '@@', '-old', '+new'));

  return cases;
}

function compareCorpus(cases, oracle) {
  const stats = {
    total: cases.length,
    adapterSingle: 0,
    oracleAccepted: 0,
    oracleSingleAgrees: 0,
    conservativeFalseNegatives: 0,
    bothLimitedOrRejected: 0,
    byCategory: {},
  };
  const failures = [];
  for (const entry of cases) {
    let bucket = stats.byCategory[entry.category];
    if (!bucket) {
      bucket = { total: 0, adapterSingle: 0, oracleAccepted: 0, oracleMultiple: 0, adapterLimitedOracleAccepted: 0 };
      stats.byCategory[entry.category] = bucket;
    }
    bucket.total += 1;
    let plan;
    try {
      plan = inspectPatchTargets('apply_patch', { input: entry.raw });
    } catch (error) {
      failures.push({ label: entry.label, raw: entry.raw, problem: 'adapter threw: ' + error.message });
      continue;
    }
    let operations = null;
    let oracleError = null;
    try {
      operations = oracle.parsePatch(entry.raw);
    } catch (error) {
      oracleError = error;
    }
    const oracleAccepted = oracleError === null;
    if (oracleAccepted && !Array.isArray(operations)) {
      failures.push({ label: entry.label, raw: entry.raw, problem: 'oracle returned non-array' });
      continue;
    }
    if (oracleAccepted) {
      stats.oracleAccepted += 1;
      bucket.oracleAccepted += 1;
      if (operations.length > 1) bucket.oracleMultiple += 1;
    }
    if (plan.kind === 'single') {
      stats.adapterSingle += 1;
      bucket.adapterSingle += 1;
      if (!oracleAccepted) {
        failures.push({ label: entry.label, raw: entry.raw, plan, problem: 'oracle rejected adapter-admitted single: ' + oracleError.message });
        continue;
      }
      if (operations.length !== 1) {
        failures.push({ label: entry.label, raw: entry.raw, plan, problem: 'oracle returned ' + operations.length + ' operations: ' + JSON.stringify(operations) });
        continue;
      }
      const operation = operations[0];
      const agrees = operation !== null && typeof operation === 'object'
        && (operation.kind === 'add' || operation.kind === 'update')
        && typeof operation.path === 'string' && operation.path === plan.file_path
        && !Object.prototype.hasOwnProperty.call(operation, 'moveTo');
      if (agrees) {
        stats.oracleSingleAgrees += 1;
      } else {
        failures.push({ label: entry.label, raw: entry.raw, plan, problem: 'sole oracle target differs: ' + JSON.stringify(operation) });
      }
    } else if (plan.kind === 'limited') {
      if (oracleAccepted) {
        stats.conservativeFalseNegatives += 1;
        bucket.adapterLimitedOracleAccepted += 1;
      } else {
        stats.bothLimitedOrRejected += 1;
      }
    } else {
      failures.push({ label: entry.label, raw: entry.raw, plan, problem: 'unanticipated adapter plan kind' });
    }
  }
  return { stats, failures };
}

test('installed_oracle_artifact_is_read_only_and_reports_measured_identity', (t) => {
  if (!requireOracle(t)) return;
  t.diagnostic('installed oracle ASAR: ' + ORACLE.asarPath);
  t.diagnostic('ASAR size/mtime: ' + ORACLE.archiveBytes + ' bytes / ' + new Date(ORACLE.archiveMtimeMs).toISOString());
  t.diagnostic('dsh-fs-patch version: ' + ORACLE.version);
  t.diagnostic('parser entry: ' + ORACLE.entryPath + ' (' + ORACLE.parserBytes + ' bytes)');
  t.diagnostic('parser sha256: ' + ORACLE.parserSha256);
  assert.equal(typeof ORACLE.parsePatch, 'function');
  assert.equal(ORACLE.entryPath, PARSER_ENTRY);
  assert.match(ORACLE.version, /^\d+\.\d+\.\d+/);
  assert.match(ORACLE.parserSha256, /^[0-9a-f]{64}$/);
  const after = fs.statSync(ORACLE.asarPath);
  assert.equal(after.size, ORACLE.archiveBytes, 'read-only oracle load leaves archive size untouched');
  assert.equal(after.mtimeMs, ORACLE.archiveMtimeMs, 'read-only oracle load leaves archive mtime untouched');
});

test('installed_oracle_admitted_single_is_sound_for_deterministic_generated_corpus', (t) => {
  if (!requireOracle(t)) return;
  const cases = buildDifferentialCorpus();
  const { stats, failures } = compareCorpus(cases, ORACLE);
  t.diagnostic('oracle ' + ORACLE.version + ' parser sha256 ' + ORACLE.parserSha256);
  t.diagnostic('generated corpus total=' + stats.total + ' adapterSingle=' + stats.adapterSingle
    + ' oracleAccepted=' + stats.oracleAccepted + ' oracleSingleAgrees=' + stats.oracleSingleAgrees
    + ' conservativeFalseNegatives=' + stats.conservativeFalseNegatives
    + ' bothLimitedOrRejected=' + stats.bothLimitedOrRejected);
  for (const [category, bucket] of Object.entries(stats.byCategory)) {
    t.diagnostic('  ' + category + ': total=' + bucket.total + ' adapterSingle=' + bucket.adapterSingle
      + ' oracleAccepted=' + bucket.oracleAccepted + ' oracleMultiple=' + bucket.oracleMultiple
      + ' adapterLimitedOracleAccepted=' + bucket.adapterLimitedOracleAccepted);
  }
  assert.deepEqual(failures, [], failures.length + ' adapter-admitted single(s) disagree with the installed parsePatch oracle');
  assert.ok(stats.total >= 250, 'generated corpus must be substantial; got ' + stats.total);
  assert.ok(stats.adapterSingle >= 100, 'corpus must exercise many adapter-admitted singles; got ' + stats.adapterSingle);
  assert.equal(stats.oracleSingleAgrees, stats.adapterSingle, 'every adapter-admitted single has the same sole oracle target');
  assert.ok(stats.conservativeFalseNegatives > 0, 'corpus must exercise deliberate one-sided false negatives');
  for (const category of ['unicode-header-trailing-update', 'unicode-header-trailing-add', 'unicode-path-leading-padding', 'unicode-header-trailing-crlf']) {
    const bucket = stats.byCategory[category];
    assert.ok(bucket && bucket.adapterSingle > 0 && bucket.adapterSingle === bucket.total,
      category + ' must all remain adapter-admitted singles: ' + JSON.stringify(bucket));
  }
  for (const category of ['unicode-leading-metadata-indent', 'unicode-leading-begin-indent', 'unicode-leading-end-indent', 'oracle-wrapper-false-negative']) {
    const bucket = stats.byCategory[category];
    assert.ok(bucket && bucket.adapterLimitedOracleAccepted > 0,
      category + ' must include observed conservative false negatives: ' + JSON.stringify(bucket));
  }
  const hidden = stats.byCategory['hostile-hidden-multi-op'];
  assert.ok(hidden && hidden.total > 0, 'hidden multi-op negatives must be generated');
  assert.equal(hidden.adapterSingle, 0, 'no hidden multi-op hostile input may be adapter-admitted as single: ' + JSON.stringify(hidden));
  assert.equal(hidden.oracleMultiple, hidden.total, 'every hidden multi-op shape must be seen as multiple targets by the oracle: ' + JSON.stringify(hidden));
  const repeatedEof = stats.byCategory['hostile-repeated-eof'];
  assert.ok(repeatedEof && repeatedEof.total === 3, 'all repeated-EOF forms must be exercised: ' + JSON.stringify(repeatedEof));
  assert.equal(repeatedEof.adapterSingle, 0, 'no repeated-EOF patch may be admitted as a single target: ' + JSON.stringify(repeatedEof));
  assert.equal(repeatedEof.oracleAccepted, 0, 'installed parser must reject every repeated-EOF form: ' + JSON.stringify(repeatedEof));
  assert.equal(repeatedEof.adapterLimitedOracleAccepted, 0, 'repeated-EOF refusals are agreement, not conservative false negatives: ' + JSON.stringify(repeatedEof));
  // Explicit F-R6-RT-01 witnesses against the live installed parser: a second
  // EOF marker is over-admission, while the three controls remain admitted
  // by both sides and yield the same sole target.
  const repeatedForms = [
    patch('*** Update File: foo.txt', '@@', '-old', '+new', '*** End of File', '*** End of File'),
    patch('*** Update File: foo.txt', '@@', '-old', '+new', '*** End of File', '*** End of File   '),
    patch('*** Update File: foo.txt', '@@', '-old', '+new', '*** End of File', '', '*** End of File'),
  ];
  for (const raw of repeatedForms) {
    const plan = inspectPatchTargets('apply_patch', { input: raw });
    assert.deepEqual(plan, { kind: 'limited', reason: 'malformed_patch', targetCount: 1 });
    assert.equal(Object.prototype.hasOwnProperty.call(plan, 'file_path'), false);
    assert.throws(() => ORACLE.parsePatch(raw), /Expected '@@' after '\*\*\* End of File'/,
      'installed parser rejects repeated EOF: ' + JSON.stringify(raw));
  }
  const eofControls = [
    patch('*** Update File: src/old.txt', '@@', '-a', '+b', '*** End of File'),
    patch('*** Update File: src/old.txt', '@@', '-a', '+b', '*** End of File', '@@', '-x', '+y'),
    patch('*** Update File: src/old.txt', '@@', '-a', '+b', '@@', '-x', '+y', '*** End of File'),
  ];
  for (const raw of eofControls) {
    const plan = inspectPatchTargets('apply_patch', { input: raw });
    assert.deepEqual(plan, { kind: 'single', file_path: 'src/old.txt', targetCount: 1 });
    const operations = ORACLE.parsePatch(raw);
    assert.equal(operations.length, 1);
    assert.equal(operations[0].kind, 'update');
    assert.equal(operations[0].path, 'src/old.txt');
  }
});

test('hermetic_behavior_snapshot_from_installed_rc3_is_static_not_live_oracle', () => {
  // Observed once by executing the then-installed rc.3 parser entry
  // lib/index.js (sha256
  // c70df243ca6524ef1f2209736a4c1b4609b683f35ff6f031d35c22397379ca8a) on
  // 2026-12-17 against the double-quoted heredoc variant below. That
  // observation is historical rc.3 provenance only: the current installed
  // rc.4 parser entry has identical bytes and sha256 (Stage0 Round-6 host
  // audit). This is a static regression snapshot only: it does not execute or
  // claim the real oracle and never replaces the live lane. Existing
  // hand-authored adapter tests cover other wrapper forms; this anchor only
  // records the oracle's observed acceptance of this distinct one-sided
  // false-negative shape.
  const snapshot = {
    label: 'double-quoted heredoc-wrapped Update is accepted by the real oracle but conservatively limited by the adapter',
    raw: '<<"EOF"\n*** Begin Patch\n*** Update File: src/wrapped.txt\n@@\n-old\n+new\n*** End Patch\nEOF',
    expectedAdapter: { kind: 'limited', reason: 'malformed_patch', targetCount: 0 },
    observedOracleOperations: [{ kind: 'update', path: 'src/wrapped.txt', lineNumber: 3, hunks: [{ lineNumber: 4, oldLines: ['old'], newLines: ['new'], isEndOfFile: false }] }],
  };
  assert.deepEqual(inspectPatchTargets('apply_patch', { input: snapshot.raw }), snapshot.expectedAdapter, snapshot.label);
  assert.equal(snapshot.observedOracleOperations.length, 1);
  assert.equal(snapshot.observedOracleOperations[0].kind, 'update');
  assert.equal(snapshot.observedOracleOperations[0].path, 'src/wrapped.txt');
});

if (process.env[ABSENCE_PROBE_ENV] !== '1') {
  test('absent_installed_artifact_yields_explicit_skip_not_false_oracle_pass', (t) => {
    const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-oracle-absent-'));
    t.after(() => fs.rmSync(scratch, { recursive: true, force: true }));
    const absent = path.join(scratch, 'missing-app.asar');
    assert.equal(fs.existsSync(absent), false);
    const env = { ...process.env, [ASAR_ENV]: absent, [ABSENCE_PROBE_ENV]: '1' };
    delete env.NODE_TEST_CONTEXT;
    const run = spawnSync(process.execPath, ['--test', '--test-reporter=tap', fileURLToPath(import.meta.url)], {
      cwd: HERE, env, encoding: 'utf8', timeout: 30000,
    });
    const combined = (run.stdout || '') + '\n' + (run.stderr || '');
    assert.equal(run.error, undefined, 'absence probe child failed to launch: ' + String(run.error));
    assert.equal(run.status, 0, 'absence probe child should pass with honest skips:\n' + combined);
    assert.match(combined, /installed DSH ASAR unavailable/);
    const skipLines = combined.split('\n').filter((line) => /# SKIP/.test(line));
    t.diagnostic('absent-artifact child skip count: ' + skipLines.length);
    for (const line of skipLines) t.diagnostic('  ' + line.trim());
    assert.equal(skipLines.length, 2, 'exactly the two real-oracle tests must skip when artifact is absent:\n' + combined);
    assert.match(combined, /^ok \d+ - hermetic_behavior_snapshot_from_installed_rc3_is_static_not_live_oracle$/m,
      'the hermetic snapshot test still runs and passes when the host artifact is absent');
  });
}
