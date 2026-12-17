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
    out = []
    for entry in sorted(root.rglob("*")):
        rel = str(entry.relative_to(root))
        if entry.is_dir():
            out.append(("d", rel))
        else:
            out.append(("f", rel + ":" + entry.read_bytes().hex()))
    return out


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
    expected_baseline = session_dir.parent / drift._BASELINE
    assert result["baselinePath"] == str(expected_baseline)
    assert Path(result["baselinePath"]).name == "claude-md-baseline.json"
    assert Path(result["baselinePath"]).parent == session_dir.parent
    source = result["resolverSource"]
    assert source["baselineWriter"] == drift._write_baseline.__qualname__ == "_write_baseline"
    assert source["baselineWriterLine"] == drift._write_baseline.__code__.co_firstlineno
    assert source["baselineConstant"] == drift._BASELINE
    pinned_doc = (plugin_root() / "hooks/shared/claude_md_manager.py").read_text(encoding="utf-8").splitlines()
    assert source["firstLine"] > 0
    assert pinned_doc[source["firstLine"] - 1].lstrip().startswith("def resolve_managed_document")
    assert not expected_baseline.exists()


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
