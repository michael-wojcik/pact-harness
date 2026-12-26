/**
 * Forge readiness: one bridge-side probe at lead activation, one durable record.
 *
 * The forge service lives in the host process, the doctor runs in the Python
 * worker's world, so the seam is a record rather than a call: this module
 * resolves the repository identity fs-only (no shell, no child process), asks
 * ctx.forge.readiness once per lead activation, and writes the result
 * atomically under the SAME state root the Python truth resolves.
 *
 * It is a doctor-visible availability signal, never authority: no gate, hook or
 * bridge decision reads the record, and no model-facing tool exposes it. The
 * host's own provider (gh) is the only child process on this path; repository
 * identity deliberately never spawns one.
 */

import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { ensurePrivateDir, writeStateFileAtomic } from './state_paths.js';

export const FORGE_RECORD_SCHEMA_VERSION = 1;
export const FORGE_RECORD_KIND = 'forge-readiness';
export const RECORD_FILE = 'forge-readiness.json';
export const MESSAGE_BOUND = 240;
export const PROBE_TIMEOUT_MS = 5000;
export const NOT_APPLICABLE_DELAY_MS = 500;

const PROVIDER_STATES = new Set(['ready', 'unauthenticated', 'unavailable']);
// Matches Python's exact 28-codepoint `ch != " " and ch.isspace()` set (excludes U+FEFF BOM).
const NON_ASCII_SPACE_WS = /[\t\n\v\f\r\x1c-\x1f\x85\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]/;
// Matches pact_harness.paths._has_unsafe_control_char (C0, DEL/C1, line-separator, bidi controls,
// and unpaired/lone UTF-16 surrogates — preserving valid astral surrogate pairs).
const UNSAFE_PATH_CONTROLS = /[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]/;

function hasLoneSurrogate(value) {
  if (typeof value.isWellFormed === 'function') {
    return !value.isWellFormed();
  }
  for (let index = 0; index < value.length; index += 1) {
    const code = value.codePointAt(index);
    if (code >= 0xd800 && code <= 0xdfff) {
      return true;
    }
    if (code > 0xffff) {
      index += 1;
    }
  }
  return false;
}

function hasUnsafeControlChar(value) {
  return UNSAFE_PATH_CONTROLS.test(value) || hasLoneSurrogate(value);
}

/**
 * The bridge-side twin of pact_harness.paths.resolve_state_root (adapter dsh).
 *
 * The agreement with the Python truth covers ENV-DERIVED resolution: PACT_HOME
 * (an empty value is absent), then ~/.pact, with bare '~' and '~/...' ('~\...')
 * expanding against home. Named '~<user>' prefixes (including existing OS users)
 * are intentionally rejected because this bridge module stays fs-only without
 * getpwnam lookups or subprocesses (unlike Python's Path.expanduser()).
 * An explicit plugin config.stateRoot has no Python twin: a deployment that sets
 * it must also give the doctor the same PACT_HOME or the doctor reads another
 * state root. The witness asserts the env half only and does not claim more.
 * A null config value is absent (base f01bbb1 fell back to PACT_HOME; this must
 * keep doing so), while a supplied but empty/non-string value is rejected; valid
 * explicit config.stateRoot values enforce the same control/whitespace/leading-
 * space/".." checks and fs-only '~'/'~/...' expansion (rejecting '~<user>') as
 * PACT_HOME.
 *
 * A '..' segment is rejected outright. JS path.join folds it lexically while the
 * OS resolves symlinks before '..', so with a symlinked HOME the bridge and the
 * doctor (which opens the literal path) can disagree on the target. Refusing is
 * the honest choice: the record is never written where the doctor will not read.
 */
