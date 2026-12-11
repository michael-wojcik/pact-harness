/**
 * G-51 / G-69: synthesize the missing lifecycle anchor at adoption.
 *
 * Two directions, one point: G-51 repairs a disposed session whose journal ends
 * with an OPEN interval (its at-most-once session_end was lost); G-69 repairs an
 * adopted lead session whose journal still ends in a close. The start direction
 * is triggered by a lost or skipped SessionStart write on the adoption, not by
 * the lead-frame gate itself: #877 is what makes the vendor write the normal
 * lead path, and this repair runs on that same lead frame. The end direction
 * scans the project's recent sibling sessions; the start direction targets the
 * CURRENT adopted session's journal only.
 *
 * Headless DSH delivers SessionEnd at most once (two lifecycle-lane runs saw
 * 0/4 and 1/4 session-journal deliveries), so a disposed session can be left
 * without its session_end event. Adoption (the bridge's lead activation) is the
 * reliable point to notice that and repair the witness. The end direction
 * scans the project's recent session dirs, skips live, already-closed and
 * unreadable ones with a stable report, and writes ONE synthesized session_end
 * per OPEN interval through the vendored journal CLI, marked source=reconciled /
 * synthesized=true and a stable reason. Each repaired open interval is marked by
 * its own O_EXCL file, .session_end_reconciled.<session_start count>, created in
 * ONE exclusive write: a LATER interval uses a different name (so a stale
 * marker cannot suppress it), and concurrent adopters of the SAME interval race
 * on one name with exactly one winner -- there is no read/unlink/rewrite window
 * (G-69/NEW-1). A failed write removes only that interval's marker. Count-less
 * markers from earlier releases are not covering for an open interval
 * (G-69/NEW-2 migration). A crash between the per-interval marker claim and the
 * end write leaves that interval marked and unrepairable until a later adoption
 * appends a new session_start (a new interval count); until then the session
 * keeps reading LIVE to realign and resume-census consumers -- the same
 * fail-safe direction as the synthesized start, declared rather than hidden.
 *
 * The journal path is the documented state contract (the same rule G-50 reads):
 * {stateRoot}/pact-sessions/{resolved project slug}/{session id}/, with the
 * session context (session_id, project_dir, started_at, process_key) beside the
 * journal. Liveness comes from the context's process_key pid: a dead pid is the
 * proof of disposal, and pid reuse can only make a dead session look live, which
 * skips -- the safe direction. A session is never synthesized for when its
 * journal is missing or unparsable: that is reported, not guessed.
 */
import {
  existsSync,
  readFileSync,
  readdirSync,
  realpathSync,
  unlinkSync,
  writeFileSync,
} from 'node:fs';
import { spawnSync } from 'node:child_process';
import path from 'node:path';

const UNSAFE_COMPONENT = /[^A-Za-z0-9_-]+/g;
const DAY_MS = 24 * 60 * 60 * 1000;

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

/** The project's session-dir root, or null when an input is missing. */
export function sessionsRootFor({ stateRoot, projectDir } = {}) {
  const root = String(stateRoot ?? '');
  const slug = projectSlug(projectDir);
  if (!root || !slug) return null;
  return path.join(root, 'pact-sessions', slug);
}

