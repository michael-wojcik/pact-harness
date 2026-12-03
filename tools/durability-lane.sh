#!/usr/bin/env bash
# durability-lane.sh -- keyless, throwaway acceptance lane for G-34 (dispatch durability).
#
# THE CLAIM THIS PROVES (docs/roadmap.md G-34; docs/plans/g34-durability-leg.md;
# docs/architecture/p1-event-memory.md section 7):
#   a TaskCompleted dispatch lost between the mirror's completion claim and the
#   emit is recovered by the bridge's lead-activation reconciliation at the next
#   session adoption, and a second adoption cannot duplicate the HANDOFF.
#   At-most-once, never exactly-once: the docs must claim no more than this.
#
# WHAT IS REAL: the DSH runtime, the bridge, PACT's vendored hooks, the mirrored
# task file, the lead session journal, the vendored marker sidecars, the harness
# installer. WHAT IS SCRIPTED: the model. tools/memory_lane_provider.py decides
# every tool call of every role; the two adoption runs make ZERO tool calls,
# because the reconciliation under test happens at activation, before the model
# turn.
#
# THREE RUNS, ONE THROWAWAY STATE ROOT, ONE LEAD SESSION:
#   run 1  the profile's worker interpreter is a wrapper that exits 1 while
#          $WORK/fail-worker exists. ask() fails open in shadow mode, so the run
#          and the teammate flow still complete and the JS mirror lands
#          completed-with-handoff -- but the TaskCompleted dispatch fails:
#          zero agent_handoff rows, no .agent_handoff_emitted marker.
#   run 2  $WORK/fail-worker is removed and dsh --session-id <run-1 lead id>
#          adopts the session. The bridge's lead agent/created branch
#          (backfillTaskMirror) re-dispatches the completed-with-handoff task:
#          exactly one agent_handoff row, one marker, and the mirror's
#          status/revision/sha256 unchanged (so activation reconciliation is the
#          only possible source: the tool path and the revision-repair path both
#          require a board transition). The re-dispatch is fire-and-forget
#          (design section 7), so the lane SETTLES the journal to a bounded
#          deadline after the adopting process exits instead of sampling the
#          instant it returns; a row that appears only under run 3's adoption is
#          reported as the replay path, not as run-2 recovery.
#   run 3  adopts again; the vendor content-keyed marker suppresses the replay:
#          row, marker and task_metadata_snapshot counts unchanged.
#
# THE INJECTION IS THE LANE'S RISK (G-34 teachback). The spec's P1 line
# reference (install/dsh.py:191) is STALE in this tree: the interpreter pin is
# rendered into profiles/<name>/cordis.patch.yml by install/modes.py, and the
# 'pact install' CLI exposes no interpreter option, so this lane calls the same
# shipped installer function (pact_harness.install.dsh.install_dsh) with
# interpreter=<wrapper>. The lane verifies the pin from the profile file before
# run 1, and g34-injection-observed FAILs if the injection did not take (a row
# or a marker appearing after run 1 makes the rest of the leg vacuous).
#
# PURE SHADOW IS PART OF THE SCENARIO (first-run finding). The spec's premise --
# "ask() fails open in shadow mode, so the run and the teammate flow still
# complete" -- holds only when NO gate is enforcing: P5's fail direction turns
# an unreachable harness into a DENY whenever any gate enforces, and an install
# defaults to enforcing merge_guard_pre and git_commit_check under global
# shadow. An enforcing profile therefore blocks the turn at agent/pre-step
# before the mirror exists, and the injection proves nothing. The lane switches
# those two gates to shadow through the product's own per-gate table ('pact
# mode', the deployment config the mode table exists for) and asserts the
# profile is pure shadow before run 1. This is a throwaway deployment choice,
# not a loosened product behavior: the leg under test is dispatch durability.
#
# TWO MORE SPEC REFERENCES ARE STALE (second-run findings, same adaptation rule):
#   - The lead session id for runs 2-3: the spec reads it from
#     pact-session-context.json, but under the injection NO vendored hook runs,
#     so that file never exists after run 1. The lane reads DSH's own --json
#     session event instead (context file is the fallback), and normalises the
#     bare-uuid context value to DSH's 'session-<uuid>' id form.
#   - The dispatch-failure warning: DSH's bridge logger is not on headless
#     stderr, so the wrapper logs every invocation itself and that log is the
#     injection evidence (the log also shows the healthy 'exec' invocations in
#     runs 2-3 under the same pinned interpreter).
# The lane therefore proves the mechanism the spec names while adapting three
# P1-era implementation details to this tree.
#
# NOT RUN POLICY: every check FAILs, never NOT RUN, except the two stated
# prerequisites -- the pinned DSH lacking --session-id, or the run-1 lead session
# id being unparseable from the context file. Those are honest NOT RUN, and they
# still count as failure (the repo's lane policy counts NOT RUN against a lane).
#
# ISOLATION: every piece of state the lane CREATES lives under one mktemp
# directory (/tmp, never $TMPDIR: the harness worker's unix socket under the
# state root must stay under the AF_UNIX path limit). Inherited PACT_HOME /
# DSH_HOME / PACT_TEST_MEMORY_DIR are overridden for the lane's children and the
# inherited values are printed, never refused. Pre/post it compares the same
# structural snapshot of the live stores that memory-lane.sh uses: the set of
# live journal paths under ~/.pact/pact-sessions, the set of task files under
# ~/.pact/tasks when present, the live memory DB size+mtime, and (security review
# S2) the live project-memory pair $ROOT/.claude/CLAUDE.md + .CLAUDE.md.lock.
# Each project-memory path is recorded as a present/absent sentinel: "absent" is
# its own value, a present file is compared by sha256, so absent->present,
# present->absent and a content change all fail -- the lane must not rewrite the
# developer's project memory (the G-38 class). A journal/task content change is
# informational only (another teammate may legitimately append while the lane
# runs). ON AN EMPTY CI RUNNER THE LIVE-STATE SNAPSHOT IS LEGITIMATELY EMPTY (no
# live journals, no task files, no project memory), so its CI value is NIL: the
# isolation proof is the LOCAL run against a live session, while CI proves the
# lane itself.
#
# COMPLETENESS (C1, mirrored from state-contract-lane's leg guard): a stage that
# aborts before emitting its checks must FAIL the run, never leave a short green
# leg. Every leg declares how many checks it emits -- install/preflight 4, run 1
# = 2, adoption 5 (or 3 on the honest NOT RUN prerequisite path), isolation 1,
# total 12 (10 on the prerequisite path) -- and each of the four g34-* checks
# must be emitted exactly once. A short leg or a missing/duplicated g34-* check
# becomes a leg-completeness FAIL line here, never OK.
#
# LIMITATIONS OF THE WITNESSES (security review S3): g34-injection-observed
# proves that the completion dispatch produced NO EMIT (completed mirror with a
# handoff, zero agent_handoff rows, zero markers, and the wrapper's recorded
# failure) -- NOT that dispatchTaskCompleted was called; a bridge that silently
# skipped the dispatch would look identical. The compensating evidence is split:
# the activation branch's ledger rewrite proves the reconciliation ran, and the
# wire ordering test proves the ordered code path calls the dispatch.
# The duplicate proof is SEQUENTIAL (adoption N+1 after adoption N): it does not
# exercise concurrent dedupe, which rests on the vendored marker's dir_fd-pinned
# O_CREAT|O_EXCL in agent_handoff_marker.py rather than on this lane.
#
# Usage:  tools/durability-lane.sh
# Env:    PACT_DSH                      dsh executable (default: PATH, then the macOS app bundle)
#         PACT_PYTHON                   interpreter for the harness (default: python3)
#         PACT_DURABILITY_LANE_PROFILE  throwaway DSH profile name (default: pact-durability-lane)
#         PACT_DURABILITY_LANE_WORK     workdir parent directory (default: /tmp; keep it short --
#                                       the harness worker's unix socket lives under the state
#                                       root in that directory and must stay under the AF_UNIX
#                                       path limit)
#         PACT_DURABILITY_LANE_OUT      artifact directory (default: .durability-lane)
#         PACT_DURABILITY_LANE_KEEP=1   keep the throwaway directory and print its path
#         PACT_DURABILITY_LANE_ABORT_STAGE=replay
#                                       SELF-TEST seam: abort before the replay
#                                       stage emits its check, so the completeness
#                                       guard must FAIL the run (never OK); unset
#                                       on every normal run
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${PACT_PYTHON:-python3}"
PROFILE="${PACT_DURABILITY_LANE_PROFILE:-pact-durability-lane}"
OUT="${PACT_DURABILITY_LANE_OUT:-$ROOT/.durability-lane}"
PLUGIN="$ROOT/vendor/pact-plugin/pact-plugin"

