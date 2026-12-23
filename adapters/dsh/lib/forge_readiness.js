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

export const FORGE_RECORD_SCHEMA_VERSION = 1;
export const FORGE_RECORD_KIND = 'forge-readiness';
export const RECORD_FILE = 'forge-readiness.json';
export const MESSAGE_BOUND = 240;
export const PROBE_TIMEOUT_MS = 5000;
export const NOT_APPLICABLE_DELAY_MS = 500;

const PROVIDER_STATES = new Set(['ready', 'unauthenticated', 'unavailable']);

/**
 * The bridge-side twin of pact_harness.paths.resolve_state_root (adapter dsh).
 *
 * The agreement with the Python truth covers ENV-DERIVED resolution: PACT_HOME
 * (an empty value is absent), then ~/.pact, with '~' expanding against home.
 * An explicit plugin config.stateRoot has no Python twin: a deployment that sets
 * it must also give the doctor the same PACT_HOME or the doctor reads another
 * state root. The witness asserts the env half only and does not claim more.
 * A null config value is absent (base f01bbb1 fell back to PACT_HOME; this must
 * keep doing so), while a supplied but empty/non-string value is rejected.
 *
 * A '..' segment is rejected outright. JS path.join folds it lexically while the
 * OS resolves symlinks before '..', so with a symlinked HOME the bridge and the
 * doctor (which opens the literal path) can disagree on the target. Refusing is
 * the honest choice: the record is never written where the doctor will not read.
 */
export function resolveStateRoot({ configStateRoot, env = process.env, home = os.homedir() } = {}) {
  const hasParentSegment = (value) => String(value).split(/[\\/]+/).includes('..');
  if (configStateRoot !== undefined && configStateRoot !== null) {
    if (typeof configStateRoot !== 'string' || !configStateRoot.trim()) {
      throw new TypeError('pact-dsh: stateRoot must be a non-empty path');
    }
    if (hasParentSegment(configStateRoot)) {
      throw new TypeError('pact-dsh: stateRoot must not contain ".." segments');
    }
    return configStateRoot;
  }
  const raw = typeof env.PACT_HOME === 'string' ? env.PACT_HOME.trim() : '';
  if (hasParentSegment(raw)) {
    throw new TypeError('pact-dsh: PACT_HOME must not contain ".." segments');
  }
  if (!raw) return path.join(String(home), '.pact');
  if (raw === '~') return String(home);
  if (raw.startsWith('~/') || raw.startsWith('~\\')) {
    const tail = raw.slice(2).replace(/^[/\\]+/, '');
    // Match pact_harness.paths._expanded (and POSIX expanduser): strip leading
    // separators after `~/` so `~//x` stays strictly contained inside home.
    return tail ? path.join(String(home), tail) : String(home);
  }
  return raw;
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
      const match = /^\[remote\s+"([^"]+)"\]$/.exec(line);
      section = match ? match[1] : null;
      continue;
    }
    if (section === null) continue;
    const match = /^url\s*=\s*(.*)$/.exec(line);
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

/**
 * One sanitized, bounded line of untrusted provider text.
 *
 * Same policy as the doctor's sanitize_directive_text (G-62/G-66): strip ANSI
 * escape sequences and C0/C1 controls, collapse whitespace, then bound. The
 * doctor re-sanitizes at display time; the record must not carry raw escapes.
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
    if (code < 0x20 || (code >= 0x7f && code <= 0x9f)) {
      index += width;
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

function cleanupStaleTemporaries(directory) {
  let names = [];
  try {
    names = fs.readdirSync(directory);
  } catch {
    return;
  }
  for (const name of names) {
    if (!name.startsWith('.forge-readiness.') || !name.endsWith('.tmp')) continue;
    const candidate = path.join(directory, name);
    try {
      if (Date.now() - fs.statSync(candidate).mtimeMs > STALE_TEMP_MS) {
        fs.rmSync(candidate, { force: true });
      }
    } catch {
      // best effort
    }
  }
}

/** Resolve user home directory strictly, aligned with Python `paths.resolve_safe_home()`. */
function resolveSafeHome() {
  const isValidHome = (raw) =>
    typeof raw === 'string' &&
    raw.length > 0 &&
    raw.trim().length > 0 &&
    !raw.includes('\0') &&
    path.isAbsolute(raw);
  if (Object.prototype.hasOwnProperty.call(process.env, 'HOME') && process.env.HOME !== undefined) {
    const raw = process.env.HOME;
    return isValidHome(raw) ? raw : null;
  }
  try {
    const osHome = os.homedir();
    return isValidHome(osHome) ? osHome : null;
  } catch {
    return null;
  }
}

