#!/usr/bin/env bash
# state-contract-lane.sh -- HOME-sandboxed acceptance lane for P3 G-11
# (state neutrality, roadmap section 7).
#
# WHAT THIS PROVES (docs/architecture/p3-state-contract.md sections 3-4):
#   W2  pact paths/doctor report the canonical root, compat root and compat writes
#   W3  no durable write outside PACT_HOME except the four declared compat classes
#   W4  the lane is fresh-HOME safe: every probe is guarded and fails by name
#   W5  migrate-memory: backup, sha256, integrity, byte identity, symlink switch,
#       CLI resolution and rollback, on a 100MB-shaped copied store
#   W6  migrate-state moves the store, re-points the compat link, status resolves
#   W7  a real DSH session (scripted model) runs with HOME/CLAUDE_CONFIG_DIR
#       redirected and the team/task/memory flow passes
#
# HOW IT ISOLATES: every piece of state this lane creates lives under one mktemp
# directory. The whole process tree gets HOME, CLAUDE_CONFIG_DIR, DSH_HOME and
# the XDG caches pointed inside the throwaway PACT_HOME (design 2.3). XDG and
# HF_HOME are cache classes (PACT_HOME/cache), not new compat writes. The live
# stores are snapshotted before and after and must not move. The live journal
# and task DIGESTS are compared too: a concurrent writer makes the isolation
# check FAIL by design (a live writer falsifies the claim); CI runs quiet.
#
# WHAT IS SCRIPTED: the model (tools/memory_lane_provider.py, reused as the
# design says). Everything the calls touch is real: the DSH runtime, the
# bridge, the vendored hooks, the mirrored task file, the memory store, git.
# A leg the provider cannot drive is printed NOT RUN and counts as a failure.
#
# THE AUDITOR BITES FIRST: --selftest builds synthetic trees containing an
# escape, an unattributed write and a symlinked team directory and requires the
# auditor to FAIL each with its code. It runs before the live phases in CI, so
# a broken auditor cannot report green.
#
# Usage:  tools/state-contract-lane.sh [--selftest|--state|--migration|--all|--abort-probe]
#         (--abort-probe is the C1 witness: it must exit non-zero with a
#          leg-completeness failure, proving a short leg cannot report green.)
# Env:    PACT_DSH                     dsh executable (default: PATH, then the app bundle)
#         PACT_PYTHON                  interpreter for the harness (default: python3)
#         PACT_STATE_CONTRACT_LANE_OUT artifact dir (default: .state-contract-lane)
#         PACT_STATE_CONTRACT_LANE_KEEP=1 keep the throwaway dir and print its path
#
# Sourcing this script (e.g. `source tools/state-contract-lane.sh`) defines the
# sandbox helpers (`sandbox_env`, `migration_sandbox_env`) with zero side effects.

# C1 (cold review): a leg that aborts mid-phase must not report green. Each leg
# declares how many checks it emits; the dispatcher turns a short count into a
# failure (the whole-run totals are --selftest 10, --state 22, --migration 23,
# and --all 35).
EXPECTED_SELFTEST_CHECKS=9
EXPECTED_STATE_CHECKS=11
EXPECTED_MIGRATION_CHECKS=13

say() { printf "%s\n" "$*" | tee -a "$ART/checks.txt"; }
ok() { say "ok   $*"; }
bad() { say "FAIL $*"; }
notrun() { say "NOT RUN $*"; }

