"""W-ABI-3: platform-specificity reintroductions must FAIL.

Each control restores a DSH or Kimi dependency and requires the failure and its
reason, so a control cannot pass by accident.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from pact_harness import paths
from pact_harness.adapters.kimi_code import KimiCodeAdapter
from pact_harness.engine import EngineConfig, evaluate
from pact_harness.contract import EventV1
from pact_harness.errors import ContractError
from spec_only_host import SpecOnlyAdapter

from abi_fixtures import KIND_FRAMES


def plugin_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    candidate = paths.resolve_plugin_root(env={}, harness_root=root)
    if candidate is None or not candidate.is_dir():
        pytest.skip("vendored submodule not checked out")
    return candidate


def run_matrix(adapter, root: Path) -> None:
    """The real matrix assertion, shared by the baseline and the controls."""
    for kind, native in sorted(KIND_FRAMES.items()):
        event = adapter.normalize(native)
        config = EngineConfig(
            adapter_id="spec-host",
            plugin_root=plugin_root(),
            state_root=root / kind,
            python=sys.executable,
        )
        envelope = evaluate(event, config, adapter=adapter)
        assert envelope.meta.hook, f"no vendored hook ran for {kind}"


#: The environment markers the ABI suite must never inherit from a DSH session.
DSH_MARKERS = ("DSH_PROFILE", "DSH_SESSION_ID")


def clear_dsh_markers(monkeypatch) -> None:
    """Make the matrix hermetic: no DSH environment variable is in play."""
    for marker in DSH_MARKERS:
        monkeypatch.delenv(marker, raising=False)


def test_the_real_matrix_is_green(monkeypatch, tmp_path: Path) -> None:
    clear_dsh_markers(monkeypatch)
    run_matrix(SpecOnlyAdapter(), tmp_path)


def test_control_a_an_adapter_requiring_dsh_session_id_fails(
    monkeypatch, tmp_path: Path
) -> None:
    clear_dsh_markers(monkeypatch)

    class DshSessionRequiringAdapter(SpecOnlyAdapter):
        def hook_env(self, event, context):
            if not os.environ.get("DSH_SESSION_ID"):
                raise RuntimeError("DSH_SESSION_ID is required by this adapter")
            return super().hook_env(event, context)

    with pytest.raises(RuntimeError, match="DSH_SESSION_ID"):
        run_matrix(DshSessionRequiringAdapter(), tmp_path)


def test_control_b_a_real_engine_reading_dsh_profile_fails(
    monkeypatch, tmp_path: Path
) -> None:
    # The control puts the DSH dependency inside the REAL seam the matrix
    # exercises: engine.evaluate calls its module-global run_event, so this is
    # the engine's own path, not a local re-implementation of it.
    import pact_harness.engine as engine_module

    clear_dsh_markers(monkeypatch)
    real_run_event = engine_module.run_event
    reached = {"dispatches": 0}

    def dsh_reading_run_event(registry, event, **kwargs):
        profile = os.environ["DSH_PROFILE"]  # the reintroduced DSH dependency
        assert profile
        reached["dispatches"] += 1
        return real_run_event(registry, event, **kwargs)

    monkeypatch.setattr(engine_module, "run_event", dsh_reading_run_event)
    with pytest.raises(KeyError, match="DSH_PROFILE"):
        run_matrix(SpecOnlyAdapter(), tmp_path)
    assert reached["dispatches"] == 0


def test_control_c_a_dsh_only_event_key_is_rejected() -> None:
    payload = {
        "v": 1,
        "id": "evt-1",
        "kind": "tool.pre",
        "at": "2026-12-03T00:00:00Z",
        "adapter": "spec-host",
        "session": {"id": "sess-1", "cwd": "/tmp/project"},
        "dsh_session_id": "sess-dsh",
    }
    with pytest.raises(ContractError, match="dsh_session_id"):
        EventV1.from_dict(payload)


def test_control_d_a_kimi_only_event_key_is_rejected() -> None:
    payload = {
        "v": 1,
        "id": "evt-1",
        "kind": "session.start",
        "at": "2026-12-03T00:00:00Z",
        "adapter": "kimi-code",
        "session": {"id": "sess-1", "cwd": "/tmp/project"},
        "kimi_code_home": "/tmp/kimi",
    }
    with pytest.raises(ContractError, match="kimi_code_home"):
        EventV1.from_dict(payload)


def test_control_e_config_home_does_not_make_a_native_frame_host_normalized(
    monkeypatch,
) -> None:
    monkeypatch.setenv("KIMI_CODE_HOME", "/tmp/kimi")
    with pytest.raises(ContractError):
        KimiCodeAdapter().normalize(
            {
                "hook_event_name": "SessionStart",
                "session_id": "sess-1",
                "cwd": "/tmp/project",
            }
        )
