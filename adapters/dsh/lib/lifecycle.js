/**
 * P4 lifecycle helpers: stop tombstones, the wake ledger and agent memory.
 *
 * These are the service-free halves of the bridge's lifecycle surfaces
 * (stop_agent's tombstone bookkeeping, the tombstoned-send refusal, the
 * doctor-readable wake ledger, and compat-#4 agent-memory provisioning).
 * Nothing here talks to a DSH service, so the behaviour is testable without a
 * host and the policy stays in one place.
 *
 * The paths are deliberate. Agent memory reuses the Claude Code convention
 * (~/.claude/agent-memory/PACT-<persona>) declared as compat write #4 by the P3
 * state contract, so the same index is shared across hosts. The wake ledger is
 * bridge state under PACT_HOME, not a journal event: the vendored journal has
 * no schema for it and doctor must be able to read it.
 */

import {
  appendFileSync,
  chmodSync,
  existsSync,
  lstatSync,
  mkdirSync,
  readFileSync,
  writeFileSync,
} from 'node:fs';
import path from 'node:path';

const DIR_MODE = 0o700;
const FILE_MODE = 0o600;

/** One appended entry's size cap (an index entry, not a document). */
export const MAX_MEMORY_ENTRY_BYTES = 64 * 1024;

/**
 * The fixed satellite-naming preamble the agent-teams index rules require
 * (pact-agent-teams/SKILL.md: "these three and no others").
 */
export const AGENT_MEMORY_PREAMBLE =
  'MEMORY-*.md and INDEX_*.md roll up a topic; ARCHIVE_*.md holds retired entries.';

/**
 * A persona name is a path segment, so it is allowlisted, not escaped: the
 * vendor's naming is ASCII letters/digits/dash/underscore and anything else is
 * a traversal-shaped name that must be refused rather than silently mapped.
 */
const PERSONA_PATTERN = /^[A-Za-z0-9][A-Za-z0-9_-]*$/;

/** The compat-#4 directory name for one persona (PACT-<persona>). */
export function memoryPersona(persona) {
  const text = String(persona ?? '').trim();
  if (!PERSONA_PATTERN.test(text)) {
    throw new TypeError(
      'pact-dsh: refusing an unsafe persona name for agent memory: ' + JSON.stringify(persona),
    );
  }
  return 'PACT-' + text;
}

/** Absolute path of one persona's compat-#4 memory directory. */
export function memoryDirectory(home, persona) {
  const root = String(home ?? '').trim();
  if (!root) throw new TypeError('pact-dsh: a home directory is required for agent memory');
  return path.join(root, '.claude', 'agent-memory', memoryPersona(persona));
}

/** The MEMORY.md seed: a title, the fixed preamble, then room to append. */
function memorySeed(persona) {
  const name = memoryPersona(persona);
  return (
    '# ' + name + ' agent memory\n' +
    '\n' +
    AGENT_MEMORY_PREAMBLE + '\n' +
    '\n' +
    'Pointers go in the head, never the tail; append new entries below this preamble.\n'
  );
}

/**
 * Provision one persona's agent memory without ever rewriting an index.
 *
 * Creates the directory (0700) and seeds MEMORY.md (0600, O_EXCL) only when the
 * file is absent: another instance of this agent type may already have written
 * the index, and a rewrite would silently drop its entries. Returns
 * {path, created}; an unreadable/unwritable home throws so the caller can log it.
 */
export function provisionAgentMemory(home, persona) {
  const directory = memoryDirectory(home, persona);
  const file = path.join(directory, 'MEMORY.md');
  // B1 (security): the persona leaf is plantable, so lstat it BEFORE mkdir /
  // chmod / write. Following a symlinked leaf would chmod the victim directory
  // and write the index inside it. The agent-memory ROOT above the leaf may
  // legitimately be a symlink (a shared store), so only the leaf is checked.
  let leaf;
  try {
    leaf = lstatSync(directory);
  } catch (error) {
    if (error?.code !== 'ENOENT') throw error;
    leaf = undefined;
  }
  if (leaf?.isSymbolicLink()) {
    throw new TypeError('pact-dsh: refusing a symlinked agent-memory directory: ' + directory);
  }
  if (leaf && !leaf.isDirectory()) {
    throw new TypeError('pact-dsh: refusing a non-directory agent-memory path: ' + directory);
  }
  let createdDirectory = false;
  if (!leaf) {
    // recursive mkdir returns the first directory it created (undefined when
    // nothing was created): only a directory THIS call created is chmod'ed, so
    // an operator-managed pre-existing directory keeps its mode.
    const made = mkdirSync(directory, { recursive: true, mode: DIR_MODE });
    createdDirectory = Boolean(made);
  }
  if (createdDirectory) chmodSync(directory, DIR_MODE);
  if (existsSync(file)) {
    // Never rewrite an index another instance owns.
    return { path: file, created: false };
  }
  try {
    writeFileSync(file, memorySeed(persona), { mode: FILE_MODE, flag: 'wx' });
    return { path: file, created: true };
  } catch (error) {
    // A concurrent provision won the O_EXCL race: its content is authoritative.
    if (error?.code === 'EEXIST') return { path: file, created: false };
    throw error;
  }
}

