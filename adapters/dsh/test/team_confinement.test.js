import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { MIRROR_SYMLINKED_COMPONENT, STATE_PATH_UNSAFE_NAME } from '../lib/state_paths.js';
import { ensureTeam, recordMember, removeMember, readTeam, teamDirectory } from '../lib/team.js';

function scratch(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'pact-team-confinement-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  return dir;
}
const TEAM = 'session-team-a';
function setupTeam(state) {
  ensureTeam(state, { teamName: TEAM, sessionId: 'sess-1', cwd: '/tmp/project' });
  recordMember(state, { teamName: TEAM, sessionId: 'sess-1', cwd: '/tmp/project', name: 'secretary', agentType: 'pact-secretary' });
}
function teamDir(state) { return teamDirectory(state, TEAM); }
const UNSAFE = ['', '.', '..', '../victim', '..\\victim', 'a/b', 'a\\b', 'a\0b', 'a\nb', 'a\r\n', '  ', ' lead', 'lead ', '%2e%2e', '%2f', 'x.json', 'name.ext', '.hidden', 'a:b', '~root', 'a b'];

test('normal_team_inbox_roundtrip', (t) => {
  const root = scratch(t);
  const state = path.join(root, 'state');
  ensureTeam(state, { teamName: TEAM, sessionId: 'sess-1', cwd: '/tmp/project' });
  let config = readTeam(state, TEAM);
  assert.deepEqual(config.members.map((m) => m.name), ['team-lead']);
  assert.equal(fs.statSync(teamDir(state)).mode & 0o777, 0o700);
  assert.equal(fs.statSync(path.join(teamDir(state), 'inboxes')).mode & 0o777, 0o700);
  assert.equal(fs.statSync(path.join(teamDir(state), 'config.json')).mode & 0o777, 0o600);
  recordMember(state, { teamName: TEAM, sessionId: 'sess-1', cwd: '/tmp/project', name: 'secretary', agentType: 'pact-secretary' });
  recordMember(state, { teamName: TEAM, sessionId: 'sess-1', cwd: '/tmp/project', name: 'architect_1', agentType: 'pact-architect' });
  // Idempotent re-record does not duplicate.
  recordMember(state, { teamName: TEAM, sessionId: 'sess-1', name: 'secretary', agentType: 'pact-secretary' });
  config = readTeam(state, TEAM);
  assert.deepEqual(config.members.map((m) => m.name), ['team-lead', 'secretary', 'architect_1']);
  for (const name of ['secretary', 'architect_1']) {
    const inbox = path.join(teamDir(state), 'inboxes', name + '.json');
    assert.equal(fs.statSync(inbox).mode & 0o777, 0o600);
    const parsed = JSON.parse(fs.readFileSync(inbox, 'utf8'));
    assert.deepEqual(parsed, { name, team: TEAM, messages: [] });
  }
  const removed = removeMember(state, TEAM, 'architect_1', { at: 1234, reason: 'stop_agent' });
  assert.deepEqual(removed.members.map((m) => m.name), ['team-lead', 'secretary']);
  assert.deepEqual(removed.stopped, [{ name: 'architect_1', at: 1234, reason: 'stop_agent' }]);
  assert.equal(fs.existsSync(path.join(teamDir(state), 'inboxes', 'architect_1.json')), false);
  assert.equal(fs.existsSync(path.join(teamDir(state), 'inboxes', 'secretary.json')), true);
  assert.deepEqual(readTeam(state, TEAM), removed);
  assert.equal(readTeam(state, 'missing-team'), undefined);
  assert.equal(fs.readdirSync(path.join(teamDir(state), 'inboxes')).some((n) => n.includes('.tmp-')), false);
  assert.equal(fs.readdirSync(teamDir(state)).some((n) => n.includes('.tmp-')), false);
});

test('root_alias_allowed_and_symlinked_components_refused', (t) => {
  const root = scratch(t);
  const real = path.join(root, 'real-state');
  fs.mkdirSync(real, { recursive: true });
  const alias = path.join(root, 'alias-state');
  fs.symlinkSync(real, alias);
  setupTeam(alias);
  assert.deepEqual(readTeam(alias, TEAM).members.map((m) => m.name), ['team-lead', 'secretary']);
  assert.equal(fs.existsSync(path.join(real, 'teams', TEAM, 'config.json')), true);
  // A symlinked teams directory is never followed or chmod'd.
  const otherRoot = path.join(root, 'other-state');
  const victimDir = path.join(root, 'outside-teams');
  fs.mkdirSync(otherRoot, { recursive: true });
  fs.mkdirSync(victimDir, { recursive: true, mode: 0o755 });
  fs.chmodSync(victimDir, 0o755);
  fs.symlinkSync(victimDir, path.join(otherRoot, 'teams'));
  assert.throws(() => ensureTeam(otherRoot, { teamName: TEAM, sessionId: 's', cwd: '/tmp' }), (e) => e.code === MIRROR_SYMLINKED_COMPONENT);
  assert.equal(readTeam(otherRoot, TEAM), undefined);
  assert.equal(fs.statSync(victimDir).mode & 0o777, 0o755);
  assert.deepEqual(fs.readdirSync(victimDir), []);
});