export function resolveStateRoot({ configStateRoot, env = process.env, home } = {}) {
  const hasParentSegment = (value) => String(value).split(/[\\/]+/).includes('..');
  const envObj = env !== null && typeof env === 'object' ? env : null;
  const resolveSafeHome = () => {
    const hasExplicitEnvHome =
      envObj !== null && Object.prototype.hasOwnProperty.call(envObj, 'HOME');
    const candidate = home !== undefined ? home : hasExplicitEnvHome ? envObj.HOME : os.homedir();
    if (typeof candidate !== 'string') {
      throw new TypeError('pact-dsh: home must be a string');
    }
    if (hasLoneSurrogate(candidate)) {
      throw new TypeError('pact-dsh: home must not contain lone UTF-16 surrogates');
    }
    if (hasUnsafeControlChar(candidate)) {
      throw new TypeError('pact-dsh: home must not contain control characters');
    }
    if (NON_ASCII_SPACE_WS.test(candidate)) {
      throw new TypeError('pact-dsh: home must not contain non-ASCII-space whitespace');
    }
    if (/^ *$/.test(candidate)) {
      throw new TypeError('pact-dsh: home must not be empty');
    }
    if (candidate.startsWith(' ')) {
      throw new TypeError('pact-dsh: home must not have leading whitespace');
    }
    if (!path.isAbsolute(candidate)) {
      throw new TypeError('pact-dsh: home must be an absolute path');
    }
    if (hasParentSegment(candidate)) {
      throw new TypeError('pact-dsh: home must not contain ".." segments');
    }
    return candidate;
  };
  const expandTildePath = (value, label) => {
    if (value === '~') {
      return resolveSafeHome();
    }
    if (value.startsWith('~/') || value.startsWith('~\\')) {
      const homeText = resolveSafeHome();
      const tail = value.slice(2).replace(/^[/\\]+/, '');
      // Match pact_harness.paths._expanded (and POSIX expanduser): strip leading
      // separators after `~/` so `~//x` stays strictly contained inside home.
      return tail ? path.join(homeText, tail) : homeText;
    }
    if (value.startsWith('~')) {
      throw new TypeError(
        `pact-dsh: ${label} does not support ~<user> prefixes (only "~" and "~/..." are expanded fs-only without getpwnam/subprocesses)`,
      );
    }
    return value;
  };
  if (configStateRoot !== undefined && configStateRoot !== null) {
    if (typeof configStateRoot !== 'string') {
      throw new TypeError('pact-dsh: stateRoot must be a non-empty path');
    }
    if (hasLoneSurrogate(configStateRoot)) {
      throw new TypeError('pact-dsh: stateRoot must not contain lone UTF-16 surrogates');
    }
    if (hasUnsafeControlChar(configStateRoot)) {
      throw new TypeError('pact-dsh: stateRoot must not contain control characters');
    }
    if (NON_ASCII_SPACE_WS.test(configStateRoot)) {
      throw new TypeError('pact-dsh: stateRoot must not contain non-ASCII-space whitespace');
    }
    if (/^ *$/.test(configStateRoot)) {
      throw new TypeError('pact-dsh: stateRoot must be a non-empty path');
    }
    if (configStateRoot.startsWith(' ')) {
      throw new TypeError('pact-dsh: stateRoot must not have leading whitespace');
    }
    if (hasParentSegment(configStateRoot)) {
      throw new TypeError('pact-dsh: stateRoot must not contain ".." segments');
    }
    return expandTildePath(configStateRoot, 'stateRoot');
  }
  const hasOwnPactHome =
    envObj !== null && Object.prototype.hasOwnProperty.call(envObj, 'PACT_HOME');
  let rawEnv = '';
  if (hasOwnPactHome && envObj.PACT_HOME !== undefined) {
    if (typeof envObj.PACT_HOME !== 'string') {
      throw new TypeError('pact-dsh: PACT_HOME must be a string');
    }
    rawEnv = envObj.PACT_HOME;
  }
  if (hasLoneSurrogate(rawEnv)) {
    throw new TypeError('pact-dsh: PACT_HOME must not contain lone UTF-16 surrogates');
  }
  if (hasUnsafeControlChar(rawEnv)) {
    throw new TypeError('pact-dsh: PACT_HOME must not contain control characters');
  }
  if (NON_ASCII_SPACE_WS.test(rawEnv)) {
    throw new TypeError('pact-dsh: PACT_HOME must not contain non-ASCII-space whitespace');
  }
  const raw = /^ *$/.test(rawEnv) ? '' : rawEnv;
  if (raw.startsWith(' ')) {
    throw new TypeError('pact-dsh: PACT_HOME must not have leading whitespace');
  }
  if (hasParentSegment(raw)) {
    throw new TypeError('pact-dsh: PACT_HOME must not contain ".." segments');
  }
  if (!raw) {
    return path.join(resolveSafeHome(), '.pact');
  }
  return expandTildePath(raw, 'PACT_HOME');
}

