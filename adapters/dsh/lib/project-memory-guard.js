/**
 * Project-memory ownership guard (A17 / F-08).
 *
 * Pure helpers used by the DSH adapter before and after the pinned upstream
 * session_start flow: parse the live Session block without repairing it,
 * verify whether that block belongs to a live/unknown foreign owner, validate
 * the resolver's target, serialize cooperative writers with a private lock,
 * narrow-merge the exact A block over the latest host bytes, and describe the
 * pinned claude-md-baseline.json digest contract.
 */
import crypto from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { journalState, pidAlive, processKeyPid } from './reconcile.js';
import {
  STATE_PATH_UNSAFE,
  ensurePrivateDir,
  isSafeName,
  readStateText,
  resolveStateRoot,
} from './state_paths.js';

export const SESSION_START_MARKER = '<!-- SESSION_START -->';
export const SESSION_END_MARKER = '<!-- SESSION_END -->';
export const PINNED_START_MARKER = '<!-- PACT_MEMORY_PINNED_START -->';
export const PINNED_END_MARKER = '<!-- PACT_MEMORY_PINNED_END -->';
export const BASELINE_FILENAME = 'claude-md-baseline.json';
export const LOCK_DIRECTORY = 'project-memory-locks';

const START_LINE = /^ {0,3}<!-- SESSION_START -->[ \t]*$/;
const END_LINE = /^ {0,3}<!-- SESSION_END -->[ \t]*$/;
const SESSION_HEADING = '## Current Session';
const SESSION_AUTO_COMMENT = '<!-- Auto-managed by session_init hook. Overwritten each session. -->';
const RESUME_PREFIX = '- Resume: \x60claude --agent PACT:pact-orchestrator --resume ';
const TEAM_PREFIX = '- Team: \x60';
const SESSION_DIR_PREFIX = '- Session dir: \x60';
const PLUGIN_ROOT_PREFIX = '- Plugin root: \x60';
const STARTED_PREFIX = '- Started: ';

function isPlainObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function ownString(object, key) {
  return isPlainObject(object) && typeof object[key] === 'string' && object[key].length > 0 ? object[key] : null;
}

function firstString(...values) {
  for (const value of values) {
    if (typeof value === 'string' && value.length > 0) return value;
  }
  return null;
}

function absolutePath(value, label) {
  if (typeof value !== 'string' || value.length === 0 || value.includes('\0') || !path.isAbsolute(value)) {
    throw new TypeError('pact-dsh: ' + label + ' must be an absolute path');
  }
  return value;
}

function isWithin(child, parent) {
  const relative = path.relative(parent, child);
  return relative === '' || (!relative.startsWith('..' + path.sep) && relative !== '..' && !path.isAbsolute(relative));
}

function lstatOrNull(target) {
  try { return fs.lstatSync(target); }
  catch (error) { if (error && error.code === 'ENOENT') return null; throw error; }
}

function sameUid(stat) {
  return typeof process.getuid === 'function' ? stat.uid === process.getuid() : true;
}