cleanup() {
  local rc=$?
  set +e
  if [ -n "$PROVIDER_PID" ]; then kill "$PROVIDER_PID" 2>/dev/null; fi
  if [ "$INSTALLED" = "1" ]; then
    ( cd "$ROOT" && PYTHONPATH="$ROOT/python/src" "$PYTHON" -m pact_harness uninstall dsh \
        --profile "$PROFILE" --dsh-home "${DSH_HOME:-}" --dsh-cli "${DSH:-}" ) >>"$ART/uninstall.log" 2>&1
  fi
  if [ -d "$ART" ]; then
    mkdir -p "$OUT"
    cp -f "$ART"/* "$OUT"/ 2>/dev/null
    if [ -d "${PACT_HOME:-}/tasks" ]; then cp -R "$PACT_HOME/tasks" "$OUT/tasks" 2>/dev/null; fi
    if [ -d "${PACT_HOME:-}/pact-sessions" ]; then cp -R "$PACT_HOME/pact-sessions" "$OUT/pact-sessions" 2>/dev/null; fi
  fi
  if [ "${PACT_STATE_CONTRACT_LANE_KEEP:-}" = "1" ]; then
    echo "state-contract-lane: kept $WORK" >&2
  else
    rm -rf "$WORK"
  fi
  exit "$rc"
}

# --- The embedded auditor ----------------------------------------------------
write_state_auditor() {
  cat > "$ART/state_audit.py" <<"PYAUDIT"
#!/usr/bin/env python3
# Classify durable writes in the sandbox and fail an escape or an orphan.
import os
import sys

# T-B1: the allowlists live in the shipped contract module and are bound to
# docs/state-contract.md by python/tests/test_state_contract.py; the auditor must
# not keep a second copy that can drift.
from pact_harness.state_contract import (
    AUDITOR_ALLOWED_COMPAT_HOME,
    AUDITOR_ALLOWED_PROJECT,
    AUDITOR_ALLOWED_PROJECT_LOCK,
    AUDITOR_ALLOWED_TOP,
    AUDITOR_ASSET_LINK_COMPAT_PART,
    AUDITOR_ASSET_LINK_TOP,
    AUDITOR_COMPAT_ROOT_TOP,
    AUDITOR_LANE_SCAFFOLDING,
)


def walk_files(root):
    if not os.path.isdir(root):
        return
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(dirnames):
            path = os.path.join(dirpath, name)
            if os.path.islink(path):
                yield path
        for name in sorted(filenames):
            yield os.path.join(dirpath, name)


def under(path, root):
    try:
        return os.path.commonpath([os.path.realpath(path), os.path.realpath(root)]) == os.path.realpath(root)
    except ValueError:
        return False


def classify(path, state, project, asset_root):
    real = os.path.realpath(path)
    asset_real = os.path.realpath(asset_root)
    rel = os.path.relpath(path, state)
    if not rel.startswith(".."):
        parts = rel.split(os.sep)
        top = parts[0]
        if top in ("teams", "tasks") and os.path.islink(path):
            return "SYMLINKED_TEAM", "a symlinked team/task component can write outside the mirror"
        # An asset link points at the read-only checkout (the plugin tree the
        # bridge links in). It is a reference, not durable state, so it is
        # allowed only where the bridge installs such links.
        if os.path.islink(path) and (real == asset_real or real.startswith(asset_real + os.sep)):
            # S1: an asset link is allowed only in the declared install
            # locations; a checkout-targeting symlink anywhere else is an escape.
            if top in AUDITOR_ASSET_LINK_TOP:
                return None, None
            if top == AUDITOR_COMPAT_ROOT_TOP and AUDITOR_ASSET_LINK_COMPAT_PART in parts:
                return None, None
            return "ESCAPE", "asset link outside the declared install locations"
        # A dangling link writes nothing; package managers leave such links in
        # their cache. Only the declared cache class gets this allowance.
        if os.path.islink(path) and top == "cache" and not os.path.exists(real):
            return None, None
        if os.path.islink(path) and not under(real, state):
            return "ESCAPE", "symlink target is outside PACT_HOME"
        if top in AUDITOR_ALLOWED_TOP:
            return None, None
        if top == AUDITOR_COMPAT_ROOT_TOP:
            if any(part in AUDITOR_ALLOWED_COMPAT_HOME for part in parts):
                return None, None
            return "UNATTRIBUTED", "under claude-compat but not a declared home compat class"
        return "UNATTRIBUTED", "inside PACT_HOME with no declared class"
    if under(real, state):
        return None, None
    if under(path, project):
        relp = os.path.relpath(path, project)
        # T-B1: exactly the declared project-memory write and its lock. The old
        # root-CLAUDE.md clause had no writer and is removed.
        if relp in AUDITOR_ALLOWED_PROJECT or relp == AUDITOR_ALLOWED_PROJECT_LOCK:
            return None, None
        if relp.split(os.sep)[0] in AUDITOR_LANE_SCAFFOLDING:
            return None, None
        return "ESCAPE", "durable write outside PACT_HOME and outside the project memory file"
    return "ESCAPE", "durable write outside PACT_HOME"


def main(argv):
    state, project, asset_root = argv[1:4]
    findings = []
    for path in walk_files(state):
        code, detail = classify(path, state, project, asset_root)
        if code:
            findings.append((code, path, detail))
    for path in walk_files(project):
        code, detail = classify(path, state, project, asset_root)
        if code:
            findings.append((code, path, detail))
    seen = set()
    for code, path, detail in findings:
        key = (code, path)
        if key in seen:
            continue
        seen.add(key)
        print("%s\t%s\t%s" % (code, path, detail))
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
PYAUDIT
}

audit() {
  "$PYTHON" "$ART/state_audit.py" "$1" "$2" "$ROOT" > "$ART/audit-$3.txt" 2>&1
}

# S1: the checkout is the read-only asset root; the lane observes it so an
# accidental write into the checkout is visible, not inferred.
checkout_snapshot() {
  # Pin HOME: after sandbox_env the lane runs with the compat home, which has no
  # user global gitignore, so the same tree would list .claude/ as untracked.
  if HOME="$REAL_HOME" git -C "$ROOT" status --porcelain > "$1" 2>/dev/null; then
    return 0
  fi
  echo "GIT-STATUS-FAILED" > "$1"
  return 1
}

checkout_equal() {
  cmp -s "$1" "$2"
}

check_count() {
  grep -cE "^(ok|FAIL|NOT RUN) " "$ART/checks.txt" 2>/dev/null || true
}

require_check_delta() {
  local label="$1"
  local before="$2"
  local expected="$3"
  local after delta
  after="$(check_count)"
  delta=$((after - before))
  if [ "$delta" -ne "$expected" ]; then
    bad "leg-completeness: $label emitted $delta of $expected checks (aborted mid-phase)"
  fi
}

# --- Shared helpers ----------------------------------------------------------
run_limited() {
  local secs="$1"
  shift
  "$PYTHON" - "$secs" "$@" <<"PYLIMIT"
import subprocess
import sys

seconds = float(sys.argv[1])
command = sys.argv[2:]
try:
    rc = subprocess.call(command, stdin=subprocess.DEVNULL, timeout=seconds)
except subprocess.TimeoutExpired:
    print("state-contract-lane: command timed out after %s seconds" % seconds, file=sys.stderr)
    rc = 124
sys.exit(rc)
PYLIMIT
}

# Structural snapshot of the LIVE stores, keyed off the real HOME captured above.
live_state_snapshot() {
  "$PYTHON" - "$REAL_HOME" "$ROOT/.claude" > "$1" <<"PYSNAP"
import hashlib
import json
import os
import sys

home, project_dir = sys.argv[1:3]
snapshot = {
    "journals": {},
    "tasks": {},
    "tasks_present": False,
    "memory_db": None,
    "backlog": None,
    # The contract's project memory is <project>/.claude/CLAUDE.md, and the
    # vendor writer may leave a .CLAUDE.md.lock beside it. Guarding a
    # nonexistent $ROOT/CLAUDE.md would make this check vacuous (F1).
    "project_memory_path": os.path.join(project_dir, "CLAUDE.md"),
    "project_memory": None,
    "project_memory_lock": None,
}


def digest_of(path):
    hasher = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def state_of(path):
    if not os.path.isfile(path):
        return "absent"
    return digest_of(path)


try:
    sessions = os.path.join(home, ".pact", "pact-sessions")
    if os.path.isdir(sessions):
        for dirpath, dirnames, filenames in os.walk(sessions):
            dirnames.sort()
            for name in sorted(filenames):
                if name == "session-journal.jsonl":
                    path = os.path.join(dirpath, name)
                    snapshot["journals"][path] = {"digest": digest_of(path), "size": os.path.getsize(path)}
    tasks = os.path.join(home, ".pact", "tasks")
    if os.path.isdir(tasks):
        snapshot["tasks_present"] = True
        for dirpath, dirnames, filenames in os.walk(tasks):
            dirnames.sort()
            for name in sorted(filenames):
                path = os.path.join(dirpath, name)
                snapshot["tasks"][path] = {"digest": digest_of(path), "size": os.path.getsize(path)}
    database = os.path.join(home, ".claude", "pact-memory", "memory.db")
    if os.path.isfile(database):
        stat = os.stat(database)
        snapshot["memory_db"] = {"size": stat.st_size, "mtime": int(stat.st_mtime)}
    backlog = os.path.join(home, ".claude", "pact-backlog")
    if os.path.isdir(backlog):
        entries = {}
        for name in sorted(os.listdir(backlog)):
            path = os.path.join(backlog, name)
            try:
                stat = os.stat(path)
            except OSError:
                continue
            entries[name] = {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
        snapshot["backlog"] = {"entries": len(entries), "detail": entries}
    snapshot["project_memory"] = state_of(os.path.join(project_dir, "CLAUDE.md"))
    snapshot["project_memory_lock"] = state_of(os.path.join(project_dir, ".CLAUDE.md.lock"))
except OSError as exc:
    print("state-contract-lane: cannot snapshot the live state: %s" % exc, file=sys.stderr)
    raise SystemExit(2)
print(json.dumps(snapshot, sort_keys=True))
PYSNAP
}

compare_live_state() {
  "$PYTHON" - "$ART/live-state-pre.json" "$ART/live-state-post.json" "$ART/checks.txt" <<"PYCMP"
import json
import sys

pre_path, post_path, checks_path = sys.argv[1:4]


def emit(line):
    print(line)
    with open(checks_path, "a") as handle:
        handle.write(line + "\n")


def ok(name, detail=""):
    emit("ok   " + name + ((" -- " + detail) if detail else ""))


def bad(name, detail=""):
    emit("FAIL " + name + ((" -- " + detail) if detail else ""))


def info(detail):
    emit("info " + detail)


try:
    with open(pre_path) as handle:
        pre = json.load(handle)
    with open(post_path) as handle:
        post = json.load(handle)
except (OSError, ValueError) as exc:
    bad("isolation-live-state", "cannot compare the snapshots: %s" % exc)
    raise SystemExit(0)

problems = []
for key, label in (("journals", "journal"), ("tasks", "task file")):
    before = pre.get(key) or {}
    after = post.get(key) or {}
    for path in sorted(set(after) - set(before)):
        problems.append("live %s added: %s" % (label, path))
    for path in sorted(set(before) - set(after)):
        problems.append("live %s removed: %s" % (label, path))
    # C5: compare the recorded digests too, not only the path sets.
    for path in sorted(set(before) & set(after)):
        if before[path].get("digest") != after[path].get("digest"):
            problems.append("live %s content changed during the run: %s" % (label, path))
if pre.get("memory_db") != post.get("memory_db"):
    problems.append("the live memory DB changed (%r -> %r)" % (pre.get("memory_db"), post.get("memory_db")))
if pre.get("backlog") != post.get("backlog"):
    problems.append("the live backlog changed (%r -> %r)" % (pre.get("backlog"), post.get("backlog")))
project_memory_path = post.get("project_memory_path") or "the live project memory"
if pre.get("project_memory") != post.get("project_memory"):
    problems.append("the live project memory changed during the run: %s" % project_memory_path)
if pre.get("project_memory_lock") != post.get("project_memory_lock"):
    problems.append("the live project-memory lock changed during the run")

if problems:
    bad("isolation-live-state", "; ".join(problems))
else:
    memory_path = post.get("project_memory_path") or "the live project memory"
    if post.get("project_memory") == "absent":
        memory_state = "live project memory genuinely absent before and after (%s)" % memory_path
    else:
        memory_state = "live project memory %s unchanged" % memory_path
    journals = len(pre.get("journals") or {})
    if pre.get("tasks_present"):
        task_state = "%d pre-existing task file(s) unchanged" % len(pre.get("tasks") or {})
    else:
        task_state = "no ~/.pact/tasks"
    db_state = "live memory DB unchanged" if pre.get("memory_db") else "no live memory DB"
    ok("isolation-live-state", "structural identity unchanged (path sets and digests): %d live journal(s), %s, %s, %s"
       % (journals, task_state, db_state, memory_state))
PYCMP
}

sandbox_env() {
  export PACT_HOME="$WORK/state"
  export HOME="$PACT_HOME/claude-compat/home"
  export CLAUDE_CONFIG_DIR="$PACT_HOME"
  export KIMI_CODE_HOME="$WORK/kimi-code-home"
  export ANTIGRAVITY_CONFIG_DIR="$WORK/antigravity-config"
  export DSH_HOME="$PACT_HOME/dsh"
  export XDG_CACHE_HOME="$PACT_HOME/cache/xdg"
  export XDG_CONFIG_HOME="$PACT_HOME/config/xdg"
  export npm_config_cache="$PACT_HOME/cache/npm"
  export HF_HOME="$PACT_HOME/cache/huggingface"
  # pnpm resolves its store and state from HOME on macOS; pin them into the
  # declared cache class so the package manager is not an unattributed writer.
  export PNPM_HOME="$PACT_HOME/cache/pnpm"
  export npm_config_store_dir="$PACT_HOME/cache/pnpm-store"
  export npm_config_state_dir="$PACT_HOME/cache/pnpm-state"
  export XDG_STATE_HOME="$PACT_HOME/cache/xdg-state"
  export XDG_DATA_HOME="$PACT_HOME/cache/xdg-data"
  export CLAUDE_PROJECT_DIR="$WORK/project"
  export PACT_TEST_MEMORY_DIR=""
  unset PACT_ADAPTER ANTIGRAVITY_PLUGIN_ROOT ANTIGRAVITY_CONVERSATION_ID ANTIGRAVITY_SESSION_ID AGY_SESSION_ID ANTIGRAVITY_APP_DATA_DIR ANTIGRAVITY_AGENT DSH_SESSION_ID DSH_PROFILE KIMI_CODE_SESSION_ID KIMI_PLUGIN_ROOT CLAUDE_PLUGIN_ROOT 2>/dev/null || true
  mkdir -p "$PACT_HOME" "$HOME" "$DSH_HOME" "$WORK/project"
}

migration_sandbox_env() {
  local mig="$WORK/migration"
  export PACT_HOME="$mig/state"
  export HOME="$mig/home"
  export CLAUDE_CONFIG_DIR="$PACT_HOME"
  export CLAUDE_PROJECT_DIR="$mig/project"
  export KIMI_CODE_HOME="$mig/kimi-code-home"
  export ANTIGRAVITY_CONFIG_DIR="$mig/antigravity-config"
  export DSH_HOME="$mig/dsh"
  export XDG_CACHE_HOME="$PACT_HOME/cache/xdg"
  export XDG_CONFIG_HOME="$PACT_HOME/config/xdg"
  export XDG_STATE_HOME="$PACT_HOME/cache/xdg-state"
  export XDG_DATA_HOME="$PACT_HOME/cache/xdg-data"
  export HF_HOME="$PACT_HOME/cache/huggingface"
  unset PACT_TEST_MEMORY_DIR PACT_ADAPTER ANTIGRAVITY_PLUGIN_ROOT ANTIGRAVITY_CONVERSATION_ID ANTIGRAVITY_SESSION_ID AGY_SESSION_ID ANTIGRAVITY_APP_DATA_DIR ANTIGRAVITY_AGENT DSH_SESSION_ID DSH_PROFILE KIMI_CODE_SESSION_ID KIMI_PLUGIN_ROOT CLAUDE_PLUGIN_ROOT 2>/dev/null || true
  mkdir -p "$HOME/.claude/pact-memory" "$PACT_HOME" "$mig/project"
}

allocate_port() {
  "$PYTHON" - <<"PYPORT"
import socket
sock = socket.socket()
sock.bind(("127.0.0.1", 0))
print(sock.getsockname()[1])
sock.close()
PYPORT
}

start_provider() {
  local port="$1"
  local log="$2"
  "$PYTHON" "$ROOT/tools/memory_lane_provider.py" --port "$port" --log "$log" \
    --plugin-root "$PLUGIN" --python "$PYTHON" &
  PROVIDER_PID=$!
  local ready=0
  for _ in $(seq 1 50); do
    if "$PYTHON" - "$port" <<"PYPING"
import socket
import sys
sock = socket.socket()
sock.settimeout(0.2)
try:
    sock.connect(("127.0.0.1", int(sys.argv[1])))
except OSError:
    raise SystemExit(1)
finally:
    sock.close()
PYPING
    then ready=1; break; fi
    sleep 0.2
  done
  [ "$ready" = "1" ]
}

# --- Selftest: the auditor must bite on each seeded case ---------------------
selftest() {
  local sel="$WORK/selftest"
  local state="$sel/state"
  local project="$sel/project"
  rm -rf "$sel"
  mkdir -p "$state/pact-sessions" "$state/claude-compat/home/.claude/pact-memory" "$project/.claude"
  printf "ok\n" > "$state/pact-sessions/session-journal.jsonl"
  printf "ok\n" > "$state/claude-compat/home/.claude/pact-memory/memory.db"
  printf "ok\n" > "$project/.claude/CLAUDE.md"
  # Seed each declared state class whose allowlist entry must be exercised.
  mkdir -p "$state/pact-memory/session-tracking" "$state/pact-filler-state" "$state/protocols" "$state/config/xdg" "$state/kimi-code/board/projects/project-hash/sessions/session-a-0123456789ab" "$state/antigravity/board/projects/project-hash/sessions/session-a-0123456789ab"
  printf "ok\n" > "$state/pact-memory/session-tracking/tracked.json"
  printf "ok\n" > "$state/pact-filler-state/session.json"
  printf "ok\n" > "$state/protocols/asset.md"
  printf "{}\n" > "$state/kimi-code/board/projects/project-hash/state.json"
  : > "$state/kimi-code/board/projects/project-hash/state.lock"
  printf '{"v":1,"type":"task_created","ts":"2026-01-01T00:00:00Z","event_id":"event-1","session_id":"session-a","task_id":"1","team":"pact-demo","subject":"Task"}\n' > "$state/kimi-code/board/projects/project-hash/sessions/session-a-0123456789ab/session-journal.jsonl"
  printf "{}\n" > "$state/antigravity/board/projects/project-hash/state.json"
  : > "$state/antigravity/board/projects/project-hash/state.lock"
  printf '{"v":1,"type":"task_created","ts":"2026-01-01T00:00:00Z","event_id":"event-1","session_id":"session-a","task_id":"1","team":"pact-demo","subject":"Task"}\n' > "$state/antigravity/board/projects/project-hash/sessions/session-a-0123456789ab/session-journal.jsonl"
  printf "ok\n" > "$state/config/xdg/settings.json"
  # S1: the two install-created asset links (the vendor's Claude-shaped protocol
  # link and the DSH profile's adapter link) are allowed in their locations.
  mkdir -p "$state/claude-compat/home/.claude/protocols" "$state/dsh/profiles/p/node_modules/@pact-harness"
  ln -s "$ROOT/vendor/pact-plugin/pact-plugin" "$state/claude-compat/home/.claude/protocols/pact-plugin"
  ln -s "$ROOT/adapters/dsh" "$state/dsh/profiles/p/node_modules/@pact-harness/dsh"
  if audit "$state" "$project" "selftest-clean"; then
    ok "selftest-clean: the auditor accepts an allowlisted sandbox"
  else
    bad "selftest-clean: the auditor rejected an allowlisted sandbox: $(tr "\n" " " < "$ART/audit-selftest-clean.txt")"
  fi

  printf "escape\n" > "$project/escape.txt"
  if audit "$state" "$project" "selftest-escape"; then
    bad "selftest-escape: an escape write was accepted"
  elif grep -q "^ESCAPE" "$ART/audit-selftest-escape.txt"; then
    ok "selftest-escape: the escape was refused with ESCAPE"
  else
    bad "selftest-escape: refused without the ESCAPE code"
  fi
  rm -f "$project/escape.txt"

  mkdir -p "$state/rogue"
  printf "orphan\n" > "$state/rogue/write.txt"
  if audit "$state" "$project" "selftest-unattributed"; then
    bad "selftest-unattributed: an unattributed write was accepted"
  elif grep -q "^UNATTRIBUTED" "$ART/audit-selftest-unattributed.txt"; then
    ok "selftest-unattributed: the orphan write was refused with UNATTRIBUTED"
  else
    bad "selftest-unattributed: refused without the UNATTRIBUTED code"
  fi
  rm -rf "$state/rogue"

  mkdir -p "$sel/outside" "$state/teams"
  ln -s "$sel/outside" "$state/teams/t1"
  if audit "$state" "$project" "selftest-symlink"; then
    bad "selftest-symlink: a symlinked team directory was accepted"
  elif grep -q "^SYMLINKED_TEAM" "$ART/audit-selftest-symlink.txt"; then
    ok "selftest-symlink: the symlinked team component was refused with SYMLINKED_TEAM"
  else
    bad "selftest-symlink: refused without the SYMLINKED_TEAM code"
  fi
  rm -f "$state/teams/t1"

  ln -s "$sel/outside" "$state/pact-filler-state/escape"
  if audit "$state" "$project" "selftest-filler-symlink"; then
    bad "selftest-filler-symlink: a filler-state escape was accepted"
  elif grep -q "^ESCAPE" "$ART/audit-selftest-filler-symlink.txt"; then
    ok "selftest-filler-symlink: a filler-state symlink escape was refused with ESCAPE"
  else
    bad "selftest-filler-symlink: refused without the ESCAPE code"
  fi
  rm -f "$state/pact-filler-state/escape"

  ln -s "$sel/outside" "$state/antigravity/board/escape"
  if audit "$state" "$project" "selftest-antigravity-board-symlink"; then
    bad "selftest-antigravity-board-symlink: an antigravity board symlink escape was accepted"
  elif grep -q "^ESCAPE" "$ART/audit-selftest-antigravity-board-symlink.txt"; then
    ok "selftest-antigravity-board-symlink: an antigravity board symlink escape was refused with ESCAPE"
  else
    bad "selftest-antigravity-board-symlink: refused without the ESCAPE code"
  fi
  rm -f "$state/antigravity/board/escape"

  mkdir -p "$state/agents"
  ln -s "$ROOT/adapters" "$state/agents/asset-link"
  if audit "$state" "$project" "selftest-asset-link"; then
    ok "selftest-asset-link: a checkout link under agents/ is accepted"
  else
    bad "selftest-asset-link: a checkout link under agents/ was refused"
  fi
  rm -f "$state/agents/asset-link"

  mkdir -p "$state/cache"
  ln -s "$ROOT/adapters" "$state/cache/checkout-link"
  if audit "$state" "$project" "selftest-asset-escape"; then
    bad "selftest-asset-escape: a checkout link under cache/ was accepted"
  elif grep -q "^ESCAPE" "$ART/audit-selftest-asset-escape.txt"; then
    ok "selftest-asset-escape: a checkout link outside agents|protocols is refused with ESCAPE"
  else
    bad "selftest-asset-escape: refused without the ESCAPE code"
  fi
  rm -f "$state/cache/checkout-link"

  printf "a\n" > "$ART/selftest-checkout-a.txt"
  printf "b\n" > "$ART/selftest-checkout-b.txt"
  if checkout_equal "$ART/selftest-checkout-a.txt" "$ART/selftest-checkout-b.txt"; then
    bad "selftest-checkout: differing checkout snapshots compared equal"
  else
    ok "selftest-checkout: a changed checkout snapshot is refused"
  fi
}

# --- Live phase: a real DSH session under the HOME sandbox --------------------
state_phase() {
  sandbox_env
  ok "sandbox-env: PACT_HOME=$PACT_HOME HOME=$HOME CLAUDE_CONFIG_DIR=$CLAUDE_CONFIG_DIR DSH_HOME=$DSH_HOME"

  if ! ( cd "$ROOT" && PYTHONPATH="$ROOT/python/src" "$PYTHON" -m pact_harness install dsh \
        --profile "$PROFILE" --dsh-home "$DSH_HOME" --dsh-cli "$DSH" ) >"$ART/state-install.log" 2>&1; then
    bad "state-profile-install: pact_harness install dsh failed (see state-install.log)"
    tail -20 "$ART/state-install.log" >&2
    return 1
  fi
  INSTALLED=1
  ok "state-profile-install: $PROFILE installed under $DSH_HOME"

  if ! ( cd "$WORK/project" && git init -q && git -c user.email=lane@example.invalid -c user.name=lane commit -q --allow-empty -m init ); then
    bad "state-project-repo: git init/commit failed in $WORK/project"
    return 1
  fi
  ok "state-project-repo: scratch git repo at $WORK/project"

  local port
  port="$(allocate_port)"
  if ! start_provider "$port" "$ART/model.log"; then
    bad "state-provider: the scripted provider did not open 127.0.0.1:$port"
    return 1
  fi
  ok "state-provider: scripted provider on 127.0.0.1:$port (model.log)"

  local rc
  set +e
  ( cd "$WORK/project" && DEEPSEEK_API_KEY=mock-key DEEPSEEK_BASE_URL="http://127.0.0.1:$port" \
      run_limited 420 "$DSH" --profile "$PROFILE" --json \
      "PACT-MEMORY-LANE:lead Run the G-11 state-contract scenario now." \
      >"$ART/state-run.jsonl" 2>"$ART/state-run.err" )
  rc=$?
  set -e
  kill "$PROVIDER_PID" 2>/dev/null || true
  wait "$PROVIDER_PID" 2>/dev/null || true
  PROVIDER_PID=""
  if [ "$rc" -eq 0 ]; then
    ok "state-dsh-run: dsh exited 0"
  else
    bad "state-dsh-run: dsh exited $rc (see state-run.err)"
  fi

  # T-S4: the W7 promise names the harvest flow as part of the sandbox run. The
  # vendored resolver must agree with the agent-shell env, and the lead journal
  # the secretary harvest reads must carry the scripted teammate's agent_handoff.
  local found_handoff=0
  local ctx resolved
  for ctx in "$PACT_HOME"/pact-sessions/*/*/pact-session-context.json; do
    [ -f "$ctx" ] || continue
    resolved="$("$PYTHON" "$HARVEST" resolve-session-dir --context-file "$ctx" 2>/dev/null)" || continue
    if "$PYTHON" - "$resolved" <<"PYHARVEST" >/dev/null 2>&1
import glob
import json
import os
import sys

session = sys.argv[1]
for path in glob.glob(os.path.join(session, "session-journal.jsonl")):
    with open(path, errors="replace") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get("type") == "agent_handoff":
                raise SystemExit(0)
raise SystemExit(1)
PYHARVEST
    then
      found_handoff=1
      break
    fi
  done
  if [ "$found_handoff" = "1" ]; then
    ok "harvest-input: pact_harvest resolves the sandbox session and its journal carries agent_handoff"
  else
    bad "harvest-input: no sandbox journal carried an agent_handoff row (resolver env or scenario failed)"
  fi

  # W2: the contract payload as reported from inside the sandbox.
  if "$PYTHON" -m pact_harness paths --json > "$ART/state-paths.json" 2> "$ART/state-paths.err"; then
    if "$PYTHON" - "$ART/state-paths.json" "$PACT_HOME" <<"PYPATHS"
import json
import os
import sys

path, state = sys.argv[1:3]
with open(path) as handle:
    data = json.load(handle)
state_real = os.path.realpath(state)
compat_real = os.path.realpath(os.path.join(state_real, "claude-compat"))
problems = []
if os.path.realpath(data.get("state_root") or "") != state_real:
    problems.append("state_root=%r, expected %r" % (data.get("state_root"), state))
if os.path.realpath(data.get("compat_root") or "") != compat_real:
    problems.append("compat_root=%r, expected %r" % (data.get("compat_root"), compat_real))
for class_id in ("memory-db", "backlog", "agent-memory"):
    entry = (data.get("compat_writes") or {}).get(class_id) or {}
    where = entry.get("path") or ""
    expected = os.path.join(compat_real, "home", ".claude")
    if not os.path.realpath(where).startswith(os.path.realpath(expected)):
        problems.append("%s resolved outside the compat root: %r" % (class_id, where))
if data.get("contract_artifact") != "docs/state-contract.md":
    problems.append("contract_artifact=%r" % (data.get("contract_artifact"),))
compat_writes = data.get("compat_writes") or {}
if set(compat_writes) != {"memory-db", "project-memory", "backlog", "agent-memory"}:
    problems.append("compat writes differ from the four declared classes: %r" % sorted(compat_writes))
rows = data.get("state_contract") or []
if len(rows) != 27:
    problems.append("state_contract has %d rows, expected 27" % len(rows))
filler = [row for row in rows if row.get("path") == "filler + acceptance-wait state"]
if len(filler) != 1 or filler[0].get("owner") != "PACT_HOME":
    problems.append("filler state is missing or not PACT_HOME-owned: %r" % filler)
board = [row for row in rows if row.get("path") == "Kimi PACT board"]
if len(board) != 1 or board[0].get("owner") != "PACT_HOME":
    problems.append("Kimi board state is missing or not PACT_HOME-owned: %r" % board)
journal = [row for row in rows if row.get("path") == "Kimi canonical HANDOFF journal"]
if len(journal) != 1 or journal[0].get("owner") != "PACT_HOME":
    problems.append("Kimi canonical journal is missing or not PACT_HOME-owned: %r" % journal)
antigravity_state = [row for row in rows if row.get("path") == "antigravity bridge state"]
if len(antigravity_state) != 1 or antigravity_state[0].get("owner") != "PACT_HOME":
    problems.append("antigravity bridge state is missing or not PACT_HOME-owned: %r" % antigravity_state)
antigravity_plugin = [row for row in rows if row.get("path") == "Antigravity plugin (host config)"]
if len(antigravity_plugin) != 1 or antigravity_plugin[0].get("owner") != "HOST":
    problems.append("Antigravity plugin row is missing or not HOST-owned: %r" % antigravity_plugin)
antigravity_board = [row for row in rows if row.get("path") == "Antigravity PACT board"]
if len(antigravity_board) != 1 or antigravity_board[0].get("owner") != "PACT_HOME":
    problems.append("Antigravity board state is missing or not PACT_HOME-owned: %r" % antigravity_board)
antigravity_journal = [row for row in rows if row.get("path") == "Antigravity canonical HANDOFF journal"]
if len(antigravity_journal) != 1 or antigravity_journal[0].get("owner") != "PACT_HOME":
    problems.append("Antigravity canonical journal is missing or not PACT_HOME-owned: %r" % antigravity_journal)
if problems:
    print("; ".join(problems))
    raise SystemExit(1)
print("state_root and three home compat writes resolve inside PACT_HOME")
PYPATHS
    then
      ok "paths-contract: state root, compat root and compat writes resolve inside PACT_HOME"
    else
      bad "paths-contract: the state-contract payload is wrong (see state-paths.json)"
    fi
  else
    bad "paths-contract: pact paths --json failed (see state-paths.err)"
  fi

  # W2/doctor: no state-contract error in the sandbox.
  if "$PYTHON" -m pact_harness doctor --json > "$ART/state-doctor.json" 2> "$ART/state-doctor.err"; then
    if "$PYTHON" - "$ART/state-doctor.json" <<"PYDOCTOR"
import json
import sys

with open(sys.argv[1]) as handle:
    data = json.load(handle)
errors = data.get("errors") or []
contract_errors = [item for item in errors if "compat" in item or "test_memory_dir" in item]
if contract_errors:
    print("; ".join(contract_errors))
    raise SystemExit(1)
print("doctor reported no state-contract error (%d total error(s))" % len(errors))
PYDOCTOR
    then
      ok "doctor-contract: doctor sees a consistent state contract in the sandbox"
    else
      bad "doctor-contract: doctor reported a state-contract error (see state-doctor.json)"
    fi
  else
    bad "doctor-contract: pact doctor --json exited non-zero (see state-doctor.err)"
  fi

  # W7: the scripted teammate stored a HANDOFF and completed a mirrored task.
  if "$PYTHON" - "$PACT_HOME" "$ART/checks.txt" <<"PYMIRROR"
import glob
import json
import os
import sys

state, checks = sys.argv[1:3]


def emit(line):
    print(line)
    with open(checks, "a") as handle:
        handle.write(line + "\n")


mirrors = sorted(glob.glob(os.path.join(state, "tasks", "session-*", "task-*.json")))
completed = []
for path in mirrors:
    try:
        with open(path) as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        continue
    metadata = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    if data.get("status") == "completed" and metadata.get("handoff"):
        completed.append((path, data))
if not mirrors:
    emit("FAIL mirror-task-file: no %s/tasks/session-*/task-*.json" % state)
elif not completed:
    emit("FAIL mirror-task-file: %d mirrored file(s), none completed with metadata.handoff" % len(mirrors))
else:
    path, data = completed[0]
    emit("ok   mirror-task-file: %s owner=%s status=completed with metadata.handoff" % (os.path.basename(path), data.get("owner")))
PYMIRROR
  then true; fi

  # Compat #1: a real vendored save lands under the compat root, never beside it.
  if printf "%s" "{\"project_id\": \"pact-harness\", \"goal\": \"state-contract lane\", \"context\": \"compat write\"}" | \
      "$PYTHON" "$MEM" save --stdin > "$ART/state-memory-save.json" 2> "$ART/state-memory-save.err"; then
    local pinned_dir="$HOME/.claude/pact-memory"
    if [ -f "$pinned_dir/memory.db" ]; then
      ok "compat-memory-write: the vendored save wrote under the compat root ($pinned_dir)"
    else
      bad "compat-memory-write: no memory.db under $pinned_dir after a vendored save"
    fi
  else
    bad "compat-memory-write: vendored save failed (see state-memory-save.err)"
  fi

  # W3: the audit. It fails an escape or an unattributed durable write.
  if audit "$PACT_HOME" "$WORK/project" "state"; then
    ok "audit: no escape and no unattributed durable write in the sandbox"
  else
    while IFS=$'\t' read -r code where detail; do
      [ -n "$code" ] && bad "audit-$code: $where ($detail)"
    done < "$ART/audit-state.txt"
  fi
}

