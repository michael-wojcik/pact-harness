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
import { pidAlive, processKeyPid } from './reconcile.js';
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


// Physical identity for a target file or an absent target beneath an existing
// directory. The advisory lock is keyed by this canonical spelling, never by a
// caller-supplied lexical alias. Existing targets must be regular non-symlink
// files; absent tails may contain only plain basenames. Only ENOENT permits
// ascending to a parent; every other lstat failure is terminal (fail closed).
function canonicalizeLockTarget(targetPath) {
  const absolute = path.resolve(absolutePath(targetPath, 'targetPath'));
  if (absolute.endsWith(path.sep)) throw new Error('target path has a trailing separator');
  let leafStat = null;
  try { leafStat = fs.lstatSync(absolute); }
  catch (error) {
    if (!error || error.code !== 'ENOENT') throw new Error('target cannot be resolved: ' + String(error && error.message ? error.message : error));
  }
  if (leafStat !== null) {
    if (leafStat.isSymbolicLink()) throw new Error('target is a symlink: ' + absolute);
    if (!leafStat.isFile()) throw new Error('target is not a regular file: ' + absolute);
    let physical;
    try { physical = fs.realpathSync(absolute); }
    catch (error) { throw new Error('target realpath failed: ' + String(error && error.message ? error.message : error)); }
    const physicalStat = fs.lstatSync(physical);
    if (physicalStat.isSymbolicLink() || !physicalStat.isFile()) throw new Error('resolved target is not a regular file: ' + physical);
    if (!path.isAbsolute(physical) || physical.endsWith(path.sep)) throw new Error('resolved target is not an absolute file path: ' + physical);
    return physical;
  }
  let cursor = path.dirname(absolute);
  const tail = [path.basename(absolute)];
  while (true) {
    let entry;
    try { entry = fs.lstatSync(cursor); }
    catch (error) {
      if (error && error.code === 'ENOENT') {
        const parent = path.dirname(cursor);
        if (parent === cursor) throw new Error('no existing ancestor for target: ' + absolute);
        tail.unshift(path.basename(cursor));
        cursor = parent;
        continue;
      }
      throw new Error('target ancestor cannot be resolved: ' + String(error && error.message ? error.message : error));
    }
    let realAncestor;
    try {
      if (!entry.isSymbolicLink() && !entry.isDirectory()) throw new Error('target ancestor is not a directory: ' + cursor);
      realAncestor = fs.realpathSync(cursor);
      const ancestorStat = fs.lstatSync(realAncestor);
      if (ancestorStat.isSymbolicLink() || !ancestorStat.isDirectory()) throw new Error('resolved target ancestor is not a real directory: ' + realAncestor);
    } catch (error) { throw new Error('target ancestor unresolved: ' + String(error && error.message ? error.message : error)); }
    for (const part of tail) {
      if (typeof part !== 'string' || part.length === 0 || part === '.' || part === '..' || part.includes('/') || part.includes('\\') || part.includes('\0') || part === path.sep) {
        throw new Error('missing target tail contains an unsafe component');
      }
    }
    const canonical = path.join(realAncestor, ...tail);
    if (!path.isAbsolute(canonical) || canonical.endsWith(path.sep)) throw new Error('canonical target is not an absolute file path');
    return canonical;
  }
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
  // Recognition uses the same pinned Markdown boundary grammar as pin-state
  // counting: top-level fences and HTML block types 1-5 can hide or make
  // marker rows uncertain. The guard is deliberately narrower than the
  // pinned locator when a boundary is uncertain: it never writes through it.
  const doc = parsePinnedMarkdown(document);
  if (doc.boundary !== null) {
    return { ...base, state: 'unknown', reason: 'uncertain-markdown-boundary:' + (doc.boundaryCause || 'UNKNOWN') };
  }
  for (const line of doc.lines) {
    if (line.kind !== MD_PROSE || !line.inHtml) continue;
    if (markdownHasStray(line.content, SESSION_START_MARKER) || markdownHasStray(line.content, SESSION_END_MARKER)) {
      return { ...base, state: 'unknown', reason: 'markers-inside-html-block' };
    }
  }
  const located = findMarkdownBlock(doc, SESSION_START_MARKER, SESSION_END_MARKER);
  if (located.state !== 'FOUND') {
    if (located.state === 'ABSENT') return { ...base, state: 'absent', reason: 'no-session-markers' };
    if (located.state === 'DUPLICATE') return { ...base, state: 'duplicate', reason: 'multiple-session-markers' };
    if (located.state === 'MALFORMED') {
      return { ...base, state: 'malformed', reason: located.cause === 'STRAY' ? 'stray-session-marker' : 'unpaired-or-nested-session-markers' };
    }
    return { ...base, state: 'unknown', reason: 'uncertain-session-marker-location' };
  }
  const rows = scanRows(document);
  const first = located.spans[0][0];
  const last = located.spans[0][1];
  const startOffset = rows[first].start + (rows[first].hasBom ? 1 : 0);
  const endOffset = rows[last].start + (rows[last].hasBom ? 1 : 0) + rows[last].content.length;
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

function readConfinedContext(sessionsRoot, dirSegments) {
  const dirs = Array.isArray(dirSegments) ? dirSegments : [dirSegments];
  const raw = readStateText(sessionsRoot, [...dirs, 'pact-session-context.json'], { maxBytes: 64 * 1024 });
  if (raw === null) return { present: false };
  let parsed;
  try { parsed = JSON.parse(raw); } catch (error) { return { present: true, readable: false, reason: 'context-invalid-json' }; }
  if (!isPlainObject(parsed)) return { present: true, readable: false, reason: 'context-not-object' };
  return { present: true, readable: true, context: parsed };
}

const MAX_JOURNAL_BYTES = 4 * 1024 * 1024;

/**
 * Guard-local, confined final-lifecycle reader. Unlike reconcile.journalState's
 * historical everEnded view (kept intact for its other consumers), a resumed
 * session appends a later session_start after an earlier session_end: only a
 * terminal session_end proves the owner ended. Any confinement refusal
 * (symlink, non-regular, foreign, oversized, unreadable) is distinct evidence
 * that must preserve, never a death inference even when the PID is ESRCH.
 */
function readConfinedFinalLifecycle(sessionsRoot, dirSegments) {
  const dirs = Array.isArray(dirSegments) ? dirSegments : [dirSegments];
  let raw;
  try {
    raw = readStateText(sessionsRoot, [...dirs, 'session-journal.jsonl'], { maxBytes: MAX_JOURNAL_BYTES });
  } catch (error) {
    return {
      present: true, readable: false, reason: 'journal-unreadable', confinementRefused: true,
      error: String(error && error.message ? error.message : error),
    };
  }
  if (raw === null) return { present: false, readable: false, reason: 'journal-missing', confinementRefused: false };
  let lastLifecycle = null;
  let startCount = 0;
  try {
    for (const line of raw.split(/\r\n|\n|\r/)) {
      if (line.trim() === '') continue;
      const row = JSON.parse(line);
      if (!isPlainObject(row)) throw new Error('journal row is not an object');
      if (row.type === 'session_start' || row.type === 'session_end') {
        lastLifecycle = row.type;
        if (row.type === 'session_start') startCount += 1;
      }
    }
  } catch (error) {
    return {
      present: true, readable: false, reason: 'journal-unreadable', confinementRefused: false,
      error: String(error && error.message ? error.message : error),
    };
  }
  return {
    present: true, readable: true, ended: lastLifecycle === 'session_end',
    lastLifecycle, startCount, confinementRefused: false,
  };
}

function contextOfRecord(record) {
  return {
    team: firstString(record.team_name, record.teamName),
    sessionId: firstString(record.session_id, record.sessionId),
    processKey: firstString(record.process_key, record.processKey),
    raw: record,
  };
}

const MAX_SESSIONS_DISCOVERY_ENTRIES = 4096;

// Inspect one direct child of an already validated canonical directory.
// Missing entries are distinct from unsafe entries (symlinks, foreign-owned
// or non-canonical directories, and special files), which always refuse.
function inspectConfinedDirectoryEntry(parent, name) {
  const candidate = path.join(parent, name);
  let stat;
  try { stat = lstatOrNull(candidate); } catch { return { status: 'unsafe' }; }
  if (stat === null) return { status: 'missing' };
  if (stat.isSymbolicLink()) return { status: 'unsafe' };
  if (stat.isFile()) return { status: 'file' };
  if (!stat.isDirectory() || !sameUid(stat)) return { status: 'unsafe' };
  try {
    if (fs.realpathSync(candidate) !== candidate) return { status: 'unsafe' };
  } catch { return { status: 'unsafe' }; }
  return { status: 'directory', path: candidate };
}

// metadata.sessionDir is an untrusted hint. Validate its lexical shape,
// map only the two allowlisted relative components (slug, session) onto the
// canonical container, and never read through the hinted leaf itself.
function resolveSessionDirHint(hint, container, rawContainer) {
  if (typeof hint !== 'string' || hint.length === 0 || hint.includes('\0')
      || hint.includes('\\') || !hint.startsWith('/')) {
    return { ok: false, reason: 'session-dir-hint-invalid' };
  }
  const parts = hint.split('/');
  if (parts[0] !== '') return { ok: false, reason: 'session-dir-hint-invalid' };
  const segments = parts.slice(1);
  if (segments.length < 3) return { ok: false, reason: 'session-dir-hint-invalid' };
  for (const segment of segments) {
    if (!segment || segment === '.' || segment === '..') return { ok: false, reason: 'session-dir-hint-invalid' };
  }
  const slugName = segments[segments.length - 2];
  const dirName = segments[segments.length - 1];
  if (!isSafeName(slugName) || !isSafeName(dirName)) return { ok: false, reason: 'session-dir-hint-invalid' };
  const prefix = '/' + segments.slice(0, -2).join('/');
  const aliases = new Set([container, rawContainer].filter(Boolean).map((value) => path.resolve(value)));
  if (!aliases.has(prefix)) {
    let resolved = null;
    try { resolved = fs.realpathSync(prefix); } catch {
      return { ok: false, reason: 'session-dir-hint-outside-container' };
    }
    if (resolved !== container) return { ok: false, reason: 'session-dir-hint-outside-container' };
  }
  return { ok: true, slugName, dirName };
}

// Fixed-budget, two-level confined discovery beneath the canonical shared
// sessions container (<stateRoot>/pact-sessions/<slug>/<session>). Any
// unsafe/unreadable entry could hide or duplicate the owner, so it refuses.
function discoverConfinedOwnerCandidates({ container, rawContainer, hint, hintPresent }) {
  let mappedHint = null;
  if (hintPresent) {
    mappedHint = resolveSessionDirHint(hint, container, rawContainer);
    if (!mappedHint.ok) return mappedHint;
  }
  let names;
  try { names = fs.readdirSync(container); } catch {
    return { ok: false, reason: 'sessions-container-unreadable' };
  }
  names.sort();
  let remainingBudget = MAX_SESSIONS_DISCOVERY_ENTRIES - names.length;
  if (remainingBudget < 0) return { ok: false, reason: 'sessions-discovery-budget-exhausted' };
  const slugDirs = [];
  for (const name of names) {
    if (!isSafeName(name)) continue;
    const info = inspectConfinedDirectoryEntry(container, name);
    if (info.status === 'file') continue;
    if (info.status !== 'directory') {
      return { ok: false, reason: 'sessions-container-entry-unsafe', extras: { slugName: name } };
    }
    slugDirs.push(name);
  }
  const candidates = [];
  const seen = new Set();
  if (mappedHint !== null && slugDirs.includes(mappedHint.slugName)) {
    const slugPath = path.join(container, mappedHint.slugName);
    const info = inspectConfinedDirectoryEntry(slugPath, mappedHint.dirName);
    if (info.status === 'directory') {
      const key = mappedHint.slugName + '/' + mappedHint.dirName;
      seen.add(key);
      candidates.push({ slugName: mappedHint.slugName, dirName: mappedHint.dirName, path: info.path, explicit: true });
    } else if (info.status !== 'missing') {
      // Existing non-directory, symlink, or foreign target: never fall back.
      return { ok: false, reason: 'session-dir-hint-unsafe', extras: { slugName: mappedHint.slugName, dirName: mappedHint.dirName } };
    }
    // A syntactically confined but nonexistent hint may fall through to
    // bounded discovery only; the hint is never followed or created.
  }
  for (const slugName of slugDirs) {
    const slugPath = path.join(container, slugName);
    let entries;
    try { entries = fs.readdirSync(slugPath); } catch {
      return { ok: false, reason: 'sessions-discovery-unreadable', extras: { slugName } };
    }
    entries.sort();
    remainingBudget -= entries.length;
    if (remainingBudget < 0) return { ok: false, reason: 'sessions-discovery-budget-exhausted', extras: { slugName } };
    for (const dirName of entries) {
      if (!isSafeName(dirName)) continue;
      const key = slugName + '/' + dirName;
      if (seen.has(key)) continue;
      const info = inspectConfinedDirectoryEntry(slugPath, dirName);
      if (info.status === 'file') continue;
      if (info.status !== 'directory') {
        return { ok: false, reason: 'sessions-discovery-entry-unsafe', extras: { slugName, dirName } };
      }
      seen.add(key);
      candidates.push({ slugName, dirName, path: info.path, explicit: false });
    }
  }
  return { ok: true, candidates };
}

/**
 * Decide whether the managed block is owned by another live/unknown session.
 * ctx is the CURRENT session identity ({teamName, sessionId}); equality with
 * the block means self. sessionsRoot is the current per-slug state directory
 * (<stateRoot>/pact-sessions/<slug>); owner evidence is discovered only under
 * its validated canonical shared container (<stateRoot>/pact-sessions), so a
 * resumed or live foreign owner in another checkout slug is found as well.
 * Evidence order follows the lead ruling: identity mismatch => unknown;
 * confinement refusal/unreadable evidence => unknown; readable terminal
 * session_end => ended; ESRCH => dead; alive pid + readable open journal =>
 * live; everything else unknown/preserve. Duplicate identity matches are
 * ambiguous and preserve.
 */
export function verifyLiveForeignOwner({ block, sessionsRoot, projectSlug, ctx, isPidAlive = pidAlive, observeStart = observeProcessStartToken } = {}) {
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
    if (!isSafeName(path.basename(canonicalRoot))) throw new Error('unsafe sessions slug');
  } catch {
    return verdictResult(base, 'unknown', 'sessions-root-unavailable', owner, { identityMatch: false, pid: null, pidAlive: null, journal: null });
  }
  const slug = firstString(projectSlug);
  if (slug && path.basename(canonicalRoot) !== slug) {
    return verdictResult(base, 'unknown', 'sessions-root-project-slug-mismatch', owner, { identityMatch: false, pid: null, pidAlive: null, journal: null });
  }
  const container = path.dirname(canonicalRoot);
  const rawContainer = path.dirname(path.resolve(sessionsRoot));
  let containerOk = false;
  try {
    const containerStat = lstatOrNull(container);
    containerOk = Boolean(containerStat && containerStat.isDirectory() && !containerStat.isSymbolicLink()
      && sameUid(containerStat) && fs.realpathSync(container) === container);
  } catch { containerOk = false; }
  if (!containerOk) {
    return verdictResult(base, 'unknown', 'sessions-container-unavailable', owner, { identityMatch: false, pid: null, pidAlive: null, journal: null });
  }
  const rawHint = parsed.metadata.sessionDir;
  let discovery;
  try {
    discovery = discoverConfinedOwnerCandidates({
      container, rawContainer, hint: rawHint, hintPresent: rawHint !== null && rawHint !== undefined,
    });
  } catch {
    return verdictResult(base, 'unknown', 'sessions-discovery-failed', owner, { identityMatch: false, pid: null, pidAlive: null, journal: null });
  }
  if (!discovery.ok) {
    return verdictResult(base, 'unknown', discovery.reason, owner, {
      identityMatch: false, pid: null, pidAlive: null, journal: null, ...(discovery.extras || {}),
    });
  }
  const matches = [];
  let mismatch = null;
  for (const candidate of discovery.candidates) {
    const location = { dirName: candidate.dirName, slugName: candidate.slugName };
    let read;
    try { read = readConfinedContext(container, [candidate.slugName, candidate.dirName]); }
    catch {
      return verdictResult(base, 'unknown', 'context-unreadable', owner, {
        identityMatch: false, pid: null, pidAlive: null, journal: null, ...location,
      });
    }
    if (!read.present) {
      if (candidate.explicit) {
        return verdictResult(base, 'unknown', 'owner_session_context_missing', owner, {
          identityMatch: false, pid: null, pidAlive: null, journal: null, ...location,
        });
      }
      continue;
    }
    if (!read.readable) {
      return verdictResult(base, 'unknown', read.reason || 'context-unreadable', owner, {
        identityMatch: false, pid: null, pidAlive: null, journal: null, ...location,
      });
    }
    const record = contextOfRecord(read.context);
    if (!sameIdentity(owner, record)) {
      if (candidate.explicit) {
        return verdictResult(base, 'unknown', 'identity_mismatch', owner, {
          identityMatch: false, pid: null, pidAlive: null, journal: null, ...location,
        });
      }
      if (mismatch === null) mismatch = location;
      continue;
    }
    matches.push({ candidate, record });
  }
  if (matches.length === 0) {
    if (mismatch !== null) {
      return verdictResult(base, 'unknown', 'identity_mismatch', owner, {
        identityMatch: false, pid: null, pidAlive: null, journal: null, ...mismatch,
      });
    }
    return verdictResult(base, 'unknown', 'owner_session_context_missing', owner, { identityMatch: false, pid: null, pidAlive: null, journal: null });
  }
  if (matches.length > 1) {
    const first = matches[0].candidate;
    return verdictResult(base, 'unknown', 'owner-identity-ambiguous', owner, {
      identityMatch: true, pid: null, pidAlive: null, journal: null,
      dirName: first.dirName, slugName: first.slugName, ambiguous: true, matchCount: matches.length,
      matchingSessions: matches.map(({ candidate }) => ({ slugName: candidate.slugName, dirName: candidate.dirName })),
    });
  }
  const { candidate, record } = matches[0];
  const processStart = verifyRecordedProcessStart(record.processKey, { isPidAlive, observeStart });
  const pid = processStart.pid;
  const alive = processStart.alive;
  const journal = readConfinedFinalLifecycle(container, [candidate.slugName, candidate.dirName]);
  const diagnostics = {
    identityMatch: true, pid, pidAlive: alive, journal, dirName: candidate.dirName, slugName: candidate.slugName,
    processStart: {
      status: processStart.status, reason: processStart.reason,
      recordedStart: processStart.recordedStart, observedStart: processStart.observedStart,
    },
  };
  base.sessionDir = candidate.path;
  if (journal.confinementRefused === true) {
    return verdictResult(base, 'unknown', 'journal_confinement_refused', owner, diagnostics);
  }
  if (journal.present === true && journal.readable !== true) {
    return verdictResult(base, 'unknown', 'journal_unreadable', owner, diagnostics);
  }
  if (journal.readable === true && journal.ended === true) {
    return verdictResult(base, 'ended', 'identity_match_journal_session_end', owner, diagnostics);
  }
  if (alive === false) {
    return verdictResult(base, 'dead', 'identity_match_pid_esrch', owner, diagnostics);
  }
  if (processStart.status === 'mismatch') {
    return verdictResult(base, 'dead', 'identity_match_pid_reused', owner, diagnostics);
  }
  if (alive === true && processStart.status === 'match' && journal.readable === true && journal.lastLifecycle === 'session_start') {
    return verdictResult(base, 'live', 'identity_match_pid_alive_journal_open', owner, diagnostics);
  }
  return verdictResult(base, 'unknown', 'identity_match_insufficient_liveness_evidence', owner, diagnostics);
}

