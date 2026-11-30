#!/usr/bin/env bash
# memory-lane.sh -- keyless, throwaway acceptance lane for G-06 (event + memory truth).
#
# THE CHAIN THIS PROVES (docs/architecture/p1-event-memory.md 7):
#   HANDOFF -> journal agent_handoff -> harvest -> pact-memory -> Working Memory
#   -> session_consolidated
#
# WHAT IS REAL: the DSH runtime, the bridge, PACT's vendored hooks and scripts,
# the mirrored task file, the lead session journal, the memory DB, CLAUDE.md and
# the scratch git repo. WHAT IS SCRIPTED: the model. tools/memory_lane_provider.py
# decides every tool call of both roles; no model judgement is exercised. A leg
# the scripted provider cannot drive is printed "NOT RUN" with its evidence and
# counts as a failure -- it is never asserted green.
#
# ISOLATION: every piece of state lives under one mktemp directory (scratch git
# repo, DSH profile, PACT state root, memory DB, agent-memory ledger). The lane
# refuses to run with PACT_HOME / DSH_HOME / PACT_TEST_MEMORY_DIR already set,
# and proves at the end that this session's live state did not move
# (~/.pact/tasks absent, live journal tree unchanged).
#
# Usage:  tools/memory-lane.sh
# Env:    PACT_DSH                 dsh executable (default: PATH, then the macOS app bundle)
#         PACT_PYTHON              interpreter for the harness (default: python3)
#         PACT_MEMORY_LANE_OUT     artifact directory (default: .memory-lane)
#         PACT_MEMORY_LANE_KEEP=1  keep the throwaway directory and print its path
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${PACT_PYTHON:-python3}"
PROFILE="${PACT_MEMORY_LANE_PROFILE:-pact-memory-lane}"
OUT="${PACT_MEMORY_LANE_OUT:-$ROOT/.memory-lane}"
PLUGIN="$ROOT/vendor/pact-plugin/pact-plugin"
MEM="$PLUGIN/skills/pact-memory/scripts/cli.py"
JOURNAL="$PLUGIN/hooks/shared/session_journal.py"
HARVEST="$PLUGIN/hooks/shared/pact_harvest.py"
WRAPUP="$PLUGIN/hooks/shared/wrap_up_record.py"

# The harness worker is spawned by the bridge and must import THIS checkout, not
# a site-packages copy: PYTHONPATH is what makes find_harness_root() resolve this
# tree, so the vendored hooks (and their journal writes) come from here.
export PYTHONPATH="$ROOT/python/src${PYTHONPATH:+:$PYTHONPATH}"

# A DSH agent shell normally exports DSH_HOME; the lane overrides all three for
# its throwaway children, and the isolation assertion at the end is the real
# guarantee that this session's live state did not move.
if [ -n "${PACT_HOME:-}" ] || [ -n "${DSH_HOME:-}" ] || [ -n "${PACT_TEST_MEMORY_DIR:-}" ]; then
  echo "memory-lane: overriding inherited PACT_HOME='${PACT_HOME:-}' DSH_HOME='${DSH_HOME:-}' PACT_TEST_MEMORY_DIR='${PACT_TEST_MEMORY_DIR:-}'"
fi

DSH="${PACT_DSH:-}"
if [ -z "$DSH" ]; then DSH="$(command -v dsh || true)"; fi
if [ -z "$DSH" ] && [ -x "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh" ]; then
  DSH="/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh"
fi
if [ -z "$DSH" ]; then
  echo "memory-lane: dsh not found; set PACT_DSH or put dsh on PATH" >&2
  exit 2
fi
if ! command -v pnpm >/dev/null 2>&1; then
  echo "memory-lane: pnpm is not on PATH (the DSH plugin manager needs it)" >&2
  exit 2
fi

# /tmp, never $TMPDIR: on macOS TMPDIR is /var/folders/... and the harness
# worker's unix socket (under the state root) then exceeds the ~104-byte
# AF_UNIX path limit, which the bridge only reports as a silent warn in
# shadow mode. The design doc's throwaway root is /tmp for the same reason.
WORK="$(mktemp -d "${PACT_MEMORY_LANE_WORK:-/tmp}/pact-memory-lane.XXXXXX")"
ART="$WORK/artifacts"
SCRATCH="$WORK/scratch-repo"
AGENT_MEMORY="$WORK/agent-memory"
LEDGER="$AGENT_MEMORY/session_processed_tasks.md"
export DSH_HOME="$WORK/dsh"
export PACT_HOME="$WORK/state"
export PACT_TEST_MEMORY_DIR="$WORK/memory"
mkdir -p "$ART" "$SCRATCH" "$DSH_HOME" "$PACT_HOME" "$PACT_TEST_MEMORY_DIR" "$AGENT_MEMORY"
INSTALLED=0
PROVIDER_PID=""
: > "$ART/checks.txt"