/** Split into rows retaining exact raw offsets. Row content excludes its terminator and a leading BOM. */
function scanRows(document) {
  const rows = [];
  const pattern = /[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+/g;
  let match;
  while ((match = pattern.exec(document)) !== null) {
    const raw = match[0];
    let content = raw;
    let terminator = '';
    if (raw.endsWith('\r\n')) { content = raw.slice(0, -2); terminator = '\r\n'; }
    else if (raw.endsWith('\n') || raw.endsWith('\r')) { content = raw.slice(0, -1); terminator = raw.slice(-1); }
    const hasBom = match.index === 0 && content.charCodeAt(0) === 0xFEFF;
    if (hasBom) content = content.slice(1);
    rows.push({ start: match.index, end: match.index + raw.length, content, terminator, kind: 'prose', hasBom });
  }
  return rows;
}

/** Mark fenced-code rows. Unclosed fences make the boundary uncertain. */
function classifyFences(rows) {
  let open = null;
  let unknown = false;
  for (const row of rows) {
    if (open === null) {
      const match = /^ {0,3}([\x60]{3,}|~{3,})(.*)$/.exec(row.content);
      if (match && !(match[1][0] === '\x60' && match[2].includes('\x60'))) {
        open = { char: match[1][0], length: match[1].length };
        row.kind = 'fence';
      }
    } else {
      row.kind = 'code';
      let cursor = 0;
      while (cursor < 3 && row.content[cursor] === ' ') cursor += 1;
      let run = 0;
      while (row.content[cursor + run] === open.char) run += 1;
      if (run >= open.length && /^[ \t]*$/.test(row.content.slice(cursor + run))) {
        row.kind = 'fence';
        open = null;
      }
    }
  }
  if (open !== null) unknown = true;
  return { unknown };
}

/** Blank out inline code spans so literal marker examples do not count as stray prose markers. */
function stripInlineCode(line) {
  let output = '';
  let index = 0;
  while (index < line.length) {
    if (line[index] !== '\x60') { output += line[index]; index += 1; continue; }
    let runEnd = index;
    while (line[runEnd] === '\x60') runEnd += 1;
    const runLength = runEnd - index;
    let search = runEnd;
    let closeEnd = -1;
    while (search < line.length) {
      if (line[search] === '\x60') {
        let candidateEnd = search;
        while (line[candidateEnd] === '\x60') candidateEnd += 1;
        if (candidateEnd - search === runLength) { closeEnd = candidateEnd; break; }
        search = candidateEnd;
      } else search += 1;
    }
    if (closeEnd !== -1) { output += ' '; index = closeEnd; }
    else { output += ' '.repeat(runLength); index = runEnd; }
  }
  return output;
}

function baseParse(document) {
  const base = {
    ok: false, state: 'unknown', reason: 'uninitialized', start: -1, end: -1,
    block: null, before: null, after: null, gaps: null, metadata: null,
    team: null, sessionId: null, sessionDir: null, pluginRoot: null, resumeCommand: null, started: null,
  };
  if (typeof document !== 'string') return { ...base, reason: 'document-not-string' };
  const rows = scanRows(document);
  const fences = classifyFences(rows);
  if (fences.unknown) return { ...base, state: 'unknown', reason: 'unclosed-fence-boundary' };
  const starts = [];
  const ends = [];
  let stray = false;
  for (let index = 0; index < rows.length; index += 1) {
    const row = rows[index];
    if (row.kind !== 'prose') continue;
    if (START_LINE.test(row.content)) { starts.push(index); continue; }
    if (END_LINE.test(row.content)) { ends.push(index); continue; }
    const prose = stripInlineCode(row.content);
    if (prose.includes(SESSION_START_MARKER) || prose.includes(SESSION_END_MARKER)) stray = true;
  }
  if (stray) return { ...base, state: 'malformed', reason: 'stray-session-marker' };
  if (starts.length === 0 && ends.length === 0) return { ...base, state: 'absent', reason: 'no-session-markers' };
  if (starts.length > 1 || ends.length > 1) return { ...base, state: 'duplicate', reason: 'multiple-session-markers' };
  if (starts.length !== 1 || ends.length !== 1 || starts[0] >= ends[0]) {
    return { ...base, state: 'malformed', reason: 'unpaired-or-nested-session-markers' };
  }
  const first = starts[0];
  const last = ends[0];
  const startOffset = rows[first].start;
  const endOffset = rows[last].start + rows[last].content.length;
  const block = document.slice(startOffset, endOffset);
  const parsed = parseSessionBlockRows(rows.slice(first, last + 1).map((row) => row.content));
  if (!parsed.ok) return { ...base, state: 'malformed', reason: parsed.reason, start: startOffset, end: endOffset, block };
  const metadata = parsed.metadata;
  return {
    ok: true, state: 'found', reason: 'ok', start: startOffset, end: endOffset, block,
    before: document.slice(0, startOffset), after: document.slice(endOffset),
    gaps: { before: document.slice(0, startOffset), after: document.slice(endOffset) },
    metadata, team: metadata.team, sessionId: metadata.sessionId, sessionDir: metadata.sessionDir,
    pluginRoot: metadata.pluginRoot, resumeCommand: metadata.resumeCommand, started: metadata.started,
  };
}

function backtickValue(line, prefix) {
  if (!line.startsWith(prefix) || !line.endsWith('\x60')) return null;
  const value = line.slice(prefix.length, -1);
  if (!value || value.includes('\x60')) return null;
  return value;
}

function parseSessionBlockRows(lines) {
  if (lines.length < 4) return { ok: false, reason: 'session-block-too-short' };
  if (!START_LINE.test(lines[0]) || !END_LINE.test(lines[lines.length - 1])) return { ok: false, reason: 'marker-line-mismatch' };
  if (lines[1] !== SESSION_HEADING) return { ok: false, reason: 'session-heading-mismatch' };
  if (lines[2] !== SESSION_AUTO_COMMENT) return { ok: false, reason: 'session-auto-comment-mismatch' };
  let cursor = 3;
  const body = lines.slice(0, -1);
  if (cursor >= body.length) return { ok: false, reason: 'resume-line-missing' };
  if (!body[cursor].startsWith(RESUME_PREFIX)) return { ok: false, reason: 'resume-line-mismatch' };
  const sessionId = backtickValue(body[cursor], RESUME_PREFIX);
  if (!sessionId) return { ok: false, reason: 'resume-session-id-malformed' };
  const resumeCommand = 'claude --agent PACT:pact-orchestrator --resume ' + sessionId;
  cursor += 1;
  if (cursor >= body.length) return { ok: false, reason: 'team-line-missing' };
  const team = backtickValue(body[cursor], TEAM_PREFIX);
  if (!team) return { ok: false, reason: 'team-line-malformed' };
  cursor += 1;
  let sessionDir = null;
  let pluginRoot = null;
  if (cursor < body.length && body[cursor].startsWith(SESSION_DIR_PREFIX)) {
    sessionDir = backtickValue(body[cursor], SESSION_DIR_PREFIX);
    if (!sessionDir) return { ok: false, reason: 'session-dir-line-malformed' };
    cursor += 1;
  }
  if (cursor < body.length && body[cursor].startsWith(PLUGIN_ROOT_PREFIX)) {
    pluginRoot = backtickValue(body[cursor], PLUGIN_ROOT_PREFIX);
    if (!pluginRoot) return { ok: false, reason: 'plugin-root-line-malformed' };
    cursor += 1;
  }
  if (cursor >= body.length || !body[cursor].startsWith(STARTED_PREFIX)) return { ok: false, reason: 'started-line-mismatch' };
  const started = body[cursor].slice(STARTED_PREFIX.length);
  if (!started) return { ok: false, reason: 'started-value-missing' };
  cursor += 1;
  if (cursor !== body.length) return { ok: false, reason: 'unexpected-session-block-line' };
  return { ok: true, metadata: { team, sessionId, sessionDir, pluginRoot, resumeCommand, started } };
}

/**
 * Parse the managed Current Session block. Never repairs malformed markers or
 * metadata: ok is true only for exactly one clean, complete block.
 */
export function parseManagedOwnership(document) {
  return baseParse(document);
}

function contextIdentity(ctx) {
  let team = null;
  let sessionId = null;
  const sources = [];
  if (isPlainObject(ctx)) {
    sources.push(ctx);
    for (const key of ['identity', 'context', 'record', 'owner', 'session']) {
      if (isPlainObject(ctx[key])) sources.push(ctx[key]);
    }
  }
  for (const source of sources) {
    if (!team) team = firstString(source.teamName, source.team_name, typeof source.team === 'string' ? source.team : null);
    if (!sessionId) sessionId = firstString(source.sessionId, source.session_id);
  }
  // A ctx carrying only its own session directory can supply identity from its context file.
  if ((!team || !sessionId) && isPlainObject(ctx)) {
    const dir = firstString(ctx.sessionDir, ctx.session_dir);
    if (dir && path.isAbsolute(dir)) {
      try {
        const parsed = JSON.parse(fs.readFileSync(path.join(dir, 'pact-session-context.json'), 'utf8'));
        if (isPlainObject(parsed)) {
          if (!team) team = firstString(parsed.team_name, parsed.teamName);
          if (!sessionId) sessionId = firstString(parsed.session_id, parsed.sessionId);
        }
      } catch { /* identity stays unknown; never assume self */ }
    }
  }
  return { team, sessionId };
}

function ownerIdentity(metadata) {
  return { team: metadata?.team ?? null, sessionId: metadata?.sessionId ?? null };
}

function sameIdentity(a, b) {
  return Boolean(a.team && a.sessionId && b.team && b.sessionId && a.team === b.team && a.sessionId === b.sessionId);
}

function verdictResult(base, verdict, reason, owner, extras = {}) {
  const preserve = verdict === 'live' || verdict === 'unknown';
  const takeoverAllowed = verdict === 'ended' || verdict === 'dead' || verdict === 'self' || verdict === 'none';
  return {
    ...base, ok: true, verdict, reason, preserve, takeoverAllowed,
    foreign: verdict !== 'self' && verdict !== 'none',
    owner, diagnostics: extras,
  };
}

function readConfinedContext(sessionsRoot, dirName) {
  const raw = readStateText(sessionsRoot, [dirName, 'pact-session-context.json'], { maxBytes: 64 * 1024 });
  if (raw === null) return { present: false };
  let parsed;
  try { parsed = JSON.parse(raw); } catch (error) { return { present: true, readable: false, reason: 'context-invalid-json' }; }
  if (!isPlainObject(parsed)) return { present: true, readable: false, reason: 'context-not-object' };
  return { present: true, readable: true, context: parsed };
}

function contextOfRecord(record) {
  return {
    team: firstString(record.team_name, record.teamName),
    sessionId: firstString(record.session_id, record.sessionId),
    processKey: firstString(record.process_key, record.processKey),
    raw: record,
  };
}

/**
 * Decide whether the managed block is owned by another live/unknown session.
 * ctx is the CURRENT session identity ({teamName, sessionId}); equality with
 * the block means self. Evidence order follows the lead ruling: identity
 * mismatch => unknown; readable session_end => ended; ESRCH => dead; alive
 * pid + readable open journal => live; everything else unknown/preserve.
 */
export function verifyLiveForeignOwner({ block, sessionsRoot, projectSlug, ctx } = {}) {
  const base = { sessionDir: null, owner: null };
  let parsed;
  if (typeof block === 'string') parsed = baseParse(block);
  else if (isPlainObject(block) && block.ok === true && typeof block.block === 'string') parsed = block;
  else parsed = baseParse(null);
  if (!parsed || parsed.ok !== true || !isPlainObject(parsed.metadata)) {
    return verdictResult(base, 'unknown', 'managed-block-malformed-or-absent', null, {
      identityMatch: false, pid: null, pidAlive: null, journal: null,
    });
  }
  const owner = ownerIdentity(parsed.metadata);
  base.owner = owner;
  const current = contextIdentity(ctx);
  if (sameIdentity(owner, current)) {
    return verdictResult(base, 'self', 'current-session-owns-block', owner, {
      identityMatch: true, pid: null, pidAlive: null, journal: null,
    });
  }
  if (!sessionsRoot || typeof sessionsRoot !== 'string' || !path.isAbsolute(sessionsRoot)) {
    return verdictResult(base, 'unknown', 'sessions-root-unavailable', owner, { identityMatch: false, pid: null, pidAlive: null, journal: null });
  }
  let canonicalRoot;
  try {
    canonicalRoot = resolveStateRoot(sessionsRoot);
    const stat = lstatOrNull(canonicalRoot);
    if (!stat || !stat.isDirectory() || stat.isSymbolicLink() || !sameUid(stat)) throw new Error('unsafe sessions root');
  } catch {
    return verdictResult(base, 'unknown', 'sessions-root-unavailable', owner, { identityMatch: false, pid: null, pidAlive: null, journal: null });
  }
  const slug = firstString(projectSlug);
  if (slug && path.basename(canonicalRoot) !== slug) {
    return verdictResult(base, 'unknown', 'sessions-root-project-slug-mismatch', owner, { identityMatch: false, pid: null, pidAlive: null, journal: null });
  }
  const candidates = [];
  const addCandidate = (name) => { if (isSafeName(name) && !candidates.includes(name)) candidates.push(name); };
  if (typeof parsed.metadata.sessionDir === 'string') addCandidate(path.basename(parsed.metadata.sessionDir));
  addCandidate(owner.sessionId);
  let directoryNames = [];
  try { directoryNames = fs.readdirSync(canonicalRoot).filter(isSafeName).sort(); } catch { directoryNames = []; }
  for (const name of directoryNames) addCandidate(name);

  let mismatch = null;
  for (const dirName of candidates) {
    let read;
    try { read = readConfinedContext(canonicalRoot, dirName); }
    catch (error) {
      // A symlinked/non-regular context is unreadable evidence, never death.
      return verdictResult(base, 'unknown', 'context-unreadable', owner, { identityMatch: false, pid: null, pidAlive: null, journal: null, dirName });
    }
    if (!read.present) continue;
    if (!read.readable) {
      return verdictResult(base, 'unknown', read.reason || 'context-unreadable', owner, { identityMatch: false, pid: null, pidAlive: null, journal: null, dirName });
    }
    const record = contextOfRecord(read.context);
    const candidateDir = path.join(canonicalRoot, dirName);
    if (!sameIdentity(owner, record)) {
      if (mismatch === null) mismatch = dirName;
      continue;
    }
    const pid = processKeyPid(record.processKey);
    const alive = pid === null ? null : pidAlive(pid);
    const journal = journalState(candidateDir);
    const diagnostics = { identityMatch: true, pid, pidAlive: alive, journal, dirName };
    base.sessionDir = candidateDir;
    if (journal && journal.readable === true && journal.ended === true) {
      return verdictResult(base, 'ended', 'identity_match_journal_session_end', owner, diagnostics);
    }
    if (alive === false) {
      return verdictResult(base, 'dead', 'identity_match_pid_esrch', owner, diagnostics);
    }
    if (alive === true && journal && journal.readable === true) {
      return verdictResult(base, 'live', 'identity_match_pid_alive_journal_open', owner, diagnostics);
    }
    return verdictResult(base, 'unknown', 'identity_match_insufficient_liveness_evidence', owner, diagnostics);
  }
  if (mismatch !== null) {
    return verdictResult(base, 'unknown', 'identity_mismatch', owner, { identityMatch: false, pid: null, pidAlive: null, journal: null, dirName: mismatch });
  }
  return verdictResult(base, 'unknown', 'owner_session_context_missing', owner, { identityMatch: false, pid: null, pidAlive: null, journal: null });
}

function safeFailure(reason, detail) {
  return { ok: false, safe: false, reason, detail };
}

/**
 * Verify the resolver RPC target before any write. The target must be one of
 * the canonical project documents under its declared containment base.
 */
export function ensureSafeTarget({
  target, resolverSource, projectDir, expectedProjectRoot, stateRoot, homeDir,
  expectedBaselinePath, baselinePath,
} = {}) {
  try {
    if (!isPlainObject(target)) return safeFailure('target_invalid', 'target must be an object');
    if (!isPlainObject(resolverSource)) return safeFailure('resolver_source_invalid', 'resolverSource missing');
    for (const key of ['module', 'function', 'pluginRoot']) {
      const value = ownString(resolverSource, key);
      if (value === null || value.trim() === '') return safeFailure('resolver_source_invalid', 'resolverSource.' + key + ' missing');
    }
    if (resolverSource.function !== 'resolve_managed_document') return safeFailure('resolver_source_mismatch', 'unexpected resolver function');
    if (resolverSource.baselineConstant !== undefined && resolverSource.baselineConstant !== BASELINE_FILENAME) {
      return safeFailure('resolver_source_mismatch', 'baseline constant mismatch');
    }
    const rawPath = absolutePath(target.path, 'target.path');
    const rawBase = absolutePath(target.base, 'target.base');
    const rawReal = absolutePath(target.realpath, 'target.realpath');
    const rawRoot = absolutePath(target.canonicalProjectRoot, 'target.canonicalProjectRoot');
    const rawProjectDir = absolutePath(projectDir, 'projectDir');
    const rawExpectedRoot = absolutePath(expectedProjectRoot, 'expectedProjectRoot');
    if (!stateRoot || typeof stateRoot !== 'string') return safeFailure('state_root_invalid', 'stateRoot missing');
    let canonicalStateRoot;
    try { canonicalStateRoot = resolveStateRoot(stateRoot); } catch (error) { return safeFailure('state_root_invalid', String(error.message || error)); }

    let baseReal;
    let rootReal;
    let projectDirReal;
    let expectedRootReal;
    try {
      baseReal = fs.realpathSync(rawBase);
      rootReal = fs.realpathSync(rawRoot);
      projectDirReal = fs.realpathSync(rawProjectDir);
      expectedRootReal = fs.realpathSync(rawExpectedRoot);
      if (!fs.statSync(baseReal).isDirectory() || !fs.statSync(rootReal).isDirectory() || !fs.statSync(projectDirReal).isDirectory() || !fs.statSync(expectedRootReal).isDirectory()) {
        return safeFailure('target_parent_not_directory', 'project directories must be real directories');
      }
    } catch (error) { return safeFailure('target_parent_unresolvable', String(error.message || error)); }
    if (rootReal !== expectedRootReal) return safeFailure('expected_project_root_mismatch', 'expected root differs from resolver root');
    if (baseReal !== rootReal && !isWithin(rootReal, baseReal)) return safeFailure('project_root_base_mismatch', 'document base does not enclose resolver root');
    if (!isWithin(projectDirReal, baseReal)) return safeFailure('project_dir_outside_base', 'projectDir lies outside document base');

    // User-global refusal: never the home CLAUDE.md or ~/.claude/CLAUDE.md.
    let homeReal = null;
    try {
      const rawHome = typeof homeDir === 'string' && path.isAbsolute(homeDir) ? homeDir : os.homedir();
      homeReal = fs.realpathSync(rawHome);
      const forbidden = [path.join(homeReal, 'CLAUDE.md'), path.join(homeReal, '.claude', 'CLAUDE.md')];
      for (const candidate of [path.resolve(rawPath), path.resolve(rawReal), baseReal]) {
        if (forbidden.includes(candidate)) return safeFailure('user_global_document_refused', candidate);
      }
    } catch { /* home unavailable cannot be compared; project document checks still apply */ }

    const allowedTargets = [path.join(baseReal, 'CLAUDE.md'), path.join(baseReal, '.claude', 'CLAUDE.md')];
    const resolvedRawTarget = path.resolve(rawPath);
    if (path.basename(resolvedRawTarget) !== 'CLAUDE.md') return safeFailure('target_not_canonical_document', rawPath);
    let parentReal = null;
    try { parentReal = fs.realpathSync(path.dirname(resolvedRawTarget)); } catch { parentReal = null; }
    let canonicalTarget = parentReal ? path.join(parentReal, 'CLAUDE.md') : null;
    if (canonicalTarget === null && resolvedRawTarget === path.join(baseReal, '.claude', 'CLAUDE.md')) {
      canonicalTarget = path.join(baseReal, '.claude', 'CLAUDE.md');
    }
    if (!canonicalTarget || !allowedTargets.includes(canonicalTarget) || rawReal !== canonicalTarget) {
      return safeFailure('target_outside_resolver_base', rawReal);
    }
    const parentEntry = lstatOrNull(path.dirname(resolvedRawTarget));
    if (parentEntry === null) {
      // A fresh project may not yet have its .claude directory. Allow that only
      // for the resolver's canonical absent document path under the real base.
      const absentNested = path.join(baseReal, '.claude', 'CLAUDE.md');
      if (resolvedRawTarget !== absentNested || rawReal !== absentNested || target.exists === true) {
        return safeFailure('target_parent_missing', path.dirname(resolvedRawTarget));
      }
    } else {
      if (parentEntry.isSymbolicLink() || !parentEntry.isDirectory()) return safeFailure('target_parent_unsafe', path.dirname(resolvedRawTarget));
      if (parentReal !== path.dirname(canonicalTarget)) return safeFailure('target_parent_symlink_escape', parentReal);
    }
    let targetStat = null;
    try { targetStat = lstatOrNull(resolvedRawTarget); } catch (error) { return safeFailure('target_unreadable', String(error.message || error)); }
    if (targetStat !== null) {
      if (targetStat.isSymbolicLink()) return safeFailure('target_symlink_refused', resolvedRawTarget);
      if (!targetStat.isFile()) return safeFailure('target_not_regular_file', resolvedRawTarget);
    }
    if (typeof target.exists === 'boolean' && target.exists !== (targetStat !== null)) {
      return safeFailure('target_existence_mismatch', 'resolver exists flag differs from filesystem');
    }
    const baselineCandidate = expectedBaselinePath || baselinePath;
    if (baselineCandidate !== undefined) {
      const rawBaseline = absolutePath(baselineCandidate, 'baselinePath');
      // stateRoot may be addressed through a canonical alias (for example /tmp -> /private/tmp).
      // Compare canonical paths for the baseline file's nearest existing ancestor plus its tail.
      let baselineCanonical = path.resolve(rawBaseline);
      try {
        let ancestor = baselineCanonical;
        const tail = [];
        while (lstatOrNull(ancestor) === null) {
          const parent = path.dirname(ancestor);
          if (parent === ancestor) break;
          tail.unshift(path.basename(ancestor));
          ancestor = parent;
        }
        const canonicalAncestor = fs.realpathSync(ancestor);
        baselineCanonical = path.join(canonicalAncestor, ...tail);
      } catch { return safeFailure('baseline_path_unresolvable', rawBaseline); }
      if (!isWithin(baselineCanonical, canonicalStateRoot)) return safeFailure('baseline_outside_state_root', rawBaseline);
    }
    return {
      ok: true, safe: true, reason: 'ok', path: resolvedRawTarget, base: baseReal, realpath: canonicalTarget,
      canonicalProjectRoot: rootReal, parentRealpath: parentReal, existed: targetStat !== null,
    };
  } catch (error) {
    return safeFailure('target_validation_error', String(error && error.message ? error.message : error));
  }
}

function sleepMs(milliseconds) {
  const wait = Math.max(1, Math.min(1000, Math.floor(milliseconds)));
  try { Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, wait); }
  catch { const end = Date.now() + wait; while (Date.now() < end) { /* bounded fallback */ } }
}

