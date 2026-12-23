/**
 * The bridge's client for the warm harness worker.
 *
 * One worker serves the whole session: it imports PACT's shared tree once and
 * forks a child per hook, so a tool call pays a socket round trip and a fork
 * instead of a fresh interpreter start per hook. The bridge starts it lazily
 * and stops it when the plugin is disposed.
 *
 * A worker is only warm for ONE tree. The Python side imports hooks/shared and
 * the engine caches the hook registry, so a tree swap under a live host would
 * otherwise be served with stale gates. Every request therefore carries the
 * worker's tree identity and a changed tree answers 'stale-tree'; this client
 * refuses that worker, starts a new one (a fresh socket generation unless the
 * caller configured a fixed path) and retries the evaluation. Evaluations are
 * serialised because one worker has one socket and one registry: two calls
 * racing a respawn could interleave and lose a reply.
 */

import { spawn } from 'node:child_process';
import { connect } from 'node:net';
import {
  closeSync,
  constants as fsConstants,
  fchmodSync,
  fstatSync,
  mkdirSync,
  openSync,
  realpathSync,
} from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const START_TIMEOUT_MS = 20000;
const DEFAULT_TIMEOUT_MS = 60000;
//: How long a respawn waits for the old child to leave before SIGKILL.
const CHILD_EXIT_TIMEOUT_MS = 5000;

//: How many tree moves one evaluation may absorb. The worker refuses a stale
//: request BEFORE it dispatches any hook, so a retry cannot double-apply a
//: gate; the bound only stops a pathological tree that keeps changing.
export const MAX_TREE_RETRIES = 4;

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
    resolved = realpathSync(directory);
  } catch {
    return true;
  }
  if (path.parse(resolved).root === resolved) return true;
  try {
    if (resolved === realpathSync(process.cwd())) return true;
  } catch {
    // ignore unreadable cwd
  }
  const safeHome = resolveSafeHome();
  if (safeHome !== null) {
    try {
      if (resolved === realpathSync(safeHome)) return true;
    } catch {
      // ignore unresolvable home candidate
    }
  }
  return false;
}

/**
 * Create (if missing) and atomically validate/tighten a private harness or socket
 * directory via `O_NOFOLLOW | O_DIRECTORY` + `fstatSync` + `fchmodSync`, aligned
 * with `python/src/pact_harness/runtime/warm.py::_validate_or_prepare_socket_parent`.
 *
 * Refuses `..` segments, symlinks, non-directories, foreign ownership, special mode
 * bits (`0o7000`), group/world-writable directories (`0o022`), and arbitrary
 * pre-existing permissive directories (such as `$HOME`, CWD, or custom non-`pact-harness`
 * dirs) without calling `fchmodSync`. Only a newly created directory or a dedicated
 * legacy `pact-harness` directory (not `$HOME` or CWD) with non-writable extra bits
 * (e.g. `0o755`) is tightened to `0o700`.
 */
export function ensurePrivateHarnessDir(directory, { label } = {}) {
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
    mkdirSync(targetDir, { mode: 0o700 });
    created = true;
  } catch (error) {
    if (error?.code === 'ENOENT') {
      const parent = path.dirname(targetDir);
      if (parent && parent !== targetDir) {
        mkdirSync(parent, { recursive: true });
      }
      try {
        mkdirSync(targetDir, { mode: 0o700 });
        created = true;
      } catch (retryError) {
        if (retryError?.code !== 'EEXIST') throw retryError;
      }
    } else if (error?.code !== 'EEXIST') {
      throw error;
    }
  }
  const flags =
    fsConstants.O_RDONLY |
    (fsConstants.O_DIRECTORY || 0) |
    (fsConstants.O_NOFOLLOW || 0);
  let fd;
  try {
    fd = openSync(targetDir, flags);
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
    const st = fstatSync(fd);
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
        fchmodSync(fd, 0o700);
        const verified = fstatSync(fd).mode & 0o7777;
        if (verified !== 0o700) {
          throw new Error(
            `unable to secure ${dirLabel} directory to 0o700 (got 0o${verified.toString(8)}): ${directory}`,
          );
        }
      }
    } else if (mode !== 0o700) {
      fchmodSync(fd, 0o700);
      const verified = fstatSync(fd).mode & 0o7777;
      if (verified !== 0o700) {
        throw new Error(
          `unable to secure ${dirLabel} directory to 0o700 (got 0o${verified.toString(8)}): ${directory}`,
        );
      }
    }
  } finally {
    closeSync(fd);
  }
}