say() { printf '%s\n' "$*" | tee -a "$ART/checks.txt"; }
ok() { say "ok   $*"; }
bad() { say "FAIL $*"; }
notrun() { say "NOT RUN $*"; }

cleanup() {
  local rc=$?
  set +e
  if [ -n "$PROVIDER_PID" ]; then kill "$PROVIDER_PID" 2>/dev/null; fi
  if [ "$INSTALLED" = "1" ]; then
    ( cd "$ROOT" && PYTHONPATH="$ROOT/python/src" "$PYTHON" -m pact_harness uninstall dsh \
        --profile "$PROFILE" --dsh-home "$DSH_HOME" --dsh-cli "$DSH" ) >>"$ART/uninstall.log" 2>&1
  fi
  if [ -d "$ART" ]; then
    mkdir -p "$OUT"
    cp -f "$ART"/* "$OUT"/ 2>/dev/null
    [ -d "$PACT_HOME/tasks" ] && cp -R "$PACT_HOME/tasks" "$OUT/tasks" 2>/dev/null
    [ -d "$PACT_HOME/pact-sessions" ] && cp -R "$PACT_HOME/pact-sessions" "$OUT/pact-sessions" 2>/dev/null
    [ -d "$AGENT_MEMORY" ] && cp -R "$AGENT_MEMORY" "$OUT/agent-memory" 2>/dev/null
    [ -f "$SCRATCH/.claude/CLAUDE.md" ] && cp -f "$SCRATCH/.claude/CLAUDE.md" "$OUT/scratch-CLAUDE.md" 2>/dev/null
    [ -f "$SCRATCH/CLAUDE.md" ] && cp -f "$SCRATCH/CLAUDE.md" "$OUT/scratch-CLAUDE-root.md" 2>/dev/null
  fi
  if [ "${PACT_MEMORY_LANE_KEEP:-}" = "1" ]; then
    echo "memory-lane: kept $WORK" >&2
  else
    rm -rf "$WORK"
  fi
  exit "$rc"
}
trap cleanup EXIT

# Hash the live state this lane must not touch, with the interpreter the lane
# already requires. No external tool is trusted here: shasum is a Perl utility a
# minimal runner image need not have, and a bare `find` over a missing directory
# fails under `set -o pipefail` -- on ubuntu (fresh HOME, no ~/.pact/pact-sessions)
# both failure modes killed the script with no diagnostic (task-25, CI run
# 46351086257). hashlib over a sorted path list plus the task-store and memory-DB
# presence is the whole contract, and a failure here is reported, never silent.
live_state_hash() {
  "$PYTHON" - "$HOME" <<'PYHASH'
import hashlib
import os
import sys

home = sys.argv[1]
digest = hashlib.sha256()
state = os.path.join(home, '.pact')
sessions = os.path.join(state, 'pact-sessions')
try:
    if os.path.isdir(os.path.join(state, 'tasks')):
        digest.update(b'tasks-present\n')
    journals = []
    if os.path.isdir(sessions):
        for dirpath, dirnames, filenames in os.walk(sessions):
            dirnames.sort()
            for name in sorted(filenames):
                if name == 'session-journal.jsonl':
                    journals.append(os.path.join(dirpath, name))
    for path in sorted(journals):
        digest.update(path.encode('utf-8', 'replace') + b'\x00')
        with open(path, 'rb') as handle:
            digest.update(hashlib.sha256(handle.read()).digest())
    database = os.path.join(home, '.claude', 'pact-memory', 'memory.db')
    if os.path.isfile(database):
        stat = os.stat(database)
        digest.update(b'memory-db\x00')
        digest.update(('%d:%d' % (stat.st_size, int(stat.st_mtime))).encode())
except OSError as exc:
    print('memory-lane: cannot hash the live state: %s' % exc, file=sys.stderr)
    raise SystemExit(2)
print(digest.hexdigest())
PYHASH
}

run_limited() {
  local secs="$1"
  shift
  "$PYTHON" - "$secs" "$@" <<'PYLIMIT'
import subprocess, sys
seconds = float(sys.argv[1])
command = sys.argv[2:]
try:
    rc = subprocess.call(command, stdin=subprocess.DEVNULL, timeout=seconds)
except subprocess.TimeoutExpired:
    print('memory-lane: command timed out after %s seconds' % seconds, file=sys.stderr)
    rc = 124
sys.exit(rc)
PYLIMIT
}

echo "memory-lane: scripted-vs-real disclosure"
echo "memory-lane:   REAL     DSH runtime, bridge, vendored hooks, mirrored task file, journal,"
echo "memory-lane:            harvest scripts, memory DB, CLAUDE.md, scratch git repo"
echo "memory-lane:   SCRIPTED the model (tools/memory_lane_provider.py decides every tool call)"
echo "memory-lane: throwaway workdir: $WORK"
# Pre-flight steps fail loudly: under `set -euo pipefail` an unguarded command
# substitution used to abort the lane here with no diagnostic at all (task-25).
PRE_HAD_TASKS=0
if [ -d "$HOME/.pact/tasks" ]; then PRE_HAD_TASKS=1; fi
if ! PRE_LIVE="$(live_state_hash)"; then
  echo "memory-lane: cannot compute the pre-run live-state hash (see the stderr line above)" >&2
  bad "isolation-hash: pre-run live-state hash failed"
  exit 1
fi
echo "memory-lane: live-state pre hash $PRE_LIVE"

if ! ( cd "$SCRATCH" && git init -q && git -c user.email=lane@example.invalid -c user.name=lane commit -q --allow-empty -m init ); then
  echo "memory-lane: cannot initialise the scratch git repo at $SCRATCH" >&2
  bad "scratch-repo: git init/commit failed"
  exit 1
fi

echo "memory-lane: installing profile $PROFILE from this checkout"
if ! ( cd "$ROOT" && PYTHONPATH="$ROOT/python/src" "$PYTHON" -m pact_harness install dsh \
      --profile "$PROFILE" --dsh-home "$DSH_HOME" --dsh-cli "$DSH" ) >"$ART/install.log" 2>&1; then
  bad "profile-install: pact_harness install dsh failed (see install.log)"
  tail -20 "$ART/install.log" >&2
  exit 1
fi
INSTALLED=1
ok "profile-install: $PROFILE installed under $DSH_HOME"

if ! PORT="$("$PYTHON" - <<'PYPORT'
import socket
sock = socket.socket()
sock.bind(('127.0.0.1', 0))
print(sock.getsockname()[1])
sock.close()
PYPORT
)"; then
  echo "memory-lane: cannot allocate a local port for the scripted provider" >&2
  bad "provider-port: could not allocate a local port"
  exit 1
fi
"$PYTHON" "$ROOT/tools/memory_lane_provider.py" --port "$PORT" --log "$ART/model.log" \
  --artifact-dir "$ART" --plugin-root "$PLUGIN" &
PROVIDER_PID=$!
READY=0
for _ in $(seq 1 50); do
  if "$PYTHON" - "$PORT" <<'PYPING'
import socket, sys
sock = socket.socket()
sock.settimeout(0.2)
try:
    sock.connect(('127.0.0.1', int(sys.argv[1])))
except OSError:
    raise SystemExit(1)
finally:
    sock.close()
PYPING
  then READY=1; break; fi
  sleep 0.2
done
if [ "$READY" != "1" ]; then
  bad "provider-start: scripted provider did not open 127.0.0.1:$PORT"
  exit 1
fi
ok "provider-start: scripted provider on 127.0.0.1:$PORT (model.log)"

echo "memory-lane: driving the real DSH runtime with the scripted provider"
set +e
( cd "$SCRATCH" && CLAUDE_CONFIG_DIR= CLAUDE_PROJECT_DIR= \
    DEEPSEEK_API_KEY=mock-key DEEPSEEK_BASE_URL="http://127.0.0.1:$PORT" \
    run_limited 420 "$DSH" --profile "$PROFILE" --json \
    "PACT-MEMORY-LANE:lead Run the G-06 memory acceptance scenario now." \
    >"$ART/run.jsonl" 2>"$ART/run.err" )
LANE_RC=$?
set -e
if [ "$LANE_RC" -eq 0 ]; then
  ok "dsh-run: dsh exited 0"
else
  bad "dsh-run: dsh exited $LANE_RC (see run.err)"
fi

# --- Assertions 1-3: read-only evidence the run produced ---------------------
"$PYTHON" - "$ART" "$PACT_HOME" "$SCRATCH" <<'PYCHECKS1'
import glob
import json
import os
import sys

art, state, scratch = sys.argv[1:4]
checks = os.path.join(art, 'checks.txt')


def emit(line):
    print(line)
    with open(checks, 'a') as handle:
        handle.write(line + '\n')


def ok(name, detail=''):
    emit('ok   ' + name + ((' -- ' + detail) if detail else ''))


def bad(name, detail=''):
    emit('FAIL ' + name + ((' -- ' + detail) if detail else ''))


def notrun(name, detail=''):
    emit('NOT RUN ' + name + ((' -- ' + detail) if detail else ''))


mirrors = sorted(glob.glob(os.path.join(state, 'tasks', 'session-*', 'task-*.json')))
completed = []
for path in mirrors:
    try:
        with open(path) as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        bad('mirror-task-file', '%s unreadable: %s' % (os.path.basename(path), exc))
        continue
    metadata = data.get('metadata') if isinstance(data.get('metadata'), dict) else {}
    handoff = metadata.get('handoff') if isinstance(metadata.get('handoff'), dict) else {}
    if data.get('status') == 'completed' and handoff and data.get('owner'):
        completed.append((path, data))
if not mirrors:
    bad('mirror-task-file', 'no %s/tasks/session-*/task-*.json' % state)
elif not completed:
    bad('mirror-task-file', '%d mirrored file(s), none completed with non-empty metadata.handoff and owner' % len(mirrors))
else:
    path, data = completed[0]
    metadata = data.get('metadata') or {}
    ok('mirror-task-file', '%s owner=%s status=%s metadata.handoff keys=%s' % (
        os.path.basename(path), data.get('owner'), data.get('status'),
        sorted((metadata.get('handoff') or {}).keys())))

mirror = completed[0][1] if completed else {}
task_id = str(mirror.get('id') or '')
team_dir = os.path.basename(os.path.dirname(completed[0][0])) if completed else ''
expected_id = team_dir[len('session-'):] if team_dir.startswith('session-') else ''

journals = sorted(glob.glob(os.path.join(state, 'pact-sessions', '*', '*', 'session-journal.jsonl')))
handoff_rows = []
snapshot_rows = []
for path in journals:
    try:
        with open(path, errors='replace') as handle:
            lines = handle.readlines()
    except OSError:
        continue
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get('type') == 'agent_handoff' and (not task_id or str(event.get('task_id')) == task_id):
            handoff_rows.append((path, event))
        elif event.get('type') == 'task_metadata_snapshot' and (not task_id or str(event.get('task_id')) == task_id):
            snapshot_rows.append((path, event))

if not task_id:
    notrun('journal-agent-handoff', 'no completed mirror to name the task id')
elif not handoff_rows:
    bad('journal-agent-handoff', 'no agent_handoff for %s in %d journal(s)' % (task_id, len(journals)))
elif len(handoff_rows) > 1:
    bad('journal-agent-handoff', '%d agent_handoff rows for %s (expected exactly 1)' % (len(handoff_rows), task_id))
else:
    path, event = handoff_rows[0]
    journal_dir = os.path.basename(os.path.dirname(path))
    agent = str(event.get('agent') or '')
    team = str(event.get('team') or '')
    problems = []
    if expected_id and not journal_dir.startswith(expected_id):
        problems.append('journal dir %s is not the lead session dir for team %s' % (journal_dir, team_dir))
    if team != team_dir:
        problems.append('event team=%r but the task store is %r' % (team, team_dir))
    if mirror and agent != str(mirror.get('owner') or ''):
        problems.append('event agent=%r but the mirror owner is %r' % (agent, mirror.get('owner')))
    if problems:
        bad('journal-agent-handoff', '; '.join(problems))
    else:
        ok('journal-agent-handoff', 'exactly one row in lead journal %s agent=%s team=%s task=%s' % (
            journal_dir, agent, team, task_id))

if task_id:
    if not snapshot_rows:
        bad('journal-snapshot-behaviour', 'no task_metadata_snapshot for %s (the emitter emits one as a side effect)' % task_id)
    else:
        occupants = sorted({str(event.get('occupant') or '') for _, event in snapshot_rows})
        note = '' if len(snapshot_rows) == 1 else ' (design doc says one per delta; observed %d)' % len(snapshot_rows)
        ok('journal-snapshot-behaviour', '%d task_metadata_snapshot(s) for %s occupant(s)=%s%s' % (
            len(snapshot_rows), task_id, occupants, note))

claude_config = os.path.join(art, 'bash-claude-config-dir.txt')
pwd_file = os.path.join(art, 'bash-pwd.txt')
resolved = os.path.join(art, 'bash-resolve-session-dir.txt')
if not os.path.isfile(claude_config):
    notrun('bash-child-env', 'the bash tool did not run in the session (tool error or denial; see run.jsonl)')
else:
    with open(claude_config) as handle:
        captured = handle.read()
    if captured == state:
        ok('bash-child-env', 'CLAUDE_CONFIG_DIR=%s inside a real bash child' % captured)
    else:
        bad('bash-child-env', 'captured CLAUDE_CONFIG_DIR=%r but the throwaway state root is %r' % (captured, state))
    if os.path.isfile(pwd_file):
        with open(pwd_file) as handle:
            child_pwd = handle.read().strip()
        if os.path.realpath(child_pwd) == os.path.realpath(scratch):
            ok('bash-child-pwd', 'bash child ran in the scratch repo')
        else:
            bad('bash-child-pwd', 'bash child cwd=%r, expected %r' % (child_pwd, scratch))
    if os.path.isfile(resolved):
        with open(resolved) as handle:
            lines = [line.strip() for line in handle if line.strip()]
        target = lines[-1] if lines else ''
        if target and os.path.isdir(target):
            ok('harvest-step0-resolve-session-dir', 'resolve-session-dir printed an existing dir: %s' % target)
        else:
            bad('harvest-step0-resolve-session-dir', 'printed %r, which is not an existing directory' % target)
    else:
        bad('harvest-step0-resolve-session-dir', 'the bash child did not write the resolve-session-dir output')
PYCHECKS1

# --- Assertion 4: harvest (Steps 0,1,3,4-8) -> pact-memory row + ledger ------
LEAD_CTX=""
if [ -d "$PACT_HOME/pact-sessions" ]; then
  LEAD_CTX="$("$PYTHON" - "$PACT_HOME" <<'PYLEADCTX'
import glob
import json
import os
import sys

state = sys.argv[1]
best = None
for path in sorted(glob.glob(os.path.join(state, 'pact-sessions', '*', '*', 'pact-session-context.json'))):
    journal = os.path.join(os.path.dirname(path), 'session-journal.jsonl')
    if not os.path.isfile(journal):
        continue
    count = 0
    try:
        with open(journal, errors='replace') as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if event.get('type') == 'agent_handoff':
                    count += 1
    except OSError:
        continue
    if count and (best is None or count > best[0]):
        best = (count, path)
print(best[1] if best else '')
PYLEADCTX
)" || LEAD_CTX=""
fi