function processStartIdentity(pid) {
  try {
    if (process.platform === 'linux') {
      const stat = fs.readFileSync('/proc/' + pid + '/stat', 'utf8');
      const close = stat.lastIndexOf(')');
      if (close === -1) return null;
      const fields = stat.slice(close + 2).trim().split(/\s+/);
      const start = fields[19];
      return start && /^\d+$/.test(start) ? 'linux-starttime:' + start : null;
    }
    if (process.platform === 'darwin' || process.platform === 'freebsd') {
      const result = spawnSync('ps', ['-o', 'lstart=', '-p', String(pid)], { encoding: 'utf8', timeout: 1500 });
      if (result.status !== 0 || typeof result.stdout !== 'string') return null;
      const value = result.stdout.trim().replace(/\s+/g, ' ');
      return value ? 'ps-lstart:' + value : null;
    }
  } catch { return null; }
  return null;
}

function lockNameFor(canonicalTarget) {
  return crypto.createHash('sha256').update(canonicalTarget, 'utf8').digest('hex') + '.lock';
}

function validLockRecord(stored) {
  return isPlainObject(stored) && typeof stored.token === 'string' && stored.token.length > 0
    && Number.isInteger(stored.pid) && stored.pid > 0
    && typeof stored.start === 'string' && stored.start.length > 0
    && typeof stored.targetPath === 'string';
}

