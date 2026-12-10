"""Applicability rows: derived from the registry and the capability set, nothing more."""

from __future__ import annotations

import json

import pytest

from pact_harness import paths
from pact_harness.adapters.registry import get_adapter
from pact_harness.capabilities import Applies, applicability_for


def pin_plugin_root():
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    candidate = paths.resolve_plugin_root(env={}, harness_root=root)
    if candidate is None or not candidate.is_dir():
        pytest.skip("vendored submodule not checked out")
    return candidate


def test_every_module_gets_exactly_one_row() -> None:
    rows = applicability_for(pin_plugin_root(), get_adapter("claude-code").capabilities)
    assert len(rows) == 29
    assert len({row.hook for row in rows}) == 29
    assert all(row.events for row in rows)
    assert all(row.module.endswith(".py") for row in rows)


def test_a_native_adapter_runs_every_module() -> None:
    rows = applicability_for(pin_plugin_root(), get_adapter("claude-code").capabilities)
    assert {row.applies for row in rows} == {Applies.RUN}


def test_an_advisory_adapter_disables_every_module_with_the_reason() -> None:
    rows = applicability_for(pin_plugin_root(), get_adapter("mcp").capabilities)
    assert {row.applies for row in rows} == {Applies.DISABLE}
    assert all("event not surfaced" in row.reason for row in rows)
    assert all(row.required for row in rows)


def test_precompact_is_disabled_without_a_compact_pre_event() -> None:
    # G-03 correction: the DSH adapter no longer claims event.compact.pre, so
    # the one module that runs only on PreCompact flips to disable -- and it is
    # the only row that does.
    rows = applicability_for(pin_plugin_root(), get_adapter("dsh").capabilities)
    assert len(rows) == 29
    disabled = [row for row in rows if row.applies is Applies.DISABLE]
    assert len(disabled) == 1
    assert disabled[0].hook == "precompact_state_reminder"
    assert "event.compact.pre" in disabled[0].reason


def test_the_doctor_prints_the_table(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh"))
    from pact_harness import cli

    code = cli.main(["doctor", "--adapter", "dsh", "--json"])
    assert code in (0, 1)
    payload = json.loads(capsys.readouterr().out)
    assert len(payload["applicability"]) == 29
    counts: dict[str, int] = {}
    for row in payload["applicability"]:
        counts[row["applies"]] = counts.get(row["applies"], 0) + 1
    assert counts == {"run": 28, "disable": 1}
