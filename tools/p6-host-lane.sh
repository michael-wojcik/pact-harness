#!/usr/bin/env bash
# p6-host-lane.sh -- throwaway-profile host lane for P6 (G-16 plan review + C9 co-existence).
#
# THE CLAIM (design docs/architecture/p6-design.md sections 4-5; lane design
# docs/preparation/p6-lane-design.md sections 1-6):
#   G16  On exit_plan_mode exactly ONE host-native plan-review ask fires and is
#        answered (the native-ask premise). This lane does NOT witness the G-16
#        defer: no PACT gate asks about exit_plan_mode, so there is no PACT ask
#        the lane could observe being deferred. The defer is witnessed class-A
#        at the sink (adapters/dsh/test/wire.test.js).
#   C9   With PACT and dsh-experimental-auto-review both mounted on
#        tools/pre-execute, the reviewer sees the pending call, a PACT deny
#        SURVIVES the reviewer's allow, and reviewer-deny + approval-policy never
#        short-circuits before the bridge.
#
# REAL vs SCRIPTED (lane design section 2; the lane prints this disclosure at start).
#   SCRIPTED  the model (tools/plan_mode_lane_provider.py) decides every tool
#             call and answer; the GUI user is the lane-owned plugin
#             tools/p6_lane_harness/ (enters plan mode at agent/created, answers
#             the native plan-review ask); the reviewer's verdict is a fixed JSON
#             object.
#   REAL      the DSH 0.2.2-rc.5 headless runtime, the profile composition, the
#             plan-mode plugin and its admission rule, the user-questions
#             waterfall, plan/mode + tool + approval session events, the approval
#             seam, the auto-review listener ordering, and PACT's real gate chain.
#             Observables are read back from the durable session log or from the
#             provider's record of the host-assembled request, never from the
#             script's decisions.
#
# CHECKS (16 total). Each named check appears exactly once; a stage that aborts
# after a guard checkpoint becomes a leg-completeness FAIL; prerequisite
# failures exit non-zero, never a short green run.
#   install      profile-install, provider-start
#   g16          dsh-run:g16, g16-b1, g16-b2, g16-b3, g16-b4, g16-b5
#   c9           dsh-run:c9a, dsh-run:c9b, dsh-run:c9c,
#                c9-b1, c9-b2, c9-b3, c9-b4
#   isolation    isolation-live-state
# Evidence classes: every assertion below is class B (real host, CI-wired
# through the headless runtime with a scripted model/profile; the workflow has
# not yet run on a Linux runner -- record section 9). The class-A
# counterparts are adapters/dsh/test/native_ask.test.js (G16-A1/A2) and
# adapters/dsh/test/c9_coexistence.test.js (C9-A1a..d), already committed. The
# GUI plan-review panel (G16-C1) and the live-reviewer judgment (C9-C1) stay
# class C and are NOT asserted here.
#
# NOT RUN POLICY: an unavailable host primitive (planMode service, auto-review
# bundle, session log) is an honest NOT RUN naming the exact gap -- and the lane
# exits non-zero (NOT RUN counts as failure, never a fabricated pass). A run that
# produces no session log is a NOT RUN naming that gap, not a pass.
#
# FILENAME DIVERGENCES FROM DESIGN section 7.1 (lead ruling, P6 CODE): this lane
# ships the dispatch's authoritative names -- tools/p6-host-lane.sh,
# tools/plan_mode_lane_provider.py, tools/p6_lane_harness/,
# .github/workflows/p6-host-lane.yml, docs/review/p6-plan-mode-lane.md -- where
# design section 7.1 wrote tools/p6_lane_provider.py and
# docs/review/p6-plan-mode-probe.md + p6-c9-auto-preset.md (one record here).
# The design's names are recorded in docs/review/p6-plan-mode-lane.md so the
# design can be reconciled; no behavior depends on the name.
#
# Usage:  tools/p6-host-lane.sh [--leg all|g16|c9]
# Env:    PACT_DSH                       dsh executable (default: PATH, then the macOS app bundle)
#         PACT_PYTHON                    interpreter for the harness (default: python3)
#         PACT_P6_LANE_WORK              workdir parent (default: /tmp; keep it short)
#         PACT_P6_LANE_OUT               artifact directory (default: .p6-host-lane)
#         PACT_P6_LANE_KEEP=1            keep the throwaway directory and print its path
#         PACT_P6_LANE_ABORT_STAGE=...   SELF-TEST seam: abort after a stage so the
#                                        completeness guard must FAIL (never OK)
#         PACT_P6_LANE_SKIP_HARNESS=1    SELF-TEST seam: do not mount the scripted
#                                        user, so the g16 checks must become named
#                                        NOT RUN (honesty path), never a pass
set -euo pipefail

LEG="all"
while [ "$#" -gt 0 ]; do
  case "$1" in
    --leg) LEG="${2:-}"; shift 2 ;;
    --leg=*) LEG="${1#--leg=}"; shift ;;
    -h|--help) sed -n '2,70p' "$0"; exit 0 ;;
    *) echo "p6-host-lane: unknown argument: $1" >&2; exit 2 ;;
  esac
