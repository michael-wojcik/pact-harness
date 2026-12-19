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
import os from 'node:os';
import path from 'node:path';
import { realpathSync } from 'node:fs';
import { StatePathError, STATE_PATH_UNSAFE, ensurePrivateDir, resolveStateRoot } from './state_paths.js';

const START_TIMEOUT_MS = 20000;
const DEFAULT_TIMEOUT_MS = 60000;
//: How long a respawn waits for the old child to leave before SIGKILL.
const CHILD_EXIT_TIMEOUT_MS = 5000;
//: Capabilities this client advertises and requires from the Python worker.
export const SUPPORTED_ENVELOPE_VERSIONS = Object.freeze([1, 2]);
export const REQUIRED_DIRECTIVES = Object.freeze(['turn_stop']);
export const WORKER_CAPABILITY_MISSING = 'worker_capability_missing';
export const WORKER_CAPABILITY_MALFORMED = 'worker_capability_malformed';
export const WORKER_SOCKET_PATH_TOO_LONG = 'WORKER_SOCKET_PATH_TOO_LONG';

/** A structured failure of worker capability negotiation (never silent success). */
export class WorkerCapabilityError extends Error {
  constructor(code, message) {
    super(message);
    this.name = 'WorkerCapabilityError';
    this.code = code;
  }
}

// AF_UNIX sockaddr_un.sun_path includes the terminating NUL. macOS/Darwin and
// the BSDs allow 103 path bytes (104-byte buffer); Linux allows 107 (108-byte
// buffer). A path that does not fit fails at bind time, never by selecting an
// insecure fallback directory.
const AF_UNIX_SUN_PATH_BYTES = process.platform === 'linux' ? 108 : 104;

/** A deterministic, non-retryable refusal of an overlong AF_UNIX socket path. */
export class WorkerSocketPathError extends Error {
  constructor(message, { path: socketPath, actualBytes, limitBytes, maxPathBytes, cause } = {}) {
    super(message, cause === undefined ? undefined : { cause });
    this.name = 'WorkerSocketPathError';
    this.code = WORKER_SOCKET_PATH_TOO_LONG;
    this.path = socketPath;
    this.actualBytes = actualBytes;
    this.limitBytes = limitBytes;
    this.maxPathBytes = maxPathBytes;
  }
}

/** A stable failure when the configured worker executable cannot be spawned. */
export class WorkerSpawnError extends Error {
  constructor(message, { cause, code } = {}) {
    super(message, cause === undefined ? undefined : { cause });
    this.name = 'WorkerSpawnError';
    this.reasonCode = 'worker_spawn_failed';
    const effectiveCode = code ?? cause?.code;
    this.code = typeof effectiveCode === 'string' && effectiveCode ? effectiveCode : 'WORKER_SPAWN_FAILED';
    if (cause?.errno !== undefined) this.errno = cause.errno;
    if (cause?.syscall !== undefined) this.syscall = cause.syscall;
    if (cause?.path !== undefined) this.path = cause.path;
  }
}

function workerSpawnFailure(error) {
  if (error instanceof WorkerSpawnError) return error;
  return new WorkerSpawnError(`pact-dsh: worker process failed to spawn: ${error?.message ?? error}`, {
    cause: error,
  });
}

//: How many tree moves one evaluation may absorb. The worker refuses a stale
//: request BEFORE it dispatches any hook, so a retry cannot double-apply a
//: gate; the bound only stops a pathological tree that keeps changing.
export const MAX_TREE_RETRIES = 4;

let socketCounter = 0;

/** Derive the next per-process socket path; preparePrivateSocketPath enforces its AF_UNIX byte limit. */
export function socketPathFor(stateRoot, pid = process.pid) {
  socketCounter += 1;
  const stem = `dsh-${pid}-${socketCounter}.sock`;
  if (stateRoot) return path.join(String(stateRoot), 'pact-harness', stem);
  return path.join(os.tmpdir(), 'pact-harness', stem);
}