/** Validate a raw stateRoot string before path.join collapses dot segments. */
export function validateStateRoot(stateRoot) {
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

let socketCounter = 0;

/** A per-process socket path short enough for a unix socket. */
export function socketPathFor(stateRoot, pid = process.pid) {
  if (stateRoot !== undefined && stateRoot !== null) {
    const validRoot = validateStateRoot(stateRoot);
    socketCounter += 1;
    return path.join(validRoot, 'pact-harness', `dsh-${pid}-${socketCounter}.sock`);
  }
  socketCounter += 1;
  return path.join(os.tmpdir(), 'pact-harness', `dsh-${pid}-${socketCounter}.sock`);
}

/** Send one JSON request over a unix socket and read one JSON response. */
export function requestOverSocket(socketPath, payload, timeoutMs = DEFAULT_TIMEOUT_MS) {
  return new Promise((resolve, reject) => {
    const client = connect(socketPath);
    let buffer = '';
    let settled = false;
    // True once the server accepted the connection. A failure BEFORE this is a
    // pre-dispatch failure (the request never reached a worker); a failure
    // AFTER it may have run a hook, so callers must not retry it blindly.
    let connected = false;
    const finish = (error, value) => {
      if (settled) return;
      settled = true;
      client.destroy();
      if (error) {
        error.preDispatch = !connected;
        reject(error);
      } else {
        resolve(value);
      }
    };
    client.setEncoding('utf8');
    client.setTimeout(timeoutMs);
    client.on('connect', () => {
      connected = true;
      try {
        client.write(JSON.stringify(payload) + '\n');
      } catch (error) {
        finish(error);
      }
    });
    client.on('data', (chunk) => {
      buffer += chunk;
      const newline = buffer.indexOf('\n');
      if (newline === -1) return;
      try {
        finish(null, JSON.parse(buffer.slice(0, newline)));
      } catch (error) {
        finish(new Error(`unreadable worker response: ${error.message}`));
      }
    });
    client.on('timeout', () => finish(new Error('worker request timed out')));
    client.on('error', (error) => finish(error));
    client.on('close', () => {
      if (!settled) finish(new Error('worker closed the connection without a response'));
    });
  });
}

/** Whether a child process has ended, by exit code or by signal. */
export function childIsDead(child) {
  return !child || child.exitCode !== null || child.signalCode !== null;
}

/** An error that a respawn may fix: a moved tree or a dead worker. */
export function staleTreeError(message) {
  const error = new Error(message);
  error.staleTree = true;
  return error;
}

/**
 * Retry an operation that may fail because the tree moved.
 *
 * Only errors marked staleTree are retried, and only up to maxRetries; any
 * other error (a gate's own failure, a hook timeout) is thrown on the first
 * attempt. onRetry is awaited so a caller can stop the old worker and wait for
 * its exit before the next attempt reuses a fixed socket path.
 */
export async function retryStale(asyncFn, { maxRetries = MAX_TREE_RETRIES, onRetry } = {}) {
  let lastError = null;
  for (let attempt = 0; attempt <= maxRetries; attempt += 1) {
    try {
      return await asyncFn(attempt);
    } catch (error) {
      lastError = error;
      if (!error?.staleTree || attempt === maxRetries) throw error;
      if (onRetry) await onRetry(attempt);
    }
  }
  throw lastError ?? new Error('worker evaluation failed');
}

export class HarnessWorker {
  constructor(options = {}) {
    this.python = options.python ?? 'python3';
    this.pluginRoot = options.pluginRoot;
    this.stateRoot = options.stateRoot;
    this.timeoutMs = options.timeoutMs ?? DEFAULT_TIMEOUT_MS;
    //: How long a start may wait for the handshake. A test seam: production
    //: uses the default.
    this.startTimeoutMs = options.startTimeoutMs ?? START_TIMEOUT_MS;
    this.env = options.env ?? process.env;
    this.logger = options.logger;
    //: A configured path is honoured for every generation (the old child is
    //: reaped before the new one binds); otherwise each generation gets a new
    //: path, which keeps a closing worker from racing its replacement.
    this.optionsSocketPath = options.socketPath ?? null;
    this.socketPath = options.socketPath ?? socketPathFor(this.stateRoot);
    this.child = null;
    this.starting = null;
    //: How many start attempts this client has made (one per generation). A
    //: failed attempt still consumes a generation; the socket moves with it.
    this.generation = 0;
    //: How many times the client refused a stale/dead worker.
    this.respawns = 0;
    //: True while an intentional stop/respawn is killing the old child, so its
    //: exit is not logged as a crash. It is never a lifecycle guard: only
    //: stopped (set by stop()) is terminal.
    this.stopping = false;
    //: Set by stop() and never cleared: a disposed client refuses to start a
    //: replacement, so an in-flight or queued call cannot resurrect the worker.
    this.stopped = false;
    //: Serialises evaluations: one worker is one socket and one registry.
    this.queue = Promise.resolve();
  }

  /** The socket path for the next worker generation. */
  #nextSocketPath(keepConstructorPath) {
    if (this.optionsSocketPath) return this.optionsSocketPath;
    if (keepConstructorPath) return this.socketPath;
    return socketPathFor(this.stateRoot);
  }

  /** Start the worker, or return the in-flight start. */
  start() {
    if (this.stopped) throw new Error('worker was stopped; refusing to start');
    if (this.child && childIsDead(this.child)) {
      // A worker that died (exit OR signal) is not a warm worker.
      this.starting = null;
      this.child = null;
    }
    if (this.starting) return this.starting;
    this.starting = this.#start();
    return this.starting;
  }

  async #start() {
    this.generation += 1;
    this.stopping = false;
    if (this.stateRoot !== undefined && this.stateRoot !== null) {
      validateStateRoot(this.stateRoot);
    }
    this.socketPath = this.#nextSocketPath(this.generation === 1);
    const rawSocketPath = String(this.socketPath ?? '');
    const socketBase = path.basename(rawSocketPath);
    if (
      !rawSocketPath.trim() ||
      rawSocketPath.includes('\0') ||
      rawSocketPath.endsWith('/') ||
      rawSocketPath.endsWith('\\') ||
      !socketBase ||
      socketBase === '.' ||
      socketBase === '..' ||
      rawSocketPath.split(/[\\/]+/).some((seg) => seg === '.' || seg === '..')
    ) {
      throw new Error(`refusing invalid warm socket path: ${rawSocketPath}`);
    }
    const socketDir = path.dirname(rawSocketPath);
    ensurePrivateHarnessDir(socketDir, {
      label: path.basename(socketDir) === 'pact-harness' ? 'pact-harness' : 'socket',
    });
    const args = ['-m', 'pact_harness', 'serve', '--socket', this.socketPath];
    if (this.pluginRoot) args.push('--plugin-root', String(this.pluginRoot));
    const child = spawn(this.python, args, {
      env: { ...this.env },
      stdio: ['ignore', 'ignore', 'pipe'],
    });
    this.child = child;
    let stderr = '';
    child.stderr?.setEncoding?.('utf8');
    child.stderr?.on?.('data', (chunk) => {
      stderr += String(chunk);
    });
    let exited = false;
    child.once('exit', (code, signal) => {
      exited = true;
      if (this.child === child) {
        this.starting = null;
        this.child = null;
      }
      if (!this.stopping && (code !== 0 || signal !== null) && this.logger?.warn) {
        const reason = code === null ? signal : code;
        this.logger.warn(`pact-dsh: worker exited with ${reason}: ${stderr.trim()}`);
      }
    });

    const deadline = Date.now() + this.startTimeoutMs;
    while (Date.now() < deadline) {
      if (exited) throw staleTreeError(`worker exited during startup: ${stderr.trim()}`);
      try {
        const reply = await requestOverSocket(this.socketPath, { type: 'ping' }, 500);
        if (reply?.status === 'stale-tree') {
          // The tree moved between spawn and handshake; let the caller retry.
          await this.#stopChild(child);
          // #stopChild marks the kill as intentional; the next attempt is not a
          // user stop, so clear the warning-suppression flag before unwinding.
          this.stopping = false;
          throw staleTreeError('worker tree changed during startup');
        }
        return this;
      } catch (error) {
        if (error?.staleTree) throw error;
        await new Promise((resolve) => setTimeout(resolve, 50));
      }
    }
    await this.#stopChild(child);
    this.stopping = false;
    throw new Error('worker did not accept a connection in time');
  }

  /** Kill one child and wait for it to leave (bounded, then SIGKILL). */
  async #stopChild(child) {
    if (!child || childIsDead(child)) return;
    this.stopping = true;
    child.kill();
    await new Promise((resolve) => {
      let settled = false;
      const finish = () => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        resolve();
      };
      const timer = setTimeout(() => {
        try {
          child.kill('SIGKILL');
        } catch {
          // already gone
        }
        finish();
      }, CHILD_EXIT_TIMEOUT_MS);
      child.once('exit', finish);
    });
  }

  /** Stop the stale worker; the next start binds a new generation. */
  async #respawn() {
    this.respawns += 1;
    const child = this.child;
    this.starting = null;
    this.child = null;
    await this.#stopChild(child);
    this.stopping = false;
  }

  /** Evaluate one normalised event, serialised behind earlier evaluations. */
  evaluate(event) {
    const run = () => this.#evaluateOnce(event);
    const next = this.queue.then(run, run);
    // Keep the chain usable after a failure; the caller still sees the error.
    this.queue = next.then(
      () => undefined,
      () => undefined,
    );
    return next;
  }

  async #evaluateOnce(event) {
    return retryStale(
      async () => {
        if (this.stopped) {
          throw new Error('worker was stopped before dispatch; refusing to evaluate');
        }
        try {
          await this.start();
        } catch (error) {
          // A start failure is provably pre-dispatch: no hook ran, so it is
          // safe to retry once the cause has been recorded.
          throw staleTreeError(`worker failed to start: ${error?.message ?? error}`);
        }
        let response;
        try {
          response = await requestOverSocket(
            this.socketPath,
            {
              type: 'evaluate',
              event,
              state_root: this.stateRoot,
              timeout_s: Math.max(1, Math.floor(this.timeoutMs / 1000)),
            },
            this.timeoutMs,
          );
        } catch (error) {
          // Retry ONLY a provably pre-dispatch failure (the request never
          // reached a server). A post-connect failure may already have run the
          // hook, so retrying it could duplicate the dispatch - one logical
          // session_end becoming two journal events. A hook timeout keeps the
          // worker alive and is never retried either.
          if (error?.preDispatch === true && !this.stopped) {
            throw staleTreeError(
              `worker unreachable before dispatch: ${error?.message ?? error}`,
            );
          }
          throw error;
        }
        if (response?.status === 'stale-tree') {
          if (this.stopped) {
            throw new Error('worker was stopped during evaluation; not retrying');
          }
          throw staleTreeError(
            'worker tree identity changed while running; refusing to serve stale gates',
          );
        }
        if (response?.status === 'error') {
          throw new Error(response.error ?? 'worker reported an evaluation error');
        }
        if (!response?.envelope) throw new Error('worker returned no envelope');
        return response.envelope;
      },
      {
        onRetry: async () => {
          if (this.stopped) {
            throw new Error('worker stopped during evaluation; refusing to retry');
          }
          await this.#respawn();
        },
      },
    );
  }

  /** Stop the worker; a stopped client is terminal and never respawns. */
  stop() {
    this.stopped = true;
    this.stopping = true;
    this.starting = null;
    const child = this.child;
    this.child = null;
    if (child && !childIsDead(child)) child.kill();
  }
}
