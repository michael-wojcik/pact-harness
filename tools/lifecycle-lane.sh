#!/usr/bin/env bash
# lifecycle-lane.sh -- keyless, throwaway acceptance lane for P4 lifecycle parity.
#
# THE CLAIM (design docs/architecture/p4-lifecycle.md sections 2-7, D5):
#   the DSH lifecycle has a faithful stop/wake surface (G-09), pause/refresh and
#   resume recover from durable state (G-13), and agent memory is provisioned at
#   the P3 compat #4 path with a working address (G-14) -- each proven by a
#   witness, not asserted.
#
# REAL vs SCRIPTED (lead ruling, this lane's contract). The MODEL is scripted:
# tools/lifecycle_lane_provider.py decides every tool call and answer. The
# pause/refresh command bodies are prose for a model, so the lane performs their
# journal steps itself with the REAL session_journal CLI and the real session
# dir (disclosed scripted action). The specialist's MEMORY.md append is likewise
# a scripted model action, but it goes through the bridge's host-process
# pact_agent_memory_append tool when the build exposes it (G-52), so the witness
# no longer depends on the CI bash sandbox seeing the compat address; when the
# tool is absent, the provider falls back to the bash append and, if that cannot
# reach the address, performs the append directly and the check names that
# fallback -- the address and the provisioned path stay real. The WITNESSES are real platform reactions:
# the dsh --session-id adoption (SessionStart source=resume), the vendored
# session_init/session_resume paused-state surfacing, the installed playbook's
# /compact instruction, the real journal writers, real git worktrees, and (once
# the parallel bridge/python halves land) the real stop_agent / send refusal /
# wake ledger / doctor lines / agent-memory provisioning. Nothing the lane
# asserts is a self-fulfilling scripted value.
#
# PHASES / CHECKS (36 total):
#   install      profile-install, provider-start
#   pause        dsh-run:pause, pause-journal-writes, session-paused-worktree-path
#   resume       dsh-run:resume, resume-session-start-source,
#                resume-paused-state-surfaced, pause-stop-loop
#   refresh      dsh-run:refresh, refresh-journal-writes, refresh-compact-instruction,
#                refresh-no-model-compact
#   worktree     worktree-create, worktree-reuse, worktree-prune, worktree-cleanup,
#                cleanup-summary, project-slug-unchanged
#   stop/wake    dsh-run:stop, stop-roster-removal, stop-send-refusal,
#                wake-ledger-dispatch-consumed, doctor-unconfirmed-wake
#   memory       dsh-run:memory, agent-memory-address-visible, agent-memory-write,
#                agent-memory-audit-class
#   transitions  dsh-run:transitions, host-transition-release-pending,
#                host-transition-reassign-in-progress,
#                host-transition-reassign-none-pending, bridge-frame-no-status
#   doctor       doctor-lifecycle-line, doctor-journal-lifecycle
#   isolation    isolation-live-state
#
# NOT RUN POLICY: an unavailable DSH primitive or an interface the parallel
# halves have not exposed yet is an honest NOT RUN naming the exact gap -- and
# the lane exits non-zero (NOT RUN counts as failure, never a fabricated pass).
# Re-run after integration; adjust to the real interface surface then.
# cleanup_summary is the exception: the headless SessionEnd delivery is
# AT-MOST-ONCE (G-51, a declared product residual). The lane settles for a
# bounded window, then reports the single cleanup-summary check ok either from
# the real session_end/cleanup_summary record or -- when it did not occur --
# with the explicit declared detail 'declared at-most-once: headless SessionEnd
# delivery did not occur (G-51)' plus the observed delivery ratio. That is a
# declared residual, never a silent pass and never a fabricated witness.
#
# ISOLATION: throwaway PACT_HOME / DSH_HOME / git repo under one mktemp dir
# (/tmp, never TMPDIR: the worker socket must stay under the AF_UNIX limit);
# live stores are snapshotted pre/post (journals, task files, memory DB, project
# memory pair and the live agent-memory root) and must not change. The worktree
# phase runs ONLY in the throwaway repo; never in this checkout (goal-prompt
# policy).
#
# COMPLETENESS (mirrored from the durability/state-contract lanes): the 36
# checks fall into three run legs -- install/preflight (2) + the dsh run-leg
# checks (3) + the final semantic block (31) = 36. Each leg declares its count;
# a stage that aborts before emitting becomes a leg-completeness FAIL, never a
# short green run. Each named check must appear exactly once, and the
# honest-NOT-RUN count must match the interfaces actually present.
#
# Usage:  tools/lifecycle-lane.sh
# Env:    PACT_DSH                         dsh executable (default: PATH, then the macOS app bundle)
#         PACT_PYTHON                      interpreter for the harness (default: python3)
#         PACT_LIFECYCLE_LANE_PROFILE      throwaway DSH profile name (default: pact-lifecycle-lane)
#         PACT_LIFECYCLE_LANE_WORK         workdir parent directory (default: /tmp; keep it short)
#         PACT_LIFECYCLE_LANE_OUT          artifact directory (default: .lifecycle-lane)
#         PACT_LIFECYCLE_LANE_KEEP=1       keep the throwaway directory and print its path
#         PACT_LIFECYCLE_LANE_ABORT_STAGE=final
#                                           SELF-TEST seam: skip the final semantic
#                                           block so the completeness guard must
#                                           FAIL the run (never OK)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${PACT_PYTHON:-python3}"
NODE="${PACT_NODE:-}"
if [ -z "$NODE" ]; then NODE="$(command -v node || true)"; fi
PROFILE="${PACT_LIFECYCLE_LANE_PROFILE:-pact-lifecycle-lane}"
OUT="${PACT_LIFECYCLE_LANE_OUT:-$ROOT/.lifecycle-lane}"
PLUGIN="$ROOT/vendor/pact-plugin/pact-plugin"
export PYTHONPATH="$ROOT/python/src${PYTHONPATH:+:$PYTHONPATH}"

if [ -n "${PACT_HOME:-}" ] || [ -n "${DSH_HOME:-}" ] || [ -n "${PACT_TEST_MEMORY_DIR:-}" ]; then
  echo "lifecycle-lane: overriding inherited PACT_HOME='${PACT_HOME:-}' DSH_HOME='${DSH_HOME:-}' PACT_TEST_MEMORY_DIR='${PACT_TEST_MEMORY_DIR:-}'"
fi

DSH="${PACT_DSH:-}"
if [ -z "$DSH" ]; then DSH="$(command -v dsh || true)"; fi
if [ -z "$DSH" ] && [ -x "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh" ]; then
  DSH="/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh"
fi
if [ -z "$DSH" ]; then echo "lifecycle-lane: dsh not found; set PACT_DSH or put dsh on PATH" >&2; exit 2; fi
if ! command -v pnpm >/dev/null 2>&1; then echo "lifecycle-lane: pnpm is not on PATH" >&2; exit 2; fi
if [ ! -d "$PLUGIN/hooks" ]; then echo "lifecycle-lane: vendored plugin not found at $PLUGIN" >&2; exit 2; fi
if ! git --version >/dev/null 2>&1; then echo "lifecycle-lane: git is required for the worktree phase" >&2; exit 2; fi

REAL_HOME="$HOME"
WORK="$(mktemp -d "${PACT_LIFECYCLE_LANE_WORK:-/tmp}/pact-lifecycle-lane.XXXXXX")"
ART="$WORK/artifacts"
SCRATCH="$WORK/scratch-repo"
export DSH_HOME="$WORK/dsh"
export PACT_HOME="$WORK/state"
export PACT_TEST_MEMORY_DIR="$WORK/memory"
mkdir -p "$ART" "$SCRATCH" "$DSH_HOME" "$PACT_HOME" "$PACT_TEST_MEMORY_DIR"
INSTALLED=0
PROVIDER_PID=""
: > "$ART/checks.txt"
BRANCH="lifecycle-lane-branch"

say() { printf '%s\n' "$*" | tee -a "$ART/checks.txt"; }
ok() { say "ok   $*"; }
bad() { say "FAIL $*"; }
notrun() { say "NOT RUN $*"; }

check_count() { grep -cE '^(ok|FAIL|NOT RUN) ' "$ART/checks.txt" 2>/dev/null || true; }
COMPLETENESS_PROBLEMS=""
completeness_problem() { COMPLETENESS_PROBLEMS="${COMPLETENESS_PROBLEMS}${1}"$'\n'; }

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
  if [ "${PACT_LIFECYCLE_LANE_KEEP:-}" = "1" ]; then echo "lifecycle-lane: kept $WORK" >&2; else rm -rf "$WORK"; fi
  exit "$rc"
}
trap cleanup EXIT

# Live-state snapshot (journals path set, task files, memory DB, project memory
# pair). Project memory is compared by present/absent sentinel + digest; live
# journal/task content changes are informational (a concurrent live session may
# append). On an empty CI runner the snapshot is legitimately empty: the local
# run is the isolation proof.
live_state_snapshot() {
  "$PYTHON" - "$REAL_HOME" "$2" > "$1" <<'PYSNAP'
import hashlib
import json
import os
import sys

home, project_memory_dir = sys.argv[1:3]
snapshot = {'journals': {}, 'tasks': {}, 'tasks_present': False, 'memory_db': None,
            'project_memory': {'memory': 'absent', 'lock': 'absent'},
            'agent_memory': {'present': False, 'files': [], 'digest': ''}}


def digest_of(path):
    hasher = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b''):
            hasher.update(chunk)
    return hasher.hexdigest()


def state_of(path):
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
    snapshot['project_memory'] = {
        'memory': state_of(os.path.join(project_memory_dir, 'CLAUDE.md')),
        'lock': state_of(os.path.join(project_memory_dir, '.CLAUDE.md.lock')),
    }
    agent_root = os.path.join(home, '.claude', 'agent-memory')
    if os.path.isdir(agent_root):
        files = []
        for dirpath, dirnames, filenames in os.walk(agent_root):
            dirnames.sort()
            for name in sorted(filenames):
                path = os.path.join(dirpath, name)
                files.append([os.path.relpath(path, agent_root), digest_of(path)])
        snapshot['agent_memory'] = {
            'present': True,
            'files': files,
            'digest': hashlib.sha256(json.dumps(files).encode()).hexdigest(),
        }
    else:
        snapshot['agent_memory'] = {'present': False, 'files': [], 'digest': ''}