/**
 * Append one entry to a persona's agent-memory index (G-52).
 *
 * Host-process only: no shell, no sandbox. The write is APPEND-ONLY -- the
 * protocol is read-modify-append, so existing entries (including foreign ones
 * another instance wrote) are never truncated or rewritten; the only read is
 * for the trailing-newline check. The index is provisioned first (idempotent,
 * O_EXCL seed) and the FILE itself is lstat-checked: a symlinked MEMORY.md
 * would redirect the append outside the compat #4 class, so it is refused.
 *
 * Returns {path, created, appended_bytes}; throws on an unsafe persona, an
 * empty/oversized entry, a symlinked index, or an unwritable home.
 */
export function appendAgentMemory(home, persona, entry) {
  const text = String(entry ?? '');
  if (!text.trim()) {
    throw new TypeError('pact-dsh: refusing an empty agent-memory entry');
  }
  const bytes = Buffer.byteLength(text, 'utf8');
  if (bytes > MAX_MEMORY_ENTRY_BYTES) {
    throw new TypeError(
      'pact-dsh: refusing an agent-memory entry larger than ' + MAX_MEMORY_ENTRY_BYTES + ' bytes',
    );
  }
  const provisioned = provisionAgentMemory(home, persona);
  let file;
  try {
    file = lstatSync(provisioned.path);
  } catch (error) {
    throw new TypeError(
      'pact-dsh: cannot read the agent-memory index ' + provisioned.path + ': ' + (error?.message ?? error),
    );
  }
  if (file.isSymbolicLink()) {
    throw new TypeError('pact-dsh: refusing a symlinked agent-memory index: ' + provisioned.path);
  }
  if (!file.isFile()) {
    throw new TypeError('pact-dsh: refusing a non-file agent-memory index: ' + provisioned.path);
  }
  let existing = '';
  try {
    existing = readFileSync(provisioned.path, 'utf8');
  } catch (error) {
    throw new TypeError(
      'pact-dsh: cannot read the agent-memory index ' + provisioned.path + ': ' + (error?.message ?? error),
    );
  }
  const separator = existing && !existing.endsWith('\n') ? '\n' : '';
  const payload = separator + text + (text.endsWith('\n') ? '' : '\n');
  appendFileSync(provisioned.path, payload, { mode: FILE_MODE });
  return { path: provisioned.path, created: provisioned.created, appended_bytes: Buffer.byteLength(payload, 'utf8') };
}

/** The in-context address message the pact-agent-teams skill requires. */
export function memoryAddress(memoryFilePath) {
  return (
    'AGENT MEMORY (compat #4): ' + String(memoryFilePath) + '\n' +
    'Maintain MEMORY.md as a pointer index: ' + AGENT_MEMORY_PREAMBLE + ' ' +
    'Pointers go in the head, never the tail; append new entries below the preamble.'
  );
}

/** True when a name has a stop tombstone in a mirrored team config. */
export function isTombstoned(config, name) {
  const wanted = String(name ?? '').trim();
  if (!wanted) return false;
  const stopped = Array.isArray(config?.stopped) ? config.stopped : [];
  return stopped.some((entry) => entry && String(entry.name ?? '') === wanted);
}

/** A team name is a path segment, so it is allowlisted rather than escaped. */
const TEAM_PATTERN = /^[A-Za-z0-9_-]+$/;

/**
 * The wake-ledger file for one state root AND team, or undefined.
 *
 * S1 (security): the ledger is per-team. A single name-keyed file shared across
 * sessions lets a consumption row for "architect" in session B clear session A's
 * unconfirmed wake for its own "architect". The team name comes from the
 * bridge's own session derivation and is allowlisted so it cannot escape the
 * pact-harness directory.
 */