# --- Migration phase: the 100MB-shaped store, in its own sandbox -------------
migration_phase() (
  set -euo pipefail
  migration_sandbox_env
  local mig="$WORK/migration"
  local source_db="$HOME/.claude/pact-memory/memory.db"

  local rows
  if ! rows="$("$PYTHON" - "$PLUGIN/skills/pact-memory" "$source_db" <<"PYGEN"
import os
import sys

skill_root, db = sys.argv[1:3]
sys.path.insert(0, skill_root)
import scripts.database as database

conn = database.sqlite3.connect(db)
database.init_schema(conn)
payload = "x" * (1024 * 1024)
rows = 0
while os.path.getsize(db) < 100 * 1024 * 1024:
    database.create_memory(
        conn,
        {"project_id": "pact-harness", "goal": "row %d" % rows, "context": payload},
    )
    conn.commit()
    rows += 1
conn.close()
print(rows)
PYGEN
  )"; then
    bad "migration-generate: cannot build the 100MB-shaped store"
    return 1
  fi
  ok "migration-generate: $rows row(s) in a $(stat -f %z "$source_db" 2>/dev/null || stat -c %s "$source_db")-byte store"
  local pre_sha
  pre_sha="$("$PYTHON" - "$source_db" <<"PYSHA"
import hashlib
import sys

