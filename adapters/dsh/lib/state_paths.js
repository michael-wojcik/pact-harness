/**
 * Confined, ownership-checked filesystem primitives for adapter state mirrors.
 *
 * The operator owns the state root (it may legitimately be a symlink alias, as
 * PACT_HOME can be). Everything BELOW that root is adapter-owned and must be a
 * real directory/file owned by this process's uid: symlinks, non-regular leaves
 * and foreign-owned entries are refused rather than followed. Reads use
 * O_NOFOLLOW on platforms that provide it; platforms without O_NOFOLLOW get an
 * explicit lstat+realpath check with a documented TOCTOU caveat. On macOS/Linux
 * (the supported hosts) the descriptor is checked with fstat after open.
 *
 * Known OS boundary: a same-uid process that renames a parent directory between
 * our lstat walk and the operation can redirect path resolution. That race is
 * outside path-based confinement; private 0700 directories are the boundary.
 */
import {
  chmodSync, closeSync, constants as fsConstants, fchmodSync, fstatSync, fsyncSync,
  lstatSync, mkdirSync, openSync, readFileSync, readdirSync, readSync, realpathSync,
  renameSync, unlinkSync, writeSync, ftruncateSync,
} from 'node:fs';
import crypto from 'node:crypto';
import path from 'node:path';

