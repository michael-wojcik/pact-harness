"""The warm worker's identity: the tree digest, its record, and the doctor check.

The ALERT this closes: a worker spawned before a plugin-tree swap kept serving
the old imported shared modules and the old cached registry. These tests bind
the identity primitives and the doctor finding; the node witnesses exercise the
refuse-and-respawn path through the real worker.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from pact_harness import paths
from pact_harness.runtime import worker_identity


def tree(tmp_path: Path, marker: str = "A") -> Path:
    root = tmp_path / "tree"
    hooks = root / "hooks" / "shared"
    hooks.mkdir(parents=True)
    (root / "hooks" / "hooks.json").write_text('{"hooks": {}}', encoding="utf-8")
    (hooks / "__init__.py").write_text("", encoding="utf-8")
    (hooks / "version.py").write_text(f'MARKER = "{marker}"\n', encoding="utf-8")
    return root


def test_the_digest_is_stable_and_changes_with_the_tree(tmp_path: Path) -> None:
    root = tree(tmp_path)
    first = worker_identity.tree_digest(root)
    assert worker_identity.tree_digest(root) == first
    (root / "hooks" / "shared" / "version.py").write_text('MARKER = "B"\n', encoding="utf-8")
    second = worker_identity.tree_digest(root)
    assert second != first
    # The stat-first path must notice the change through the stamp, not a cache.
    assert worker_identity.tree_stamp(root) != ()


def test_the_digest_covers_hooks_json(tmp_path: Path) -> None:
    root = tree(tmp_path)
    before = worker_identity.tree_digest(root)
    (root / "hooks" / "hooks.json").write_text('{"hooks": {"PreToolUse": []}}', encoding="utf-8")
    assert worker_identity.tree_digest(root) != before


def test_the_pin_identity_resolves_from_the_checkout(tmp_path: Path) -> None:
    root = tree(tmp_path)
    assert worker_identity.pin_identity(root) == {}
    (tmp_path / "harness").mkdir()
    (tmp_path / "harness" / "pact-pin.json").write_text(
        json.dumps({"pactVersion": "9.9.9", "commit": "a" * 40, "tag": "v9.9.9"}),
        encoding="utf-8",
    )
    pin = worker_identity.pin_identity(root)
    assert pin["pactVersion"] == "9.9.9"
    assert worker_identity.pin_label(pin).startswith("PACT 9.9.9")


def test_the_record_round_trips_and_is_removed(tmp_path: Path) -> None:
    root = tree(tmp_path)
    socket = tmp_path / "state" / "pact-harness" / "dsh-1-1.sock"
    path = worker_identity.write_identity_record(socket, root)
    assert path.is_file()
    record = json.loads(path.read_text(encoding="utf-8"))
    assert record["pid"] == os.getpid()
    assert record["digest"] == worker_identity.tree_digest(root)
    assert worker_identity.worker_records(tmp_path / "state")
    worker_identity.remove_identity_record(socket)
    assert not path.exists()
    assert worker_identity.worker_records(tmp_path / "state") == []


def test_a_live_worker_with_a_different_digest_is_stale(tmp_path: Path) -> None:
    root = tree(tmp_path)
    state = tmp_path / "state"
    socket = state / "pact-harness" / "dsh-1-1.sock"
    worker_identity.write_identity_record(socket, root)
    assert worker_identity.stale_worker_findings(state, root) == []
    (root / "hooks" / "shared" / "version.py").write_text('MARKER = "B"\n', encoding="utf-8")
    findings = worker_identity.stale_worker_findings(state, root)
    assert len(findings) == 1
    assert findings[0].startswith("stale_worker: pid ")


def test_a_dead_worker_record_is_ignored(tmp_path: Path) -> None:
    import subprocess

    root = tree(tmp_path)
    state = tmp_path / "state"
    socket = state / "pact-harness" / "dsh-1-1.sock"
    worker_identity.write_identity_record(socket, root)
    path = worker_identity.identity_record_path(socket)
    record = json.loads(path.read_text(encoding="utf-8"))
    record["pid"] = 999_999_999
    path.write_text(json.dumps(record), encoding="utf-8")
    (root / "hooks" / "shared" / "version.py").write_text('MARKER = "B"\n', encoding="utf-8")
    assert worker_identity.stale_worker_findings(state, root) == []


def test_the_doctor_reports_a_stale_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from pact_harness import cli
    from pact_harness.paths import StateRoot

    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    plugin = paths.resolve_plugin_root(env={}, harness_root=root)
    if plugin is None or not plugin.is_dir():
        pytest.skip("vendored submodule not checked out")

    state = tmp_path / "state"
    monkeypatch.setattr(
        "pact_harness.cli.resolve_state_root",
        lambda **kwargs: StateRoot(path=state, source="test"),
    )
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setattr(
        "pact_harness.install.dsh.resolve_dsh_home", lambda *args, **kwargs: tmp_path / "dsh"
    )
    socket = state / "pact-harness" / "dsh-1-1.sock"
    worker_identity.write_identity_record(socket, plugin)
    path = worker_identity.identity_record_path(socket)
    record = json.loads(path.read_text(encoding="utf-8"))
    record["digest"] = "0" * 64
    path.write_text(json.dumps(record), encoding="utf-8")

    code = cli.main(["doctor", "--adapter", "dsh", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["worker_identity"] is not None
    assert payload["worker_identity"]["findings"]
    assert payload["worker_identity"]["limit"].strip()
    assert any(item.startswith("stale_worker:") for item in payload["warnings"])
    assert code in (0, 1)