function safeFailure(reason, detail) {
  return { ok: false, safe: false, reason, detail };
}

const MAX_GIT_POINTER_BYTES = 16 * 1024;

function realDirectory(value) {
  if (typeof value !== 'string' || value.length === 0 || value.includes('\0') || !path.isAbsolute(value)) return null;
  try {
    if (!fs.statSync(value).isDirectory()) return null;
    return fs.realpathSync(value);
  } catch { return null; }
}

function readBoundedRegularText(filePath, maxBytes) {
  const noFollow = typeof fs.constants.O_NOFOLLOW === 'number' ? fs.constants.O_NOFOLLOW : 0;
  const fd = fs.openSync(filePath, fs.constants.O_RDONLY | noFollow);
  try {
    const stat = fs.fstatSync(fd);
    if (!stat.isFile() || stat.size > maxBytes) throw new Error('pointer file is not a bounded regular file');
    const buffer = Buffer.alloc(maxBytes + 1);
    let total = 0;
    while (total < buffer.length) {
      const count = fs.readSync(fd, buffer, total, buffer.length - total, null);
      if (count === 0) break;
      total += count;
    }
    if (total > maxBytes) throw new Error('pointer file exceeds bound');
    return buffer.subarray(0, total).toString('utf8');
  } finally { try { fs.closeSync(fd); } catch { /* closed */ } }
}