function readContext(sessionDir) {
  try {
    const parsed = JSON.parse(
      readFileSync(path.join(sessionDir, 'pact-session-context.json'), 'utf8'),
    );
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

/** The pid from the context's '<pid>:<process start>' key, or null. */
export function processKeyPid(processKey) {
  const match = String(processKey ?? '').match(/^(\d+):/);
  if (!match) return null;
  const pid = Number(match[1]);
  return Number.isSafeInteger(pid) && pid > 0 ? pid : null;
}

/** True alive, false dead, null when the probe cannot tell (never guess). */
export function pidAlive(pid) {
  try {
    process.kill(pid, 0);
    return true;
  } catch (error) {
    if (error && error.code === 'ESRCH') return false;
    if (error && error.code === 'EPERM') return true;
    return null;
  }
}

/**
 * Read a session journal for the reconciliation decision.
 *
 * Missing and unparsable journals are both unreadable: a missing file is not
 * evidence that the session ended without a session_end, so it is reported and
 * skipped rather than synthesized.
 */
export function journalState(sessionDir) {
  const file = path.join(sessionDir, 'session-journal.jsonl');
  let text;
  try {
    text = readFileSync(file, 'utf8');
  } catch (error) {
    return {
      readable: false,
      reason: error && error.code === 'ENOENT' ? 'journal-missing' : 'journal-unreadable',
    };
  }
  const rows = [];
  for (const line of text.split(/\r?\n/)) {
    if (!line.trim()) continue;
    try {
      rows.push(JSON.parse(line));
    } catch {
      return { readable: false, reason: 'journal-unreadable' };
    }
  }
  let lastLifecycle = null;
  let startCount = 0;
  for (const row of rows) {
    if (row && (row.type === 'session_start' || row.type === 'session_end')) {
      lastLifecycle = row.type;
      if (row.type === 'session_start') startCount += 1;
    }
  }
  return {
    readable: true,
    ended: rows.some((row) => row && row.type === 'session_end'),
    lastLifecycle,
    startCount,
  };
}

/** The synthesized event payload (stable fields; the schema ignores extras). */
export const SYNTHESIZED_SESSION_END = Object.freeze({
  source: 'reconciled',
  synthesized: true,
  reason: 'disposed-without-session_end',
});

/**
 * The legacy (pre-interval) marker name.
 *
 * Count-less markers from earlier releases are NOT consulted for an open
 * interval: after an upgrade they must not keep a lost end unrepairable
 * (G-69/NEW-2 migration).
 */
export const LEGACY_RECONCILE_MARKER = '.session_end_reconciled';

/** The per-interval marker prefix; the full name ends with the start count. */
export const RECONCILE_MARKER_PREFIX = '.session_end_reconciled.';

/** The idempotence marker for ONE open interval, named by its start count. */
export function reconcileMarkerPath(sessionDir, startCount) {
  return path.join(sessionDir, RECONCILE_MARKER_PREFIX + String(startCount));
}

/**
 * Claim the per-interval marker in ONE exclusive write.
 *
 * The name carries the session_start count, so a later interval has a different
 * marker and a stale one cannot suppress it; concurrent adoptions of the SAME
 * interval race on one name and exactly one wins. There is no read, unlink or
 * rewrite step, so there is no window for two adopters to both claim
 * (G-69/NEW-1). Legacy count-less markers are deliberately not read (NEW-2).
 *
 * Returns "claimed" when this adoption owns the repair, "covered" when another
 * adopter already claimed this interval, and "failed" on any other error.
 */
function claimIntervalMarker(sessionDir, startCount, payload) {
  try {
    writeFileSync(reconcileMarkerPath(sessionDir, startCount), payload, { flag: 'wx' });
    return 'claimed';
  } catch (error) {
    if (error && error.code === 'EEXIST') return 'covered';
    return 'failed';
  }
}

/** The synthesized start payload (stable fields; the schema ignores extras). */
export const SYNTHESIZED_SESSION_START = Object.freeze({
  source: 'adopted',
  synthesized: true,
  reason: 'adopted-after-close',
});

/** Write one synthesized lifecycle event through the vendored journal CLI. */
function writeSynthesizedEvent({ python, pluginRoot, sessionDir, type, data }) {
  const interpreter = String(python ?? '');
  const root = String(pluginRoot ?? '');
  if (!interpreter || !root) return false;
  const script = path.join(root, 'hooks', 'shared', 'session_journal.py');
  if (!existsSync(script)) return false;
  const result = spawnSync(
    interpreter,
    [
      script,
      'write',
      '--type',
      type,
      '--session-dir',
      sessionDir,
      '--data',
      JSON.stringify(data),
    ],
    { encoding: 'utf8', timeout: 30000 },
  );
  return result.status === 0;
}

/** Write one synthesized session_end through the vendored journal CLI. */
export function writeSynthesizedEnd({ python, pluginRoot, sessionDir, data }) {
  return writeSynthesizedEvent({ python, pluginRoot, sessionDir, type: 'session_end', data });
}

/** Write one synthesized session_start through the vendored journal CLI. */
export function writeSynthesizedStart({ python, pluginRoot, sessionDir, data }) {
  return writeSynthesizedEvent({ python, pluginRoot, sessionDir, type: 'session_start', data });
}

/**
 * Reconcile recent disposed sessions at adoption.
 *
 * Returns the counts it also reports: { reconciled, eligible, live, ended,
 * outsideWindow, unreadable, alreadyReconciled, failed }. Only sessions started
 * within windowDays are considered (the lead's ruling: recover a recent
 * headless disposal, do not mass-backfill ancient session dirs).
 */
export function reconcileSessions({
  stateRoot,
  projectDir,
  currentSessionId,
  python,
  pluginRoot,
  logger,
  windowDays = 7,
  now = Date.now(),
  write = writeSynthesizedEnd,
} = {}) {
  const summary = {
    reconciled: 0,
    eligible: 0,
    live: 0,
    ended: 0,
    outsideWindow: 0,
    unreadable: 0,
    alreadyReconciled: 0,
    failed: 0,
  };
  const root = sessionsRootFor({ stateRoot, projectDir });
  if (!root || !existsSync(root)) return report(summary, logger, windowDays);

  const cutoff = Number(now) - Math.max(0, Number(windowDays) || 0) * DAY_MS;
  let entries;
  try {
    entries = readdirSync(root, { withFileTypes: true });
  } catch (error) {
    logger?.warn?.(
      'pact-dsh: session_end reconciliation could not read the session root: ' +
        (error?.message ?? error),
    );
    return report(summary, logger, windowDays);
  }

  for (const entry of entries) {
    if (!entry.isDirectory() || entry.name === currentSessionId) continue;
    const sessionDir = path.join(root, entry.name);
    const context = readContext(sessionDir);
    if (!context) {
      summary.unreadable += 1;
      logger?.warn?.(
        'pact-dsh: session_end reconciliation skipped an unreadable session context: ' + entry.name,
      );
      continue;
    }
    const startedAt = Date.parse(String(context.started_at ?? ''));
    if (!Number.isFinite(startedAt)) {
      summary.unreadable += 1;
      logger?.warn?.(
        'pact-dsh: session_end reconciliation skipped a session without a readable started_at: ' +
          entry.name,
      );
      continue;
    }
    if (startedAt < cutoff) {
      summary.outsideWindow += 1;
      continue;
    }
    summary.eligible += 1;

    const pid = processKeyPid(context.process_key);
    if (pid === null) {
      summary.unreadable += 1;
      logger?.warn?.(
        'pact-dsh: session_end reconciliation skipped a session with an unreadable process_key: ' +
          entry.name,
      );
      continue;
    }
    const alive = pidAlive(pid);
    if (alive === null) {
      summary.unreadable += 1;
      logger?.warn?.(
        'pact-dsh: session_end reconciliation could not probe liveness for: ' + entry.name,
      );
      continue;
    }
    if (alive) {
      summary.live += 1;
      continue;
    }

    const journal = journalState(sessionDir);
    if (!journal.readable) {
      summary.unreadable += 1;
      logger?.warn?.(
        'pact-dsh: session_end reconciliation skipped ' +
          entry.name +
          ' (' +
          journal.reason +
          ')',
      );
      continue;
    }
    // G-69/B1: G-51 repairs an OPEN interval, keyed on the journal's LAST
    // lifecycle event being a session_start -- not on "no session_end anywhere".
    // A synthesized start after a real close (G-69) leaves exactly that state;
    // the old predicate read it as already ended, so the adopted session's lost
    // end could never be repaired and the session would read LIVE forever.
    if (journal.lastLifecycle !== 'session_start') {
      summary.ended += 1;
      continue;
    }

    const markerPayload = JSON.stringify({
      reason: SYNTHESIZED_SESSION_END.reason,
      at: new Date().toISOString(),
      starts: journal.startCount,
    });
    const claim = claimIntervalMarker(sessionDir, journal.startCount, markerPayload);
    if (claim === 'covered') {
      summary.alreadyReconciled += 1;
      continue;
    }
    if (claim === 'failed') {
      summary.failed += 1;
      logger?.warn?.(
        'pact-dsh: session_end reconciliation could not claim the marker for ' + entry.name,
      );
      continue;
    }
    const marker = reconcileMarkerPath(sessionDir, journal.startCount);

    const data = {
      session_id: String(context.session_id ?? entry.name),
      ...SYNTHESIZED_SESSION_END,
    };
    if (!write({ python, pluginRoot, sessionDir, data })) {
      try {
        unlinkSync(marker);
      } catch {
        // Best effort: a marker left behind only suppresses a later retry.
      }
      summary.failed += 1;
      logger?.warn?.(
        'pact-dsh: session_end reconciliation could not write ' +
          entry.name +
          '; the marker was rolled back',
      );
      continue;
    }
    summary.reconciled += 1;
  }

  return report(summary, logger, windowDays);
}

/**
 * G-69: synthesize a missing session_start at adoption.
 *
 * The vendor writes session_start on the normal lead path (#877); an adoption
 * can still lose or skip that write, so an adopted lead session can resume with
 * its journal's last lifecycle event still a close. Adoption is the
 * reliable point to complete the anchor stream: when the CURRENT adopted
 * session's journal ends in a session_end, write ONE synthesized session_start
 * through the vendored journal CLI, marked source=adopted / synthesized=true.
 * The write is its own idempotence witness -- the next adoption sees the start
 * and does nothing -- so no marker file is needed here; a failed write is
 * retried on the next adoption instead of being poisoned. Scoped to the adopted
 * session only: G-51's sibling scan intentionally skips this same
 * currentSessionId, and a child/teammate journal (which the vendor gives no
 * lead-gated start) is never the target.
 */
export function reconcileAdoptedStart({
  stateRoot,
  projectDir,
  currentSessionId,
  python,
  pluginRoot,
  logger,
  write = writeSynthesizedStart,
} = {}) {
  const summary = {
    synthesized: 0,
    alreadyStarted: 0,
    unanchored: 0,
    missing: 0,
    unreadable: 0,
    failed: 0,
  };
  const root = sessionsRootFor({ stateRoot, projectDir });
  const id = String(currentSessionId ?? '');
  if (!root || !id || !projectDir) {
    summary.missing += 1;
    return reportAdoptedStart(summary, logger);
  }
  const sessionDir = path.join(root, id);
  if (!existsSync(sessionDir)) {
    summary.missing += 1;
    return reportAdoptedStart(summary, logger);
  }
  const journal = journalState(sessionDir);
  if (!journal.readable) {
    if (journal.reason === 'journal-missing') {
      summary.missing += 1;
    } else {
      summary.unreadable += 1;
      logger?.warn?.(
        'pact-dsh: adoption session_start reconciliation skipped ' +
          id +
          ' (' +
          journal.reason +
          ')',
      );
    }
    return reportAdoptedStart(summary, logger);
  }
  if (!journal.lastLifecycle) {
    summary.unanchored += 1;
    return reportAdoptedStart(summary, logger);
  }
  if (journal.lastLifecycle === 'session_start') {
    summary.alreadyStarted += 1;
    return reportAdoptedStart(summary, logger);
  }
  const data = {
    session_id: id,
    project_dir: String(projectDir),
    ...SYNTHESIZED_SESSION_START,
  };
  if (!write({ python, pluginRoot, sessionDir, data })) {
    summary.failed += 1;
    logger?.warn?.('pact-dsh: adoption session_start reconciliation could not write ' + id);
    return reportAdoptedStart(summary, logger);
  }
  summary.synthesized += 1;
  return reportAdoptedStart(summary, logger);
}

/** One stable count line per adoption; the current-session scope is named. */
function reportAdoptedStart(summary, logger) {
  logger?.info?.(
    'pact-dsh: adoption session_start reconciliation: synthesized ' +
      summary.synthesized +
      ', already-open ' +
      summary.alreadyStarted +
      ', unanchored ' +
      summary.unanchored +
      ', missing ' +
      summary.missing +
      ', unreadable ' +
      summary.unreadable +
      ', failed ' +
      summary.failed,
  );
  return summary;
}

/** One stable count line per adoption; the eligibility window is named. */
function report(summary, logger, windowDays) {
  logger?.info?.(
    'pact-dsh: session_end reconciliation (window ' +
      windowDays +
      'd): reconciled ' +
      summary.reconciled +
      ', eligible ' +
      summary.eligible +
      ', live ' +
      summary.live +
      ', already-closed ' +
      summary.ended +
      ', outside-window ' +
      summary.outsideWindow +
      ', unreadable ' +
      summary.unreadable +
      ', reconciled-before ' +
      summary.alreadyReconciled +
      ', failed ' +
      summary.failed,
  );
  return summary;
}
