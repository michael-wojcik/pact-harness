/**
 * G-50: verified completion dispatch.
 *
 * The vendored agent_handoff emitter (#917) suppresses without retry when the
 * hook's session context is not persisted: its writability gate reads an empty
 * get_journal_path(), so the fire exits before claiming the content-keyed
 * marker. The bridge's deferred dispatch covers the known first-adoption path;
 * this module closes the residual gap. After a completion dispatch that should
 * emit (the task carries a handoff), verify the lead session journal holds the
 * agent_handoff event. If it does not, retry ONCE behind a persisted-context
 * guard. It never loops: at most one retry, and the vendor content-keyed marker
 * makes the retry a no-op when the first emit actually landed.
 *
 * The journal path is the documented state contract, not an internal probe: the
 * harness sets CLAUDE_CONFIG_DIR = the state root and CLAUDE_PROJECT_DIR = the
 * event's project dir for the hook child, and the vendored session dir is
 * {config}/pact-sessions/{project-slug}/{session-id}, with the project slug the
 * resolved basename sanitized by [^A-Za-z0-9_-]+ -> _ (pact_context.py). The
 * journal and the session context share that dir.
 */
import { existsSync, readFileSync, realpathSync } from 'node:fs';
import path from 'node:path';

const UNSAFE_COMPONENT = /[^A-Za-z0-9_-]+/g;

/** The slug/id sanitization the vendored session-dir rule applies. */
export function safeComponent(value) {
  return String(value ?? '').replace(UNSAFE_COMPONENT, '_');
}

/** The resolved basename of the project dir, as the vendored project_slug. */
export function projectSlug(projectDir) {
  const raw = String(projectDir ?? '') || process.cwd();
  let resolved = raw;
  try {
    resolved = realpathSync(raw);
  } catch {
    // An unreadable project dir keeps its literal basename.
  }
  return safeComponent(path.basename(resolved));
}

/** The lead session dir, or null when an input is missing (never guess a path). */
export function sessionDirFor({ stateRoot, projectDir, sessionId } = {}) {
  const root = String(stateRoot ?? '');
  const id = safeComponent(sessionId);
  const slug = projectSlug(projectDir);
  if (!root || !slug || !id) return null;
  return path.join(root, 'pact-sessions', slug, id);
}

/** The persisted-session-context guard: the emitter's own writability precondition. */
export function contextPersisted({ stateRoot, projectDir, sessionId } = {}) {
  const dir = sessionDirFor({ stateRoot, projectDir, sessionId });
  return Boolean(dir && existsSync(path.join(dir, 'pact-session-context.json')));
}

/** Read agent_handoff rows from the lead session journal; [] when unavailable. */
export function readHandoffEvents({ stateRoot, projectDir, sessionId } = {}) {
  const dir = sessionDirFor({ stateRoot, projectDir, sessionId });
  if (!dir) return [];
  let text;
  try {
    text = readFileSync(path.join(dir, 'session-journal.jsonl'), 'utf8');
  } catch {
    return [];
  }
  const rows = [];
  for (const line of text.split(/\r?\n/)) {
    if (!line.trim()) continue;
    let row;
    try {
      row = JSON.parse(line);
    } catch {
      continue;
    }
    if (row && row.type === 'agent_handoff') rows.push(row);
  }
  return rows;
}

/** True when the lead session journal records the handoff for this task. */
export function verifyHandoffEmitted({ stateRoot, event, taskId } = {}) {
  const session = event?.session ?? {};
  const projectDir = session.project_dir ?? session.cwd;
  const wanted = String(taskId ?? '');
  return readHandoffEvents({ stateRoot, projectDir, sessionId: session.id }).some(
    (row) => String(row.task_id ?? '') === wanted,
  );
}

function waitFor(ms) {
  return new Promise((resolve) => setTimeout(resolve, Math.max(0, ms)));
}

/**
 * Dispatch one completion event and verify that its handoff landed.
 *
 * Returns { emitted, retried, declared, verified }. emitted is the final
 * verification state (null when the journal path cannot be derived and the
 * dispatch is therefore left unverified rather than guessed), retried says
 * whether the single retry fired, and declared is null or the stable reason
 * ('context-unpersisted' / 'retry-suppressed') the failure was surfaced under.
 *
 * dispatch, verify, wait, waitMs, stepMs and logger are injectable seams so the
 * tests can drive the real vendored emitter while controlling the context
 * ordering and the declared paths.
 */
export async function dispatchVerified({
  dispatch,
  stateRoot,
  event,
  taskId,
  logger,
  verify = verifyHandoffEmitted,
  waitMs = 1000,
  stepMs = 50,
  wait = waitFor,
} = {}) {
  if (typeof dispatch !== 'function') {
    throw new TypeError('dispatchVerified needs a dispatch function');
  }
  const session = event?.session ?? {};
  const projectDir = session.project_dir ?? session.cwd;
  const sessionId = session.id;
  const derive = () => ({ stateRoot, projectDir, sessionId });

  await dispatch(event);

  if (!sessionDirFor(derive())) {
    // No derivable session dir: verification would be a guess and a blind retry
    // is exactly the loop this fix must never introduce.
    return { emitted: null, retried: false, declared: null, verified: false };
  }

  if (verify({ stateRoot, event, taskId })) {
    return { emitted: true, retried: false, declared: null, verified: true };
  }

  // Bounded wait for the persisted-context guard only. The awaited dispatch
  // already closed the emitter's write window; this wait exists because the
  // suppression cause is an unpersisted context that may still be landing.
  const bound = Math.max(0, Number(waitMs) || 0);
  const step = Math.max(1, Number(stepMs) || 50);
  let elapsed = 0;
  let persisted = contextPersisted(derive());
  while (!persisted && elapsed < bound) {
    await wait(step);
    elapsed += step;
    persisted = contextPersisted(derive());
  }
  if (!persisted) {
    logger?.warn?.(
      'pact-dsh: agent_handoff not verified and the session context is unpersisted (task ' +
        String(taskId ?? '') +
        '); no retry (G-50 context-unpersisted)',
    );
    return { emitted: false, retried: false, declared: 'context-unpersisted', verified: true };
  }

  await dispatch(event);
  if (verify({ stateRoot, event, taskId })) {
    return { emitted: true, retried: true, declared: null, verified: true };
  }
  logger?.warn?.(
    'pact-dsh: agent_handoff still unverified after one retry (task ' +
      String(taskId ?? '') +
      '); the handoff may be missing (G-50 retry-suppressed)',
  );
  return { emitted: false, retried: true, declared: 'retry-suppressed', verified: true };
}