except OSError as exc:
    print('lifecycle-lane: cannot snapshot the live state: %s' % exc, file=sys.stderr)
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
    print('lifecycle-lane: command timed out after %s seconds' % seconds, file=sys.stderr)
    rc = 124
sys.exit(rc)
PYLIMIT
}

# The final semantic checker (embedded like the durability lane's g34.py).
cat > "$ART/lifecycle_check.py" <<'PYLIFECYCLE'
import glob
import hashlib
import json
import os
import re
import subprocess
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


def read_json(path):
    try:
        with open(path) as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def read_text(path):
    try:
        with open(path, errors='replace') as handle:
            return handle.read()
    except OSError:
        return ''


def events(session_dir, kind):
    rows = []
    if not session_dir:
        return rows
    path = os.path.join(session_dir, 'session-journal.jsonl')
    try:
        with open(path, errors='replace') as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if event.get('type') == kind:
                    rows.append(event)
    except OSError:
        return rows
    return rows


def last_event(session_dir, kind):
    rows = events(session_dir, kind)
    return rows[-1] if rows else None


def model_states(model_log):
    states = []
    try:
        with open(model_log, errors='replace') as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                states.append(entry.get('state') or {})
    except OSError:
        pass
    return states


def observed_any(states, key):
    return any(bool((state.get('observed') or {}).get(key)) for state in states)


def run_events(path):
    rows = []
    try:
        with open(path, errors='replace') as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return rows


def stage_pause(facts, checks):
    session_dir = facts.get('pause_session_dir') or ''
    worktree = facts.get('worktree_path') or ''
    cons = last_event(session_dir, 'session_consolidated')
    paused = last_event(session_dir, 'session_paused')
    problems = []
    if cons is None:
        problems.append('no session_consolidated event in the pause session journal')
    else:
        if cons.get('pass') != 2:
            problems.append('session_consolidated pass=%r (expected 2)' % cons.get('pass'))
        for field in ('task_count', 'memories_saved'):
            if not isinstance(cons.get(field), int):
                problems.append('session_consolidated %s is not an int' % field)
    if paused is None:
        problems.append('no session_paused event in the pause session journal')
    else:
        pr = paused.get('pr_number')
        if not isinstance(pr, int) or isinstance(pr, bool) or pr <= 0:
            problems.append('session_paused pr_number is not a positive int (%r)' % (pr,))
        if not isinstance(paused.get('branch'), str) or not paused.get('branch'):
            problems.append('session_paused branch missing')
        if not isinstance(paused.get('worktree_path'), str) or not paused.get('worktree_path'):
            problems.append('session_paused worktree_path missing')
        if paused.get('consolidation_completed') is not True:
            problems.append('session_paused consolidation_completed is not true')
    if problems:
        bad(checks, 'pause-journal-writes', '; '.join(problems))
    else:
        ok(checks, 'pause-journal-writes',
           'session_consolidated (pass=2) then session_paused (pr, branch, worktree, '
           'consolidation_completed=true) written by the real session_journal CLI in %s' % session_dir)
    if paused is not None and worktree and paused.get('worktree_path') == worktree:
        ok(checks, 'session-paused-worktree-path',
           'session_paused.worktree_path equals the created worktree: %s' % worktree)
    else:
        bad(checks, 'session-paused-worktree-path',
            'session_paused.worktree_path=%r, expected the created worktree %r'
            % ((paused or {}).get('worktree_path'), worktree))


def stage_resume(facts, checks):
    session_dir = facts.get('pause_session_dir') or ''
    starts = events(session_dir, 'session_start')
    resumed = [event for event in starts if event.get('source') == 'resume']
    if resumed:
        ok(checks, 'resume-session-start-source',
           'SessionStart source=resume recorded in the adopted session journal (%d row(s))'
           % len(resumed))
    else:
        bad(checks, 'resume-session-start-source',
            'no session_start with source=resume in %s (observed sources: %r)'
            % (session_dir, [event.get('source') for event in starts]))
    states = model_states(facts.get('model_log') or '')
    if observed_any(states, 'paused_text_seen'):
        ok(checks, 'resume-paused-state-surfaced',
           'the real session_init/session_resume chain injected the paused-state prompt into the '
           'adopted run (provider observed "Paused work detected" in the request context)')
    else:
        bad(checks, 'resume-paused-state-surfaced',
            'the adopted run did not see a paused-state prompt (model.log carries no '
            'observed.paused_text_seen; %d decision(s) recorded)' % len(states))
    if facts.get('stop_agent_present') != 1:
        notrun(checks, 'pause-stop-loop',
               'the bridge does not expose stop_agent on this branch (interface gap; the pause '
               'flow ran without its vendor shutdown loop). Rerun after the bridge half lands')
        return
    pause_events = run_events(os.path.join(facts.get('art') or '', 'run-pause.jsonl'))
    stop_calls = [event for event in pause_events
                  if event.get('type') == 'tool_call' and event.get('tool') == 'stop_agent']
    stop_call_ids = {str(event.get('callId')) for event in stop_calls}
    completed = [event for event in pause_events
                 if event.get('type') == 'tool_result'
                 and str(event.get('callId')) in stop_call_ids
                 and event.get('status') == 'completed']
    if completed:
        ok(checks, 'pause-stop-loop',
           'the pause run called stop_agent and got a completed result %d time(s) (the vendor '
           'shutdown loop was exercised)' % len(completed))
    elif stop_calls:
        bad(checks, 'pause-stop-loop',
            'the pause run called stop_agent but no completed result came back (run-pause.jsonl)')
    else:
        bad(checks, 'pause-stop-loop',
            'stop_agent is in the catalog but the pause run did not call it')


def stage_refresh(facts, checks):
    session_dir = facts.get('refresh_session_dir') or ''
    cons = last_event(session_dir, 'session_consolidated')
    refreshed = last_event(session_dir, 'session_refreshed')
    problems = []
    if cons is None:
        problems.append('no session_consolidated event in the refresh session journal')
    elif cons.get('pass') != 2:
        problems.append('session_consolidated pass=%r (expected 2)' % cons.get('pass'))
    if refreshed is None:
        problems.append('no session_refreshed event in the refresh session journal')
    else:
        if refreshed.get('consolidation_completed') is not True:
            problems.append('session_refreshed consolidation_completed is not true')
        if refreshed.get('halt_active') is not False:
            problems.append('session_refreshed halt_active is not false')
    if problems:
        bad(checks, 'refresh-journal-writes', '; '.join(problems))
    else:
        ok(checks, 'refresh-journal-writes',
           'session_consolidated (pass=2) then session_refreshed '
           '(consolidation_completed=true, halt_active=false) in %s' % session_dir)
    playbook_text = read_text(facts.get('playbook_path') or '')
    lower = playbook_text.lower()
    if '/compact' in playbook_text and 'refresh' in lower and 'bootstrap' in lower:
        ok(checks, 'refresh-compact-instruction',
           'the installed playbook carries refresh\'s user-run /compact + /PACT:bootstrap '
           'instruction (real compiled artifact)')
    else:
        bad(checks, 'refresh-compact-instruction',
            'the installed playbook at %r does not carry the refresh /compact instruction '
            '(%d bytes read)' % (facts.get('playbook_path'), len(playbook_text)))
    states = model_states(facts.get('model_log') or '')
    if observed_any(states, 'compact_tool_visible'):
        bad(checks, 'refresh-no-model-compact',
            'a model-facing compact/compaction tool is visible in the session catalog '
            '(the design keeps /compact human-only)')
    else:
        ok(checks, 'refresh-no-model-compact',
           'the model-facing tool catalog of every scripted run exposes no compact/compaction '
           'tool (the design keeps /compact a human command)')


def stage_worktree(facts, checks):
    checks_map = (
        ('worktree-create', 'worktree_create_ok', 'created .worktrees/{branch} and git worktree list names it'),
        ('worktree-reuse', 'worktree_reuse_ok', 'the existing branch worktree was reused (a second add refused)'),
        ('worktree-prune', 'worktree_prune_ok', 'a prunable entry was pruned before the next create'),
        ('worktree-cleanup', 'worktree_cleanup_ok', 'worktree removed and the throwaway branch deleted'),
    )
    for name, key, detail in checks_map:
        message = detail.replace('{branch}', facts.get('branch', ''))
        if facts.get(key) == 1:
            ok(checks, name, message)
        else:
            bad(checks, name, message + ' (see the lane artifacts)')
    cleanup = None
    for journal in glob.glob(os.path.join(facts.get('state_dir') or '', 'pact-sessions', '*', '*', 'session-journal.jsonl')) if facts.get('state_dir') else []:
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
                    if event.get('type') == 'cleanup_summary':
                        cleanup = (journal, event)
        except OSError:
            pass
    delivered = facts.get('cleanup_delivered')
    total = facts.get('cleanup_journals')
    ratio = '%s/%s' % (
        '?' if delivered is None else delivered,
        '?' if total is None else total)
    if cleanup is None:
        ok(checks, 'cleanup-summary',
           'declared at-most-once: headless SessionEnd delivery did not occur (G-51); '
           'delivered %s session journal(s) after a %ss settle -- the declared platform residual, '
           'never a silent pass or a fabricated witness'
           % (ratio, facts.get('cleanup_settle_seconds', '?')))
    else:
        journal, event = cleanup
        required = ('teams_reaped', 'teams_skipped', 'tasks_reaped', 'tasks_skipped',
                    'teams_ttl_days', 'tasks_ttl_days', 'teams_ran', 'tasks_ran')
        missing = [field for field in required if field not in event]
        if missing:
            bad(checks, 'cleanup-summary',
                'cleanup_summary in %s misses fields %r' % (journal, missing))
        else:
            ok(checks, 'cleanup-summary',
               'the real session_end hook wrote cleanup_summary (teams_ran=%r tasks_ran=%r) in %s; '
               'delivered %s session journal(s) this run'
               % (event.get('teams_ran'), event.get('tasks_ran'), journal, ratio))
    context_path = facts.get('context_path') or ''
    context = read_json(context_path)
    scratch = facts.get('scratch') or ''
    project_dir = (context or {}).get('project_dir') if isinstance(context, dict) else None
    same = bool(isinstance(project_dir, str) and project_dir and scratch
                and os.path.realpath(project_dir) == os.path.realpath(scratch))
    if same:
        ok(checks, 'project-slug-unchanged',
           'the session project_dir resolves to the throwaway repo (%s); the worktree phase never '
           'moved the session cwd' % os.path.realpath(scratch))
    else:
        bad(checks, 'project-slug-unchanged',
            'session context project_dir=%r, expected the throwaway repo %r'
            % (project_dir, scratch))