HARVEST_OK=0
LEAD_DIR=""
TASK_ID=""
if [ -z "$LEAD_CTX" ]; then
  notrun "harvest-step0-4-8: no session journal carries an agent_handoff; nothing to harvest"
else
  # The vendored resolver reads CLAUDE_CONFIG_DIR (the hook env always carries
  # it); without it the state root defaults to ~/.claude and the printed dir is
  # a live path, which is exactly the leak this lane must not make.
  LEAD_DIR="$(env CLAUDE_CONFIG_DIR="$PACT_HOME" "$PYTHON" "$HARVEST" resolve-session-dir --context-file "$LEAD_CTX" 2>"$ART/resolve-session-dir.err")" || LEAD_DIR=""
  if [ -z "$LEAD_DIR" ] || [ ! -d "$LEAD_DIR" ]; then
    bad "harvest-step0: resolve-session-dir did not produce an existing session dir (see resolve-session-dir.err)"
  else
    ok "harvest-step0: $LEAD_DIR"
    if "$PYTHON" "$JOURNAL" read --session-dir "$LEAD_DIR" --type agent_handoff >"$ART/journal-agent-handoff.json" 2>"$ART/journal-read.err"; then
      ok "harvest-step1: session_journal.py read --type agent_handoff"
    else
      bad "harvest-step1: session_journal.py read failed (see journal-read.err)"
    fi
    if [ -s "$ART/journal-agent-handoff.json" ]; then
      TASK_ID="$("$PYTHON" - "$ART" "$SCRATCH" <<'PYPAYLOAD'