test('traversal_names_rejected_no_fs', (t) => {
  const root = scratch(t);
  const fresh = path.join(root, 'never-created');
  for (const name of UNSAFE) {
    assert.throws(() => teamDirectory(fresh, name), (e) => e.code === STATE_PATH_UNSAFE_NAME && e instanceof TypeError, JSON.stringify(name));
    assert.throws(() => ensureTeam(fresh, { teamName: name, sessionId: 's', cwd: '/tmp' }), (e) => e.code === STATE_PATH_UNSAFE_NAME, JSON.stringify(name));
    assert.throws(() => recordMember(fresh, { teamName: TEAM, name, sessionId: 's', cwd: '/tmp' }), (e) => e.code === STATE_PATH_UNSAFE_NAME, JSON.stringify(name));
    assert.throws(() => recordMember(fresh, { teamName: TEAM, name: 'ok', agentType: name, sessionId: 's', cwd: '/tmp' }), (e) => e.code === STATE_PATH_UNSAFE_NAME, JSON.stringify(name));
    assert.throws(() => removeMember(fresh, TEAM, name), (e) => e.code === STATE_PATH_UNSAFE_NAME, JSON.stringify(name));
    assert.throws(() => readTeam(fresh, name), (e) => e.code === STATE_PATH_UNSAFE_NAME, JSON.stringify(name));
  }
  assert.equal(fs.existsSync(fresh), false);
  assert.deepEqual(fs.readdirSync(root), []);
  // Against an existing team: traversal names leave victim/config byte-identical.
  const state = path.join(root, 'state');
  setupTeam(state);
  const configFile = path.join(teamDir(state), 'config.json');
  const beforeConfig = fs.readFileSync(configFile, 'utf8');
  const victim = path.join(root, 'victim.json');
  fs.writeFileSync(victim, 'VICTIM-UNCHANGED');
  for (const name of UNSAFE) {
    assert.throws(() => recordMember(state, { teamName: TEAM, name, sessionId: 's', cwd: '/tmp' }), (e) => e.code === STATE_PATH_UNSAFE_NAME);
    assert.throws(() => removeMember(state, TEAM, name), (e) => e.code === STATE_PATH_UNSAFE_NAME);
    assert.throws(() => recordMember(state, { teamName: name, name: 'intruder', sessionId: 's', cwd: '/tmp' }), (e) => e.code === STATE_PATH_UNSAFE_NAME);
    assert.throws(() => ensureTeam(state, { teamName: name, sessionId: 's', cwd: '/tmp' }), (e) => e.code === STATE_PATH_UNSAFE_NAME);
    assert.throws(() => readTeam(state, name), (e) => e.code === STATE_PATH_UNSAFE_NAME);
  }
  assert.equal(fs.readFileSync(configFile, 'utf8'), beforeConfig);
  assert.equal(fs.readFileSync(victim, 'utf8'), 'VICTIM-UNCHANGED');
  assert.equal(fs.existsSync(path.join(root, 'teams')), false);
  assert.equal(readTeam(state, TEAM).members.some((m) => m.name === 'intruder'), false);
});