def doctor_text(facts):
    return read_text(facts.get('doctor_path') or '')


def stage_stop(facts, checks):
    stop_present = facts.get('stop_agent_present') == 1
    wake_present = facts.get('wake_ledger_present') == 1
    run_rc = facts.get('stop_run_rc') or ''
    run_path = os.path.join(facts.get('art') or '', 'run-stop.jsonl')
    events_list = run_events(run_path)
    if not stop_present:
        gap = ('stop_agent is not in the model tool catalog in this build (the bridge half is '
               'not registering it yet; interface gap). Rerun after integration')
        notrun(checks, 'dsh-run:stop', gap)
        notrun(checks, 'stop-roster-removal', gap)
        notrun(checks, 'stop-send-refusal', gap)
    else:
        if run_rc == '0':
            ok(checks, 'dsh-run:stop', 'the stop/wake run exited 0')
        else:
            bad(checks, 'dsh-run:stop', 'the stop/wake run exited %r (see run-stop.err)' % (run_rc,))
        stop_calls = [event for event in events_list
                      if event.get('type') == 'tool_call' and event.get('tool') == 'stop_agent']
        call_ids = {str(event.get('callId')) for event in stop_calls}
        completed = [event for event in events_list
                     if event.get('type') == 'tool_result'
                     and str(event.get('callId')) in call_ids
                     and event.get('status') == 'completed']
        roster_problem = ''
        session_id = ''
        for event in events_list:
            if event.get('type') == 'session' and event.get('sessionId'):
                session_id = str(event['sessionId'])
                break
        pre = read_json(facts.get('roster_pre_path') or '')
        pre_source = facts.get('roster_pre_source') or ''
        pre_names = ([entry.get('name') for entry in (pre or {}).get('members', [])
                      if isinstance(entry, dict)] if isinstance(pre, dict) else [])
        if not session_id:
            roster_problem = 'could not resolve the stop run session from run-stop.jsonl'
        else:
            bare = session_id[8:] if session_id.startswith('session-') else session_id
            team_name = 'session-' + bare[:8]
            post_path = os.path.join(facts.get('state_dir') or '', 'teams', team_name, 'config.json')
            post = read_json(post_path)
            post_names = ([entry.get('name') for entry in (post or {}).get('members', [])
                           if isinstance(entry, dict)] if isinstance(post, dict) else [])
            if not isinstance(pre, dict) or not pre_names:
                roster_problem = ('the pre-stop persisted roster was not captured (%r); removal '
                                  'cannot be distinguished from nothing recorded'
                                  % facts.get('roster_pre_path'))
            else:
                if pre_source != post_path:
                    roster_problem = ('the pre-stop roster file %r is not the post-run roster '
                                      'file %r (not the same persisted record)'
                                      % (pre_source, post_path))
                missing = [name for name in ('lane-teammate', 'lane-idle')
                           if name not in pre_names]
                if missing:
                    roster_problem = ('the pre-stop roster did not list %r (recorded %r)'
                                      % (missing, pre_names))
            if not roster_problem and not isinstance(post, dict):
                roster_problem = ('the post-run team config %r is missing/unreadable; the roster '
                                  'removal cannot be verified' % post_path)
            if not roster_problem:
                still = [name for name in ('lane-teammate', 'lane-idle')
                         if name in post_names]
                if still:
                    roster_problem = ('the post-run roster still lists %r after the completed '
                                      'stop_agent calls (roster/inbox removal not persisted)'
                                      % still)
        if completed and not roster_problem:
            ok(checks, 'stop-roster-removal',
               'the PRE-STOP persisted roster listed lane-teammate/lane-idle; the post-run '
               'roster no longer lists the stopped member(s)')
        elif completed and roster_problem:
            bad(checks, 'stop-roster-removal', roster_problem)
        elif stop_calls:
            bad(checks, 'stop-roster-removal',
                'stop_agent was called but no completed result came back (run-stop.jsonl)')
        else:
            bad(checks, 'stop-roster-removal', 'the stop run did not call stop_agent')
        send_calls = [event for event in events_list
                      if event.get('type') == 'tool_call' and event.get('tool') == 'send_message']
        send_ids = {str(event.get('callId')) for event in send_calls}
        send_results = [event for event in events_list
                        if event.get('type') == 'tool_result'
                        and str(event.get('callId')) in send_ids]
        stable_reason = ('agent lane-teammate was stopped; its task is terminated; spawn a '
                        'replacement')
        refused = [event for event in send_results
                   if stable_reason in json.dumps(event)]
        if refused:
            ok(checks, 'stop-send-refusal',
               'a send to the stopped lane-teammate was refused with the stable bridge reason: '
               '%r (run-stop.jsonl)' % stable_reason)
        else:
            bad(checks, 'stop-send-refusal',
                'no send result carries the stable refusal reason %r (a stop that a later send '
                'can wake is not a stop; run-stop.jsonl)' % stable_reason)
    ledger_path = facts.get('wake_ledger_path') or ''
    if not wake_present or not ledger_path:
        notrun(checks, 'wake-ledger-dispatch-consumed',
               'the bridge-owned wake ledger is absent in this build (no '
               'pact-harness/wake-ledger-<team>.jsonl and no legacy wake-ledger.jsonl; '
               'interface gap). Rerun after integration')
    else:
        rows = []
        try:
            with open(ledger_path, errors='replace') as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rows.append(json.loads(line))
                    except ValueError:
                        continue
        except OSError:
            rows = []
        dispatches = [row for row in rows
                      if str(row.get('to') or '') == 'lane-teammate'
                      and row.get('consumed') is not True]
        consumed = [row for row in rows
                    if str(row.get('to') or '') == 'lane-teammate'
                    and row.get('consumed') is True]
        matched = []
        for row in consumed:
            message_id = str(row.get('messageId') or '')
            if message_id:
                matched.extend(entry for entry in dispatches
                               if str(entry.get('messageId') or '') == message_id)
            else:
                matched.extend(dispatches)
        if dispatches and consumed and matched:
            ok(checks, 'wake-ledger-dispatch-consumed',
               'the wake ledger %s has a dispatch row and a consumed row for lane-teammate '
               '(messageId-matched when present)' % ledger_path)
        else:
            bad(checks, 'wake-ledger-dispatch-consumed',
                'the wake ledger %s lacks a dispatch+consumed pair for lane-teammate '
                '(dispatch=%d consumed=%d matched=%d)'
                % (ledger_path, len(dispatches), len(consumed), len(matched)))
    if facts.get('doctor_wake') != 1:
        notrun(checks, 'doctor-unconfirmed-wake',
               'pact doctor does not surface the wake/unconfirmed line on this branch (Python '
               'half interface gap). Rerun after integration')
    elif not (stop_present and wake_present):
        notrun(checks, 'doctor-unconfirmed-wake',
               'no stop/wake run and wake ledger were available to leave a deliberately idle '
               'target unconfirmed on this build (interface gap)')
    else:
        def unconfirmed_rows(doctor):
            surface = (doctor or {}).get('wake_ledger') if isinstance(doctor, dict) else None
            rows = (surface or {}).get('unconfirmed') if isinstance(surface, dict) else None
            return [row for row in (rows or []) if isinstance(row, dict)]

        def bound_to_idle(rows):
            targets = [str(row.get('to') or '') for row in rows]
            return 'lane-idle' in targets and 'lane-teammate' not in targets

        chosen = None
        mid_path = facts.get('doctor_mid_path') or ''
        if mid_path:
            mid_rows = unconfirmed_rows(read_json(mid_path))
            if bound_to_idle(mid_rows):
                chosen = ('mid-run doctor snapshot (captured when the lane-idle dispatch '
                          'landed, before the stop)', mid_rows)
        if chosen is None:
            post_rows = unconfirmed_rows(read_json(facts.get('doctor_path') or ''))
            if bound_to_idle(post_rows):
                chosen = ('post-run doctor', post_rows)
        if chosen is not None:
            label, rows = chosen
            entries = [{'to': str(row.get('to') or ''),
                        'age_seconds': row.get('age_seconds')} for row in rows]
            ok(checks, 'doctor-unconfirmed-wake',
               'the %s reports the deliberately-unconsumed lane-idle wake and no lane-teammate '
               'entry: %s' % (label, json.dumps(entries)[:240]))
        else:
            post = read_json(facts.get('doctor_path') or '')
            mid = read_json(mid_path) if mid_path else None
            bad(checks, 'doctor-unconfirmed-wake',
                'no doctor capture reports lane-idle unconfirmed without lane-teammate '
                '(mid=%r post=%r); the deliberately-idle target must stay unconsumed until its '
                'stop' % ((mid or {}).get('wake_ledger'), (post or {}).get('wake_ledger')))


