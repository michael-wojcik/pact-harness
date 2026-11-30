"""G-36: the REAL vendored task gate reads the bridge's task vocabulary.

G-36 is a vocabulary mismatch, and only the real consumer can prove it fixed.
DSH's task tools send ``task_id`` / ``action`` / ``expected_revision``; the
vendored gates read Claude Code's ``taskId`` / ``status``
(vendor/pact-plugin/pact-plugin/hooks/task_lifecycle_gate.py:2196-2197 and
:2609). A bridge-side test that asserts the event payload carries ``taskId``
proves the writer, not the reader: a frame can carry a translated payload and
still be suppressed by an earlier predicate, because an unresolved task id
reads as ``{}`` whose empty subject is not teachback-shaped.

So this test drives the production normaliser (node,
adapters/dsh/lib/tools.js ``normalizeArguments``), the production DSH adapter
(``DshAdapter.normalize`` + ``legacy_stdin``), and the REAL vendored hook as a
subprocess, against a task file written by the production mirror writer
(adapters/dsh/lib/tasks.js), in a throwaway state root.

For each of the two DSH spellings of a task write:

* positive: the translated frame fires the rule that NAMES the seeded task, so
  the proof is that the gate resolved the disk task, not merely that it failed
  to suppress;
* control: the same arguments straight from DSH (snake_case) suppress.

Two further cases make the proof load-bearing rather than incidental:

* the isolating pair keeps ``status`` present in both frames and removes only
  ``taskId``, so the positive does not rest on the action->status mapping;
* re-seeding the same camelCase frame with a non-teachback subject on disk
  removes the advisory, which only a gate that read the disk can do.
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
from pact_harness.adapters.dsh import DshAdapter
from pact_harness.contract import ActorRef, EventV1, SessionRef, TeamRef, ToolRef

#: A session id shaped like the platform one; the team is its first 8 hex.
SESSION_ID = "9e8b24c7-1111-2222-3333-444455556666"
TEAM_NAME = "session-9e8b24c7"
TASK_ID = "task-47"
TASK_SUBJECT = "coder-python-g36: TEACHBACK for G-36 real-hook proof"
TEAMMATE = "coder-python-g36"

#: The DSH arguments as the live team_task_update tool declares them
#: (task_id, expected_revision, action, ...). ``action: complete`` is the
#: completion write the completion-time teachback rule is keyed on.
TEAM_TASK_UPDATE = {
    "task_id": TASK_ID,
    "expected_revision": 3,
    "action": "complete",
}

#: The bridge-owned metadata tool's declared arguments
#: (adapters/dsh/index.js:805-820). It is the DSH spelling of
#: TaskUpdate(metadata={...}), so it can only reach the gate through the same
#: translation. The teachback_submit deliberately omits
#: variety_acknowledgment: a well-formed payload proves nothing, the
#: write-time R5 rule fires on the malformed one.
PACT_TASK_METADATA = {
    "task_id": TASK_ID,
    "metadata": {"teachback_submit": {"understanding": "the gate must fire"}},
}

#: The same malformed payload as stored on disk, where the completion-time
#: rule reads it (the gate resolves the post-state from the task file).
MALFORMED_METADATA = {"teachback_submit": {"understanding": "the gate must fire"}}

#: The board-sourced half of a task: what DSH owns.
SOURCE = {
    "id": TASK_ID,
    "subject": TASK_SUBJECT,
    "description": "mirrored from the board by adapters/dsh/lib/tasks.js",
    "status": "completed",
    "owner": TEAMMATE,
    "blockedBy": [],
    "blocks": [],
    "writeScopes": [],
    "revision": 3,
}

#: argv: tools.js URL, arguments JSON, canonical name, native name.
_NORMALIZE_JS = (
    "const tools = await import(process.argv[1]);"
    " const args = JSON.parse(process.argv[2]);"
    " console.log(JSON.stringify(tools.normalizeArguments(process.argv[3], args, process.argv[4])));"
)

#: argv: tasks.js URL, source JSON, metadata JSON, state root, team name.
#: Prints the writer's own path, so the test also pins the production
#: {stateRoot}/tasks/{team} derivation the vendored reader assumes.
_WRITE_TASK_JS = (
    "const tasks = await import(process.argv[1]);"
    " const source = JSON.parse(process.argv[2]);"
    " const metadata = JSON.parse(process.argv[3]);"
    " const task = tasks.canonicalTask(source, metadata);"
    " tasks.writeTaskFile(process.argv[4], process.argv[5], task);"
    " console.log(tasks.taskFilePath(process.argv[4], process.argv[5], task.id));"
)


class VocabularyFixtureError(RuntimeError):
    """A production fixture (node normaliser or mirror writer) failed."""


def harness_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    return root


def plugin_root() -> Path:
    candidate = paths.resolve_plugin_root(env={}, harness_root=harness_root())
    if candidate is None or not candidate.is_dir():
        pytest.skip("vendored submodule not checked out")
    return candidate


def tools_path() -> Path:
    path = harness_root() / "adapters" / "dsh" / "lib" / "tools.js"
    if not path.is_file():
        pytest.fail(f"the production normaliser is missing: {path}")
    return path


def writer_path() -> Path:
    path = harness_root() / "adapters" / "dsh" / "lib" / "tasks.js"
    if not path.is_file():
        pytest.fail(f"the production task-mirror writer is missing: {path}")
    return path


def node_executable() -> str:
    executable = shutil.which("node")
    if executable is None:
        raise VocabularyFixtureError(
            "node not found on PATH: the normalisation fixture must come from "
            "adapters/dsh/lib/tools.js (install node 20)"
        )
    return executable


def run_node(argv: list[str], *, timeout: int = 60) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            [node_executable(), *argv],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise VocabularyFixtureError(
            f"node timed out after {exc.timeout}s: {argv[:2]}"
        ) from exc


def bridge_normalizes(args: dict, native: str, canonical: str = "TaskUpdate") -> dict:
    """Run the production normaliser: exactly what the bridge hands the gate."""
    completed = run_node(
        [
            "--input-type=module",
            "-e",
            _NORMALIZE_JS,
            tools_path().resolve().as_uri(),
            json.dumps(args),
            canonical,
            native,
        ]
    )
    if completed.returncode != 0:
        lines = (completed.stderr or completed.stdout or "").strip().splitlines()
        detail = lines[-1] if lines else "no output"
        raise VocabularyFixtureError(
            f"adapters/dsh/lib/tools.js normalizeArguments failed: {detail}"
        )
    try:
        translated = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise VocabularyFixtureError(
            f"normalizeArguments printed non-JSON: {completed.stdout!r}"
        ) from exc
    if not isinstance(translated, dict):
        raise VocabularyFixtureError(
            f"normalizeArguments returned {type(translated).__name__}, not an object"
        )
    return translated


def write_task(
    state: Path,
    metadata: dict,
    *,
    subject: str = TASK_SUBJECT,
    status: str = "completed",
) -> Path:
    """Write one mirrored task by calling the production writer."""
    source = {**SOURCE, "subject": subject, "status": status}
    completed = run_node(
        [
            "--input-type=module",
            "-e",
            _WRITE_TASK_JS,
            writer_path().resolve().as_uri(),
            json.dumps(source),
            json.dumps(metadata),
            str(state),
            TEAM_NAME,
        ]
    )
    written = completed.stdout.strip()
    if completed.returncode != 0 or not written:
        lines = (completed.stderr or completed.stdout or "").strip().splitlines()
        detail = lines[-1] if lines else "no output"
        raise VocabularyFixtureError(f"the production task-mirror writer failed: {detail}")
    return Path(written)


def seed_state(
    tmp_path: Path,
    *,
    subject: str = TASK_SUBJECT,
    status: str = "completed",
    metadata: dict | None = None,
) -> tuple[Path, Path]:
    """(state root, project dir) with the task file and persisted context."""
    state = tmp_path / "state"
    project = tmp_path / "project"
    project.mkdir(parents=True, exist_ok=True)
    session_dir = state / "pact-sessions" / project.name / SESSION_ID
    session_dir.mkdir(parents=True, exist_ok=True)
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
    written = write_task(
        state,
        MALFORMED_METADATA if metadata is None else metadata,
        subject=subject,
        status=status,
    )
    # The writer's own path derivation must be the one the vendored reader builds.
    assert written == state / "tasks" / TEAM_NAME / f"{TASK_ID}.json", written
    return state, project


def hook_frame(project: Path, tool_input: dict, *, native: str, lead: bool) -> dict:
    """The real DSH adapter's frame for one post-tool event."""
    actor = (
        ActorRef(role="lead", name="lead")
        if lead
        else ActorRef(role="teammate", name=TEAMMATE, type=TEAMMATE)
    )
    event = EventV1(
        id="evt_g36",
        kind="tool.post",
        at="2026-11-30T12:00:00Z",
        adapter="dsh",
        session=SessionRef(id=SESSION_ID, cwd=str(project), project_dir=str(project)),
        actor=actor,
        team=TeamRef(name=TEAM_NAME),
        tool=ToolRef(
            canonical="TaskUpdate",
            native=native,
            input=tool_input,
            result={"value": {"task_id": TASK_ID, "revision": 3}},
            call_id="toolu_g36",
        ),
    )
    adapter = DshAdapter()
    return json.loads(adapter.legacy_stdin(adapter.normalize(event.to_dict())).data)