export const DIR_MODE = 0o700;
export const FILE_MODE = 0o600;
export const NAME_PATTERN = /^[A-Za-z0-9_-]+$/;
// A leaf is one safe stem plus dot-separated safe extensions (task-1.json).
const LEAF_PATTERN = /^[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*$/;
const MAX_COMPONENT_LENGTH = 255;
const DEFAULT_MAX_BYTES = 16 * 1024 * 1024;

export const MIRROR_SYMLINKED_COMPONENT = 'MIRROR_SYMLINKED_COMPONENT';
export const STATE_PATH_UNSAFE = 'STATE_PATH_UNSAFE';
export const STATE_PATH_UNSAFE_NAME = 'STATE_PATH_UNSAFE_NAME';
export const STATE_PATH_TOO_LARGE = 'STATE_PATH_TOO_LARGE';

export class StatePathError extends Error {
  constructor(code, message, { path: targetPath, cause } = {}) {
    super(message);
    this.name = 'StatePathError';
    this.code = code;
    if (targetPath !== undefined) this.path = targetPath;
    if (cause !== undefined) this.cause = cause;
  }
}

export function isStatePathRefusal(error) {
  const code = error && error.code;
  return (
    code === MIRROR_SYMLINKED_COMPONENT ||
    code === STATE_PATH_UNSAFE ||
    code === STATE_PATH_TOO_LARGE ||
    code === 'ELOOP' ||
    code === 'ENOTDIR'
  );
}

function unsafeName(label, value) {
  const error = new TypeError(
    'pact-dsh: refusing an unsafe ' + label + ': ' + JSON.stringify(value),
  );
  error.code = STATE_PATH_UNSAFE_NAME;
  return error;
}

/** Validate one adapter-owned directory component (strict allowlist). */
export function validateComponent(value, label = 'state path component') {
  if (typeof value !== 'string') throw unsafeName(label, value);
  if (value.length === 0 || value.length > MAX_COMPONENT_LENGTH || !NAME_PATTERN.test(value)) {
    throw unsafeName(label, value);
  }
  return value;
}

/** Validate a leaf filename: one safe stem plus dot-separated safe suffixes. */
export function validateLeaf(value, label = 'state filename') {
  if (typeof value !== 'string') throw unsafeName(label, value);
  if (value.length === 0 || value.length > MAX_COMPONENT_LENGTH || !LEAF_PATTERN.test(value)) {
    throw unsafeName(label, value);
  }
  return value;
}

export function isSafeName(value) {
  return typeof value === 'string' && value.length > 0 && value.length <= MAX_COMPONENT_LENGTH && NAME_PATTERN.test(value);
}

function symlinkRefusal(targetPath, what = 'path component') {
  return new StatePathError(
    MIRROR_SYMLINKED_COMPONENT,
    'pact-dsh: refusing a symlinked state ' + what + ': ' + targetPath,
    { path: targetPath },
  );
}

function unsafePath(targetPath, detail = 'unsafe state path') {
  return new StatePathError(
    STATE_PATH_UNSAFE,
    'pact-dsh: ' + detail + ': ' + targetPath,
    { path: targetPath },
  );
}

function mapFsError(error, targetPath, what = 'path component') {
  if (error instanceof StatePathError) return error;
  if (error && error.code === 'ELOOP') return symlinkRefusal(targetPath, what);
  if (error && (error.code === 'ENOTDIR' || error.code === 'ENOENT')) {
    return unsafePath(targetPath, 'path component is missing or not a directory (' + error.code + ')');
  }
  return new StatePathError(
    STATE_PATH_UNSAFE,
    'pact-dsh: unsafe state ' + what + ': ' + targetPath + ' (' + (error?.code ?? error?.message ?? error) + ')',
    { path: targetPath, cause: error },
  );
}

function nonPrivateDirectoryRefusal(targetPath, actualMode, requiredMode) {
  const actual = (actualMode & 0o777).toString(8).padStart(4, '0');
  const required = (requiredMode & 0o777).toString(8).padStart(4, '0');
  return unsafePath(
    targetPath,
    `existing directory is not private (mode ${actual}, expected ${required}); refusing to chmod it; choose or create a private directory with mode ${required}`,
  );
}

// Strict mode is for operator-configured socket parents. Platform aliases
// such as /tmp and /var are root-owned symlinks on macOS; any symlink created
// by this user in the configured chain is refused rather than followed.
function refuseUserOwnedSymlinkAncestors(absolutePath) {
  const parsed = path.parse(absolutePath);
  let current = parsed.root;
  const components = absolutePath.slice(parsed.root.length).split(path.sep).filter(Boolean);
  const euid = typeof process.geteuid === 'function' ? process.geteuid() : null;
  for (const component of components) {
    current = path.join(current, component);
    let stat;
    try {
      stat = lstatSync(current);
    } catch (error) {
      if (error && (error.code === 'ENOENT' || error.code === 'ENOTDIR')) return;
      throw mapFsError(error, current, 'directory');
    }
    if (!stat.isSymbolicLink()) continue;
    if (euid !== null && euid !== 0 && stat.uid === 0) continue;
    throw symlinkRefusal(current, 'configured socket parent directory');
  }
}

function sameUid(stat) {
  return typeof process.getuid === 'function' ? stat.uid === process.getuid() : true;
}

// Existing platform ancestors may be owned by this user or by root (for
// example /private/tmp). Other owners are never accepted as ancestors:
// callers must not create or repair directories through a foreign tree.
function sameUidOrRoot(stat) {
  return typeof process.getuid === 'function' ? stat.uid === 0 || sameUid(stat) : true;
}

function lstatOrNull(targetPath) {
  try {
    return lstatSync(targetPath);
  } catch (error) {
    if (error && error.code === 'ENOENT') return null;
    throw error;
  }
}

/**
 * Resolve the operator-owned state root to its canonical real path.
 * Only the root itself may be a symlink alias; the resolved target must be a
 * real directory owned by this uid. A missing root is canonicalized through
 * its nearest existing ancestor so callers can create it later. Dangling
 * aliases and non-directory roots are refused.
 */
export function resolveStateRoot(stateRoot) {
  const raw = String(stateRoot ?? '');
  if (!raw.trim() || raw.includes('\0')) {
    throw unsafePath(raw, 'state root is empty or invalid');
  }
  const absolute = path.resolve(raw);
  let real;
  try {
    real = realpathSync(absolute);
  } catch (error) {
    if (!error || (error.code !== 'ENOENT' && error.code !== 'ENOTDIR')) {
      if (error && error.code === 'ELOOP') throw symlinkRefusal(absolute, 'state root');
      throw unsafePath(absolute, 'state root cannot be resolved (' + (error?.code ?? error?.message) + ')');
    }
    if (error.code === 'ENOTDIR') throw unsafePath(absolute, 'state root has a non-directory component');
    // Walk upward to the nearest existing ancestor. A dangling symlink here is
    // an unsafe root alias, never a missing directory to create through.
    const tail = [];
    let cursor = absolute;
    let resolved = null;
    while (true) {
      let stat;
      try {
        stat = lstatSync(cursor);
      } catch (probeError) {
        if (probeError && probeError.code === 'ENOENT') {
          const parent = path.dirname(cursor);
          if (parent === cursor) throw unsafePath(absolute, 'state root has no existing ancestor');
          tail.unshift(path.basename(cursor));
          cursor = parent;
          continue;
        }
        if (probeError && probeError.code === 'ENOTDIR') throw unsafePath(cursor, 'state root has a non-directory ancestor');
        if (probeError && probeError.code === 'ELOOP') throw symlinkRefusal(cursor, 'state root');
        throw unsafePath(cursor, 'state root ancestor cannot be inspected (' + (probeError?.code ?? probeError?.message) + ')');
      }
      if (stat.isSymbolicLink()) {
        try {
          const target = realpathSync(cursor);
          const targetStat = lstatSync(target);
          if (!targetStat.isDirectory()) throw unsafePath(cursor, 'state root alias does not point to a directory');
          if (!sameUidOrRoot(targetStat)) throw unsafePath(target, 'state root ancestor is not owned by this user or root');
          resolved = target;
        } catch (aliasError) {
          if (aliasError instanceof StatePathError) throw aliasError;
          if (aliasError && (aliasError.code === 'ENOENT' || aliasError.code === 'ELOOP')) {
            throw symlinkRefusal(cursor, 'state root alias');
          }
          throw unsafePath(cursor, 'state root alias cannot be resolved');
        }
      } else if (!stat.isDirectory()) {
        throw unsafePath(cursor, 'state root ancestor is not a directory');
      } else {
        try {
          const target = realpathSync(cursor);
          const targetStat = lstatSync(target);
          if (!targetStat.isDirectory()) throw unsafePath(cursor, 'state root ancestor resolves to a non-directory');
          if (!sameUidOrRoot(targetStat)) throw unsafePath(target, 'state root ancestor is not owned by this user or root');
          resolved = target;
        } catch (realError) {
          if (realError instanceof StatePathError) throw realError;
          throw unsafePath(cursor, 'state root ancestor cannot be resolved');
        }
      }
      break;
    }
    real = tail.length ? path.join(resolved, ...tail) : resolved;
  }
  let stat;
  try {
    stat = lstatSync(real);
  } catch (error) {
    if (error && error.code === 'ENOENT') return real;
    throw unsafePath(real, 'state root cannot be inspected');
  }
  if (stat.isSymbolicLink()) throw symlinkRefusal(real, 'state root');
  if (!stat.isDirectory()) throw unsafePath(real, 'state root is not a directory');
  if (!sameUid(stat)) throw unsafePath(real, 'state root is not owned by this user');
  return real;
}

/**
 * Validate the real directory chain below the canonical root. Returns the
 * directory path, or null on a missing root/intermediate. Throws on any
 * symlink, non-directory or foreign-owned component.
 */
function walkDirectories(canonicalRoot, dirs, { includeMissingRoot = false } = {}) {
  let stat;
  try {
    stat = lstatSync(canonicalRoot);
  } catch (error) {
    if (error && (error.code === 'ENOENT' || error.code === 'ENOTDIR')) return null;
    throw mapFsError(error, canonicalRoot, 'directory');
  }
  if (stat.isSymbolicLink()) throw symlinkRefusal(canonicalRoot, 'directory');
  if (!stat.isDirectory()) throw unsafePath(canonicalRoot, 'state root is not a directory');
  if (!sameUid(stat)) throw unsafePath(canonicalRoot, 'state root is not owned by this user');
  let current = canonicalRoot;
  for (const component of dirs) {
    current = path.join(current, component);
    let entry;
    try {
      entry = lstatSync(current);
    } catch (error) {
      if (error && error.code === 'ENOENT') return null;
      throw mapFsError(error, current, 'directory');
    }
    if (entry.isSymbolicLink()) throw symlinkRefusal(current, 'directory');
    if (!entry.isDirectory()) throw unsafePath(current, 'state path component is not a directory');
    if (!sameUid(entry)) throw unsafePath(current, 'state path component is not owned by this user');
    let resolved;
    try {
      resolved = realpathSync(current);
    } catch (error) {
      throw mapFsError(error, current, 'directory');
    }
    if (resolved !== current) throw symlinkRefusal(current, 'directory');
  }
  return current;
}

function prepareSegments(segments, { leaf = true } = {}) {
  if (!Array.isArray(segments) || segments.length === 0) {
    throw new TypeError('pact-dsh: state path segments must be a non-empty array');
  }
  if (!leaf) return { dirs: segments.map((value, index) => validateComponent(value, `state path component[${index}]`)), leaf: null };
  const dirs = segments.slice(0, -1).map((value, index) => validateComponent(value, `state path component[${index}]`));
  const leafName = validateLeaf(segments[segments.length - 1]);
  return { dirs, leaf: leafName };
}

/**
 * Ensure an adapter-owned directory chain exists, is real/owned and has
 * explicit modes independent of umask. Missing directories are created one at
 * a time and chmod'd to 0700. By default the final directory is chmod'd to
 * `mode` (repairing pre-existing wider modes or restrictive-umask bits) for
 * adapter-owned state. With `strictExisting: true` (operator-configured
 * socket parents), a pre-existing final directory is never chmod'd: it must
 * already be a real owned directory with exactly `mode`, otherwise a typed
 * STATE_PATH_UNSAFE refusal explains how to choose/create a private directory.
 * Missing directories are still created 0700 in both modes. Returns the
 * canonical final directory path.
 */
// Create a missing private directory, or accept one that a concurrent owner
// just created between our lstat and mkdir. EEXIST is never treated as proof
// of safety on its own: the winner is re-inspected with lstat and must be a
// real directory owned by this uid, and already 0700 when strictExisting forbids
// repairing an operator-owned directory.
function createOrValidatePrivateDir(target, { repairExisting = true } = {}) {
  let created = false;
  try {
    mkdirSync(target, { mode: DIR_MODE });
    created = true;
  } catch (error) {
    if (!error || error.code !== 'EEXIST') throw mapFsError(error, target, 'directory');
  }
  let stat;
  try { stat = lstatSync(target); } catch (error) { throw mapFsError(error, target, 'directory'); }
  if (stat.isSymbolicLink()) throw symlinkRefusal(target, 'directory');
  if (!stat.isDirectory()) throw unsafePath(target, 'state path component is not a directory');
  if (!sameUid(stat)) throw unsafePath(target, 'state path component is not owned by this user');
  if (!repairExisting && !created) {
    if ((stat.mode & 0o777) !== DIR_MODE) {
      throw nonPrivateDirectoryRefusal(target, stat.mode, DIR_MODE);
    }
    const existing = lstatSync(target);
    if (existing.isSymbolicLink()) throw symlinkRefusal(target, 'directory');
    if (!existing.isDirectory()) throw unsafePath(target, 'state path component is not a directory');
    if (!sameUid(existing)) throw unsafePath(target, 'state path component is not owned by this user');
    if ((existing.mode & 0o777) !== DIR_MODE) {
      throw nonPrivateDirectoryRefusal(target, existing.mode, DIR_MODE);
    }
    return;
  }
  try { chmodSync(target, DIR_MODE); } catch (error) { throw mapFsError(error, target, 'directory'); }
  const checked = lstatSync(target);
  if (checked.isSymbolicLink()) throw symlinkRefusal(target, 'directory');
  if (!checked.isDirectory()) throw unsafePath(target, 'state path component is not a directory');
  if (!sameUid(checked)) throw unsafePath(target, 'state path component is not owned by this user');
  if ((checked.mode & 0o777) !== DIR_MODE) throw unsafePath(target, 'directory mode could not be verified');
}

export function ensurePrivateDir(stateRoot, segments = [], { mode = DIR_MODE, strictExisting = false } = {}) {
  if (!Array.isArray(segments)) throw new TypeError('pact-dsh: state path segments must be an array');
  if (!Number.isInteger(mode) || mode < 0 || mode > 0o777) throw new TypeError('pact-dsh: invalid private directory mode');
  if (typeof strictExisting !== 'boolean') throw new TypeError('pact-dsh: strictExisting must be a boolean');
  const dirs = segments.map((value, index) => validateComponent(value, `state path component[${index}]`));
  if (strictExisting) {
    const rawRoot = String(stateRoot ?? '');
    if (rawRoot.trim() && !rawRoot.includes('\0')) {
      refuseUserOwnedSymlinkAncestors(path.resolve(rawRoot));
    }
  }
  const canonicalRoot = resolveStateRoot(stateRoot);
  const parsed = path.parse(canonicalRoot);
  const anchor = parsed.root;
  const components = canonicalRoot.slice(anchor.length).split(path.sep).filter(Boolean);
  let current = anchor;
  let creating = false;
  for (const component of components) {
    current = path.join(current, component);
    if (creating) {
      createOrValidatePrivateDir(current, { repairExisting: !strictExisting });
      continue;
    }
    let stat;
    try {
      stat = lstatSync(current);
    } catch (error) {
      if (error && error.code === 'ENOENT') {
        creating = true;
        createOrValidatePrivateDir(current, { repairExisting: !strictExisting });
        continue;
      }
      throw mapFsError(error, current, 'directory');
    }
    if (stat.isSymbolicLink()) throw symlinkRefusal(current, 'directory');
    if (!stat.isDirectory()) throw unsafePath(current, 'directory is not a directory');
    if (!sameUidOrRoot(stat)) throw unsafePath(current, 'existing state path ancestor is not owned by this user or root');
  }
  // The canonical root itself must now be a real, owned directory.
  let rootStat;
  try { rootStat = lstatSync(canonicalRoot); } catch (error) { throw mapFsError(error, canonicalRoot, 'directory'); }
  if (!rootStat.isDirectory()) throw unsafePath(canonicalRoot, 'state root is not a directory');
  if (!sameUid(rootStat)) throw unsafePath(canonicalRoot, 'state root is not owned by this user');
  let target = canonicalRoot;
  if (dirs.length === 0) {
    if (strictExisting) {
      if ((rootStat.mode & 0o777) !== mode) {
        throw nonPrivateDirectoryRefusal(target, rootStat.mode, mode);
      }
      return target;
    }
    chmodSync(target, mode);
    const checked = lstatSync(target);
    if (!checked.isDirectory() || (checked.mode & 0o777) !== mode) throw unsafePath(target, 'directory mode could not be verified');
    return target;
  }
  for (let index = 0; index < dirs.length; index += 1) {
    target = path.join(target, dirs[index]);
    const isFinal = index === dirs.length - 1;
    let stat = lstatOrNull(target);
    if (stat === null) {
      createOrValidatePrivateDir(target, { repairExisting: !strictExisting });
      try { stat = lstatSync(target); } catch (error) { throw mapFsError(error, target, 'directory'); }
    } else {
      if (stat.isSymbolicLink()) throw symlinkRefusal(target, 'directory');
      if (!stat.isDirectory()) throw unsafePath(target, 'state path component is not a directory');
      if (!sameUid(stat)) throw unsafePath(target, 'state path component is not owned by this user');
    }
    let resolved;
    try { resolved = realpathSync(target); } catch (error) { throw mapFsError(error, target, 'directory'); }
    if (resolved !== target) throw symlinkRefusal(target, 'directory');
    if (isFinal) {
      if (strictExisting) {
        if ((stat.mode & 0o777) !== mode) {
          throw nonPrivateDirectoryRefusal(target, stat.mode, mode);
        }
        continue;
      }
      chmodSync(target, mode);
      const checked = lstatSync(target);
      if (!checked.isDirectory() || (checked.mode & 0o777) !== mode) throw unsafePath(target, 'directory mode could not be verified');
    }
  }
  return target;
}

/**
 * Read one confined state file. Returns null for a missing root/file; throws a
 * refusal for symlinks, non-regular leaves, foreign-owned entries or oversize
 * files. The leaf is opened O_NOFOLLOW where available and fstat-checked.
 */
export function readStateFile(stateRoot, segments, { maxBytes = DEFAULT_MAX_BYTES } = {}) {
  if (!Number.isInteger(maxBytes) || maxBytes < 0) throw new TypeError('pact-dsh: maxBytes must be a non-negative integer');
  const { dirs, leaf } = prepareSegments(segments, { leaf: true });
  const canonicalRoot = resolveStateRoot(stateRoot);
  const directory = walkDirectories(canonicalRoot, dirs);
  if (directory === null) return null;
  const file = path.join(directory, leaf);
  let entry;
  try {
    entry = lstatSync(file);
  } catch (error) {
    if (error && error.code === 'ENOENT') return null;
    throw mapFsError(error, file, 'file');
  }
  if (entry.isSymbolicLink()) throw symlinkRefusal(file, 'file');
  if (!entry.isFile()) throw unsafePath(file, 'state leaf is not a regular file');
  if (!sameUid(entry)) throw unsafePath(file, 'state leaf is not owned by this user');
  const noFollow = typeof fsConstants.O_NOFOLLOW === 'number' ? fsConstants.O_NOFOLLOW : 0;
  const nonBlock = typeof fsConstants.O_NONBLOCK === 'number' ? fsConstants.O_NONBLOCK : 0;
  if (noFollow === 0) {
    // TOCTOU caveat: platforms lacking O_NOFOLLOW rely on lstat+realpath only.
  }
  let fd;
  try {
    fd = openSync(file, fsConstants.O_RDONLY | noFollow | nonBlock);
  } catch (error) {
    if (error && error.code === 'ENOENT') return null;
    if (error && error.code === 'ELOOP') throw symlinkRefusal(file, 'file');
    throw mapFsError(error, file, 'file');
  }
  try {
    const stat = fstatSync(fd);
    if (!stat.isFile()) throw unsafePath(file, 'state leaf is not a regular file');
    if (!sameUid(stat)) throw unsafePath(file, 'state leaf is not owned by this user');
    if (stat.size > maxBytes) {
      throw new StatePathError(STATE_PATH_TOO_LARGE, 'pact-dsh: state file exceeds size cap (' + stat.size + ' > ' + maxBytes + '): ' + file, { path: file });
    }
    const chunks = [];
    let total = 0;
    const buffer = Buffer.allocUnsafe(Math.min(64 * 1024, maxBytes + 1));
    while (true) {
      const count = readSync(fd, buffer, 0, buffer.length, null);
      if (count <= 0) break;
      total += count;
      if (total > maxBytes) {
        throw new StatePathError(STATE_PATH_TOO_LARGE, 'pact-dsh: state file exceeds size cap (' + maxBytes + ' bytes): ' + file, { path: file });
      }
      chunks.push(Buffer.from(buffer.subarray(0, count)));
    }
    return Buffer.concat(chunks, total);
  } finally {
    try { closeSync(fd); } catch { /* descriptor already closed */ }
  }
}

export function readStateText(stateRoot, segments, options = {}) {
  const buffer = readStateFile(stateRoot, segments, options);
  return buffer === null ? null : buffer.toString('utf8');
}

/** Strict no-follow existence check for a confined leaf (throws on refusal). */
export function stateEntryExists(stateRoot, segments) {
  const { dirs, leaf } = prepareSegments(segments, { leaf: true });
  const canonicalRoot = resolveStateRoot(stateRoot);
  const directory = walkDirectories(canonicalRoot, dirs);
  if (directory === null) return false;
  const file = path.join(directory, leaf);
  let entry;
  try { entry = lstatSync(file); } catch (error) { if (error && error.code === 'ENOENT') return false; throw mapFsError(error, file, 'file'); }
  if (entry.isSymbolicLink()) throw symlinkRefusal(file, 'file');
  if (!entry.isFile()) throw unsafePath(file, 'state leaf is not a regular file');
  if (!sameUid(entry)) throw unsafePath(file, 'state leaf is not owned by this user');
  return true;
}

/** Confined readdir; returns null for a missing directory. */
export function readStateDirectory(stateRoot, segments) {
  const { dirs } = prepareSegments(segments, { leaf: false });
  const canonicalRoot = resolveStateRoot(stateRoot);
  const directory = walkDirectories(canonicalRoot, dirs);
  if (directory === null) return null;
  try {
    return readdirSync(directory);
  } catch (error) {
    if (error && error.code === 'ENOENT') return null;
    throw mapFsError(error, directory, 'directory');
  }
}

let temporaryCounter = 0;

// A normal temp appends its suffix to the full final leaf. When that would
// exceed one filesystem component, use a short hidden same-directory name
// instead. The leading dot keeps it disjoint from every valid leaf (which
// starts alphanumeric, '_' or '-'), and its fixed tag plus pid, counter and
// 128 bits of cryptographic randomness keep it well below NAME_MAX while
// remaining unpredictable. Only the temporary filename is shortened; the
// target leaf and the returned path never change.
const NORMAL_TEMP_HEX_LENGTH = 8;
const COMPACT_TEMP_TAG = '.pact-dsh-atomic-';
const COMPACT_TEMP_SUFFIX = '.tmp';

/**
 * Atomically publish one file inside the confined state tree: parent chain is
 * validated/created (0700), the leaf may not be a symlink and any existing
 * leaf must be a regular file owned by this uid, and payload goes to a unique
 * same-directory temp opened O_CREAT|O_EXCL|O_NOFOLLOW mode 0600,
 * fstat/fchmod/fsync'd, then renamed over the leaf. The temp is cleaned up only
 * when this call created it; a planted existing temp is never touched.
 *
 * Both existing-leaf checks are point-in-time, path-based guards (there is no
 * directory handle pin preventing a same-uid directory substitution). An
 * existing directory is refused as STATE_PATH_UNSAFE before a temp is created.
 * If a directory is substituted between the final check and rename, the
 * kernel's EISDIR failure is normalized to the same typed refusal with the
 * original error preserved as cause; other rename errors propagate unchanged.
 * `strictExisting: true` refuses a pre-existing non-0700 parent instead of
 * repairing it, matching ensurePrivateDir's strict contract for callers whose
 * directory is also an adapter-owned socket parent.
 */
export function writeStateFileAtomic(stateRoot, segments, data, { mode = FILE_MODE, temporarySuffix, strictExisting = false } = {}) {
  if (!Number.isInteger(mode) || mode < 0 || mode > 0o777) throw new TypeError('pact-dsh: invalid file mode');
  if (typeof strictExisting !== 'boolean') throw new TypeError('pact-dsh: strictExisting must be a boolean');
  const { dirs, leaf } = prepareSegments(segments, { leaf: true });
  const directory = ensurePrivateDir(stateRoot, dirs, { mode: DIR_MODE, strictExisting });
  const target = path.join(directory, leaf);
  const existing = lstatOrNull(target);
  if (existing !== null) {
    if (existing.isSymbolicLink()) throw symlinkRefusal(target, 'file');
    if (!existing.isFile()) throw unsafePath(target, 'state leaf is not a regular file');
    if (!sameUid(existing)) throw unsafePath(target, 'state leaf is not owned by this user');
  }
  temporaryCounter += 1;
  let temporary;
  let compactTemporary = false;
  if (temporarySuffix !== undefined) {
    // Explicit suffixes keep their exact legacy target+suffix contract.
    const suffix = String(temporarySuffix);
    if (suffix.includes('/') || suffix.includes('\\') || suffix.includes('\0')) throw new TypeError('pact-dsh: invalid temporary suffix');
    temporary = target + suffix;
  } else {
    const normalPrefix = '.tmp-' + process.pid + '-' + temporaryCounter + '-';
    if (leaf.length + normalPrefix.length + NORMAL_TEMP_HEX_LENGTH <= MAX_COMPONENT_LENGTH) {
      temporary = target + normalPrefix + crypto.randomBytes(4).toString('hex');
    } else {
      compactTemporary = true;
      const compactName = COMPACT_TEMP_TAG + process.pid + '-' + temporaryCounter + '-'
        + crypto.randomBytes(16).toString('hex') + COMPACT_TEMP_SUFFIX;
      temporary = path.join(directory, compactName);
    }
  }
  const payload = Buffer.isBuffer(data) ? data : Buffer.from(String(data ?? ''), 'utf8');
  const noFollow = typeof fsConstants.O_NOFOLLOW === 'number' ? fsConstants.O_NOFOLLOW : 0;
  const flags = fsConstants.O_WRONLY | fsConstants.O_CREAT | fsConstants.O_EXCL | noFollow;
  let fd;
  let created = false;
  try {
    try {
      fd = openSync(temporary, flags, mode);
    } catch (error) {
      if (error && error.code === 'EEXIST') {
        // An automatically named compact temp is fail-closed on collision:
        // never replace or delete an entry we did not create. Explicit and
        // normal legacy names retain their original EEXIST surfacing.
        if (compactTemporary) {
          throw new StatePathError(STATE_PATH_UNSAFE, 'pact-dsh: refusing an existing temporary file: ' + temporary, {
            path: temporary,
            cause: error,
          });
        }
        throw error;
      }
      if (error && error.code === 'ELOOP') throw symlinkRefusal(temporary, 'temporary file');
      throw mapFsError(error, temporary, 'file');
    }
    created = true;
    const stat = fstatSync(fd);
    if (!stat.isFile()) throw unsafePath(temporary, 'temporary path is not a regular file');
    if (!sameUid(stat)) throw unsafePath(temporary, 'temporary file is not owned by this user');
    fchmodSync(fd, mode);
    let offset = 0;
    while (offset < payload.length) {
      offset += writeSync(fd, payload, offset, payload.length - offset, null);
    }
    fsyncSync(fd);
    closeSync(fd);
    fd = undefined;
    const leafCheck = lstatOrNull(target);
    if (leafCheck !== null) {
      if (leafCheck.isSymbolicLink()) throw symlinkRefusal(target, 'file');
      if (!leafCheck.isFile()) throw unsafePath(target, 'state leaf is not a regular file');
      if (!sameUid(leafCheck)) throw unsafePath(target, 'state leaf is not owned by this user');
    }
    try {
      renameSync(temporary, target);
    } catch (error) {
      if (error && error.code === 'EISDIR') {
        // Both live checks above reject a directory. EISDIR from renaming our
        // regular temp therefore identifies a directory substituted at the
        // target after the final check. Preserve the native failure as cause;
        // unrelated rename failures are never promoted to a path refusal.
        throw new StatePathError(
          STATE_PATH_UNSAFE,
          'pact-dsh: state leaf is not a regular file: ' + target,
          { path: target, cause: error },
        );
      }
      throw error;
    }
    created = false;
    return target;
  } finally {
    if (fd !== undefined) {
      try { closeSync(fd); } catch { /* best effort cleanup */ }
    }
    if (created) {
      try { unlinkSync(temporary); } catch { /* only our own created temp */ }
    }
  }
}

/**
 * Remove one confined regular leaf. A symlinked leaf/component is refused
 * without following or unlinking anything; missing returns false. Used by the
 * task mirror cleanup path, so callers that must never throw catch refusals.
 */
export function removeStateFile(stateRoot, segments) {
  const { dirs, leaf } = prepareSegments(segments, { leaf: true });
  const canonicalRoot = resolveStateRoot(stateRoot);
  const directory = walkDirectories(canonicalRoot, dirs);
  if (directory === null) return false;
  const file = path.join(directory, leaf);
  let entry;
  try { entry = lstatSync(file); } catch (error) { if (error && error.code === 'ENOENT') return false; throw mapFsError(error, file, 'file'); }
  if (entry.isSymbolicLink()) throw symlinkRefusal(file, 'file');
  if (!entry.isFile()) throw unsafePath(file, 'state leaf is not a regular file');
  if (!sameUid(entry)) throw unsafePath(file, 'state leaf is not owned by this user');
  try {
    unlinkSync(file);
    return true;
  } catch (error) {
    if (error && error.code === 'ENOENT') return false;
    throw mapFsError(error, file, 'file');
  }
}
