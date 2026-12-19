/**
 * The Claude-shaped task mirror PACT's unmodified hooks expect.
 *
 * PACT's hooks read task state from {CLAUDE_CONFIG_DIR}/tasks/{team}/{id}.json:
 * the handoff emitter, the handoff-ordering gate, task_claim_gate, the teachback
 * back-write in task_lifecycle_gate, teammate_idle, and the wait predicates all
 * open that file. DSH keeps task state in its own board journal, which those
 * hooks cannot read, so the bridge mirrors each board revision here.
 *
 * This file is a mirror, not a second source of truth: DSH remains the owner of
 * the task fields. The bridge owns only the metadata object, which has no place
 * on the DSH board at all (the host task schema has no metadata field). That is
 * why a board-sourced rewrite preserves the existing metadata verbatim instead
 * of replacing it.
 */

import { lstatSync } from 'node:fs';
import path from 'node:path';
import {
  NAME_PATTERN,
  readStateDirectory,
  readStateText,
  removeStateFile,
  writeStateFileAtomic,
} from './state_paths.js';

const DIR_MODE = 0o700;
const FILE_MODE = 0o600;

// A mirrored task is one filename component: the canonical id plus '.json'.
// state_paths caps a leaf at 255 bytes, so the canonical id is capped at 250.
// NAME_PATTERN admits only ASCII, making its character and UTF-8 byte counts
// identical. This bound belongs to the task-ID domain itself, so every public
// boundary refuses an overlong id with the same TypeError before touching the
// filesystem instead of letting lstat/open surface ENAMETOOLONG.
const TASK_FILE_SUFFIX = '.json';
const MAX_TASK_ID_LENGTH = 250;

// Keys that must never be assigned through a computed property: a plain
// `target['__proto__'] = value` swaps the object's prototype instead of adding
// a key, losing the metadata and changing behaviour for every later read.
const DANGEROUS_KEYS = new Set(['__proto__', 'constructor', 'prototype']);

// Stable refusal codes: grep-able by the doctor and matched exactly by tests.
const SYMLINKED_COMPONENT = 'MIRROR_SYMLINKED_COMPONENT';
const METADATA_TOO_DEEP = 'MIRROR_METADATA_TOO_DEEP';

// Metadata depth cap, the companion of the tool layer's 1 MiB byte cap. PACT
// metadata is only a handful of levels deep (handoff, variety, teachback,
// intentional_wait), so 64 containers is generous; the cap exists because plain
// JSON.stringify survives depths at which the bridge's recursive canonicalJson
// (index.js:695-708) and the vendored Python readers overflow. The mirror must
// refuse such a blob before writing it, not store one no hook can read.
export const MAX_METADATA_DEPTH = 64;

/** A refusal carrying a stable code, so callers and tests can match it exactly. */
function mirrorError(code, message) {
  const error = new Error(message);
  error.code = code;
  return error;
}

// One warning per unreadable file, not one per event.
const warned = new Set();

/**
 * File-system location of one mirrored team's task directory.
 *
 * An empty state root would make every path CWD-relative, so it is an error
 * rather than a silent fallback; an invalid team name would escape the tasks
 * tree, so it is rejected the same way.
 */
export function tasksDirectory(stateRoot, teamName) {
  const root = String(stateRoot ?? '');
  if (!root.trim()) {
    throw new TypeError('pact-dsh: a non-empty state root is required for the task mirror');
  }
  const team = String(teamName ?? '');
  if (!NAME_PATTERN.test(team)) {
    throw new TypeError('pact-dsh: refusing an unsafe team name for the task mirror: ' + JSON.stringify(teamName));
  }
  return path.join(root, 'tasks', team);
}

/**
 * Trim and validate a task id exactly once at the boundary of every mirror
 * operation. Only a real string with a NAME_PATTERN stem after trimming, no
 * longer than MAX_TASK_ID_LENGTH characters, is a task id: padded valid ids
 * address the same canonical file and payload id, while non-strings,
 * empty/whitespace ids, separators, NUL, traversal and overlong ids fail
 * closed before any filesystem call. Internal helpers below receive this
 * already-normalized id and never re-interpret the raw caller value.
 */