digest = hashlib.sha256()
with open(sys.argv[1], "rb") as handle:
    for chunk in iter(lambda: handle.read(1 << 20), b""):
        digest.update(chunk)
print(digest.hexdigest())
PYSHA
  )"

  if "$PYTHON" -m pact_harness migrate-memory --to "$PACT_HOME/memory" --apply --json \
      > "$ART/migration-apply.json" 2> "$ART/migration-apply.err"; then
    ok "migration-apply: pact migrate-memory --apply exited 0"
  else
    bad "migration-apply: pact migrate-memory --apply failed (see migration-apply.err)"
    return 1
  fi

  if "$PYTHON" - "$ART" "$HOME" "$PACT_HOME" "$pre_sha" <<"PYW5"
import hashlib
import json
import os
import sys

art, home, state, pre_sha = sys.argv[1:5]
checks = os.path.join(art, "checks.txt")


def emit(line):
    print(line)
    with open(checks, "a") as handle:
        handle.write(line + "\n")


def ok(name, detail=""):
    emit("ok   " + name + ((" -- " + detail) if detail else ""))


def bad(name, detail=""):
    emit("FAIL " + name + ((" -- " + detail) if detail else ""))


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


report = json.load(open(os.path.join(art, "migration-apply.json")))
canonical = os.path.join(state, "memory", "memory.db")
pinned = os.path.join(home, ".claude", "pact-memory", "memory.db")
backup = report.get("backup_dir") or ""
problems = []
if not report.get("applied"):
    problems.append("report.applied is not true")