// Dead-owner proof only; an alive pid with a mismatched start token is PID reuse.
// Unknown liveness or missing/ambiguous start identity is never stale.
function storedLockStaleness(stored) {
  const alive = pidAlive(stored.pid);
  if (alive === false) return { stale: true, reason: 'holder_dead' };
  if (alive === true && stored.identityKind === 'process-start') {
    const liveStart = processStartIdentity(stored.pid);
    if (liveStart && liveStart !== stored.start) return { stale: true, reason: 'holder_pid_reused' };
    return { stale: false, reason: 'held_by_live_owner' };
  }
  return { stale: false, reason: alive === null ? 'holder_liveness_unknown' : 'held_by_live_or_reused_owner' };
}

/**
 * Cross-process cooperative lock under <stateRoot>/project-memory-locks.
 * Bounded synchronous acquire. A lock held by a live/unknown/malformed owner is
 * never stolen; only a provably dead (ESRCH) or PID-reused owner is reclaimed.
 */
export function acquireOwnershipLock({ stateRoot, targetPath, timeoutMs = 5000, pollMs = 50 } = {}) {
  let lockDir;
  let lockFile;
  let canonicalTarget;
  try {
    canonicalTarget = path.resolve(absolutePath(targetPath, 'targetPath'));
    if (!stateRoot || typeof stateRoot !== 'string') throw new Error('stateRoot missing');
    lockDir = ensurePrivateDir(stateRoot, [LOCK_DIRECTORY], { mode: 0o700 });
    lockFile = path.join(lockDir, lockNameFor(canonicalTarget));
  } catch (error) {
    return { ok: false, code: 'LOCK_UNSAFE', reason: 'lock_root_unavailable: ' + String(error && error.message ? error.message : error), attempts: 0 };
  }
  const timeout = Number.isFinite(timeoutMs) && timeoutMs >= 0 ? Math.floor(timeoutMs) : 5000;
  const poll = Number.isFinite(pollMs) && pollMs > 0 ? Math.floor(pollMs) : 50;
  const deadline = Date.now() + timeout;
  const token = crypto.randomBytes(24).toString('hex');
  const startIdentity = processStartIdentity(process.pid);
  const payload = {
    token, pid: process.pid,
    start: startIdentity || ('wall:' + Date.now()),
    identityKind: startIdentity ? 'process-start' : 'wallclock-fallback',
    targetPath: canonicalTarget,
    createdAt: new Date().toISOString(),
  };
  const bytes = Buffer.from(JSON.stringify(payload) + '\n', 'utf8');
  const noFollow = typeof fs.constants.O_NOFOLLOW === 'number' ? fs.constants.O_NOFOLLOW : 0;
  const cloexec = typeof fs.constants.O_CLOEXEC === 'number' ? fs.constants.O_CLOEXEC : 0;
  const flags = fs.constants.O_WRONLY | fs.constants.O_CREAT | fs.constants.O_EXCL | noFollow | cloexec;
  let attempts = 0;
  let lastReason = 'lock_busy';
  while (true) {
    attempts += 1;
    let fd;
    let tempCreated = false;
    let stage = 'open-temp';
    // Publish the lock atomically: write and fsync a private temp, then hard-link
    // it to the final name (link fails EEXIST instead of overwriting). A waiter
    // that observes the final name therefore sees the complete owner payload,
    // never the empty/partial file an O_EXCL-then-write race would expose.
    const temporary = lockFile + '.tmp-' + process.pid + '-' + crypto.randomBytes(8).toString('hex');
    try {
      fd = fs.openSync(temporary, flags, 0o600);
      tempCreated = true;
      const stat = fs.fstatSync(fd);
      if (!stat.isFile() || !sameUid(stat)) throw new Error('lock file is not a regular owned file');
      fs.fchmodSync(fd, 0o600);
      let offset = 0;
      while (offset < bytes.length) offset += fs.writeSync(fd, bytes, offset, bytes.length - offset, null);
      fs.fsyncSync(fd);
      fs.closeSync(fd);
      fd = undefined;
      stage = 'link';
      fs.linkSync(temporary, lockFile);
      try { fs.unlinkSync(temporary); tempCreated = false; } catch { /* private temp is diagnostic only */ }
      let released = false;
      const release = () => {
        if (released) return { released: false, reason: 'already_released', lockPath: lockFile };
        try {
          const raw = readStateText(stateRoot, [LOCK_DIRECTORY, path.basename(lockFile)], { maxBytes: 64 * 1024 });
          if (raw === null) { released = true; return { released: false, reason: 'missing', lockPath: lockFile }; }
          let stored;
          try { stored = JSON.parse(raw); } catch { return { released: false, reason: 'malformed_lock', lockPath: lockFile }; }
          if (!isPlainObject(stored) || stored.token !== token) return { released: false, reason: 'wrong_token', lockPath: lockFile };
          const entry = lstatOrNull(lockFile);
          if (entry === null) { released = true; return { released: false, reason: 'missing', lockPath: lockFile }; }
          if (entry.isSymbolicLink() || !entry.isFile() || !sameUid(entry)) return { released: false, reason: 'lock_unsafe', lockPath: lockFile };
          fs.unlinkSync(lockFile);
          released = true;
          return { released: true, lockPath: lockFile };
        } catch (error) {
          return { released: false, reason: 'release_error: ' + String(error && error.message ? error.message : error), lockPath: lockFile };
        }
      };
      return { ok: true, lockPath: lockFile, token, attempts, release };
    } catch (error) {
      if (fd !== undefined) { try { fs.closeSync(fd); } catch { /* closed */ } }
      if (tempCreated) { try { fs.unlinkSync(temporary); } catch { /* own private temp only; never lockFile */ } }
      const code = error && error.code;
      if (code === 'ELOOP') return { ok: false, code: 'LOCK_UNSAFE', reason: 'symlinked lock file', attempts };
      if (stage === 'open-temp' && code === 'EEXIST') continue; // random temp-name collision; final untouched
      if (stage !== 'link' || code !== 'EEXIST') {
        if (error && error.code === STATE_PATH_UNSAFE) return { ok: false, code: 'LOCK_UNSAFE', reason: String(error.message), attempts };
        if (code === 'EISDIR' || code === 'ENOTDIR' || code === 'ENXIO') return { ok: false, code: 'LOCK_UNSAFE', reason: String(error.message || error), attempts };
        return { ok: false, code: 'LOCK_UNSAFE', reason: String(error && error.message ? error.message : error), attempts };
      }
      let raw;
      try {
        const entry = lstatOrNull(lockFile);
        if (entry === null) continue;
        if (entry.isSymbolicLink() || !entry.isFile() || !sameUid(entry)) {
          return { ok: false, code: 'LOCK_UNSAFE', reason: 'existing lock path is not a regular owned file', attempts };
        }
        raw = readStateText(stateRoot, [LOCK_DIRECTORY, path.basename(lockFile)], { maxBytes: 64 * 1024 });
      } catch (inspectError) {
        return { ok: false, code: 'LOCK_UNSAFE', reason: String(inspectError && inspectError.message ? inspectError.message : inspectError), attempts };
      }
      if (raw === null) continue;
      let stored = null;
      try { stored = JSON.parse(raw); } catch { stored = null; }
      const validStored = validLockRecord(stored);
      if (!validStored) return { ok: false, code: 'LOCK_INVALID', reason: 'existing lock metadata is malformed; refusing to reclaim unknown owner', attempts };
      if (path.resolve(stored.targetPath) !== canonicalTarget) {
        return { ok: false, code: 'LOCK_INVALID', reason: 'existing lock targets a different path; refusing to reclaim', attempts };
      }
      const staleness = storedLockStaleness(stored);
      if (!staleness.stale) lastReason = staleness.reason;
      if (staleness.stale) {
        // Reclaim under a separate O_EXCL guard. Without it two contenders that
        // both observed the same dead lock could race a path rename: the slower
        // one would rename the *new live lock* a faster contender just published
        // (ABA). Only the guard holder may unlink a stale lock, and it re-reads
        // and re-proves staleness after taking the guard before doing so.
        const guardFile = lockFile + '.reclaim';
        let guardFd;
        let holdingGuard = false;
        let outcome = 'wait';
        try {
          try {
            guardFd = fs.openSync(guardFile, flags, 0o600);
            holdingGuard = true;
            fs.fchmodSync(guardFd, 0o600);
            fs.closeSync(guardFd);
            guardFd = undefined;
          } catch (guardError) {
            if (guardFd !== undefined) { try { fs.closeSync(guardFd); } catch { /* closed */ } guardFd = undefined; }
            if (guardError && guardError.code === 'EEXIST') {
              lastReason = 'stale_reclaim_in_progress';
            } else if (guardError && guardError.code === 'ELOOP') {
              return { ok: false, code: 'LOCK_UNSAFE', reason: 'symlinked reclaim guard', attempts };
            } else {
              return { ok: false, code: 'LOCK_UNSAFE', reason: 'stale reclaim guard failed: ' + String(guardError && guardError.message ? guardError.message : guardError), attempts };
            }
          }
          if (holdingGuard) {
            const freshRaw = readStateText(stateRoot, [LOCK_DIRECTORY, path.basename(lockFile)], { maxBytes: 64 * 1024 });
            if (freshRaw === null) {
              lastReason = 'lock_released_during_reclaim';
            } else {
              let freshStored = null;
              try { freshStored = JSON.parse(freshRaw); } catch { freshStored = null; }
              if (!validLockRecord(freshStored)) {
                return { ok: false, code: 'LOCK_INVALID', reason: 'existing lock metadata is malformed; refusing to reclaim unknown owner', attempts };
              }
              if (path.resolve(freshStored.targetPath) !== canonicalTarget) {
                return { ok: false, code: 'LOCK_INVALID', reason: 'existing lock targets a different path; refusing to reclaim', attempts };
              }
              const freshStaleness = storedLockStaleness(freshStored);
              if (!freshStaleness.stale) {
                lastReason = freshStaleness.reason;
              } else {
                try { fs.unlinkSync(lockFile); } catch (unlinkError) {
                  if (!(unlinkError && unlinkError.code === 'ENOENT')) throw unlinkError;
                }
                outcome = 'retry';
              }
            }
          }
        } catch (reclaimError) {
          return { ok: false, code: 'LOCK_UNSAFE', reason: 'stale lock reclaim failed: ' + String(reclaimError && reclaimError.message ? reclaimError.message : reclaimError), attempts };
        } finally {
          if (guardFd !== undefined) { try { fs.closeSync(guardFd); } catch { /* closed */ } }
          if (holdingGuard) { try { fs.unlinkSync(guardFile); } catch { /* own guard; leftover blocks reclaim safely, never steals */ } }
        }
        if (outcome === 'retry') continue;
      }
      const remaining = deadline - Date.now();
      if (remaining <= 0) {
        return { ok: false, code: 'LOCK_TIMEOUT', reason: lastReason, attempts };
      }
      sleepMs(Math.min(poll, remaining));
    }
  }
}