function canonicalTaskIdOrNull(taskId) {
  if (typeof taskId !== 'string') return null;
  const id = taskId.trim();
  if (id.length > MAX_TASK_ID_LENGTH || !NAME_PATTERN.test(id)) return null;
  return id;
}

function normalizeTaskId(taskId) {
  const id = canonicalTaskIdOrNull(taskId);
  if (id === null) {
    throw new TypeError('pact-dsh: refusing an unsafe task id for the mirror: ' + JSON.stringify(taskId));
  }
  return id;
}

/**
 * Normalize the two dependency-reference arrays without touching writeScopes.
 *
 * A dependency reference names another task in this same mirrored team, so
 * it must satisfy the direct task-ID domain after trimming. Valid string refs
 * canonicalize to that id in their original order (including duplicates).
 * Invalid, non-string and overlong entries are omitted deterministically:
 * they are never string-coerced, mirrored as refs or used to derive inverse
 * `blocks` edges, and a corrupt nested value cannot cause a raw fs error.
 */
function normalizeDependencyReferences(value) {
  if (!Array.isArray(value)) return [];
  const refs = [];
  for (const entry of value) {
    const ref = canonicalTaskIdOrNull(entry);
    if (ref !== null) refs.push(ref);
  }
  return refs;
}

function taskFilePathForId(stateRoot, teamName, id) {
  return path.join(tasksDirectory(stateRoot, teamName), id + TASK_FILE_SUFFIX);
}

/**
 * File-system location of one mirrored task.
 *
 * The filename is the task id because that is exactly how the vendored reader
 * builds the path (task_utils.py:717, f"{task_id}.json"). The guard rejects an
 * id that would escape the team directory rather than silently writing outside
 * it; the host mints ids, so a well-formed call never hits it.
 */
export function taskFilePath(stateRoot, teamName, taskId) {
  const id = normalizeTaskId(taskId);
  return taskFilePathForId(stateRoot, teamName, id);
}

/**
 * Read one mirrored task through the confined state primitives.
 *
 * The operator-owned state root may be a symlink alias, but every component
 * below it (tasks, tasks/<team>, the leaf) must be a real adapter-owned entry.
 * The empty read keeps this module's contract (absent/corrupt/unsafe reads as
 * {}) and never throws into the hook callers that consume it.
 */
function readTaskById(stateRoot, teamName, id, logger) {
  let file;
  try {
    file = taskFilePathForId(stateRoot, teamName, id);
    const text = readStateText(stateRoot, ['tasks', teamName, id + TASK_FILE_SUFFIX]);
    if (text === null) return {};
    const parsed = JSON.parse(text);
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : {};
  } catch (error) {
    if (!file) return {};
    if (error?.code === SYMLINKED_COMPONENT || error?.code === 'ELOOP') {
      if (!warned.has(file)) {
        warned.add(file);
        logger?.warn?.(
          'pact-dsh: refusing to read the task mirror through a symlinked path component (MIRROR_SYMLINKED_COMPONENT): ' +
            file,
        );
      }
    } else if (!warned.has(file)) {
      warned.add(file);
      logger?.warn?.('pact-dsh: unreadable task mirror ' + file + ': ' + (error?.message ?? error));
    }
    return {};
  }
}

export function readTaskFile(stateRoot, teamName, taskId, logger) {
  let id;
  try {
    id = normalizeTaskId(taskId);
  } catch {
    // An invalid id cannot name a mirrored file; the empty read is the
    // fail-closed contract of this read path.
    return {};
  }
  return readTaskById(stateRoot, teamName, id, logger);
}

/**
 * The tasks this task blocks, derived from the rest of the mirrored team.
 *
 * DSH's board models a dependency as the blocked task's `blockedBy`; PACT's
 * vendored lifecycle gate reads the inverse `blocks` list to walk from a
 * teachback gate task (Task A) to the work task (Task B) and resolve the
 * required variety band. Nothing on the board carries `blocks`, so it is
 * derived at write time from the sibling files: a sibling whose blockedBy names
 * this task is something this task blocks. O(n) over a small team directory; a
 * missing directory is an empty list.
 */