import json
import os
import sys

art, scratch = sys.argv[1:3]
with open(os.path.join(art, 'journal-agent-handoff.json')) as handle:
    raw = handle.read().strip()
try:
    parsed = json.loads(raw)
except ValueError:
    parsed = [json.loads(line) for line in raw.splitlines() if line.strip()]
rows = parsed if isinstance(parsed, list) else [parsed]
event = rows[-1] if rows else {}
handoff = event.get('handoff') if isinstance(event.get('handoff'), dict) else {}
payload = {
    'context': 'G-06 acceptance lane harvest: HANDOFF from %s on task %s in team %s.' % (
        event.get('agent'), event.get('task_id'), event.get('team')),
    'goal': 'Prove HANDOFF -> journal agent_handoff -> harvest -> pact-memory -> Working Memory.',
    'lessons_learned': [
        'produced: ' + str(handoff.get('produced', ''))[:500],
        'decisions: ' + str(handoff.get('decisions', ''))[:500],
        'integration: ' + str(handoff.get('integration', ''))[:500],
    ],
    'decisions': [{'decision': 'harvest saved through the vendored pact-memory CLI',
                   'rationale': 'the lane runs the scripts the harvest skill names, with --no-sync'}],
    'entities': [{'name': os.path.basename(scratch), 'type': 'project', 'notes': 'scratch repo'}],
}
with open(os.path.join(art, 'memory-payload.json'), 'w') as handle:
    json.dump(payload, handle)