if os.path.realpath(canonical) != os.path.realpath(report.get("canonical") or ""):
    problems.append("canonical mismatch: %r" % (report.get("canonical"),))
if not os.path.islink(pinned):
    problems.append("the pinned path is not a symlink")
if os.path.realpath(pinned) != os.path.realpath(canonical):
    problems.append("the pinned symlink does not resolve to the canonical store")
if not os.path.isfile(os.path.join(backup, "memory.db")):
    problems.append("no backup database under %r" % (backup,))
elif sha256(os.path.join(backup, "memory.db")) != pre_sha:
    problems.append("the backup is not byte-identical to the original")
if os.path.isfile(canonical) and sha256(canonical) != pre_sha:
    problems.append("the canonical store is not byte-identical to the original")
if report.get("integrity_ok") is not True:
    problems.append("the vendored integrity check did not pass")
if problems:
    bad("migration-switch", "; ".join(problems))
else:
    ok("migration-switch", "byte identity, backup verified, pinned path is a symlink, integrity ok")
    ok("migration-vendor-inspection", "staging verified through the vendored functions (total_count=%s)" % report.get("total_count"))
PYW5
  then true; fi

  local backup
  backup="$("$PYTHON" - "$ART/migration-apply.json" <<"PYBACKUP"
import json
import sys

