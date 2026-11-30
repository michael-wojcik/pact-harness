"""The mirrored task file satisfies the REAL vendored handoff emitter.

G-01/G-05 are only real if the file the bridge mirrors is the file the vendored
TaskCompleted hook reads. This test runs agent_handoff_emitter.py -- unmodified,
out of the vendored tree -- against a task file in the canonical shape and a
synthetic lead-session frame, in a throwaway state root. It asserts the event the
harvest consumes is actually written, and that the vendor dedup markers behave:
one event per distinct handoff content, none for an identical re-fire.
"""

from __future__ import annotations

import json
import os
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


def task_file(state: Path) -> Path:
    return state / "tasks" / TEAM_NAME / f"{TASK_ID}.json"


def write_task(state: Path, handoff: dict) -> None:
    """Write the canonical mirrored task: all fields, metadata preserved."""
    path = task_file(state)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "id": TASK_ID,
                "subject": TASK_SUBJECT,
                "description": "mirrored from the board by adapters/dsh/lib/tasks.js",
                "status": "completed",
                "owner": "architect",
                "blockedBy": [],
                "blocks": [],
                "writeScopes": [],
                "revision": 3,
                "metadata": {"handoff": handoff},
            }
            ,
            indent=2,
        ),
        encoding="utf-8",
    )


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
    write_task(state, HANDOFF)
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
    write_task(state, REVISED_HANDOFF)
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
    path = task_file(state)
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["metadata"] = {}
    path.write_text(json.dumps(payload), encoding="utf-8")

    assert run_emitter(plugin, state, project).returncode == 0
    assert read_handoffs(session_dir) == []
