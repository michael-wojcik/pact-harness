"""NIT: the legacy 'generic' alias normalises at every reporting surface.

The review found pact paths and the pact event envelope still reporting the
legacy id while doctor and capabilities reported the shipped one. These tests
pin both surfaces plus the single normalisation point.
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

from pact_harness import cli, paths
from pact_harness.adapters.registry import normalize_adapter_id
from pact_harness.engine import config_for


def plugin_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    candidate = paths.resolve_plugin_root(env={}, harness_root=root)
    if candidate is None or not candidate.is_dir():
        pytest.skip("vendored submodule not checked out")
    return candidate


def test_normalize_adapter_id_maps_the_legacy_alias() -> None:
    assert normalize_adapter_id("generic") == "mcp"
    assert normalize_adapter_id("mcp") == "mcp"
    assert normalize_adapter_id(" dsh ") == "dsh"
    assert normalize_adapter_id("claude-code") == "claude-code"


def test_paths_reports_the_canonical_adapter(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    from pact_harness.paths import StateRoot

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PACT_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(
        "pact_harness.cli.resolve_state_root",
        lambda **kwargs: StateRoot(path=tmp_path / "state", source="test"),
    )
    code = cli.main(["paths", "--adapter", "generic", "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["adapter"] == "mcp"

    code = cli.main(["paths", "--adapter", "generic"])
    assert code == 0
    output = capsys.readouterr().out
    assert "adapter      : mcp" in output
    assert "adapter      : generic" not in output


def test_event_meta_reports_the_canonical_adapter(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    event = {
        "v": 1,
        "id": "evt-alias-1",
        "kind": "tool.pre",
        "at": "2026-12-03T00:00:00Z",
        "adapter": "spec-host",
        "session": {"id": "sess-alias", "cwd": str(tmp_path)},
        "tool": {"canonical": "Edit", "native": "edit_file", "input": {}},
    }
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(event)))
    code = cli.main(
        [
            "event",
            "--adapter",
            "generic",
            "--plugin-root",
            str(plugin_root()),
            "--state-root",
            str(tmp_path / "state"),
        ]
    )
    assert code == 0
    envelope = json.loads(capsys.readouterr().out)
    assert envelope["meta"]["adapter"] == "mcp"


def test_config_for_normalizes_the_adapter_id(tmp_path: Path) -> None:
    config = config_for(
        adapter_id=" generic ",
        plugin_root=plugin_root(),
        state_root=tmp_path / "state",
        python=sys.executable,
    )
    assert config.adapter_id == "mcp"