print(json.load(open(sys.argv[1])).get("backup_dir") or "")
PYBACKUP
  )"

  if ! command -v sqlite3 >/dev/null 2>&1; then
    bad "migration-sqlite3: the sqlite3 CLI is required for the per-project parity check and is not on PATH"
  else
    local counts_target counts_source integrity
    counts_target="$(sqlite3 "$PACT_HOME/memory/memory.db" "select project_id, count(*) from memories group by 1 order by 1" 2>&1)"
    counts_source="$(sqlite3 "$backup/memory.db" "select project_id, count(*) from memories group by 1 order by 1" 2>&1)"
    if [ "$counts_target" = "$counts_source" ]; then
      ok "migration-project-parity: per-project counts identical (sqlite3 CLI)"
    else
      bad "migration-project-parity: source=$counts_source target=$counts_target"
    fi
    integrity="$(sqlite3 "$PACT_HOME/memory/memory.db" "pragma integrity_check" 2>&1)"
    if [ "$integrity" = "ok" ]; then
      ok "migration-integrity: pragma integrity_check = ok (sqlite3 CLI)"
    else
      bad "migration-integrity: pragma integrity_check = $integrity"
    fi
  fi

  if "$PYTHON" -m pact_harness memory status --json > "$ART/migration-status.json" 2> "$ART/migration-status.err" && \
      "$PYTHON" - "$ART/migration-status.json" "$HOME/.claude/pact-memory" <<"PYSTATUS"
import json
import os
import sys

status_path, pinned_dir = sys.argv[1:3]
data = json.load(open(status_path))
if os.path.realpath(data.get("location") or "") != os.path.realpath(pinned_dir):
    print("location=%r, expected %r" % (data.get("location"), pinned_dir))
    raise SystemExit(1)
if data.get("exists") is not True:
    print("status exists=%r" % (data.get("exists"),))
    raise SystemExit(1)