export function wakeLedgerPath(stateRoot, teamName) {
  const root = String(stateRoot ?? '').trim();
  const team = String(teamName ?? '').trim();
  if (!root || !TEAM_PATTERN.test(team)) return undefined;
  return path.join(root, 'pact-harness', 'wake-ledger-' + team + '.jsonl');
}

/**
 * Append one wake-ledger record. Best-effort by design: the ledger makes wake
 * delivery inspectable, it must never fail a tool call or a status event.
 */
export function appendWakeRecord(stateRoot, teamName, record) {
  const file = wakeLedgerPath(stateRoot, teamName);
  if (!file || !record || typeof record !== 'object') return false;
  try {
    mkdirSync(path.dirname(file), { recursive: true, mode: DIR_MODE });
    appendFileSync(file, JSON.stringify(record) + '\n', { mode: FILE_MODE });
    return true;
  } catch {
    return false;
  }
}

/** Read one team's wake ledger (oldest first); malformed lines are skipped. */
export function readWakeLedger(stateRoot, teamName) {
  const file = wakeLedgerPath(stateRoot, teamName);
  if (!file) return [];
  let text;
  try {
    text = readFileSync(file, 'utf8');
  } catch {
    return [];
  }
  const rows = [];
  for (const line of text.split('\n')) {
    if (!line.trim()) continue;
    try {
      const parsed = JSON.parse(line);
      if (parsed && typeof parsed === 'object') rows.push(parsed);
    } catch {
      // A torn last line is skipped rather than failing the read.
    }
  }
  return rows;
}

/** Parse one ledger timestamp; null when absent or unparseable. */
function ledgerTime(value) {
  const parsed = Date.parse(String(value ?? ''));
  return Number.isFinite(parsed) ? parsed : null;
}

/**
 * True when a legacy (id-less) consumption may pair with a send.
 *
 * S1 (cold review): a consumption confirms AT MOST ONE dispatch. Ids are
 * authoritative when BOTH rows carry one (a different id never pairs, however
 * the times relate); otherwise the pair is same-target and not-earlier, with an
 * undatable row confirming rather than hiding a real dispatch. The caller pairs
 * greedily so one row cannot silently confirm many earlier dispatches.
 */
function consumptionPairs(send, entry) {
  const sendId = String(send?.messageId ?? '');
  const entryId = String(entry?.messageId ?? '');
  if (sendId && entryId) return sendId === entryId;
  if (String(entry?.to ?? '').trim() !== String(send?.to ?? '').trim()) return false;
  const sentAt = ledgerTime(send?.at);
  const consumedAt = ledgerTime(entry?.at);
  if (sentAt === null || consumedAt === null) return true;
  return consumedAt >= sentAt;
}

/**
 * The still-unconfirmed dispatch rows for one target name.
 *
 * Consumed rows written by this bridge carry the dispatch messageId, but the
 * documented format does not require it and older rows omit it — so the
 * target+time path is load-bearing, not a fallback for malformed input. Each
 * consumption is consumed by exactly one dispatch (oldest first), so a single
 * consumption can no longer confirm several earlier dispatches (S1).
 */
export function unconfirmedWakes(stateRoot, name, teamName) {
  const wanted = String(name ?? '').trim();
  if (!wanted) return [];
  const sends = [];
  const consumptions = [];
  for (const row of readWakeLedger(stateRoot, teamName)) {
    if (String(row.to ?? '').trim() !== wanted) continue;
    if (row.consumed === true) consumptions.push(row);
    else sends.push(row);
  }
  const used = new Set();
  const unconfirmed = [];
  for (const send of sends) {
    const sendId = String(send.messageId ?? '');
    let matched = -1;
    if (sendId) {
      // Exact messageId prefers its own dispatch, wherever it sits in the file.
      matched = consumptions.findIndex(
        (entry, index) => !used.has(index) && String(entry.messageId ?? '') === sendId,
      );
    }
    if (matched === -1) {
      // Otherwise pair the OLDEST unconfirmed dispatch this row can confirm.
      matched = consumptions.findIndex(
        (entry, index) => !used.has(index) && consumptionPairs(send, entry),
      );
    }
    if (matched === -1) unconfirmed.push(send);
    else used.add(matched);
  }
  return unconfirmed;
}