function parseGitDirPointer(raw, checkoutRoot) {
  const lines = raw.split(/\r\n|\n|\r/).filter((line) => line.trim() !== '');
  if (lines.length !== 1) throw new Error('gitdir pointer must be exactly one line');
  const match = /^gitdir:[ \t]*(.+?)[ \t]*$/.exec(lines[0]);
  if (!match || !match[1] || match[1].includes('\0')) throw new Error('malformed gitdir pointer');
  return path.resolve(checkoutRoot, match[1]);
}

/**
 * Independently derive the project memory scope from trusted local startup
 * directories and the on-disk checkout shape. The resolver RPC is never a
 * trust source: normal checkouts and their subdirs use projectDir as the
 * pinned memory root; a linked worktree resolves main-checkout documents via
 * its .git gitfile, admin gitdir/commondir and back-pointer. Exotic or
 * malformed checkout layouts fail closed with project_root_unresolved.
 */
export function deriveTrustedProjectScope({ trustedCwd, projectDir } = {}) {
  const trustedReal = realDirectory(trustedCwd);
  if (!trustedReal) return safeFailure('trusted_cwd_unavailable', 'trusted local startup cwd must be an existing absolute directory');
  const projectReal = realDirectory(projectDir);
  if (!projectReal) return safeFailure('project_dir_untrusted', 'projectDir must be an existing absolute directory');
  if (trustedReal !== projectReal) return safeFailure('project_dir_untrusted', 'projectDir does not resolve to trustedCwd');
  try {
    let ancestor = projectReal;
    let found = null;
    while (true) {
      const dotGit = path.join(ancestor, '.git');
      const stat = lstatOrNull(dotGit);
      if (stat !== null) { found = { dotGit, stat, checkoutRoot: ancestor }; break; }
      const parent = path.dirname(ancestor);
      if (parent === ancestor) break;
      ancestor = parent;
    }
    let kind;
    let root;
    let checkoutRoot = null;
    if (found === null) {
      kind = 'non-git';
      root = projectReal;
    } else if (found.stat.isSymbolicLink()) {
      return safeFailure('project_root_unresolved', '.git is a symbolic link');
    } else if (found.stat.isDirectory()) {
      checkoutRoot = found.checkoutRoot;
      root = projectReal;
      kind = checkoutRoot === projectReal ? 'normal-checkout' : 'normal-subdir';
    } else if (found.stat.isFile()) {
      checkoutRoot = found.checkoutRoot;
      let pointerTarget;
      try { pointerTarget = parseGitDirPointer(readBoundedRegularText(found.dotGit, MAX_GIT_POINTER_BYTES), checkoutRoot); }
      catch (error) { return safeFailure('project_root_unresolved', 'malformed .git gitfile: ' + String(error.message || error)); }
      let adminDir;
      try {
        const adminStat = lstatOrNull(pointerTarget);
        if (!adminStat || adminStat.isSymbolicLink() || !adminStat.isDirectory()) throw new Error('admin directory is not a real directory');
        adminDir = fs.realpathSync(pointerTarget);
      } catch (error) { return safeFailure('project_root_unresolved', 'git admin directory unresolved: ' + String(error.message || error)); }
      let commonDir = adminDir;
      const commonFile = path.join(adminDir, 'commondir');
      const commonStat = lstatOrNull(commonFile);
      if (commonStat !== null) {
        if (commonStat.isSymbolicLink() || !commonStat.isFile()) return safeFailure('project_root_unresolved', 'commondir is not a regular file');
        let commonRel;
        try { commonRel = readBoundedRegularText(commonFile, 4096).trim(); }
        catch (error) { return safeFailure('project_root_unresolved', 'commondir unreadable: ' + String(error.message || error)); }
        if (!commonRel || /[\0\r\n]/.test(commonRel)) return safeFailure('project_root_unresolved', 'malformed commondir');
        try {
          const commonTarget = path.resolve(adminDir, commonRel);
          const commonEntry = lstatOrNull(commonTarget);
          if (!commonEntry || commonEntry.isSymbolicLink() || !commonEntry.isDirectory()) throw new Error('common directory is not a real directory');
          commonDir = fs.realpathSync(commonTarget);
        } catch (error) { return safeFailure('project_root_unresolved', 'common git directory unresolved: ' + String(error.message || error)); }
      }
      if (commonDir === adminDir) {
        // Separate git-dir or submodule: no linked-worktree main checkout to map.
        root = projectReal;
        kind = checkoutRoot === projectReal ? 'gitfile-checkout' : 'gitfile-subdir';
      } else {
        if (path.basename(commonDir) !== '.git') return safeFailure('project_root_unresolved', 'linked worktree common directory is not a .git directory');
        const worktreesDir = path.join(commonDir, 'worktrees');
        if (adminDir === worktreesDir || !isWithin(adminDir, worktreesDir)) return safeFailure('project_root_unresolved', 'linked worktree admin directory is outside commondir/worktrees');
        const backFile = path.join(adminDir, 'gitdir');
        let backText;
        try {
          const backStat = lstatOrNull(backFile);
          if (!backStat || backStat.isSymbolicLink() || !backStat.isFile()) throw new Error('gitdir back-pointer is not a regular file');
          backText = readBoundedRegularText(backFile, MAX_GIT_POINTER_BYTES).trim();
        } catch (error) { return safeFailure('project_root_unresolved', 'linked worktree gitdir back-pointer unavailable: ' + String(error.message || error)); }
        if (!backText || /[\0\r\n]/.test(backText)) return safeFailure('project_root_unresolved', 'malformed linked worktree gitdir back-pointer');
        let backReal;
        try { backReal = fs.realpathSync(path.resolve(adminDir, backText)); }
        catch (error) { return safeFailure('project_root_unresolved', 'linked worktree gitdir back-pointer unresolved: ' + String(error.message || error)); }
        if (backReal !== path.join(checkoutRoot, '.git')) return safeFailure('project_root_unresolved', 'linked worktree gitdir back-pointer does not name this checkout');
        const candidateRoot = path.dirname(commonDir);
        try {
          const candidateStat = lstatOrNull(candidateRoot);
          if (!candidateStat || candidateStat.isSymbolicLink() || !candidateStat.isDirectory()) throw new Error('main checkout is not a real directory');
          if (fs.realpathSync(candidateRoot) !== candidateRoot) throw new Error('main checkout is not canonical');
          const mainDotGit = path.join(candidateRoot, '.git');
          const mainStat = lstatOrNull(mainDotGit);
          if (!mainStat || mainStat.isSymbolicLink() || !mainStat.isDirectory()) throw new Error('main .git is not a real directory');
          if (fs.realpathSync(mainDotGit) !== commonDir) throw new Error('main .git differs from commondir');
        } catch (error) { return safeFailure('project_root_unresolved', 'linked worktree main checkout unresolved: ' + String(error.message || error)); }
        root = candidateRoot;
        kind = 'linked-worktree';
      }
    } else {
      return safeFailure('project_root_unresolved', '.git is neither a directory nor a regular gitfile');
    }

    const existingDocument = (baseDir) => {
      const nested = path.join(baseDir, '.claude', 'CLAUDE.md');
      if (lstatOrNull(nested) !== null) return nested;
      const direct = path.join(baseDir, 'CLAUDE.md');
      if (lstatOrNull(direct) !== null) return direct;
      return null;
    };
    let base = root;
    let target = null;
    let targetExists = false;
    const rootDocument = existingDocument(root);
    if (rootDocument !== null) { target = rootDocument; targetExists = true; }
    else if (kind !== 'linked-worktree' && checkoutRoot !== null && checkoutRoot !== root) {
      const enclosingDocument = existingDocument(checkoutRoot);
      if (enclosingDocument !== null) { base = checkoutRoot; target = enclosingDocument; targetExists = true; }
    }
    if (target === null) { base = root; target = path.join(root, '.claude', 'CLAUDE.md'); targetExists = false; }
    return { ok: true, safe: true, reason: 'ok', kind, root, base, target, targetExists, checkoutRoot, projectDir: projectReal, trustedCwd: trustedReal };
  } catch (error) {
    return safeFailure('project_root_unresolved', String(error && error.message ? error.message : error));
  }
}