PYSTATUS
  then
    ok "migration-status: pact memory status resolves the pinned symlink as present"
  else
    bad "migration-status: pact memory status did not report the migrated store (see migration-status.err)"
  fi

  local before_count after_count
  before_count="$(sqlite3 "$PACT_HOME/memory/memory.db" "select count(*) from memories" 2>/dev/null || echo 0)"
  # The JSON is passed as an argument, not on stdin: run_limited closes stdin.
  if run_limited 240 "$PYTHON" "$MEM" save \
      "{\"project_id\": \"pact-harness\", \"goal\": \"after migration\", \"context\": \"lands in the canonical store\"}" \
      > "$ART/migration-save.json" 2> "$ART/migration-save.err"; then
    after_count="$(sqlite3 "$PACT_HOME/memory/memory.db" "select count(*) from memories" 2>/dev/null || echo 0)"
    if [ "$after_count" -gt "$before_count" ] && [ -L "$HOME/.claude/pact-memory/memory.db" ]; then
      ok "migration-write-through: a vendored save grew the canonical store and the pinned path is still a symlink"
    else
      bad "migration-write-through: canonical count $before_count -> $after_count, pinned symlink=$([ -L "$HOME/.claude/pact-memory/memory.db" ] && echo yes || echo no)"
    fi
  else
    bad "migration-write-through: the vendored save after migration failed (see migration-save.err)"
  fi

  # S6: the migration leg runs the same audit as the state leg.
  if audit "$PACT_HOME" "$mig/project" "migration"; then
    ok "audit-migration: no escape and no unattributed durable write after the switch"
  else
    while IFS=$'\t' read -r code where detail; do
      [ -n "$code" ] && bad "audit-migration-$code: $where ($detail)"
    done < "$ART/audit-migration.txt"
  fi

  # W6 / A-B2: migrate-state moves a state root, re-points a managed compat
  # link into the moved store and keeps memory status resolving; a vendored save
  # then succeeds against the moved canonical.
  local a2="$mig/a2"
  mkdir -p "$a2/home/.claude/pact-memory" "$a2/state/memory" "$a2/state/pact-sessions/s1"
  printf "x\n" > "$a2/state/pact-sessions/s1/session-journal.jsonl"
  if ! "$PYTHON" - "$PLUGIN/skills/pact-memory" "$a2/state/memory/memory.db" <<"PYA2DB"
import sys

sys.path.insert(0, sys.argv[1])
import scripts.database as database

conn = database.sqlite3.connect(sys.argv[2])
database.init_schema(conn)
conn.commit()
conn.close()
PYA2DB
  then
    bad "migrate-state-repoint: cannot build the A-B2 store"
  else
    ln -s "$a2/state/memory/memory.db" "$a2/home/.claude/pact-memory/memory.db"
    local a2_before a2_ok=0
    a2_before="$("$PYTHON" - "$a2/state/memory/memory.db" <<"PYA2SHA"
import hashlib
import sys

digest = hashlib.sha256()
with open(sys.argv[1], "rb") as handle:
    for chunk in iter(lambda: handle.read(1 << 20), b""):
        digest.update(chunk)
print(digest.hexdigest())
PYA2SHA
    )"
    if env HOME="$a2/home" PACT_HOME="$a2/state" "$PYTHON" -m pact_harness migrate-state \
        --to "$a2/state-moved" > "$ART/migration-a2.log" 2>&1 \
        && env HOME="$a2/home" PACT_HOME="$a2/state-moved" "$PYTHON" -m pact_harness memory status --json \
        > "$ART/migration-a2-status.json" 2> "$ART/migration-a2-status.err"; then
      if "$PYTHON" - "$a2" "$ART" "$a2_before" <<"PYA2CHECK"
import hashlib
import json
import os
import sys

a2, art, before = sys.argv[1:4]
pinned = os.path.join(a2, "home", ".claude", "pact-memory", "memory.db")
moved = os.path.join(a2, "state-moved", "memory", "memory.db")
old = os.path.join(a2, "state", "memory", "memory.db")
problems = []
if not os.path.isfile(moved):
    problems.append("the moved store is missing")
if os.path.lexists(old):
    problems.append("the old store is still present")
if not os.path.islink(pinned):
    problems.append("the pinned path is not a symlink")
elif os.path.realpath(pinned) != os.path.realpath(moved):
    problems.append("the pinned link does not resolve to the moved store")
digest = hashlib.sha256()
with open(moved, "rb") as handle:
    for chunk in iter(lambda: handle.read(1 << 20), b""):
        digest.update(chunk)
if digest.hexdigest() != before:
    problems.append("the moved store bytes changed")
with open(os.path.join(art, "migration-a2-status.json")) as handle:
    status = json.load(handle)
if status.get("exists") is not True:
    problems.append("pact memory status does not see the moved store")
if os.path.realpath(status.get("location") or "") != os.path.realpath(os.path.dirname(pinned)):
    problems.append("pact memory status reports the wrong location")
if problems:
    print("; ".join(problems))
    raise SystemExit(1)
PYA2CHECK
      then
        ok "migrate-state-repoint: the store moved, the compat link was re-pointed and memory status resolves at the new root"
        a2_ok=1
      else
        bad "migrate-state-repoint: the move, re-point or status resolution failed (see migration-a2.log)"
      fi
    else
      bad "migrate-state-repoint: pact migrate-state or memory status failed (see migration-a2.log)"
    fi
    if [ "$a2_ok" = "1" ] && run_limited 240 env HOME="$a2/home" PACT_HOME="$a2/state-moved" "$PYTHON" "$MEM" save \
        "{\"project_id\": \"pact-harness\", \"goal\": \"A-B2 save\", \"context\": \"lands in the moved canonical\"}" \
        > "$ART/migration-a2-save.json" 2> "$ART/migration-a2-save.err"; then
      count="$(sqlite3 "$a2/state-moved/memory/memory.db" "select count(*) from memories" 2>/dev/null || echo 0)"
      if [ "${count:-0}" -ge 1 ]; then
        ok "migrate-state-save: a vendored save lands in the moved canonical store"
      else
        bad "migrate-state-save: the vendored save did not reach the moved canonical store"
      fi
    else
      bad "migrate-state-save: the vendored save after the move failed (see migration-a2-save.err)"
    fi
  fi

  if "$PYTHON" -m pact_harness migrate-memory --rollback "$backup" --apply --json \
      > "$ART/migration-rollback.json" 2> "$ART/migration-rollback.err"; then
    if "$PYTHON" - "$ART" "$HOME/.claude/pact-memory/memory.db" "$pre_sha" <<"PYROLLBACK"
import hashlib
import os
import sys

art, pinned, pre_sha = sys.argv[1:4]


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


if os.path.islink(pinned):
    print("the pinned path is still a symlink after rollback")
    raise SystemExit(1)
if not os.path.isfile(pinned):
    print("the pinned path is not a regular file after rollback")
    raise SystemExit(1)
if sha256(pinned) != pre_sha:
    print("the restored bytes do not match the original")
    raise SystemExit(1)
PYROLLBACK
    then
      ok "migration-rollback: the pinned path is a regular file with the original bytes"
    else
      bad "migration-rollback: the restored store does not match the original"
    fi
  else
    bad "migration-rollback: pact migrate-memory --rollback failed (see migration-rollback.err)"
  fi

  # Final hardening: the rollback must leave the store RESOLVABLE, not only
  # byte-identical. Re-run the vendor resolution through the harness status.
  if "$PYTHON" -m pact_harness memory status --json > "$ART/migration-rollback-status.json" 2> "$ART/migration-rollback-status.err" \
      && "$PYTHON" - "$ART/migration-rollback-status.json" "$HOME/.claude/pact-memory" <<"PYRSTATUS"