function utf8SurrogatePass(text) {
  const bytes = [];
  for (let index = 0; index < text.length; index += 1) {
    const code = text.charCodeAt(index);
    if (code < 0x80) bytes.push(code);
    else if (code < 0x800) bytes.push(0xC0 | (code >> 6), 0x80 | (code & 0x3F));
    else if (code >= 0xD800 && code <= 0xDBFF && index + 1 < text.length) {
      const next = text.charCodeAt(index + 1);
      if (next >= 0xDC00 && next <= 0xDFFF) {
        const cp = 0x10000 + ((code - 0xD800) << 10) + (next - 0xDC00);
        bytes.push(0xF0 | (cp >> 18), 0x80 | ((cp >> 12) & 0x3F), 0x80 | ((cp >> 6) & 0x3F), 0x80 | (cp & 0x3F));
        index += 1;
      } else {
        bytes.push(0xE0 | (code >> 12), 0x80 | ((code >> 6) & 0x3F), 0x80 | (code & 0x3F));
      }
    } else if (code >= 0xD800 && code <= 0xDFFF) {
      // Python utf-8 surrogatepass encodes lone surrogates in three bytes.
      bytes.push(0xE0 | (code >> 12), 0x80 | ((code >> 6) & 0x3F), 0x80 | (code & 0x3F));
    } else {
      bytes.push(0xE0 | (code >> 12), 0x80 | ((code >> 6) & 0x3F), 0x80 | (code & 0x3F));
    }
  }
  return Buffer.from(bytes);
}