# The harness worker is spawned by the bridge and must import THIS checkout, not
# a site-packages copy: PYTHONPATH is what makes find_harness_root() resolve this
# tree, so the vendored hooks (and their journal writes) come from here.
export PYTHONPATH="$ROOT/python/src${PYTHONPATH:+:$PYTHONPATH}"

if [ -n "${PACT_HOME:-}" ] || [ -n "${DSH_HOME:-}" ] || [ -n "${PACT_TEST_MEMORY_DIR:-}" ]; then
  echo "durability-lane: overriding inherited PACT_HOME='${PACT_HOME:-}' DSH_HOME='${DSH_HOME:-}' PACT_TEST_MEMORY_DIR='${PACT_TEST_MEMORY_DIR:-}'"
fi

DSH="${PACT_DSH:-}"
if [ -z "$DSH" ]; then DSH="$(command -v dsh || true)"; fi
if [ -z "$DSH" ] && [ -x "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh" ]; then
  DSH="/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh"
fi
if [ -z "$DSH" ]; then
  echo "durability-lane: dsh not found; set PACT_DSH or put dsh on PATH" >&2
  exit 2
fi
if ! command -v pnpm >/dev/null 2>&1; then
  echo "durability-lane: pnpm is not on PATH (the DSH plugin manager needs it)" >&2
  exit 2
fi
if [ ! -d "$PLUGIN/hooks" ]; then
  echo "durability-lane: vendored plugin not found at $PLUGIN (checkout the submodule)" >&2
  exit 2
fi

WORK="$(mktemp -d "${PACT_DURABILITY_LANE_WORK:-/tmp}/pact-durability-lane.XXXXXX")"
ART="$WORK/artifacts"
SCRATCH="$WORK/scratch-repo"
export DSH_HOME="$WORK/dsh"
export PACT_HOME="$WORK/state"
export PACT_TEST_MEMORY_DIR="$WORK/memory"
mkdir -p "$ART" "$SCRATCH" "$DSH_HOME" "$PACT_HOME" "$PACT_TEST_MEMORY_DIR"
INSTALLED=0
PROVIDER_PID=""
LEAD_ID=""
HAVE_SESSION_ID=0
INJECTION_RC=0
: > "$ART/checks.txt"

say() { printf '%s\n' "$*" | tee -a "$ART/checks.txt"; }
ok() { say "ok   $*"; }
bad() { say "FAIL $*"; }
notrun() { say "NOT RUN $*"; }

# C1 (security/test-integrity review): leg-completeness accounting. Each leg
# declares how many checks it emits; the deltas are sampled at the stage
# boundaries and any short leg, or a g34-* check emitted zero/multiple times,
# becomes a FAIL at the end. Problems are collected and emitted AFTER the
# observed total is taken, so the guard's own FAIL lines cannot inflate the
# expected-total assertion. An aborted stage must never leave a short green run.
check_count() { grep -cE '^(ok|FAIL|NOT RUN) ' "$ART/checks.txt" 2>/dev/null || true; }
COMPLETENESS_PROBLEMS=""
completeness_problem() { COMPLETENESS_PROBLEMS="${COMPLETENESS_PROBLEMS}${1}"$'\n'; }
ADOPTION_RAN=0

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
    [ -d "$PACT_HOME/teams" ] && cp -R "$PACT_HOME/teams" "$OUT/teams" 2>/dev/null
  fi
  if [ "${PACT_DURABILITY_LANE_KEEP:-}" = "1" ]; then
    echo "durability-lane: kept $WORK" >&2
  else
    rm -rf "$WORK"
  fi
  exit "$rc"
}
trap cleanup EXIT

# Snapshot the live structures this lane must not change. Structural identity,
# not a content digest: the PATH SET is the failure surface for the journal/task
# stores, because another teammate legitimately appends to a live journal while
# the lane runs (a content hash would false-fail). Content digests are recorded
# only so the comparison can report an informational delta line. PROJECT MEMORY
# is the exception (S2): it is compared by present/absent sentinel + digest,
# because the lane must never rewrite it. No external tool is trusted: shasum is
# a Perl utility a minimal runner need not have, and a bare find over a missing
# directory fails under set -o pipefail.
live_state_snapshot() {
  "$PYTHON" - "$HOME" "$2" > "$1" <<'PYSNAP'
import hashlib
import json
import os
import sys

home, project_memory_dir = sys.argv[1:3]
snapshot = {'journals': {}, 'tasks': {}, 'tasks_present': False, 'memory_db': None,
            'project_memory': {'memory': 'absent', 'lock': 'absent'}}


def digest_of(path):
    hasher = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b''):
            hasher.update(chunk)
    return hasher.hexdigest()


def state_of(path):
    """Present/absent sentinel: 'absent', or the sha256 of a present file."""
    if not os.path.isfile(path):
        return 'absent'
    hasher = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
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
    # Security review S2: the live project-memory pair is part of the isolation
    # surface (the G-38 class). A present/absent sentinel per path plus a digest
    # for a present file.
    snapshot['project_memory'] = {
        'memory': state_of(os.path.join(project_memory_dir, 'CLAUDE.md')),
        'lock': state_of(os.path.join(project_memory_dir, '.CLAUDE.md.lock')),
    }
except OSError as exc:
    print('durability-lane: cannot snapshot the live state: %s' % exc, file=sys.stderr)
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
    print('durability-lane: command timed out after %s seconds' % seconds, file=sys.stderr)
    rc = 124