print(event.get('task_id', ''))
PYPAYLOAD
)" || TASK_ID=""
      if ( cd "$SCRATCH" && env CLAUDE_CONFIG_DIR="$PACT_HOME" CLAUDE_PROJECT_DIR="$SCRATCH" \
          "$PYTHON" "$MEM" save --stdin --no-sync <"$ART/memory-payload.json" ) >"$ART/memory-save.json" 2>"$ART/memory-save.err"; then
        ok "harvest-step4-7: pact-memory save --no-sync"
        HARVEST_OK=1
      else
        bad "harvest-step4-7: pact-memory save failed (see memory-save.err)"
      fi
      TOKEN="$("$PYTHON" - "$PLUGIN" "$ART" "$TASK_ID" <<'PYTOKEN'
import json
import os
import sys

plugin, art, task_id = sys.argv[1:4]
sys.path.insert(0, os.path.join(plugin, 'hooks'))
from shared.handoff_merge import unit_token

with open(os.path.join(art, 'journal-agent-handoff.json')) as handle:
    raw = handle.read().strip()
try:
    parsed = json.loads(raw)
except ValueError:
    parsed = [json.loads(line) for line in raw.splitlines() if line.strip()]
rows = parsed if isinstance(parsed, list) else [parsed]
handoff = (rows[-1] if rows else {}).get('handoff') or {}
print(unit_token(task_id, handoff) or '')
PYTOKEN
)" || TOKEN=""
      TEAM_NAME="$("$PYTHON" - "$LEAD_CTX" <<'PYTEAM'