function derivedBlocks(stateRoot, teamName, id, logger) {
  let names;
  try {
    const listed = readStateDirectory(stateRoot, ['tasks', teamName]);
    if (listed === null) return [];
    names = listed;
  } catch {
    // Refused symlinked/non-directory parents or unsafe leaves contribute no
    // dependency edges; each sibling read below is confined on its own.
    return [];
  }
  const blocks = [];
  for (const name of names) {
    if (!name.endsWith('.json')) continue;
    const siblingId = name.slice(0, -'.json'.length);
    if (siblingId.length > MAX_TASK_ID_LENGTH || !NAME_PATTERN.test(siblingId) || siblingId === id) continue;
    const sibling = readTaskById(stateRoot, teamName, siblingId, logger);
    const blockedBy = normalizeDependencyReferences(sibling.blockedBy);
    if (blockedBy.includes(id)) blocks.push(siblingId);
  }
  blocks.sort();
  return blocks;
}

/**
 * Depth of a value's container chain; primitives are 0 and a container is one
 * level plus its deepest child. Iterative on purpose: a recursive walk would
 * overflow on exactly the input it guards. A cycle cannot come from JSON input
 * but would otherwise spin forever, so the walk stops once it has proven the
 * value too deep.
 */
function metadataDepth(value) {
  let deepest = 0;
  const stack = [[value, 0]];
  while (stack.length) {
    const [current, depth] = stack.pop();
    if (!current || typeof current !== 'object') continue;
    const next = depth + 1;
    if (next > deepest) deepest = next;
    if (next > MAX_METADATA_DEPTH) return next;
    for (const child of Object.values(current)) stack.push([child, next]);
  }
  return deepest;
}

// Board-owned fields; `blocks` is derived by writeTaskFile, not copied.
const BOARD_FIELDS = Object.freeze([
  'id',
  'subject',
  'description',
  'status',
  'owner',
  'blockedBy',
  'writeScopes',
  'revision',
]);

/** A metadata object, or an empty object for anything else. */
function metadataObject(value) {
  return value && typeof value === 'object' && !Array.isArray(value) ? value : {};
}

/**
 * Compose one mirror write under the G-33 merge-on-write rule.
 *
 * Start from the re-read file so fields this module does not own survive, then
 * overlay the board revision: the board wins every board field (it is the
 * single source of truth). Metadata is bridge-owned, but a vendored hook
 * back-write may have added keys between the caller's read and this write, so
 * a key present on disk but absent from the caller's prior snapshot is a hook
 * addition and is preserved; the caller's keys win conflicts. A key the caller
 * deliberately deleted is in the prior snapshot, so it is not resurrected.
 */
function mergeOnWrite(current, task, options) {
  const base = metadataObject(current);
  const board = metadataObject(task);
  for (const field of BOARD_FIELDS) {
    if (Object.prototype.hasOwnProperty.call(board, field)) base[field] = board[field];
  }
  base.id = String(board.id ?? base.id ?? '');
  if (Object.prototype.hasOwnProperty.call(board, 'metadata')) {
    const hookAdded = {};
    // Only a caller-supplied snapshot can tell a vendor back-write from a
    // stale bridge key. With no snapshot the caller's metadata is authoritative
    // -- so a handoff-less board write clears a stale handoff instead of
    // resurrecting it. The production callers always pass the snapshot.
    if (options && Object.prototype.hasOwnProperty.call(options, 'priorMetadata')) {
      const prior = metadataObject(options.priorMetadata);
      const onDisk = metadataObject(base.metadata);
      for (const [key, value] of Object.entries(onDisk)) {
        if (!Object.prototype.hasOwnProperty.call(prior, key)) {
          // Preserve a vendored hook addition even when its key is
          // '__proto__': assignment would hit the prototype setter and
          // silently drop the data. Define an own enumerable data property
          // instead; object spread below then carries it into base.metadata
          // without changing either object's prototype.
          if (DANGEROUS_KEYS.has(key)) {
            Object.defineProperty(hookAdded, key, {
              value,
              enumerable: true,
              configurable: true,
              writable: true,
            });
          } else {
            hookAdded[key] = value;
          }
        }
      }
    }
    base.metadata = { ...hookAdded, ...metadataObject(board.metadata) };
  }
  return base;
}

