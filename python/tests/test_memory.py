"""The memory backend seam: location reporting, and the MCP tools over it."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Mapping

import pytest

from pact_harness import paths
from pact_harness.memory import CliMemoryBackend, MemoryBackendError, MemoryStatus
from pact_harness.mcp.tools import ToolOptions, call_tool


def plugin_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    candidate = paths.resolve_plugin_root(env={}, harness_root=root)
    if candidate is None or not candidate.is_dir():
        pytest.skip("vendored submodule not checked out")
    return candidate


class StubBackend:
    def __init__(self) -> None:
        self.saved: list[Mapping[str, Any]] = []
        self.searched: list[tuple[str, int]] = []

    def status(self) -> MemoryStatus:
        return MemoryStatus(
            backend="stub",
            location="/tmp/stub-memory",
            exists=True,
            size_bytes=42,
            detail="stub store",
        )

    def save(self, memory: Mapping[str, Any]) -> dict[str, Any]:
        self.saved.append(memory)
        return {"ok": True, "id": "mem-1"}

    def search(self, query: str, limit: int = 10) -> dict[str, Any]:
        self.searched.append((query, limit))
        return {"ok": True, "results": [{"id": "mem-1", "score": 0.9}]}


class FailingBackend(StubBackend):
    def save(self, memory: Mapping[str, Any]) -> dict[str, Any]:
        raise MemoryBackendError("BACKEND_DOWN: cannot reach the store")


def test_the_backend_resolves_the_pinned_location(tmp_path: Path) -> None:
    backend = CliMemoryBackend(
        plugin_root=plugin_root(),
        env={"HOME": str(tmp_path), "PATH": os.environ.get("PATH", "/usr/bin:/bin")},
    )
    status = backend.status()
    assert status.backend == "pact-memory-cli"
    assert status.location == str(tmp_path / ".claude" / "pact-memory")
    assert status.exists is False
    assert status.size_bytes is None
    assert "no store yet" in status.detail


def test_status_does_not_open_the_store(tmp_path: Path) -> None:
    # An empty file called memory.db is enough for the existence probe. Opening
    # it as SQLite would either fail or create a journal beside it, and the
    # status command must not change what it measures.
    location = tmp_path / ".claude" / "pact-memory"
    location.mkdir(parents=True)
    (location / "memory.db").write_bytes(b"")
    backend = CliMemoryBackend(
        plugin_root=plugin_root(),
        env={"HOME": str(tmp_path), "PATH": os.environ.get("PATH", "/usr/bin:/bin")},
    )
    status = backend.status()
    assert status.exists is True
    assert status.size_bytes == 0
    assert sorted(path.name for path in location.iterdir()) == ["memory.db"]


def test_mcp_memory_status_uses_the_backend() -> None:
    stub = StubBackend()
    result = call_tool("pact_memory_status", {}, ToolOptions(memory=stub))
    assert result["isError"] is False
    payload = json.loads(result["content"][0]["text"])
    assert payload["backend"] == "stub"
    assert payload["exists"] is True
    assert payload["size_bytes"] == 42


def test_mcp_memory_save_passes_the_object_through() -> None:
    stub = StubBackend()
    memory = {"type": "lesson", "content": "prefer absolute paths"}
    result = call_tool("pact_memory_save", {"memory": memory}, ToolOptions(memory=stub))
    assert result["isError"] is False
    assert stub.saved == [memory]
    assert json.loads(result["content"][0]["text"])["id"] == "mem-1"


def test_mcp_memory_search_passes_the_query_and_limit() -> None:
    stub = StubBackend()
    result = call_tool(
        "pact_memory_search", {"query": "pool leak", "limit": 3}, ToolOptions(memory=stub)
    )
    assert result["isError"] is False
    assert stub.searched == [("pool leak", 3)]


def test_mcp_memory_search_rejects_a_bad_limit() -> None:
    stub = StubBackend()
    result = call_tool(
        "pact_memory_search", {"query": "x", "limit": 0}, ToolOptions(memory=stub)
    )
    assert result["isError"] is True
    assert "limit must be" in result["content"][0]["text"]


def test_mcp_memory_save_requires_an_object() -> None:
    result = call_tool("pact_memory_save", {"memory": "nope"}, ToolOptions(memory=StubBackend()))
    assert result["isError"] is True


def test_a_backend_failure_becomes_a_tool_error() -> None:
    result = call_tool(
        "pact_memory_save",
        {"memory": {"content": "x"}},
        ToolOptions(memory=FailingBackend()),
    )
    assert result["isError"] is True
    assert "BACKEND_DOWN" in result["content"][0]["text"]


def test_the_cli_reports_the_backend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from pact_harness import cli

    monkeypatch.setenv("HOME", str(tmp_path))
    code = cli.main(["memory", "status", "--json", "--plugin-root", str(plugin_root())])
    assert code == 0


def test_the_d2_guard_refuses_the_test_override_outside_a_temp_root(monkeypatch: pytest.MonkeyPatch) -> None:
    from pact_harness.memory import require_temp_root_for_test_override

    # Adapter-less resolution reads the operator's HOME. Pin a durable HOME so
    # the refusal does not depend on where the test runner keeps its scratch.
    monkeypatch.setenv("HOME", "/pact-harness-durable-home")
    with pytest.raises(MemoryBackendError) as caught:
        require_temp_root_for_test_override(
            {
                "PACT_TEST_MEMORY_DIR": "/tmp/pact-mem",
                "PACT_HOME": "/pact-harness-durable-state",
            }
        )
    assert "TEST_MEMORY_DIR_OUTSIDE_TEMP_ROOT" in str(caught.value)


def test_the_d2_guard_allows_a_throwaway_temp_state_root(tmp_path: Path) -> None:
    from pact_harness.memory import require_temp_root_for_test_override

    require_temp_root_for_test_override(
        {
            "PACT_TEST_MEMORY_DIR": str(tmp_path / "mem"),
            "PACT_HOME": str(tmp_path / "state"),
        }
    )


def test_inspect_copy_verifies_without_touching_the_staging_copy(
    tmp_path: Path,
) -> None:
    import hashlib

    from _memory_db import make_memory_db

    staging = make_memory_db(tmp_path / "staging" / "memory.db")
    before = hashlib.sha256(staging.read_bytes()).hexdigest()
    backend = CliMemoryBackend(
        plugin_root=plugin_root(),
        env={"HOME": str(tmp_path), "PATH": os.environ.get("PATH", "/usr/bin:/bin")},
    )
    result = backend.inspect_copy(staging)
    assert result["integrity_ok"] is True
    assert result["total_count"] == 0
    assert sorted(path.name for path in staging.parent.iterdir()) == ["memory.db"]
    assert hashlib.sha256(staging.read_bytes()).hexdigest() == before


def test_the_product_never_imports_sqlite3() -> None:
    # The seam invariant (P3 design 4.4): only the isolated shim may use sqlite3,
    # and it does so from a child-process string, not an import of the product.
    import ast

    source_root = Path(__file__).resolve().parents[1] / "src"
    offenders: list[str] = []
    for path in sorted(source_root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                if any(alias.name.split(".")[0] == "sqlite3" for alias in node.names):
                    offenders.append(str(path))
            elif isinstance(node, ast.ImportFrom):
                if (node.module or "").split(".")[0] == "sqlite3":
                    offenders.append(str(path))
    assert offenders == []


def test_the_cli_plans_a_migration_and_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from _memory_db import make_memory_db as build_db

    from pact_harness import cli

    home = tmp_path / "home"
    mem = tmp_path / "mem"
    state = tmp_path / "state"
    mem.mkdir()
    build_db(mem / "memory.db")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PACT_TEST_MEMORY_DIR", str(mem))
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[1] / "src"))
    code = cli.main(
        [
            "migrate-memory",
            "--to", str(state / "memory"),
            "--json",
            "--plugin-root", str(plugin_root()),
        ]
    )
    assert code == 0
    assert not (state / "memory" / "memory.db").exists()
    assert not (mem / "memory.db").is_symlink()


def test_the_cli_refuses_apply_and_dry_run_together(tmp_path: Path) -> None:
    from pact_harness import cli

    code = cli.main(
        [
            "migrate-memory",
            "--apply",
            "--dry-run",
            "--plugin-root", str(plugin_root()),
        ]
    )
    assert code == 2


def test_the_d2_guard_honours_an_explicit_state_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # S5: re-resolving with adapter=None turned a claude-code CLAUDE_CONFIG_DIR
    # temp setup into ~/.pact and falsely refused the lane.
    from pact_harness.memory import require_temp_root_for_test_override
    from pact_harness.paths import resolve_state_root

    monkeypatch.setenv("HOME", "/pact-harness-durable-home")
    env = {
        "PACT_TEST_MEMORY_DIR": str(tmp_path / "mem"),
        "CLAUDE_CONFIG_DIR": str(tmp_path / "claude-state"),
    }
    state = resolve_state_root(adapter="claude-code", env=env, home=tmp_path)
    require_temp_root_for_test_override(env, state.path)  # allowed: a temp root
    with pytest.raises(MemoryBackendError):
        require_temp_root_for_test_override(
            dict(env, PACT_HOME="/pact-harness-durable-state")
        )


def test_inspect_copy_handles_uri_special_characters(tmp_path: Path) -> None:
    # N2: the staging URI must percent-encode so spaces, "?" and "#" cannot
    # change the URI query or fragment.
    import shutil

    from _memory_db import make_memory_db

    source = make_memory_db(tmp_path / "source" / "memory.db")
    staging_dir = tmp_path / "a b?c#d"
    staging_dir.mkdir()
    staging = staging_dir / "memory.db"
    shutil.copy2(source, staging)
    backend = CliMemoryBackend(
        plugin_root=plugin_root(),
        env={"HOME": str(tmp_path), "PATH": os.environ.get("PATH", "/usr/bin:/bin")},
    )
    result = backend.inspect_copy(staging)
    assert result["integrity_ok"] is True
    assert result["total_count"] == 0
    assert sorted(path.name for path in staging_dir.iterdir()) == ["memory.db"]


def test_the_memory_surfaces_do_not_import_sqlite3_at_runtime() -> None:
    # T-N3: the AST test alone lets __import__("sqlite3") pass; import the
    # surfaces in a fresh interpreter and assert the module table is clean.
    import subprocess
    import sys

    code = (
        "import sys\n"
        "import pact_harness.memory\n"
        "import pact_harness.memory_migration\n"
        "import pact_harness.cli\n"
        "assert \"sqlite3\" not in sys.modules, sorted(m for m in sys.modules if \"sqlite\" in m)\n"
        "assert \"pysqlite3\" not in sys.modules\n"
        "print(\"ok\")\n"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    env.pop("CLAUDE_CONFIG_DIR", None)
    completed = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env=env,
        cwd=str(Path(__file__).resolve().parents[2]),
    )
    assert completed.returncode == 0, completed.stderr


def test_the_cli_memory_status_enforces_the_d2_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # T-S2: this exercises the CliMemoryBackend.status call site; removing that
    # call makes `pact memory status` succeed under a durable state root.
    from pact_harness import cli

    monkeypatch.setenv("PACT_HOME", "/pact-harness-durable-state")
    monkeypatch.setenv("PACT_TEST_MEMORY_DIR", str(tmp_path / "mem"))
    code = cli.main(["memory", "status", "--json", "--plugin-root", str(plugin_root())])
    assert code == 1
    assert "TEST_MEMORY_DIR_OUTSIDE_TEMP_ROOT" in capsys.readouterr().err


def test_the_cli_migrate_memory_enforces_the_d2_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # T-S2: the migration command surface must refuse the override too.
    from pact_harness import cli

    monkeypatch.setenv("PACT_HOME", "/pact-harness-durable-state")
    monkeypatch.setenv("PACT_TEST_MEMORY_DIR", str(tmp_path / "mem"))
    code = cli.main([
        "migrate-memory",
        "--to", str(tmp_path / "target"),
        "--json",
        "--plugin-root", str(plugin_root()),
    ])
    assert code == 1
    assert "TEST_MEMORY_DIR_OUTSIDE_TEMP_ROOT" in capsys.readouterr().err

def test_mcp_memory_save_enforces_the_d2_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Final hardening: the save/search surfaces go through CliMemoryBackend._run;
    # removing that guard call makes the tool execute the vendor CLI instead of
    # refusing, so the specific-code assertion fails.
    monkeypatch.setenv("PACT_TEST_MEMORY_DIR", str(tmp_path / "mem"))
    options = ToolOptions(plugin_root=plugin_root(), state_root=Path("/pact-harness-durable-state"))
    result = call_tool("pact_memory_save", {"memory": {"context": "x"}}, options)
    assert result["isError"] is True
    assert "TEST_MEMORY_DIR_OUTSIDE_TEMP_ROOT" in result["content"][0]["text"]


def test_mcp_memory_search_enforces_the_d2_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PACT_TEST_MEMORY_DIR", str(tmp_path / "mem"))
    options = ToolOptions(plugin_root=plugin_root(), state_root=Path("/pact-harness-durable-state"))
    result = call_tool("pact_memory_search", {"query": "x"}, options)
    assert result["isError"] is True
    assert "TEST_MEMORY_DIR_OUTSIDE_TEMP_ROOT" in result["content"][0]["text"]