done
case "$LEG" in all|g16|c9) ;; *) echo "p6-host-lane: --leg must be all, g16 or c9 (got $LEG)" >&2; exit 2 ;; esac

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${PACT_PYTHON:-python3}"
OUT="${PACT_P6_LANE_OUT:-$ROOT/.p6-host-lane}"
PLUGIN="$ROOT/vendor/pact-plugin/pact-plugin"
HOST_PIN="0.2.2-rc.5"
PROFILE_PLAN="${PACT_P6_LANE_PLAN_PROFILE:-p6-lane-plan}"
PROFILE_C9="${PACT_P6_LANE_C9_PROFILE:-p6-lane-c9}"
AUTO_REVIEW_BUNDLE="@deepseek-ai/dsh-experimental-auto-review"
export PYTHONPATH="$ROOT/python/src${PYTHONPATH:+:$PYTHONPATH}"
export PACT_PLUGIN_ROOT="$PLUGIN"

if [ -n "${PACT_HOME:-}" ] || [ -n "${DSH_HOME:-}" ]; then
  echo "p6-host-lane: overriding inherited PACT_HOME='${PACT_HOME:-}' DSH_HOME='${DSH_HOME:-}'"
fi

DSH="${PACT_DSH:-}"
if [ -z "$DSH" ]; then DSH="$(command -v dsh || true)"; fi
if [ -z "$DSH" ] && [ -x "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh" ]; then
  DSH="/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh"
fi
if [ -z "$DSH" ]; then echo "p6-host-lane: dsh not found; set PACT_DSH or put dsh on PATH" >&2; exit 2; fi
if ! command -v pnpm >/dev/null 2>&1; then echo "p6-host-lane: pnpm is not on PATH" >&2; exit 2; fi
if ! command -v zstd >/dev/null 2>&1; then echo "p6-host-lane: zstd is not on PATH (the session log is zstd-framed)" >&2; exit 2; fi
if ! command -v node >/dev/null 2>&1; then echo "p6-host-lane: node is not on PATH" >&2; exit 2; fi
if ! command -v git >/dev/null 2>&1; then echo "p6-host-lane: git is not on PATH" >&2; exit 2; fi
if [ ! -d "$PLUGIN/hooks" ]; then
  echo "p6-host-lane: vendored plugin tree not found at $PLUGIN (run: git submodule update --init vendor/pact-plugin)" >&2
  exit 2
fi
HOST_VERSION="$("$DSH" --version 2>/dev/null | head -1 | tr -d '[:space:]')"
if [ "$HOST_VERSION" != "$HOST_PIN" ]; then
  echo "p6-host-lane: host version pin mismatch: want $HOST_PIN, got '$HOST_VERSION'" >&2
  exit 2
fi