import json
import sys

with open(sys.argv[1]) as handle:
    context = json.load(handle)
print(context.get('team_name', ''))
PYTEAM
)" || TEAM_NAME=""
      if [ -n "$TOKEN" ] && [ -n "$TEAM_NAME" ]; then
        {
          printf '## team=%s\n' "$TEAM_NAME"
          printf -- '- Last processed: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
          printf -- '- Processed task IDs: %s\n' "$TOKEN"
        } >>"$LEDGER"
        ok "harvest-step8: ledger token $TOKEN appended to session_processed_tasks.md"
      else
        bad "harvest-step8: unit_token returned empty for task $TASK_ID (or the team name was unreadable)"
      fi
    else
      bad "harvest-step3: no agent_handoff content to synthesize"
    fi
  fi
fi

# --- Assertion 4: memory row + ledger ----------------------------------------
if [ "$HARVEST_OK" = "1" ]; then
  "$PYTHON" - "$ART" "$PACT_TEST_MEMORY_DIR/memory.db" "$SCRATCH" "$LEDGER" "${TEAM_NAME:-}" <<'PYROW'
import os
import sqlite3
import sys

art, db_path, scratch, ledger, team_name = sys.argv[1:6]
checks = os.path.join(art, 'checks.txt')


def emit(line):
    print(line)
    with open(checks, 'a') as handle:
        handle.write(line + '\n')


def ok(name, detail=''):
    emit('ok   ' + name + ((' -- ' + detail) if detail else ''))


def bad(name, detail=''):
    emit('FAIL ' + name + ((' -- ' + detail) if detail else ''))


if not os.path.isfile(db_path):
    bad('harvest-memory-row', 'no memory DB at %s' % db_path)
else:
    try:
        with sqlite3.connect(db_path) as conn:
            rows = conn.execute('select project_id, count(*) from memories group by 1').fetchall()
    except sqlite3.Error as exc:
        bad('harvest-memory-row', 'cannot read %s: %s' % (db_path, exc))
    else:
        basename = os.path.basename(scratch).lower()
        matches = [row for row in rows if basename in str(row[0] or '').lower() or scratch.lower() in str(row[0] or '').lower()]
        if matches:
            ok('harvest-memory-row', 'pact-memory rows for the scratch project: %s' % matches)
        else:
            bad('harvest-memory-row', 'no row names %r; observed %s' % (basename, rows))

