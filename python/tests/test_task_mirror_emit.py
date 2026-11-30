"""The mirrored task file satisfies the REAL vendored handoff emitter.

G-01/G-05 are only real if the file the bridge mirrors is the file the vendored
TaskCompleted hook reads. The fixture is produced by the REAL production writer
(adapters/dsh/lib/tasks.js, driven through node) rather than hand-written here:
a hand-written copy would pass after a field rename or a dropped metadata object
in the writer, while the vendored emitter saw a file the bridge no longer writes.

The test then runs agent_handoff_emitter.py -- unmodified, out of the vendored
tree -- against that file and a synthetic lead-session frame, in a throwaway
state root. It asserts the event the harvest consumes is actually written, and
that the vendor dedup markers behave: one event per distinct handoff content,
none for an identical re-fire.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from pact_harness import paths

#: A lead session id shaped like the platform one; the team is its first 8 hex.
SESSION_ID = "9e8b24c7-1111-2222-3333-444455556666"
TEAM_NAME = "session-9e8b24c7"
TASK_ID = "task-7"
TASK_SUBJECT = "CODE: mirror the task file"

HANDOFF = {
    "produced": "python/src/pact_harness/runtime/manifest.py as the single map",
    "decisions": "the map moved to runtime so the coverage test reads it, not a copy",
    "reasoning_chain": ("because the engine and the adapter held two copies, "
                        "a third copy in the test would have made drift invisible"),
    "uncertainty": "[LOW] none flagged",
    "integration": "the bridge writes this shape; the harvest reads the event",
    "open_questions": "None.",
}

REVISED_HANDOFF = {**HANDOFF, "uncertainty": "[MEDIUM] the mirror could lag one revision"}


def plugin_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    candidate = paths.resolve_plugin_root(env={}, harness_root=root)
    if candidate is None or not candidate.is_dir():
        pytest.skip("vendored submodule not checked out")
    return candidate


class MirrorFixtureError(RuntimeError):
    """The production task-mirror writer could not produce the fixture."""


#: The board-sourced half of a task: what DSH owns. The bridge owns metadata.
SOURCE = {
    "id": TASK_ID,
    "subject": TASK_SUBJECT,
    "description": "mirrored from the board by adapters/dsh/lib/tasks.js",
    "status": "completed",
    "owner": "architect",
    "blockedBy": [],
    "blocks": [],
    "writeScopes": [],
    "revision": 3,
}

#: argv: tasks.js URL, source JSON, metadata JSON, state root, team name.
#: Prints the writer's own team-directory path, so the test also pins the
#: production {stateRoot}/tasks/{team} derivation the vendored reader assumes.
_WRITE_TASK_JS = (
    "const tasks = await import(process.argv[1]);"
    " const source = JSON.parse(process.argv[2]);"
    " const metadata = JSON.parse(process.argv[3]);"
    " const task = tasks.canonicalTask(source, metadata);"
    " tasks.writeTaskFile(process.argv[4], process.argv[5], task);"
    " console.log(tasks.taskFilePath(process.argv[4], process.argv[5], task.id));"
)


def task_file(state: Path) -> Path:
    return state / "tasks" / TEAM_NAME / f"{TASK_ID}.json"


def writer_path() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    path = root / "adapters" / "dsh" / "lib" / "tasks.js"
    if not path.is_file():
        pytest.fail(f"the production task-mirror writer is missing: {path}")
    return path


def write_task(state: Path, metadata: dict, *, node: str = "node") -> Path:
    """Write one mirrored task by calling the production writer.

    canonicalTask + writeTaskFile are the bridge's own code, so the fixture is
    the production shape by construction. Returns the path the writer derived.
    """
    executable = shutil.which(node) or (node if Path(node).is_file() else None)
    if executable is None:
        raise MirrorFixtureError(
            "node not found on PATH: the mirror fixture must come from "
            "adapters/dsh/lib/tasks.js (install node 20)"
        )
    try:
        completed = subprocess.run(
            [
                executable,
                "--input-type=module",
                "-e",
                _WRITE_TASK_JS,
                writer_path().resolve().as_uri(),
                json.dumps(SOURCE),
                json.dumps(metadata),
                str(state),
                TEAM_NAME,
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise MirrorFixtureError(
            f"node timed out writing the mirror fixture after {exc.timeout}s"
        ) from exc
    except OSError as exc:
        raise MirrorFixtureError(
            f"node could not be executed ({executable}): {exc}"
        ) from exc
    written = completed.stdout.strip()
    if completed.returncode != 0 or not written:
        lines = (completed.stderr or completed.stdout or "").strip().splitlines()
        detail = lines[-1] if lines else "no output"
        raise MirrorFixtureError(f"the production task-mirror writer failed: {detail}")
    return Path(written)


def seed_state(tmp_path: Path) -> tuple[Path, Path, Path]:
    """(state root, project dir, session dir) with the persisted context."""
    state = tmp_path / "state"
    project = tmp_path / "project"
    project.mkdir(parents=True)
    session_dir = state / "pact-sessions" / "project" / SESSION_ID
    session_dir.mkdir(parents=True)
    (session_dir / "pact-session-context.json").write_text(
        json.dumps(
            {
                "team_name": TEAM_NAME,
                "session_id": SESSION_ID,
                "project_dir": str(project),
            }
        ),
        encoding="utf-8",
    )
    written = write_task(state, {"handoff": HANDOFF})
    # The writer's own path derivation must be the one the vendored reader builds.
    assert written == task_file(state), written
    return state, project, session_dir


def run_emitter(plugin: Path, state: Path, project: Path) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.update(
        {
            "CLAUDE_CONFIG_DIR": str(state),
            "CLAUDE_PROJECT_DIR": str(project),
            "CLAUDE_PLUGIN_ROOT": str(plugin),
            "CLAUDE_CODE_SESSION_ID": SESSION_ID,
        }
    )
    frame = {
        "hook_event_name": "TaskCompleted",
        "task_id": TASK_ID,
        "task_subject": TASK_SUBJECT,
        "session_id": SESSION_ID,
        "teammate_name": "architect",
    }
    return subprocess.run(
        [sys.executable, str(plugin / "hooks" / "agent_handoff_emitter.py")],
        input=json.dumps(frame),
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )


def read_handoffs(session_dir: Path) -> list[dict]:
    journal = session_dir / "session-journal.jsonl"
    if not journal.is_file():
        return []
    events = [
        json.loads(line)
        for line in journal.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    return [event for event in events if event.get("type") == "agent_handoff"]


def test_the_mirrored_task_file_yields_one_handoff(tmp_path: Path) -> None:
    plugin = plugin_root()
    state, project, session_dir = seed_state(tmp_path)

    first = run_emitter(plugin, state, project)
    assert first.returncode == 0, first.stderr
    events = read_handoffs(session_dir)
    assert len(events) == 1, events
    event = events[0]
    assert event["agent"] == "architect"
    assert event["team"] == TEAM_NAME
    assert event["task_id"] == TASK_ID
    assert event["task_subject"] == TASK_SUBJECT
    assert event["handoff"] == HANDOFF

    # Same fire again: the vendor marker is content-keyed, so this is a no-op.
    second = run_emitter(plugin, state, project)
    assert second.returncode == 0, second.stderr
    assert len(read_handoffs(session_dir)) == 1


def test_a_revised_handoff_re_emits(tmp_path: Path) -> None:
    plugin = plugin_root()
    state, project, session_dir = seed_state(tmp_path)

    assert run_emitter(plugin, state, project).returncode == 0
    assert write_task(state, {"handoff": REVISED_HANDOFF}) == task_file(state)
    revised = run_emitter(plugin, state, project)
    assert revised.returncode == 0, revised.stderr
    events = read_handoffs(session_dir)
    assert len(events) == 2, events
    assert events[-1]["handoff"] == REVISED_HANDOFF

    # The revised content is now the deduped one: an identical re-fire is a no-op.
    assert run_emitter(plugin, state, project).returncode == 0
    assert len(read_handoffs(session_dir)) == 2


def test_a_handoff_less_completion_emits_nothing(tmp_path: Path) -> None:
    plugin = plugin_root()
    state, project, session_dir = seed_state(tmp_path)
    # Re-write through the production writer with empty metadata: a completion
    # with no handoff must emit nothing (the handoff-presence gate).
    assert write_task(state, {}) == task_file(state)
    payload = json.loads(task_file(state).read_text(encoding="utf-8"))
    assert payload["metadata"] == {}
    assert payload["status"] == "completed"

    assert run_emitter(plugin, state, project).returncode == 0
    assert read_handoffs(session_dir) == []


def test_the_writer_fixture_fails_loudly_without_node(tmp_path: Path) -> None:
    # node is required in this suite (the coverage tests read the bridge through
    # it), so a missing interpreter must be a clear failure, never a silent skip
    # or a hand-written fallback.
    state, _project, _session_dir = seed_state(tmp_path)
    with pytest.raises(MirrorFixtureError, match="node not found"):
        write_task(state, {"handoff": HANDOFF}, node=str(tmp_path / "no-node"))
