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
# ISOLATION: every piece of state the lane CREATES lives under one mktemp
# directory (scratch git repo, DSH profile, PACT state root, memory DB,
# agent-memory ledger). Inherited PACT_HOME / DSH_HOME / PACT_TEST_MEMORY_DIR are
# overridden for the lane's children and the inherited values are printed, never
# refused. Pre/post it compares a structural snapshot of exactly two live
# stores: the set of live journal paths under ~/.pact/pact-sessions and the set
# of task files under ~/.pact/tasks when that directory exists. A path ADDED or
# REMOVED during the run fails the lane; a content change in those files is
# reported as an "info" line, never a failure, because another teammate may
# legitimately append while the lane runs. A pre-existing ~/.pact/tasks (the
# bridge's lead-activation backfill) and a pre-existing
# ~/.claude/pact-memory/memory.db are normal; the DB is compared by size+mtime
# and a change fails. NOT checked: ~/.dsh, the DSH application, or any installed
# plugin directory.
#
# D2 CONSTRAINT: PACT_TEST_MEMORY_DIR is test-only and honoured only with a
# throwaway PACT_HOME under a temp root; never point this lane at a durable
# state root.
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
COPIER_PID=""
: > "$ART/checks.txt"

say() { printf '%s\n' "$*" | tee -a "$ART/checks.txt"; }
ok() { say "ok   $*"; }
bad() { say "FAIL $*"; }
notrun() { say "NOT RUN $*"; }

