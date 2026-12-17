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
let temporaryCounter = 0;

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
 * File-system location of one mirrored task.
 *
 * The filename is the task id because that is exactly how the vendored reader
 * builds the path (task_utils.py:717, f"{task_id}.json"). The guard rejects an
 * id that would escape the team directory rather than silently writing outside
 * it; the host mints ids, so a well-formed call never hits it.
 */
export function taskFilePath(stateRoot, teamName, taskId) {
  const id = String(taskId ?? '').trim();
  if (!NAME_PATTERN.test(id)) {
    throw new TypeError('pact-dsh: refusing an unsafe task id for the mirror: ' + JSON.stringify(taskId));
  }
  return path.join(tasksDirectory(stateRoot, teamName), id + '.json');
}

/**
 * Read one mirrored task through the confined state primitives.
 *
 * The operator-owned state root may be a symlink alias, but every component
 * below it (tasks, tasks/<team>, the leaf) must be a real adapter-owned entry.
 * The empty read keeps this module's contract (absent/corrupt/unsafe reads as
 * {}) and never throws into the hook callers that consume it.
 */
export function readTaskFile(stateRoot, teamName, taskId, logger) {
  let file;
  try {
    file = taskFilePath(stateRoot, teamName, taskId);
    const text = readStateText(stateRoot, ['tasks', teamName, taskId + '.json']);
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
function derivedBlocks(stateRoot, teamName, taskId, logger) {
  const id = String(taskId ?? '');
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
    if (!NAME_PATTERN.test(siblingId) || siblingId === id) continue;
    const sibling = readTaskFile(stateRoot, teamName, siblingId, logger);
    const blockedBy = Array.isArray(sibling.blockedBy) ? sibling.blockedBy.map(String) : [];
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
        if (!Object.prototype.hasOwnProperty.call(prior, key)) hookAdded[key] = value;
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
export function writeTaskFile(stateRoot, teamName, task, options = {}) {
  const file = taskFilePath(stateRoot, teamName, task?.id);
  // Refuse a symlinked leaf before any read/mutation; the confined atomic
  // writer repeats the no-follow validation below this check too.
  refuseSymlinkedTaskFile(file);
  // G-33 board-SSOT merge-on-write (ruling A): re-read immediately before
  // composing, so a vendored hook back-write that landed after the caller's
  // read is merged rather than overwritten. The board revision wins every
  // board field; hook-added metadata keys survive; blocks is derived from the
  // mirrored team graph.
  const current = readTaskFile(stateRoot, teamName, task?.id);
  const payload = mergeOnWrite(current, task, options);
  payload.blocks = derivedBlocks(stateRoot, teamName, task?.id);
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
  temporaryCounter += 1;
  // The confined writer validates/creates tasks and tasks/<team> as real 0700
  // owned directories (repairing a pre-existing group-readable mode), writes a
  // unique same-directory O_EXCL|O_NOFOLLOW 0600 temp, fsyncs, rechecks the leaf
  // and atomically renames. A refused write creates/tightens nothing unsafe.
  writeStateFileAtomic(stateRoot, ['tasks', teamName, task?.id + '.json'], JSON.stringify(payload, null, 2) + '\n', {
    mode: FILE_MODE,
    temporarySuffix: '.tmp-' + process.pid + '-' + temporaryCounter,
  });
  return file;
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
export function removeTaskFile(stateRoot, teamName, taskId) {
  try {
    const id = String(taskId ?? '').trim();
    if (!NAME_PATTERN.test(id)) return;
    // The confined remover refuses symlinked components/leaf without following
    // or unlinking the victim; cleanup is a quiet no-op on any refusal. The
    // board is the source of truth, so a stale mirror waits for a later repair.
    removeStateFile(stateRoot, ['tasks', teamName, id + '.json']);
  } catch {
    // An unsafe id never produced a file, so there is nothing to remove.
  }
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
    id: String(source?.id ?? ''),
    subject: String(source?.subject ?? ''),
    description: String(source?.description ?? ''),
    status: String(source?.status ?? 'pending'),
    owner: ownerNameOf(source),
    blockedBy: list(source?.blockedBy),
    blocks: list(source?.blocks),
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
  const id = task?.id;
  if (!id) return { previous: undefined, transitioned: false, task: undefined };
  const prior = readTaskFile(stateRoot, teamName, id, logger);
  if (task.status === 'deleted') {
    removeTaskFile(stateRoot, teamName, id);
    return { previous: prior.status, transitioned: false, task: undefined };
  }
  const next = canonicalTask(task, prior.metadata ?? {});
  writeTaskFile(stateRoot, teamName, next, { priorMetadata: prior.metadata });
  return {
    previous: prior.status,
    transitioned: prior.status !== 'completed' && next.status === 'completed',
    task: next,
  };
}