export function sha256Hex(text) {
  return crypto.createHash('sha256').update(utf8SurrogatePass(String(text))).digest('hex');
}

function bestEffortPinState(document, prior) {
  const priorState = prior && typeof prior.state === 'string' ? prior.state : null;
  const priorCount = prior && Number.isInteger(prior.count) ? prior.count : null;
  try {
    const rows = scanRows(document);
    const fences = classifyFences(rows);
    if (!fences.unknown) {
      const starts = [];
      const ends = [];
      rows.forEach((row, index) => {
        if (row.kind !== 'prose') return;
        if (row.content.trim() === PINNED_START_MARKER) starts.push(index);
        if (row.content.trim() === PINNED_END_MARKER) ends.push(index);
      });
      if (starts.length === 1 && ends.length === 1 && starts[0] < ends[0]) {
        const inner = rows.slice(starts[0] + 1, ends[0]);
        const hasHeading = inner.some((row) => row.kind === 'prose' && row.content.trim() === '## Pinned Context');
        if (!hasHeading) return { state: 'not_found', count: null };
        if (priorState === 'found' && priorCount !== null) return { state: 'found', count: priorCount };
        let estimate = 0;
        for (const row of inner) {
          if (row.kind === 'prose' && /^ {0,3}(?:[-*+]|\d+[.)])[ \t]+\S/.test(row.content)) estimate += 1;
        }
        return { state: 'found', count: estimate };
      }
    }
  } catch { /* fall back below */ }
  // A stale prior baseline does not prove pins exist in this document. Unknown
  // fence structure falls back to the conservative not_found state (count None).
  return { state: 'not_found', count: null };
}