def run_gate(plugin: Path, state: Path, project: Path, frame: dict) -> subprocess.CompletedProcess:
    """Run the REAL vendored hook, unmodified, on the frame."""
    env = dict(os.environ)
    env.update(
        {
            "CLAUDE_CONFIG_DIR": str(state),
            "CLAUDE_PROJECT_DIR": str(project),
            "CLAUDE_PLUGIN_ROOT": str(plugin),
            "CLAUDE_CODE_SESSION_ID": SESSION_ID,
        }
    )
    return subprocess.run(
        [sys.executable, str(plugin / "hooks" / "task_lifecycle_gate.py")],
        input=json.dumps(frame),
        capture_output=True,
        text=True,
        env=env,
        cwd=str(project),
        timeout=120,
        check=False,
    )


def advisory_context(completed: subprocess.CompletedProcess) -> str | None:
    """The hook's advisory text, or None when it suppressed output."""
    assert completed.returncode == 0, completed.stderr
    output = json.loads(completed.stdout)
    if output == {"suppressOutput": True}:
        return None
    hook_specific = output["hookSpecificOutput"]
    assert hook_specific["hookEventName"] == "PostToolUse", output
    context = hook_specific["additionalContext"]
    assert isinstance(context, str) and context, output
    return context


def test_team_task_update_translation_fires_the_real_gate(tmp_path: Path) -> None:
    plugin = plugin_root()
    state, project = seed_state(tmp_path)

    translated = bridge_normalizes(TEAM_TASK_UPDATE, "team_task_update")
    # The bridge's own output is what the gate consumes -- nothing is
    # hand-written here, so removing the translation fails this test.
    assert translated.get("taskId") == TASK_ID, translated
    assert translated.get("status") == "completed", translated

    fired = run_gate(
        plugin, state, project,
        hook_frame(project, translated, native="team_task_update", lead=True),
    )
    context = advisory_context(fired)
    assert context is not None, "the real gate suppressed the translated completion write"
    # Naming the seeded task proves the gate resolved the disk task (its
    # subject and owner are read from the file, not from the frame).
    assert f"Teachback Task {TASK_ID}" in context, context
    assert "metadata.teachback_submit" in context, context

    raw = run_gate(
        plugin, state, project,
        hook_frame(project, dict(TEAM_TASK_UPDATE), native="team_task_update", lead=True),
    )
    assert advisory_context(raw) is None, "the untranslated snake_case write fired an advisory"