sys.exit(rc)
PYLIMIT
}

# The check program. One file, staged: 'injection' reads the run-1 evidence,
# 'recovery' reads run 2, 'replay' reads run 3; facts.json carries the evidence
# between stages so each check compares against what the leg actually observed.
cat > "$ART/g34.py" <<'PYG34'
import glob
import hashlib
import json
import os
import sys
import time


def emit(checks, line):
    print(line)
    with open(checks, 'a') as handle:
        handle.write(line + '\n')


def ok(checks, name, detail=''):
    emit(checks, 'ok   ' + name + ((' -- ' + detail) if detail else ''))


def bad(checks, name, detail=''):
    emit(checks, 'FAIL ' + name + ((' -- ' + detail) if detail else ''))


def notrun(checks, name, detail=''):
    emit(checks, 'NOT RUN ' + name + ((' -- ' + detail) if detail else ''))


def sha256_of(path):
    hasher = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b''):
            hasher.update(chunk)
    return hasher.hexdigest()


def read_json(path):
    try:
        with open(path) as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def completed_mirrors(state):
    found = []
    for path in sorted(glob.glob(os.path.join(state, 'tasks', 'session-*', 'task-*.json'))):
        data = read_json(path)
        if not isinstance(data, dict):
            continue
        metadata = data.get('metadata') if isinstance(data.get('metadata'), dict) else {}
        handoff = metadata.get('handoff') if isinstance(metadata.get('handoff'), dict) else {}
        if data.get('status') == 'completed' and handoff and data.get('owner'):
            found.append((path, data))
    return found


def journals(state):
    return sorted(glob.glob(os.path.join(state, 'pact-sessions', '*', '*', 'session-journal.jsonl')))


def events(state, kind, task_id):
    rows = []
    for path in journals(state):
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
            if event.get('type') == kind and (not task_id or str(event.get('task_id')) == task_id):
                rows.append((path, event))
    return rows


def markers(state, team, task_id):
    found = []
    pattern = os.path.join(state, 'teams', '*', '.agent_handoff_emitted', task_id + '-*')
    for path in sorted(glob.glob(pattern)):
        found.append(os.path.basename(path))
    return found


def context_files(state):
    return sorted(glob.glob(os.path.join(state, 'pact-sessions', '*', '*', 'pact-session-context.json')))


def lead_context(state, team):
    fallback = None
    for path in context_files(state):
        data = read_json(path)
        if not isinstance(data, dict):
            continue
        if fallback is None:
            fallback = (path, data)
        if str(data.get('team_name') or '') == team:
            return path, data
    return fallback if fallback else (None, None)


def mirror_record(path, data):
    metadata = data.get('metadata') if isinstance(data.get('metadata'), dict) else {}
    try:
        mtime_ns = int(os.stat(path).st_mtime_ns)
    except OSError:
        mtime_ns = 0
    return {
        'path': path,
        'status': str(data.get('status') or ''),
        'revision': data.get('revision'),
        'owner': str(data.get('owner') or ''),
        'sha256': sha256_of(path),
        'mtime_ns': mtime_ns,
        'handoff': metadata.get('handoff') if isinstance(metadata.get('handoff'), dict) else {},
        'metadata_keys': sorted(metadata.keys()),
    }


def tail(path, limit=400):
    try:
        with open(path, errors='replace') as handle:
            text = handle.read()
    except OSError:
        return '<absent>'
    return ' '.join(text.split())[-limit:]


def session_start_rows(state, team):
    rows = []
    for path, event in events(state, 'session_start', ''):
        if str(event.get('team') or '') == team:
            rows.append((path, event))
    return rows


def worker_invocations(art):
    """The wrapper's own invocation log: the injection evidence DSH does not emit.

    Headless --json run stdout carries only the run-event stream and the
    bridge's logger warnings are not on stderr, so the lane records each
    wrapper invocation itself ('fail' while the flag exists, 'exec' otherwise).
    """
    counts = {'fail': 0, 'exec': 0}
    lines = []
    try:
        with open(os.path.join(art, 'worker-invocations.log'), errors='replace') as handle:
            lines = [line.strip() for line in handle if line.strip()]
    except OSError:
        return counts, lines
    for line in lines:
        if line.startswith('fail '):
            counts['fail'] += 1
        elif line.startswith('exec '):
            counts['exec'] += 1
    return counts, lines


def run1_session_id(art):
    """The run-1 lead session id from DSH's own --json session event.

    The spec assumed the hook-written pact-session-context.json, but under the
    injection NO vendored hook runs at all, so that file never exists after run
    1. The DSH session event is the primary source; the context file is the
    fallback for a run where the worker did come up.
    """
    try:
        with open(os.path.join(art, 'run1.jsonl'), errors='replace') as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if event.get('type') == 'session' and event.get('sessionId'):
                    return str(event['sessionId'])
    except OSError:
        pass
    return ''


def normalize_session_id(value):
    """DSH ids are 'session-<uuid>'; the context file records the bare uuid."""
    value = str(value or '')
    if value and not value.startswith('session-'):
        return 'session-' + value
    return value


def stage_injection(art, state):
    checks = os.path.join(art, 'checks.txt')
    mirrors = completed_mirrors(state)
    if not mirrors:
        bad(checks, 'g34-injection-observed',
            'no completed mirrored task with a non-empty metadata.handoff and an owner under %s/tasks' % state)
        return 3
    path, data = mirrors[0]
    team = os.path.basename(os.path.dirname(path))
    record = mirror_record(path, data)
    task_id = str(data.get('id') or '')
    rows = events(state, 'agent_handoff', task_id)
    snapshots = events(state, 'task_metadata_snapshot', task_id)
    marker_names = markers(state, team, task_id)
    err_text = tail(os.path.join(art, 'run1.err'), 2000)
    counts, invocation_lines = worker_invocations(art)
    evidence = [line for line in invocation_lines if line.startswith('fail ')]
    problems = []
    if len(rows) != 0:
        problems.append('%d agent_handoff row(s) already present for %s: the injection did not take, '
                        'the rest of the leg would be vacuous' % (len(rows), task_id))
    if marker_names:
        problems.append('marker(s) already present for %s: %s' % (task_id, ', '.join(marker_names)))
    if not evidence:
        problems.append('the worker wrapper recorded no fail invocation (log: %r); DSH stderr tail: %r'
                        % (invocation_lines[-3:] or 'absent', err_text or '<empty>'))
    context_path, context = lead_context(state, team)
    lead_id = normalize_session_id(run1_session_id(art)
                                   or (context or {}).get('session_id') or '')
    facts = {
        'task_id': task_id,
        'team': team,
        'mirror': record,
        'journal': {'handoff_rows': len(rows), 'snapshot_rows': len(snapshots)},
        'markers': marker_names,
        'lead': {'context': context_path, 'session_id': lead_id},
        'run1': {'wrapper_invocations': counts,
                 'injection_evidence': evidence,
                 'err_tail': err_text},
    }
    with open(os.path.join(art, 'facts.json'), 'w') as handle:
        json.dump(facts, handle, indent=2, sort_keys=True)
    if problems:
        bad(checks, 'g34-injection-observed', '; '.join(problems))
        return 1
    ok(checks, 'g34-injection-observed',
       'mirror %s status=%s owner=%s handoff=%s; agent_handoff rows=0; markers=0; '
       'wrapper failures=%d (%s)' % (
           os.path.basename(path), record['status'], record['owner'],
           sorted(record['handoff'].keys()), counts['fail'], evidence[-1]))
    return 0


