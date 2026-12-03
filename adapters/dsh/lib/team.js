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
 */

import { existsSync, mkdirSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import path from 'node:path';

const DIR_MODE = 0o700;
const FILE_MODE = 0o600;

/** The state root, or undefined when it is empty/whitespace. */
function resolvedRoot(stateRoot) {
  const root = String(stateRoot ?? '').trim();
  return root ? root : undefined;
}

/**
 * File-system location of one mirrored team.
 *
 * Returns undefined for an empty state root rather than `path.join('', ...)`,
 * which would build a CWD-relative path. A mirror is optional; writing into
 * whatever directory the process happened to start in is not.
 */
export function teamDirectory(stateRoot, teamName) {
  const root = resolvedRoot(stateRoot);
  if (!root) return undefined;
  return path.join(root, 'teams', String(teamName ?? ''));
}

function readConfig(file) {
  if (!file) return undefined;
  try {
    const parsed = JSON.parse(readFileSync(file, 'utf8'));
    return parsed && typeof parsed === 'object' ? parsed : undefined;
  } catch {
    return undefined;
  }
}

function writeJson(file, value) {
  mkdirSync(path.dirname(file), { recursive: true, mode: DIR_MODE });
  const temporary = file + '.tmp-' + process.pid;
  writeFileSync(temporary, JSON.stringify(value, null, 2) + '\n', { mode: FILE_MODE });
  renameSync(temporary, file);
}

function configPath(stateRoot, teamName) {
  const directory = teamDirectory(stateRoot, teamName);
  return directory === undefined ? undefined : path.join(directory, 'config.json');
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
export function ensureTeam(stateRoot, { teamName, sessionId, cwd }) {
  if (!teamName || !resolvedRoot(stateRoot)) return undefined;
  const file = configPath(stateRoot, teamName);
  if (!file) return undefined;
  const existing = readConfig(file);
  if (existing && Array.isArray(existing.members)) return existing;
  const config = {
    name: teamName,
    createdAt: Date.now(),
    leadAgentId: 'team-lead@' + teamName,
    leadSessionId: String(sessionId ?? ''),
    leadProcess: { pid: process.pid, claimedAt: Date.now() },
    members: [leadMember(teamName, sessionId, cwd)],
  };
  writeJson(file, config);
  mkdirSync(path.join(teamDirectory(stateRoot, teamName), 'inboxes'), { recursive: true, mode: DIR_MODE });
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
export function recordMember(stateRoot, { teamName, sessionId, cwd, name, agentType }) {
  const memberName = String(name ?? '').trim();
  if (!teamName || !memberName || !resolvedRoot(stateRoot)) return undefined;
  const config = ensureTeam(stateRoot, { teamName, sessionId, cwd });
  if (!config) return undefined;
  const known = config.members.some((member) => member && member.name === memberName);
  if (!known) {
    config.members.push({
      agentId: memberName + '@' + teamName,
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
    writeJson(configPath(stateRoot, teamName), config);
  }
  const directory = teamDirectory(stateRoot, teamName);
  if (!directory) return undefined;
  const inbox = path.join(directory, 'inboxes', memberName + '.json');
  if (!existsSync(inbox)) writeJson(inbox, { name: memberName, team: teamName, messages: [] });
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
  const file = configPath(stateRoot, teamName);
  if (!file) return undefined;
  const config = readConfig(file);
  if (!config) return undefined;
  const memberName = String(name ?? '').trim();
  if (!memberName) return config;
  config.members = Array.isArray(config.members)
    ? config.members.filter((member) => !member || member.name !== memberName)
    : [];
  const stopped = Array.isArray(config.stopped)
    ? config.stopped.filter((entry) => !entry || entry.name !== memberName)
    : [];
  stopped.push({ name: memberName, at: Number(at), reason: String(reason) });
  config.stopped = stopped;
  writeJson(file, config);
  try {
    rmSync(path.join(teamDirectory(stateRoot, teamName), 'inboxes', memberName + '.json'), {
      force: true,
    });
  } catch {
    // The inbox witness is optional; a removal failure must not fail the stop.
  }
  return config;
}

/** Read the mirror, for tests and diagnostics. */
export function readTeam(stateRoot, teamName) {
  return readConfig(configPath(stateRoot, teamName));
}