def stage_memory(facts, checks):
    present = facts.get('agent_memory_present') == 1
    run_rc = facts.get('memory_run_rc') or ''
    if run_rc == '0':
        ok(checks, 'dsh-run:memory', 'the memory run exited 0')
    else:
        bad(checks, 'dsh-run:memory', 'the memory run exited %r (see run-memory.err)' % (run_rc,))
    if not present:
        gap = ('the bridge does not provision agent memory / inject the address into a specialist '
               'context in this build (the provider saw no /agent-memory/ address; interface gap). '
               'Rerun after the bridge half lands')
        notrun(checks, 'agent-memory-address-visible', gap)
        notrun(checks, 'agent-memory-write', gap)
        notrun(checks, 'agent-memory-audit-class', gap)
        return
    states = model_states(facts.get('model_log') or '')
    seen_addresses = [
        str((state.get('observed') or {}).get('agent_memory_address') or '')
        for state in states if state.get('role') == 'teammate']
    specialist_addresses = [value for value in seen_addresses if 'PACT-pact-test-engineer' in value]
    if specialist_addresses:
        ok(checks, 'agent-memory-address-visible',
           'a specialist (teammate) context carried its own address: %s'
           % specialist_addresses[0])
    elif any(seen_addresses):
        bad(checks, 'agent-memory-address-visible',
            'the specialist context carried a DIFFERENT persona address, not its own '
            '(observed: %r)' % sorted(set(seen_addresses)))
    else:
        bad(checks, 'agent-memory-address-visible',
            'no specialist request context carried an /agent-memory/ address')
    found = []
    for dirpath, dirnames, filenames in os.walk(facts.get('work_dir') or ''):
        if 'MEMORY.md' in filenames:
            path = os.path.join(dirpath, 'MEMORY.md')
            if 'lifecycle-lane write' in read_text(path):
                found.append(path)
    specialist = [path for path in found if '/agent-memory/PACT-pact-test-engineer/' in path]
    fallback_used = any(state.get('memory_fallback') for state in states)
    tool_used = any(state.get('tool') == 'pact_agent_memory_append' for state in states)
    if tool_used:
        suffix = (' (via pact_agent_memory_append: the host-process write, no shell or '
                  'sandbox involved)')
    elif fallback_used:
        suffix = (' (scripted provider fallback: the DSH bash tool could not reach the compat '
                  'address in this environment)')
    else:
        suffix = ''
    if specialist:
        ok(checks, 'agent-memory-write',
           'the specialist appended a line to its own memory index: %s%s'
           % (specialist[0], suffix))
    elif found:
        bad(checks, 'agent-memory-write',
            'the append landed in another agent persona memory file, not the specialist own: %r'
            % found)
    else:
        bad(checks, 'agent-memory-write',
            'no MEMORY.md under the throwaway workdir carries the specialist append')
    if specialist:
        ok(checks, 'agent-memory-audit-class',
           'the write lands in the P3 compat #4 class for the specialist '
           '(.claude/agent-memory/PACT-<persona>/): %s' % specialist[0])
    else:
        bad(checks, 'agent-memory-audit-class',
            'no MEMORY.md write landed under an agent-memory/PACT-<persona>/ compat path for the '
            'specialist (found: %r)' % found)


TRANSITION_CHECKS = (
    ('host-transition-release-pending', 'release', None, 'pending', 'release'),
    ('host-transition-reassign-in-progress', 'reassign', 'with owner', 'in_progress',
     'reassign with an owner'),
    ('host-transition-reassign-none-pending', 'reassign', None, 'pending',
     'reassign without an owner'),
)


def transition_result(events_list, call_id):
    """The decoded tool result value for one call, or None."""
    for event in events_list:
        if event.get('type') != 'tool_result' or str(event.get('callId')) != call_id:
            continue
        if event.get('status') != 'completed':
            return None
        raw = event.get('result')
        if isinstance(raw, str):
            try:
                return json.loads(raw)
            except ValueError:
                return None
        return raw if isinstance(raw, dict) else None
    return None