import json
import os
import sys

status_path, pinned_dir = sys.argv[1:3]
with open(status_path) as handle:
    data = json.load(handle)
if data.get("exists") is not True:
    print("status exists=%r" % (data.get("exists"),))
    raise SystemExit(1)
if os.path.realpath(data.get("location") or "") != os.path.realpath(pinned_dir):
    print("status location=%r, expected %r" % (data.get("location"), pinned_dir))
    raise SystemExit(1)
PYRSTATUS
  then
    ok "migration-rollback-status: memory status still resolves the restored store after rollback"
  else
    bad "migration-rollback-status: status did not resolve the restored store (see migration-rollback-status.err)"
  fi
)

# --- Dispatch -----------------------------------------------------------------
main() {
  set -euo pipefail

  ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
  PYTHON="${PACT_PYTHON:-python3}"
  PROFILE="${PACT_STATE_CONTRACT_LANE_PROFILE:-pact-state-contract-lane}"
  OUT="${PACT_STATE_CONTRACT_LANE_OUT:-$ROOT/.state-contract-lane}"
  PLUGIN="$ROOT/vendor/pact-plugin/pact-plugin"
  MEM="$PLUGIN/skills/pact-memory/scripts/cli.py"
  HARVEST="$PLUGIN/hooks/shared/pact_harvest.py"
  MODE="${1:---all}"
  case "$MODE" in
    --selftest|--state|--migration|--all|--abort-probe) ;;
    *) echo "state-contract-lane: unknown mode $MODE (use --selftest|--state|--migration|--all)" >&2; exit 2 ;;
  esac

  # Capture the real HOME before the sandbox redirects it: the isolation snapshot
  # must observe the live stores, not the compat root.
  REAL_HOME="${HOME}"
  export PYTHONPATH="$ROOT/python/src${PYTHONPATH:+:$PYTHONPATH}"

  DSH="${PACT_DSH:-}"
  if [ -z "$DSH" ]; then DSH="$(command -v dsh || true)"; fi
  if [ -z "$DSH" ] && [ -x "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh" ]; then
    DSH="/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh"
  fi
  if [ -z "$DSH" ] && [ "$MODE" != "--selftest" ] && [ "$MODE" != "--migration" ]; then
    echo "state-contract-lane: dsh not found; set PACT_DSH or put dsh on PATH" >&2
    exit 2
  fi
  if { [ "$MODE" = "--state" ] || [ "$MODE" = "--all" ]; } && ! command -v pnpm >/dev/null 2>&1; then
    echo "state-contract-lane: pnpm is not on PATH (the DSH plugin manager needs it)" >&2
    exit 2
  fi

  # /tmp, never $TMPDIR: on macOS TMPDIR is /var/folders/... and the DSH worker
  # unix socket under the state root would exceed the AF_UNIX path limit.
  WORK="$(mktemp -d "${PACT_STATE_CONTRACT_LANE_WORK:-/tmp}/pact-state-contract-lane.XXXXXX")"
  ART="$WORK/artifacts"
  mkdir -p "$ART"
  : > "$ART/checks.txt"
  INSTALLED=0
  PROVIDER_PID=""
  trap cleanup EXIT

  echo "state-contract-lane: throwaway workdir: $WORK"
  echo "state-contract-lane: real HOME (not touched): $REAL_HOME"

  write_state_auditor

  SELFTEST_BEFORE="$(check_count)"
  selftest
  # C1: a selftest that aborts mid-way emits fewer checks than the leg declares.
  require_check_delta "selftest" "$SELFTEST_BEFORE" "$EXPECTED_SELFTEST_CHECKS"
  if grep -q "^FAIL " "$ART/checks.txt"; then
    say "state-contract-lane: the auditor selftest failed; refusing to run the live phases"
  else
    if ! checkout_snapshot "$ART/checkout-pre.txt"; then
      bad "checkout-unchanged: git status --porcelain could not be captured before the run"
    fi
    if [ "$MODE" = "--state" ] || [ "$MODE" = "--all" ]; then
      if ! live_state_snapshot "$ART/live-state-pre.json"; then
        bad "isolation-snapshot: the pre-run live snapshot failed"
      fi
      STATE_BEFORE="$(check_count)"
      set +e
      state_phase
      STATE_RC=$?
      set -e
      if [ "$STATE_RC" -ne 0 ]; then
        bad "leg-completeness: the state leg exited $STATE_RC (aborted)"
      fi
      require_check_delta "state leg" "$STATE_BEFORE" "$EXPECTED_STATE_CHECKS"
    fi
    if [ "$MODE" = "--migration" ] || [ "$MODE" = "--all" ]; then
      MIGRATION_BEFORE="$(check_count)"
      set +e
      migration_phase
      MIGRATION_RC=$?
      set -e
      if [ "$MIGRATION_RC" -ne 0 ]; then
        bad "leg-completeness: the migration leg exited $MIGRATION_RC (aborted)"
      fi
      require_check_delta "migration leg" "$MIGRATION_BEFORE" "$EXPECTED_MIGRATION_CHECKS"
    fi
    if [ "$MODE" = "--abort-probe" ]; then
      # C1 witness: a deliberately short leg must produce a leg-completeness
      # failure and a non-zero exit, proving the guard bites.
      ABORT_BEFORE="$(check_count)"
      ok "abort-probe: simulated partial leg"
      require_check_delta "abort-probe" "$ABORT_BEFORE" 2
    fi
    if checkout_snapshot "$ART/checkout-post.txt"; then
      if [ -f "$ART/checkout-pre.txt" ] && checkout_equal "$ART/checkout-pre.txt" "$ART/checkout-post.txt"; then
        ok "checkout-unchanged: git status --porcelain identical before and after the run"
      else
        bad "checkout-unchanged: the checkout changed during the run (see checkout-diff.txt)"
        diff -u "$ART/checkout-pre.txt" "$ART/checkout-post.txt" > "$ART/checkout-diff.txt" 2>&1 || true
      fi
    else
      bad "checkout-unchanged: git status --porcelain could not be captured after the run"
    fi
    if [ -f "$ART/live-state-pre.json" ]; then
      if ! live_state_snapshot "$ART/live-state-post.json"; then
        bad "isolation-snapshot: the post-run live snapshot failed"
      else
        compare_live_state || true
      fi
    fi
  fi

  FAILS=$(grep -c "^FAIL " "$ART/checks.txt" || true)
  NOTRUNS=$(grep -c "^NOT RUN " "$ART/checks.txt" || true)
  TOTAL=$(grep -cE "^(ok|FAIL|NOT RUN) " "$ART/checks.txt" || true)
  FAILS="${FAILS:-0}"
  NOTRUNS="${NOTRUNS:-0}"
  TOTAL="${TOTAL:-0}"
  echo
  echo "state-contract-lane: checks"
  grep -v "^\$" "$ART/checks.txt" || true
  echo
  echo "state-contract-lane: $FAILS failed, $NOTRUNS not run, $TOTAL checks total"
  echo "state-contract-lane: artifacts in $OUT"
  if [ "$FAILS" -gt 0 ] || [ "$NOTRUNS" -gt 0 ]; then
    echo "state-contract-lane: FAILED"
    exit 1
  fi
  echo "state-contract-lane: OK"
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  main "$@"
fi