/** True when `directory` resolves to filesystem root, process CWD, or user HOME (fail-closed on realpath errors). */
export function isCwdOrHome(directory) {
  let resolved;
  try {
    resolved = fs.realpathSync(directory);
  } catch {
    return true;
  }
  if (path.parse(resolved).root === resolved) return true;
  try {
    if (resolved === fs.realpathSync(process.cwd())) return true;
  } catch {
    // ignore unreadable cwd
  }
  const safeHome = resolveSafeHome();
  if (safeHome !== null) {
    try {
      if (resolved === fs.realpathSync(safeHome)) return true;
    } catch {
      // ignore unresolvable home candidate
    }
  }
  return false;
}

/**
 * Create (if missing) and atomically validate/tighten a private harness directory
 * via `O_NOFOLLOW | O_DIRECTORY` + `fstatSync` + `fchmodSync`.
 *
 * Kept self-contained in strict sync with
 * `adapters/dsh/lib/worker.js::ensurePrivateHarnessDir` (and
 * `python/src/pact_harness/runtime/warm.py::_validate_or_prepare_socket_parent`)
 * because `W2b` (`adapters/dsh/test/forge_readiness.test.js`) restricts this
 * module's static imports strictly to `['node:fs', 'node:os', 'node:path']`.
 */
function ensurePrivateHarnessDir(directory, { label } = {}) {
  if (typeof directory !== 'string' || !directory.trim() || directory.includes('\0')) {
    const fallbackLabel = label || 'pact-harness';
    throw new Error(`refusing invalid ${fallbackLabel} directory: ${String(directory)}`);
  }
  const nonEmptySegs = directory.split(/[\\/]+/).filter(Boolean);
  const targetDir =
    directory.replace(/[\\/]+$/, '') || (directory.startsWith('/') ? '/' : directory);
  const dirLabel =
    label || (path.basename(targetDir) === 'pact-harness' ? 'pact-harness' : 'socket');
  if (nonEmptySegs.includes('..') || (directory !== '.' && nonEmptySegs.includes('.'))) {
    throw new Error(`refusing relative dot segment in ${dirLabel} directory: ${directory}`);
  }
  let created = false;
  try {
    fs.mkdirSync(targetDir, { mode: 0o700 });
    created = true;
  } catch (error) {
    if (error?.code === 'ENOENT') {
      const parent = path.dirname(targetDir);
      if (parent && parent !== targetDir) {
        fs.mkdirSync(parent, { recursive: true });
      }
      try {
        fs.mkdirSync(targetDir, { mode: 0o700 });
        created = true;
      } catch (retryError) {
        if (retryError?.code !== 'EEXIST') throw retryError;
      }
    } else if (error?.code !== 'EEXIST') {
      throw error;
    }
  }
  const flags =
    fs.constants.O_RDONLY |
    (fs.constants.O_DIRECTORY || 0) |
    (fs.constants.O_NOFOLLOW || 0);
  let fd;
  try {
    fd = fs.openSync(targetDir, flags);
  } catch (error) {
    if (error && (error.code === 'ELOOP' || error.code === 'ENOTDIR')) {
      throw new Error(
        `refusing symlinked or non-directory ${dirLabel} path: ${directory}`,
        { cause: error },
      );
    }
    throw error;
  }
  try {
    const st = fs.fstatSync(fd);
    if (!st.isDirectory()) {
      throw new Error(`refusing non-directory ${dirLabel} path: ${directory}`);
    }
    if (typeof process.getuid === 'function' && st.uid !== process.getuid()) {
      throw new Error(`refusing ${dirLabel} directory not owned by current user: ${directory}`);
    }
    const mode = st.mode & 0o7777;
    if (!created) {
      if ((mode & 0o7000) !== 0) {
        throw new Error(
          `refusing ${dirLabel} directory with special mode bits 0o${mode.toString(8)}: ${directory}`,
        );
      }
      if ((mode & 0o022) !== 0) {
        throw new Error(`refusing group- or world-writable ${dirLabel} directory: ${directory}`);
      }
      if ((mode & 0o077) !== 0) {
        const normalized = path.normalize(targetDir);
        const isDedicatedPactDir =
          path.basename(targetDir) === 'pact-harness' &&
          targetDir !== '.' &&
          normalized !== '.' &&
          !isCwdOrHome(targetDir);
        if (!isDedicatedPactDir) {
          throw new Error(
            `refusing overly permissive ${dirLabel} directory mode 0o${mode.toString(8)}: ${directory}`,
          );
        }
        fs.fchmodSync(fd, 0o700);
        const verified = fs.fstatSync(fd).mode & 0o7777;
        if (verified !== 0o700) {
          throw new Error(
            `unable to secure ${dirLabel} directory to 0o700 (got 0o${verified.toString(8)}): ${directory}`,
          );
        }
      }
    } else if (mode !== 0o700) {
      fs.fchmodSync(fd, 0o700);
      const verified = fs.fstatSync(fd).mode & 0o7777;
      if (verified !== 0o700) {
        throw new Error(
          `unable to secure ${dirLabel} directory to 0o700 (got 0o${verified.toString(8)}): ${directory}`,
        );
      }
    }
  } finally {
    fs.closeSync(fd);
  }
}

let tempSequence = 0;