/**
 * Validate/create the socket parent as a real 0700 directory.
 * The operator-owned state root (and the platform temp directory) may be
 * aliases; everything below them is validated without following symlinks.
 * A configured parent (`configured: true`, an operator-supplied socketPath) is
 * strict: an existing directory must already be real, owned and exactly 0700,
 * and is never chmod'd; broader modes raise STATE_PATH_UNSAFE. The explicit
 * `adapterOwned: true` opt-in is used only by HarnessWorker's default derived
 * socket under an operator-owned stateRoot: the raw stateRoot may be a short
 * symlink alias, but its canonical physical target must be owned by this uid;
 * the raw socket parent must be exactly `<raw-root>/pact-harness` and the leaf
 * `dsh-<pid>-<counter>.sock`. The physical leaf is validated or created with
 * strictExisting: true (no repair, no chmod of a pre-existing broad or foreign
 * directory) and never follows a symlink below the physical root. This is a
 * same-uid, point-in-time path-based guard, not privilege separation or an
 * openat2-style race exclusion. Direct helper callers without adapterOwned are
 * not opted in; direct/legacy derivation retains repair semantics. Missing
 * directories are created 0700 in every mode.
 * Returns the validated absolute socket path in the caller's spelling (keeping
 * macOS /var aliases short enough for AF_UNIX's sun_path limit).
 */
const DERIVED_ADAPTER_SOCKET_LEAF = /^dsh-[0-9]+-[0-9]+\.sock$/;

function validateAdapterOwnedSocketParent(absoluteSocket, stateRoot) {
  const rawRoot = path.resolve(String(stateRoot));
  const rawParent = path.join(rawRoot, 'pact-harness');
  if (path.dirname(absoluteSocket) !== rawParent || !DERIVED_ADAPTER_SOCKET_LEAF.test(path.basename(absoluteSocket))) {
    throw new StatePathError(
      STATE_PATH_UNSAFE,
      `pact-dsh: refusing a socket outside the derived adapter-owned pact-harness path: ${absoluteSocket}`,
      { path: absoluteSocket },
    );
  }
  // resolveStateRoot supports the operator-owned rawRoot alias, returns its
  // physical directory, and refuses dangling aliases/non-directories.
  const canonicalRoot = resolveStateRoot(rawRoot);
  if (canonicalRoot === path.parse(canonicalRoot).root) {
    throw new StatePathError(STATE_PATH_UNSAFE, 'pact-dsh: refusing the filesystem root as an adapter state root', {
      path: rawRoot,
    });
  }
  // strictExisting never chmods a pre-existing broad or foreign leaf; only a
  // newly created missing pact-harness directory is assigned 0700.
  const canonicalParent = ensurePrivateDir(canonicalRoot, ['pact-harness'], {
    mode: 0o700,
    strictExisting: true,
  });
  const expectedParent = path.join(canonicalRoot, 'pact-harness');
  let observedRawParent;
  try { observedRawParent = realpathSync(rawParent); } catch { observedRawParent = null; }
  if (canonicalParent !== expectedParent || observedRawParent !== canonicalParent) {
    throw new StatePathError(
      STATE_PATH_UNSAFE,
      `pact-dsh: socket parent does not resolve to the validated private directory: ${rawParent}`,
      { path: rawParent },
    );
  }
}

export function preparePrivateSocketPath(socketPath, stateRoot, { configured = false, adapterOwned = false } = {}) {
  if (typeof configured !== 'boolean') throw new TypeError('pact-dsh: configured socket parent mode must be a boolean');
  if (typeof adapterOwned !== 'boolean') throw new TypeError('pact-dsh: adapter-owned socket parent mode must be a boolean');
  if (configured && adapterOwned) throw new TypeError('pact-dsh: configured and adapter-owned socket modes are mutually exclusive');
  const absoluteSocket = path.resolve(String(socketPath));
  const actualBytes = Buffer.byteLength(absoluteSocket, 'utf8');
  const limitBytes = AF_UNIX_SUN_PATH_BYTES;
  const maxPathBytes = limitBytes - 1;
  if (actualBytes > maxPathBytes) {
    throw new WorkerSocketPathError(
      `pact-dsh: worker socket path requires ${actualBytes} UTF-8 bytes, exceeding the AF_UNIX sun_path limit on ${process.platform} (${limitBytes} bytes including the terminating NUL; maximum ${maxPathBytes} path bytes); configure a shorter stateRoot or socketPath`,
      { path: absoluteSocket, actualBytes, limitBytes, maxPathBytes },
    );
  }
  const parent = path.dirname(absoluteSocket);
  if (adapterOwned) {
    if (typeof stateRoot !== 'string' && !(stateRoot instanceof String)) {
      throw new TypeError('pact-dsh: adapter-owned socket parent requires a stateRoot');
    }
    validateAdapterOwnedSocketParent(absoluteSocket, stateRoot);
    return absoluteSocket;
  }
  const privateOptions = { mode: 0o700, strictExisting: configured };
  let canonicalDir;
  if (stateRoot) {
    const root = path.resolve(String(stateRoot));
    const relative = path.relative(root, parent);
    if (relative === '' || (!relative.startsWith('..') && !path.isAbsolute(relative))) {
      const segments = relative === '' ? [] : relative.split(path.sep);
      canonicalDir = ensurePrivateDir(root, segments, privateOptions);
    }
  }
  if (!canonicalDir && !stateRoot && !configured) {
    const tempRoot = path.resolve(os.tmpdir());
    const relative = path.relative(tempRoot, parent);
    const parts = relative.split(path.sep);
    if (relative === '' || parts[0] !== 'pact-harness') {
      throw new Error('pact-dsh: refusing an unconfined default worker socket directory');
    }
    canonicalDir = ensurePrivateDir(tempRoot, parts, privateOptions);
  }
  if (!canonicalDir) {
    // A custom absolute socket path outside stateRoot: validate/create its
    // parent itself. Never chmod the shared temp root or a filesystem root.
    const canonicalTemp = (() => { try { return realpathSync(os.tmpdir()); } catch { return path.resolve(os.tmpdir()); } })();
    let canonicalParent;
    try { canonicalParent = realpathSync(parent); } catch { canonicalParent = null; }
    if (parent === path.resolve(os.tmpdir()) || canonicalParent === canonicalTemp || parent === path.parse(parent).root) {
      throw new Error(`pact-dsh: refusing a shared or root worker socket directory: ${parent}`);
    }
    canonicalDir = ensurePrivateDir(parent, [], privateOptions);
  }
  // Keep the caller's validated spelling: canonicalising a platform alias
  // such as macOS /var -> /private/var can push a socket past AF_UNIX's
  // sun_path limit. ensurePrivateDir proved canonicalDir is the same real
  // owned 0700 directory; the leaf is bound inside it.
  return absoluteSocket;
}