def load_facts(art):
    data = read_json(os.path.join(art, 'facts.json'))
    return data if isinstance(data, dict) else {}


def stage_recovery(art, state):
    checks = os.path.join(art, 'checks.txt')
    facts = load_facts(art)
    task_id = str(facts.get('task_id') or '')
    team = str(facts.get('team') or '')
    expected = facts.get('mirror') or {}
    rows = events(state, 'agent_handoff', task_id)
    snapshots = events(state, 'task_metadata_snapshot', task_id)
    marker_names = markers(state, team, task_id)
    mirrors = completed_mirrors(state)
    current = mirror_record(mirrors[0][0], mirrors[0][1]) if mirrors else None
    lead_id = str((facts.get('lead') or {}).get('session_id') or '')
    lead_uuid = lead_id[len('session-'):] if lead_id.startswith('session-') else lead_id
    err_text = tail(os.path.join(art, 'run2.err'), 600)
    settle = read_json(os.path.join(art, 'settle2.json')) or {}
    # backfillTaskMirror rewrites the mirror for every board task it sees
    # (claimCompletion writes unconditionally), so a changed mirror mtime at the
    # first adoption proves the board list WAS read and the task WAS present.
    # An unchanged mtime means the manager branch did not see the task at all.
    mirror_rewritten = bool(current and expected
                            and current['mtime_ns'] != expected.get('mtime_ns'))
    starts = session_start_rows(state, team)
    context_now = None
    for path in context_files(state):
        data = read_json(path) or {}
        if str(data.get('team_name') or '') == team:
            context_now = path
            break
    evidence = ('bounded settle %.1fs -> %d row(s), %d marker(s); backfill ledger rewrite=%s; '
                'resume session_start row(s)=%d; session context present=%s; run2.err tail: %s'
                % (float(settle.get('seconds') or 0.0), len(rows), len(marker_names),
                   'yes' if mirror_rewritten else 'no', len(starts),
                   'yes' if context_now else 'no', err_text or '<empty>'))

    if not rows:
        bad(checks, 'g34-adoption-trigger',
            'adoption did not reconcile: agent/created may not fire on --session-id adoption '
            '(dsh-agent/src/index.ts:564; current bridge: adapters/dsh/index.js lead agent/created '
            '-> backfillTaskMirror); evidence: %s' % evidence)
    elif len(rows) > 1:
        bad(checks, 'g34-adoption-trigger',
            '%d agent_handoff rows after adoption (expected exactly 1): %r'
            % (len(rows), [os.path.basename(path) for path, _ in rows]))
    else:
        ok(checks, 'g34-adoption-trigger',
           'the adoption re-dispatched the completed-with-handoff task: one agent_handoff row in %s'
           % os.path.dirname(rows[0][0]))

    problems = []
    if len(rows) != 1:
        problems.append('%d agent_handoff row(s) for %s (expected exactly 1 in the lead session dir)'
                        % (len(rows), task_id))
    else:
        row_path, row = rows[0]
        if lead_uuid and os.path.basename(os.path.dirname(row_path)) != lead_uuid:
            problems.append('row journal %s is not the lead session dir (lead session %s)'
                            % (os.path.dirname(row_path), lead_uuid))
        if str(row.get('team') or '') != team:
            problems.append('row team=%r but the task store is %r' % (row.get('team'), team))
        if str(row.get('agent') or '') != str(expected.get('owner') or ''):
            problems.append('row agent=%r but the mirror owner is %r'
                            % (row.get('agent'), expected.get('owner')))
        if row.get('handoff') != expected.get('handoff'):
            problems.append("row handoff content does not equal the mirror's metadata.handoff")
    if len(marker_names) != 1:
        problems.append('%d marker(s) in the team marker namespace (expected exactly 1)' % len(marker_names))
    if current is None:
        problems.append('the completed mirror disappeared')
    else:
        if current['status'] != expected.get('status'):
            problems.append('mirror status changed %r -> %r' % (expected.get('status'), current['status']))
        if current['revision'] != expected.get('revision'):
            problems.append('mirror revision changed %r -> %r' % (expected.get('revision'), current['revision']))
        if current['sha256'] != expected.get('sha256'):
            problems.append('mirror sha256 changed %s -> %s' % (expected.get('sha256'), current['sha256']))
    facts['run2'] = {
        'handoff_rows': len(rows),
        'snapshot_rows': len(snapshots),
        'markers': marker_names,
        'settle': settle,
        'backfill_ledger_rewrite': mirror_rewritten,
        'resume_session_starts': len(starts),
        'session_context_present': bool(context_now),
        'mirror_sha256': current['sha256'] if current else None,
        'mirror_revision': current['revision'] if current else None,
        'mirror_mtime_ns': current['mtime_ns'] if current else None,
    }
    with open(os.path.join(art, 'facts.json'), 'w') as handle:
        json.dump(facts, handle, indent=2, sort_keys=True)
    if problems:
        bad(checks, 'g34-recovered-on-adoption', '; '.join(problems))
        return 1
    ok(checks, 'g34-recovered-on-adoption',
       'exactly one agent_handoff row in %s, handoff equals the mirror, one marker, '
       'mirror status=%s revision=%r sha256=%s unchanged; the fire-and-forget dispatch '
       'landed %.1fs after the adopting process exited' % (
           os.path.dirname(rows[0][0]), current['status'], current['revision'],
           current['sha256'][:16], float(settle.get('seconds') or 0.0)))
    return 0


