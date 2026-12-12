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

/** The bridge-side twin of pact_harness.paths.resolve_state_root (adapter dsh). */
export function resolveStateRoot({ configStateRoot, env = process.env, home = os.homedir() } = {}) {
  if (configStateRoot !== undefined) {
    if (typeof configStateRoot !== 'string' || !configStateRoot.trim()) {
      throw new TypeError('pact-dsh: stateRoot must be a non-empty path');
    }
    return configStateRoot;
  }
  const raw = typeof env.PACT_HOME === 'string' ? env.PACT_HOME.trim() : '';
  if (!raw) return path.join(String(home), '.pact');
  if (raw === '~') return String(home);
  if (raw.startsWith('~/')) return path.join(String(home), raw.slice(2));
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

/** The config path for the checkout containing cwd, worktree-aware, or null. */
export function locateGitConfig(cwd, { env = process.env } = {}) {
  if ((env.GIT_DIR || '').trim() || (env.GIT_WORK_TREE || '').trim()) {
    // A GIT_DIR/GIT_WORK_TREE override means the cwd's .git is not the whole
    // story; the spec degrades this case instead of guessing.
    return null;
  }
  let directory = path.resolve(String(cwd));
  for (;;) {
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
      // A submodule's gitdir points into the parent's modules tree; that is a
      // declared degradation, not a repository identity for this consumer.
      if (gitDir.split(path.sep).includes('modules')) return null;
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
  if (redacted.length <= bound) return redacted;
  return redacted.slice(0, bound) + ' [truncated]';
}

function pluginVersionOf(service) {
  const value = service?.pluginVersion ?? service?.version;
  return typeof value === 'string' && value.trim() ? value.trim() : null;
}

export function buildForgeReadinessRecord({
  service = null,
  repository = null,
  repositorySource = null,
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
    service: { mounted: Boolean(service), pluginVersion: pluginVersionOf(service) },
    repository: repository ?? null,
    repositorySource: repositorySource ?? null,
    status,
    message: sanitizeMessage(message),
    detail: detail ?? null,
  };
}

/** Atomic temp+rename, mode 0600; a failed write keeps the previous record. */
export function writeForgeReadinessRecord(stateRoot, record) {
  const directory = path.join(String(stateRoot), 'pact-harness');
  fs.mkdirSync(directory, { recursive: true });
  const target = path.join(directory, RECORD_FILE);
  const temporary = path.join(
    directory,
    '.forge-readiness.' + process.pid + '.' + Date.now() + '.tmp',
  );
  try {
    fs.writeFileSync(temporary, JSON.stringify(record, null, 2) + '\n', { mode: 0o600 });
    fs.chmodSync(temporary, 0o600);
    fs.renameSync(temporary, target);
    return target;
  } catch (error) {
    try {
      fs.rmSync(temporary, { force: true });
    } catch {
      // nothing to clean
    }
    throw error;
  } finally {
    // The record copy is the deliverable; a temp file must never survive.
    try {
      if (fs.existsSync(temporary)) fs.rmSync(temporary, { force: true });
    } catch {
      // already gone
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
    void probeAndRecordForgeReadiness({ stateRoot, forge, cwd, env, now }).catch((error) => {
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
        void probeAndRecordForgeReadiness({ stateRoot, forge: null, cwd, env, now }).catch(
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