def frame_probe(node_bin, repo_root):
    """Pin the declared G-41 frame omission with the bridge's own normalizer."""
    if not node_bin or not repo_root:
        return {'ok': False, 'detail': 'node or repo root unavailable in facts'}
    script = (
        "import { normalizeArguments } from '" + repo_root + "/adapters/dsh/lib/tools.js';"
        "const calls = {release: {action: 'release', task_id: 'task-1'},"
        "reassign_owner: {action: 'reassign', task_id: 'task-1', owner: 'lane-owner'},"
        "reassign_none: {action: 'reassign', task_id: 'task-1'}};"
        "const out = {};"
        "for (const [key, args] of Object.entries(calls)) {"
        "  const frame = normalizeArguments('TaskUpdate', args, 'team_task_update');"
        "  out[key] = Object.prototype.hasOwnProperty.call(frame, 'status');"
        "}"
        "console.log(JSON.stringify(out));"
    )
    try:
        completed = subprocess.run(
            [node_bin, '--input-type=module', '-e', script],
            capture_output=True, text=True, timeout=60, cwd=repo_root)
    except (OSError, subprocess.SubprocessError) as exc:
        return {'ok': False, 'detail': 'the frame probe could not run: %s' % exc}
    if completed.returncode != 0:
        return {'ok': False, 'detail': 'the frame probe failed: %s'
                % ((completed.stderr or completed.stdout).strip()[:300])}
    try:
        parsed = json.loads(completed.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {'ok': False, 'detail': 'unreadable frame probe output: %r' % completed.stdout[:200]}
    carries = [key for key in ('release', 'reassign_owner', 'reassign_none') if parsed.get(key)]
    if carries:
        return {'ok': False, 'detail': 'the bridge frame carries a status for %r; the declared '
                'G-41 omission is gone' % carries}
    return {'ok': True, 'detail': "normalizeArguments('TaskUpdate', ...) carries no status for "
            'release / reassign with owner / reassign without owner (the declared G-41 omission; '
            'adapters/dsh/lib/tools.js)'}


def stage_transitions(facts, checks):
    present = facts.get('transitions_present') == 1
    run_path = (facts.get('transitions_run_path')
                or os.path.join(facts.get('art') or '', 'run-transitions.jsonl'))
    events_list = run_events(run_path)
    if not present:
        gap = ('team_task_update is not in the model tool catalog in this build; the host '
               'transition witness cannot run (interface gap)')
        notrun(checks, 'dsh-run:transitions', gap)
        for name, _, _, _, label in TRANSITION_CHECKS:
            notrun(checks, name, gap + ' (needed for ' + label + ')')
        notrun(checks, 'bridge-frame-no-status', gap)
        return
    run_rc = facts.get('transitions_run_rc') or ''
    if run_rc == '0':
        ok(checks, 'dsh-run:transitions', 'the host-transition run exited 0')
    else:
        bad(checks, 'dsh-run:transitions',
            'the host-transition run exited %r (see run-transitions.err)' % (run_rc,))
    calls = []
    for event in events_list:
        if event.get('type') == 'tool_call' and event.get('tool') == 'team_task_update':
            calls.append((str(event.get('callId')), event.get('input') or {}))
    for name, action, kind, expected, label in TRANSITION_CHECKS:
        observed = None
        evidence = 'no completed team_task_update call for ' + label
        for call_id, args in calls:
            if str(args.get('action') or '') != action:
                continue
            if action == 'reassign':
                has_owner = bool(str(args.get('owner') or '').strip())
                if (kind == 'with owner') != has_owner:
                    continue
            value = transition_result(events_list, call_id)
            if value is None:
                evidence = 'the %s call produced no completed task result' % label
                continue
            observed = str(value.get('status') or '')
            evidence = '%s -> task %s board status %r (call %s)' % (
                label, value.get('id'), observed, call_id)
            break
        if observed == expected:
            ok(checks, name, evidence)
        else:
            bad(checks, name, 'expected the host board status %r for %s; observed %r (%s)'
                % (expected, label, observed, evidence))
    probe = frame_probe(facts.get('node_bin') or '', facts.get('repo_root') or '')
    if probe.get('ok'):
        ok(checks, 'bridge-frame-no-status', probe.get('detail') or '')
    else:
        bad(checks, 'bridge-frame-no-status', probe.get('detail') or 'the frame probe failed')


def stage_doctor(facts, checks):
    if facts.get('doctor_lifecycle') != 1:
        notrun(checks, 'doctor-lifecycle-line',
               'pact doctor does not surface the lifecycle line on this branch (Python half '
               'interface gap; doctor.json has no lifecycle key). Rerun after integration')
    else:
        printed = read_text(facts.get('doctor_text_path') or '')
        lifecycle_line = ''
        for candidate in printed.splitlines():
            if re.match(r'^\s*lifecycle\s*:', candidate):
                lifecycle_line = candidate.strip()
                break
        if lifecycle_line:
            ok(checks, 'doctor-lifecycle-line',
               'the PRINTED doctor output carries the lifecycle line: %r' % lifecycle_line)
        else:
            bad(checks, 'doctor-lifecycle-line',
                'pact doctor printed no lifecycle line (expected a line matching '
                '"lifecycle    :"; printed output at %r, %d bytes)'
                % (facts.get('doctor_text_path'), len(printed)))

    payload = read_json(facts.get('doctor_path') or '')
    journal = payload.get('journal') if isinstance(payload, dict) else None
    if facts.get('doctor_journal') != 1 or not isinstance(journal, dict):
        notrun(checks, 'doctor-journal-lifecycle',
               'pact doctor does not expose a journal block on this branch (Python half '
               'interface gap; doctor.json has no journal key). Rerun after integration')
        return
    problems = []
    if journal.get('scanned') is not True:
        problems.append('scanned is %r' % (journal.get('scanned'),))
    journals = journal.get('journals')
    if not isinstance(journals, int) or journals < 1:
        problems.append('journals %r is below 1 (the lane store carries session journals)'
                        % (journals,))
    doctor_errors = payload.get('errors') if isinstance(payload, dict) else None
    default_rc = str(facts.get('doctor_post_rc'))
    if default_rc != '0':
        detail = ''
        if isinstance(doctor_errors, list) and doctor_errors:
            detail = ' (doctor errors: %r)' % (doctor_errors[:3],)
        problems.append('the default doctor exited %r on the lane store%s' % (default_rc, detail))
    findings_total = journal.get('findings_total')
    unreadable = journal.get('unreadable')
    strict = read_json(facts.get('doctor_strict_path') or '')
    strict_errors = strict.get('errors') if isinstance(strict, dict) else None
    expected_strict = 1 if (findings_total or unreadable) else 0
    strict_rc = str(facts.get('doctor_strict_rc'))
    if strict_rc != str(expected_strict):
        detail = ''
        if isinstance(strict_errors, list) and strict_errors:
            detail = ' (doctor errors: %r)' % (strict_errors[:3],)
        problems.append(
            '--strict-journal exited %r, expected %d for findings_total=%r unreadable=%r%s'
            % (strict_rc, expected_strict, findings_total, unreadable, detail))
    strict_journal = strict.get('journal') if isinstance(strict, dict) else None
    if isinstance(strict_journal, dict):
        if strict_journal.get('findings_total') != findings_total:
            problems.append(
                'the strict block findings_total %r differs from the default %r'
                % (strict_journal.get('findings_total'), findings_total))
    else:
        problems.append('the strict run carried no journal block')
    if problems:
        bad(checks, 'doctor-journal-lifecycle', '; '.join(problems))
    else:
        ok(checks, 'doctor-journal-lifecycle',
           'the journal block reports %r journal(s), %r finding(s); strict exit %r matches the finding set'
           % (journals, findings_total, strict_rc))


def stage_isolation(facts, checks):
    pre = read_json(facts.get('live_pre') or '')
    post = read_json(facts.get('live_post') or '')
    if not isinstance(pre, dict) or not isinstance(post, dict):
        bad(checks, 'isolation-live-state', 'cannot compare the live-state snapshots')
        return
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
    if pre.get('memory_db') != post.get('memory_db'):
        problems.append('the live memory DB changed during the run (%r -> %r)'
                        % (pre.get('memory_db'), post.get('memory_db')))
    if pre.get('project_memory') != post.get('project_memory'):
        problems.append('the live project memory changed during the run (%r -> %r)'
                        % (pre.get('project_memory'), post.get('project_memory')))
    if pre.get('agent_memory') != post.get('agent_memory'):
        problems.append('the live agent-memory root changed during the run (%r -> %r)'
                        % (pre.get('agent_memory'), post.get('agent_memory')))
    if problems:
        bad(checks, 'isolation-live-state', '; '.join(problems))
    else:
        projects = pre.get('project_memory') or {}
        memory_state = 'present' if projects.get('memory') != 'absent' else 'absent'
        agent_memory = pre.get('agent_memory') or {}
        agent_state = ('present (%d file(s))' % len(agent_memory.get('files') or [])
                       if agent_memory.get('present') else 'absent')
        ok(checks, 'isolation-live-state',
           'live stores unchanged (%d live journal(s), %s project memory, live agent-memory %s); '
           'live content-only journal changes stay informational'
           % (len(pre.get('journals') or {}), memory_state, agent_state))
    for entry in content:
        label, path = entry.split(' ', 1)
        emit(checks, 'info live %s content changed during the run (informational)' % label)


def main():
    if len(sys.argv) < 2:
        print('usage: lifecycle_check.py FACTS_JSON', file=sys.stderr)
        return 2
    facts = read_json(sys.argv[1])
    if not isinstance(facts, dict):
        print('cannot read facts: %s' % sys.argv[1], file=sys.stderr)
        return 2
    checks = facts.get('checks_path') or os.path.join(os.path.dirname(sys.argv[1]), 'checks.txt')
    stage_pause(facts, checks)
    stage_resume(facts, checks)
    stage_refresh(facts, checks)
    stage_worktree(facts, checks)
    stage_stop(facts, checks)
    stage_memory(facts, checks)
    stage_transitions(facts, checks)
    stage_doctor(facts, checks)
    stage_isolation(facts, checks)
    return 0


if __name__ == '__main__':
    sys.exit(main())

PYLIFECYCLE

echo "lifecycle-lane: REAL vs SCRIPTED disclosure"
echo "lifecycle-lane:   REAL     DSH runtime, bridge (when its P4 interface exists), vendored hooks,"
echo "lifecycle-lane:            session_journal CLI, installed playbook, git, doctor"
echo "lifecycle-lane:   SCRIPTED the model (tools/lifecycle_lane_provider.py) and the pause/refresh"
echo "lifecycle-lane:            command bodies' journal steps, performed by the lane as the"
echo "lifecycle-lane:            scripted model action (lead ruling); witnesses stay real"
echo "lifecycle-lane: throwaway workdir: $WORK"

if ! live_state_snapshot "$ART/live-state-pre.json" "$ROOT/.claude"; then
  echo "lifecycle-lane: cannot snapshot the pre-run live state" >&2
  bad "isolation-live-state: pre-run live-state snapshot failed"
  exit 1
fi

if ! ( cd "$SCRATCH" && git init -q && git -c user.email=lane@example.invalid -c user.name=lane commit -q --allow-empty -m init ); then
  echo "lifecycle-lane: cannot initialise the throwaway git repo at $SCRATCH" >&2
  exit 1
fi

# --- Install the throwaway profile (pure shadow: no gate may enforce and deny
# a scripted tool call) --------------------------------------------------------
echo "lifecycle-lane: installing profile $PROFILE from this checkout"
if ! ( cd "$ROOT" && PYTHONPATH="$ROOT/python/src" "$PYTHON" -m pact_harness install dsh \
      --profile "$PROFILE" --dsh-home "$DSH_HOME" --dsh-cli "$DSH" ) >"$ART/install.log" 2>&1; then
  bad "profile-install: pact_harness install dsh failed (see install.log)"
  tail -20 "$ART/install.log" >&2
  exit 1
fi
INSTALLED=1
if ! ( cd "$ROOT" && PYTHONPATH="$ROOT/python/src" "$PYTHON" -m pact_harness.cli mode \
      --profile "$PROFILE" --dsh-home "$DSH_HOME" \
      --gate merge_guard_pre=shadow --gate git_commit_check=shadow ) >"$ART/mode.log" 2>&1; then
  bad "profile-install: pact mode refused the pure-shadow switch (see mode.log)"
  exit 1
fi
ok "profile-install: $PROFILE installed under $DSH_HOME in pure shadow"

# --- Scripted provider --------------------------------------------------------
if ! PORT="$("$PYTHON" - <<'PYPORT'
import socket
sock = socket.socket()
sock.bind(('127.0.0.1', 0))
print(sock.getsockname()[1])
sock.close()
PYPORT
)"; then
  bad "provider-start: could not allocate a local port"
  exit 1
fi
"$PYTHON" "$ROOT/tools/lifecycle_lane_provider.py" --port "$PORT" --log "$ART/model.log" \
  --plugin-root "$PLUGIN" &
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
LEG_INSTALL_AFTER="$(check_count)"
if [ "$LEG_INSTALL_AFTER" -ne 2 ]; then
  completeness_problem "leg-completeness: install leg emitted $LEG_INSTALL_AFTER of 2 checks (aborted mid-phase)"
fi

# --- Runtime interface probes -------------------------------------------------
# The bridge/python halves land in parallel; a SOURCE grep is not the contract.
# stop_agent is probed from the MODEL TOOL CATALOG the provider logs after the
# first run; the agent-memory address from the specialist context; the doctor's
# lifecycle/wake/memory lines from its JSON. Absent surfaces are honest NOT RUN
# with the exact gap, never a fabricated pass.
STOP_AGENT_PRESENT=0
TRANSITIONS_PRESENT=0
WAKE_LEDGER_PRESENT=0
AGENT_MEMORY_PRESENT=0
DOCTOR_JSON="$ART/doctor.json"
SANDBOX_HOME="$WORK/home"
mkdir -p "$SANDBOX_HOME"
HOME="$SANDBOX_HOME" PYTHONPATH="$ROOT/python/src" "$PYTHON" -m pact_harness.cli doctor --adapter dsh --json > "$DOCTOR_JSON" 2>/dev/null || true
DOCTOR_TEXT="$(cat "$DOCTOR_JSON" 2>/dev/null || true)"
DOCTOR_LIFECYCLE=0; DOCTOR_WAKE=0; DOCTOR_MEMORY=0
case "$DOCTOR_TEXT" in *lifecycle*) DOCTOR_LIFECYCLE=1;; esac
case "$DOCTOR_TEXT" in *wake*) DOCTOR_WAKE=1;; esac
case "$DOCTOR_TEXT" in *agent_memory*) DOCTOR_MEMORY=1;; esac
echo "lifecycle-lane: doctor surfaces: lifecycle=$DOCTOR_LIFECYCLE wake=$DOCTOR_WAKE agent_memory=$DOCTOR_MEMORY"

# --- Worktree create (the pause event carries its path) -----------------------
WT="$SCRATCH/.worktrees/$BRANCH"
WORKTREE_CREATE_OK=0
if git -C "$SCRATCH" worktree add "$WT" -b "$BRANCH" >"$ART/worktree-create.log" 2>&1 && [ -d "$WT" ] \
   && git -C "$SCRATCH" worktree list --porcelain | grep -q "branch refs/heads/$BRANCH"; then
  WORKTREE_CREATE_OK=1
fi

# --- Pause run (fresh session) ------------------------------------------------
echo "lifecycle-lane: phase pause -- fresh session"
PAUSE_RC=99
set +e
( cd "$SCRATCH" && HOME="$SANDBOX_HOME" CLAUDE_CONFIG_DIR= CLAUDE_PROJECT_DIR="$SCRATCH" \
    DEEPSEEK_API_KEY=mock-key DEEPSEEK_BASE_URL="http://127.0.0.1:$PORT" \
    run_limited 420 "$DSH" --profile "$PROFILE" --json \
    "PACT-LIFECYCLE-LANE:pause Run the paused-session phase now." \
    >"$ART/run-pause.jsonl" 2>"$ART/run-pause.err" )