def stage_replay(art, state):
    checks = os.path.join(art, 'checks.txt')
    facts = load_facts(art)
    task_id = str(facts.get('task_id') or '')
    team = str(facts.get('team') or '')
    expected = facts.get('mirror') or {}
    run2 = facts.get('run2') or {}
    rows = events(state, 'agent_handoff', task_id)
    snapshots = events(state, 'task_metadata_snapshot', task_id)
    marker_names = markers(state, team, task_id)
    mirrors = completed_mirrors(state)
    current = mirror_record(mirrors[0][0], mirrors[0][1]) if mirrors else None
    # Positive replay witness (cold review OQ1): 1/1/1 alone cannot distinguish a
    # SUPPRESSED re-dispatch from NO re-dispatch at all. Run 3's activation must
    # therefore show (a) the awaited session.start row for the lead team -- the
    # SessionStart hook ran, so the deferred dispatch was fired only after it --
    # and (b) the backfill mirror rewrite (claimCompletion ran for the completed
    # task, so a re-dispatch was actually attempted). Together with 1/1/1 that
    # proves the content-keyed marker suppressed an attempted replay.
    starts = session_start_rows(state, team)
    starts_after_run2 = int(run2.get('resume_session_starts') or 0)
    replay_backfill_rewrite = bool(
        current is not None
        and run2.get('mirror_mtime_ns') is not None
        and current['mtime_ns'] != run2.get('mirror_mtime_ns'))
    replay_session_start_row = len(starts) == starts_after_run2 + 1
    problems = []
    if not replay_backfill_rewrite:
        problems.append(
            'the run-3 activation left no backfill mirror rewrite (mirror mtime unchanged since '
            'run 2): the replay evidence is missing, so 1/1/1 could be an ABSENT re-dispatch '
            'rather than a suppressed one')
    if not replay_session_start_row:
        problems.append(
            'the run-3 activation did not add exactly one awaited session.start row for %s '
            '(rows %d -> %d): the replay evidence is missing, so 1/1/1 could be an ABSENT '
            're-dispatch rather than a suppressed one'
            % (team, starts_after_run2, len(starts)))
    if int(run2.get('handoff_rows') or 0) == 0:
        problems.append(
            'the replay could not be exercised: run 2 emitted nothing (see '
            'g34-recovered-on-adoption), so the %d row(s)/%d marker(s)/%d snapshot(s) after run 3 '
            'are the FIRST emit, not a suppressed replay; the second adoption recovered instead of '
            'the first, so the duplicate-suppression claim has no witness'
            % (len(rows), len(marker_names), len(snapshots)))
    elif len(rows) != 1 or len(rows) != int(run2.get('handoff_rows') or -1):
        problems.append('%d agent_handoff row(s) after the second adoption; run 2 observed %r '
                        '(the content-keyed marker must suppress the replay)'
                        % (len(rows), run2.get('handoff_rows')))
    if len(marker_names) != 1 or len(marker_names) != len(run2.get('markers') or []):
        problems.append('%d marker(s) after the second adoption; run 2 observed %r'
                        % (len(marker_names), run2.get('markers')))
    if len(snapshots) != 1:
        problems.append(
            'task_metadata_snapshot count is %d after the second activation re-dispatch; the design '
            'requires exactly one (the snapshot has its own content-keyed namespace, '
            'task_metadata_snapshot.py) -- this leg answers the open question with %d, so the '
            'replay is NOT fully suppressed' % (len(snapshots), len(snapshots)))
    elif len(snapshots) != int(run2.get('snapshot_rows') or -1):
        problems.append('task_metadata_snapshot count changed %r -> %d across the replay'
                        % (run2.get('snapshot_rows'), len(snapshots)))
    if current is None:
        problems.append('the completed mirror disappeared after the replay')
    elif current['sha256'] != expected.get('sha256'):
        problems.append('mirror sha256 changed %s -> %s across the replay'
                        % (expected.get('sha256'), current['sha256']))
    facts['run3'] = {
        'handoff_rows': len(rows),
        'snapshot_rows': len(snapshots),
        'markers': marker_names,
        'mirror_sha256': current['sha256'] if current else None,
        'mirror_mtime_ns': current['mtime_ns'] if current else None,
        'replay_backfill_rewrite': replay_backfill_rewrite,
        'resume_session_starts': len(starts),
        'replay_session_start_row': replay_session_start_row,
    }
    with open(os.path.join(art, 'facts.json'), 'w') as handle:
        json.dump(facts, handle, indent=2, sort_keys=True)
    if problems:
        bad(checks, 'g34-replay-suppressed', '; '.join(problems))
        return 1
    ok(checks, 'g34-replay-suppressed',
       'second adoption changed nothing: agent_handoff rows=1, markers=1, '
       'task_metadata_snapshot=1; run-3 activation witnessed (session.start rows %d->%d, '
       'backfill mirror rewrite=yes), so 1/1/1 is a SUPPRESSED replay, not an absent one '
       '(the open question: a second activation re-dispatch does NOT duplicate the snapshot '
       'through its own namespace); mirror sha256=%s unchanged' % (
           starts_after_run2, len(starts), current['sha256'][:16] if current else '<missing>'))
    return 0


def stage_prerequisite(art, reason):
    checks = os.path.join(art, 'checks.txt')
    for name in ('g34-adoption-trigger', 'g34-recovered-on-adoption', 'g34-replay-suppressed'):
        notrun(checks, name,
               'G-34 NOT RUN prerequisite: %s; the adoption runs are the only way to observe '
               'recovery and replay suppression, so no claim is made' % reason)
    return 0


def stage_settle(art, state, deadline_s):
    """Wait, bounded, for the fire-and-forget recovery dispatch to land.

    Design section 7: the completion dispatch is fire-and-forget, and the
    activation reconciliation re-dispatch inherits that. A headless adopting run
    can therefore exit before the hook write completes, so the lane cannot judge
    the run-2 state by sampling the instant the process exits. It settles to a
    bounded deadline instead, and the engine's own dispatch (from run 2's
    activation) is the only possible writer while no run is active.
    """
    facts = load_facts(art)
    task_id = str(facts.get('task_id') or '')
    team = str(facts.get('team') or '')
    start = time.monotonic()
    deadline = start + deadline_s
    while True:
        rows = events(state, 'agent_handoff', task_id)
        marker_names = markers(state, team, task_id)
        waited = time.monotonic() - start
        reached = bool(rows) and len(marker_names) >= 1
        if reached or time.monotonic() >= deadline:
            summary = {
                'seconds': round(waited, 2),
                'handoff_rows': len(rows),
                'markers': len(marker_names),
                'reached': reached,
            }
            with open(os.path.join(art, 'settle2.json'), 'w') as handle:
                json.dump(summary, handle, indent=2, sort_keys=True)
            print(('SETTLE-PASS' if reached else 'SETTLE-TIMEOUT')
                  + ': waited %.1fs agent_handoff_rows=%d markers=%d'
                  % (waited, len(rows), len(marker_names)))
            return 0 if reached else 1
        time.sleep(0.5)


STAGES = {
    'injection': stage_injection,
    'recovery': stage_recovery,
    'replay': stage_replay,
}


def main():
    if len(sys.argv) < 4:
        print('usage: g34.py <injection|recovery|replay|prerequisite> ART STATE [REASON]', file=sys.stderr)
        return 2
    stage, art, state = sys.argv[1:4]
    if stage == 'prerequisite':
        return stage_prerequisite(art, sys.argv[4] if len(sys.argv) > 4 else 'absent')
    if stage == 'settle':
        return stage_settle(art, state, float(sys.argv[4]) if len(sys.argv) > 4 else 25.0)
    handler = STAGES.get(stage)
    if handler is None:
        print('unknown stage %r' % stage, file=sys.stderr)
        return 2
    return handler(art, state)


if __name__ == '__main__':
    sys.exit(main())
PYG34

echo "durability-lane: scripted-vs-real disclosure"
echo "durability-lane:   REAL     DSH runtime, bridge, vendored hooks, mirrored task file, journal,"
echo "durability-lane:            marker sidecars, harness installer"
echo "durability-lane:   SCRIPTED the model (tools/memory_lane_provider.py decides every tool call;"
echo "durability-lane:            the two adoption runs make zero tool calls)"
echo "durability-lane: throwaway workdir: $WORK"