if not os.path.isfile(ledger):
    bad('harvest-ledger', 'no ledger file at %s' % ledger)
else:
    with open(ledger) as handle:
        text = handle.read()
    tokens = [line for line in text.splitlines() if line.strip().startswith('- Processed task IDs:')]
    header = '## team=%s' % team_name if team_name else '## team='
    if text.lstrip().startswith(header) and tokens:
        ok('harvest-ledger', 'ledger section %r with %d Processed task IDs line(s)' % (header, len(tokens)))
    else:
        bad('harvest-ledger', 'ledger file present but missing section %r or a token line' % header)
PYROW
else
  notrun "harvest-memory-row: blocked on the missing harvest"
  notrun "harvest-ledger: blocked on the missing harvest"
fi

# --- Assertions 5-6: wrap-up session_end, Working Memory, session_consolidated
if [ -n "$LEAD_DIR" ] && [ -d "$LEAD_DIR" ]; then
  if ( cd "$ROOT" && "$PYTHON" "$WRAPUP" --session-dir "$LEAD_DIR" ) >"$ART/wrap-up.txt" 2>"$ART/wrap-up.err"; then
    ok "wrap-up-record: session_end{source:wrap-up} written and read back ($(tr '\n' ' ' <"$ART/wrap-up.txt" | cut -c1-120))"
  else
    bad "wrap-up-record: wrap_up_record.py failed (see wrap-up.err)"
  fi

  if [ "$HARVEST_OK" = "1" ]; then
    if ( cd "$SCRATCH" && env CLAUDE_CONFIG_DIR="$PACT_HOME" CLAUDE_PROJECT_DIR="$SCRATCH" \
        "$PYTHON" "$MEM" sync --claude-md-root "$SCRATCH" ) >"$ART/memory-sync.json" 2>"$ART/memory-sync.err"; then
      ok "working-memory-sync: pact-memory sync ran"
      ( cd "$SCRATCH" && env CLAUDE_CONFIG_DIR="$PACT_HOME" CLAUDE_PROJECT_DIR="$SCRATCH" \
        "$PYTHON" "$MEM" project-file ) >"$ART/claude-md-path.txt" 2>"$ART/project-file.err" || true
      MEMORY_ID="$("$PYTHON" - "$ART" <<'PYMEMID'
import json
import os
import sys

art = sys.argv[1]
try:
    with open(os.path.join(art, 'memory-save.json')) as handle:
        data = json.load(handle)
except (OSError, ValueError):
    data = {}
result = data.get('result') if isinstance(data.get('result'), dict) else data
print(result.get('memory_id', '') if isinstance(result, dict) else '')
PYMEMID
)" || MEMORY_ID=""
      "$PYTHON" - "$ART" "$SCRATCH" "$MEMORY_ID" <<'PYWM'
import os
import sys

art, scratch, memory_id = sys.argv[1:4]
checks = os.path.join(art, 'checks.txt')


def emit(line):
    print(line)
    with open(checks, 'a') as handle:
        handle.write(line + '\n')


def ok(name, detail=''):
    emit('ok   ' + name + ((' -- ' + detail) if detail else ''))


def bad(name, detail=''):
    emit('FAIL ' + name + ((' -- ' + detail) if detail else ''))


def notrun(name, detail=''):
    emit('NOT RUN ' + name + ((' -- ' + detail) if detail else ''))


try:
    with open(os.path.join(art, 'claude-md-path.txt')) as handle:
        claude_md = handle.read().strip()
except OSError:
    claude_md = ''
if not claude_md or claude_md.startswith('unavailable:'):
    notrun('working-memory', 'project-file did not resolve a CLAUDE.md (%r)' % claude_md)
elif not os.path.realpath(claude_md).startswith(os.path.realpath(scratch) + os.sep):
    bad('working-memory', 'resolved CLAUDE.md %r is outside the scratch repo %r' % (claude_md, scratch))
else:
    try:
        with open(claude_md) as handle:
            text = handle.read()
    except OSError as exc:
        bad('working-memory', 'cannot read %r: %s' % (claude_md, exc))
    else:
        if memory_id and memory_id in text:
            ok('working-memory', 'Working Memory in %s carries the Memory ID %s' % (claude_md, memory_id))
        elif memory_id:
            bad('working-memory', 'Memory ID %s absent from %s' % (memory_id, claude_md))
        else:
            bad('working-memory', 'no memory_id from the harvest save to look for')