function validateWorkerProtocol(response) {
  const protocol = response?.protocol;
  if (protocol === undefined || protocol === null) {
    throw new WorkerCapabilityError(
      WORKER_CAPABILITY_MISSING,
      'worker did not advertise its protocol capabilities; the worker is older than this client requires',
    );
  }
  if (typeof protocol !== 'object' || Array.isArray(protocol)) {
    throw new WorkerCapabilityError(
      WORKER_CAPABILITY_MALFORMED,
      'worker protocol banner is malformed: expected an object with envelopeVersions and directives arrays',
    );
  }
  const versions = protocol.envelopeVersions;
  const directives = protocol.directives;
  if (
    !Array.isArray(versions) ||
    !versions.every((value) => Number.isInteger(value)) ||
    !Array.isArray(directives) ||
    !directives.every((value) => typeof value === 'string')
  ) {
    throw new WorkerCapabilityError(
      WORKER_CAPABILITY_MALFORMED,
      'worker protocol banner is malformed: envelopeVersions must be integers and directives must be strings',
    );
  }
  const missingVersions = SUPPORTED_ENVELOPE_VERSIONS.filter((value) => !versions.includes(value));
  const missingDirectives = REQUIRED_DIRECTIVES.filter((value) => !directives.includes(value));
  if (missingVersions.length > 0 || missingDirectives.length > 0) {
    const missing = [...missingVersions.map((v) => `envelope v${v}`), ...missingDirectives].join(', ');
    throw new WorkerCapabilityError(
      WORKER_CAPABILITY_MISSING,
      `worker does not provide required capabilities: ${missing}`,
    );
  }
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

function workerStartFailure(error) {
  const message = `worker failed to start: ${error?.message ?? error}`;
  if (error instanceof WorkerSpawnError) {
    return new WorkerSpawnError(message, { cause: error, code: error.code });
  }
  if (error instanceof WorkerSocketPathError) {
    return new WorkerSocketPathError(message, {
      path: error.path,
      actualBytes: error.actualBytes,
      limitBytes: error.limitBytes,
      maxPathBytes: error.maxPathBytes,
      cause: error,
    });
  }
  if (error instanceof StatePathError) {
    const failure = new Error(message, { cause: error });
    failure.code = error.code;
    if (error.path !== undefined) failure.path = error.path;
    return failure;
  }
  return staleTreeError(message);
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
    //: Classification: options.socketPath supplied (non-null/undefined) is an
    //: operator-configured path, honoured for every generation and validated
    //: strictly without chmod. Omitted/null with a stateRoot is adapter-owned:
    //: socketPathFor() derives a path under that root, whose canonical physical
    //: pact-harness leaf must already be private 0700 or be newly created (never
    //: repaired), and each generation gets a new leaf so a closing worker
    //: cannot race its replacement. Without a stateRoot the temp default keeps
    //: its legacy contract.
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
    if (this.optionsSocketPath != null) return this.optionsSocketPath;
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
    const attempt = this.#start();
    this.starting = attempt;
    // A rejected start attempt (socket path unavailable, spawn/handshake
    // failure) must not poison the client forever. Clear ONLY this exact
    // attempt after it rejects; concurrent callers share it, a successful
    // start remains cached, and a later repaired options/state can retry.
    attempt.catch(() => {
      if (this.starting === attempt) this.starting = null;
    });
    return attempt;
  }

  async #start() {
    this.generation += 1;
    this.stopping = false;
    this.socketPath = this.#nextSocketPath(this.generation === 1);
    // Only the default derived socket under an operator-owned stateRoot opts
    // into the adapter-owned trust rule. A configured socketPath and default
    // temp-directory mode keep their existing strict/legacy contracts.
    const adapterOwned = this.optionsSocketPath == null && Boolean(this.stateRoot);
    this.socketPath = preparePrivateSocketPath(this.socketPath, this.stateRoot, {
      configured: this.optionsSocketPath != null,
      adapterOwned,
    });
    const args = ['-m', 'pact_harness', 'serve', '--socket', this.socketPath];
    if (adapterOwned) args.push('--adapter-state-root', path.resolve(String(this.stateRoot)));
    if (this.pluginRoot) args.push('--plugin-root', String(this.pluginRoot));
    let child;
    try {
      child = spawn(this.python, args, {
        env: { ...this.env },
        stdio: ['ignore', 'ignore', 'pipe'],
      });
    } catch (error) {
      throw workerSpawnFailure(error);
    }
    this.child = child;
    let stderr = '';
    let exited = false;
    let running = false;
    let spawnError = null;
    let resolveTerminal;
    const terminal = new Promise((resolve) => { resolveTerminal = resolve; });
    let terminalSettled = false;
    const signalTerminal = () => {
      if (terminalSettled) return;
      terminalSettled = true;
      resolveTerminal();
    };
    const clearOwnedChild = () => {
      // Only ever clear the attempt this child belongs to; a later retry owns
      // its own starting/child state.
      if (this.child === child) {
        this.starting = null;
        this.child = null;
      }
    };
    // Attach the error listener immediately after spawn. A missing or invalid
    // executable emits 'error' asynchronously (often with no 'exit' at all);
    // leaving it unhandled would crash the host. During startup the first
    // process error is a stable spawn rejection; once warm, the listener stays
    // installed and only diagnoses concurrent process errors.
    child.on('error', (error) => {
      if (!running) {
        if (!spawnError) spawnError = workerSpawnFailure(error);
        exited = true;
        clearOwnedChild();
        signalTerminal();
        return;
      }
      if (!this.stopping && this.logger?.warn) {
        this.logger.warn(`pact-dsh: worker process error: ${error?.message ?? error}`);
      }
    });
    child.stderr?.setEncoding?.('utf8');
    child.stderr?.on?.('data', (chunk) => {
      stderr += String(chunk);
    });
    child.once('exit', (code, signal) => {
      exited = true;
      clearOwnedChild();
      signalTerminal();
      if (!this.stopping && !spawnError && (code !== 0 || signal !== null) && this.logger?.warn) {
        const reason = code === null ? signal : code;
        this.logger.warn(`pact-dsh: worker exited with ${reason}: ${stderr.trim()}`);
      }
    });

    const deadline = Date.now() + this.startTimeoutMs;
    while (Date.now() < deadline) {
      if (spawnError) throw spawnError;
      if (exited) throw staleTreeError(`worker exited during startup: ${stderr.trim()}`);
      try {
        // Wake immediately on a startup error/exit instead of waiting for the
        // socket probe to time out. Promise.race handles the losing probe's
        // eventual rejection, so it cannot become an unhandled rejection.
        const outcome = await Promise.race([
          requestOverSocket(this.socketPath, { type: 'ping' }, 500)
            .then((value) => ({ type: 'reply', value })),
          terminal.then(() => ({ type: 'terminal' })),
        ]);
        if (outcome.type !== 'reply') {
          if (spawnError) throw spawnError;
          throw staleTreeError(`worker exited during startup: ${stderr.trim()}`);
        }
        const reply = outcome.value;
        if (spawnError) throw spawnError;
        if (exited) throw staleTreeError(`worker exited during startup: ${stderr.trim()}`);
        if (reply?.status === 'stale-tree') {
          // The tree moved between spawn and handshake; let the caller retry.
          try {
            await this.#stopChild(child);
          } finally {
            // #stopChild marks the kill as intentional; the next attempt is not
            // a user stop, so clear the warning-suppression flag before unwinding.
            this.stopping = false;
            clearOwnedChild();
          }
          throw staleTreeError('worker tree changed during startup');
        }
        running = true;
        return this;
      } catch (error) {
        if (spawnError) throw spawnError;
        if (error?.staleTree) throw error;
        if (exited) throw staleTreeError(`worker exited during startup: ${stderr.trim()}`);
        await new Promise((resolve) => setTimeout(resolve, 50));
      }
    }
    if (spawnError) throw spawnError;
    if (exited) throw staleTreeError(`worker exited during startup: ${stderr.trim()}`);
    try {
      await this.#stopChild(child);
    } finally {
      this.stopping = false;
      clearOwnedChild();
    }
    throw new Error('worker did not accept a connection in time');
  }

  /** Kill one child and wait for it to leave (bounded, then SIGKILL). */
  async #stopChild(child) {
    if (!child || childIsDead(child)) return;
    this.stopping = true;
    await new Promise((resolve) => {
      let settled = false;
      let timer = null;
      const finish = () => {
        if (settled) return;
        settled = true;
        if (timer) clearTimeout(timer);
        resolve();
      };
      child.once('exit', finish);
      timer = setTimeout(() => {
        try {
          child.kill('SIGKILL');
        } catch {
          // already gone
        }
        finish();
      }, CHILD_EXIT_TIMEOUT_MS);
      try {
        const signalled = child.kill();
        if (signalled === false && childIsDead(child)) finish();
      } catch {
        // The process was already gone or could not be signalled.
        finish();
      }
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
          throw workerStartFailure(error);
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
              supported_envelope_versions: [...SUPPORTED_ENVELOPE_VERSIONS],
              required_capabilities: [...REQUIRED_DIRECTIVES],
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
          if (response.code) {
            throw new WorkerCapabilityError(response.code, response.error ?? 'worker reported an evaluation error');
          }
          throw new Error(response.error ?? 'worker reported an evaluation error');
        }
        // A successful evaluation must carry the capability banner. A legacy
        // worker that omits it cannot enforce v2/turn_stop, so fail explicitly.
        validateWorkerProtocol(response);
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

  /**
   * Resolve the project-memory target through the pinned Python resolver.
   *
   * No path is guessed in JavaScript: the worker loads the pinned plugin's
   * own resolver and drift helpers. Typed resolver errors are returned as
   * {status: 'error', ok: false, code, message}; infrastructure failures
   * throw and stale workers respawn under the same discipline as evaluate.
   */
  resolveProjectMemory(input, projectDir, sessionId, stateRoot, teamName) {
    const options = input && typeof input === 'object' && !Array.isArray(input)
      ? input
      : { cwd: input, projectDir, sessionId, stateRoot, teamName };
    const run = () => this.#resolveProjectMemoryOnce(options);
    const next = this.queue.then(run, run);
    this.queue = next.then(
      () => undefined,
      () => undefined,
    );
    return next;
  }

  async #resolveProjectMemoryOnce(options) {
    return retryStale(
      async () => {
        if (this.stopped) {
          throw new Error('worker was stopped before dispatch; refusing to resolve project memory');
        }
        try {
          await this.start();
        } catch (error) {
          throw workerStartFailure(error);
        }
        let response;
        try {
          response = await requestOverSocket(
            this.socketPath,
            {
              type: 'resolve_project_memory',
              cwd: options.cwd,
              projectDir: options.projectDir,
              sessionId: options.sessionId,
              stateRoot: options.stateRoot ?? this.stateRoot,
              teamName: options.teamName ?? null,
              timeout_s: Math.max(1, Math.floor(this.timeoutMs / 1000)),
            },
            this.timeoutMs,
          );
        } catch (error) {
          if (error?.preDispatch === true && !this.stopped) {
            throw staleTreeError(
              `worker unreachable before dispatch: ${error?.message ?? error}`,
            );
          }
          throw error;
        }
        if (response?.status === 'stale-tree') {
          if (this.stopped) {
            throw new Error('worker was stopped during project-memory resolution; not retrying');
          }
          throw staleTreeError(
            'worker tree identity changed while running; refusing to answer from stale gates',
          );
        }
        if (response?.status === 'error') {
          if (typeof response.code !== 'string' || !response.code) {
            throw new Error('worker returned a project-memory error without a typed code');
          }
          return response;
        }
        if (response?.status !== 'ok' || response?.ok !== true || !response?.target) {
          throw new Error('worker returned an unreadable project-memory resolution');
        }
        return response;
      },
      {
        onRetry: async () => {
          if (this.stopped) {
            throw new Error('worker stopped during project-memory resolution; refusing to retry');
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