function readText(file) {
  try {
    return fs.readFileSync(file, 'utf8');
  } catch {
    return null;
  }
}

function isFile(file) {
  try {
    return fs.statSync(file).isFile();
  } catch {
    return false;
  }
}

function isDirectory(file) {
  try {
    return fs.statSync(file).isDirectory();
  } catch {
    return false;
  }
}

/**
 * A bare repository has config/HEAD/objects at its root and no worktree. It must
 * not be attributed to an outer checkout's .git by the upward walk.
 */
function isBareRepository(directory) {
  const configText = readText(path.join(directory, 'config'));
  if (configText === null) return false;
  if (!isFile(path.join(directory, 'HEAD'))) return false;
  if (!isDirectory(path.join(directory, 'objects'))) return false;
  return /(^|\n)\s*bare\s*=\s*true\s*(\n|$)/i.test(configText);
}

/** The config path for the checkout containing cwd, worktree-aware, or null. */
export function locateGitConfig(cwd, { env = process.env } = {}) {
  if ((env.GIT_DIR || '').trim() || (env.GIT_WORK_TREE || '').trim()) {
    // A GIT_DIR/GIT_WORK_TREE override means the cwd's .git is not the whole
    // story; the spec degrades this case instead of guessing.
    return null;
  }
  let directory = path.resolve(String(cwd));
  for (;;) {
    if (isBareRepository(directory)) return null;
    const dotGit = path.join(directory, '.git');
    if (isDirectory(dotGit)) {
      return path.join(dotGit, 'config');
    }
    if (isFile(dotGit)) {
      const text = readText(dotGit);
      if (text === null) return null;
      const line = text.split('\n').find((item) => item.trim().startsWith('gitdir:'));
      if (!line) return null;
      const target = line.slice(line.indexOf(':') + 1).trim();
      const gitDir = path.resolve(directory, target);
      // A submodule's gitdir points into <parent>/.git/modules/<name>; that
      // is a declared degradation. Match that exact shape: a legitimate
      // worktree whose PATH merely contains a "modules" directory (e.g.
      // .../modules/repo/.git/worktrees/wt) must still resolve.
      const components = gitDir.split(path.sep);
      if (
        components.some(
          (part, index) => part === '.git' && components[index + 1] === 'modules',
        )
      ) {
        return null;
      }
      const commonFile = path.join(gitDir, 'commondir');
      const commonText = readText(commonFile);
      const common = commonText === null ? gitDir : path.resolve(gitDir, commonText.trim());
      const commonConfig = path.join(common, 'config');
      if (isFile(commonConfig)) return commonConfig;
      const gitConfig = path.join(gitDir, 'config');
      return isFile(gitConfig) ? gitConfig : null;
    }
    const parent = path.dirname(directory);
    if (parent === directory) return null;
    directory = parent;
  }
}

/** Parse the first remote URL from a git config: origin, else first remote. */
export function parseRemoteUrl(configText) {
  if (typeof configText !== 'string') return null;
  let section = null;
  let originUrl = null;
  let firstUrl = null;
  for (const rawLine of configText.split('\n')) {
    const line = rawLine.trim();
    if (!line || line.startsWith('#') || line.startsWith(';')) continue;
    if (line.startsWith('[')) {
      // Git section names and variable names are case-insensitive; the
      // subsection (the remote name) is case-sensitive, so capture it as
      // written and keep the exact 'origin' preference below.
      const match = /^\[remote\s+"([^"]+)"\]$/i.exec(line);
      section = match ? match[1] : null;
      continue;
    }
    if (section === null) continue;
    const match = /^url\s*=\s*(.*)$/i.exec(line);
    if (!match) continue;
    let url = match[1].trim();
    if (
      (url.startsWith('"') && url.endsWith('"')) ||
      (url.startsWith("'") && url.endsWith("'"))
    ) {
      url = url.slice(1, -1);
    }
    if (url && section === 'origin' && originUrl === null) originUrl = url;
    if (url && firstUrl === null) firstUrl = url;
  }
  return originUrl ?? firstUrl ?? null;
}