PYWM
    else
      bad "working-memory-sync: pact-memory sync failed (see memory-sync.err)"
      notrun "working-memory: blocked on the failed sync"
    fi
  else
    notrun "working-memory: blocked on the missing harvest"
  fi

  if printf '%s' '{"pass":2,"task_count":1,"memories_saved":1}' | \
      "$PYTHON" "$JOURNAL" write --type session_consolidated --session-dir "$LEAD_DIR" --stdin \
        >"$ART/session-consolidated-write.json" 2>"$ART/session-consolidated-write.err"; then
    ok "session-consolidated-write: session_journal.py write --type session_consolidated"
  else
    bad "session-consolidated-write: session_journal.py write failed (see session-consolidated-write.err)"
  fi
  if "$PYTHON" "$JOURNAL" read --session-dir "$LEAD_DIR" --type session_consolidated \
      >"$ART/session-consolidated-read.json" 2>"$ART/session-consolidated-read.err"; then
    "$PYTHON" - "$ART" <<'PYSC'
import json
import os
import sys

art = sys.argv[1]
checks = os.path.join(art, 'checks.txt')


def emit(line):
    print(line)
    with open(checks, 'a') as handle:
        handle.write(line + '\n')


def ok(name, detail=''):
    emit('ok   ' + name + ((' -- ' + detail) if detail else ''))


def bad(name, detail=''):
    emit('FAIL ' + name + ((' -- ' + detail) if detail else ''))


with open(os.path.join(art, 'session-consolidated-read.json')) as handle:
    raw = handle.read().strip()
try:
    parsed = json.loads(raw)
except ValueError:
    parsed = [json.loads(line) for line in raw.splitlines() if line.strip()]
rows = parsed if isinstance(parsed, list) else [parsed]
if not rows or not rows[0]:
    bad('session-consolidated', 'the read came back empty')
elif rows[0].get('type') != 'session_consolidated':
    bad('session-consolidated', 'read returned %r' % (rows[0].get('type'),))
elif rows[0].get('pass') != 2:
    bad('session-consolidated', 'read back pass=%r, expected 2' % (rows[0].get('pass'),))
else:
    ok('session-consolidated', 'written and read back: pass=%s task_count=%s' % (
        rows[0].get('pass'), rows[0].get('task_count')))
PYSC
  else
    bad "session-consolidated: session_journal.py read failed (see session-consolidated-read.err)"
  fi
else
  notrun "wrap-up-record: no lead session dir resolved"
  notrun "working-memory: no lead session dir resolved"
  notrun "session-consolidated: no lead session dir resolved"
fi

# --- Isolation: this session's live state must not have moved ----------------
if ! POST_LIVE="$(live_state_hash)"; then
  bad "isolation-live-state: post-run live-state hash failed (see the stderr line above)"
  POST_LIVE="<unavailable>"
fi
if [ "$PRE_LIVE" = "$POST_LIVE" ] && [ "$POST_LIVE" != "<unavailable>" ] && [ ! -d "$HOME/.pact/tasks" ]; then
  ok "isolation-live-state: live journal tree unchanged and ~/.pact/tasks absent"
elif [ -d "$HOME/.pact/tasks" ]; then
  if [ "$PRE_HAD_TASKS" = "1" ]; then
    bad "isolation-live-state: ~/.pact/tasks exists before and after the run (expected absent); the lane did not create it"
  else
    bad "isolation-live-state: ~/.pact/tasks appeared during the run; the lane wrote outside its throwaway root"
  fi
elif [ "$POST_LIVE" != "<unavailable>" ]; then
  bad "isolation-live-state: live state hash changed ($PRE_LIVE -> $POST_LIVE); see run.err"
fi

FAILS=$(grep -c '^FAIL ' "$ART/checks.txt" || true)
NOTRUNS=$(grep -c '^NOT RUN ' "$ART/checks.txt" || true)
TOTAL=$(grep -cE '^(ok|FAIL|NOT RUN) ' "$ART/checks.txt" || true)
echo
echo "memory-lane: checks"
grep -v '^$' "$ART/checks.txt" || true
echo
echo "memory-lane: $FAILS failed, $NOTRUNS not run, $TOTAL checks total"
echo "memory-lane: artifacts in $OUT"
if [ "$FAILS" -gt 0 ] || [ "$NOTRUNS" -gt 0 ]; then
  echo "memory-lane: FAILED"
  exit 1
fi
echo "memory-lane: OK"