function nextTempToken() {
  if (typeof globalThis.crypto?.randomUUID === 'function') {
    return globalThis.crypto.randomUUID();
  }
  tempSequence += 1;
  return Date.now() + '.' + tempSequence;
}

// Kept self-contained in sync with adapters/dsh/lib/worker.js::validateStateRoot
// because W2b (forge_readiness.test.js) restricts static imports here to node:fs/os/path.
function validateStateRoot(stateRoot) {
  if (typeof stateRoot !== 'string' || !stateRoot.trim() || stateRoot !== stateRoot.trim()) {
    throw new Error('refusing invalid stateRoot: must be a non-empty string without surrounding whitespace');
  }
  if (stateRoot.includes('\0')) {
    throw new Error('refusing invalid stateRoot: contains NUL byte');
  }
  if (stateRoot.split(/[\\/]+/).some((seg) => seg === '.' || seg === '..')) {
    throw new Error(`refusing invalid stateRoot with relative dot segment: ${stateRoot}`);
  }
  return stateRoot;
}

/** Atomic temp+rename, mode 0600; a failed write keeps the previous record. */
export function writeForgeReadinessRecord(stateRoot, record) {
  const validRoot = validateStateRoot(stateRoot);
  const directory = path.join(validRoot, 'pact-harness');
  ensurePrivateHarnessDir(directory, { label: 'pact-harness' });
  cleanupStaleTemporaries(directory);
  const target = path.join(directory, RECORD_FILE);
  try {
    if (fs.lstatSync(target).isSymbolicLink()) {
      throw new Error(`refusing symlinked forge readiness record path: ${target}`);
    }
  } catch (error) {
    if (error?.code !== 'ENOENT') throw error;
  }
  const temporary = path.join(
    directory,
    '.forge-readiness.' + process.pid + '.' + nextTempToken() + '.tmp',
  );
  const tmpFlags =
    fs.constants.O_WRONLY |
    fs.constants.O_CREAT |
    fs.constants.O_EXCL |
    (fs.constants.O_NOFOLLOW || 0);
  let createdTemp = false;
  try {
    const tmpFd = fs.openSync(temporary, tmpFlags, 0o600);
    createdTemp = true;
    try {
      fs.writeFileSync(tmpFd, JSON.stringify(record, null, 2) + '\n');
      fs.fchmodSync(tmpFd, 0o600);
    } finally {
      fs.closeSync(tmpFd);
    }
    fs.renameSync(temporary, target);
    createdTemp = false;
    return target;
  } catch (error) {
    if (createdTemp) {
      try {
        fs.rmSync(temporary, { force: true });
      } catch {
        // nothing to clean
      }
      createdTemp = false;
    }
    throw error;
  } finally {
    // The record copy is the deliverable; a temp file we created must never survive.
    if (createdTemp) {
      try {
        if (fs.existsSync(temporary)) fs.rmSync(temporary, { force: true });
      } catch {
        // already gone
      }
    }
  }
}

/** Ask the provider once; classify what cannot answer as unknown, never ready. */
export async function probeReadiness(forge, repository, { timeoutMs = PROBE_TIMEOUT_MS } = {}) {
  try {
    const result = await forge.readiness(repository, AbortSignal.timeout(timeoutMs));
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
    return {
      status: 'unknown',
      detail: 'probe-error',
      message: error?.message ?? String(error),
    };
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
 * Fire-and-forget lead-activation hook: wait for the service if it mounts late,
 * otherwise record the honest degradation after a short grace period.
 */
export function recordForgeReadinessWhenReady({
  ctx,
  settings = {},
  cwd,
  sessionId = null,
  env = process.env,
  logger = null,
  now = () => new Date(),
  delayMs = NOT_APPLICABLE_DELAY_MS,
} = {}) {
  const stateRoot = settings.stateRoot;
  if (!stateRoot) return;
  const attempt = () => {
    const forge = serviceOf(ctx, 'forge');
    if (!forge) return false;
    void probeAndRecordForgeReadiness({ stateRoot, forge, cwd, sessionId, env, now }).catch((error) => {
      logger?.warn?.('pact-dsh: forge readiness probe failed: ' + (error?.message ?? error));
    });
    return true;
  };
  if (attempt()) return;
  let mounted = false;
  try {
    if (typeof ctx?.inject === 'function') {
      ctx.inject(['forge'], () => {
        mounted = true;
        try {
          attempt();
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
  const timer = setTimeout(() => {
    try {
      if (!mounted && !attempt()) {
        void probeAndRecordForgeReadiness({ stateRoot, forge: null, cwd, sessionId, env, now }).catch(
          (error) => {
            logger?.warn?.(
              'pact-dsh: forge readiness record failed: ' + (error?.message ?? error),
            );
          },
        );
      }
    } catch (error) {
      logger?.warn?.('pact-dsh: forge readiness record failed: ' + (error?.message ?? error));
    }
  }, Math.max(0, Number(delayMs) || 0));
  timer?.unref?.();
}