/** The remote URL and its source, or null when the cwd has no usable git remote. */
export function repositoryFromCwd(cwd, { env = process.env } = {}) {
  // An absent cwd is not the host process's cwd: attributing the app's own
  // checkout to a session that did not report one would be a guess.
  if (typeof cwd !== 'string' || !cwd.trim()) return null;
  const configPath = locateGitConfig(cwd, { env });
  if (configPath === null) return null;
  const remoteUrl = parseRemoteUrl(readText(configPath));
  if (!remoteUrl) return null;
  return { remoteUrl, repositorySource: 'git-config' };
}

function stripEscape(text, index) {
  const next = text[index + 1];
  if (next === '[') {
    let cursor = index + 2;
    while (cursor < text.length) {
      const code = text.codePointAt(cursor);
      cursor += 1;
      if (code >= 0x40 && code <= 0x7e) break;
    }
    return cursor;
  }
  if (next === ']') {
    let cursor = index + 2;
    while (cursor < text.length) {
      if (text[cursor] === '\u0007') return cursor + 1;
      if (text[cursor] === '\u001b' && text[cursor + 1] === '\\') return cursor + 2;
      cursor += 1;
    }
    return cursor;
  }
  return Math.min(index + 2, text.length);
}

function isBidiOrZeroWidth(code) {
  return (
    code === 0x061c ||
    code === 0x200b ||
    code === 0x200e ||
    code === 0x200f ||
    (code >= 0x202a && code <= 0x202e) ||
    code === 0x2060 ||
    (code >= 0x2066 && code <= 0x2069) ||
    code === 0xfeff
  );
}

/**
 * One sanitized, bounded line of untrusted provider text.
 *
 * Same policy as the doctor's sanitize_directive_text (G-62/G-66/R101-SEC-S2):
 * strip ANSI escape sequences, C0/C1 controls, bidi controls, and zero-width
 * chars, replace lone UTF-16 surrogates with U+FFFD (preserving valid surrogate
 * pairs), collapse whitespace, redact credentials, then bound by code point.
 * The doctor re-sanitizes at display time; the record must not carry raw escapes.
 */
export function sanitizeMessage(text, bound = MESSAGE_BOUND) {
  if (typeof text !== 'string') return null;
  let out = '';
  let index = 0;
  while (index < text.length) {
    const code = text.codePointAt(index);
    if (code === 0x1b) {
      index = stripEscape(text, index);
      continue;
    }
    const width = code > 0xffff ? 2 : 1;
    if (code === 0x0a || code === 0x09) {
      out += ' ';
      index += width;
      continue;
    }
    if (code < 0x20 || (code >= 0x7f && code <= 0x9f) || isBidiOrZeroWidth(code)) {
      index += width;
      continue;
    }
    if (code >= 0xd800 && code <= 0xdfff) {
      // codePointAt() decodes a valid high+low surrogate pair as an astral
      // scalar (> 0xffff); any 0xd800..0xdfff here is an unpaired lone surrogate.
      out += '\ufffd';
      index += 1;
      continue;
    }
    out += String.fromCodePoint(code);
    index += width;
  }
  const collapsed = out.replace(/\s+/g, ' ').trim();
  if (!collapsed) return null;
  // The record must not carry a credential-shaped value, even if the provider
  // echoed one: redact before bounding so the budget measures visible text.
  const redacted = collapsed
    .replace(/\bgh[pousr]_[A-Za-z0-9]{20,}\b/g, '[redacted]')
    .replace(/\bgithub_pat_[A-Za-z0-9_]{20,}\b/g, '[redacted]');
  // Slice by CODE POINT, never UTF-16 unit: a head cut in the middle of an
  // astral character would leave a lone surrogate that the Python doctor
  // cannot print. The bound is the TOTAL, suffix included.
  const codePoints = Array.from(redacted);
  if (codePoints.length <= bound) return redacted;
  const suffix = ' [truncated]';
  if (bound <= suffix.length) return codePoints.slice(0, bound).join('');
  return codePoints.slice(0, bound - suffix.length).join('') + suffix;
}

function pluginVersionOf(service) {
  const value = service?.pluginVersion ?? service?.version;
  return typeof value === 'string' && value.trim() ? value.trim() : null;
}

