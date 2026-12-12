"""W-ABI-1: the spec-only host drives the real engine and vendored hooks.

The host speaks its own native vocabulary (tool.before / edit_file), the real
engine runs the real vendored hooks, and the outcome matches the DSH adapter for
the same neutral event -- so the platform label does not change the decision.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from pact_harness import paths
from pact_harness.adapters.base import LegacyFrame
from pact_harness.adapters.dsh import DshAdapter
from pact_harness.adapters.kimi_code import KimiCodeAdapter
from pact_harness.engine import EngineConfig, evaluate
from pact_harness.runtime.env import HookEnv
from spec_only_host import SpecOnlyAdapter

from abi_fixtures import KIMI_EVENTS, KIND_FRAMES, build_frame


def plugin_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    candidate = paths.resolve_plugin_root(env={}, harness_root=root)
    if candidate is None or not candidate.is_dir():
        pytest.skip("vendored submodule not checked out")
    return candidate


@pytest.mark.parametrize("kind", sorted(KIND_FRAMES))
def test_spec_only_host_drives_the_real_engine(kind: str, tmp_path: Path) -> None:
    adapter = SpecOnlyAdapter()
    event = adapter.normalize(KIND_FRAMES[kind])
    assert event.kind == kind
    config = EngineConfig(
        adapter_id="spec-host",
        plugin_root=plugin_root(),
        state_root=tmp_path / "state",
        python=sys.executable,
    )
    envelope = evaluate(event, config, adapter=adapter)
    assert envelope.meta.event == kind
    assert envelope.meta.adapter == "spec-host"
    assert envelope.meta.hook, f"no vendored hook ran for {kind}"
    assert envelope.directives


@pytest.mark.parametrize("kind", sorted(KIND_FRAMES))
def test_spec_only_host_matches_the_dsh_adapter_outcome(
    kind: str, tmp_path: Path
) -> None:
    plugin = plugin_root()
    spec = SpecOnlyAdapter()
    event = spec.normalize(KIND_FRAMES[kind])
    spec_envelope = evaluate(
        event,
        EngineConfig(
            adapter_id="spec-host",
            plugin_root=plugin,
            state_root=tmp_path / "spec-state",
            python=sys.executable,
        ),
        adapter=spec,
    )
    dsh_envelope = evaluate(
        event,
        EngineConfig(
            adapter_id="dsh",
            plugin_root=plugin,
            state_root=tmp_path / "dsh-state",
            python=sys.executable,
        ),
        adapter=DshAdapter(),
    )
    assert [directive.to_dict() for directive in spec_envelope.directives] == [
        directive.to_dict() for directive in dsh_envelope.directives
    ]
    assert spec_envelope.meta.hook == dsh_envelope.meta.hook


@pytest.mark.parametrize("kind,event", KIMI_EVENTS, ids=[kind for kind, _ in KIMI_EVENTS])
def test_kimi_host_normalized_events_drive_the_real_engine(kind: str, event, tmp_path: Path) -> None:
    adapter = KimiCodeAdapter()
    normalized = adapter.normalize(event.to_dict())
    envelope = evaluate(
        normalized,
        EngineConfig(
            adapter_id="kimi-code",
            plugin_root=plugin_root(),
            state_root=tmp_path / kind,
            python=sys.executable,
        ),
        adapter=adapter,
    )
    assert envelope.meta.event == kind
    assert envelope.meta.adapter == "kimi-code"
    assert envelope.meta.hook, f"no vendored hook ran for {kind}"
    assert envelope.directives


def test_spec_host_translates_its_own_vocabulary() -> None:
    adapter = SpecOnlyAdapter()
    edit = adapter.normalize(
        build_frame(
            "tool.before",
            tool={"name": "edit_file", "arguments": {"file_path": "/tmp/a.py"}},
        )
    )
    assert edit.tool is not None
    assert edit.tool.native == "edit_file"
    assert edit.tool.canonical == "Edit"

    shell = adapter.normalize(
        build_frame("tool.before", tool={"name": "shell", "arguments": {"command": "ls"}})
    )
    assert shell.tool is not None and shell.tool.canonical == "Bash"

    spawn = adapter.normalize(
        build_frame("delegate.request", delegation={"subagent_type": "pact-coder"})
    )
    assert spawn.kind == "agent.spawn.pre"
    assert spawn.payload["subagent_type"] == "pact-coder"

    with pytest.raises(ValueError, match="unknown host event"):
        adapter.normalize({"event": "tool.teleport", "session_id": "s"})


def test_engine_honors_the_adapters_hook_env(monkeypatch, tmp_path: Path) -> None:
    # W-ABI-6 / R1: the engine must use adapter.hook_env and adapter.legacy_stdin,
    # not rebuild either itself.
    import pact_harness.engine as engine_module

    sentinel_env = HookEnv(values={"ABI_HOOK_ENV": "honored"})
    sentinel_frame = LegacyFrame(data=b'{"abi":true}', source="probe")

    class ProbeAdapter(SpecOnlyAdapter):
        def hook_env(self, event, context):
            return sentinel_env

        def legacy_stdin(self, event):
            return sentinel_frame

    captured: dict[str, object] = {}

    def fake_run_event(registry, event, **kwargs):
        captured.update(kwargs)
        return ()

    monkeypatch.setattr(engine_module, "registry_for", lambda root: object())
    monkeypatch.setattr(engine_module, "run_event", fake_run_event)

    adapter = ProbeAdapter()
    event = adapter.normalize(
        build_frame("tool.before", tool={"name": "read_file", "arguments": {"file_path": "/tmp/a"}})
    )
    config = EngineConfig(
        adapter_id="spec-host",
        plugin_root=tmp_path / "plugin",
        state_root=tmp_path / "state",
        python=sys.executable,
    )
    evaluate(event, config, adapter=adapter)
    assert captured["stdin"] == b'{"abi":true}'
    assert dict(captured["env"]) == {"ABI_HOOK_ENV": "honored"}
