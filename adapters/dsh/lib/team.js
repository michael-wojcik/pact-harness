/**
 * The Claude-shaped team state PACT's unmodified hooks expect.
 *
 * PACT's bootstrap marker writer and dispatch gates read a team roster at
 * {CLAUDE_CONFIG_DIR}/teams/{team_name}/config.json and accept an
 * inboxes/<name>.json witness when a config has no roster. On Claude Code the
 * host writes those files; DSH keeps its own team state elsewhere, so the
 * bridge mirrors the facts the hooks need: one session team, its lead, and a
 * member entry (plus an inbox witness) whenever a PACT specialist is spawned.
 *
 * This file is a mirror, not a second source of truth: DSH remains the owner of
 * the team. Nothing here invents membership; entries are written only for
 * agents the host actually created and for the session lead it actually booted.
 *
 * A20/L10-ADJ-01: every identifier used as a path component is validated by
 * strict allowlist BEFORE any filesystem operation, never trimmed/sanitized
 * into a different name. Filesystem access goes through state_paths.js: the
 * operator-owned state root may be a symlink alias, but teams/inboxes parents
 * and leaves below it must be real, owned, and are written via unique
 * O_EXCL|O_NOFOLLOW 0600 temp + atomic rename.
 */

import path from 'node:path';
import {
  FILE_MODE,
  STATE_PATH_UNSAFE_NAME,
  ensurePrivateDir,
  readStateText,
  removeStateFile,
  stateEntryExists,
  validateComponent,
  writeStateFileAtomic,
} from './state_paths.js';

/** The state root, or undefined when it is empty/whitespace. */
function resolvedRoot(stateRoot) {
  const root = String(stateRoot ?? '').trim();
  return root ? root : undefined;
}

function unsafeIdentifier(label, value) {
  const error = new TypeError(
    'pact-dsh: refusing an unsafe ' + label + ': ' + JSON.stringify(value),
  );
  error.code = STATE_PATH_UNSAFE_NAME;
  return error;
}

const MAX_IDENTIFIER_LENGTH = 255;
const INBOX_LEAF_EXTENSION = '.json';
// A member name is the stem of its inbox witness <name>.json. state_paths.js
// caps one leaf component at 255 characters, so preflight the derived filename
// before any filesystem or layout mutation.
const MAX_MEMBER_NAME_LENGTH = MAX_IDENTIFIER_LENGTH - INBOX_LEAF_EXTENSION.length;

/** Strict identifier policy: letters/digits/hyphen/underscore only, no trimming. */
function identifier(value, label, maxLength = MAX_IDENTIFIER_LENGTH) {
  if (typeof value !== 'string' || value.length === 0 || value.length > maxLength || !/^[A-Za-z0-9_-]+$/.test(value)) {
    throw unsafeIdentifier(label, value);
  }
  return value;
}

function validateTeam(stateRoot, teamName) {
  if (!resolvedRoot(stateRoot)) return undefined;
  return identifier(teamName, 'team name');
}

function teamSegments(teamName, ...rest) {
  return ['teams', teamName, ...rest];
}

/**
 * File-system location of one mirrored team.
 *
 * Returns undefined for an empty state root rather than `path.join('', ...)`, which
 * would build a CWD-relative path. An unsafe/empty team name for a real root is
 * rejected before any filesystem access.
 */
export function teamDirectory(stateRoot, teamName) {
  const team = validateTeam(stateRoot, teamName);
  if (team === undefined) return undefined;
  return path.join(resolvedRoot(stateRoot), 'teams', team);
}

function readConfig(stateRoot, teamName) {
  if (!resolvedRoot(stateRoot)) return undefined;
  try {
    const text = readStateText(stateRoot, teamSegments(teamName, 'config.json'));
    if (text === null) return undefined;
    const parsed = JSON.parse(text);
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : undefined;
  } catch {
    // Absent, corrupt or refused (symlink/non-regular/foreign) config reads as
    // absent; callers never follow it and a later explicit write will refuse
    // before replacing anything unsafe.
    return undefined;
  }
}

function writeJson(stateRoot, segments, value) {
  return writeStateFileAtomic(stateRoot, segments, JSON.stringify(value, null, 2) + '\n', { mode: FILE_MODE });
}

function ensureTeamLayout(stateRoot, teamName) {
  ensurePrivateDir(stateRoot, ['teams']);
  ensurePrivateDir(stateRoot, teamSegments(teamName));
  ensurePrivateDir(stateRoot, teamSegments(teamName, 'inboxes'));
}

function leadMember(teamName, sessionId, cwd) {
  return {
    agentId: 'team-lead@' + teamName,
    name: 'team-lead',
    agentType: 'team-lead',
    joinedAt: Date.now(),
    tmuxPaneId: 'leader',
    cwd: String(cwd ?? process.cwd()),
    subscriptions: [],
    backendType: 'in-process',
    leadSessionId: String(sessionId ?? ''),
  };
}

/**
 * Create the session team mirror if it does not exist yet.
 *
 * Idempotent: a second call returns the existing roster untouched, so an
 * already-written secretary entry is never dropped by a later lead event.
 */