// Mirrors pinned shared.pact_context.project_slug/_build_session_path: the
// slug is the resolved project directory basename with every run of characters
// outside [A-Za-z0-9_-] replaced by one underscore. Root keeps the empty slug
// (Python Path('/').name == ''); an empty slug does not add a path segment.
function pinnedProjectSlug(projectDir) {
  if (typeof projectDir !== 'string' || projectDir.length === 0 || projectDir.includes('\0')) {
    return { ok: false, reason: 'baseline_path_unresolvable', detail: 'project directory is not a canonical path' };
  }
  if (typeof projectDir.isWellFormed === 'function' && !projectDir.isWellFormed()) {
    // A lone surrogate cannot be compared or encoded unambiguously against
    // the pinned Python path/Unicode operations; fail closed instead of guessing.
    return { ok: false, reason: 'baseline_path_unresolvable', detail: 'project directory contains ill-formed Unicode' };
  }
  if (projectDir !== path.resolve(projectDir) || (projectDir.endsWith(path.sep) && projectDir !== path.sep)) {
    return { ok: false, reason: 'baseline_path_unresolvable', detail: 'project directory is not canonical' };
  }
  const name = path.basename(projectDir);
  const safeSlug = name.length === 0 ? '' : name.replace(/[^A-Za-z0-9_-]+/gu, '_');
  return { ok: true, safeSlug };
}

function deriveCanonicalBaselinePath(canonicalStateRoot, canonicalProjectDir) {
  if (typeof canonicalStateRoot !== 'string' || !path.isAbsolute(canonicalStateRoot) || canonicalStateRoot.includes('\0')
      || typeof canonicalStateRoot.isWellFormed === 'function' && !canonicalStateRoot.isWellFormed()) {
    return { ok: false, reason: 'baseline_path_unresolvable', detail: 'canonical state root is unavailable' };
  }
  const slug = pinnedProjectSlug(canonicalProjectDir);
  if (!slug.ok) return slug;
  const sessionsDir = path.join(canonicalStateRoot, 'pact-sessions');
  const slugDir = slug.safeSlug ? path.join(sessionsDir, slug.safeSlug) : sessionsDir;
  const baselinePath = path.join(slugDir, BASELINE_FILENAME);
  if ((slug.safeSlug && !isWithin(slugDir, sessionsDir)) || !isWithin(baselinePath, canonicalStateRoot)) {
    return { ok: false, reason: 'baseline_outside_state_root', detail: 'derived baseline escaped the canonical state root' };
  }
  // Validate every existing directory component from the canonical state root
  // down to the slug directory without following a symlink. A missing
  // component proves the baseline does not exist yet (nothing is created here).
  const directories = [canonicalStateRoot, sessionsDir];
  if (slug.safeSlug) directories.push(slugDir);
  for (const directory of directories) {
    let entry;
    try { entry = lstatOrNull(directory); }
    catch (error) { return { ok: false, reason: 'baseline_path_unresolvable', detail: String(error && error.message ? error.message : error) }; }
    if (entry === null) return { ok: true, path: baselinePath, slug: slug.safeSlug, parent: slugDir, existed: false };
    if (entry.isSymbolicLink()) return { ok: false, reason: 'baseline_parent_unsafe', detail: 'baseline directory is a symlink: ' + directory };
    if (!entry.isDirectory() || !sameUid(entry)) return { ok: false, reason: 'baseline_parent_unsafe', detail: 'baseline directory is not an owned real directory: ' + directory };
    try {
      const physical = fs.realpathSync(directory);
      if (physical !== directory) return { ok: false, reason: 'baseline_parent_unsafe', detail: 'baseline directory is not canonical: ' + directory };
    } catch (error) { return { ok: false, reason: 'baseline_path_unresolvable', detail: String(error && error.message ? error.message : error) }; }
  }
  let leaf;
  try { leaf = lstatOrNull(baselinePath); }
  catch (error) { return { ok: false, reason: 'baseline_path_unresolvable', detail: String(error && error.message ? error.message : error) }; }
  if (leaf === null) return { ok: true, path: baselinePath, slug: slug.safeSlug, parent: slugDir, existed: false };
  if (leaf.isSymbolicLink()) return { ok: false, reason: 'baseline_symlink_refused', detail: 'baseline file is a symlink: ' + baselinePath };
  if (!leaf.isFile()) return { ok: false, reason: 'baseline_not_regular_file', detail: 'baseline file is not a regular file: ' + baselinePath };
  if (!sameUid(leaf)) return { ok: false, reason: 'baseline_owner_mismatch', detail: 'baseline file is not owned by this user: ' + baselinePath };
  return { ok: true, path: baselinePath, slug: slug.safeSlug, parent: slugDir, existed: true };
}

// Compare an RPC assertion to the independently derived baseline path. Only the
// assertion's existing parent is canonicalised (never its leaf), so a symlink
// claim cannot resolve onto a legitimate baseline. Lexical aliases of the same
// canonical parent (for example /tmp -> /private/tmp) do match the derivation.
function verifyBaselineClaim(value, derivedPath) {
  if (typeof value !== 'string' || value.length === 0 || value.includes('\0') || value.includes('\\')
      || !path.isAbsolute(value) || value === path.sep || value.endsWith(path.sep) || value !== path.resolve(value)) {
    return { ok: false, reason: 'baseline_path_invalid', detail: 'resolver baseline assertion is not a normalized absolute file path' };
  }
  const parts = value.split(path.sep);
  if (parts[0] !== '' || parts.length < 2) return { ok: false, reason: 'baseline_path_invalid', detail: 'resolver baseline assertion is not an absolute path' };
  for (const part of parts.slice(1)) {
    if (!part || part === '.' || part === '..' || part.includes('\\')) return { ok: false, reason: 'baseline_path_invalid', detail: 'resolver baseline assertion contains a traversal or empty component' };
  }
  if (parts[parts.length - 1] !== BASELINE_FILENAME) return { ok: false, reason: 'baseline_path_invalid', detail: 'resolver baseline assertion must name ' + BASELINE_FILENAME };
  const parent = path.dirname(value);
  let canonicalParent;
  try {
    let ancestor = parent;
    const tail = [];
    while (lstatOrNull(ancestor) === null) {
      const next = path.dirname(ancestor);
      if (next === ancestor) break;
      tail.unshift(path.basename(ancestor));
      ancestor = next;
    }
    const realAncestor = fs.realpathSync(ancestor);
    if (!fs.statSync(realAncestor).isDirectory()) throw new Error('baseline assertion parent is not a directory');
    canonicalParent = path.join(realAncestor, ...tail);
  } catch (error) { return { ok: false, reason: 'baseline_path_unresolvable', detail: String(error && error.message ? error.message : error) }; }
  const canonicalClaim = path.join(canonicalParent, BASELINE_FILENAME);
  if (canonicalClaim !== derivedPath) return { ok: false, reason: 'baseline_path_mismatch', detail: 'resolver baseline assertion differs from the independently derived session baseline' };
  return { ok: true };
}

/**
 * Verify the resolver RPC target before any write. The target must be one of
 * the canonical project documents under its declared containment base.
 */