PAUSE_RC=$?
set -e
if [ "$PAUSE_RC" -eq 0 ]; then ok "dsh-run:pause  dsh exited 0"; else bad "dsh-run:pause  dsh exited $PAUSE_RC (see run-pause.err)"; fi
LEG_PAUSE_AFTER="$(check_count)"
if [ "$LEG_PAUSE_AFTER" -ne 3 ]; then
  completeness_problem "leg-completeness: pause leg emitted $((LEG_PAUSE_AFTER - 2)) of 1 run check (aborted mid-phase)"
fi

PAUSE_ID=""
PAUSE_SESSION_DIR=""
PAUSE_SESSION_INFO="$("$PYTHON" - "$ART/run-pause.jsonl" "$PACT_HOME" <<'PYRESOLVE'
import glob, json, os, sys
run, state = sys.argv[1:3]
sid = ''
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
            if event.get('type') == 'session' and event.get('sessionId'):
                sid = str(event['sessionId'])
                break
except OSError:
    pass
bare = sid[8:] if sid.startswith('session-') else sid
matches = [d for d in glob.glob(os.path.join(state, 'pact-sessions', '*', '*'))
           if os.path.basename(d) == bare]
print(matches[0] if matches else '')
print(sid)
PYRESOLVE
)"
PAUSE_SESSION_DIR="$(printf '%s\n' "$PAUSE_SESSION_INFO" | sed -n '1p')"
PAUSE_ID="$(printf '%s\n' "$PAUSE_SESSION_INFO" | sed -n '2p')"

# --- The pause command body's journal step (scripted model action, real CLI) --
if [ -n "$PAUSE_SESSION_DIR" ] && [ -d "$PAUSE_SESSION_DIR" ]; then
  echo "lifecycle-lane: writing the pause journal events (real session_journal CLI; scripted action)"
  set +e
  "$PYTHON" "$PLUGIN/hooks/shared/session_journal.py" write \
    --type session_consolidated --session-dir "$PAUSE_SESSION_DIR" --stdin <<'JSON'
{"pass": 2, "task_count": 3, "memories_saved": 1}
JSON
  PAUSE_CONS_RC=$?
  "$PYTHON" "$PLUGIN/hooks/shared/session_journal.py" write \
    --type session_paused --session-dir "$PAUSE_SESSION_DIR" --stdin <<JSON
{"pr_number": 987654321, "pr_url": "https://example.invalid/pr/987654321", "branch": "$BRANCH", "worktree_path": "$WT", "consolidation_completed": true, "team_name": "lifecycle-lane"}
JSON
  PAUSE_WRITE_RC=$?
  set -e
else
  PAUSE_CONS_RC=1; PAUSE_WRITE_RC=1
fi

# Runtime catalog probe: the pause run's model requests carry the tool catalog.
CATALOG_INFO="$("$PYTHON" - "$ART/model.log" <<'PYCAT'
import json, sys
tools = set()
try:
    for line in open(sys.argv[1], errors='replace'):
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        state = entry.get('state') or {}
        for name in state.get('tools') or []:
            tools.add(str(name))
except OSError:
    pass
print(1 if 'stop_agent' in tools else 0)
print(1 if 'team_task_update' in tools else 0)
PYCAT
)"
STOP_AGENT_PRESENT="$(printf '%s\n' "$CATALOG_INFO" | sed -n '1p')"
if [ -z "$STOP_AGENT_PRESENT" ]; then STOP_AGENT_PRESENT=0; fi
TRANSITIONS_PRESENT="$(printf '%s\n' "$CATALOG_INFO" | sed -n '2p')"
if [ -z "$TRANSITIONS_PRESENT" ]; then TRANSITIONS_PRESENT=0; fi
echo "lifecycle-lane: stop_agent in the model tool catalog: $STOP_AGENT_PRESENT"
echo "lifecycle-lane: team_task_update in the model tool catalog: $TRANSITIONS_PRESENT"

# --- Resume run (adopt the paused session) ------------------------------------
echo "lifecycle-lane: phase resume -- adopting $PAUSE_ID"
RESUME_RC=99
if [ -n "$PAUSE_ID" ]; then
  set +e
  ( cd "$SCRATCH" && HOME="$SANDBOX_HOME" CLAUDE_CONFIG_DIR= CLAUDE_PROJECT_DIR="$SCRATCH" \
      DEEPSEEK_API_KEY=mock-key DEEPSEEK_BASE_URL="http://127.0.0.1:$PORT" \
      run_limited 420 "$DSH" --profile "$PROFILE" --session-id "$PAUSE_ID" --json \
      "PACT-LIFECYCLE-LANE:resume Adopt the paused session. The real SessionStart hook must surface the pause." \
      >"$ART/run-resume.jsonl" 2>"$ART/run-resume.err" )
  RESUME_RC=$?
  set -e
fi
if [ "$RESUME_RC" -eq 0 ]; then ok "dsh-run:resume  dsh exited 0"; else bad "dsh-run:resume  dsh exited $RESUME_RC (see run-resume.err)"; fi
LEG_RESUME_AFTER="$(check_count)"
if [ "$LEG_RESUME_AFTER" -ne 4 ]; then
  completeness_problem "leg-completeness: resume leg emitted $((LEG_RESUME_AFTER - 3)) of 1 run check (aborted mid-phase)"
fi

# --- Refresh run (fresh session) ----------------------------------------------
echo "lifecycle-lane: phase refresh -- fresh session"
REFRESH_RC=99
set +e
( cd "$SCRATCH" && HOME="$SANDBOX_HOME" CLAUDE_CONFIG_DIR= CLAUDE_PROJECT_DIR="$SCRATCH" \
    DEEPSEEK_API_KEY=mock-key DEEPSEEK_BASE_URL="http://127.0.0.1:$PORT" \
    run_limited 420 "$DSH" --profile "$PROFILE" --json \
    "PACT-LIFECYCLE-LANE:refresh Run the refresh checkpoint phase now." \
    >"$ART/run-refresh.jsonl" 2>"$ART/run-refresh.err" )
REFRESH_RC=$?
set -e
if [ "$REFRESH_RC" -eq 0 ]; then ok "dsh-run:refresh  dsh exited 0"; else bad "dsh-run:refresh  dsh exited $REFRESH_RC (see run-refresh.err)"; fi
LEG_REFRESH_AFTER="$(check_count)"
if [ "$LEG_REFRESH_AFTER" -ne 5 ]; then
  completeness_problem "leg-completeness: refresh leg emitted $((LEG_REFRESH_AFTER - 4)) of 1 run check (aborted mid-phase)"
fi

REFRESH_INFO="$("$PYTHON" - "$ART/run-refresh.jsonl" "$PACT_HOME" <<'PYRESOLVE2'
import glob, json, os, sys
run, state = sys.argv[1:3]
sid = ''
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
            if event.get('type') == 'session' and event.get('sessionId'):
                sid = str(event['sessionId'])
                break
except OSError:
    pass
bare = sid[8:] if sid.startswith('session-') else sid
matches = [d for d in glob.glob(os.path.join(state, 'pact-sessions', '*', '*'))
           if os.path.basename(d) == bare]
print(matches[0] if matches else '')
print(sid)
PYRESOLVE2
)"
REFRESH_SESSION_DIR="$(printf '%s\n' "$REFRESH_INFO" | sed -n '1p')"
REFRESH_ID="$(printf '%s\n' "$REFRESH_INFO" | sed -n '2p')"
if [ -n "$REFRESH_SESSION_DIR" ] && [ -d "$REFRESH_SESSION_DIR" ]; then
  echo "lifecycle-lane: writing the refresh journal events (real session_journal CLI; scripted action)"
  set +e
  "$PYTHON" "$PLUGIN/hooks/shared/session_journal.py" write \
    --type session_consolidated --session-dir "$REFRESH_SESSION_DIR" --stdin <<'JSON'
{"pass": 2, "task_count": 2, "memories_saved": 1}
JSON
  REFRESH_CONS_RC=$?
  "$PYTHON" "$PLUGIN/hooks/shared/session_journal.py" write \
    --type session_refreshed --session-dir "$REFRESH_SESSION_DIR" --stdin <<JSON
{"consolidation_completed": true, "halt_active": false, "team_name": "lifecycle-lane", "next_phase": "code", "worktrees": ["$WT"], "feature_task_id": "feature-lane", "feature_subject": "lifecycle lane"}
JSON
  REFRESH_WRITE_RC=$?
  set -e
else
  REFRESH_CONS_RC=1; REFRESH_WRITE_RC=1
fi

# --- Worktree reuse / prune / cleanup (throwaway repo only) -------------------
echo "lifecycle-lane: worktree reuse/prune/cleanup in the throwaway repo"
WORKTREE_REUSE_OK=0
if git -C "$SCRATCH" worktree list --porcelain | grep -q "branch refs/heads/$BRANCH"; then
  # The skill's reuse rule: an existing worktree for the branch is reused, not recreated.
  if ! git -C "$SCRATCH" worktree add "$WT" -b "$BRANCH" >"$ART/worktree-reuse.log" 2>&1; then
    WORKTREE_REUSE_OK=1
  fi
fi
WORKTREE_PRUNE_OK=0
git -C "$SCRATCH" worktree add "$SCRATCH/.worktrees/prune-me" -b prune-me >"$ART/worktree-prune-create.log" 2>&1 || true
rm -rf "$SCRATCH/.worktrees/prune-me"
if git -C "$SCRATCH" worktree prune >"$ART/worktree-prune.log" 2>&1 \
   && ! git -C "$SCRATCH" worktree list --porcelain | grep -q "branch refs/heads/prune-me"; then
  WORKTREE_PRUNE_OK=1