function sanitizeField(value) {
  return typeof value === 'string' ? sanitizeMessage(value) : null;
}

/**
 * Repository identity is displayed by the doctor, so it is untrusted text too:
 * every string is stripped, redacted and bounded at the write. Non-string
 * scalars are kept (a provider's future numeric field), unknown keys drop.
 */
function sanitizeSession(session) {
  if (!session || typeof session !== 'object' || Array.isArray(session)) return null;
  const out = {};
  for (const key of ['id', 'cwd']) {
    const value = session[key];
    if (typeof value === 'string') {
      const cleaned = sanitizeMessage(value, 200);
      if (cleaned) out[key] = cleaned;
    }
  }
  return Object.keys(out).length ? out : null;
}

function sanitizeRepository(repository) {
  if (!repository || typeof repository !== 'object' || Array.isArray(repository)) return null;
  const out = {};
  for (const [key, value] of Object.entries(repository)) {
    if (typeof value === 'string') out[key] = sanitizeMessage(value);
    else if (value === null || typeof value === 'number' || typeof value === 'boolean') {
      out[key] = value;
    }
  }
  return out;
}

export function buildForgeReadinessRecord({
  service = null,
  repository = null,
  repositorySource = null,
  session = null,
  status,
  message = null,
  detail = null,
  now = () => new Date(),
}) {
  const checked = now();
  return {
    schemaVersion: FORGE_RECORD_SCHEMA_VERSION,
    kind: FORGE_RECORD_KIND,
    source: 'dsh-bridge',
    checkedAt: checked instanceof Date ? checked.toISOString() : new Date(checked).toISOString(),
    service: {
      mounted: Boolean(service),
      pluginVersion: sanitizeField(pluginVersionOf(service)),
    },
    repository: sanitizeRepository(repository),
    repositorySource: sanitizeField(repositorySource),
    session: sanitizeSession(session),
    status,
    message: sanitizeField(message),
    detail: sanitizeField(detail),
  };
}

/** Remove temporaries left by a crashed writer; only old ones, best effort. */
const STALE_TEMP_MS = 60 * 60 * 1000;

// Both the unpredictable names published by the confined atomic writer and
// the legacy predictable names old bridge versions could have left behind.
const LEGACY_TEMP_PATTERN = /^\.forge-readiness\..+\.tmp$/;
const ATOMIC_TEMP_PATTERN = /^forge-readiness\.json\.tmp-\d+-\d+-[0-9a-f]{8}$/;

function cleanupStaleTemporaries(directory) {
  let names = [];
  try {
    names = fs.readdirSync(directory);
  } catch {
    return;
  }
  for (const name of names) {
    if (!LEGACY_TEMP_PATTERN.test(name) && !ATOMIC_TEMP_PATTERN.test(name)) continue;
    const candidate = path.join(directory, name);
    try {
      // lstat never follows a symlink: a planted link (even an old one) is
      // not a regular file and is left alone, as is a foreign-owned entry.
      const stat = fs.lstatSync(candidate);
      if (stat.isSymbolicLink() || !stat.isFile()) continue;
      if (typeof process.getuid === 'function' && stat.uid !== process.getuid()) continue;
      // A fresh temp may belong to another active writer; age is the only
      // signal that its owner is gone, and unlinking never follows links.
      if (Date.now() - stat.mtimeMs > STALE_TEMP_MS) fs.unlinkSync(candidate);
    } catch {
      // best effort
    }
  }
}

/**
 * Atomic temp+rename inside the confined private state directory, mode 0600.
 * The shared writer creates an unpredictable O_EXCL|O_NOFOLLOW temp, checks
 * and chmods the owned descriptor, fsyncs, and renames only a complete regular
 * file; a refused write keeps the previous record and leaves no owned temp.
 * The returned public path keeps the legacy shape and resolves to that file
 * even when the operator's state root is itself a symlink alias.
 */
export function writeForgeReadinessRecord(stateRoot, record) {
  const root = String(stateRoot ?? '');
  const payload = JSON.stringify(record, null, 2) + '\n';
  // Validate the root, then create or repair (same-uid) the private directory
  // to 0700 before listing it for stale cleanup or opening anything inside.
  const directory = ensurePrivateDir(root, ['pact-harness']);
  cleanupStaleTemporaries(directory);
  writeStateFileAtomic(root, ['pact-harness', RECORD_FILE], payload, { mode: 0o600 });
  return path.join(root, 'pact-harness', RECORD_FILE);
}