# --- The worker-interpreter wrapper (the injection) --------------------------
PYTHON_ABS="$(command -v -- "$PYTHON" || true)"
if [ -z "$PYTHON_ABS" ]; then
  echo "durability-lane: cannot resolve the interpreter '$PYTHON'" >&2
  exit 2
fi
WRAPPER="$WORK/worker-interpreter.sh"
cat > "$WRAPPER" <<WRAPPER_EOF
#!/usr/bin/env bash
# The lane's worker interpreter: exits 1 while the flag file exists, so the
# bridge's dispatch evaluation fails exactly where the G-34 race can lose a
# HANDOFF, while the in-process mirror write still lands. Every invocation is
# logged because DSH's own bridge warn is NOT on stderr under headless --json
# (first-run finding), which makes the wrapper log the observable injection
# evidence the g34 checks read.
LOG="$ART/worker-invocations.log"
if [ -e "$WORK/fail-worker" ]; then
  echo "fail \$(date -u +%Y-%m-%dT%H:%M:%SZ) \$*" >> "\$LOG"
  echo "durability-lane: injected worker failure (flag $WORK/fail-worker)" >&2
  exit 1
fi
echo "exec \$(date -u +%Y-%m-%dT%H:%M:%SZ) \$*" >> "\$LOG"
exec "$PYTHON_ABS" "\$@"
WRAPPER_EOF
chmod +x "$WRAPPER"

# --- Pre-flight ---------------------------------------------------------------
if ! live_state_snapshot "$ART/live-state-pre.json" "$ROOT/.claude"; then
  echo "durability-lane: cannot snapshot the pre-run live state (see the stderr line above)" >&2
  bad "isolation-live-state: pre-run live-state snapshot failed"
  exit 1
fi
echo "durability-lane: live-state pre snapshot $ART/live-state-pre.json"

# Capture the help text first: "dsh --help | grep -q" kills dsh with SIGPIPE
# under pipefail, which made the first lane run report a supported flag as absent.
DSH_HELP="$("$DSH" headless --help 2>&1 || true)"
case "$DSH_HELP" in
  *--session-id*)
    HAVE_SESSION_ID=1
    echo "durability-lane: dsh headless advertises --session-id"
    ;;
  *)
    echo "durability-lane: dsh headless does NOT advertise --session-id (adoption runs will be honest NOT RUN)" >&2
    ;;
esac

if ! ( cd "$SCRATCH" && git init -q && git -c user.email=lane@example.invalid -c user.name=lane commit -q --allow-empty -m init ); then
  echo "durability-lane: cannot initialise the scratch repo at $SCRATCH" >&2
  bad "scratch-repo: git init/commit failed"
  exit 1
fi

# --- Install with the wrapper pinned as the profile's worker interpreter -----
# The spec's P1 reference (install/dsh.py:191) says the installer writes
# "python: <interpreter>" into the throwaway profile; in this tree the pin is
# rendered into profiles/<name>/cordis.patch.yml by install/modes.py, and the
# 'pact install' CLI exposes no interpreter option. Calling the shipped
# installer function with interpreter= is the same install the CLI performs,
# with the one argument the CLI cannot pass.
echo "durability-lane: installing profile $PROFILE from this checkout (worker interpreter = wrapper)"
if ! ( cd "$ROOT" && PYTHONPATH="$ROOT/python/src" "$PYTHON" - "$WRAPPER" "$PROFILE" "$DSH_HOME" "$DSH" <<'PYINSTALL'
import sys
from pathlib import Path
from pact_harness.install.dsh import install_dsh

wrapper, profile, dsh_home, cli = sys.argv[1:5]
result = install_dsh(profile=profile, dsh_home=Path(dsh_home), cli=cli, interpreter=wrapper)
print('profile dir:', result.profile_dir)
print('patch      :', result.patch_path)
for note in result.notes:
    print('note       :', note)
PYINSTALL
) >"$ART/install.log" 2>&1; then
  bad "profile-install: pact_harness install_dsh failed (see install.log)"
  tail -20 "$ART/install.log" >&2
  exit 1
fi
INSTALLED=1
ok "profile-install: $PROFILE installed under $DSH_HOME with the worker interpreter pinned"

# --- Pure shadow for the throwaway deployment --------------------------------
# An install enforces two gates by default (P2), and P5 turns an unreachable
# harness into a deny whenever any gate enforces -- which blocks run 1 at
# agent/pre-step before the mirror exists. The spec's scenario is the pure-shadow
# one, so switch the two default enforced gates to shadow through the product's
# per-gate table (the deployment config 'pact mode' exists to edit) and verify
# that the mode writer preserved the interpreter pin (it is designed to).
echo "durability-lane: switching the two default enforced gates to shadow (throwaway profile)"
if ! ( cd "$ROOT" && PYTHONPATH="$ROOT/python/src" "$PYTHON" -m pact_harness.cli mode \
      --profile "$PROFILE" --dsh-home "$DSH_HOME" \
      --gate merge_guard_pre=shadow --gate git_commit_check=shadow ) >"$ART/mode.log" 2>&1; then
  echo "durability-lane: pact mode failed (see mode.log)" >&2
  bad "profile-pure-shadow: pact mode refused the shadow switch (see mode.log)"
  exit 1
fi

PATCH_FILE="$DSH_HOME/profiles/$PROFILE/cordis.patch.yml"
if "$PYTHON" - "$PATCH_FILE" "$WRAPPER" "$ART/checks.txt" <<'PYPIN'
import sys
from pathlib import Path

from pact_harness.install.modes import parse_profile_table

patch, wrapper, checks_path = sys.argv[1:4]


def emit(line):
    print(line)
    with open(checks_path, 'a') as handle:
        handle.write(line + '\n')


try:
    block = parse_profile_table(Path(patch).read_text(encoding='utf-8'))
except Exception as exc:
    block = None
    print('cannot parse %s: %s' % (patch, exc), file=sys.stderr)

if block is None:
    emit('FAIL worker-interpreter-pinned -- no readable managed block in %s' % patch)
    emit('FAIL profile-pure-shadow -- no readable managed block in %s' % patch)
    raise SystemExit(1)

pin_ok = block.interpreter == wrapper
shadow_ok = (
    block.mode == 'shadow'
    and not any(mode == 'enforce' for mode in block.gates.values())
    # modeOf() resolves a per-gate entry first, then enforceGates membership
    # under a shadow global mode, so both default enforced gates need an
    # explicit shadow entry for nothing to resolve to enforce.
    and all(block.gates.get(gate) == 'shadow'
            for gate in ('merge_guard_pre', 'git_commit_check'))
)

if pin_ok:
    emit('ok   worker-interpreter-pinned -- the profile spawns its harness worker with the '
         'flag-toggled wrapper: %s' % block.interpreter)
else:
    emit('FAIL worker-interpreter-pinned -- the profile interpreter is %r, not the lane wrapper %r'
         % (block.interpreter, wrapper))

if shadow_ok:
    emit('ok   profile-pure-shadow -- mode=shadow gates=%r enforceGates=%r: no gate enforces, so an '
         'unreachable harness is a notify (the spec assumes this fail-open)'
         % (dict(block.gates), list(block.enforce_gates)))