test('symlinked_inbox_no_outside_write', (t) => {
  const root = scratch(t);
  const state = path.join(root, 'state');
  setupTeam(state);
  const configFile = path.join(teamDir(state), 'config.json');
  const beforeConfig = fs.readFileSync(configFile, 'utf8');
  const victim = path.join(root, 'victim-inbox.json');
  fs.writeFileSync(victim, 'VICTIM-INBOX-BYTES');
  const inboxLink = path.join(teamDir(state), 'inboxes', 'evil.json');
  fs.symlinkSync(victim, inboxLink);
  assert.throws(() => recordMember(state, { teamName: TEAM, name: 'evil', sessionId: 'sess-1', cwd: '/tmp/project', agentType: 'pact-architect' }), (e) => e.code === MIRROR_SYMLINKED_COMPONENT);
  assert.equal(fs.readFileSync(victim, 'utf8'), 'VICTIM-INBOX-BYTES');
  assert.equal(fs.readFileSync(configFile, 'utf8'), beforeConfig);
  assert.equal(readTeam(state, TEAM).members.some((m) => m.name === 'evil'), false);
  assert.equal(fs.lstatSync(inboxLink).isSymbolicLink(), true);
  // Symlinked inboxes directory: outside directory receives nothing.
  const state2 = path.join(root, 'state2');
  ensureTeam(state2, { teamName: TEAM, sessionId: 's', cwd: '/tmp' });
  const outside = path.join(root, 'outside-inboxes');
  fs.mkdirSync(outside);
  const inboxDir = path.join(teamDir(state2), 'inboxes');
  fs.rmSync(inboxDir, { recursive: true });
  fs.symlinkSync(outside, inboxDir);
  const beforeConfig2 = fs.readFileSync(path.join(teamDir(state2), 'config.json'), 'utf8');
  assert.throws(() => recordMember(state2, { teamName: TEAM, name: 'architect', sessionId: 's', cwd: '/tmp' }), (e) => e.code === MIRROR_SYMLINKED_COMPONENT);
  assert.deepEqual(fs.readdirSync(outside), []);
  assert.equal(fs.readFileSync(path.join(teamDir(state2), 'config.json'), 'utf8'), beforeConfig2);
  // Symlinked config leaf: refusal leaves victim intact.
  const state3 = path.join(root, 'state3');
  ensureTeam(state3, { teamName: TEAM, sessionId: 's', cwd: '/tmp' });
  const config3 = path.join(teamDir(state3), 'config.json');
  fs.unlinkSync(config3);
  const victimConfig = path.join(root, 'victim-config.json');
  fs.writeFileSync(victimConfig, 'VICTIM-CONFIG');
  fs.symlinkSync(victimConfig, config3);
  assert.throws(() => ensureTeam(state3, { teamName: TEAM, sessionId: 's', cwd: '/tmp' }), (e) => e.code === MIRROR_SYMLINKED_COMPONENT);
  assert.equal(fs.readFileSync(victimConfig, 'utf8'), 'VICTIM-CONFIG');
  assert.equal(readTeam(state3, TEAM), undefined);
});

test('remove_member_symlink_target_intact', (t) => {
  const root = scratch(t);
  const state = path.join(root, 'state');
  setupTeam(state);
  recordMember(state, { teamName: TEAM, name: 'architect', sessionId: 'sess-1', cwd: '/tmp/project', agentType: 'pact-architect' });
  const configFile = path.join(teamDir(state), 'config.json');
  const beforeConfig = fs.readFileSync(configFile, 'utf8');
  const victim = path.join(root, 'victim-remove.json');
  fs.writeFileSync(victim, '{"victim":"do-not-unlink"}');
  const inbox = path.join(teamDir(state), 'inboxes', 'architect.json');
  fs.unlinkSync(inbox);
  fs.symlinkSync(victim, inbox);
  assert.throws(() => removeMember(state, TEAM, 'architect'), (e) => e.code === MIRROR_SYMLINKED_COMPONENT);
  assert.equal(fs.readFileSync(victim, 'utf8'), '{"victim":"do-not-unlink"}');
  assert.equal(fs.readFileSync(configFile, 'utf8'), beforeConfig);
  const config = readTeam(state, TEAM);
  assert.equal(config.members.some((m) => m.name === 'architect'), true);
  assert.equal(Array.isArray(config.stopped) && config.stopped.some((s) => s.name === 'architect'), false);
  assert.equal(fs.lstatSync(inbox).isSymbolicLink(), true);
});

test('legitimate_remove_updates_only_intended', (t) => {
  const root = scratch(t);
  const state = path.join(root, 'state');
  setupTeam(state);
  recordMember(state, { teamName: TEAM, name: 'architect', sessionId: 'sess-1', cwd: '/tmp/project', agentType: 'pact-architect' });
  recordMember(state, { teamName: TEAM, name: 'coder', sessionId: 'sess-1', cwd: '/tmp/project', agentType: 'pact-backend-coder' });
  const inboxDir = path.join(teamDir(state), 'inboxes');
  const secretaryBytes = fs.readFileSync(path.join(inboxDir, 'secretary.json'), 'utf8');
  const coderBytes = fs.readFileSync(path.join(inboxDir, 'coder.json'), 'utf8');
  const config = removeMember(state, TEAM, 'architect', { at: 9876, reason: 'stop_agent' });
  assert.deepEqual(config.members.map((m) => m.name), ['team-lead', 'secretary', 'coder']);
  assert.deepEqual(config.stopped, [{ name: 'architect', at: 9876, reason: 'stop_agent' }]);
  assert.equal(fs.existsSync(path.join(inboxDir, 'architect.json')), false);
  assert.equal(fs.readFileSync(path.join(inboxDir, 'secretary.json'), 'utf8'), secretaryBytes);
  assert.equal(fs.readFileSync(path.join(inboxDir, 'coder.json'), 'utf8'), coderBytes);
  assert.deepEqual(fs.readdirSync(inboxDir).sort(), ['coder.json', 'secretary.json']);
  assert.deepEqual(readTeam(state, TEAM), config);
  assert.equal(fs.statSync(path.join(teamDir(state), 'config.json')).mode & 0o777, 0o600);
});
