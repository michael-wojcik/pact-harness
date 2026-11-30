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

import { mkdirSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import path from 'node:path';

const DIR_MODE = 0o700;
const FILE_MODE = 0o600;

// One warning per unreadable file, not one per event.
const warned = new Set();
let temporaryCounter = 0;

/** File-system location of one mirrored team's task directory. */
export function tasksDirectory(stateRoot, teamName) {
  return path.join(String(stateRoot ?? ''), 'tasks', String(teamName ?? ''));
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
  if (!id || id === '.' || id === '..' || id.includes('/') || id.includes('\\')) {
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
 * Write one mirrored task atomically.
 *
 * .tmp + renameSync matches lib/team.js, and the same modes keep task text (which
 * may carry a handoff) out of group/other read. A rename is atomic across a
 * second bridge process too, though two processes can still both claim a
 * transition; the vendor's content-keyed marker is the cross-process backstop.
 */
export function writeTaskFile(stateRoot, teamName, task) {
  const file = taskFilePath(stateRoot, teamName, task?.id);
  mkdirSync(path.dirname(file), { recursive: true, mode: DIR_MODE });
  temporaryCounter += 1;
  const temporary = file + '.tmp-' + process.pid + '-' + temporaryCounter;
  writeFileSync(temporary, JSON.stringify(task, null, 2) + '\n', { mode: FILE_MODE });
  renameSync(temporary, file);
  return file;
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
    if (value === null) delete merged[key];
    else merged[key] = value;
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
