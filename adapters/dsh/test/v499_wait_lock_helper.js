/**
 * Race-safe readers for the live watcher lock files a real vendored
 * pact_wait.py process holds under {stateRoot}/pact-filler-state/.
 *
 * pact_wait creates each lock file before it writes the JSON holder record
 * into it, and it takes two locks (path-keyed and inode-keyed) back to back.
 * A reader that acts on the first filename appearance can therefore observe an
 * empty or partial record (Unexpected end of JSON input) or a snapshot taken
 * between the two creations. Waiting until the matching lock set and its
 * parseable records have been stable across a quiet window mirrors the
 * hardened armWatcher in v499_state_hygiene.test.js.
 */
import fs from 'node:fs';
import path from 'node:path';

/** Name shape of a canonical-session watcher lock: wait-<session>-<64hex>.lock. */
export function watcherLockNamePattern(sessionId) {
  return new RegExp('^wait-' + sessionId.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '-[0-9a-f]{64}\\.lock$');
}

/** Parse one holder record; throws when the file is empty or mid-write. */
export function parseLockRecord(fillerRoot, name) {
  const record = JSON.parse(fs.readFileSync(path.join(fillerRoot, name), 'utf8'));
  if (!record || typeof record !== 'object' || Array.isArray(record)) {
    throw new Error('lock ' + name + ' holds no JSON object');
  }
  return record;
}

/**
 * Read one lock's holder record, retrying while the file is mid-write.
 * Returns the first complete parseable record, or throws after timeoutMs.
 */
export async function readLockRecord(fillerRoot, name, { timeoutMs = 5000, pollMs = 20 } = {}) {
  const giveUp = Date.now() + timeoutMs;
  for (;;) {
    try {
      return parseLockRecord(fillerRoot, name);
    } catch (error) {
      if (Date.now() >= giveUp) {
        throw new Error('lock ' + name + ' never became a parseable holder record: ' + error.message);
      }
    }
    await new Promise((resolve) => setTimeout(resolve, pollMs));
  }
}

/**
 * Wait until the set of matching watcher locks and their holder records has
 * been stable for quietMs, with every record naming the expected pid, session
 * and numeric deadline. Returns the sorted lock names with their parsed
 * records, or early with `exited` set when the watcher died first.
 */
export async function waitForStableLocks({
  fillerRoot,
  sessionId,
  pid,
  exited = () => null,
  timeoutMs = 20000,
  quietMs = 200,
  pollMs = 20,
}) {
  const expectedName = watcherLockNamePattern(sessionId);
  const giveUp = Date.now() + timeoutMs;
  let snapshot = { lockNames: [], records: [] };
  let lastKey = null;
  let stableSince = 0;
  while (Date.now() < giveUp) {
    const exit = exited();
    if (exit) return { lockNames: [], records: [], exited: exit };
    if (fs.existsSync(fillerRoot)) {
      const names = fs.readdirSync(fillerRoot).filter((name) => expectedName.test(name)).sort();
      let key = null;
      let records = null;
      if (names.length > 0) {
        try {
          const parsed = names.map((name) => parseLockRecord(fillerRoot, name));
          if (parsed.every((record) => record.pid === pid && record.session === sessionId && typeof record.until === 'number')) {
            key = names.map((name, index) => name + '=' + JSON.stringify(parsed[index])).join('|');
            records = parsed;
          }
        } catch { /* a record is mid-write; retry */ }
      }
      if (key !== null && key === lastKey) {
        if (Date.now() - stableSince >= quietMs) {
          snapshot = { lockNames: names, records };
          break;
        }
      } else if (key !== null) {
        lastKey = key;
        stableSince = Date.now();
      } else {
        lastKey = null;
        stableSince = 0;
      }
    }
    await new Promise((resolve) => setTimeout(resolve, pollMs));
  }
  return { ...snapshot, exited: null };
}