/**
 * Write one mirrored task atomically.
 *
 * .tmp + renameSync matches lib/team.js, and the same modes keep task text (which
 * may carry a handoff) out of group/other read. A rename is atomic across a
 * second bridge process too, though two processes can still both claim a
 * transition; the vendor's content-keyed marker is the cross-process backstop.
 *
 * Both refusals below run before the first filesystem call: a refused write
 * must create no directory, retighten no victim directory, and leave an
 * existing mirror byte-identical.
 */
function writeTaskById(stateRoot, teamName, id, task, options) {
  const file = taskFilePathForId(stateRoot, teamName, id);
  // Refuse a symlinked leaf before any read/mutation; the confined atomic
  // writer repeats the no-follow validation below this check too.
  refuseSymlinkedTaskFile(file);
  // G-33 board-SSOT merge-on-write (ruling A): re-read immediately before
  // composing, so a vendored hook back-write that landed after the caller's
  // read is merged rather than overwritten. The board revision wins every
  // board field; hook-added metadata keys survive; blocks is derived from the
  // mirrored team graph.
  const current = readTaskById(stateRoot, teamName, id);
  const payload = mergeOnWrite(current, task, options);
  // The mirrored record carries the same canonical id as its filename even
  // when the caller handed us a padded valid id.
  payload.id = id;
  // Direct writes bypass canonicalTask, and a merge may carry a legacy value
  // from disk. Normalize blockedBy here too so padded refs are written in
  // canonical form and invalid/non-string/overlong entries are never mirrored.
  payload.blockedBy = normalizeDependencyReferences(payload.blockedBy);
  payload.blocks = derivedBlocks(stateRoot, teamName, id);
  const depth = metadataDepth(payload.metadata);
  if (depth > MAX_METADATA_DEPTH) {
    throw mirrorError(
      METADATA_TOO_DEEP,
      'pact-dsh: refusing task metadata deeper than ' +
        MAX_METADATA_DEPTH +
        ' containers (depth ' +
        depth +
        '): ' +
        file,
    );
  }
  // The confined writer validates/creates tasks and tasks/<team> as real 0700
  // owned directories (repairing a pre-existing group-readable mode), writes a
  // unique same-directory O_EXCL|O_NOFOLLOW 0600 temp, fsyncs, rechecks the leaf
  // and atomically renames. A refused write creates/tightens nothing unsafe.
  // Its default name is cryptographically random, so no caller-supplied or
  // predictable temporary suffix can be pre-planted by another process.
  writeStateFileAtomic(stateRoot, ['tasks', teamName, id + TASK_FILE_SUFFIX], JSON.stringify(payload, null, 2) + '\n', {
    mode: FILE_MODE,
  });
  return file;
}

export function writeTaskFile(stateRoot, teamName, task, options = {}) {
  const id = normalizeTaskId(task?.id);
  return writeTaskById(stateRoot, teamName, id, task, options);
}

/** Refuse to replace a task path that is itself a symlink. */
function refuseSymlinkedTaskFile(file) {
  try {
    if (lstatSync(file).isSymbolicLink()) {
      throw mirrorError(
        SYMLINKED_COMPONENT,
        'pact-dsh: refusing to replace a symlinked task file: ' + file,
      );
    }
  } catch (error) {
    if (error?.code === 'ENOENT') return;
    throw error;
  }
}

/** Remove one mirrored task (a deleted board revision has no file). */
function removeTaskById(stateRoot, teamName, id) {
  try {
    // The confined remover refuses symlinked components/leaf without following
    // or unlinking the victim; cleanup is a quiet no-op on any refusal. The
    // board is the source of truth, so a stale mirror waits for a later repair.
    removeStateFile(stateRoot, ['tasks', teamName, id + TASK_FILE_SUFFIX]);
  } catch {
    // An unsafe id never produced a file, so there is nothing to remove.
  }
}