/** Ask the provider once; classify what cannot answer as unknown, never ready. */
export async function probeReadiness(forge, repository, { timeoutMs = PROBE_TIMEOUT_MS } = {}) {
  const budget = Math.max(0, Number.isFinite(Number(timeoutMs)) ? Number(timeoutMs) : PROBE_TIMEOUT_MS);
  const controller = new AbortController();
  let timedOut = false;
  let timer = null;
  // A provider that ignores its AbortSignal must still not hold lead creation
  // past the probe budget: race the provider against the same deadline.
  const deadline = new Promise((resolve) => {
    timer = setTimeout(() => {
      timedOut = true;
      try {
        controller.abort();
      } catch {
        // abort is advisory to the provider
      }
      resolve({ __probeTimedOut: true });
    }, budget);
    timer?.unref?.();
  });
  try {
    const provider = Promise.resolve().then(() => forge.readiness(repository, controller.signal));
    const result = await Promise.race([provider, deadline]);
    if (result?.__probeTimedOut || timedOut) {
      return {
        status: 'unknown',
        detail: 'probe-timeout',
        message: 'forge readiness probe timed out after ' + budget + 'ms',
      };
    }
    const status = result?.state;
    if (!PROVIDER_STATES.has(status)) {
      return {
        status: 'unknown',
        detail: 'probe-error',
        message: 'unrecognized readiness state: ' + String(status),
      };
    }
    return { status, message: result?.message ?? null, detail: null };
  } catch (error) {
    if (timedOut || error?.name === 'TimeoutError' || error?.name === 'AbortError') {
      return {
        status: 'unknown',
        detail: 'probe-timeout',
        message: 'forge readiness probe timed out after ' + budget + 'ms',
      };
    }
    return {
      status: 'unknown',
      detail: 'probe-error',
      message: error?.message ?? String(error),
    };
  } finally {
    if (timer) clearTimeout(timer);
  }
}

function serviceOf(ctx, name) {
  try {
    if (typeof ctx?.get === 'function') return ctx.get(name);
    return ctx?.[name];
  } catch {
    return undefined;
  }
}

/** Resolve, probe and write one record; returns what was written. */
export async function probeAndRecordForgeReadiness({
  stateRoot,
  forge,
  cwd,
  sessionId = null,
  env = process.env,
  now = () => new Date(),
  timeoutMs = PROBE_TIMEOUT_MS,
} = {}) {
  const write = (record) => {
    if (stateRoot) writeForgeReadinessRecord(stateRoot, record);
    return record;
  };
  if (!forge) {
    return write(
      buildForgeReadinessRecord({
        session: { id: sessionId, cwd },
        status: 'not-applicable',
        detail: 'forge-service-absent',
        now,
      }),
    );
  }
  const identity = repositoryFromCwd(cwd, { env });
  if (!identity) {
    return write(
      buildForgeReadinessRecord({
        session: { id: sessionId, cwd },
        service: forge,
        status: 'not-applicable',
        detail: 'repository-unknown',
        now,
      }),
    );
  }
  let repository;
  try {
    repository = forge.repositoryFromRemote(identity.remoteUrl);
  } catch (error) {
    return write(
      buildForgeReadinessRecord({
        session: { id: sessionId, cwd },
        service: forge,
        status: 'unknown',
        detail: 'probe-error',
        message: error?.message ?? String(error),
        now,
      }),
    );
  }
  if (!repository) {
    return write(
      buildForgeReadinessRecord({
        session: { id: sessionId, cwd },
        service: forge,
        repository: null,
        repositorySource: identity.repositorySource,
        status: 'not-applicable',
        detail: 'no-provider-for-remote',
        now,
      }),
    );
  }
  const result = await probeReadiness(forge, repository, { timeoutMs });
  return write(
    buildForgeReadinessRecord({
      session: { id: sessionId, cwd },
      service: forge,
      repository,
      repositorySource: identity.repositorySource,
      status: result.status,
      message: result.message,
      detail: result.detail,
      now,
    }),
  );
}