export function ensureTeam(stateRoot, { teamName, sessionId, cwd } = {}) {
  const team = validateTeam(stateRoot, teamName);
  if (team === undefined) return undefined;
  const existing = readConfig(stateRoot, team);
  if (existing && Array.isArray(existing.members)) return existing;
  // Validate/repair the directory layout and refuse a symlinked config leaf
  // before mutating any config bytes.
  ensureTeamLayout(stateRoot, team);
  stateEntryExists(stateRoot, teamSegments(team, 'config.json'));
  const config = {
    name: team,
    createdAt: Date.now(),
    leadAgentId: 'team-lead@' + team,
    leadSessionId: String(sessionId ?? ''),
    leadProcess: { pid: process.pid, claimedAt: Date.now() },
    members: [leadMember(team, sessionId, cwd)],
  };
  writeJson(stateRoot, teamSegments(team, 'config.json'), config);
  return config;
}

/**
 * Mirror one spawned specialist into the session team.
 *
 * Writes a members[] entry with the literal child name (the marker writer and
 * the task-board sites key on "secretary"), and an inbox witness file, which
 * upstream accepts when the roster form is unavailable. Both are cheap and
 * both are idempotent.
 */
export function recordMember(stateRoot, { teamName, sessionId, cwd, name, agentType } = {}) {
  const team = validateTeam(stateRoot, teamName);
  if (team === undefined) return undefined;
  const memberName = identifier(name, 'member name', MAX_MEMBER_NAME_LENGTH);
  if (agentType !== undefined && agentType !== null) identifier(agentType, 'agent type');
  // Preflight the inbox leaf BEFORE ensureTeam/writeJson can create or modify
  // config: a planted symlink must cause neither an outside write nor a roster
  // entry for a member whose witness cannot be safely published.
  ensureTeamLayout(stateRoot, team);
  const inboxSegments = teamSegments(team, 'inboxes', memberName + INBOX_LEAF_EXTENSION);
  const inboxExists = stateEntryExists(stateRoot, inboxSegments);
  const config = ensureTeam(stateRoot, { teamName: team, sessionId, cwd });
  if (!config) return undefined;
  const known = config.members.some((member) => member && member.name === memberName);
  if (!known) {
    config.members.push({
      agentId: memberName + '@' + team,
      name: memberName,
      agentType: String(agentType ?? memberName),
      joinedAt: Date.now(),
      cwd: String(cwd ?? process.cwd()),
      subscriptions: [],
      backendType: 'in-process',
    });
    // B1 (cold review): a re-recorded member is LIVE again. The vendor's
    // refresh->bootstrap flow respawns the secretary under the same name, so a
    // stale tombstone must not keep the respawn unreachable; the tombstone is
    // cleared together with the roster write.
    if (Array.isArray(config.stopped)) {
      const remaining = config.stopped.filter((entry) => !entry || entry.name !== memberName);
      if (remaining.length) config.stopped = remaining;
      else delete config.stopped;
    }
    writeJson(stateRoot, teamSegments(team, 'config.json'), config);
  }
  if (!inboxExists) writeJson(stateRoot, inboxSegments, { name: memberName, team, messages: [] });
  return config;
}

/**
 * Remove one member's roster entry and inbox witness, and record the tombstone.
 *
 * G-09: DSH has no per-teammate permanent teardown, so the mirrored roster is
 * where PACT's stop becomes durable. The tombstone lives in the same config
 * under a bridge-owned `stopped` list (the vendored readers ignore unknown
 * keys), which is what the send refusal consults: a merely interrupted teammate
 * would otherwise be woken by the next send. One atomic write covers both the
 * removal and the tombstone, so a crash cannot leave a half-stopped member.
 */
export function removeMember(
  stateRoot,
  teamName,
  name,
  { at = Date.now(), reason = 'stop_agent' } = {},
) {
  const team = validateTeam(stateRoot, teamName);
  if (team === undefined) return undefined;
  const memberName = identifier(name, 'member name', MAX_MEMBER_NAME_LENGTH);
  const config = readConfig(stateRoot, team);
  if (!config) return undefined;
  // Validate the confined inbox directory/leaf BEFORE updating config: a
  // symlinked inbox component refuses the whole removal, leaves the roster and
  // victim bytes unchanged, and never falls through to an unlink.
  ensureTeamLayout(stateRoot, team);
  const inboxSegments = teamSegments(team, 'inboxes', memberName + INBOX_LEAF_EXTENSION);
  const inboxExists = stateEntryExists(stateRoot, inboxSegments);
  config.members = Array.isArray(config.members)
    ? config.members.filter((member) => !member || member.name !== memberName)
    : [];
  const stopped = Array.isArray(config.stopped)
    ? config.stopped.filter((entry) => !entry || entry.name !== memberName)
    : [];
  stopped.push({ name: memberName, at: Number(at), reason: String(reason) });
  config.stopped = stopped;
  writeJson(stateRoot, teamSegments(team, 'config.json'), config);
  try {
    if (inboxExists) removeStateFile(stateRoot, inboxSegments);
  } catch {
    // The inbox witness is optional; a removal refusal must not fail the stop.
  }
  return config;
}

/** Read the mirror, for tests and diagnostics. Absent/corrupt/refused -> undefined. */
export function readTeam(stateRoot, teamName) {
  const team = validateTeam(stateRoot, teamName);
  if (team === undefined) return undefined;
  return readConfig(stateRoot, team);
}