def test_pact_task_metadata_translation_fires_the_real_gate(tmp_path: Path) -> None:
    plugin = plugin_root()
    state, project = seed_state(tmp_path, status="in_progress")

    translated = bridge_normalizes(PACT_TASK_METADATA, "pact_task_metadata")
    assert translated.get("taskId") == TASK_ID, translated
    assert isinstance(translated.get("metadata"), dict), translated

    fired = run_gate(
        plugin, state, project,
        hook_frame(project, translated, native="pact_task_metadata", lead=False),
    )
    context = advisory_context(fired)
    assert context is not None, "the real gate suppressed the translated metadata write"
    assert f"Teachback Task {TASK_ID}" in context, context
    assert "variety_acknowledgment" in context, context

    raw = run_gate(
        plugin, state, project,
        hook_frame(project, dict(PACT_TASK_METADATA), native="pact_task_metadata", lead=False),
    )
    assert advisory_context(raw) is None, "the untranslated snake_case write fired an advisory"


def test_the_completion_rule_needs_task_id_not_only_status(tmp_path: Path) -> None:
    """The isolating control: status is present in BOTH frames.

    If only ``status`` were load-bearing, removing ``taskId`` would still fire.
    It must not: without the id the gate cannot resolve the task file, so it
    cannot know the subject is teachback-shaped.
    """
    plugin = plugin_root()
    state, project = seed_state(tmp_path)

    translated = bridge_normalizes(TEAM_TASK_UPDATE, "team_task_update")
    assert translated.get("status") == "completed", translated
    assert translated.get("taskId") == TASK_ID, translated

    without_id = {key: value for key, value in translated.items() if key != "taskId"}
    quashed = run_gate(
        plugin, state, project,
        hook_frame(project, without_id, native="team_task_update", lead=True),
    )
    assert advisory_context(quashed) is None, (
        "the completed leg fired with status present but no taskId: " + json.dumps(quashed.stdout)
    )

    with_id = run_gate(
        plugin, state, project,
        hook_frame(project, translated, native="team_task_update", lead=True),
    )
    assert f"Teachback Task {TASK_ID}" in (advisory_context(with_id) or "")


def test_the_advisory_depends_on_the_seeded_task_file(tmp_path: Path) -> None:
    """Same camelCase frame, different subject on disk: the advisory goes away.

    That is only true if the gate read the disk task -- which is the property
    that makes the positive case a resolution proof rather than a
    failure-to-suppress.
    """
    plugin = plugin_root()
    state, project = seed_state(tmp_path, subject="CODE: not a teachback task")

    translated = bridge_normalizes(TEAM_TASK_UPDATE, "team_task_update")
    # Same PENDING-INTEGRATION signal as the positives: without the bridge's
    # translation this test could pass for the wrong reason.
    assert translated.get("taskId") == TASK_ID, translated
    completed = run_gate(
        plugin, state, project,
        hook_frame(project, translated, native="team_task_update", lead=True),
    )
    context = advisory_context(completed)
    assert context is None or "Teachback Task" not in context, context
