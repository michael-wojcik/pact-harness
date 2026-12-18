"""Fresh witness for the pinned project-memory resolver RPC (F-08 / A16).

These tests characterize the pinned upstream resolver on scratch fixtures before
asserting that the DSH worker wrapper returns its answer unchanged and never
creates a document, baseline, or state directory of its own.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest

from pact_harness import paths
from pact_harness.runtime import project_memory, warm


def plugin_root() -> Path:
    root = paths.find_harness_root()
    assert root is not None
    candidate = paths.resolve_plugin_root(env={}, harness_root=root)
    if candidate is None or not candidate.is_dir():
        candidate = Path(__file__).resolve().parents[2] / "vendor" / "pact-plugin" / "pact-plugin"
    assert candidate.is_dir()
    return candidate


def request_for(cwd: Path, project_dir: Path, state_root: Path, session_id: str = "sess-resolver") -> dict:
    return {
        "cwd": str(cwd),
        "projectDir": str(project_dir),
        "sessionId": session_id,
        "stateRoot": str(state_root),
        "teamName": "session-test",
    }


def state_root(tmp_path: Path) -> Path:
    state = tmp_path / "claude"
    state.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    return state


def tree(root: Path) -> list[tuple[str, str]]:
    """Snapshot fixture metadata without following symlinks or reading targets."""
    out: list[tuple[str, str]] = []
    pending = [root]
    while pending:
        directory = pending.pop()
        with os.scandir(directory) as iterator:
            names = sorted(entry.name for entry in iterator)
        for name in names:
            entry = directory / name
            rel = str(entry.relative_to(root))
            if entry.is_symlink():
                out.append(("l", rel + "->" + os.readlink(entry)))
            elif entry.is_dir():
                out.append(("d", rel))
                pending.append(entry)
            else:
                out.append(("f", rel + ":" + entry.read_bytes().hex()))
    return sorted(out)


def git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
             "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"},
    )


def test_resolves_existing_canonical_doc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = state_root(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    project = tmp_path / "project"
    (project / ".claude").mkdir(parents=True)
    canonical = project / ".claude" / "CLAUDE.md"
    canonical.write_text("# canonical\n", encoding="utf-8")
    (project / "CLAUDE.md").write_text("# root alternate should lose\n", encoding="utf-8")
    before = tree(tmp_path)
    result = project_memory.resolve_project_memory(plugin_root(), request_for(project, project, state))
    assert result["status"] == "ok" and result["ok"] is True
    assert result["type"] == "resolve_project_memory"
    target = result["target"]
    assert target["path"] == str(canonical)
    assert target["base"] == str(project.resolve())
    assert target["realpath"] == str(canonical.resolve())
    assert target["exists"] is True
    assert target["canonicalProjectRoot"] == str(project.resolve())
    assert result["sessionDir"] == str(state / "pact-sessions" / project.name / "sess-resolver")
    assert result["resolverSource"]["module"] == "shared.claude_md_manager"
    assert result["resolverSource"]["function"] == "resolve_managed_document"
    assert Path(result["resolverSource"]["file"]).resolve() == (plugin_root() / "hooks/shared/claude_md_manager.py").resolve()
    assert result["request"]["projectDir"] == str(project)
    assert tree(tmp_path) == before


def test_resolves_absent_doc_without_creating_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = state_root(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    project = tmp_path / "absent"
    project.mkdir()
    before = tree(tmp_path)
    result = project_memory.resolve_project_memory(plugin_root(), request_for(project, project, state))
    assert result["status"] == "ok"
    assert result["target"]["path"] == str(project / ".claude" / "CLAUDE.md")
    assert result["target"]["base"] == str(project.resolve())
    assert result["target"]["exists"] is False
    assert result["target"]["realpath"] == str((project / ".claude" / "CLAUDE.md").resolve())
    assert tree(tmp_path) == before
    assert not (project / ".claude").exists()
    assert not Path(result["baselinePath"]).exists()


def test_root_claude_md_is_selected_when_dot_claude_doc_is_absent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = state_root(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    project = tmp_path / "rootdoc"
    project.mkdir()
    doc = project / "CLAUDE.md"
    doc.write_text("# root\n", encoding="utf-8")
    result = project_memory.resolve_project_memory(plugin_root(), request_for(project, project, state))
    assert result["status"] == "ok"
    assert result["target"]["path"] == str(doc)
    assert result["target"]["exists"] is True


def test_resolves_enclosing_checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if shutil.which("git") is None:
        pytest.skip("git is required to build the enclosing-checkout fixture")
    state = state_root(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    main = tmp_path / "main-checkout"
    main.mkdir()
    git(main, "init", "-q")
    (main / "tracked.txt").write_text("x\n", encoding="utf-8")
    git(main, "add", ".")
    git(main, "commit", "-qm", "init")
    linked = tmp_path / "linked-worktree"
    git(main, "worktree", "add", "-q", "-b", "feature", str(linked))
    # The main checkout gains its document after the linked worktree is cut,
    # so only the enclosing checkout holds it (pinned resolver characterization).
    (main / ".claude").mkdir()
    main_doc = main / ".claude" / "CLAUDE.md"
    main_doc.write_text("# main memory\n", encoding="utf-8")
    assert not (linked / ".claude").exists()
    before = tree(tmp_path)
    result = project_memory.resolve_project_memory(plugin_root(), request_for(linked, linked, state))
    assert result["status"] == "ok", result
    assert result["target"]["path"] == str(main_doc.resolve())
    assert result["target"]["base"] == str(main.resolve())
    assert result["target"]["exists"] is True
    assert result["target"]["canonicalProjectRoot"] == str(main.resolve())
    assert result["sessionDir"] == str(state / "pact-sessions" / linked.name / "sess-resolver")
    assert result["resolverSource"]["baselineFile"].endswith("hooks/shared/claude_md_drift.py")
    assert tree(tmp_path) == before


def test_refuses_user_global(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = state_root(tmp_path)
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    for project in (state, home):
        before = tree(tmp_path)
        result = project_memory.resolve_project_memory(plugin_root(), request_for(project, project, state))
        assert result["type"] == "resolve_project_memory"
        assert result["status"] == "error"
        assert result["ok"] is False
        assert result["code"] == "user_global_document_refused"
        assert "user_global" in result["error"]
        assert result["message"] == result["error"]
        assert tree(tmp_path) == before


def test_baseline_path_matches_pinned_writer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = state_root(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    project = tmp_path / "baseline-project"
    (project / ".claude").mkdir(parents=True)
    (project / ".claude" / "CLAUDE.md").write_text("# doc\n", encoding="utf-8")
    result = project_memory.resolve_project_memory(plugin_root(), request_for(project, project, state))
    assert result["status"] == "ok"
    _manager, drift, _context, _scope, _paths = project_memory._load_pinned(plugin_root())
    assert drift._BASELINE == "claude-md-baseline.json"
    session_dir = Path(result["sessionDir"])
    assert session_dir == state / "pact-sessions" / project.name / "sess-resolver"
    expected_baseline = (session_dir.parent / drift._BASELINE).resolve(strict=False)
    assert result["baselinePath"] == str(expected_baseline)
    assert Path(result["baselinePath"]).is_absolute()
    assert Path(result["baselinePath"]) == expected_baseline
    assert Path(result["baselinePath"]).name == "claude-md-baseline.json"
    assert Path(result["baselinePath"]).parent == session_dir.parent.resolve(strict=False)
    source = result["resolverSource"]
    assert source["baselineWriter"] == drift._write_baseline.__qualname__ == "_write_baseline"
    assert source["baselineWriterLine"] == drift._write_baseline.__code__.co_firstlineno
    assert source["baselineConstant"] == drift._BASELINE
    pinned_doc = (plugin_root() / "hooks/shared/claude_md_manager.py").read_text(encoding="utf-8").splitlines()
    assert source["firstLine"] > 0
    assert pinned_doc[source["firstLine"] - 1].lstrip().startswith("def resolve_managed_document")
    assert not expected_baseline.exists()


def test_symlink_alias_state_root_returns_canonical_baseline_without_rewriting_other_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    physical = tmp_path / "physical-state"
    physical.mkdir()
    alias = tmp_path / "state-alias"
    os.symlink(physical, alias, target_is_directory=True)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    project = tmp_path / "alias-project"
    (project / ".claude").mkdir(parents=True)
    doc = project / ".claude" / "CLAUDE.md"
    doc.write_text("# alias doc\n", encoding="utf-8")
    request = request_for(project, project, alias)
    before = tree(tmp_path)
    result = project_memory.resolve_project_memory(plugin_root(), request)
    assert result["status"] == "ok", result
    raw_baseline = alias / "pact-sessions" / project.name / "claude-md-baseline.json"
    canonical_baseline = raw_baseline.resolve(strict=False)
    assert canonical_baseline.is_relative_to(physical.resolve(strict=False))
    assert result["baselinePath"] == str(canonical_baseline)
    assert Path(result["baselinePath"]).is_absolute()
    assert result["baselinePath"] != str(raw_baseline)
    # Only baselinePath is canonicalized. The request keeps the raw alias and
    # sessionDir/target stay exactly as the pinned resolver produced them.
    assert result["request"]["stateRoot"] == str(alias)
    assert result["request"]["stateRoot"] == request["stateRoot"]
    assert result["sessionDir"] == str(alias / "pact-sessions" / project.name / "sess-resolver")
    assert result["target"]["path"] == str(doc)
    assert result["target"]["realpath"] == str(doc.resolve())
    assert tree(tmp_path) == before
    assert not canonical_baseline.exists()


@pytest.mark.parametrize("escape_kind", ["parent_directory_symlink", "baseline_file_symlink"])
def test_symlink_escaped_baseline_is_refused_with_typed_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, escape_kind: str
) -> None:
    state = state_root(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    project = tmp_path / "escape-project"
    (project / ".claude").mkdir(parents=True)
    (project / ".claude" / "CLAUDE.md").write_text("# doc\n", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    if escape_kind == "parent_directory_symlink":
        os.symlink(outside, state / "pact-sessions", target_is_directory=True)
    else:
        sessions_dir = state / "pact-sessions" / project.name
        sessions_dir.mkdir(parents=True)
        escaped = sessions_dir / "claude-md-baseline.json"
        (outside / "escaped-baseline.json").write_text("outside baseline untouched\n", encoding="utf-8")
        os.symlink(outside / "escaped-baseline.json", escaped)
    request = request_for(project, project, state)
    before = tree(tmp_path)
    result = project_memory.resolve_project_memory(plugin_root(), request)
    assert result["type"] == "resolve_project_memory"
    assert result["status"] == "error" and result["ok"] is False
    assert result["code"] == project_memory.ERROR_MISMATCH
    assert result["code"] == "resolver_mismatch"
    assert "escapes canonical adapter stateRoot" in result["error"]
    assert result["message"] == result["error"]
    assert "baselinePath" not in result
    assert tree(tmp_path) == before
    if escape_kind == "parent_directory_symlink":
        assert not (outside / "escaped-baseline.json").exists()
    else:
        assert (outside / "escaped-baseline.json").read_text(encoding="utf-8") == "outside baseline untouched\n"


def test_contained_baseline_symlink_to_existing_target_remains_valid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = state_root(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    project = tmp_path / "contained-baseline-project"
    (project / ".claude").mkdir(parents=True)
    (project / ".claude" / "CLAUDE.md").write_text("# doc\n", encoding="utf-8")
    session_dir = state / "pact-sessions" / project.name
    session_dir.mkdir(parents=True)
    physical_target = session_dir / "physical-baseline.json"
    physical_target.write_text("{\"phase\": \"ready\"}\n", encoding="utf-8")
    baseline_link = session_dir / "claude-md-baseline.json"
    os.symlink(physical_target.name, baseline_link)
    request = request_for(project, project, state)
    before = tree(tmp_path)
    result = project_memory.resolve_project_memory(plugin_root(), request)
    assert result["status"] == "ok", result
    assert result["baselinePath"] == str(physical_target.resolve(strict=False))
    assert result["baselinePath"] != str(baseline_link)
    assert result["request"]["stateRoot"] == request["stateRoot"]
    assert result["sessionDir"] == str(session_dir / "sess-resolver")
    assert physical_target.read_text(encoding="utf-8") == "{\"phase\": \"ready\"}\n"
    assert tree(tmp_path) == before


@pytest.mark.parametrize(
    "loop_kind",
    ["baseline_self_loop", "baseline_multistep_cycle", "cyclic_parent_in_state_root"],
)
def test_real_symlink_loops_fail_closed_as_typed_mismatch_without_mutation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loop_kind: str
) -> None:
    state = state_root(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    project = tmp_path / f"{loop_kind}-project"
    (project / ".claude").mkdir(parents=True)
    (project / ".claude" / "CLAUDE.md").write_text("# doc\n", encoding="utf-8")
    session_dir = state / "pact-sessions" / project.name
    baseline_path = session_dir / "claude-md-baseline.json"
    if loop_kind == "baseline_self_loop":
        session_dir.mkdir(parents=True)
        os.symlink(baseline_path.name, baseline_path)
    elif loop_kind == "baseline_multistep_cycle":
        session_dir.mkdir(parents=True)
        os.symlink("loop-b", baseline_path)
        os.symlink("loop-c", session_dir / "loop-b")
        os.symlink(baseline_path.name, session_dir / "loop-c")
    else:
        # A cyclic symlink parent below the real state root; the raw lexical
        # baseline remains under that root and the loop lies on its traversal.
        os.symlink("cycle-a", state / "pact-sessions")
        os.symlink("cycle-b", state / "cycle-a")
        os.symlink("cycle-a", state / "cycle-b")
    # The adapter returns one stable pathless diagnosis on every interpreter:
    # 3.12's pinned path builder raises RuntimeError earlier, while newer
    # interpreters return the unresolved path to the explicit loop guard.
    expected = (
        "cannot canonicalise pinned baseline path: symlink loop detected while resolving "
        "baseline or its parent components"
    )
    before = tree(tmp_path)
    assert any(kind == "l" for kind, _ in before), before
    with pytest.raises(project_memory.ResolverError) as raised:
        project_memory._confined_baseline_path(baseline_path, state)
    assert raised.value.code == project_memory.ERROR_MISMATCH
    assert raised.value.message == expected
    result = project_memory.resolve_project_memory(plugin_root(), request_for(project, project, state))
    assert result["type"] == "resolve_project_memory"
    assert result["status"] == "error" and result["ok"] is False
    assert result["code"] == "resolver_mismatch"
    assert result["error"] == expected
    assert result["message"] == expected
    assert set(result) == {"type", "status", "ok", "code", "error", "message"}
    assert "baselinePath" not in result
    assert tree(tmp_path) == before


def test_cyclic_state_root_is_rejected_before_public_availability_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = state_root(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    project = tmp_path / "cyclic-root-project"
    (project / ".claude").mkdir(parents=True)
    (project / ".claude" / "CLAUDE.md").write_text("# doc\n", encoding="utf-8")
    cyclic_root = tmp_path / "cyclic-state-root"
    os.symlink("cyclic-state-root-b", cyclic_root)
    os.symlink("cyclic-state-root", tmp_path / "cyclic-state-root-b")
    baseline_path = cyclic_root / "pact-sessions" / project.name / "claude-md-baseline.json"
    expected = "cannot canonicalise state root: symlink loop detected while resolving state root"
    before = tree(tmp_path)
    assert any(kind == "l" for kind, _ in before), before
    with pytest.raises(project_memory.ResolverError) as raised:
        project_memory._confined_baseline_path(baseline_path, cyclic_root)
    assert raised.value.code == project_memory.ERROR_MISMATCH
    assert raised.value.message == expected
    result = project_memory.resolve_project_memory(plugin_root(), request_for(project, project, cyclic_root))
    assert result["type"] == "resolve_project_memory"
    assert result["status"] == "error" and result["ok"] is False
    assert result["code"] == "resolver_mismatch"
    assert result["error"] == expected
    assert result["message"] == expected
    assert set(result) == {"type", "status", "ok", "code", "error", "message"}
    assert "baselinePath" not in result
    assert tree(tmp_path) == before
    # A cyclic symlink is never a directory to the filesystem predicates; the
    # fixture itself is the root loop and must remain untouched.
    assert cyclic_root.is_symlink()
    assert not cyclic_root.is_dir()



@pytest.mark.parametrize("loop_kind", ["session_leaf_self_loop", "session_leaf_multistep_cycle"])
def test_real_pinned_session_leaf_cycles_are_typed_mismatch_without_mutation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loop_kind: str
) -> None:
    state = state_root(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    project = tmp_path / f"{loop_kind}-project"
    (project / ".claude").mkdir(parents=True)
    (project / ".claude" / "CLAUDE.md").write_text("# doc\n", encoding="utf-8")
    session_parent = state / "pact-sessions" / project.name
    session_parent.mkdir(parents=True)
    session_leaf = session_parent / "sess-resolver"
    if loop_kind == "session_leaf_self_loop":
        os.symlink(session_leaf.name, session_leaf)
    else:
        os.symlink("session-next", session_leaf)
        os.symlink("session-tail", session_parent / "session-next")
        os.symlink(session_leaf.name, session_parent / "session-tail")
    expected = (
        "cannot canonicalise pinned session directory: symlink loop detected while resolving "
        "the pinned session directory"
    )
    baseline = session_parent / "claude-md-baseline.json"
    before = tree(tmp_path)
    assert any(kind == "l" for kind, _ in before), before
    # The sibling baseline is a normal contained path; it must not be blamed
    # for the cycle in the pinned session leaf.
    assert project_memory._confined_baseline_path(baseline, state) == baseline.resolve(strict=False)
    with pytest.raises(project_memory.ResolverError) as raised:
        project_memory._reject_symlink_loop(session_leaf, "pinned session directory")
    assert raised.value.code == project_memory.ERROR_MISMATCH
    assert raised.value.message == expected
    result = project_memory.resolve_project_memory(plugin_root(), request_for(project, project, state))
    assert result["type"] == "resolve_project_memory"
    assert result["status"] == "error" and result["ok"] is False
    assert result["code"] == "resolver_mismatch"
    assert result["error"] == expected
    assert result["message"] == expected
    assert set(result) == {"type", "status", "ok", "code", "error", "message"}
    assert "baselinePath" not in result
    assert tree(tmp_path) == before
    # The valid sibling baseline still resolves and is not itself rejected.
    assert project_memory._confined_baseline_path(baseline, state) == baseline.resolve(strict=False)


@pytest.mark.parametrize("loop_kind", ["reserved_baseline_self_loop", "reserved_baseline_multistep_cycle"])
def test_r22_reserved_looking_session_id_is_sanitized_away_from_baseline_leaf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loop_kind: str
) -> None:
    state = state_root(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    project = tmp_path / f"{loop_kind}-project"
    (project / ".claude").mkdir(parents=True)
    (project / ".claude" / "CLAUDE.md").write_text("# doc\n", encoding="utf-8")
    session_parent = state / "pact-sessions" / project.name
    session_parent.mkdir(parents=True)
    # Pinned sanitisation replaces the dot with an underscore: the public
    # session id maps to the distinct `claude-md-baseline_json` leaf. A cycle
    # planted at the dotted baseline filename is therefore a genuine baseline loop.
    baseline = session_parent / "claude-md-baseline.json"
    if loop_kind == "reserved_baseline_self_loop":
        os.symlink(baseline.name, baseline)
    else:
        os.symlink("reserved-baseline-next", baseline)
        os.symlink("reserved-baseline-tail", session_parent / "reserved-baseline-next")
        os.symlink(baseline.name, session_parent / "reserved-baseline-tail")
    sanitized_leaf = session_parent / "claude-md-baseline_json"
    assert not os.path.lexists(sanitized_leaf)
    before = tree(tmp_path)
    assert any(kind == "l" for kind, _ in before), before
    request = request_for(project, project, state, session_id="claude-md-baseline.json")
    result = project_memory.resolve_project_memory(plugin_root(), request)
    assert result["type"] == "resolve_project_memory"
    assert result["status"] == "error" and result["ok"] is False
    assert result["code"] == project_memory.ERROR_MISMATCH
    assert result["error"] == project_memory._BASELINE_LOOP_MESSAGE
    assert result["message"] == project_memory._BASELINE_LOOP_MESSAGE
    assert set(result) == {"type", "status", "ok", "code", "error", "message"}
    assert "baselinePath" not in result
    assert tree(tmp_path) == before


@pytest.mark.parametrize("loop_kind", ["sanitized_session_self_loop", "sanitized_session_multistep_cycle"])
def test_r22_sanitized_session_leaf_cycles_report_session_directory_for_reserved_looking_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loop_kind: str
) -> None:
    state = state_root(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    project = tmp_path / f"{loop_kind}-project"
    (project / ".claude").mkdir(parents=True)
    (project / ".claude" / "CLAUDE.md").write_text("# doc\n", encoding="utf-8")
    session_parent = state / "pact-sessions" / project.name
    session_parent.mkdir(parents=True)
    leaf = session_parent / "claude-md-baseline_json"
    if loop_kind == "sanitized_session_self_loop":
        os.symlink(leaf.name, leaf)
    else:
        os.symlink("sanitized-session-next", leaf)
        os.symlink("sanitized-session-tail", session_parent / "sanitized-session-next")
        os.symlink("sanitized-session-next", session_parent / "sanitized-session-tail")
    before = tree(tmp_path)
    assert any(kind == "l" for kind, _ in before), before
    request = request_for(project, project, state, session_id="claude-md-baseline.json")
    result = project_memory.resolve_project_memory(plugin_root(), request)
    assert result["type"] == "resolve_project_memory"
    assert result["status"] == "error" and result["ok"] is False
    assert result["code"] == project_memory.ERROR_MISMATCH
    assert result["error"] == project_memory._SESSION_LOOP_MESSAGE
    assert result["message"] == project_memory._SESSION_LOOP_MESSAGE
    assert set(result) == {"type", "status", "ok", "code", "error", "message"}
    assert "baselinePath" not in result
    assert tree(tmp_path) == before


def test_r22_reserved_looking_session_id_resolves_as_distinct_sanitized_leaf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = state_root(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    project = tmp_path / "reserved-looking-valid-project"
    (project / ".claude").mkdir(parents=True)
    (project / ".claude" / "CLAUDE.md").write_text("# doc\n", encoding="utf-8")
    session_parent = state / "pact-sessions" / project.name
    session_parent.mkdir(parents=True)
    baseline = session_parent / "claude-md-baseline.json"
    baseline.write_text('{"phase": "ready"}\n', encoding="utf-8")
    sanitized_leaf = session_parent / "claude-md-baseline_json"
    before = tree(tmp_path)
    result = project_memory.resolve_project_memory(
        plugin_root(), request_for(project, project, state, session_id="claude-md-baseline.json")
    )
    assert result["status"] == "ok" and result["ok"] is True
    assert result["baselinePath"] == str(baseline.resolve(strict=False))
    assert result["sessionDir"] == str(sanitized_leaf)
    assert result["sessionDir"] != result["baselinePath"]
    assert not os.path.lexists(sanitized_leaf)
    assert tree(tmp_path) == before


def test_non_loop_session_derivation_runtime_error_keeps_truthful_generic_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = state_root(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    project = tmp_path / "generic-runtime-project"
    (project / ".claude").mkdir(parents=True)
    (project / ".claude" / "CLAUDE.md").write_text("# doc\n", encoding="utf-8")
    original_resolve = Path.resolve
    failure_text = "injected pinned session derivation failure"

    def failing_resolve(self: Path, *args, **kwargs):
        if self.name == "sess-resolver" and self.parent.name == project.name and self.parent.parent.name == "pact-sessions":
            # Non-loop RuntimeError injected without calling the vendor code.
            raise RuntimeError(failure_text)
        return original_resolve(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", failing_resolve)
    expected = f"pinned session directory derivation failed: RuntimeError: {failure_text}"
    before = tree(tmp_path)
    result = project_memory.resolve_project_memory(plugin_root(), request_for(project, project, state))
    assert result["type"] == "resolve_project_memory"
    assert result["status"] == "error" and result["ok"] is False
    assert result["code"] == project_memory.ERROR_MISMATCH
    assert result["error"] == expected
    assert result["message"] == expected
    assert set(result) == {"type", "status", "ok", "code", "error", "message"}
    assert "baselinePath" not in result
    assert "symlink loop" not in result["error"].lower()
    assert tree(tmp_path) == before


def test_lexical_dotdot_baseline_escape_is_refused_before_canonicalization(tmp_path: Path) -> None:
    state = tmp_path / "state"
    state.mkdir()
    escaped = state / ".." / "outside-baseline.json"
    # The old raw relative_to check accepted this path because the raw prefix
    # matched. Normalized lexical containment must reject it without disk access.
    assert escaped.relative_to(state).as_posix() == "../outside-baseline.json"
    with pytest.raises(project_memory.ResolverError) as raised:
        project_memory._confined_baseline_path(escaped, state)
    assert raised.value.code == project_memory.ERROR_MISMATCH
    assert "escapes adapter stateRoot" in raised.value.message
    assert "after lexical normalization" in raised.value.message
    # A state root that itself carries .. still works when the normalized
    # baseline stays strictly below the normalized root.
    dotted_root = tmp_path / "scratch" / ".." / "state"
    inside = dotted_root / "pact-sessions" / "project" / "claude-md-baseline.json"
    canonical = project_memory._confined_baseline_path(inside, dotted_root)
    assert canonical == inside.resolve(strict=False)
    assert canonical.is_absolute()
    # Neither containment form accepts the root itself as a baseline target.
    with pytest.raises(project_memory.ResolverError) as equal_lexical:
        project_memory._confined_baseline_path(state, state)
    assert equal_lexical.value.code == project_memory.ERROR_MISMATCH
    os.symlink(state, state / "baseline-link", target_is_directory=True)
    with pytest.raises(project_memory.ResolverError) as equal_resolved:
        project_memory._confined_baseline_path(state / "baseline-link", state)
    assert equal_resolved.value.code == project_memory.ERROR_MISMATCH
    assert "not contained below canonical adapter stateRoot" in equal_resolved.value.message


@pytest.mark.parametrize(
    "failure",
    [
        OSError("injected baseline read failure"),
        RuntimeError("injected baseline canonicalization failure"),
        ValueError("injected invalid baseline path"),
    ],
)
def test_baseline_canonicalization_failure_is_typed_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: Exception
) -> None:
    state = state_root(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    project = tmp_path / "canonical-failure-project"
    project.mkdir()
    original_resolve = Path.resolve

    def failing_resolve(self: Path, *args, **kwargs):
        if self.name == "claude-md-baseline.json":
            raise failure
        return original_resolve(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", failing_resolve)
    before = tree(tmp_path)
    result = project_memory.resolve_project_memory(plugin_root(), request_for(project, project, state))
    assert result["type"] == "resolve_project_memory"
    assert result["status"] == "error" and result["ok"] is False
    assert result["code"] == project_memory.ERROR_MISMATCH
    assert "cannot canonicalise pinned baseline path" in result["error"]
    assert str(failure) in result["error"]
    assert result["message"] == result["error"]
    assert tree(tmp_path) == before


@pytest.mark.parametrize(
    "failure",
    [
        OSError("injected state-root read failure"),
        RuntimeError("injected state-root canonicalization failure"),
        ValueError("injected invalid state-root path"),
    ],
)
def test_state_root_canonicalization_failure_is_typed_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: Exception
) -> None:
    state = state_root(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    project = tmp_path / "state-canonical-failure-project"
    project.mkdir()
    original_resolve = Path.resolve

    def failing_resolve(self: Path, *args, **kwargs):
        if str(self) == str(state):
            raise failure
        return original_resolve(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", failing_resolve)
    before = tree(tmp_path)
    result = project_memory.resolve_project_memory(plugin_root(), request_for(project, project, state))
    assert result["status"] == "error" and result["ok"] is False
    assert result["code"] == project_memory.ERROR_MISMATCH
    assert "cannot canonicalise state root" in result["error"]
    assert str(failure) in result["error"]
    assert result["message"] == result["error"]
    assert tree(tmp_path) == before


def test_unavailable_returns_typed_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = state_root(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    project = tmp_path / "project"
    project.mkdir()
    cases = [
        request_for(project, project, tmp_path / "missing-state"),
        request_for(tmp_path / "missing-cwd", project, state),
        request_for(project, tmp_path / "missing-project", state),
        request_for(project, project, state) | {"stateRoot": "relative/state"},
        request_for(project, project, state) | {"cwd": ""},
        request_for(project, project, state) | {"sessionId": 7},
        request_for(project, project, state) | {"teamName": 7},
    ]
    for req in cases:
        result = project_memory.resolve_project_memory(plugin_root(), req)
        assert result["status"] == "error" and result["ok"] is False
        assert result["type"] == "resolve_project_memory"
        expected_code = "invalid_resolver_request" if req in cases[3:] else "resolver_unavailable"
        assert result["code"] == expected_code, result
        assert isinstance(result["error"], str) and result["error"]
    missing_plugin = project_memory.resolve_project_memory(tmp_path / "no-plugin", request_for(project, project, state))
    assert missing_plugin["status"] == "error"
    assert missing_plugin["code"] == "resolver_unavailable"
    # Non-path session ids are data, not paths, and must not be rejected for shape.
    odd_session = project_memory.resolve_project_memory(plugin_root(), request_for(project, project, state, "team:session/with spaces"))
    assert odd_session["status"] == "ok", odd_session
    assert odd_session["request"]["sessionId"] == "team:session/with spaces"
    assert Path(odd_session["sessionDir"]).name == "team_session_with_spaces"


def test_warm_resolver_timeout_validation_and_rpc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = state_root(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    project = tmp_path / "project"
    project.mkdir()
    plugin = plugin_root()
    for bad in (True, "15", None, 0, -1, float("nan"), float("inf")):
        result = warm._resolve_project_memory(request_for(project, project, state) | {"timeout_s": bad}, plugin)
        assert result["status"] == "error", bad
        assert result["code"] == "invalid_resolver_request", bad
        assert result["ok"] is False
        assert result["type"] == "resolve_project_memory"
    ok = warm._resolve_project_memory(request_for(project, project, state) | {"timeout_s": 5}, plugin)
    assert ok["status"] == "ok" and ok["ok"] is True
    assert ok["target"]["path"] == str(project / ".claude" / "CLAUDE.md")
    bounded = warm._resolve_project_memory(request_for(project, project, state) | {"timeout_s": 10_000}, plugin)
    assert bounded["status"] == "ok"


def test_cached_foreign_shared_modules_do_not_shadow_the_pinned_resolver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An earlier in-process warm import must not poison direct RPC calls."""
    state = state_root(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    project = tmp_path / "project"
    project.mkdir()
    foreign_hooks = tmp_path / "foreign" / "hooks"
    foreign_shared_dir = foreign_hooks / "shared"
    foreign_shared_dir.mkdir(parents=True)

    fake_shared = types.ModuleType("shared")
    fake_shared.__path__ = [str(foreign_shared_dir)]  # type: ignore[attr-defined]
    fake_version = types.ModuleType("shared.version")
    fake_version.VERSION = "foreign-tree"  # type: ignore[attr-defined]
    fake_pin_caps = types.ModuleType("pin_caps")
    fake_pin_caps.PIN_COUNT_CAP = 1  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "shared", fake_shared)
    monkeypatch.setitem(sys.modules, "shared.version", fake_version)
    monkeypatch.setitem(sys.modules, "pin_caps", fake_pin_caps)
    foreign_path = [str(foreign_hooks), *sys.path]
    monkeypatch.setattr(sys, "path", foreign_path)
    before = tree(tmp_path)

    result = project_memory.resolve_project_memory(plugin_root(), request_for(project, project, state))

    assert result["status"] == "ok", result
    assert Path(result["resolverSource"]["file"]).resolve() == (
        plugin_root().resolve() / "hooks" / "shared" / "claude_md_manager.py"
    )
    assert tree(tmp_path) == before
    # The caller's imported modules and search path are exactly as they were.
    assert sys.modules["shared"] is fake_shared
    assert sys.modules["shared.version"] is fake_version
    assert sys.modules["pin_caps"] is fake_pin_caps
    assert sys.path == foreign_path

    _manager, drift, _context, _scope, _paths = project_memory._load_pinned(plugin_root())
    assert Path(drift.__file__).resolve() == (
        plugin_root().resolve() / "hooks" / "shared" / "claude_md_drift.py"
    )
    assert sys.modules["shared"] is fake_shared
    assert sys.modules["shared.version"] is fake_version
    assert sys.modules["pin_caps"] is fake_pin_caps
    assert sys.path == foreign_path