export function ensureSafeTarget({
  target, resolverSource, trustedCwd, projectDir, expectedProjectRoot, stateRoot, homeDir,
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
    if (!stateRoot || typeof stateRoot !== 'string') return safeFailure('state_root_invalid', 'stateRoot missing');
    let canonicalStateRoot;
    try { canonicalStateRoot = resolveStateRoot(stateRoot); } catch (error) { return safeFailure('state_root_invalid', String(error.message || error)); }

    // The RPC's root/base/target are claims, not trust anchors. Derive the
    // memory root independently from trustedCwd/projectDir and on-disk checkout
    // evidence; unresolved or exotic layouts fail closed.
    const scope = deriveTrustedProjectScope({ trustedCwd, projectDir });
    if (!scope.ok) return safeFailure(scope.reason || 'project_root_unresolved', scope.detail);
    if (expectedProjectRoot !== undefined) {
      let expectedRootReal;
      try {
        expectedRootReal = fs.realpathSync(absolutePath(expectedProjectRoot, 'expectedProjectRoot'));
        if (!fs.statSync(expectedRootReal).isDirectory()) throw new Error('expected root is not a directory');
      } catch (error) { return safeFailure('expected_project_root_mismatch', String(error.message || error)); }
      if (expectedRootReal !== scope.root) return safeFailure('expected_project_root_mismatch', 'expected root differs from independently derived project root');
    }

    let baseReal;
    let rootReal;
    try {
      baseReal = fs.realpathSync(rawBase);
      rootReal = fs.realpathSync(rawRoot);
      if (!fs.statSync(baseReal).isDirectory() || !fs.statSync(rootReal).isDirectory()) {
        return safeFailure('target_parent_not_directory', 'resolver base and root must be real directories');
      }
    } catch (error) { return safeFailure('target_parent_unresolvable', String(error.message || error)); }
    if (rootReal !== scope.root) return safeFailure('project_root_mismatch', 'resolver canonicalProjectRoot differs from independently derived project root');
    if (baseReal !== scope.base) return safeFailure('project_base_mismatch', 'resolver base differs from independently derived document base');
    if (rawBase !== baseReal || rawRoot !== rootReal) return safeFailure('project_scope_not_canonical', 'resolver root and base must be canonical paths');

    // User-global refusal: never the home CLAUDE.md or ~/.claude/CLAUDE.md.
    try {
      const rawHome = typeof homeDir === 'string' && path.isAbsolute(homeDir) ? homeDir : os.homedir();
      const homeReal = fs.realpathSync(rawHome);
      const forbidden = [path.join(homeReal, 'CLAUDE.md'), path.join(homeReal, '.claude', 'CLAUDE.md')];
      for (const candidate of [path.resolve(rawPath), path.resolve(rawReal), baseReal, path.resolve(scope.target)]) {
        if (forbidden.includes(candidate)) return safeFailure('user_global_document_refused', candidate);
      }
    } catch { /* home unavailable cannot be compared; project document checks still apply */ }

    const resolvedRawTarget = path.resolve(rawPath);
    if (path.basename(resolvedRawTarget) !== 'CLAUDE.md') return safeFailure('target_not_canonical_document', rawPath);
    const parentDir = path.dirname(resolvedRawTarget);
    let parentEntry;
    let parentReal = null;
    let canonicalParent;
    try {
      parentEntry = lstatOrNull(parentDir);
      if (parentEntry !== null) {
        if (parentEntry.isSymbolicLink() || !parentEntry.isDirectory()) return safeFailure('target_parent_unsafe', parentDir);
        parentReal = fs.realpathSync(parentDir);
        canonicalParent = parentReal;
      } else {
        let ancestor = parentDir;
        const tail = [];
        while (lstatOrNull(ancestor) === null) {
          const parent = path.dirname(ancestor);
          if (parent === ancestor) break;
          tail.unshift(path.basename(ancestor));
          ancestor = parent;
        }
        canonicalParent = path.join(fs.realpathSync(ancestor), ...tail);
      }
    } catch (error) { return safeFailure('target_parent_unresolvable', String(error.message || error)); }
    const canonicalTarget = path.join(canonicalParent, 'CLAUDE.md');
    if (canonicalTarget !== scope.target || rawReal !== scope.target) {
      return safeFailure('project_target_mismatch', 'resolver target differs from independently derived project document');
    }
    if (parentEntry === null) {
      // Only the derived canonical absent document under base/.claude may have a missing parent.
      if (scope.target !== path.join(scope.base, '.claude', 'CLAUDE.md') || target.exists === true) {
        return safeFailure('target_parent_missing', parentDir);
      }
    } else if (parentReal !== canonicalParent) {
      return safeFailure('target_parent_symlink_escape', parentReal);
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
    // The baseline location is independently derived from the canonical state
    // root and the pinned slug rule for the trusted project directory. The RPC
    // baseline claim(s) are assertions only: they can reject a mismatch but can
    // never choose or override where the bridge reads or writes a baseline.
    const derivedBaseline = deriveCanonicalBaselinePath(canonicalStateRoot, scope.projectDir);
    if (!derivedBaseline.ok) return safeFailure(derivedBaseline.reason, derivedBaseline.detail);
    const baselineClaims = [{ label: 'expectedBaselinePath', value: expectedBaselinePath }, { label: 'baselinePath', value: baselinePath }];
    for (const claim of baselineClaims) {
      if (claim.value === undefined) continue;
      const verified = verifyBaselineClaim(claim.value, derivedBaseline.path);
      if (!verified.ok) return safeFailure(verified.reason, verified.detail);
    }
    if (derivedBaseline.path === canonicalTarget) return safeFailure('baseline_path_mismatch', 'derived baseline collides with the project document');
    // Return the same physical canonical target the lock uses. rawPath may be
    // a symlinked-dir alias; callers must never use that alias as identity.
    let lockCanonicalTarget;
    try { lockCanonicalTarget = canonicalizeLockTarget(resolvedRawTarget); }
    catch (error) { return safeFailure('target_canonicalization_failed', String(error && error.message ? error.message : error)); }
    if (lockCanonicalTarget !== canonicalTarget || lockCanonicalTarget !== scope.target) {
      return safeFailure('target_canonicalization_mismatch', 'canonical lock target differs from independently derived project document');
    }
    return {
      ok: true, safe: true, reason: 'ok', path: canonicalTarget, canonicalTarget, base: baseReal, realpath: canonicalTarget,
      canonicalProjectRoot: rootReal, parentRealpath: parentReal, existed: targetStat !== null, projectKind: scope.kind,
      canonicalBaselinePath: derivedBaseline.path,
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

const PS_LOCK_START_PREFIX = 'ps-lstart-utc:';
const LINUX_LOCK_START_PREFIX = 'linux-starttime:';
const LOCK_IDENTITY_KIND_CANONICAL = 'process-start-canonical';
const LOCK_IDENTITY_KIND_LEGACY = 'process-start';
const LOCK_IDENTITY_KIND_WALLCLOCK = 'wallclock-fallback';

// Only these bounded canonical forms can ever prove PID reuse. In particular,
// the legacy unpinned 'ps-lstart:<local time>' shape is deliberately unknown:
// an alive holder using it is preserved rather than reclaimed on a zone skew.
function canonicalLockStartIdentity(value) {
  if (typeof value !== 'string') return null;
  if (value.startsWith(LINUX_LOCK_START_PREFIX)) {
    const digits = value.slice(LINUX_LOCK_START_PREFIX.length);
    return /^(0|[1-9]\d{0,29})$/.test(digits) ? { family: 'linux-starttime', token: value } : null;
  }
  if (value.startsWith(PS_LOCK_START_PREFIX)) {
    const raw = value.slice(PS_LOCK_START_PREFIX.length);
    const canonical = parseProcessStartToken(raw);
    if (canonical === null || canonical !== raw) return null;
    return { family: 'ps-lstart-utc', token: value };
  }
  return null;
}

function processStartIdentity(pid) {
  try {
    if (process.platform === 'linux') {
      const stat = fs.readFileSync('/proc/' + pid + '/stat', 'utf8');
      const close = stat.lastIndexOf(')');
      if (close === -1) return null;
      const fields = stat.slice(close + 2).trim().split(/\s+/);
      const start = fields[19];
      return start && /^\d+$/.test(start) ? LINUX_LOCK_START_PREFIX + start : null;
    }
    if (process.platform === 'darwin' || process.platform === 'freebsd') {
      // Lock ownership must not depend on the caller's TZ/locale. Use the same
      // bounded C/UTC probe as the pinned process-key producer and mark the
      // representation explicitly so legacy unpinned records never compare equal.
      const observed = observeProcessStartToken(pid);
      return observed.ok ? PS_LOCK_START_PREFIX + observed.startText : null;
    }
  } catch { return null; }
  return null;
}

const PROCESS_WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const PROCESS_MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const PROCESS_START_PATTERN = /^(Sun|Mon|Tue|Wed|Thu|Fri|Sat) (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) ([0-9]{1,2}) ([0-9]{2}):([0-9]{2}):([0-9]{2}) ([0-9]{4})$/;
const PROCESS_START_MAX_TEXT = 128;

function normalizeProcessStartText(value) {
  if (typeof value !== 'string' || value.length > 512) return null;
  const normalized = value.trim().replace(/\s+/g, ' ');
  return normalized.length > 0 && normalized.length <= PROCESS_START_MAX_TEXT ? normalized : null;
}

// Parse the UTC C-locale 'ps -o lstart=' shape used by the pinned
// current_process_key producer. Whitespace is normalized; a token is accepted
// only when its weekday, calendar date and clock fields are self-consistent.
// Anything else is unknown evidence, never a positive PID-reuse mismatch.
function parseProcessStartToken(value) {
  const normalized = normalizeProcessStartText(value);
  if (normalized === null) return null;
  const match = PROCESS_START_PATTERN.exec(normalized);
  if (match === null) return null;
  const [, weekday, month, dayText, hourText, minuteText, secondText, yearText] = match;
  const day = Number(dayText);
  const hour = Number(hourText);
  const minute = Number(minuteText);
  const second = Number(secondText);
  const year = Number(yearText);
  if (year < 1970 || day < 1 || day > 31 || hour > 23 || minute > 59 || second > 59) return null;
  const monthIndex = PROCESS_MONTHS.indexOf(month);
  if (monthIndex < 0) return null;
  const date = new Date(Date.UTC(year, monthIndex, day, hour, minute, second));
  if (date.getUTCFullYear() !== year || date.getUTCMonth() !== monthIndex || date.getUTCDate() !== day
      || date.getUTCHours() !== hour || date.getUTCMinutes() !== minute || date.getUTCSeconds() !== second) return null;
  if (PROCESS_WEEKDAYS[date.getUTCDay()] !== weekday) return null;
  return weekday + ' ' + month + ' ' + day + ' ' + hourText + ':' + minuteText + ':' + secondText + ' ' + yearText;
}

/** Parse '<pid>:<start>' without loosening the pinned processKeyPid pid rule. */
export function parseRecordedProcessKey(processKey) {
  if (typeof processKey !== 'string') return { ok: false, pid: null, startText: null, reason: 'process_key_missing' };
  const pid = processKeyPid(processKey);
  if (pid === null) return { ok: false, pid: null, startText: null, reason: 'process_key_pid_invalid' };
  const colon = processKey.indexOf(':');
  if (colon === -1) return { ok: false, pid, startText: null, reason: 'process_key_start_missing' };
  const rawStart = processKey.slice(colon + 1);
  if (rawStart.length === 0) return { ok: false, pid, startText: null, reason: 'process_key_start_missing' };
  const startText = parseProcessStartToken(rawStart);
  if (startText === null) return { ok: false, pid, startText: null, reason: 'process_key_start_malformed' };
  return { ok: true, pid, startText, reason: 'ok' };
}

/**
 * Observe a live process start through the pinned producer's UTC C-locale ps
 * invocation. A spawn error, timeout, unsupported platform, ambiguous output
 * or unrecognized format is unobservable evidence (ok:false), never death.
 */
export function observeProcessStartToken(pid, { spawn = spawnSync, env = process.env, platform = process.platform } = {}) {
  if (!Number.isSafeInteger(pid) || pid <= 0) return { ok: false, startText: null, reason: 'pid_invalid' };
  if (platform !== 'darwin' && platform !== 'linux' && platform !== 'freebsd') {
    return { ok: false, startText: null, reason: 'platform_unsupported' };
  }
  if (typeof spawn !== 'function' || env === null || typeof env !== 'object') return { ok: false, startText: null, reason: 'observer_unavailable' };
  let result;
  try {
    result = spawn('ps', ['-o', 'lstart=', '-p', String(pid)], {
      encoding: 'utf8', timeout: 1500, maxBuffer: 4096,
      env: { ...env, LC_ALL: 'C', TZ: 'UTC' },
    });
  } catch { return { ok: false, startText: null, reason: 'ps_invocation_failed' }; }
  if (!result || result.error || result.signal || result.status !== 0 || typeof result.stdout !== 'string') {
    return { ok: false, startText: null, reason: 'ps_unobservable' };
  }
  if (result.stdout.length > 512) return { ok: false, startText: null, reason: 'ps_output_unbounded' };
  const lines = result.stdout.split(/\r\n|\n|\r/).filter((line) => line.trim() !== '');
  if (lines.length !== 1) return { ok: false, startText: null, reason: 'ps_output_unexpected' };
  const startText = parseProcessStartToken(lines[0]);
  if (startText === null) return { ok: false, startText: null, reason: 'ps_output_unrecognized' };
  return { ok: true, startText, reason: 'ok' };
}

/**
 * Verify a recorded context process_key start against a live PID. ESRCH is
 * dead regardless of the token; an alive PID with a malformed or unobservable
 * token is unknown/preserve; only two valid distinct start instants are a
 * positive PID-reuse mismatch. Diagnostic callers may inject the clock-free
 * liveness/observer seams; production uses the real OS probes.
 */
export function verifyRecordedProcessStart(processKey, { isPidAlive = pidAlive, observeStart = observeProcessStartToken } = {}) {
  const parsed = parseRecordedProcessKey(processKey);
  const base = { pid: parsed.pid, alive: null, status: 'unknown', reason: parsed.reason, recordedStart: parsed.startText, observedStart: null };
  if (parsed.pid === null) return base;
  let alive;
  try { alive = isPidAlive(parsed.pid); } catch { alive = null; }
  if (alive === false) return { ...base, alive: false, status: 'dead', reason: 'pid-esrch' };
  if (alive !== true) return { ...base, alive: alive === undefined ? null : alive, status: 'unknown', reason: 'pid_liveness_unknown' };
  if (!parsed.ok) return { ...base, alive: true, status: 'unknown' };
  let observed;
  try { observed = observeStart(parsed.pid); } catch { observed = null; }
  if (!observed || observed.ok !== true || typeof observed.startText !== 'string') {
    return { ...base, alive: true, status: 'unknown', reason: (observed && observed.reason) || 'process_start_unobservable' };
  }
  const observedStart = parseProcessStartToken(observed.startText);
  if (observedStart === null) return { ...base, alive: true, status: 'unknown', reason: 'observed_start_malformed' };
  if (observedStart !== parsed.startText) {
    return { ...base, alive: true, status: 'mismatch', reason: 'start_mismatch', observedStart };
  }
  return { ...base, alive: true, status: 'match', reason: 'start_match', observedStart };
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

// Dead-owner proof only; an alive pid with a proven canonical start mismatch
// is PID reuse. Alive legacy/unpinned/unknown records and unobservable probes
// fail closed. The only legacy representation trusted for comparison is the
// older Linux numeric /proc starttime (already timezone-independent).
function storedLockStaleness(stored, { isPidAlive = pidAlive, startIdentityOf = processStartIdentity } = {}) {
  let alive;
  try { alive = isPidAlive(stored.pid); } catch { alive = null; }
  if (alive === false) return { stale: true, reason: 'holder_dead' };
  if (alive !== true) return { stale: false, reason: alive === null ? 'holder_liveness_unknown' : 'held_by_live_or_reused_owner' };
  const storedStart = canonicalLockStartIdentity(stored.start);
  const recognizedKind = stored.identityKind === LOCK_IDENTITY_KIND_CANONICAL
    || (stored.identityKind === LOCK_IDENTITY_KIND_LEGACY && storedStart !== null && storedStart.family === 'linux-starttime');
  if (storedStart === null || !recognizedKind) return { stale: false, reason: 'held_by_live_or_reused_owner' };
  let liveStart;
  try { liveStart = startIdentityOf(stored.pid); } catch { liveStart = null; }
  const liveCanonical = canonicalLockStartIdentity(liveStart);
  if (liveCanonical === null || liveCanonical.family !== storedStart.family) return { stale: false, reason: 'held_by_live_owner' };
  if (liveCanonical.token !== storedStart.token) return { stale: true, reason: 'holder_pid_reused' };
  return { stale: false, reason: 'held_by_live_owner' };
}

// Lock diagnostics cross a log/warning boundary, so keep every field bounded
// and single-line. The paths are canonical hash-named lock metadata only:
// never tokens, document contents, or user-global paths.
function boundedLockDiagnosticText(value, maxLength = 1024) {
  const cleaned = String(value).replace(/[\u0000-\u001f\u007f-\u009f\u2028\u2029]+/gu, ' ');
  return cleaned.length <= maxLength ? cleaned : cleaned.slice(0, maxLength - 1) + '\u2026';
}

// O2: an existing .reclaim sidecar is never deleted, followed, or reclaimed
// without proof. If its presence keeps this acquisition from progressing to
// timeout, return a bounded canonical diagnostic with truthful manual recovery.
// LOCK_TIMEOUT and reason stale_reclaim_in_progress remain the public code/reason.
function lockTimeoutResult(lockFile, lastReason, attempts, observedGuardFile) {
  const lockPath = boundedLockDiagnosticText(lockFile);
  if (lastReason !== 'stale_reclaim_in_progress' || !observedGuardFile) {
    return { ok: false, code: 'LOCK_TIMEOUT', reason: lastReason, attempts };
  }
  const guardPath = boundedLockDiagnosticText(observedGuardFile);
  const manualRecovery = 'Verify that no stale-lock reclaim process is active for this lock, then remove only the leftover reclaim guard file at ' + guardPath + ' and retry startup. The adapter did not automatically remove or recover the lock or guard; manual verification and removal are required if no reclaim process is active.';
  return {
    ok: false, code: 'LOCK_TIMEOUT', reason: lastReason, attempts, lockPath, guardPath,
    diagnostic: {
      kind: 'reclaim_guard_present',
      lockPath,
      guardPath,
      automaticRecovery: false,
      operatorAction: 'verify_no_active_reclaimer_then_remove_leftover_reclaim_guard',
      manualRecovery,
    },
  };
}

/**
 * Cross-process cooperative lock under <stateRoot>/project-memory-locks.
 * Bounded synchronous acquire. A lock held by a live/unknown/malformed owner is
 * never stolen; only a provably dead (ESRCH) or PID-reused owner is reclaimed.
 */
export function acquireOwnershipLock({
  stateRoot, targetPath, timeoutMs = 5000, pollMs = 50,
  now = Date.now, sleep = sleepMs, isPidAlive = pidAlive, startIdentityOf = processStartIdentity,
} = {}) {
  let canonicalTarget;
  try {
    // Do not follow a hostile leaf or trust lexical spelling here: the direct
    // API must derive the same physical identity as the bridge precheck.
    canonicalTarget = canonicalizeLockTarget(absolutePath(targetPath, 'targetPath'));
  } catch (error) {
    return { ok: false, code: 'LOCK_UNSAFE', reason: 'lock_target_unavailable: ' + String(error && error.message ? error.message : error), attempts: 0 };
  }
  let lockDir;
  let lockFile;
  try {
    if (!stateRoot || typeof stateRoot !== 'string') throw new Error('stateRoot missing');
    lockDir = ensurePrivateDir(stateRoot, [LOCK_DIRECTORY], { mode: 0o700 });
    lockFile = path.join(lockDir, lockNameFor(canonicalTarget));
  } catch (error) {
    return { ok: false, code: 'LOCK_UNSAFE', reason: 'lock_root_unavailable: ' + String(error && error.message ? error.message : error), attempts: 0 };
  }
  const timeout = Number.isFinite(timeoutMs) && timeoutMs >= 0 ? Math.floor(timeoutMs) : 5000;
  const poll = Number.isFinite(pollMs) && pollMs > 0 ? Math.floor(pollMs) : 50;
  if (typeof now !== 'function' || typeof sleep !== 'function' || typeof isPidAlive !== 'function' || typeof startIdentityOf !== 'function') {
    return { ok: false, code: 'LOCK_UNSAFE', reason: 'lock clock and process lookup seams must be functions', attempts: 0 };
  }
  const token = crypto.randomBytes(24).toString('hex');
  let startIdentity = null;
  try {
    const observed = startIdentityOf(process.pid);
    if (typeof observed === 'string' && observed.length > 0) startIdentity = observed;
  } catch { startIdentity = null; }
  const identityKind = startIdentity === null ? LOCK_IDENTITY_KIND_WALLCLOCK
    : (canonicalLockStartIdentity(startIdentity) !== null ? LOCK_IDENTITY_KIND_CANONICAL : LOCK_IDENTITY_KIND_LEGACY);
  // Waiting budget begins after this process's own identity lookup; a slow ps
  // probe during setup must not consume the caller's contention timeout.
  const deadline = now() + timeout;
  const payload = {
    token, pid: process.pid,
    start: startIdentity === null ? ('wall:' + now()) : startIdentity,
    identityKind,
    targetPath: canonicalTarget,
    createdAt: new Date(now()).toISOString(),
  };
  const bytes = Buffer.from(JSON.stringify(payload) + '\n', 'utf8');
  const noFollow = typeof fs.constants.O_NOFOLLOW === 'number' ? fs.constants.O_NOFOLLOW : 0;
  const cloexec = typeof fs.constants.O_CLOEXEC === 'number' ? fs.constants.O_CLOEXEC : 0;
  const flags = fs.constants.O_WRONLY | fs.constants.O_CREAT | fs.constants.O_EXCL | noFollow | cloexec;
  let attempts = 0;
  let lastReason = 'lock_busy';
  let lastReclaimGuardFile = null;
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
      if (stored.targetPath !== canonicalTarget) {
        return { ok: false, code: 'LOCK_INVALID', reason: 'existing lock targets a different path; refusing to reclaim', attempts };
      }
      const staleness = storedLockStaleness(stored, { isPidAlive, startIdentityOf });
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
              lastReclaimGuardFile = guardFile;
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
              if (freshStored.targetPath !== canonicalTarget) {
                return { ok: false, code: 'LOCK_INVALID', reason: 'existing lock targets a different path; refusing to reclaim', attempts };
              }
              const freshStaleness = storedLockStaleness(freshStored, { isPidAlive, startIdentityOf });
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
      const remaining = deadline - now();
      if (remaining <= 0) {
        return lockTimeoutResult(lockFile, lastReason, attempts, lastReclaimGuardFile);
      }
      sleep(Math.min(poll, remaining));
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

// ── Pinned pin-state parity ────────────────────────────────────────────────
// Faithful JavaScript port of the pinned marker locator and pin count used by
// shared.claude_md_drift._pin_state: shared.claude_md_markers.parse/find_block/
// find_section/find_lines, staleness.locate_pinned, and the pins_in_rows count
// from pin_caps.section_pins. Keep this in sync with the vendored source; the
// test suite compares it against the real pinned Python _pin_state oracle.
const MEMORY_START_MARKER = '<!-- PACT_MEMORY_START -->';
const MEMORY_END_MARKER = '<!-- PACT_MEMORY_END -->';
const MANAGED_START_MARKER = '<!-- PACT_MANAGED_START: Managed by pact-plugin - do not edit this block -->';
const MANAGED_END_MARKER = '<!-- PACT_MANAGED_END -->';
const PINNED_STOP_PREFIXES = ['<!-- PACT_MEMORY_', '<!-- PACT_MANAGED_', '<!-- PACT_ROUTING_', '<!-- SESSION_'];
const MD_PROSE = 'PROSE';
const MD_FENCE = 'FENCE';
const MD_CODE = 'CODE';
const MD_UNKNOWN = 'UNKNOWN';
const MARKDOWN_OPENER = /^ {0,3}(\x60{3,}|~{3,})([^\n]*)$/;
const MARKDOWN_CONTAINER_FENCE = /^ {0,3}(?:>[ \t]*|(?:[-*+]|[0-9]{1,9}[.)])[ \t]+)+(?:\x60{3,}[^\x60]*|~{3,}[^\n]*)$/;
const MARKDOWN_REST_OF_COMMENT = /^(?:(?!-->)[^\n])*-->[ \t]*$/;
// Pinned claude_md_markers._HTML_BLOCKS compiles its type-1 start/end tokens
// with Python re.I, whose literal fold is not ECMAScript /iu: Python literal
// i/I also matches U+0130 and U+0131 (s/S adds U+017F; k/K adds U+212A).
// Spell every literal position out as an explicit flag-free character class,
// measured against the pinned oracle, so matching cannot drift with host
// regex ignore-case canonicalization or locale.
const PYTHON_IGNORECASE_LITERAL_CLASSES = Object.freeze({
  i: 'iI\u0130\u0131',
  k: 'kK\u212a',
  s: 'sS\u017f',
});
function pythonIgnoreCaseLiteralSource(literal) {
  let source = '';
  for (const character of literal) {
    if (character >= 'a' && character <= 'z') {
      source += '[' + (PYTHON_IGNORECASE_LITERAL_CLASSES[character] || character + character.toUpperCase()) + ']';
    } else {
      source += character.replace(/[\\^$.*+?()[\]{}|]/g, '\\$&');
    }
  }
  return source;
}
const PYTHON_HTML_TYPE1_TOKENS_SOURCE = ['script', 'pre', 'style', 'textarea']
  .map(pythonIgnoreCaseLiteralSource).join('|');
const MARKDOWN_HTML_BLOCKS = Object.freeze([
  Object.freeze({
    start: new RegExp('^ {0,3}<(?:' + PYTHON_HTML_TYPE1_TOKENS_SOURCE + ')(?:[ \\t>]|$)'),
    end: new RegExp('</(?:' + PYTHON_HTML_TYPE1_TOKENS_SOURCE + ')>'),
  }),
  Object.freeze({ start: /^ {0,3}<!--/, end: /-->/ }),
  Object.freeze({ start: /^ {0,3}<\?/, end: /\?>/ }),
  Object.freeze({ start: /^ {0,3}<![A-Za-z]/, end: />/ }),
  Object.freeze({ start: /^ {0,3}<!\[CDATA\[/, end: /\]\]>/ }),
]);
const MARKDOWN_COMMENT_START = /^ {0,3}<!--/;
// Python re's Unicode \s set (rows contain no CR/LF terminators).
const PYTHON_REGEX_SPACE = '[\\t\\n\\v\\f\\r\\x1c-\\x1f \\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]';
const PINNED_CONTEXT_HEADING = new RegExp('^## Pinned Context' + PYTHON_REGEX_SPACE + '*$');
const PINNED_CONTEXT_TERMINATOR = new RegExp('#{1,2}' + PYTHON_REGEX_SPACE);
const PIN_HEADING_ROW = /^### /;

function matchesAtStart(pattern, content) {
  if (pattern.global || pattern.sticky) pattern.lastIndex = 0;
  const match = pattern.exec(content);
  return match !== null && match.index === 0;
}

function markdownOpener(content) {
  const match = MARKDOWN_OPENER.exec(content);
  if (match === null) return null;
  if (match[1][0] === '\x60' && match[2].includes('\x60')) return null;
  return match[1];
}

function markdownFenceCloses(content, fence) {
  const stripped = content.replace(/^ +/, '');
  if (content.length - stripped.length > 3) return false;
  let run = 0;
  while (stripped[run] === fence[0]) run += 1;
  return run >= fence.length && /^[ \t]*$/.test(stripped.slice(run));
}

function markdownTokenAtEdge(content, endPattern) {
  const edge = content.replace(/^[ \t]+/, '').replace(/[ \t]+$/, '');
  const flags = endPattern.flags.includes('g') ? endPattern.flags : endPattern.flags + 'g';
  const scanner = new RegExp(endPattern.source, flags);
  let match;
  while ((match = scanner.exec(edge)) !== null) {
    if (match.index === 0 || match.index + match[0].length === edge.length) return true;
    if (match[0].length === 0) scanner.lastIndex += 1;
  }
  return false;
}

function markdownStartsStructure(content) {
  if (markdownOpener(content) !== null || MARKDOWN_CONTAINER_FENCE.test(content)) return true;
  for (const block of MARKDOWN_HTML_BLOCKS) {
    if (block.start.test(content)) return !block.end.test(content);
  }
  return false;
}

/**
 * Port of shared.claude_md_markers._classify: CommonMark top-level fences,
 * HTML block types 1-5 for fence suppression/visibility, and the earliest
 * UNKNOWN boundary. Boundary rows become UNKNOWN (never hidden).
 */
function classifyMarkdownRows(contents) {
  const kinds = [];
  const inHtml = new Array(contents.length).fill(false);
  let fence = null;
  let htmlEnd = null;
  let htmlType = 0;
  let htmlStart = 0;
  let htmlCovers = false;
  let firstOpener = null;
  const candidates = [];
  for (let row = 0; row < contents.length; row += 1) {
    const content = contents[row];
    if (fence !== null) {
      if (markdownFenceCloses(content, fence)) {
        fence = null;
        kinds.push(MD_FENCE);
      } else {
        kinds.push(MD_CODE);
      }
      continue;
    }
    kinds.push(MD_PROSE);
    if (htmlEnd !== null) {
      htmlCovers = htmlCovers || markdownStartsStructure(content);
      if (htmlEnd.test(content)) {
        if (MARKDOWN_COMMENT_START.test(content)) candidates.push([htmlStart, 'COMMENT_BOUNDARY']);
        if (htmlType !== 4 && markdownTokenAtEdge(content, htmlEnd)) {
          for (let hidden = htmlStart; hidden <= row; hidden += 1) inHtml[hidden] = true;
        } else if (htmlCovers) {
          candidates.push([htmlStart, 'HTML_HIDES_FENCE']);
        }
        htmlEnd = null;
      }
      continue;
    }
    const opened = markdownOpener(content);
    if (opened !== null) {
      fence = opened;
      kinds[row] = MD_FENCE;
      if (firstOpener === null) firstOpener = row;
      continue;
    }
    if (MARKDOWN_CONTAINER_FENCE.test(content)) {
      candidates.push([row, 'CONTAINER_FENCE']);
      continue;
    }
    for (let index = 0; index < MARKDOWN_HTML_BLOCKS.length; index += 1) {
      const block = MARKDOWN_HTML_BLOCKS[index];
      if (block.start.test(content)) {
        if (!block.end.test(content)) {
          htmlEnd = block.end;
          htmlType = index + 1;
          htmlStart = row;
          htmlCovers = false;
        }
        break;
      }
    }
  }
  if (fence !== null) candidates.push([firstOpener, 'UNCLOSED_FENCE']);
  if (htmlEnd !== null && htmlCovers) candidates.push([htmlStart, 'UNCLOSED_HTML']);
  if (candidates.length === 0) return { kinds, inHtml, boundary: null, cause: null };
  let best = candidates[0];
  for (let index = 1; index < candidates.length; index += 1) {
    if (candidates[index][0] < best[0]) best = candidates[index];
  }
  return { kinds, inHtml, boundary: best[0], cause: best[1] };
}

function parsePinnedMarkdown(text) {
  const contents = scanRows(text).map((row) => row.content);
  const { kinds, inHtml, boundary, cause } = classifyMarkdownRows(contents);
  const lines = contents.map((content, row) => (
    boundary === null || row < boundary
      ? { row, content, kind: kinds[row], inHtml: inHtml[row] }
      : { row, content, kind: MD_UNKNOWN, inHtml: false }
  ));
  return { lines, boundary, boundaryCause: cause };
}

function markdownRowsInScope(doc, scope) {
  if (scope === null || scope === undefined) return doc.lines;
  const rows = [];
  for (let row = scope.first; row <= scope.last; row += 1) rows.push(doc.lines[row]);
  return rows;
}

function markdownScopeKnown(doc, scope = null) {
  return markdownRowsInScope(doc, scope).every((line) => line.kind !== MD_UNKNOWN);
}

function markdownCodeSpanRegions(content) {
  const runs = [];
  const scanner = /(\\*)(\x60+)/g;
  let match;
  while ((match = scanner.exec(content)) !== null) {
    const start = match.index + match[1].length;
    const end = start + match[2].length;
    runs.push({ start, end, escaped: match[1].length % 2 === 1 });
  }
  const regions = [];
  let index = 0;
  while (index < runs.length) {
    const open = runs[index];
    const width = open.end - open.start - (open.escaped ? 1 : 0);
    let partner = null;
    if (width > 0) {
      for (let next = index + 1; next < runs.length; next += 1) {
        if (runs[next].end - runs[next].start === width) { partner = next; break; }
      }
    }
    if (partner === null) { index += 1; continue; }
    regions.push([open.end, runs[partner].start]);
    index = partner + 1;
  }
  return regions;
}

function markdownHasStray(content, literal) {
  let regions = null;
  let position = content.indexOf(literal);
  while (position !== -1) {
    if (regions === null) regions = markdownCodeSpanRegions(content);
    const end = position + literal.length;
    if (!regions.some(([lo, hi]) => lo <= position && end <= hi)) return true;
    position = content.indexOf(literal, position + 1);
  }
  return false;
}

function isMarkdownMarkerLine(line, literal) {
  if (line.kind !== MD_PROSE) return false;
  const stripped = line.content.replace(/^ +/, '');
  if (line.content.length - stripped.length > 3 || !stripped.startsWith(literal)) return false;
  const rest = stripped.slice(literal.length);
  if (literal.endsWith('-->')) return rest.replace(/^[ \t]+/, '').replace(/[ \t]+$/, '') === '';
  return MARKDOWN_REST_OF_COMMENT.test(rest);
}

function markdownMarkerRows(doc, literal, scope = null) {
  if (!literal.startsWith('<!--')) throw new TypeError('pinned marker literals are HTML comments');
  return markdownRowsInScope(doc, scope)
    .filter((line) => isMarkdownMarkerLine(line, literal))
    .map((line) => line.row);
}

function markdownStrayRows(doc, literals, scope) {
  return markdownRowsInScope(doc, scope)
    .filter((line) => line.kind === MD_PROSE
      && !literals.some((literal) => isMarkdownMarkerLine(line, literal))
      && literals.some((literal) => markdownHasStray(line.content, literal)))
    .map((line) => line.row);
}

function markdownLocated(state, spans = [], cause = null) {
  return { state, spans, cause };
}

function markdownUncertainCopy(doc, literals, scope) {
  for (const line of markdownRowsInScope(doc, scope)) {
    if (line.kind !== MD_UNKNOWN) continue;
    for (const literal of literals) {
      if (markdownHasStray(line.content, literal)) {
        return markdownLocated('UNKNOWN', [], doc.boundaryCause || 'UNKNOWN');
      }
    }
  }
  return null;
}

/** Port of Document.find_block: marker-literal pairing under stray/nesting/uncertainty rules. */
function findMarkdownBlock(doc, startLiteral, endLiteral, scope = null) {
  const events = [];
  for (const row of markdownMarkerRows(doc, startLiteral, scope)) events.push({ row, isStart: true });
  for (const row of markdownMarkerRows(doc, endLiteral, scope)) events.push({ row, isStart: false });
  events.sort((left, right) => left.row - right.row || Number(left.isStart) - Number(right.isStart));
  const strays = markdownStrayRows(doc, [startLiteral, endLiteral], scope);
  if (strays.length > 0) {
    const clean = Array.from(new Set(events.map((event) => event.row))).sort((a, b) => a - b);
    return markdownLocated('MALFORMED', clean.map((row) => [row, row]), 'STRAY');
  }
  const pairs = [];
  let openRow = null;
  for (const event of events) {
    if (event.isStart && openRow !== null) return markdownLocated('MALFORMED', [], 'NESTED');
    if (event.isStart) openRow = event.row;
    else if (openRow === null) return markdownLocated('MALFORMED', [], 'UNPAIRED');
    else { pairs.push([openRow, event.row]); openRow = null; }
  }
  const known = markdownScopeKnown(doc, scope);
  if (openRow !== null && known) return markdownLocated('MALFORMED', [], 'UNPAIRED');
  if (pairs.length > 1) return markdownLocated('DUPLICATE', pairs, 'DUPLICATE');
  if (openRow !== null) return markdownLocated('UNKNOWN', [], doc.boundaryCause || 'UNKNOWN');
  if (pairs.length > 0) {
    return markdownUncertainCopy(doc, [startLiteral, endLiteral], scope) || markdownLocated('FOUND', [pairs[0]]);
  }
  if (known) return markdownLocated('ABSENT');
  return markdownLocated('UNKNOWN', [], doc.boundaryCause || 'UNKNOWN');
}

/** Port of Document.find_lines: PROSE rows (hidden or not) whose content matches at column 0. */
function findMarkdownLines(doc, pattern, scope = null) {
  return markdownRowsInScope(doc, scope)
    .filter((line) => line.kind === MD_PROSE && matchesAtStart(pattern, line.content))
    .map((line) => line.row);
}

/** Port of Document.find_section with unique/commented/terminator/stop-prefix semantics. */
function findMarkdownSection(doc, headingPattern, terminatorPattern, scope = null, { stopPrefixes = [], unique = false } = {}) {
  for (const prefix of stopPrefixes) {
    if (!prefix.startsWith('<!--')) throw new TypeError('pinned stop prefixes are HTML comments');
  }
  const matches = findMarkdownLines(doc, headingPattern, scope);
  const headings = matches.filter((row) => !doc.lines[row].inHtml);
  if (headings.length === 0) {
    if (matches.length > 0) return markdownLocated('UNKNOWN', [], 'COMMENTED');
    if (markdownScopeKnown(doc, scope)) return markdownLocated('ABSENT');
    return markdownLocated('UNKNOWN', [], doc.boundaryCause || 'UNKNOWN');
  }
  const first = headings[0];
  if (unique && headings.length > 1) {
    return markdownLocated('DUPLICATE', headings.map((row) => [row, row]), 'DUPLICATE');
  }
  const last = scope === null || scope === undefined ? doc.lines.length - 1 : scope.last;
  for (const line of markdownRowsInScope(doc, { first: first + 1, last })) {
    const ends = terminatorPattern !== null && line.kind === MD_PROSE && matchesAtStart(terminatorPattern, line.content);
    if (ends || stopPrefixes.some((prefix) => isMarkdownMarkerLine(line, prefix))) {
      return markdownLocated('FOUND', [[first, line.row - 1]]);
    }
  }
  if (markdownScopeKnown(doc, { first, last })) return markdownLocated('FOUND', [[first, last]]);
  return markdownLocated('UNKNOWN', [], doc.boundaryCause || 'UNKNOWN');
}

function locatePinnedContext(doc, { unique = false } = {}) {
  const memory = findMarkdownBlock(doc, MEMORY_START_MARKER, MEMORY_END_MARKER);
  let scope;
  if (memory.state === 'FOUND') {
    scope = { first: memory.spans[0][0] + 1, last: memory.spans[0][1] - 1 };
  } else if (memory.state === 'ABSENT' && !unique) {
    const managed = findMarkdownBlock(doc, MANAGED_START_MARKER, MANAGED_END_MARKER);
    scope = managed.state === 'FOUND'
      ? { first: managed.spans[0][0] + 1, last: managed.spans[0][1] - 1 }
      : null;
  } else {
    return memory;
  }
  const pair = findMarkdownBlock(doc, PINNED_START_MARKER, PINNED_END_MARKER, scope);
  if (pair.state === 'FOUND') {
    scope = { first: pair.spans[0][0] + 1, last: pair.spans[0][1] - 1 };
  } else if (pair.state !== 'ABSENT') {
    return pair;
  }
  return findMarkdownSection(doc, PINNED_CONTEXT_HEADING, PINNED_CONTEXT_TERMINATOR, scope, {
    stopPrefixes: PINNED_STOP_PREFIXES,
    unique,
  });
}

/**
 * Pinned _pin_state parity: (state, count). count is the number of pins in a
 * unique FOUND Pinned Context section. pins_in_rows creates one pin per PROSE
 * row starting '### ' inside that section span; list bullets in bodies are
 * never pins, fenced headings are not PROSE, and hidden PROSE headings count
 * exactly as doc.find_lines does in the pinned implementation.
 */
export function bestEffortPinState(document) {
  const doc = parsePinnedMarkdown(document);
  const located = locatePinnedContext(doc, { unique: true });
  if (located.state === 'FOUND') {
    const [heading, last] = located.spans[0];
    const count = findMarkdownLines(doc, PIN_HEADING_ROW, { first: heading + 1, last: last }).length;
    return { state: 'found', count };
  }
  const memory = findMarkdownBlock(doc, MEMORY_START_MARKER, MEMORY_END_MARKER);
  if (memory.state === 'ABSENT' && locatePinnedContext(doc, { unique: false }).state === 'FOUND') {
    return { state: 'no_markers', count: null };
  }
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
  const pins = bestEffortPinState(document);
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
  // Only one validated canonical block may be spliced. This rejects valid markers
  // with trailing/leading injected bytes that the locator would skip over.
  if (foreign.block !== foreignExact) return fail('foreign_block_not_canonical_exact');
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