else:
    emit('FAIL profile-pure-shadow -- mode=%r gates=%r enforceGates=%r: an enforcing gate would deny '
         'at agent/pre-step while the worker is unavailable, blocking run 1 before the mirror'
         % (block.mode, dict(block.gates), list(block.enforce_gates)))

raise SystemExit(0 if (pin_ok and shadow_ok) else 1)
PYPIN
then
  :
else
  echo "durability-lane: refusing to run a vacuous injection (worker pin or pure-shadow check failed)" >&2
  exit 1
fi

# --- The scripted provider ----------------------------------------------------
if ! PORT="$("$PYTHON" - <<'PYPORT'
import socket
sock = socket.socket()
sock.bind(('127.0.0.1', 0))
print(sock.getsockname()[1])
sock.close()
PYPORT
)"; then
  echo "durability-lane: cannot allocate a local port for the scripted provider" >&2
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

# --- Leg accounting: install/preflight (profile-install, worker pin, pure
# shadow, provider start = 4 checks). A stage that dies before emitting leaves
# a short leg; the guard turns that into a completeness FAIL.
LEG_INSTALL_CHECKS="$(check_count)"
if [ "$LEG_INSTALL_CHECKS" -ne 4 ]; then
  completeness_problem "leg-completeness: install/preflight leg emitted $LEG_INSTALL_CHECKS of 4 checks (aborted mid-phase)"
fi
LEG_RUN1_BEFORE="$LEG_INSTALL_CHECKS"

# --- Run 1: inject the worker failure ----------------------------------------
touch "$WORK/fail-worker"
echo "durability-lane: run 1 (injection) -- $DSH --profile $PROFILE --json"
RUN1_START=$(date +%s)
set +e
( cd "$SCRATCH" && CLAUDE_CONFIG_DIR= CLAUDE_PROJECT_DIR="$SCRATCH" \
    DEEPSEEK_API_KEY=mock-key DEEPSEEK_BASE_URL="http://127.0.0.1:$PORT" \
    run_limited 420 "$DSH" --profile "$PROFILE" --json \
    "PACT-DURABILITY-LANE:lead Run the G-34 durability scenario now." \
    >"$ART/run1.jsonl" 2>"$ART/run1.err" )
LANE_RC=$?
set -e
RUN1_END=$(date +%s)
if [ "$LANE_RC" -eq 0 ]; then
  ok "dsh-run:run1  dsh exited 0 in $((RUN1_END - RUN1_START))s (injection on)"
else
  bad "dsh-run:run1  dsh exited $LANE_RC in $((RUN1_END - RUN1_START))s (see run1.err)"
fi

"$PYTHON" "$ART/g34.py" injection "$ART" "$PACT_HOME" || INJECTION_RC=$?
if [ "$INJECTION_RC" -eq 3 ]; then
  echo "durability-lane: the injection produced no completed mirror; the adoption runs would be vacuous" >&2
fi
LEG_RUN1_AFTER="$(check_count)"
LEG_RUN1_DELTA=$((LEG_RUN1_AFTER - LEG_RUN1_BEFORE))
if [ "$LEG_RUN1_DELTA" -ne 2 ]; then
  completeness_problem "leg-completeness: run-1 leg emitted $LEG_RUN1_DELTA of 2 checks (aborted mid-phase)"
fi
LEG_ADOPTION_BEFORE="$LEG_RUN1_AFTER"

# --- Runs 2-3: adoption recovery and replay suppression ----------------------
FACTS="$ART/facts.json"
if [ "$HAVE_SESSION_ID" != "1" ]; then
  "$PYTHON" "$ART/g34.py" prerequisite "$ART" "$PACT_HOME" \
    'the pinned DSH lacks --session-id' || true
else
  LEAD_ID="$("$PYTHON" - "$FACTS" <<'PYLEADID'
import json
import sys

try:
    with open(sys.argv[1]) as handle:
        facts = json.load(handle)
except (OSError, ValueError):
    raise SystemExit(0)
lead = facts.get('lead') or {}
print(str(lead.get('session_id') or ''))
PYLEADID
)"
  if [ -z "$LEAD_ID" ]; then
    "$PYTHON" "$ART/g34.py" prerequisite "$ART" "$PACT_HOME" \
      'the run-1 lead session id could not be parsed from the context file' || true
  else
    echo "durability-lane: run 1 lead session id: $LEAD_ID"
    ADOPTION_RAN=1
    rm -f "$WORK/fail-worker"
    echo "durability-lane: run 2 (recovery) -- adopt $LEAD_ID, worker healthy"
    RUN2_START=$(date +%s)
    set +e
    ( cd "$SCRATCH" && CLAUDE_CONFIG_DIR= CLAUDE_PROJECT_DIR="$SCRATCH" \
        DEEPSEEK_API_KEY=mock-key DEEPSEEK_BASE_URL="http://127.0.0.1:$PORT" \
        run_limited 420 "$DSH" --profile "$PROFILE" --session-id "$LEAD_ID" --json \
        "PACT-DURABILITY-LANE:resume-2 Adopt the session. The reconciliation runs at activation; make no tool calls." \
        >"$ART/run2.jsonl" 2>"$ART/run2.err" )
    LANE_RC=$?
    set -e
    RUN2_END=$(date +%s)
    if [ "$LANE_RC" -eq 0 ]; then
      ok "dsh-run:run2  dsh exited 0 in $((RUN2_END - RUN2_START))s"
    else
      bad "dsh-run:run2  dsh exited $LANE_RC in $((RUN2_END - RUN2_START))s (see run2.err)"
    fi
    echo "durability-lane: settling the run-2 fire-and-forget dispatch (bounded 25s)"
    "$PYTHON" "$ART/g34.py" settle "$ART" "$PACT_HOME" 25 || true
    "$PYTHON" "$ART/g34.py" recovery "$ART" "$PACT_HOME" || true

    echo "durability-lane: run 3 (duplicate proof) -- adopt $LEAD_ID again"
    RUN3_START=$(date +%s)
    set +e
    ( cd "$SCRATCH" && CLAUDE_CONFIG_DIR= CLAUDE_PROJECT_DIR="$SCRATCH" \
        DEEPSEEK_API_KEY=mock-key DEEPSEEK_BASE_URL="http://127.0.0.1:$PORT" \
        run_limited 420 "$DSH" --profile "$PROFILE" --session-id "$LEAD_ID" --json \
        "PACT-DURABILITY-LANE:resume-3 Adopt the session again. The replay must be suppressed; make no tool calls." \
        >"$ART/run3.jsonl" 2>"$ART/run3.err" )
    LANE_RC=$?
    set -e
    RUN3_END=$(date +%s)
    if [ "$LANE_RC" -eq 0 ]; then
      ok "dsh-run:run3  dsh exited 0 in $((RUN3_END - RUN3_START))s"
    else
      bad "dsh-run:run3  dsh exited $LANE_RC in $((RUN3_END - RUN3_START))s (see run3.err)"
    fi
    # The run-3 re-dispatch is fire-and-forget too: give any in-flight duplicate
    # a bounded grace before counting, so a suppression failure cannot hide
    # behind a process that exited first.
    echo "durability-lane: giving the run-3 re-dispatch a 10s grace before counting"
    sleep 10
    if [ "${PACT_DURABILITY_LANE_ABORT_STAGE:-}" = "replay" ]; then
      # Self-test seam (C1): the review's crash receipt was stage_replay raising
      # before it emits. Skipping the emission here proves the completeness guard
      # turns a short leg into a FAIL instead of a short green run.
      echo "durability-lane: SELF-TEST: aborting before the replay stage emits (PACT_DURABILITY_LANE_ABORT_STAGE=replay)" >&2
    else
      "$PYTHON" "$ART/g34.py" replay "$ART" "$PACT_HOME" || true
    fi
  fi