export function removeTaskFile(stateRoot, teamName, taskId) {
  let id;
  try {
    id = normalizeTaskId(taskId);
  } catch {
    // An invalid id never produced a file, so there is nothing to remove.
    return;
  }
  removeTaskById(stateRoot, teamName, id);
}

/**
 * The owner name of a task, whichever shape the caller has.
 *
 * A tool result and the mirror carry `owner`; a TeamTaskSnapshot and a
 * TeamTaskView carry `ownerName`; a bare agent carries `name`. All three mean
 * the same fact to the vendored readers, which only understand `owner`.
 */
export function ownerNameOf(source) {
  return String(source?.owner ?? source?.ownerName ?? source?.name ?? '');
}

/**
 * The canonical mirrored task shape.
 *
 * Matches the shape every vendored reader understands (p1-memory-research
 * §3.2): the id as filename, the board fields, and the bridge-owned metadata
 * object preserved verbatim. `revision` and `writeScopes` ride along for
 * diagnostics and forward compatibility; no reader depends on them.
 */
export function canonicalTask(source, metadata) {
  const meta = metadata && typeof metadata === 'object' && !Array.isArray(metadata) ? metadata : {};
  const list = (value) => (Array.isArray(value) ? value.map(String) : []);
  return {
    id: normalizeTaskId(source?.id ?? ''),
    subject: String(source?.subject ?? ''),
    description: String(source?.description ?? ''),
    status: String(source?.status ?? 'pending'),
    owner: ownerNameOf(source),
    blockedBy: normalizeDependencyReferences(source?.blockedBy),
    blocks: normalizeDependencyReferences(source?.blocks),
    writeScopes: list(source?.writeScopes),
    revision: Number.isFinite(source?.revision) ? source.revision : 0,
    metadata: { ...meta },
  };
}

/**
 * Merge a metadata patch into the current object.
 *
 * Top-level merge with null-deletes, so a caller can add one key (handoff,
 * variety) without restating the rest, and can retire one key deliberately.
 * `replace` swaps the whole object for callers that really do mean replace.
 */
export function mergeMetadata(current, patch, { replace = false } = {}) {
  if (replace) {
    return patch && typeof patch === 'object' && !Array.isArray(patch) ? { ...patch } : {};
  }
  const merged = current && typeof current === 'object' && !Array.isArray(current) ? { ...current } : {};
  if (!patch || typeof patch !== 'object' || Array.isArray(patch)) return merged;
  for (const [key, value] of Object.entries(patch)) {
    if (value === null) {
      delete merged[key];
      continue;
    }
    if (DANGEROUS_KEYS.has(key)) {
      // Define an own data property: an assignment would hit the __proto__
      // setter (losing the key and swapping the prototype), and skipping would
      // silently drop caller data. JSON.stringify still serialises it.
      Object.defineProperty(merged, key, {
        value,
        enumerable: true,
        configurable: true,
        writable: true,
      });
      continue;
    }
    merged[key] = value;
  }
  return merged;
}

/**
 * Mirror one board revision and report whether it entered `completed`.
 *
 * The mirrored file is the transition ledger: read the prior status, write the
 * canonical next revision, and only the caller that observes
 * `prior !== 'completed' && status === 'completed'` dispatches task.completed.
 * Both the session/event listener and the tools/post-execute hook call this, so
 * exactly one of them wins in-process by construction. A write failure throws
 * and the caller skips its dispatch: never dispatch without the file.
 */
export function claimCompletion(stateRoot, teamName, task, logger) {
  if (!task || task.id === undefined || task.id === null) {
    return { previous: undefined, transitioned: false, task: undefined };
  }
  const id = normalizeTaskId(task.id);
  const prior = readTaskById(stateRoot, teamName, id, logger);
  if (task.status === 'deleted') {
    removeTaskById(stateRoot, teamName, id);
    return { previous: prior.status, transitioned: false, task: undefined };
  }
  const next = canonicalTask({ ...task, id }, prior.metadata ?? {});
  writeTaskById(stateRoot, teamName, id, next, { priorMetadata: prior.metadata });
  return {
    previous: prior.status,
    transitioned: prior.status !== 'completed' && next.status === 'completed',
    task: next,
  };
}