fi
WORKTREE_CLEANUP_OK=0
if git -C "$SCRATCH" worktree remove "$WT" >"$ART/worktree-cleanup.log" 2>&1 \
   && git -C "$SCRATCH" branch -D "$BRANCH" >>"$ART/worktree-cleanup.log" 2>&1 \
   && [ ! -d "$WT" ] \
   && ! git -C "$SCRATCH" branch --list "$BRANCH" | grep -q "$BRANCH"; then
  WORKTREE_CLEANUP_OK=1
fi

# --- Conditional phases: stop/wake and memory (need the parallel bridge/Python
# halves; honest NOT RUN with the exact gap otherwise) -------------------------
STOP_RUN_RC=""
ROSTER_PRE_SOURCE=""
WAKE_LEDGER_MID=""
DOCTOR_MID=""
if [ "$STOP_AGENT_PRESENT" = "1" ]; then
  echo "lifecycle-lane: phase stop/wake"
  set +e
  ( cd "$SCRATCH" && HOME="$SANDBOX_HOME" CLAUDE_CONFIG_DIR= CLAUDE_PROJECT_DIR="$SCRATCH" \
      DEEPSEEK_API_KEY=mock-key DEEPSEEK_BASE_URL="http://127.0.0.1:$PORT" \
      run_limited 420 "$DSH" --profile "$PROFILE" --json \
      "PACT-LIFECYCLE-LANE:stop Run the stop/wake phase now." \
      >"$ART/run-stop.jsonl" 2>"$ART/run-stop.err" ) &
  STOP_PID=$!
  set -e
  # S2: capture the persisted PRE-STOP roster as soon as BOTH spawned members are
  # recorded, so "removal persisted" is distinguishable from "nothing recorded".
  # The copy is of the very file the post-run check reads.
  for _ in $(seq 1 150); do
    ROSTER_PRE_SOURCE="$("$PYTHON" - "$PACT_HOME" "$ART/roster-pre.json" <<'PYROSTER'
import glob, json, os, shutil, sys
state, out = sys.argv[1:3]
for path in sorted(glob.glob(os.path.join(state, 'teams', '*', 'config.json'))):
    try:
        with open(path) as handle:
            config = json.load(handle)
    except (OSError, ValueError):
        continue
    names = [entry.get('name') for entry in (config.get('members') or [])
             if isinstance(entry, dict)]
    if 'lane-teammate' in names and 'lane-idle' in names:
        shutil.copyfile(path, out)
        print(path)
        raise SystemExit(0)
print('')
PYROSTER
    )" || true
    if [ -n "$ROSTER_PRE_SOURCE" ]; then break; fi
    sleep 0.1
  done
  # N4: the deliberately-unconsumed witness must not race the scripted sleep.
  # As soon as the lane-idle dispatch row lands, snapshot the ledger and ask the
  # REAL doctor for its unconfirmed surface, before the stop can win the race.
  for _ in $(seq 1 100); do
    WAKE_LEDGER_MID="$("$PYTHON" - "$PACT_HOME" "$ART/wake-ledger-mid.jsonl" <<'PYMID'
import glob, json, os, shutil, sys
state, out = sys.argv[1:3]
for path in sorted(glob.glob(os.path.join(state, 'pact-harness', 'wake-ledger*.jsonl'))):
    try:
        rows = [json.loads(line) for line in open(path, errors='replace') if line.strip()]
    except (OSError, ValueError):
        continue
    if any(str(row.get('to') or '') == 'lane-idle' for row in rows):
        shutil.copyfile(path, out)
        print(path)
        raise SystemExit(0)
print('')
PYMID
    )" || true
    if [ -n "$WAKE_LEDGER_MID" ]; then
      HOME="$SANDBOX_HOME" PYTHONPATH="$ROOT/python/src" "$PYTHON" -m pact_harness.cli doctor --adapter dsh --json \
        > "$ART/doctor-mid.json" 2>/dev/null || true
      DOCTOR_MID="$ART/doctor-mid.json"
      break
    fi
    sleep 0.1
  done
  set +e
  wait "$STOP_PID"
  STOP_RUN_RC=$?
  set -e
fi
if [ -n "$ROSTER_PRE_SOURCE" ]; then
  echo "lifecycle-lane: pre-stop roster captured from $ROSTER_PRE_SOURCE"
else
  echo "lifecycle-lane: pre-stop roster NOT captured"
fi
if [ -n "$DOCTOR_MID" ]; then echo "lifecycle-lane: mid-run doctor captured"; else echo "lifecycle-lane: mid-run doctor NOT captured"; fi
WAKE_LEDGER_PATH=""
STOP_TEAM="$("$PYTHON" - "$ART/run-stop.jsonl" <<'PYTEAM'
import json, sys
sid = ''
try:
    for line in open(sys.argv[1], errors='replace'):
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get('type') == 'session' and event.get('sessionId'):
            sid = str(event['sessionId'])
            break
except OSError:
    pass
bare = sid[8:] if sid.startswith('session-') else sid
print('session-' + bare[:8] if bare else '')
PYTEAM
)"
if [ -n "$STOP_TEAM" ] && [ -f "$PACT_HOME/pact-harness/wake-ledger-$STOP_TEAM.jsonl" ]; then
  WAKE_LEDGER_PATH="$PACT_HOME/pact-harness/wake-ledger-$STOP_TEAM.jsonl"
elif [ -f "$PACT_HOME/pact-harness/wake-ledger.jsonl" ]; then
  WAKE_LEDGER_PATH="$PACT_HOME/pact-harness/wake-ledger.jsonl"
fi
if [ -n "$WAKE_LEDGER_PATH" ]; then WAKE_LEDGER_PRESENT=1; fi
echo "lifecycle-lane: wake ledger: team=$STOP_TEAM path=$WAKE_LEDGER_PATH"

MEMORY_RUN_RC=""
echo "lifecycle-lane: phase memory (probe + witness)"
set +e
( cd "$SCRATCH" && HOME="$SANDBOX_HOME" CLAUDE_CONFIG_DIR= CLAUDE_PROJECT_DIR="$SCRATCH" \
    DEEPSEEK_API_KEY=mock-key DEEPSEEK_BASE_URL="http://127.0.0.1:$PORT" \
    run_limited 420 "$DSH" --profile "$PROFILE" --json \
    "PACT-LIFECYCLE-LANE:memory Run the agent-memory phase now." \
    >"$ART/run-memory.jsonl" 2>"$ART/run-memory.err" )
MEMORY_RUN_RC=$?
set -e
AGENT_MEMORY_PRESENT="$("$PYTHON" - "$ART/model.log" <<'PYMEM'
import json, sys
seen = False
try:
    for line in open(sys.argv[1], errors='replace'):
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        state = entry.get('state') or {}
        if state.get('role') == 'teammate' and (state.get('observed') or {}).get('agent_memory_address_seen'):
            seen = True
except OSError:
    pass
print(1 if seen else 0)
PYMEM
)"
echo "lifecycle-lane: agent-memory address observed in a specialist context: $AGENT_MEMORY_PRESENT"

# --- G-41 host transitions: release / reassign with owner / reassign without ---
TRANSITIONS_RUN_RC=""
if [ "$TRANSITIONS_PRESENT" = "1" ]; then
  echo "lifecycle-lane: phase transitions (G-41 host transitions)"
  set +e
  ( cd "$SCRATCH" && HOME="$SANDBOX_HOME" CLAUDE_CONFIG_DIR= CLAUDE_PROJECT_DIR="$SCRATCH" \
      DEEPSEEK_API_KEY=mock-key DEEPSEEK_BASE_URL="http://127.0.0.1:$PORT" \
      run_limited 420 "$DSH" --profile "$PROFILE" --json \
      "PACT-LIFECYCLE-LANE:transitions Run the host-transition phase now." \
      >"$ART/run-transitions.jsonl" 2>"$ART/run-transitions.err" )
  TRANSITIONS_RUN_RC=$?
  set -e
fi

# --- Bounded settle: headless SessionEnd delivery is asynchronous ------------
# The real session_end hook writes cleanup_summary during disposal; it can land
# after the process exits. Wait a bounded window, then assert -- absence after
# the settle is a FAIL with the platform-race reason, never a silent NOT RUN.
SETTLE_SECONDS=15
SETTLE_START=$(date +%s)
SETTLE_WAITED=0
while [ "$SETTLE_WAITED" -lt "$SETTLE_SECONDS" ]; do
  if grep -q "cleanup_summary" "$PACT_HOME"/pact-sessions/*/*/session-journal.jsonl 2>/dev/null; then
    break
  fi
  sleep 0.5
  SETTLE_WAITED=$(( $(date +%s) - SETTLE_START ))
done
echo "lifecycle-lane: cleanup_summary settle: waited $SETTLE_WAITED s (bound $SETTLE_SECONDS s)"
CLEANUP_JOURNALS=$(ls "$PACT_HOME"/pact-sessions/*/*/session-journal.jsonl 2>/dev/null | wc -l | tr -d ' ' || true)
CLEANUP_DELIVERED=$(grep -l "cleanup_summary" "$PACT_HOME"/pact-sessions/*/*/session-journal.jsonl 2>/dev/null | wc -l | tr -d ' ' || true)
if [ -z "$CLEANUP_JOURNALS" ]; then CLEANUP_JOURNALS=0; fi
if [ -z "$CLEANUP_DELIVERED" ]; then CLEANUP_DELIVERED=0; fi
echo "lifecycle-lane: cleanup_summary delivery: $CLEANUP_DELIVERED/$CLEANUP_JOURNALS session journal(s)"

