"""Kimi doctor checks use temporary managed roots and controlled host probes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pact_harness.install import kimi_code
from test_install_kimi_code import install, make_source, read_json, roots


def doctor(tmp_path: Path, *, probe_host: bool = False):
    kimi, state = roots(tmp_path)
    return kimi_code.doctor_kimi_code(kimi_home=kimi, state_root=state, probe_host=probe_host)


def test_healthy_shadow_install_has_zero_errors_and_explicit_limits(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    install(tmp_path, source, mode="shadow")
    payload = doctor(tmp_path)
    assert payload["errors"] == []
    assert payload["installed"] is True
    assert payload["activation"]["enabled"] is True
    assert payload["mode"] == "shadow"
    assert payload["coverage"] == {"events": ["PreToolUse", "Stop"], "registrations": 2}
    assert payload["gates"] == {"mode": "shadow", "pre_tool_veto": True, "turn_block": True}
    assert payload["python"]["meets_floor"] is True
    assert payload["config"]["valid"] is True
    assert any("fails open" in item for item in payload["host_limitations"])
    assert any("serialize" in item for item in payload["host_limitations"])
    assert any("TeammateIdle" in item for item in payload["host_limitations"])


def test_healthy_enforce_install_has_zero_errors(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    install(tmp_path, source, mode="enforce")
    payload = doctor(tmp_path)
    assert payload["errors"] == []
    assert payload["mode"] == "enforce"
    assert payload["gates"]["pre_tool_veto"] is True


def test_successful_runtime_probes_report_warm_and_mcp_health(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import plistlib

    real_desktop_payload = kimi_code._desktop_payload
    source = make_source(tmp_path)
    install(tmp_path, source)
    monkeypatch.setattr(kimi_code, "_mcp_probe", lambda *args: {"ok": True, "initialized": True, "tools": ["task_create", "task_update"]})
    monkeypatch.setattr(kimi_code, "_warm_probe", lambda *args: {"ok": True, "receipt": {"status": "ok", "worker": {"status": "ok"}}})
    monkeypatch.setattr(kimi_code, "_probe_cli", lambda *args: {"version": "2.10.0", "config_ok": True})
    monkeypatch.setattr(kimi_code, "_desktop_payload", lambda: {"version": "1.7.0", "supported": True})
    payload = doctor(tmp_path, probe_host=True)
    assert payload["errors"] == []
    assert payload["tool_claims"]["tools"] == ["task_create", "task_update"]
    assert payload["warm"]["ok"] is True
    assert payload["host"]["cli"]["config_ok"] is True
    assert payload["host"]["desktop"]["supported"] is True

    assert dict(kimi_code.SUPPORTED_DESKTOP_CORES) == {"1.7.0": "2.10.0", "1.8.0": "2.11.0"}
    monkeypatch.setattr(kimi_code, "_desktop_payload", real_desktop_payload)
    for version, core in (("1.7.0", "2.10.0"), ("1.8.0", "2.11.0")):
        bundle = tmp_path / f"bundle-{version}"
        bundle.mkdir()
        info = bundle / "Info.plist"
        asar = bundle / "app.asar"
        info.write_bytes(plistlib.dumps({"CFBundleShortVersionString": version}))
        asar.write_bytes(f"const x={{serverVersion:`{core}`,name:`k`}};".encode("ascii"))
        monkeypatch.setattr(kimi_code, "DESKTOP_INFO_PLIST", info)
        monkeypatch.setattr(kimi_code, "DESKTOP_ASAR", asar)
        verified = doctor(tmp_path, probe_host=True)
        assert verified["errors"] == []
        assert verified["host"]["desktop"] == {
            "version": version,
            "core_version": core,
            "supported_core": core,
            "supported": True,
        }


def test_failed_runtime_probes_are_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import plistlib
    from types import SimpleNamespace

    real_desktop_payload = kimi_code._desktop_payload
    real_probe_cli = kimi_code._probe_cli
    source = make_source(tmp_path)
    install(tmp_path, source)
    monkeypatch.setattr(kimi_code, "_mcp_probe", lambda *args: {"ok": False, "error": "MCP unavailable"})
    monkeypatch.setattr(kimi_code, "_warm_probe", lambda *args: {"ok": False, "error": "warm unavailable"})
    monkeypatch.setattr(kimi_code, "_probe_cli", lambda *args: {"error": "wrong CLI"})
    monkeypatch.setattr(kimi_code, "_desktop_payload", lambda: {"error": "wrong Desktop"})
    payload = doctor(tmp_path, probe_host=True)
    for message in ("MCP unavailable", "warm unavailable", "wrong CLI", "wrong Desktop"):
        assert any(message in error for error in payload["errors"])

    bundle = tmp_path / "desktop-cases"
    bundle.mkdir()
    info = bundle / "Info.plist"
    asar = bundle / "app.asar"

    info.write_bytes(plistlib.dumps({"CFBundleShortVersionString": "1.9.0"}))
    asar.write_bytes(b"serverVersion:`2.12.0`")
    unknown = real_desktop_payload(info, asar)
    assert unknown["supported"] is False and unknown["version"] == "1.9.0"
    assert "unsupported Desktop '1.9.0'" in unknown["error"]
    assert "1.7.0" in unknown["error"] and "1.8.0" in unknown["error"]

    info.write_bytes(plistlib.dumps({"CFBundleShortVersionString": "1.8.0"}))
    asar.write_bytes(b"serverVersion:`2.10.0`")
    mismatched = real_desktop_payload(info, asar)
    assert mismatched["supported"] is False and mismatched["core_version"] == "2.10.0"
    assert "unsupported Desktop core '2.10.0'" in mismatched["error"]

    asar.write_bytes(b"serverVersion:`2.11.0` and serverVersion:\"2.12.0\"")
    ambiguous = real_desktop_payload(info, asar)
    assert ambiguous["supported"] is False and "cannot verify" in ambiguous["error"]

    asar.unlink()
    missing_asar = real_desktop_payload(info, asar)
    assert missing_asar["supported"] is False and "archive" in missing_asar["error"]

    missing_plist = real_desktop_payload(bundle / "absent.plist", asar)
    assert missing_plist["supported"] is None and "error" not in missing_plist
    assert "note" in missing_plist

    info.write_bytes(b"broken plist")
    assert "Info.plist" in real_desktop_payload(info, asar)["error"]

    info.write_bytes(plistlib.dumps({"CFBundleShortVersionString": "1.9.0"}))
    asar.write_bytes(b"serverVersion:`2.12.0`")
    monkeypatch.setattr(kimi_code, "_desktop_payload", real_desktop_payload)
    monkeypatch.setattr(kimi_code, "DESKTOP_INFO_PLIST", info)
    monkeypatch.setattr(kimi_code, "DESKTOP_ASAR", asar)
    monkeypatch.setattr(kimi_code, "_mcp_probe", lambda *args: {"ok": True, "initialized": True, "tools": ["pact_status"]})
    monkeypatch.setattr(kimi_code, "_warm_probe", lambda *args: {"ok": True, "receipt": {}})
    monkeypatch.setattr(kimi_code, "_probe_cli", lambda *args: {"version": "2.10.0", "config_ok": True})
    rejected = doctor(tmp_path, probe_host=True)
    assert rejected["host"]["desktop"]["supported"] is False
    assert any("unsupported Desktop '1.9.0'" in error for error in rejected["errors"])

    def cli_run(argv, **kwargs):
        if argv[1] == "--version":
            return SimpleNamespace(returncode=0, stdout="2.11.0\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="config ok\n", stderr="")

    monkeypatch.setattr(kimi_code.subprocess, "run", cli_run)
    monkeypatch.setattr(kimi_code, "_probe_cli", real_probe_cli)
    bad_cli = kimi_code._probe_cli(tmp_path / "kimi", tmp_path / "state", {"KIMI_CLI": "/fake/kimi"})
    assert bad_cli["version"] == "2.11.0"
    assert bad_cli["error"] == "unsupported Kimi CLI '2.11.0'; expected 2.10.0"


def test_missing_install_is_an_error(tmp_path: Path) -> None:
    roots(tmp_path)[0].mkdir(parents=True)
    roots(tmp_path)[1].mkdir(parents=True)
    payload = doctor(tmp_path)
    assert payload["installed"] is False
    assert any("not installed" in error for error in payload["errors"])


def test_missing_or_disabled_activation_is_an_error(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    result = install(tmp_path, source)
    activation_path = result.kimi_home / "plugins" / "installed.json"
    activation = read_json(activation_path)
    own = next(entry for entry in activation["plugins"] if entry["id"] == "pact-harness")
    own["enabled"] = False
    activation_path.write_text(json.dumps(activation), encoding="utf-8")
    payload = doctor(tmp_path)
    assert payload["activation"]["enabled"] is False
    assert any("disabled" in error for error in payload["errors"])


def test_missing_explicit_mcp_activation_is_an_error(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    result = install(tmp_path, source)
    (result.kimi_home / "mcp.json").unlink()
    payload = doctor(tmp_path)
    assert payload["activation"]["mcp_config"]["present"] is False
    assert any("explicit mcp.json" in error for error in payload["errors"])


def test_changed_owned_asset_and_user_modified_asset_are_distinguished(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    result = install(tmp_path, source)
    target = result.plugin_root / "agents" / "pact-orchestrator.md"
    target.write_text("tampered", encoding="utf-8")
    payload = doctor(tmp_path)
    assert any("changed outside" in error for error in payload["errors"])

    install(tmp_path, source)
    payload = doctor(tmp_path)
    assert payload["errors"] == []
    assert any("user-modified" in warning for warning in payload["warnings"])


def test_symlinked_plugin_root_is_an_error_not_a_followed_read(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    result = install(tmp_path, source)
    outside = tmp_path / "outside"
    result.plugin_root.rename(outside)
    result.plugin_root.symlink_to(outside, target_is_directory=True)
    payload = doctor(tmp_path)
    assert any("symlink" in error for error in payload["errors"])
    assert (outside / "kimi.plugin.json").is_file()


def test_malformed_user_config_and_invalid_hook_are_errors(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    result = install(tmp_path, source)
    (result.kimi_home / "config.toml").write_text("[broken", encoding="utf-8")
    (result.plugin_root / "hooks" / "pact_kimi_hook.py").write_text("not valid python !", encoding="utf-8")
    payload = doctor(tmp_path)
    assert any("config.toml" in error for error in payload["errors"])
    assert any("entrypoint" in error for error in payload["errors"])


def test_split_or_drifted_mcp_environment_is_an_error(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    result = install(tmp_path, source)
    mcp_path = result.kimi_home / "mcp.json"
    mcp_config = read_json(mcp_path)
    mcp_config["mcpServers"]["pact"]["env"]["PACT_HOME"] = str(result.kimi_home)
    mcp_path.write_text(json.dumps(mcp_config), encoding="utf-8")
    payload = doctor(tmp_path)
    assert any("MCP environment" in error for error in payload["errors"])


def test_malformed_ownership_entry_is_a_clean_error(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    result = install(tmp_path, source)
    ownership = read_json(result.manifest_path)
    ownership["files"]["../escape"] = "not-an-entry"
    result.manifest_path.write_text(json.dumps(ownership), encoding="utf-8")
    payload = doctor(tmp_path)
    assert payload["errors"]
    assert any("ownership" in error for error in payload["errors"])


def test_bare_or_drifted_hook_and_mcp_python_commands_are_errors(tmp_path: Path) -> None:
    import hashlib

    source = make_source(tmp_path)
    result = install(tmp_path, source)
    manifest_path = result.plugin_root / "kimi.plugin.json"
    manifest = read_json(manifest_path)
    absolute_python = manifest["mcpServers"]["pact"]["command"]
    manifest["mcpServers"]["pact"]["command"] = "python3"
    for hook in manifest["hooks"]:
        hook["command"] = hook["command"].replace(absolute_python, "python3")
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    mcp_path = result.kimi_home / "mcp.json"
    mcp_config = read_json(mcp_path)
    mcp_config["mcpServers"]["pact"]["command"] = "python3"
    mcp_path.write_text(json.dumps(mcp_config), encoding="utf-8")
    ownership = read_json(result.manifest_path)
    ownership["files"]["kimi.plugin.json"]["sha256"] = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    ownership["python"] = "python3"
    result.manifest_path.write_text(json.dumps(ownership), encoding="utf-8")

    payload = doctor(tmp_path)

    assert any("absolute" in error for error in payload["errors"])
    assert any("hook" in error and "Python" in error for error in payload["errors"])
    assert any("MCP" in error and "Python" in error for error in payload["errors"])


def test_missing_pinned_python_cannot_fall_back_to_ambient_python(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    result = install(tmp_path, source)
    ownership = read_json(result.manifest_path)
    ownership["python"] = str(tmp_path / "missing-python")
    result.manifest_path.write_text(json.dumps(ownership), encoding="utf-8")
    payload = doctor(tmp_path)
    assert payload["python"]["meets_floor"] is False
    assert any("configured Python" in error for error in payload["errors"])


def test_cli_probe_allows_slow_success_within_a_firm_overall_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import time
    from types import SimpleNamespace

    calls = []

    def slow_run(argv, **kwargs):
        time.sleep(0.02)
        calls.append((argv, kwargs["timeout"]))
        if argv[1] == "--version":
            return SimpleNamespace(returncode=0, stdout="2.10.0\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="config ok\n", stderr="")

    monkeypatch.setattr(kimi_code.subprocess, "run", slow_run)
    result = kimi_code._probe_cli(
        tmp_path / "kimi",
        tmp_path / "state",
        {"KIMI_CLI": "/fake/kimi"},
    )
    assert result["version"] == "2.10.0"
    assert result["config_ok"] is True
    assert "error" not in result
    assert calls == [
        (["/fake/kimi", "--version"], 45.0),
        (["/fake/kimi", "doctor", "config"], 45.0),
    ]
    assert sum(timeout for _, timeout in calls) <= kimi_code.KIMI_HOST_PROBE_DEADLINE_S
    assert kimi_code.KIMI_HOST_PROBE_DEADLINE_S == 90.0


def test_cli_probe_reports_persistent_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess
    from types import SimpleNamespace

    calls = []

    def timeout_run(argv, **kwargs):
        calls.append(argv)
        if argv[1] == "--version":
            return SimpleNamespace(returncode=0, stdout="2.10.0\n", stderr="")
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])

    monkeypatch.setattr(kimi_code.subprocess, "run", timeout_run)
    result = kimi_code._probe_cli(
        tmp_path / "kimi",
        tmp_path / "state",
        {"KIMI_CLI": "/fake/kimi"},
    )
    assert result["config_ok"] is False
    assert "timed out after 45.0 seconds" in result["error"]
    assert calls == [["/fake/kimi", "--version"], ["/fake/kimi", "doctor", "config"]]


def test_warm_health_requires_a_valid_ok_receipt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Completed:
        returncode = 0
        stdout = json.dumps({"status": "error", "transport": "warm", "error": "bad worker"})
        stderr = ""

    monkeypatch.setattr(kimi_code.subprocess, "run", lambda *args, **kwargs: Completed())
    ownership = {
        "python": "python3",
        "kimiHome": str(tmp_path / "kimi"),
        "stateRoot": str(tmp_path / "state"),
        "pactPluginRoot": str(tmp_path / "vendor"),
        "pythonpath": str(tmp_path / "src"),
        "mode": "shadow",
    }
    result = kimi_code._warm_probe(ownership, tmp_path / "plugin", {})
    assert result["ok"] is False
    assert "bad worker" in result["error"]