/**
 * Awaited, bounded lead-activation hook: wait for the service if it mounts late,
 * otherwise record the honest degradation after a short grace period. Resolves
 * to a typed state; it never rejects and never invents readiness.
 */
export async function recordForgeReadinessWhenReady({
  ctx,
  settings = {},
  cwd,
  sessionId = null,
  env = process.env,
  logger = null,
  now = () => new Date(),
  delayMs = NOT_APPLICABLE_DELAY_MS,
  timeoutMs = PROBE_TIMEOUT_MS,
} = {}) {
  const stateRoot = settings.stateRoot;
  if (!stateRoot) return { status: 'not_applicable', reason: 'state-root-absent' };
  const classify = (record) => {
    if (!record) return { status: 'error', reason: 'no-record' };
    if (record.status === 'ready') return { status: 'ready', record };
    if (record.status === 'not-applicable') {
      return { status: 'not_applicable', reason: record.detail ?? 'not-applicable', record };
    }
    if (record.status === 'unknown' && record.detail === 'probe-timeout') {
      return { status: 'timeout', reason: 'probe-timeout', record };
    }
    return { status: 'unavailable', reason: record.detail ?? record.status ?? 'unavailable', record };
  };
  const runProbe = async (forge) => {
    try {
      const record = await probeAndRecordForgeReadiness({
        stateRoot,
        forge,
        cwd,
        sessionId,
        env,
        now,
        timeoutMs,
      });
      const result = classify(record);
      if (result.status === 'timeout' || (result.status === 'unavailable' && record?.detail === 'probe-error')) {
        logger?.warn?.(
          'pact-dsh: forge readiness ' + result.status + ': ' + (result.reason ?? 'unknown'),
        );
      }
      return result;
    } catch (error) {
      const reason = error?.message ?? String(error);
      logger?.warn?.('pact-dsh: forge readiness probe failed: ' + reason);
      return { status: 'error', reason };
    }
  };
  const mountedForge = serviceOf(ctx, 'forge');
  if (mountedForge) return runProbe(mountedForge);
  // The service is absent now: wait at most delayMs for a late mount, then
  // record the honest absent state. Every timer is cleared on either outcome.
  return new Promise((resolve) => {
    let settled = false;
    let probing = false;
    let timer = null;
    const finish = (result) => {
      if (settled) return;
      settled = true;
      if (timer) {
        clearTimeout(timer);
        timer = null;
      }
      resolve(result);
    };
    // Cordis ctx.inject callback receives a DERIVED CONTEXT, never the
    // resolved service itself. Resolve forge through that context's accessor /
    // getter; fall back to the root context only if the derived one exposes no
    // service, and never treat the first callback argument as a forge service
    // (F-RC-02).
    const lateAttempt = (derivedCtx) => {
      if (settled || probing) return;
      let forge = serviceOf(derivedCtx, 'forge');
      if (!forge) {
        try {
          forge = serviceOf(ctx, 'forge');
        } catch {
          forge = undefined;
        }
      }
      if (!forge) return;
      probing = true;
      if (timer) {
        clearTimeout(timer);
        timer = null;
      }
      runProbe(forge).then(finish, (error) =>
        finish({ status: 'error', reason: error?.message ?? String(error) }),
      );
    };
    timer = setTimeout(() => {
      timer = null;
      if (settled || probing) return;
      probing = true;
      let forge;
      try {
        forge = serviceOf(ctx, 'forge');
      } catch {
        forge = undefined;
      }
      runProbe(forge ?? null).then(finish, (error) =>
        finish({ status: 'error', reason: error?.message ?? String(error) }),
      );
    }, Math.max(0, Number(delayMs) || 0));
    timer?.unref?.();
    try {
      if (typeof ctx?.inject === 'function') {
        ctx.inject(['forge'], (derivedCtx) => {
          try {
            lateAttempt(derivedCtx);
          } catch (error) {
            logger?.warn?.(
              'pact-dsh: forge readiness registration failed: ' + (error?.message ?? error),
            );
          }
        });
      }
    } catch (error) {
      logger?.warn?.('pact-dsh: could not wait for forge readiness: ' + (error?.message ?? error));
    }
  });
}