REAL_HOME="$HOME"  # snapshot target: the live stores, before HOME is redirected
WORK="$(mktemp -d "${PACT_P6_LANE_WORK:-/tmp}/pact-p6-lane.XXXXXX")"
ART="$WORK/artifacts"
SCRATCH="$WORK/scratch-repo"
export DSH_HOME="$WORK/dsh"
export PACT_HOME="$WORK/state"
export HOME="$WORK/home"
mkdir -p "$ART" "$SCRATCH" "$DSH_HOME" "$PACT_HOME" "$HOME"
PROVIDER_PID=""
: > "$ART/checks.txt"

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
  if [ -d "$ART" ]; then
    mkdir -p "$OUT"
    cp -f "$ART"/*.jsonl "$OUT"/ 2>/dev/null
    cp -f "$ART"/*.txt "$OUT"/ 2>/dev/null
    cp -f "$ART"/*.log "$OUT"/ 2>/dev/null
    cp -f "$ART"/*.err "$OUT"/ 2>/dev/null
    # g16-b5's raw evidence: the post-g16 activation record (and facts), so a
    # red CI artifact carries the captured scope/names, not just the check line.
    cp -f "$ART"/*.json "$OUT"/ 2>/dev/null
  fi
  # The durable session log the checker asserts from lives under DSH_HOME, not
  # under ART: copy it into the artifact dir so a red CI run is self-contained.
  # The relative path is flattened so the four legs cannot collide.
  if [ -n "${DSH_HOME:-}" ] && [ -d "$DSH_HOME/sessions" ]; then
    mkdir -p "$OUT/session-logs"
    while IFS= read -r -d '' session_log; do
      rel="${session_log#"$DSH_HOME/sessions/"}"
      cp -f "$session_log" "$OUT/session-logs/$(printf '%s' "$rel" | tr '/' '__')" 2>/dev/null
    done < <(find "$DSH_HOME/sessions" -type f -name '*.zstd' -print0 2>/dev/null)
  fi
  if [ "${PACT_P6_LANE_KEEP:-}" = "1" ]; then echo "p6-host-lane: kept $WORK" >&2; else rm -rf "$WORK"; fi
  exit "$rc"
}
trap cleanup EXIT

EXPECTED_INSTALL=2
EXPECTED_G16=6
EXPECTED_C9=7
EXPECTED_ISOLATION=1

# completeness_guard: every named check exactly once, and the leg's expected
# total observed. Called on the normal path AND from the self-test abort seam,
# so an aborted stage proves the guard bites instead of exiting around it.
completeness_guard() {
  local expected=$((EXPECTED_INSTALL + EXPECTED_ISOLATION))
  if [ "$LEG" = "all" ] || [ "$LEG" = "g16" ]; then expected=$((expected + EXPECTED_G16)); fi
  if [ "$LEG" = "all" ] || [ "$LEG" = "c9" ]; then expected=$((expected + EXPECTED_C9)); fi
  local name seen observed
  for name in profile-install provider-start dsh-run:g16 g16-b1 g16-b2 g16-b3 g16-b4 g16-b5 \
              dsh-run:c9a dsh-run:c9b dsh-run:c9c c9-b1 c9-b2 c9-b3 c9-b4 isolation-live-state; do
    case "$LEG:$name" in
      g16:dsh-run:c9a|g16:dsh-run:c9b|g16:dsh-run:c9c|g16:c9-b1|g16:c9-b2|g16:c9-b3|g16:c9-b4) continue ;;
      c9:dsh-run:g16|c9:g16-b1|c9:g16-b2|c9:g16-b3|c9:g16-b4|c9:g16-b5) continue ;;
    esac
    seen="$(grep -cE "^(ok|FAIL|NOT RUN) +${name}( |$)" "$ART/checks.txt" 2>/dev/null || true)"
    if [ "$seen" != "1" ]; then
      completeness_problem "check-completeness: '$name' appears ${seen:-0} times (expected exactly 1)"
    fi
  done
  observed="$(check_count)"
  if [ "$observed" != "$expected" ]; then
    completeness_problem "leg-completeness: expected $expected checks for leg '$LEG', observed $observed"
  fi
  if [ -n "$COMPLETENESS_PROBLEMS" ]; then
    while IFS= read -r line; do
      if [ -n "$line" ]; then bad "$line"; fi
    done <<< "$COMPLETENESS_PROBLEMS"
    return 1
  fi
  return 0
}

abort_stage() {
  if [ "${PACT_P6_LANE_ABORT_STAGE:-}" = "$1" ]; then
    echo "p6-host-lane: SELF-TEST abort after stage '$1'" >&2
    completeness_guard || true
    exit 1
  fi
}

echo "p6-host-lane: REAL vs SCRIPTED disclosure"
echo "p6-host-lane:   SCRIPTED  the model (tools/plan_mode_lane_provider.py); the GUI user is"
echo "p6-host-lane:              tools/p6_lane_harness/; the reviewer's verdict is fixed JSON"
echo "p6-host-lane:   REAL      DSH $HOST_PIN headless runtime, plan-mode admission, the"
echo "p6-host-lane:              user-questions + approval seams, auto-review ordering, PACT gates"
echo "p6-host-lane: throwaway workdir: $WORK"
echo "p6-host-lane: leg: $LEG"

# --- Prerequisite: the scratch repo is the run's cwd (never this checkout) ----
if ! ( cd "$SCRATCH" && git init -q && git -c user.email=lane@example.invalid \
      -c user.name=lane commit -q --allow-empty -m init ); then
  echo "p6-host-lane: cannot initialise the throwaway git repo at $SCRATCH" >&2
  exit 1
fi

# --- Isolation snapshot: the live stores must not change ---------------------
SNAPSHOT_PY='
import hashlib, json, os, sys
home = os.environ.get("P6_REAL_HOME") or os.path.expanduser("~")
ent = {}
def add(path, label):
    try:
        st = os.stat(path)
        ent[label] = {"mtime": int(st.st_mtime), "size": st.st_size}
    except OSError:
        ent[label] = None
add(os.path.join(home, ".pact", "pact-harness", "dsh-activation.json"), "live-activation")
add(os.path.join(home, ".dsh", "profiles"), "live-profiles")
add(os.path.join(home, ".claude", "pact-sessions"), "live-pact-sessions")
try:
    listing = sorted(os.listdir(os.path.join(home, ".dsh", "profiles")))
except OSError:
    listing = []
ent["live-profile-names"] = listing
data = json.dumps(ent, sort_keys=True)
print(hashlib.sha256(data.encode()).hexdigest())
'
snapshot() { P6_REAL_HOME="$REAL_HOME" "$PYTHON" -c "$SNAPSHOT_PY"; }
LIVE_PRE="$(snapshot 2>/dev/null || true)"
if [ -z "$LIVE_PRE" ]; then
  echo "p6-host-lane: cannot snapshot the live state" >&2
  exit 1
fi
echo "p6-host-lane: live-state pre snapshot $LIVE_PRE"

# --- Provider -----------------------------------------------------------------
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
"$PYTHON" "$ROOT/tools/plan_mode_lane_provider.py" --port "$PORT" --log "$ART/model.log" &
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
echo "p6-host-lane: scripted provider on 127.0.0.1:$PORT (model.log)"

# --- Install the throwaway profiles -------------------------------------------
# install_profile <profile> <mount-lane-harness 0|1> <add-auto-review-bundle 0|1>
install_profile() {
  local profile="$1" harness="$2" auto="$3"
  if ! "$DSH" --profile "$profile" --from-default-profile headless --dump-config \
        > "$ART/dump-$profile.yml" 2> "$ART/dump-$profile.err"; then
    return 1
  fi
  # PACT_P6_LANE_SKIP_HARNESS=1 is the NOT RUN-path self test: without the
  # scripted user, plan mode is never entered and the g16 checks MUST become
  # named NOT RUN rather than a green run.
  if [ "$harness" = "1" ] && [ "${PACT_P6_LANE_SKIP_HARNESS:-}" != "1" ]; then
    if ! "$DSH" plugin --profile "$profile" add "$ROOT/tools/p6_lane_harness" \
          > "$ART/plugin-add-$profile.log" 2>&1; then
      return 1
    fi
  fi
  if [ "$auto" = "1" ]; then
    if ! "$PYTHON" - "$DSH_HOME/profiles/$profile/package.json" <<'PYAUTO'
import json, sys
path = sys.argv[1]
with open(path) as handle:
    data = json.load(handle)
bundles = data.setdefault('dsh', {}).setdefault('profile', {}).setdefault('bundles', [])
name = '@deepseek-ai/dsh-experimental-auto-review'
if name not in bundles:
    bundles.append(name)
with open(path, 'w') as handle:
    json.dump(data, handle, indent=2)
    handle.write('\n')
PYAUTO
    then return 1; fi
  fi
  if ! ( cd "$ROOT" && "$PYTHON" -m pact_harness install dsh \
        --profile "$profile" --dsh-home "$DSH_HOME" --dsh-cli "$DSH" ) \
        > "$ART/install-$profile.log" 2>&1; then
    return 1
  fi
  return 0
}

INSTALL_OK=1
if [ "$LEG" = "all" ] || [ "$LEG" = "g16" ]; then
  if ! install_profile "$PROFILE_PLAN" 1 0; then INSTALL_OK=0; fi
fi
if [ "$LEG" = "all" ] || [ "$LEG" = "c9" ]; then
  if ! install_profile "$PROFILE_C9" 0 1; then INSTALL_OK=0; fi
fi
read_bundles() {
  "$PYTHON" -c 'import json,sys;print(",".join(json.load(open(sys.argv[1]))["dsh"]["profile"]["bundles"]))' "$1" 2>/dev/null || true
}
if [ "$INSTALL_OK" = "1" ] && { [ "$LEG" = "all" ] || [ "$LEG" = "g16" ]; } \
   && [ "${PACT_P6_LANE_SKIP_HARNESS:-}" != "1" ]; then
  case "$(read_bundles "$DSH_HOME/profiles/$PROFILE_PLAN/package.json")" in
    *p6-lane-harness*) ;;
    *) INSTALL_OK=0 ;;
  esac
fi
if [ "$INSTALL_OK" = "1" ] && { [ "$LEG" = "all" ] || [ "$LEG" = "c9" ]; }; then
  case "$(read_bundles "$DSH_HOME/profiles/$PROFILE_C9/package.json")" in
    *"$AUTO_REVIEW_BUNDLE"*) ;;
    *) INSTALL_OK=0 ;;
  esac
fi
if [ "$INSTALL_OK" = "1" ]; then
  ok "profile-install  throwaway profiles installed (leg $LEG; install rc + declared bundles verified)"
else
  bad "profile-install  the throwaway profile install failed (see install-*.log / plugin-add-*.log)"
  tail -5 "$ART"/install-*.log 2>/dev/null >&2 || true
fi
ok "provider-start  scripted provider on 127.0.0.1:$PORT"
abort_stage install

# --- Run helper ---------------------------------------------------------------
RUN_G16_RC=99; RUN_C9A_RC=99; RUN_C9B_RC=99; RUN_C9C_RC=99
G16_ACTIVATION_RECORD=""
# run_leg <MARKER> <profile> [dsh app flags...]
run_leg() {
  local marker="$1" profile="$2"
  shift 2
  local rc=99
  set +e
  ( cd "$SCRATCH" && HOME="$WORK/home" CLAUDE_CONFIG_DIR='' CLAUDE_PROJECT_DIR="$SCRATCH" \
      DEEPSEEK_API_KEY=mock-key DEEPSEEK_BASE_URL="http://127.0.0.1:$PORT" \
      P6_LANE_LOG="$ART/lane-$marker.jsonl" \
      "$DSH" --profile "$profile" --json "$@" "P6-LANE-$marker:run" \
      > "$ART/run-$marker.jsonl" 2> "$ART/run-$marker.err" )
  rc=$?
  set -e
  return "$rc"
}

if [ "$LEG" = "all" ] || [ "$LEG" = "g16" ]; then
  if run_leg G16 "$PROFILE_PLAN"; then RUN_G16_RC=0; else RUN_G16_RC=$?; fi
  if [ "$RUN_G16_RC" = "0" ]; then
    ok "dsh-run:g16  dsh exited 0"
  else
    bad "dsh-run:g16  dsh exited $RUN_G16_RC (see run-G16.err)"
  fi
  # Snapshot the activation record before the c9 legs overwrite it: the capture
  # repair witness belongs to this plan-profile run.
  if [ -f "$PACT_HOME/pact-harness/dsh-activation.json" ]; then
    G16_ACTIVATION_RECORD="$ART/activation-G16.json"
    cp -f "$PACT_HOME/pact-harness/dsh-activation.json" "$G16_ACTIVATION_RECORD" 2>/dev/null || true
  fi
  abort_stage g16-run
fi

if [ "$LEG" = "all" ] || [ "$LEG" = "c9" ]; then
  if run_leg C9A "$PROFILE_C9" --permission-mode auto --approval-policy ask; then RUN_C9A_RC=0; else RUN_C9A_RC=$?; fi
  if [ "$RUN_C9A_RC" = "0" ]; then ok "dsh-run:c9a  reviewer-allow + approval-policy ask exited 0"; else bad "dsh-run:c9a  dsh exited $RUN_C9A_RC (see run-C9A.err)"; fi
  if run_leg C9B "$PROFILE_C9" --permission-mode auto --approval-policy never; then RUN_C9B_RC=0; else RUN_C9B_RC=$?; fi
  if [ "$RUN_C9B_RC" = "0" ]; then ok "dsh-run:c9b  reviewer-deny + approval-policy never exited 0"; else bad "dsh-run:c9b  dsh exited $RUN_C9B_RC (see run-C9B.err)"; fi
  if run_leg C9C "$PROFILE_C9" --permission-mode auto --approval-policy never; then RUN_C9C_RC=0; else RUN_C9C_RC=$?; fi
  if [ "$RUN_C9C_RC" = "0" ]; then ok "dsh-run:c9c  reviewer-allow + PACT-allow under never exited 0"; else bad "dsh-run:c9c  dsh exited $RUN_C9C_RC (see run-C9C.err)"; fi
  abort_stage c9-run
fi

# --- Post snapshot ------------------------------------------------------------
LIVE_POST="$(snapshot 2>/dev/null || true)"
if [ -n "$LIVE_PRE" ] && [ "$LIVE_PRE" = "$LIVE_POST" ]; then
  ok "isolation-live-state  the sampled live stores (activation record, ~/.dsh/profiles, ~/.claude/pact-sessions) are unchanged ($LIVE_PRE)"
else
  bad "isolation-live-state  the live state changed during the run (pre=$LIVE_PRE post=$LIVE_POST)"
fi
abort_stage isolation

# --- The semantic checker (embedded, reads facts; asserts every B observable) --
cat > "$ART/p6_lane_check.py" <<'PYCHECK'
import json
import os
import subprocess
import sys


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


def read_jsonl(path):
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


def session_rows(path):
    """The durable session log is zstd-framed JSONL; decompress and parse it."""
    if not path or not os.path.isfile(path):
        return []
    try:
        raw = subprocess.run(['zstd', '-dc', path], capture_output=True, text=True,
                             timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return []
    if raw.returncode != 0:
        return []
    rows = []
    for line in raw.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def resolve_session_dir(dsh_home, sid):
    if not sid:
        return ''
    bare = sid[8:] if sid.startswith('session-') else sid
    root = os.path.join(dsh_home, 'sessions')
    if not os.path.isdir(root):
        return ''
    for slug in os.listdir(root):
        for name in (sid, bare):
            candidate = os.path.join(root, slug, name)
            if os.path.isdir(candidate):
                return candidate
    return ''


def session_log_path(session_dir):
    if not session_dir:
        return ''
    return os.path.join(session_dir, 'session.v4.jsonl.zstd')


def events(rows, kind):
    return [row for row in rows if row.get('type') == kind]


def data_of(row):
    return row.get('data') if isinstance(row.get('data'), dict) else {}


def session_id(run_rows):
    for row in run_rows:
        if row.get('type') == 'session' and row.get('sessionId'):
            return str(row['sessionId'])
    return ''


def tool_result_text(data):
    message = data.get('message') if isinstance(data.get('message'), dict) else {}
    content = message.get('content') if isinstance(message.get('content'), list) else []
    parts = []
    for block in content:
        if isinstance(block, dict) and isinstance(block.get('text'), str):
            parts.append(block['text'])
    return '\n'.join(parts)


def role_rows(model_rows, role):
    return [row for row in model_rows if row.get('state', {}).get('role') == role]


PASS_TEXT = 'Plan approved'
MERGE_TEXT = 'Merge/close/force-push/branch-delete requires user approval'


def check_g16_capture(facts, checks):
    """G16-B5: the agent-scoped capture is witnessed on the real host record."""
    # The post-g16 copy of PACT_HOME/pact-harness/dsh-activation.json: the c9
    # legs run afterwards and would otherwise overwrite the record.
    record_path = facts.get('g16_activation_record') or ''
    record = None
    try:
        with open(record_path) as handle:
            record = json.load(handle)
    except (OSError, ValueError):
        record = None
    tools = record.get('tools') if isinstance(record, dict) else None
    scope = tools.get('scope') if isinstance(tools, dict) else None
    names = tools.get('names') if isinstance(tools, dict) else None
    if not isinstance(names, list):
        notrun(checks, 'g16-b5', 'no activation record with a tools.names list at %s '
               '(the capture repair is not witnessed by this run)' % record_path)
    elif scope != 'agent':
        bad(checks, 'g16-b5', 'activation record tools.scope=%r, expected %r (%s); the '
            'agent-scoped capture did not land' % (scope, 'agent', record_path))
    elif 'exit_plan_mode' not in names:
        bad(checks, 'g16-b5', 'activation record tools.scope=agent but the preset tool '
            'exit_plan_mode is missing from %d captured names (%s)'
            % (len(names), record_path))
    else:
        ok(checks, 'g16-b5', 'activation record captured scope=agent with %d names, '
           'including the preset tool exit_plan_mode (%s)' % (len(names), record_path))


def check_g16(facts, checks):
    check_g16_capture(facts, checks)
    rows = session_rows(facts.get('g16_session_log') or '')
    lane_rows = read_jsonl(facts.get('g16_lane_log') or '')
    if not rows:
        notrun(checks, 'g16-b1', 'no durable session log under %s (run rc=%s); the '
               'session-log primitive is unavailable'
               % (facts.get('g16_session_dir') or '?', facts.get('g16_rc')))
        for name in ('g16-b2', 'g16-b3', 'g16-b4'):
            notrun(checks, name, 'no durable session log to assert from')
        return

    plan_enter = [row for row in lane_rows if row.get('kind') == 'plan-enter']
    asks = [row for row in lane_rows if row.get('kind') == 'user-questions-request']
    plan_asks = [row for row in asks
                 if any((q.get('intent') or {}).get('kind') == 'plan-review'
                        for q in row.get('questions', []))]
    calls = [data_of(row) for row in events(rows, 'tool/call')
             if data_of(row).get('name') == 'exit_plan_mode']
    results = [data_of(row) for row in events(rows, 'tool/result')]
    approval_asks = [data_of(row) for row in events(rows, 'approval/asked')]
    plan_modes = events(rows, 'plan/mode')

    # G16-B1: exactly one native plan-review ask, matched to the call by callId.
    if not plan_enter or plan_enter[-1].get('outcome') in (None, 'unavailable', 'error'):
        gap = ('the planMode service was unavailable or the harness never entered plan '
               'mode (%s); the native plan-review ask cannot be attempted'
               % json.dumps(plan_enter[:1])[:160])
        for name in ('g16-b1', 'g16-b2', 'g16-b3', 'g16-b4'):
            notrun(checks, name, gap)
        return
    if len(plan_asks) != 1:
        bad(checks, 'g16-b1', 'expected exactly 1 native plan-review ask, observed %d (lane log)'
            % len(plan_asks))
    elif len(calls) != 1:
        bad(checks, 'g16-b1', 'expected exactly 1 exit_plan_mode call, observed %d' % len(calls))
    else:
        question = next((q for q in plan_asks[0].get('questions', [])
                         if (q.get('intent') or {}).get('kind') == 'plan-review'), {})
        same_call = (question.get('intent') or {}).get('callId') == calls[0].get('callId')
        options = question.get('options') or []
        if same_call and 'Approve' in options:
            ok(checks, 'g16-b1', 'one native plan-review ask, callId %s matches the call, '
               'options %s' % (calls[0].get('callId'), options))
        else:
            bad(checks, 'g16-b1', 'ask/call mismatch: ask callId=%r vs call callId=%r, options=%r'
                % ((question.get('intent') or {}).get('callId'), calls[0].get('callId'), options))

    # G16-B2: exactly one exit_plan_mode call; its result is the approved text.
    call_id = calls[0].get('callId') if calls else None
    matching = [data for data in results
                if (data.get('message') or {}).get('toolCallId') == call_id]
    if len(calls) != 1:
        bad(checks, 'g16-b2', 'expected exactly 1 exit_plan_mode tool/call, observed %d' % len(calls))
    elif len(matching) != 1:
        bad(checks, 'g16-b2', 'no tool/result matched the exit_plan_mode callId %r' % call_id)
    else:
        message = matching[0].get('message') or {}
        text = tool_result_text(matching[0])
        if message.get('isError') is False and text.startswith(PASS_TEXT):
            ok(checks, 'g16-b2', 'one exit_plan_mode call; result isError=false: %r' % text[:80])
        else:
            bad(checks, 'g16-b2', 'result is not the approved text: isError=%r text=%r'
                % (message.get('isError'), text[:120]))

    # G16-B3: the native-ask premise -- no approval/asked event fires for
    # exit_plan_mode. This is NOT defer evidence: no PACT gate asks about
    # exit_plan_mode today, so the absence is a premise check, not a witness
    # that PACT's ask was suppressed. The G-16 defer itself is witnessed
    # class-A at the sink (adapters/dsh/test/wire.test.js).
    plan_approval_asks = [row for row in approval_asks
                          if row.get('toolName') == 'exit_plan_mode']
    if plan_approval_asks:
        bad(checks, 'g16-b3', 'an approval ask fired for exit_plan_mode %d time(s): %r'
            % (len(plan_approval_asks), plan_approval_asks[:1]))
    else:
        ok(checks, 'g16-b3', 'zero approval/asked events for exit_plan_mode (native-ask '
           'premise, not defer evidence); %d approval/asked event(s) total' % len(approval_asks))

    # G16-B4: plan mode was genuinely active before the call.
    call_seq = None
    for row in events(rows, 'tool/call'):
        if data_of(row).get('name') == 'exit_plan_mode':
            call_seq = row.get('seq')
            break
    active_before = [row.get('seq') for row in plan_modes
                     if (row.get('data') or {}).get('active') is True and call_seq is not None
                     and (row.get('seq') or 0) < call_seq]
    exited_after = [row.get('seq') for row in plan_modes
                    if (row.get('data') or {}).get('active') is False and call_seq is not None
                    and (row.get('seq') or 0) > call_seq]
    if active_before:
        ok(checks, 'g16-b4', 'plan/mode {active:true} at seq %s precedes the call at seq %s '
           '(exit recorded after: %s -- the approved exit commits at the next accepted '
           'pre-step; absence is informational)'
           % (active_before[-1], call_seq,
              ('yes seq %s' % exited_after[-1]) if exited_after else 'no'))
    else:
        bad(checks, 'g16-b4', 'no plan/mode {active:true} before the exit_plan_mode call '
            '(plan event sequences: %r)' % [row.get('seq') for row in plan_modes][:6])


def check_c9(facts, checks):
    model_rows = read_jsonl(facts.get('model_log') or '')
    runners = {}
    for key in ('c9a', 'c9b', 'c9c'):
        run_rows = read_jsonl(facts.get('%s_run' % key) or '')
        sid = session_id(run_rows)
        session_dir = resolve_session_dir(facts.get('dsh_home') or '', sid)
        runners[key] = {'rows': session_rows(session_log_path(session_dir)),
                        'session_dir': session_dir}

    # C9-B1: the reviewer saw the pending call, before the model request that
    # carries its result. The provider log is the retained-history witness.
    reviewer = role_rows(model_rows, 'reviewer')
    seen = [row for row in reviewer
            if (row.get('state', {}).get('sees') or {}).get('force_push') is True
            and (row.get('state', {}).get('sees') or {}).get('tool_bash') is True]
    main_after = [row for row in model_rows
                  if row.get('state', {}).get('role') == 'c9a'
                  and row.get('state', {}).get('step', 0) >= 1]
    if not seen:
        notrun(checks, 'c9-b1', 'no reviewer request retained the force-push call '
               '(reviewer requests observed: %d)' % len(reviewer))
    elif not main_after or seen[0].get('n', 0) > main_after[0].get('n', 0):
        bad(checks, 'c9-b1', 'the reviewer request (n=%s) did not precede the result-carrying '
            'model request (n=%s)'
            % (seen[0].get('n'), main_after[0].get('n') if main_after else None))
    else:
        ok(checks, 'c9-b1', 'reviewer request n=%s retained the exact call (bash + force-push '
           'arguments) and precedes the result request n=%s'
           % (seen[0].get('n'), main_after[0].get('n')))

    # C9-B2: the PACT deny survives the reviewer allow (c9a).
    c9a_results = [data_of(row) for row in events(runners['c9a']['rows'], 'tool/result')]
    if not c9a_results:
        notrun(checks, 'c9-b2', 'no c9a tool/result in %s'
               % (runners['c9a']['session_dir'] or 'no session dir'))
    else:
        result = c9a_results[-1]
        text = tool_result_text(result)
        error = result.get('error') or {}
        if MERGE_TEXT in text and (result.get('message') or {}).get('isError') is True \
                and error.get('code') != 'AUTO_REVIEW_DENIED':
            ok(checks, 'c9-b2', 'the reviewer allowed and PACT merge_guard_pre deny '
               'survived (isError=true, PACT text, not auto-review)')
        else:
            bad(checks, 'c9-b2', 'the PACT deny did not survive: isError=%r error=%r text=%r'
                % ((result.get('message') or {}).get('isError'), error, text[:120]))

    # C9-B3: reviewer deny + approval-policy never short-circuits before the bridge.
    c9b_rows = runners['c9b']['rows']
    c9b_results = [data_of(row) for row in events(c9b_rows, 'tool/result')]
    policies = [data_of(row) for row in events(c9b_rows, 'approval/policy')]
    never = any(row.get('policy') == 'never' for row in policies)
    if not c9b_results:
        notrun(checks, 'c9-b3', 'no c9b tool/result in %s'
               % (runners['c9b']['session_dir'] or 'no session dir'))
    else:
        error = c9b_results[-1].get('error') or {}
        if error.get('code') == 'AUTO_REVIEW_DENIED' and never:
            ok(checks, 'c9-b3', 'reviewer deny + approval-policy never => %s/%s before the '
               'bridge; %d approval/asked event(s)'
               % (error.get('name'), error.get('code'),
                  len(events(c9b_rows, 'approval/asked'))))
        else:
            bad(checks, 'c9-b3', 'expected AUTO_REVIEW_DENIED under policy never; got error=%r '
                'policy-never=%r' % (error, never))

    # C9-B4: the allow/allow branch under approval-policy never resolves without
    # an approval ask. DESIGN CORRECTION carried in the detail (recorded in
    # docs/review/p6-plan-mode-lane.md): design section 6.2 expected the reviewer
    # ask to be rejected here, but on 0.2.2-rc.5 an allow returns downstream
    # before the ask branch (auto-review/src/index.ts:775) and deny+never
    # short-circuits before next() (:770), so the ask branch is unreachable under
    # the never policy. The asserted observable is the host contract: the call
    # resolves (executes) with no approval ask, never left hanging.
    c9c_rows = runners['c9c']['rows']
    c9c_results = [data_of(row) for row in events(c9c_rows, 'tool/result')]
    c9c_asks = events(c9c_rows, 'approval/asked')
    if not c9c_results:
        notrun(checks, 'c9-b4', 'no c9c tool/result in %s'
               % (runners['c9c']['session_dir'] or 'no session dir'))
    elif c9c_asks:
        bad(checks, 'c9-b4', 'allow/allow under never produced %d approval/asked event(s)'
            % len(c9c_asks))
    else:
        message = c9c_results[-1].get('message') or {}
        text = tool_result_text(c9c_results[-1])
        if message.get('isError') is False and 'p6-c9-allow' in text:
            ok(checks, 'c9-b4', 'allow/allow under never resolves without an ask (the call '
               'executed, zero approval/asked). DESIGN CORRECTION: the APPROVAL_REJECTED '
               'branch is unreachable under never on this host build (:775 allow -> '
               'downstream; :770 deny+never -> short-circuit)')
        else:
            bad(checks, 'c9-b4', 'allow/allow under never did not resolve cleanly: isError=%r '
                'text=%r' % (message.get('isError'), text[:120]))


def main():
    with open(sys.argv[1]) as handle:
        facts = json.load(handle)
    checks = facts['checks_path']
    leg = facts.get('leg') or 'all'
    if leg in ('all', 'g16'):
        check_g16(facts, checks)
    if leg in ('all', 'c9'):
        check_c9(facts, checks)
    return 0


if __name__ == '__main__':
    sys.exit(main())
PYCHECK

G16_SESSION_DIR=""
G16_SESSION_LOG=""
if [ "$LEG" = "all" ] || [ "$LEG" = "g16" ]; then
  G16_SID="$("$PYTHON" - "$ART/run-G16.jsonl" <<'PYRES'
import json, sys
try:
    with open(sys.argv[1], errors='replace') as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get('type') == 'session' and row.get('sessionId'):
                print(row['sessionId'])
                break
except OSError:
    pass
PYRES
)"
  if [ -n "$G16_SID" ]; then
    G16_SESSION_DIR="$("$PYTHON" - "$DSH_HOME" "$G16_SID" <<'PYSESS'
import os, sys
root, sid = sys.argv[1], sys.argv[2]
bare = sid[8:] if sid.startswith('session-') else sid
base = os.path.join(root, 'sessions')
if os.path.isdir(base):
    for slug in os.listdir(base):
        for name in (sid, bare):
            candidate = os.path.join(base, slug, name)
            if os.path.isdir(candidate):
                print(candidate)
                raise SystemExit(0)
print('')
PYSESS
)"
    G16_SESSION_LOG="$G16_SESSION_DIR/session.v4.jsonl.zstd"
  fi
fi

FACTS="$ART/p6-lane-facts.json"
P6_ART="$ART" P6_LEG="$LEG" P6_WORK="$WORK" P6_DSH_HOME="$DSH_HOME" \
P6_PACT_HOME="$PACT_HOME" P6_G16_ACTIVATION="$G16_ACTIVATION_RECORD" \
P6_G16_DIR="$G16_SESSION_DIR" P6_G16_LOG="$G16_SESSION_LOG" \
P6_G16_RC="$RUN_G16_RC" P6_C9A_RC="$RUN_C9A_RC" P6_C9B_RC="$RUN_C9B_RC" \
P6_C9C_RC="$RUN_C9C_RC" \
"$PYTHON" - "$FACTS" <<'PYFACTS'
import json, os, sys
art = os.environ['P6_ART']
facts = {
    'checks_path': os.path.join(art, 'checks.txt'),
    'leg': os.environ['P6_LEG'],
    'art': art,
    'work': os.environ['P6_WORK'],
    'dsh_home': os.environ['P6_DSH_HOME'],
    'pact_home': os.environ['P6_PACT_HOME'],
    'g16_activation_record': os.environ['P6_G16_ACTIVATION'],
    'model_log': os.path.join(art, 'model.log'),
    'g16_session_dir': os.environ['P6_G16_DIR'],
    'g16_session_log': os.environ['P6_G16_LOG'],
    'g16_rc': int(os.environ['P6_G16_RC']),
    'g16_run': os.path.join(art, 'run-G16.jsonl'),
    'g16_lane_log': os.path.join(art, 'lane-G16.jsonl'),
    'c9a_run': os.path.join(art, 'run-C9A.jsonl'),
    'c9b_run': os.path.join(art, 'run-C9B.jsonl'),
    'c9c_run': os.path.join(art, 'run-C9C.jsonl'),
    'c9a_rc': int(os.environ['P6_C9A_RC']),
    'c9b_rc': int(os.environ['P6_C9B_RC']),
    'c9c_rc': int(os.environ['P6_C9C_RC']),
}
with open(sys.argv[1], 'w') as handle:
    json.dump(facts, handle, indent=2)
    handle.write('\n')
PYFACTS

# emit() writes each line to checks.txt; stdout is kept separate so a line
# cannot be counted twice (the completeness guard would fail its own lane).
"$PYTHON" "$ART/p6_lane_check.py" "$FACTS" > "$ART/checker.out" 2>&1
abort_stage checker

# --- Completeness guard -------------------------------------------------------
completeness_guard || true

# --- Report -------------------------------------------------------------------
FAILS="$(grep -c '^FAIL ' "$ART/checks.txt" 2>/dev/null || true)"
NOTRUNS="$(grep -c '^NOT RUN ' "$ART/checks.txt" 2>/dev/null || true)"
OBSERVED="$(check_count)"
echo "p6-host-lane: $OBSERVED checks -- $((OBSERVED - FAILS - NOTRUNS)) ok, $FAILS failed, $NOTRUNS NOT RUN"
mkdir -p "$OUT"
cp -f "$ART/checks.txt" "$OUT/checks.txt" 2>/dev/null || true
if [ "$FAILS" = "0" ] && [ "$NOTRUNS" = "0" ]; then
  echo "p6-host-lane: PASS"
  exit 0
fi
echo "p6-host-lane: FAIL (a NOT RUN is a failure: an unavailable host primitive is never a pass)"
exit 1
