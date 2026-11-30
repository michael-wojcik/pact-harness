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

import { chmodSync, lstatSync, mkdirSync, readFileSync, readdirSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import path from 'node:path';

const DIR_MODE = 0o700;
const FILE_MODE = 0o600;

// Both path segments this module builds are host-owned names, but they still
// reach the filesystem, so they are validated by allowlist rather than by a
// denylist: a denylist is always one character behind (`\n` slipped through).
const NAME_PATTERN = /^[A-Za-z0-9_-]+$/;

// Keys that must never be assigned through a computed property: a plain
// `target['__proto__'] = value` swaps the object's prototype instead of adding
// a key, losing the metadata and changing behaviour for every later read.
const DANGEROUS_KEYS = new Set(['__proto__', 'constructor', 'prototype']);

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

/** Read one mirrored task; absent, corrupt or unsafe reads as {} (logged once). */
export function readTaskFile(stateRoot, teamName, taskId, logger) {
  let file;
  try {
    file = taskFilePath(stateRoot, teamName, taskId);
  } catch {
    return {};
  }
  try {
    const parsed = JSON.parse(readFileSync(file, 'utf8'));
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : {};
  } catch (error) {
    if (error?.code !== 'ENOENT' && !warned.has(file)) {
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
    names = readdirSync(tasksDirectory(stateRoot, teamName));
  } catch {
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
 * Write one mirrored task atomically.
 *
 * .tmp + renameSync matches lib/team.js, and the same modes keep task text (which
 * may carry a handoff) out of group/other read. A rename is atomic across a
 * second bridge process too, though two processes can still both claim a
 * transition; the vendor's content-keyed marker is the cross-process backstop.
 */
export function writeTaskFile(stateRoot, teamName, task) {
  const file = taskFilePath(stateRoot, teamName, task?.id);
  const payload = { ...task, blocks: derivedBlocks(stateRoot, teamName, task?.id) };
  const directory = path.dirname(file);
  mkdirSync(directory, { recursive: true, mode: DIR_MODE });
  // mkdir's mode is filtered by umask and does nothing to an existing directory,
  // so tighten a pre-existing tasks/{team} directory on every write.
  chmodSync(directory, DIR_MODE);
  temporaryCounter += 1;
  const temporary = file + '.tmp-' + process.pid + '-' + temporaryCounter;
  let created = false;
  try {
    // 'wx' is O_CREAT|O_EXCL: it never follows a path that already exists
    // (including an attacker-planted symlink), and fails instead of truncating
    // whatever the path points at.
    writeFileSync(temporary, JSON.stringify(payload, null, 2) + '\n', { mode: FILE_MODE, flag: 'wx' });
    created = true;
    refuseSymlinkedTaskFile(file);
    renameSync(temporary, file);
    created = false;
  } finally {
    // A failed write or rename must not leave the temp payload behind.
    if (created) rmSync(temporary, { force: true });
  }
  return file;
}

/** Refuse to replace a task path that is itself a symlink. */
function refuseSymlinkedTaskFile(file) {
  try {
    if (lstatSync(file).isSymbolicLink()) {
      throw new Error('pact-dsh: refusing to replace a symlinked task file: ' + file);
    }
  } catch (error) {
    if (error?.code === 'ENOENT') return;
    throw error;
  }
}

/** Remove one mirrored task (a deleted board revision has no file). */
export function removeTaskFile(stateRoot, teamName, taskId) {
  try {
    rmSync(taskFilePath(stateRoot, teamName, taskId), { force: true });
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
  writeTaskFile(stateRoot, teamName, next);
  return {
    previous: prior.status,
    transitioned: prior.status !== 'completed' && next.status === 'completed',
    task: next,
  };
}