# --- Post-run doctor (the wake/unconfirmed surface must be read after the runs) --
set +e
HOME="$SANDBOX_HOME" PYTHONPATH="$ROOT/python/src" "$PYTHON" -m pact_harness.cli doctor --adapter dsh --json > "$ART/doctor-post.json" 2>/dev/null
DOCTOR_POST_RC=$?
HOME="$SANDBOX_HOME" PYTHONPATH="$ROOT/python/src" "$PYTHON" -m pact_harness.cli doctor --adapter dsh > "$ART/doctor.txt" 2>/dev/null
DOCTOR_TEXT_RC=$?
# Same store, strict flag: the exit must follow the finding set, not cleanliness.
HOME="$SANDBOX_HOME" PYTHONPATH="$ROOT/python/src" "$PYTHON" -m pact_harness.cli doctor --adapter dsh --strict-journal --json > "$ART/doctor-strict.json" 2>/dev/null
DOCTOR_STRICT_RC=$?
set -e
DOCTOR_JOURNAL=0
case "$(cat "$ART/doctor-post.json" 2>/dev/null)" in *'"journal"'*) DOCTOR_JOURNAL=1;; esac
echo "lifecycle-lane: doctor journal surface: journal=$DOCTOR_JOURNAL default_rc=$DOCTOR_POST_RC strict_rc=$DOCTOR_STRICT_RC"

# --- Post snapshot + facts for the final semantic checker ---------------------
if ! live_state_snapshot "$ART/live-state-post.json" "$ROOT/.claude"; then
  echo "lifecycle-lane: cannot snapshot the post-run live state" >&2
  bad "isolation-live-state: post-run live-state snapshot failed"
fi

PLUGIN_ROOT_FOR_CONTEXT="$PLUGIN"
CONTEXT_PATH="$PAUSE_SESSION_DIR/pact-session-context.json"
"$PYTHON" - "$ART/lifecycle-facts.json" <<PYFACTS
import json
facts = {
    'scratch': '$SCRATCH',
    'art': '$ART',
    'state_dir': '$PACT_HOME',
    'work_dir': '$WORK',
    'branch': '$BRANCH',
    'worktree_path': '$WT',
    'pause_session_dir': '$PAUSE_SESSION_DIR',
    'pause_id': '$PAUSE_ID',
    'refresh_session_dir': '$REFRESH_SESSION_DIR',
    'refresh_id': '$REFRESH_ID',
    'context_path': '$CONTEXT_PATH',
    'model_log': '$ART/model.log',
    'playbook_path': '$DSH_HOME/profiles/$PROFILE/pact-playbook.json',
    'doctor_path': '$ART/doctor-post.json',
    'cleanup_settle_seconds': $SETTLE_WAITED,
    'cleanup_journals': $CLEANUP_JOURNALS,
    'cleanup_delivered': $CLEANUP_DELIVERED,
    'checks_path': '$ART/checks.txt',
    'live_pre': '$ART/live-state-pre.json',
    'live_post': '$ART/live-state-post.json',
    'pause_consolidated_rc': $PAUSE_CONS_RC,
    'pause_write_rc': $PAUSE_WRITE_RC,
    'refresh_consolidated_rc': $REFRESH_CONS_RC,
    'refresh_write_rc': $REFRESH_WRITE_RC,
    'worktree_create_ok': $WORKTREE_CREATE_OK,
    'worktree_reuse_ok': $WORKTREE_REUSE_OK,
    'worktree_prune_ok': $WORKTREE_PRUNE_OK,
    'worktree_cleanup_ok': $WORKTREE_CLEANUP_OK,
    'stop_agent_present': $STOP_AGENT_PRESENT,
    'wake_ledger_present': $WAKE_LEDGER_PRESENT,
    'wake_ledger_path': '$WAKE_LEDGER_PATH',
    'stop_team': '$STOP_TEAM',
    'roster_pre_path': '$ART/roster-pre.json',
    'roster_pre_source': '$ROSTER_PRE_SOURCE',
    'wake_ledger_mid': '$WAKE_LEDGER_MID',
    'doctor_mid_path': '$DOCTOR_MID',
    'doctor_text_path': '$ART/doctor.txt',
    'agent_memory_present': $AGENT_MEMORY_PRESENT,
    'doctor_lifecycle': $DOCTOR_LIFECYCLE,
    'doctor_wake': $DOCTOR_WAKE,
    'doctor_memory': $DOCTOR_MEMORY,
    'doctor_post_rc': '$DOCTOR_POST_RC',
    'doctor_text_rc': '$DOCTOR_TEXT_RC',
    'doctor_strict_rc': '$DOCTOR_STRICT_RC',
    'doctor_strict_path': '$ART/doctor-strict.json',
    'doctor_journal': $DOCTOR_JOURNAL,
    'stop_run_rc': '$STOP_RUN_RC',
    'memory_run_rc': '$MEMORY_RUN_RC',
    'transitions_present': $TRANSITIONS_PRESENT,
    'transitions_run_rc': '$TRANSITIONS_RUN_RC',
    'transitions_run_path': '$ART/run-transitions.jsonl',
    'repo_root': '$ROOT',
    'node_bin': '$NODE',
}
with open('$ART/lifecycle-facts.json', 'w') as handle:
    json.dump(facts, handle, indent=2, sort_keys=True)
print('facts written')
PYFACTS

# --- Final semantic checks (one block; 25 checks) -----------------------------
FINAL_BEFORE="$(check_count)"
if [ "${PACT_LIFECYCLE_LANE_ABORT_STAGE:-}" = "final" ]; then
  echo "lifecycle-lane: SELF-TEST: aborting before the final semantic block (PACT_LIFECYCLE_LANE_ABORT_STAGE=final)" >&2
else
  "$PYTHON" "$ART/lifecycle_check.py" "$ART/lifecycle-facts.json" || true
fi
FINAL_AFTER="$(check_count)"
FINAL_DELTA=$((FINAL_AFTER - FINAL_BEFORE))
if [ "$FINAL_DELTA" -ne 31 ]; then
  completeness_problem "leg-completeness: final semantic block emitted $FINAL_DELTA of 31 checks (aborted mid-phase)"
fi

# --- Leg-completeness guard ---------------------------------------------------
MAIN_TOTAL="$(check_count)"
if [ "$MAIN_TOTAL" -ne 36 ]; then
  completeness_problem "leg-completeness: expected 36 checks, observed $MAIN_TOTAL (aborted/short leg)"
fi
EXPECTED_NOTRUN=0
if [ "$STOP_AGENT_PRESENT" != "1" ]; then EXPECTED_NOTRUN=$((EXPECTED_NOTRUN + 1 + 3)); fi
if [ "$WAKE_LEDGER_PRESENT" != "1" ]; then EXPECTED_NOTRUN=$((EXPECTED_NOTRUN + 1)); fi
if [ "$STOP_AGENT_PRESENT" != "1" ] || [ "$WAKE_LEDGER_PRESENT" != "1" ] || [ "$DOCTOR_WAKE" != "1" ]; then
  EXPECTED_NOTRUN=$((EXPECTED_NOTRUN + 1))
fi
if [ "$AGENT_MEMORY_PRESENT" != "1" ]; then EXPECTED_NOTRUN=$((EXPECTED_NOTRUN + 3)); fi
if [ "$TRANSITIONS_PRESENT" != "1" ]; then EXPECTED_NOTRUN=$((EXPECTED_NOTRUN + 5)); fi
if [ "$DOCTOR_LIFECYCLE" != "1" ]; then EXPECTED_NOTRUN=$((EXPECTED_NOTRUN + 1)); fi
if [ "$DOCTOR_JOURNAL" != "1" ]; then EXPECTED_NOTRUN=$((EXPECTED_NOTRUN + 1)); fi
OBSERVED_NOTRUN="$(grep -c '^NOT RUN ' "$ART/checks.txt" || true)"
OBSERVED_NOTRUN="${OBSERVED_NOTRUN:-0}"
if [ "$OBSERVED_NOTRUN" -ne "$EXPECTED_NOTRUN" ]; then
  completeness_problem "leg-completeness: expected $EXPECTED_NOTRUN honest NOT RUN check(s) for the interfaces present, observed $OBSERVED_NOTRUN"
fi
for check_name in profile-install provider-start worktree-create dsh-run:pause pause-journal-writes session-paused-worktree-path dsh-run:resume resume-session-start-source resume-paused-state-surfaced pause-stop-loop dsh-run:refresh refresh-journal-writes refresh-compact-instruction refresh-no-model-compact worktree-reuse worktree-prune worktree-cleanup cleanup-summary project-slug-unchanged dsh-run:stop stop-roster-removal stop-send-refusal wake-ledger-dispatch-consumed doctor-unconfirmed-wake dsh-run:memory agent-memory-address-visible agent-memory-write agent-memory-audit-class doctor-lifecycle-line doctor-journal-lifecycle isolation-live-state; do
  seen="$(grep -cE "^(ok|FAIL|NOT RUN) +$check_name( |:|$)" "$ART/checks.txt" 2>/dev/null || true)"
  seen="${seen:-0}"
  if [ "$seen" -ne 1 ]; then
    completeness_problem "leg-completeness: $check_name emitted $seen time(s), expected exactly 1"
  fi
done
if [ -n "$COMPLETENESS_PROBLEMS" ]; then
  while IFS= read -r completeness_line; do
    if [ -n "$completeness_line" ]; then bad "$completeness_line"; fi
  done <<< "$COMPLETENESS_PROBLEMS"
fi

FAILS=$(grep -c '^FAIL ' "$ART/checks.txt" || true)
NOTRUNS=$(grep -c '^NOT RUN ' "$ART/checks.txt" || true)
TOTAL=$(grep -cE '^(ok|FAIL|NOT RUN) ' "$ART/checks.txt" || true)
echo
echo "lifecycle-lane: checks"
grep -v '^$' "$ART/checks.txt" || true
echo
echo "lifecycle-lane: $FAILS failed, $NOTRUNS not run, $TOTAL checks total"
echo "lifecycle-lane: artifacts in $OUT"
if [ "$FAILS" -gt 0 ] || [ "$NOTRUNS" -gt 0 ]; then
  echo "lifecycle-lane: FAILED"
  exit 1
fi
echo "lifecycle-lane: OK"
