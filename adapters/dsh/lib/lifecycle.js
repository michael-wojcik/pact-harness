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

import { appendFileSync, chmodSync, existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';

const DIR_MODE = 0o700;
const FILE_MODE = 0o600;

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
  if (existsSync(file)) {
    // Tighten a pre-existing directory we own; never touch the index itself.
    try {
      chmodSync(directory, DIR_MODE);
    } catch {
      // A chmod failure on an existing directory must not fail provisioning.
    }
    return { path: file, created: false };
  }
  mkdirSync(directory, { recursive: true, mode: DIR_MODE });
  chmodSync(directory, DIR_MODE);
  try {
    writeFileSync(file, memorySeed(persona), { mode: FILE_MODE, flag: 'wx' });
    return { path: file, created: true };
  } catch (error) {
    // A concurrent provision won the O_EXCL race: its content is authoritative.
    if (error?.code === 'EEXIST') return { path: file, created: false };
    throw error;
  }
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

/** The wake-ledger file for one state root, or undefined without one. */
export function wakeLedgerPath(stateRoot) {
  const root = String(stateRoot ?? '').trim();
  if (!root) return undefined;
  return path.join(root, 'pact-harness', 'wake-ledger.jsonl');
}

/**
 * Append one wake-ledger record. Best-effort by design: the ledger makes wake
 * delivery inspectable, it must never fail a tool call or a status event.
 */
export function appendWakeRecord(stateRoot, record) {
  const file = wakeLedgerPath(stateRoot);
  if (!file || !record || typeof record !== 'object') return false;
  try {
    mkdirSync(path.dirname(file), { recursive: true, mode: DIR_MODE });
    appendFileSync(file, JSON.stringify(record) + '\n', { mode: FILE_MODE });
    return true;
  } catch {
    return false;
  }
}

/** Read the wake ledger (oldest first); malformed lines are skipped. */
export function readWakeLedger(stateRoot) {
  const file = wakeLedgerPath(stateRoot);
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
 * True when one consumption row confirms one send.
 *
 * Identical to the doctor's rules (P4 §3): a same-messageId pair confirms
 * exactly; otherwise a consumption of the SAME target whose time is not earlier
 * confirms, and an undatable row confirms rather than hiding a real dispatch.
 * The rules are OR-ed, exactly as the Python parser implements them — a
 * different id on the same target still confirms when it is not earlier.
 */
function consumptionConfirms(send, entry) {
  const sendId = String(send?.messageId ?? '');
  const entryId = String(entry?.messageId ?? '');
  if (sendId && entryId && sendId === entryId) return true;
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
 * target+time path is load-bearing, not a fallback for malformed input. A
 * messageId-only match would leave every real dispatch unconfirmed forever,
 * which is the bug this helper must not regress into.
 */
export function unconfirmedWakes(stateRoot, name) {
  const wanted = String(name ?? '').trim();
  if (!wanted) return [];
  const sends = [];
  const consumed = [];
  for (const row of readWakeLedger(stateRoot)) {
    if (String(row.to ?? '').trim() !== wanted) continue;
    if (row.consumed === true) consumed.push(row);
    else sends.push(row);
  }
  return sends.filter((send) => !consumed.some((entry) => consumptionConfirms(send, entry)));
}