fi

# --- Leg accounting: adoption block (run 2 + recovery = 3, run 3 + replay = 2)
# or the honest prerequisite path (three NOT RUN lines).
LEG_ADOPTION_AFTER="$(check_count)"
LEG_ADOPTION_DELTA=$((LEG_ADOPTION_AFTER - LEG_ADOPTION_BEFORE))
if [ "$ADOPTION_RAN" = "1" ]; then
  ADOPTION_EXPECTED=5
  ADOPTION_LABEL="adoption legs (run 2 + run 3)"
else
  ADOPTION_EXPECTED=3
  ADOPTION_LABEL="adoption prerequisites (honest NOT RUN)"
fi
if [ "$LEG_ADOPTION_DELTA" -ne "$ADOPTION_EXPECTED" ]; then
  completeness_problem "leg-completeness: $ADOPTION_LABEL emitted $LEG_ADOPTION_DELTA of $ADOPTION_EXPECTED checks (aborted mid-phase)"
fi

# --- Marker listing and mirror snapshots for the artifact set ----------------
if [ -d "$PACT_HOME/teams" ]; then
  find "$PACT_HOME/teams" -path '*/.agent_handoff_emitted/*' -type f -exec basename {} \; 2>/dev/null \
    | sort > "$ART/markers.txt" || true
fi
if [ -f "$ART/facts.json" ]; then
  "$PYTHON" - "$ART/facts.json" > "$ART/mirror-snapshots.txt" 2>&1 <<'PYMIRROR'
import json
import sys

with open(sys.argv[1]) as handle:
    facts = json.load(handle)
print('task_id:', facts.get('task_id'))
print('team   :', facts.get('team'))
print('run1   :', json.dumps(facts.get('mirror'), sort_keys=True))
print('run2   :', json.dumps(facts.get('run2'), sort_keys=True))
print('run3   :', json.dumps(facts.get('run3'), sort_keys=True))
PYMIRROR
fi

# --- Isolation: live path SETS must not change; content deltas are info ------
LEG_ISOLATION_BEFORE="$(check_count)"
if ! live_state_snapshot "$ART/live-state-post.json" "$ROOT/.claude"; then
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
    problems.append('the live memory DB changed during the run (%r -> %r)'
                    % (pre.get('memory_db'), post.get('memory_db')))
pre_memory = pre.get('project_memory') or {}
post_memory = post.get('project_memory') or {}
if pre_memory != post_memory:
    problems.append('the live project memory changed during the run (%r -> %r)'
                    % (pre_memory, post_memory))

if problems:
    bad('isolation-live-state', '; '.join(problems)
        + ' (the lane must not add, remove or modify live paths)')
else:
    journals = len(pre.get('journals') or {})
    if pre.get('tasks_present'):
        task_state = '%d pre-existing task file(s) unchanged' % len(pre.get('tasks') or {})
    else:
        task_state = 'no ~/.pact/tasks'
    db_state = 'live memory DB unchanged' if pre.get('memory_db') else 'no live memory DB'
    memory_state = 'present' if post_memory.get('memory') != 'absent' else 'absent'
    lock_state = 'present' if post_memory.get('lock') != 'absent' else 'absent'
    ok('isolation-live-state',
       'structural identity unchanged: %d live journal(s), %s, %s, '
       'live project memory unchanged (CLAUDE.md=%s, lock=%s)'
       % (journals, task_state, db_state, memory_state, lock_state))

for entry in content:
    label, path = entry.split(' ', 1)
    info('live %s content changed during the run (informational; another writer may append): %s'
         % (label, path))
PYCOMPARE
  then
    bad "isolation-live-state: live-state comparison failed (see the stderr line above)"
  fi
fi

# --- Leg-completeness guard (C1) ---------------------------------------------
# Mirrored from state-contract-lane: a leg that aborted before emitting its
# checks, or a g34-* check emitted zero/multiple times, must FAIL the run. The
# observed total is taken BEFORE the guard lines are emitted so the assertion is
# not inflated by its own failures.
LEG_ISOLATION_AFTER="$(check_count)"
LEG_ISOLATION_DELTA=$((LEG_ISOLATION_AFTER - LEG_ISOLATION_BEFORE))
if [ "$LEG_ISOLATION_DELTA" -ne 1 ]; then
  completeness_problem "leg-completeness: isolation leg emitted $LEG_ISOLATION_DELTA of 1 check (aborted mid-phase)"
fi
MAIN_TOTAL="$(check_count)"
if [ "$ADOPTION_RAN" = "1" ]; then
  EXPECTED_TOTAL=12
else
  EXPECTED_TOTAL=10
fi
if [ "$MAIN_TOTAL" -ne "$EXPECTED_TOTAL" ]; then
  completeness_problem "leg-completeness: expected $EXPECTED_TOTAL checks, observed $MAIN_TOTAL (aborted/short leg)"
fi
for g34_check in g34-injection-observed g34-adoption-trigger g34-recovered-on-adoption g34-replay-suppressed; do
  g34_seen="$(grep -cE "^(ok|FAIL|NOT RUN) +${g34_check}( |$)" "$ART/checks.txt" 2>/dev/null || true)"
  g34_seen="${g34_seen:-0}"
  if [ "$g34_seen" -ne 1 ]; then
    completeness_problem "leg-completeness: $g34_check emitted $g34_seen time(s), expected exactly 1"
  fi
done
if [ -n "$COMPLETENESS_PROBLEMS" ]; then
  while IFS= read -r completeness_line; do
    if [ -n "$completeness_line" ]; then
      bad "$completeness_line"
    fi
  done <<< "$COMPLETENESS_PROBLEMS"
fi

FAILS=$(grep -c '^FAIL ' "$ART/checks.txt" || true)
NOTRUNS=$(grep -c '^NOT RUN ' "$ART/checks.txt" || true)
TOTAL=$(grep -cE '^(ok|FAIL|NOT RUN) ' "$ART/checks.txt" || true)
echo
echo "durability-lane: checks"
grep -v '^$' "$ART/checks.txt" || true
echo
echo "durability-lane: $FAILS failed, $NOTRUNS not run, $TOTAL checks total"
echo "durability-lane: artifacts in $OUT"
if [ "$FAILS" -gt 0 ] || [ "$NOTRUNS" -gt 0 ]; then
  echo "durability-lane: FAILED"
  exit 1
fi
echo "durability-lane: OK"