cleanup() {
  local rc=$?
  set +e
  if [ -n "$PROVIDER_PID" ]; then kill "$PROVIDER_PID" 2>/dev/null; fi
  if [ -n "$COPIER_PID" ] && kill -0 "$COPIER_PID" 2>/dev/null; then kill "$COPIER_PID" 2>/dev/null; fi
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

# Snapshot the live structures this lane must not change. Structural identity,
# not a content digest: the PATH SET is the failure surface, because another
# teammate legitimately appends to a live journal during the lane's 2-4 minutes
# (a content hash would false-fail). Content digests are recorded only so the
# comparison can report an informational delta line. No external tool is
# trusted: shasum is a Perl utility a minimal runner need not have, and a bare
# `find` over a missing directory fails under `set -o pipefail` -- both killed
# this script with no diagnostic on ubuntu (task-25). A snapshot failure is
# reported, never silent.
live_state_snapshot() {
  "$PYTHON" - "$HOME" > "$1" <<'PYSNAP'
import hashlib
import json
import os
import sys

home = sys.argv[1]
snapshot = {'journals': {}, 'tasks': {}, 'tasks_present': False, 'memory_db': None}


def digest_of(path):
    hasher = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b''):
            hasher.update(chunk)
    return hasher.hexdigest()


try:
    sessions = os.path.join(home, '.pact', 'pact-sessions')
    if os.path.isdir(sessions):
        for dirpath, dirnames, filenames in os.walk(sessions):
            dirnames.sort()
            for name in sorted(filenames):
                if name == 'session-journal.jsonl':
                    path = os.path.join(dirpath, name)
                    snapshot['journals'][path] = {'digest': digest_of(path), 'size': os.path.getsize(path)}
    tasks = os.path.join(home, '.pact', 'tasks')
    if os.path.isdir(tasks):
        snapshot['tasks_present'] = True
        for dirpath, dirnames, filenames in os.walk(tasks):
            dirnames.sort()
            for name in sorted(filenames):
                path = os.path.join(dirpath, name)
                snapshot['tasks'][path] = {'digest': digest_of(path), 'size': os.path.getsize(path)}
    database = os.path.join(home, '.claude', 'pact-memory', 'memory.db')
    if os.path.isfile(database):
        stat = os.stat(database)
        snapshot['memory_db'] = {'size': stat.st_size, 'mtime': int(stat.st_mtime)}
except OSError as exc:
    print('memory-lane: cannot snapshot the live state: %s' % exc, file=sys.stderr)
    raise SystemExit(2)
print(json.dumps(snapshot, sort_keys=True))
PYSNAP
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
if ! live_state_snapshot "$ART/live-state-pre.json"; then
  echo "memory-lane: cannot snapshot the pre-run live state (see the stderr line above)" >&2
  bad "isolation-snapshot: pre-run live-state snapshot failed"
  exit 1
fi
echo "memory-lane: live-state pre snapshot $ART/live-state-pre.json"

# G-38: snapshot this repository's live project memory. The contract's project
# memory is <project>/.claude/CLAUDE.md (the vendor project_scope writer), and
# the writer may leave a .CLAUDE.md.lock beside it. Guarding a nonexistent
# $ROOT/CLAUDE.md would make this check vacuous (verifier finding F1).
if ! "$PYTHON" - "$ROOT/.claude" > "$ART/project-memory-pre.json" <<'PYCMDPRE'
import hashlib
import json
import os
import sys

directory = sys.argv[1]


def state_of(path):
    if not os.path.isfile(path):
        return "absent"
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


print(json.dumps({
    "memory": state_of(os.path.join(directory, "CLAUDE.md")),
    "lock": state_of(os.path.join(directory, ".CLAUDE.md.lock")),
}))
PYCMDPRE
then
  echo "memory-lane: cannot snapshot the live project memory" >&2
  bad "live-claude-md-unchanged: pre-run snapshot failed"
  exit 1
fi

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
  --plugin-root "$PLUGIN" --python "$PYTHON" &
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

# The bash child's sandbox shows it the workspace but not the lane's state root,
# so the child cannot read the live session context (task-40). The lane copies
# the REAL context file into the workspace while the run is in flight; the
# scripted child waits for that relative file and runs the vendored resolver
# against it with its own CLAUDE_CONFIG_DIR. Bounded both ways, reaped after.
LANE_BASH_DIR="$SCRATCH/.lane-bash"
COPIER_LOG="$ART/lane-bash-copier.log"
mkdir -p "$LANE_BASH_DIR"
(
  echo "copier pid $BASHPID started" >>"$COPIER_LOG"
  deadline=$(( $(date +%s) + 60 ))
  while [ "$(date +%s)" -le "$deadline" ]; do
    candidate="$(ls -1 "$PACT_HOME"/pact-sessions/*/*/pact-session-context.json 2>/dev/null | head -n 1)" || candidate=""
    if [ -n "$candidate" ] && "$PYTHON" -c 'import json,sys; d=json.load(open(sys.argv[1])); sys.exit(0 if d.get("session_id") else 1)' "$candidate" 2>/dev/null; then
      if cp "$candidate" "$LANE_BASH_DIR/context.json.tmp" 2>/dev/null && mv "$LANE_BASH_DIR/context.json.tmp" "$LANE_BASH_DIR/context.json"; then
        echo "copied $candidate to $LANE_BASH_DIR/context.json" >>"$COPIER_LOG"
        exit 0
      fi
    fi
    sleep 0.1
  done
  echo "timed out after 60s waiting for $PACT_HOME/pact-sessions/*/*/pact-session-context.json" >>"$COPIER_LOG"
  exit 1
) &
COPIER_PID=$!

echo "memory-lane: driving the real DSH runtime with the scripted provider"
set +e
# G-38: pin the project-memory root explicitly. Clearing it (or inheriting the
# cwd) would let the vendored project-scope writer land in the caller's repo.
( cd "$SCRATCH" && CLAUDE_CONFIG_DIR= CLAUDE_PROJECT_DIR="$SCRATCH" \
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
# Reap the context copier: it exits on its own once it has copied, so this is
# normally just a wait; a live copier is killed so no process outlives the lane.
if kill -0 "$COPIER_PID" 2>/dev/null; then
  kill "$COPIER_PID" 2>/dev/null
fi
wait "$COPIER_PID" 2>/dev/null || true
COPIER_PID=""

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
    elif len(snapshot_rows) != 1:
        occupants = sorted({str(event.get('occupant') or '') for _, event in snapshot_rows})
        bad('journal-snapshot-behaviour', 'expected exactly one task_metadata_snapshot for %s, observed %d (occupants=%s); design doc says one per delta' % (
            task_id, len(snapshot_rows), occupants))
    else:
        occupants = sorted({str(event.get('occupant') or '') for _, event in snapshot_rows})
        ok('journal-snapshot-behaviour', 'exactly one task_metadata_snapshot for %s, occupant(s)=%s' % (task_id, occupants))

def recorded_bash_result(art_dir):
    run = os.path.join(art_dir, 'run.jsonl')
    bash_calls = []
    results = {}
    try:
        with open(run, errors='replace') as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                kind = event.get('type')
                if kind == 'tool_call' and event.get('tool') == 'bash':
                    bash_calls.append(str(event.get('callId') or ''))
                elif kind == 'tool_result' and event.get('callId'):
                    results[str(event['callId'])] = event
    except OSError:
        return None
    for call_id in reversed(bash_calls):
        if call_id in results:
            return results[call_id]
    return None


def copier_log_note(art_dir):
    path = os.path.join(art_dir, 'lane-bash-copier.log')
    try:
        with open(path) as handle:
            lines = [line.strip() for line in handle if line.strip()]
    except OSError:
        return 'copier log absent'
    return ' | '.join(lines[-2:])[:300]


def result_markers(text):
    labels = ('LANE-BASH-CLAUDE-CONFIG-DIR', 'LANE-BASH-PWD', 'LANE-BASH-RESOLVED', 'LANE-BASH-RESOLVED-ERROR')
    found = {}
    for line in text.splitlines():
        line = line.strip()
        for label in labels:
            prefix = label + ':'
            if line.startswith(prefix):
                found[label] = line[len(prefix):].strip()
    return found


# Evidence travels through the tool RESULT, never the bash child's filesystem:
# on the Linux runner the child does not share the lane's /tmp view, so a file
# the child writes can be invisible (task-39). The bash leg prints one
# marker-prefixed line per value and the lane parses run.jsonl.
bash_result = recorded_bash_result(art)
raw_result = ''
if bash_result is not None:
    raw_value = bash_result.get('result')
    raw_result = raw_value if isinstance(raw_value, str) else json.dumps(raw_value, default=str)
    raw_result = ' '.join(raw_result.split())[:400]
if bash_result is None:
    notrun('bash-child-env', 'the bash tool did not run in the session (no bash tool call/result in run.jsonl)')
elif bash_result.get('status') != 'completed':
    notrun('bash-child-env', 'the bash tool call did not complete (status %r); raw result: %s' % (
        bash_result.get('status'), raw_result or '<empty>'))
else:
    marks = result_markers(str(bash_result.get('result') or ''))
    captured = marks.get('LANE-BASH-CLAUDE-CONFIG-DIR')
    child_pwd = marks.get('LANE-BASH-PWD')
    target = marks.get('LANE-BASH-RESOLVED')
    resolve_error = marks.get('LANE-BASH-RESOLVED-ERROR')
    if captured is None or child_pwd is None or (target is None and resolve_error is None):
        notrun('bash-child-env', 'the bash tool ran but its result did not carry the expected markers; raw result: %s' % (
            raw_result or '<empty>'))
    else:
        if captured == state:
            ok('bash-child-env', 'CLAUDE_CONFIG_DIR=%s inside a real bash child' % (captured or '<empty>'))
        else:
            bad('bash-child-env', 'captured CLAUDE_CONFIG_DIR=%r but the throwaway state root is %r; raw result: %s' % (
                captured, state, raw_result or '<empty>'))
        if os.path.realpath(child_pwd) == os.path.realpath(scratch):
            ok('bash-child-pwd', 'bash child ran in the scratch repo')
        else:
            bad('bash-child-pwd', 'bash child pwd=%r, expected %r; raw result: %s' % (
                child_pwd, scratch, raw_result or '<empty>'))
        if target is not None and os.path.isdir(target):
            ok('harvest-step0-resolve-session-dir', 'resolve-session-dir printed an existing dir: %s' % target)
        elif resolve_error is not None:
            bad('harvest-step0-resolve-session-dir', 'the resolver failed inside the bash child: %s; raw result: %s; context copier: %s' % (
                resolve_error, raw_result or '<empty>', copier_log_note(art)))
        else:
            bad('harvest-step0-resolve-session-dir', 'printed %r, which is not an existing directory; raw result: %s; context copier: %s' % (
                target, raw_result or '<empty>', copier_log_note(art)))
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
        ok "harvest-step8: format: ledger token $TOKEN appended by the lane itself (not by a secretary pass)"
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
        ok('harvest-ledger', 'format: ledger section %r with %d Processed task IDs line(s) (written by the lane, not by a secretary pass)' % (header, len(tokens)))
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
    ok "session-consolidated-write: format: session_journal.py write --type session_consolidated accepted the literal payload the lane piped in"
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

# --- G-38: project memory is pinned; the live repo CLAUDE.md is untouched ----
"$PYTHON" - "$ART" "$ROOT" "$SCRATCH" <<'PYG38'
import hashlib
import json
import os
import sys

art, root, scratch = sys.argv[1:4]
checks = os.path.join(art, "checks.txt")


def emit(line):
    print(line)
    with open(checks, "a") as handle:
        handle.write(line + "\n")


def ok(name, detail=""):
    emit("ok   " + name + ((" -- " + detail) if detail else ""))


def bad(name, detail=""):
    emit("FAIL " + name + ((" -- " + detail) if detail else ""))


def notrun(name, detail=""):
    emit("NOT RUN " + name + ((" -- " + detail) if detail else ""))


def state_of(path):
    if not os.path.isfile(path):
        return "absent"
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


project_dir = os.path.join(root, ".claude")
project_memory = os.path.join(project_dir, "CLAUDE.md")
project_lock = os.path.join(project_dir, ".CLAUDE.md.lock")
scratch_md = os.path.join(scratch, ".claude", "CLAUDE.md")
try:
    with open(os.path.join(art, "project-memory-pre.json")) as handle:
        before = json.load(handle)
except (OSError, ValueError):
    before = None
after_memory = state_of(project_memory)
after_lock = state_of(project_lock)
if not isinstance(before, dict):
    bad("live-claude-md-unchanged", "the live project-memory snapshot was not recorded")
elif before.get("lock") != after_lock:
    # T-N2: the lock is checked before the absent-both shortcut, so a lock that
    # appears during the run fails even when the memory file stayed absent.
    bad("live-claude-md-unchanged", "the live project-memory lock changed (%s -> %s at %s)" % (str(before.get("lock"))[:16], after_lock[:16], project_lock))
elif before.get("memory") == "absent" and after_memory == "absent":
    ok("live-claude-md-unchanged", "live project memory genuinely absent before and after (%s)" % project_memory)
elif before.get("memory") == "absent":
    bad("live-claude-md-unchanged", "a live project memory appeared at %s during the run" % project_memory)
elif after_memory == "absent":
    bad("live-claude-md-unchanged", "the live project memory disappeared during the run: %s" % project_memory)
elif before.get("memory") != after_memory:
    bad("live-claude-md-unchanged", "the live project memory changed (%s -> %s at %s); project memory is not pinned" % (str(before.get("memory"))[:16], after_memory[:16], project_memory))
else:
    lock_detail = "lock absent" if after_lock == "absent" else "lock sha256 %s" % after_lock[:16]
    ok("live-claude-md-unchanged", "sha256 %s unchanged across the run (%s; %s)" % (after_memory[:16], project_memory, lock_detail))

if not os.path.isfile(scratch_md):
    bad("project-memory-pinned", "no %s: CLAUDE_PROJECT_DIR was not honoured" % scratch_md)
else:
    try:
        scratch_text = open(scratch_md, errors="replace").read()
        live_text = open(project_memory, errors="replace").read() if os.path.isfile(project_memory) else ""
    except OSError as exc:
        bad("project-memory-pinned", "cannot read the project memory files: %s" % exc)
    else:
        if not scratch_text.strip():
            bad("project-memory-pinned", "%s is empty" % scratch_md)
        elif "## Current Session" in live_text and "## Current Session" not in scratch_text:
            bad("project-memory-pinned", "the Current Session block landed in the live repo, not the scratch project")
        elif "## Current Session" in scratch_text:
            ok("project-memory-pinned", "Current Session block written under CLAUDE_PROJECT_DIR=%s" % scratch)
        else:
            ok("project-memory-pinned", "project memory written under CLAUDE_PROJECT_DIR=%s (no Current Session block in this run)" % scratch)
PYG38

# --- Isolation: live path SETS must not change; content deltas are info -------
if ! live_state_snapshot "$ART/live-state-post.json"; then
  bad "isolation-live-state: post-run live-state snapshot failed (see the stderr line above)"
else
  if ! "$PYTHON" - "$ART/live-state-pre.json" "$ART/live-state-post.json" "$ART/checks.txt" <<'PYCOMPARE'
import json
import sys

pre_path, post_path, checks_path = sys.argv[1:4]


def emit(line):
    print(line)
    with open(checks_path, 'a') as handle:
        handle.write(line + '\n')


def ok(name, detail=''):
    emit('ok   ' + name + ((' -- ' + detail) if detail else ''))


def bad(name, detail=''):
    emit('FAIL ' + name + ((' -- ' + detail) if detail else ''))


def info(detail):
    emit('info ' + detail)


try:
    with open(pre_path) as handle:
        pre = json.load(handle)
    with open(post_path) as handle:
        post = json.load(handle)
except (OSError, ValueError) as exc:
    bad('isolation-live-state', 'cannot compare the live-state snapshots: %s' % exc)
    raise SystemExit(0)

added = []
removed = []
content = []
for key, label in (('journals', 'journal'), ('tasks', 'task file')):
    before = pre.get(key) or {}
    after = post.get(key) or {}
    for path in sorted(set(after) - set(before)):
        added.append('%s %s' % (label, path))
    for path in sorted(set(before) - set(after)):
        removed.append('%s %s' % (label, path))
    for path in sorted(set(before) & set(after)):
        if before[path].get('digest') != after[path].get('digest'):
            content.append('%s %s' % (label, path))

problems = []
if added:
    problems.append('live path(s) added during the run: ' + '; '.join(added))
if removed:
    problems.append('live path(s) removed during the run: ' + '; '.join(removed))
if post.get('tasks_present') and not pre.get('tasks_present'):
    problems.append('~/.pact/tasks appeared during the run')
if pre.get('tasks_present') and not post.get('tasks_present'):
    problems.append('~/.pact/tasks disappeared during the run')
if pre.get('memory_db') != post.get('memory_db'):
    problems.append('the live memory DB changed during the run (%r -> %r)' % (pre.get('memory_db'), post.get('memory_db')))

if problems:
    bad('isolation-live-state', '; '.join(problems) + ' (the lane must not add, remove or modify live paths)')
else:
    journals = len(pre.get('journals') or {})
    if pre.get('tasks_present'):
        task_state = '%d pre-existing task file(s) unchanged' % len(pre.get('tasks') or {})
    else:
        task_state = 'no ~/.pact/tasks'
    db_state = 'live memory DB unchanged' if pre.get('memory_db') else 'no live memory DB'
    ok('isolation-live-state', 'structural identity unchanged: %d live journal(s), %s, %s'
       % (journals, task_state, db_state))

for entry in content:
    label, path = entry.split(' ', 1)
    info('live %s content changed during the run (informational; another writer may append): %s' % (label, path))
PYCOMPARE
  then
    bad "isolation-live-state: live-state comparison failed (see the stderr line above)"
  fi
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