/**
 * Compute a pinned-shaped baseline for a final document. path is the document
 * target path (pinned baseline field path), base its containment base
 * directory, prior an optional previous baseline object.
 */
export function computeBaseline({ document, base, path: documentPath, prior } = {}) {
  if (typeof document !== 'string') throw new TypeError('pact-dsh: computeBaseline document must be a string');
  if (typeof base !== 'string' || !base) throw new TypeError('pact-dsh: computeBaseline base must be a non-empty string');
  if (typeof documentPath !== 'string' || !documentPath) throw new TypeError('pact-dsh: computeBaseline path must be a non-empty string');
  const previous = isPlainObject(prior) ? prior : {};
  const pins = bestEffortPinState(document, previous);
  return {
    ...previous,
    base,
    path: documentPath,
    hash: sha256Hex(document),
    count: pins.count,
    state: pins.state,
  };
}

/** Read an existing claude-md-baseline.json safely (bounded, regular file, no mutation). */
export function readBaseline(baselinePath) {
  try {
    const rawPath = absolutePath(baselinePath, 'baselinePath');
    const stat = fs.lstatSync(rawPath);
    if (stat.isSymbolicLink() || !stat.isFile() || stat.size > 64 * 1024) return null;
    const noFollow = typeof fs.constants.O_NOFOLLOW === 'number' ? fs.constants.O_NOFOLLOW : 0;
    const fd = fs.openSync(rawPath, fs.constants.O_RDONLY | noFollow);
    try {
      const checked = fs.fstatSync(fd);
      if (!checked.isFile() || checked.size > 64 * 1024) return null;
      const parsed = JSON.parse(fs.readFileSync(fd, 'utf8'));
      return isPlainObject(parsed) ? parsed : null;
    } finally { try { fs.closeSync(fd); } catch { /* closed */ } }
  } catch { return null; }
}

