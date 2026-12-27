"""The hook registry, derived from upstream's own manifest."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from pact_harness import paths
from pact_harness.adapters.kimi_code import KimiCodeAdapter
from pact_harness.adapters.registry import available_adapters, detect_adapter, get_adapter
from pact_harness.runtime.registry import HookRegistry, RegistryError, matcher_matches


def plugin_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    candidate = paths.resolve_plugin_root(env={}, harness_root=root)
    if candidate is None or not candidate.is_dir():
        pytest.skip("vendored submodule not checked out")
    return candidate


@pytest.fixture(scope="module")
def registry() -> HookRegistry:
    return HookRegistry.from_plugin_root(plugin_root())


def test_manifest_shape_is_what_we_measured(registry: HookRegistry) -> None:
    # The manifest registers on 13 event names. PACT's own model has 12 because
    # PostToolUseFailure is folded into PostToolUse there; the manifest keeps
    # them apart, and the registry must report what the manifest actually says.
    assert len(registry) == 35
    assert len(registry.events) == 13
    assert len(registry.modules()) == 29


def test_event_filter_narrows_by_tool(registry: HookRegistry) -> None:
    edit = registry.for_event("PreToolUse", tool_name="Edit")
    bash = registry.for_event("PreToolUse", tool_name="Bash")
    assert {registration.hook for registration in edit} == {
        "acceptance_stall_launcher",
        "bootstrap_gate",
        "worktree_guard",
        "pin_staleness_gate",
        "pin_caps_gate",
        "task_claim_gate",
    }
    assert "git_commit_check" in {registration.hook for registration in bash}
    assert "git_commit_check" not in {registration.hook for registration in edit}


def test_every_registration_resolves_to_a_real_script(registry: HookRegistry) -> None:
    for registration in registry.registrations:
        assert registration.script.is_file(), registration.script


def test_async_flags_match_the_manifest(registry: HookRegistry) -> None:
    # Three modules are registered async: the two writers that must not block a
    # prompt, and the edit tracker. roster_writer is not async, which an earlier
    # count of the manifest got wrong.
    asynchronous = {
        registration.hook for registration in registry.registrations if registration.async_
    }
    assert asynchronous == {"pin_marker_writer", "session_end", "file_tracker"}


def test_timeouts_are_carried(registry: HookRegistry) -> None:
    pin_caps = [
        registration
        for registration in registry.registrations
        if registration.hook == "pin_caps_gate"
    ]
    assert pin_caps and pin_caps[0].timeout_s == 600.0


def test_matcher_absent_admits_everything() -> None:
    assert matcher_matches(None, "Edit")
    assert matcher_matches("", "Edit")


def test_matcher_is_exact_not_a_pattern() -> None:
    assert matcher_matches("Edit|Write", "Edit")
    assert matcher_matches("Edit|Write", "Write")
    assert not matcher_matches("Edit|Write", "Bash")
    assert not matcher_matches("Edit", "EditNotebook")
    assert not matcher_matches("Edit", "edit")


def _single_group_tree(tmp_path: Path, matcher: str | None) -> Path:
    target = tmp_path / "hooks" / "hooks.json"
    target.parent.mkdir(parents=True)
    group: dict[str, object] = {
        "hooks": [
            {
                "type": "command",
                "command": "${CLAUDE_PLUGIN_ROOT}/hooks/marker_writer.py",
            }
        ]
    }
    if matcher is not None:
        group["matcher"] = matcher
    target.write_text(json.dumps({"hooks": {"PreToolUse": [group]}}))
    return tmp_path


def test_anchored_matcher_selects_its_tokens(tmp_path: Path) -> None:
    registry = HookRegistry.from_plugin_root(
        _single_group_tree(tmp_path, "^(Agent|Bash|Write)$")
    )
    for name in ("Agent", "Bash", "Write"):
        assert registry.for_event("PreToolUse", tool_name=name), name
    for name in ("Edit", "AgentNotebook", "agent"):
        assert not registry.for_event("PreToolUse", tool_name=name), name


def test_pipe_list_matcher_still_selects_its_tokens(tmp_path: Path) -> None:
    registry = HookRegistry.from_plugin_root(_single_group_tree(tmp_path, "Edit|Write"))
    assert registry.for_event("PreToolUse", tool_name="Edit")
    assert registry.for_event("PreToolUse", tool_name="Write")
    assert not registry.for_event("PreToolUse", tool_name="Bash")


def test_absent_matcher_admits_everything(tmp_path: Path) -> None:
    registry = HookRegistry.from_plugin_root(_single_group_tree(tmp_path, None))
    assert registry.for_event("PreToolUse", tool_name="Anything")


def test_invalid_matcher_fails_closed_at_load(tmp_path: Path) -> None:
    with pytest.raises(RegistryError, match="group 0 matcher") as caught:
        HookRegistry.from_plugin_root(_single_group_tree(tmp_path, "^Agent"))
    assert "unanchored pattern" in str(caught.value)


def test_missing_registry_names_the_path(tmp_path: Path) -> None:
    with pytest.raises(RegistryError, match="hook registry missing"):
        HookRegistry.from_plugin_root(tmp_path)


def test_malformed_registry_is_rejected(tmp_path: Path) -> None:
    target = tmp_path / "hooks" / "hooks.json"
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps({"hooks": {"PreToolUse": [{"hooks": [{"type": "command"}]}]}}))
    with pytest.raises(RegistryError, match="no command string"):
        HookRegistry.from_plugin_root(tmp_path)

    # R112-SEC-N4: hooks.json timeout must be a finite number in (0, MAX_HOOK_TIMEOUT_S].
    from pact_harness.runtime.registry import MAX_HOOK_TIMEOUT_S

    (tmp_path / "hooks" / "ok.py").write_text("print('{}')\n", encoding="utf-8")
    for raw_bad_timeout in ("0", "-1", "-0.5", "3600.1", "999999", "NaN", "Infinity", "true", '"10"', "1" + "0" * 400):
        target.write_text(
            '{"hooks":{"PreToolUse":[{"hooks":[{"type":"command",'
            '"command":"${CLAUDE_PLUGIN_ROOT}/hooks/ok.py",'
            f'"timeout":{raw_bad_timeout}'
            "}]}]}}",
            encoding="utf-8",
        )
        with pytest.raises(RegistryError, match="timeout"):
            HookRegistry.from_plugin_root(tmp_path)
    for ok_timeout in (600, MAX_HOOK_TIMEOUT_S):
        target.write_text(
            json.dumps(
                {
                    "hooks": {
                        "PreToolUse": [
                            {
                                "hooks": [
                                    {
                                        "type": "command",
                                        "command": "${CLAUDE_PLUGIN_ROOT}/hooks/ok.py",
                                        "timeout": ok_timeout,
                                    }
                                ]
                            }
                        ]
                    }
                }
            ),
            encoding="utf-8",
        )
        loaded = HookRegistry.from_plugin_root(tmp_path)
        assert loaded.registrations[0].timeout_s == float(ok_timeout)

    # R113-ARCH-S1 + R113-SEC-L4: MAX_HOOK_TIMEOUT_S is SSOT from runtime.launch, and
    # HookRegistry.from_plugin_root rejects absolute/backslash/traversal/symlink script escapes.
    from pact_harness.runtime import launch as _launch_mod

    assert MAX_HOOK_TIMEOUT_S is _launch_mod.MAX_HOOK_TIMEOUT_S == 3600.0
    outside_script = tmp_path.parent / "r113_outside_hook.py"
    outside_script.write_text("print('{}')\n", encoding="utf-8")
    escape_sym = tmp_path / "hooks" / "escape_link.py"
    escape_sym.symlink_to(outside_script)
    for bad_cmd in (
        "${CLAUDE_PLUGIN_ROOT}//tmp/outside.py",
        "${CLAUDE_PLUGIN_ROOT}/\\outside.py",
        "${CLAUDE_PLUGIN_ROOT}/../../outside.py",
        "${CLAUDE_PLUGIN_ROOT}/.",
        "${CLAUDE_PLUGIN_ROOT}/hooks/escape_link.py",
    ):
        target.write_text(
            json.dumps(
                {
                    "hooks": {
                        "PreToolUse": [
                            {"hooks": [{"type": "command", "command": bad_cmd}]}
                        ]
                    }
                }
            ),
            encoding="utf-8",
        )
        with pytest.raises(RegistryError, match="plugin root"):
            HookRegistry.from_plugin_root(tmp_path)


def test_kimi_adapter_is_registered_and_lazy_loadable() -> None:
    assert "kimi-code" in available_adapters()
    assert isinstance(get_adapter("kimi-code"), KimiCodeAdapter)


def test_kimi_detection_requires_an_active_plugin_marker() -> None:
    assert detect_adapter({"KIMI_PLUGIN_ROOT": "/tmp/plugin"}) == "kimi-code"
    assert detect_adapter({"KIMI_CODE_HOME": "/tmp/kimi"}) == "mcp"
    assert detect_adapter({"KIMI_CODE_SESSION_ID": "stale", "KIMI_CODE_HOME": "/tmp/kimi"}) == "mcp"
    assert detect_adapter({"PACT_ADAPTER": " kimi-code ", "KIMI_CODE_HOME": "/tmp/kimi"}) == "kimi-code"


def test_kimi_marker_wins_over_the_legacy_hook_environment_marker() -> None:
    environ = {
        "KIMI_PLUGIN_ROOT": "/tmp/kimi-plugin",
        "CLAUDE_PLUGIN_ROOT": "/tmp/vendored-plugin",
    }
    assert detect_adapter(environ) == "kimi-code"


def test_resolving_kimi_does_not_eagerly_import_concrete_adapters() -> None:
    script = """
import sys
from pact_harness.adapters import registry
assert 'pact_harness.adapters.kimi_code' not in sys.modules
adapter = registry.get_adapter('kimi-code')
assert adapter.id == 'kimi-code'
assert 'pact_harness.adapters.kimi_code' in sys.modules
for name in ('dsh', 'claude_code', 'portable'):
    assert 'pact_harness.adapters.' + name not in sys.modules
print('KIMI_REGISTRY_LAZY')
"""
    env = dict(os.environ)
    source = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = os.pathsep.join(
        part for part in (source, env.get("PYTHONPATH", "")) if part
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert "KIMI_REGISTRY_LAZY" in result.stdout
