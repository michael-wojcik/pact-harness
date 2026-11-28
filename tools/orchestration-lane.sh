#!/usr/bin/env bash
# orchestration-lane.sh -- prove a PACT session can bootstrap itself on DSH.
#
# This is the acceptance lane for the harness original premise: PACT own
# session-start ritual must run on DSH, not only its gates. It drives the real
# DSH runtime, the real bridge, the real vendored hooks and a scripted model
# provider, then asserts the observable results:
#
#   1. dsh exits 0 and the run ends with text PACT-OK
#   2. the run called the pact-bootstrap skill and pact_agent
#   3. the mirrored team roster contains the secretary
#   4. the unmodified bootstrap marker writer stamped bootstrap-complete
#
# No real model key is needed: the scripted provider answers the Anthropic
# Messages requests. The nightly model lane remains the real-model check.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${PACT_PYTHON:-python3}"
PROFILE="${PACT_ORCH_PROFILE:-pact-orchestration}"
# PACT_ORCH_REAL=1 skips the scripted provider and drives a real model turn.
# It requires DEEPSEEK_API_KEY; keyless mode is the CI-safe default.
REAL="${PACT_ORCH_REAL:-}"
DSH="$(command -v dsh || true)"
[ -n "$DSH" ] || { echo "orchestration-lane: dsh is not on PATH" >&2; exit 2; }
command -v pnpm >/dev/null 2>&1 || {
  echo "orchestration-lane: pnpm is not on PATH (the DSH plugin manager needs it)" >&2
  exit 2
}

WORK="$(mktemp -d)"
SERVER_PID=""
cleanup() {
  if [ -n "$SERVER_PID" ]; then kill "$SERVER_PID" 2>/dev/null || true; fi
  if [ -n "${PACT_ORCH_OUT:-}" ]; then
    mkdir -p "$PACT_ORCH_OUT"
    for artifact in run.jsonl run.err model.log install.log; do
      if [ -f "$WORK/$artifact" ]; then cp -f "$WORK/$artifact" "$PACT_ORCH_OUT/$artifact" || true; fi
    done
    cp -R "$PACT_HOME"/teams "$PACT_ORCH_OUT"/teams 2>/dev/null || true
    cp -R "$PACT_HOME"/pact-sessions "$PACT_ORCH_OUT"/pact-sessions 2>/dev/null || true
    cp -f "$PACT_HOME"/pact-harness/dsh-activation.json "$PACT_ORCH_OUT"/dsh-activation.json 2>/dev/null || true
    ls -la "$PACT_ORCH_OUT" >&2 || true
  fi
  rm -rf "$WORK"
}
trap cleanup EXIT

export DSH_HOME="$WORK/dsh"
export PACT_HOME="$WORK/pact"
export PYTHONPATH="$ROOT/python/src${PYTHONPATH:+:$PYTHONPATH}"
mkdir -p "$DSH_HOME" "$PACT_HOME"

echo "orchestration-lane: installing profile $PROFILE under $DSH_HOME"
if ! "$PYTHON" -m pact_harness install dsh --profile "$PROFILE" \
    --dsh-home "$DSH_HOME" --dsh-cli "$DSH" >"$WORK/install.log" 2>&1; then
  echo "orchestration-lane: install failed" >&2
  tail -10 "$WORK/install.log" >&2
  exit 1
fi

if [ -z "$REAL" ]; then
PORT="$("$PYTHON" - <<'PY'
import socket
sock = socket.socket()
sock.bind(('127.0.0.1', 0))
print(sock.getsockname()[1])
sock.close()
PY
)"
"$PYTHON" "$ROOT/tools/mock_model_provider.py" --port "$PORT" --log "$WORK/model.log" &
SERVER_PID=$!
for _ in $(seq 1 30); do
  if "$PYTHON" - "$PORT" <<'PY'
import socket, sys
sock = socket.socket()
sock.settimeout(0.2)
try:
    sock.connect(('127.0.0.1', int(sys.argv[1])))
except OSError:
    raise SystemExit(1)
finally:
    sock.close()
PY
  then break; fi
  sleep 0.2
done

fi

if [ -z "$REAL" ]; then
  set +e
  DEEPSEEK_API_KEY="mock-key" DEEPSEEK_BASE_URL="http://127.0.0.1:$PORT" \
    timeout 240 "$DSH" --profile "$PROFILE" --json \
    "Invoke your session-start bootstrap ritual now" >"$WORK/run.jsonl" 2>"$WORK/run.err"
  LANE_RC=$?
  set -e
else
  set +e
  timeout 420 "$DSH" --profile "$PROFILE" --json \
    "Invoke your session-start bootstrap ritual now" >"$WORK/run.jsonl" 2>"$WORK/run.err"
  LANE_RC=$?
  set -e
fi

"$PYTHON" - "$WORK" "$LANE_RC" <<'PY'
import glob
import json
import os
import sys
from pathlib import Path

work = Path(sys.argv[1])
lane_rc = int(sys.argv[2])
run = work / "run.jsonl"
events = []
if run.is_file():
    for line in run.read_text(errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue

tool_calls = [event.get("tool") for event in events if event.get("type") == "tool_call"]
final = next((event for event in reversed(events) if event.get("type") == "final"), {})
real = os.environ.get("PACT_ORCH_REAL", "") != ""
state = os.environ.get("PACT_HOME", "")
markers = glob.glob(os.path.join(state, "pact-sessions", "*", "*", "bootstrap-complete"))
rosters = glob.glob(os.path.join(state, "teams", "session-*", "config.json"))
secretary = []
for roster in rosters:
    try:
        data = json.loads(Path(roster).read_text())
    except (OSError, ValueError):
        continue
    names = [member.get("name") for member in data.get("members") or [] if isinstance(member, dict)]
    if "secretary" in names:
        secretary.append(roster)

final_text = str(final.get("text", "")).strip()
if real:
    print("orchestration-lane: real-model final: " + final_text[:300])
checks = [
    ("dsh exited 0", lane_rc == 0),
    (
        "run completed with a final answer" if real else "run ended with PACT-OK",
        bool(final_text) if real else final_text == "PACT-OK",
    ),
    ("pact-bootstrap skill called", "skill" in tool_calls),
    ("team task board used", "team_task_create" in tool_calls),
    ("pact_agent called", "pact_agent" in tool_calls),
    ("team roster contains secretary", bool(secretary)),
    ("bootstrap marker written", bool(markers)),
]
failed = [name for name, ok in checks if not ok]
for name, ok in checks:
    print(("ok   " if ok else "FAIL ") + name)
print("orchestration-lane: dsh rc=" + str(lane_rc) + " events=" + str(len(events)) + " toolCalls=" + str(tool_calls))
if failed:
    stderr = (work / "run.err").read_text(errors="replace") if (work / "run.err").is_file() else ""
    print("orchestration-lane: FAILED: " + ", ".join(failed))
    activation = Path(os.environ.get("PACT_HOME", "")) / "pact-harness" / "dsh-activation.json"
    if activation.is_file():
        try:
            print("orchestration-lane: activation " + json.dumps(json.loads(activation.read_text()))[:1200])
        except ValueError:
            pass
    model_log = work / "model.log"
    if model_log.is_file():
        print("orchestration-lane: requests:")
        for line in model_log.read_text(errors="replace").splitlines()[-5:]:
            print("  " + line[:400])
    if stderr.strip():
        print(stderr[-1500:])
    raise SystemExit(1)
print("orchestration-lane: OK")
PY