/**
 * Narrow ownership merge: replace ONLY the exact managed block bytes in the
 * latest current document with A's exact block. Host bytes outside the block
 * are retained from currentDocument verbatim. No whole-document snapshot write.
 */
export function mergeOwnership({ currentDocument, foreignBlock, bBaseline, snapshot } = {}) {
  const fail = (reason) => ({ ok: false, changed: false, document: null, block: null, baseline: null, reason });
  if (typeof currentDocument !== 'string') return fail('current_document_missing');
  const current = baseParse(currentDocument);
  if (!current.ok) return fail('current_document_' + current.reason);
  let foreignExact = null;
  if (typeof foreignBlock === 'string') foreignExact = foreignBlock;
  else if (isPlainObject(foreignBlock)) {
    if (typeof foreignBlock.block === 'string') foreignExact = foreignBlock.block;
    else if (typeof foreignBlock.exact === 'string') foreignExact = foreignBlock.exact;
  }
  if (typeof foreignExact !== 'string') return fail('foreign_block_missing');
  const foreign = baseParse(foreignExact);
  if (!foreign.ok) return fail('foreign_block_malformed:' + foreign.reason);
  const nextDocument = current.before + foreignExact + current.after;
  const changed = nextDocument !== currentDocument;
  const snap = isPlainObject(snapshot) ? snapshot : {};
  const priorA = isPlainObject(bBaseline) ? bBaseline : {};
  const priorSnapshot = isPlainObject(snap.baseline) ? snap.baseline : {};
  const prior = { ...priorA, ...priorSnapshot };
  const base = firstString(snap.base, priorSnapshot.base, priorA.base);
  const documentPath = firstString(snap.path, priorSnapshot.path, priorA.path);
  if (!base || !documentPath) return fail('baseline_base_or_path_missing');
  const baseline = computeBaseline({ document: nextDocument, base, path: documentPath, prior });
  return {
    ok: true, changed, document: nextDocument, block: foreignExact, baseline,
    reason: changed ? 'merged-exact-foreign-block' : 'already-owned',
    baselinePath: firstString(snap.baselinePath, snap.baseline_file) ?? null,
    before: current.before, after: current.after,
  };
}

export const __testing = { scanRows, classifyFences, utf8SurrogatePass };
