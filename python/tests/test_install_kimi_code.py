"""Hermetic reversible-install tests for the Kimi managed plugin."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from pact_harness.install import kimi_code


def make_source(root: Path) -> Path:
    source = root / "source"
    (source / "hooks").mkdir(parents=True)
    (source / "agents").mkdir()
    (source / "skills" / "pact-test").mkdir(parents=True)
    (source / "pact_kimi").mkdir()
    manifest = {
        "name": "pact-harness",
        "version": "1.0.0",
        "skills": "./skills/",
        "agents": "./agents/",
        "hooks": [
            {
                "event": "PreToolUse",
                "matcher": "Bash",
                "command": "python3 -P -S ./hooks/pact_kimi_hook.py",
                "timeout": 5,
            },
            {
                "event": "Stop",
                "command": "python3 -P -S ./hooks/pact_kimi_hook.py",
                "timeout": 5,
            },
        ],
        "mcpServers": {
            "pact": {
                "command": "python3",
                "args": ["-P", "-S", "-m", "pact_harness", "mcp", "serve", "--adapter", "kimi-code"],
            }
        },
    }
    (source / "kimi.plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    (source / "hooks" / "pact_kimi_hook.py").write_text(
        "import json, sys\n"
        "if '--health' in sys.argv:\n"
        "    print(json.dumps({'status': 'ok', 'transport': 'warm', 'worker': {'type': 'ping', 'status': 'ok', 'digest': 'test', 'pin': {}}}))\n",
        encoding="utf-8",
    )
    (source / "agents" / "pact-orchestrator.md").write_text("original agent\n", encoding="utf-8")
    (source / "skills" / "pact-test" / "SKILL.md").write_text("original skill\n", encoding="utf-8")
    (source / "pact_kimi" / "__init__.py").write_text("", encoding="utf-8")
    (source / "tests").mkdir()
    (source / "tests" / "not_installed.txt").write_text("test only", encoding="utf-8")
    return source


def roots(tmp_path: Path) -> tuple[Path, Path]:
    return tmp_path / "kimi", tmp_path / "state"


def environment(tmp_path: Path) -> dict[str, str]:
    pact_plugin = tmp_path / "vendor"
    (pact_plugin / "hooks").mkdir(parents=True, exist_ok=True)
    (pact_plugin / "hooks" / "hooks.json").write_text('{"hooks": {}}\n', encoding="utf-8")
    return {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(tmp_path / "home"),
        "PACT_PYTHON": sys.executable,
        "PACT_PLUGIN_ROOT": str(pact_plugin),
        "KIMI_CODE_SESSION_ID": "stale-session",
        "KIMI_CODE_WORKSPACE_ID": "stale-workspace",
        "SECRET_TOKEN": "do-not-inherit",
    }


def install(tmp_path: Path, source: Path, mode: str = "shadow"):
    kimi, state = roots(tmp_path)
    return kimi_code.install_kimi_code(
        source=source,
        kimi_home=kimi,
        state_root=state,
        mode=mode,
        env=environment(tmp_path),
    )


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def tree_bytes(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }


def fail_backup_root_rmdir(monkeypatch: pytest.MonkeyPatch) -> None:
    import errno

    real_rmdir = kimi_code.os.rmdir

    def fail(name, *, dir_fd=None):
        if name.startswith(".pact-harness.backup-"):
            raise OSError(errno.ENOTEMPTY, "simulated backup root cleanup failure")
        return real_rmdir(name, dir_fd=dir_fd)

    monkeypatch.setattr(kimi_code.os, "rmdir", fail)


def customized_tree(result) -> dict[str, bytes]:
    (result.plugin_root / "agents" / "pact-orchestrator.md").write_text(
        "user customized agent\n", encoding="utf-8"
    )
    user_skill = result.plugin_root / "skills" / "user-skill" / "SKILL.md"
    user_skill.parent.mkdir(parents=True, exist_ok=True)
    user_skill.write_text("user skill\n", encoding="utf-8")
    user_test = result.plugin_root / "tests" / "user.txt"
    user_test.parent.mkdir(parents=True, exist_ok=True)
    user_test.write_text("user test\n", encoding="utf-8")
    return tree_bytes(result.plugin_root)


def test_install_is_managed_atomic_and_preserves_user_configuration(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    kimi, state = roots(tmp_path)
    kimi.mkdir(parents=True)
    config = kimi / "config.toml"
    config.write_text("default_permission_mode = 'manual'\n", encoding="utf-8")
    mcp = kimi / "mcp.json"
    mcp.write_text('{"mcpServers":{"user":{"command":"user-server"}}}\n', encoding="utf-8")
    plugins = kimi / "plugins"
    plugins.mkdir()
    (plugins / "installed.json").write_text(
        json.dumps({"version": 1, "plugins": [{"id": "other", "root": "/other", "enabled": True}]}),
        encoding="utf-8",
    )
    source_before = {path.relative_to(source): path.read_bytes() for path in source.rglob("*") if path.is_file()}

    result = install(tmp_path, source)

    assert result.mode == "shadow"
    assert result.plugin_root == kimi / "plugins" / "managed" / "pact-harness"
    assert result.manifest_path.is_file()
    assert config.read_text(encoding="utf-8") == "default_permission_mode = 'manual'\n"
    mcp_activation = read_json(mcp)
    assert mcp_activation["mcpServers"]["user"] == {"command": "user-server"}
    assert Path(mcp_activation["mcpServers"]["pact"]["command"]).resolve() == Path(sys.executable).resolve()
    assert result.mcp_config == mcp
    activation = read_json(kimi / "plugins" / "installed.json")
    assert activation["plugins"][0]["id"] == "other"
    own = next(entry for entry in activation["plugins"] if entry["id"] == "pact-harness")
    assert own["enabled"] is True
    assert own["root"] == str(result.plugin_root)
    assert not (result.plugin_root / "tests").exists()
    assert {path.relative_to(source): path.read_bytes() for path in source.rglob("*") if path.is_file()} == source_before
    manifest = read_json(result.plugin_root / "kimi.plugin.json")
    for hook in manifest["hooks"]:
        command = hook["command"]
        assert command.startswith("/usr/bin/env -i ")
        assert f"PACT_HOME={state}" in command
        assert f"CLAUDE_CONFIG_DIR={state}" in command
        assert "PACT_KIMI_MODE=shadow" in command
        assert "KIMI_CODE_SESSION_ID" not in command
        assert "KIMI_CODE_WORKSPACE_ID" not in command
        assert "SECRET_TOKEN" not in command
        assert "-P" in command and "-S" in command
    pact = manifest["mcpServers"]["pact"]
    assert Path(pact["command"]).resolve() == Path(sys.executable).resolve()
    assert pact["env"]["PACT_HOME"] == str(state)
    assert pact["env"]["KIMI_CODE_HOME"] == str(kimi)
    assert pact["env"]["PACT_KIMI_MODE"] == "shadow"
    assert pact["args"][:2] == ["-P", "-S"]
    activated_pact = mcp_activation["mcpServers"]["pact"]
    assert activated_pact["env"]["PACT_HOME"] == str(state)
    assert activated_pact["env"]["KIMI_CODE_HOME"] == str(kimi)
    assert activated_pact == pact


def test_existing_state_root_is_secured_for_the_warm_worker(tmp_path: Path) -> None:
    import stat

    source = make_source(tmp_path)
    _, state = roots(tmp_path)
    state.mkdir(parents=True, mode=0o755)
    state.chmod(0o755)
    result = install(tmp_path, source)
    assert stat.S_IMODE(result.state_root.stat().st_mode) == 0o700


def test_reinstall_and_selective_uninstall_preserve_user_assets(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    first = install(tmp_path, source)
    modified = first.plugin_root / "agents" / "pact-orchestrator.md"
    modified.write_text("user customized agent\n", encoding="utf-8")
    extra = first.plugin_root / "skills" / "user-skill" / "SKILL.md"
    extra.parent.mkdir()
    extra.write_text("user skill\n", encoding="utf-8")
    user_hook = first.plugin_root / "hooks" / "user_hook.py"
    user_hook.write_text("# user hook\n", encoding="utf-8")
    (source / "skills" / "pact-test" / "SKILL.md").write_text("new upstream skill\n", encoding="utf-8")
    (source / "agents" / "pact-orchestrator.md").write_text("new upstream agent\n", encoding="utf-8")
    activation_path = first.kimi_home / "plugins" / "installed.json"
    activation = read_json(activation_path)
    activation["plugins"].append({"id": "added-later", "root": "/later", "enabled": False})
    activation_path.write_text(json.dumps(activation), encoding="utf-8")
    mcp_path = first.kimi_home / "mcp.json"
    mcp_document = read_json(mcp_path)
    mcp_document["mcpServers"]["user"] = {"command": "user-server", "args": ["--keep"]}
    mcp_path.write_text(json.dumps(mcp_document), encoding="utf-8")

    second = install(tmp_path, source, mode="enforce")

    assert second.mode == "enforce"
    assert "agents/pact-orchestrator.md" in second.preserved
    assert modified.read_text(encoding="utf-8") == "user customized agent\n"
    assert (second.plugin_root / "skills" / "pact-test" / "SKILL.md").read_text(encoding="utf-8") == "new upstream skill\n"
    assert extra.read_text(encoding="utf-8") == "user skill\n"
    assert user_hook.read_text(encoding="utf-8") == "# user hook\n"
    assert {entry["id"] for entry in read_json(activation_path)["plugins"]} == {"pact-harness", "added-later"}
    assert read_json(mcp_path)["mcpServers"]["user"] == {"command": "user-server", "args": ["--keep"]}
    assert "PACT_KIMI_MODE=enforce" in read_json(second.plugin_root / "kimi.plugin.json")["hooks"][0]["command"]

    third = install(tmp_path, source)
    assert "agents/pact-orchestrator.md" in third.preserved
    assert modified.read_text(encoding="utf-8") == "user customized agent\n"

    removed = kimi_code.uninstall_kimi_code(
        kimi_home=second.kimi_home,
        state_root=second.state_root,
        env=environment(tmp_path),
    )

    assert modified.read_text(encoding="utf-8") == "user customized agent\n"
    assert extra.read_text(encoding="utf-8") == "user skill\n"
    assert user_hook.read_text(encoding="utf-8") == "# user hook\n"
    assert not (second.plugin_root / "skills" / "pact-test" / "SKILL.md").exists()
    assert not (second.plugin_root / "kimi.plugin.json").exists()
    assert "agents/pact-orchestrator.md" in removed.preserved
    assert read_json(activation_path)["plugins"] == [{"id": "added-later", "root": "/later", "enabled": False}]
    assert read_json(mcp_path)["mcpServers"] == {"user": {"command": "user-server", "args": ["--keep"]}}
    assert not second.manifest_path.exists()


def test_mcp_user_modification_is_sticky_and_survives_uninstall(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    first = install(tmp_path, source)
    mcp_path = first.kimi_home / "mcp.json"
    modified = read_json(mcp_path)
    modified["mcpServers"]["pact"]["startupTimeoutMs"] = 12345
    mcp_path.write_text(json.dumps(modified), encoding="utf-8")

    second = install(tmp_path, source)
    third = install(tmp_path, source)

    for result in (second, third):
        current = read_json(mcp_path)
        assert current["mcpServers"]["pact"]["startupTimeoutMs"] == 12345
        assert read_json(result.manifest_path)["mcpServer"]["modified"] is True
        assert any("mcp.json" in note for note in result.notes)
    removed = kimi_code.uninstall_kimi_code(
        kimi_home=first.kimi_home,
        state_root=first.state_root,
    )
    assert read_json(mcp_path)["mcpServers"]["pact"]["startupTimeoutMs"] == 12345
    assert "mcp.json:mcpServers.pact" in removed.preserved


def test_foreign_mcp_pact_entry_is_refused_without_byte_changes(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    kimi, state = roots(tmp_path)
    kimi.mkdir(parents=True)
    mcp_path = kimi / "mcp.json"
    original = b'{"mcpServers":{"pact":{"command":"foreign"},"other":{"command":"keep"}}}\n'
    mcp_path.write_bytes(original)
    with pytest.raises(kimi_code.KimiCodeInstallError, match="foreign pact"):
        install(tmp_path, source)
    assert mcp_path.read_bytes() == original
    assert not (state / "pact-harness" / kimi_code.OWNERSHIP_NAME).exists()


def test_identical_preexisting_mcp_entry_is_never_adopted_or_deleted(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    first = install(tmp_path, source)
    mcp_path = first.kimi_home / "mcp.json"
    foreign_document = read_json(mcp_path)
    foreign_document["mcpServers"]["other"] = {"command": "keep-other"}
    mcp_path.write_text(json.dumps(foreign_document), encoding="utf-8")
    foreign_bytes = mcp_path.read_bytes()
    kimi_code.uninstall_kimi_code(kimi_home=first.kimi_home, state_root=first.state_root)
    mcp_path.write_bytes(foreign_bytes)

    for _ in range(2):
        with pytest.raises(kimi_code.KimiCodeInstallError, match="unowned pact"):
            install(tmp_path, source)
        assert mcp_path.read_bytes() == foreign_bytes

    removed = kimi_code.uninstall_kimi_code(
        kimi_home=first.kimi_home,
        state_root=first.state_root,
    )
    assert removed.removed == 0
    assert mcp_path.read_bytes() == foreign_bytes
    assert read_json(mcp_path)["mcpServers"]["other"] == {"command": "keep-other"}


def test_json_null_pact_entry_is_unowned_present_and_preserved(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    kimi, state = roots(tmp_path)
    kimi.mkdir(parents=True)
    mcp_path = kimi / "mcp.json"
    foreign_bytes = (
        b'{"mcpServers":{"pact":null,"other":{"command":"keep-other"}},'
        b'"topLevel":"keep"}\n'
    )
    mcp_path.write_bytes(foreign_bytes)

    for _ in range(2):
        with pytest.raises(kimi_code.KimiCodeInstallError, match="unowned pact"):
            install(tmp_path, source)
        assert mcp_path.read_bytes() == foreign_bytes
    removed = kimi_code.uninstall_kimi_code(kimi_home=kimi, state_root=state)
    assert removed.removed == 0
    assert mcp_path.read_bytes() == foreign_bytes

    mcp_path.unlink()
    installed = install(tmp_path, source)
    mcp_path.write_bytes(foreign_bytes)
    removed = kimi_code.uninstall_kimi_code(
        kimi_home=installed.kimi_home,
        state_root=installed.state_root,
    )
    assert "mcp.json:mcpServers.pact" in removed.preserved
    assert mcp_path.read_bytes() == foreign_bytes
    assert read_json(mcp_path)["topLevel"] == "keep"
    assert read_json(mcp_path)["mcpServers"]["other"] == {"command": "keep-other"}


def test_main_agent_is_explicit_preserved_and_clearable(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    kimi, state = roots(tmp_path)
    first = kimi_code.install_kimi_code(
        source=source,
        kimi_home=kimi,
        state_root=state,
        main_agent="pact-orchestrator",
        env=environment(tmp_path),
    )
    manifest = read_json(first.plugin_root / "kimi.plugin.json")
    assert first.main_agent == "pact-orchestrator"
    assert manifest["mcpServers"]["pact"]["env"]["PACT_KIMI_MAIN_AGENT"] == "pact-orchestrator"
    assert "PACT_KIMI_MAIN_AGENT=pact-orchestrator" in manifest["hooks"][0]["command"]
    assert kimi_code.doctor_kimi_code(kimi_home=kimi, state_root=state, probe_host=False)["errors"] == []

    second = kimi_code.install_kimi_code(
        source=source,
        kimi_home=kimi,
        state_root=state,
        env=environment(tmp_path),
    )
    assert second.main_agent == "pact-orchestrator"
    third = kimi_code.install_kimi_code(
        source=source,
        kimi_home=kimi,
        state_root=state,
        main_agent="",
        env=environment(tmp_path),
    )
    cleared = read_json(third.plugin_root / "kimi.plugin.json")
    assert third.main_agent is None
    assert "PACT_KIMI_MAIN_AGENT" not in cleared["mcpServers"]["pact"]["env"]
    assert "PACT_KIMI_MAIN_AGENT=" not in cleared["hooks"][0]["command"]
    assert kimi_code.doctor_kimi_code(kimi_home=kimi, state_root=state, probe_host=False)["errors"] == []


def test_plain_reinstall_preserves_enforce_mode(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    first = install(tmp_path, source, mode="enforce")
    second = kimi_code.install_kimi_code(
        source=source,
        kimi_home=first.kimi_home,
        state_root=first.state_root,
        env=environment(tmp_path),
    )
    assert second.mode == "enforce"
    assert read_json(second.manifest_path)["mode"] == "enforce"


def test_modified_file_stays_sticky_after_source_removal_and_later_reinstall(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    first = install(tmp_path, source)
    modified = first.plugin_root / "skills" / "pact-test" / "SKILL.md"
    modified.write_text("user skill customization\n", encoding="utf-8")
    install(tmp_path, source)
    (source / "skills" / "pact-test" / "SKILL.md").unlink()

    third = install(tmp_path, source)
    fourth = install(tmp_path, source)

    for result in (third, fourth):
        assert "skills/pact-test/SKILL.md" in result.preserved
        entry = read_json(result.manifest_path)["files"]["skills/pact-test/SKILL.md"]
        assert entry["modified"] is True
        assert entry["removedFromSource"] is True
        assert modified.read_text(encoding="utf-8") == "user skill customization\n"
    removed = kimi_code.uninstall_kimi_code(kimi_home=first.kimi_home, state_root=first.state_root)
    assert "skills/pact-test/SKILL.md" in removed.preserved
    assert modified.read_text(encoding="utf-8") == "user skill customization\n"


def test_uninstall_removes_an_unmodified_tree_and_is_safe_when_already_absent(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    result = install(tmp_path, source)
    removed = kimi_code.uninstall_kimi_code(kimi_home=result.kimi_home, state_root=result.state_root)
    assert removed.removed > 0
    assert not result.plugin_root.exists()
    assert not (result.kimi_home / "mcp.json").exists()
    assert read_json(result.kimi_home / "plugins" / "installed.json")["plugins"] == []
    again = kimi_code.uninstall_kimi_code(kimi_home=result.kimi_home, state_root=result.state_root)
    assert again.removed == 0


def test_foreign_plugin_target_is_refused_without_overwrite(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    kimi, state = roots(tmp_path)
    foreign = kimi / "plugins" / "managed" / "pact-harness"
    foreign.mkdir(parents=True)
    marker = foreign / "user.txt"
    marker.write_text("foreign", encoding="utf-8")
    with pytest.raises(kimi_code.KimiCodeInstallError, match="foreign"):
        install(tmp_path, source)
    assert marker.read_text(encoding="utf-8") == "foreign"
    assert not (state / "pact-harness" / kimi_code.OWNERSHIP_NAME).exists()


def test_symlinked_managed_ancestor_and_source_asset_are_refused(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    kimi, state = roots(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (kimi / "plugins").mkdir(parents=True)
    (kimi / "plugins" / "managed").symlink_to(outside, target_is_directory=True)
    with pytest.raises(kimi_code.KimiCodeInstallError):
        install(tmp_path, source)
    assert list(outside.iterdir()) == []

    (kimi / "plugins" / "managed").unlink()
    (source / "agents" / "escape").symlink_to(outside, target_is_directory=True)
    with pytest.raises(kimi_code.KimiCodeInstallError, match="symlink"):
        install(tmp_path, source)
    assert not (kimi / "plugins" / "managed" / "pact-harness").exists()


def test_symlinked_installed_file_is_never_followed_on_reinstall(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    result = install(tmp_path, source)
    outside = tmp_path / "outside.md"
    outside.write_text("outside", encoding="utf-8")
    target = result.plugin_root / "agents" / "pact-orchestrator.md"
    target.unlink()
    target.symlink_to(outside)
    activation_before = (result.kimi_home / "plugins" / "installed.json").read_bytes()
    with pytest.raises(kimi_code.KimiCodeInstallError, match="symlink"):
        install(tmp_path, source)
    assert outside.read_text(encoding="utf-8") == "outside"
    assert target.is_symlink()
    assert (result.kimi_home / "plugins" / "installed.json").read_bytes() == activation_before


def test_interrupted_reinstall_rolls_back_files_activation_and_manifest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = make_source(tmp_path)
    result = install(tmp_path, source)
    original_manifest = result.manifest_path.read_bytes()
    original_activation = (result.kimi_home / "plugins" / "installed.json").read_bytes()
    original_mcp = (result.kimi_home / "mcp.json").read_bytes()
    original_agent = (result.plugin_root / "agents" / "pact-orchestrator.md").read_text(encoding="utf-8")
    (source / "agents" / "pact-orchestrator.md").write_text("new version\n", encoding="utf-8")
    real_write = kimi_code._write_bytes

    def fail_ownership(root_fd, relative, data, *, mode=0o600):
        if relative.endswith(kimi_code.OWNERSHIP_NAME):
            raise kimi_code.KimiCodeInstallError("simulated interruption")
        return real_write(root_fd, relative, data, mode=mode)

    monkeypatch.setattr(kimi_code, "_write_bytes", fail_ownership)
    with pytest.raises(kimi_code.KimiCodeInstallError, match="simulated interruption"):
        install(tmp_path, source, mode="enforce")
    monkeypatch.setattr(kimi_code, "_write_bytes", real_write)
    assert result.manifest_path.read_bytes() == original_manifest
    assert (result.kimi_home / "plugins" / "installed.json").read_bytes() == original_activation
    assert (result.kimi_home / "mcp.json").read_bytes() == original_mcp
    assert (result.plugin_root / "agents" / "pact-orchestrator.md").read_text(encoding="utf-8") == original_agent


def test_interrupted_uninstall_restores_the_complete_install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = make_source(tmp_path)
    result = install(tmp_path, source)
    before = {path.relative_to(result.plugin_root): path.read_bytes() for path in result.plugin_root.rglob("*") if path.is_file()}
    activation_before = (result.kimi_home / "plugins" / "installed.json").read_bytes()
    mcp_before = (result.kimi_home / "mcp.json").read_bytes()
    real_unlink = kimi_code._unlink

    def fail_manifest(root_fd, relative):
        if relative.endswith(kimi_code.OWNERSHIP_NAME):
            raise kimi_code.KimiCodeInstallError("simulated uninstall interruption")
        return real_unlink(root_fd, relative)

    monkeypatch.setattr(kimi_code, "_unlink", fail_manifest)
    with pytest.raises(kimi_code.KimiCodeInstallError, match="simulated uninstall interruption"):
        kimi_code.uninstall_kimi_code(kimi_home=result.kimi_home, state_root=result.state_root)
    assert result.manifest_path.is_file()
    assert (result.kimi_home / "plugins" / "installed.json").read_bytes() == activation_before
    assert (result.kimi_home / "mcp.json").read_bytes() == mcp_before
    after = {path.relative_to(result.plugin_root): path.read_bytes() for path in result.plugin_root.rglob("*") if path.is_file()}
    assert after == before


def test_reinstall_cleanup_failure_preserves_complete_committed_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = make_source(tmp_path)
    first = install(tmp_path, source)
    before = customized_tree(first)
    fail_backup_root_rmdir(monkeypatch)

    second = install(tmp_path, source)

    assert tree_bytes(second.plugin_root) == before
    assert any("backup cleanup incomplete" in note for note in second.notes)
    assert (second.plugin_root / "tests" / "user.txt").read_bytes() == b"user test\n"


def test_uninstall_cleanup_failure_never_restores_gutted_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = make_source(tmp_path)
    first = install(tmp_path, source)
    before = customized_tree(first)
    fail_backup_root_rmdir(monkeypatch)

    removed = kimi_code.uninstall_kimi_code(
        kimi_home=first.kimi_home,
        state_root=first.state_root,
    )

    expected = {
        relative: data
        for relative, data in before.items()
        if relative in {
            "agents/pact-orchestrator.md",
            "skills/user-skill/SKILL.md",
            "tests/user.txt",
        }
    }
    assert tree_bytes(first.plugin_root) == expected
    assert not (first.plugin_root / "kimi.plugin.json").exists()
    assert not first.manifest_path.exists()
    assert read_json(first.kimi_home / "plugins" / "installed.json")["plugins"] == []
    assert any("backup cleanup incomplete" in note for note in removed.notes)


def test_dual_projects_have_independent_roots_modes_and_manifests(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    one_root = tmp_path / "one"
    two_root = tmp_path / "two"
    one_source = make_source(one_root)
    two_source = make_source(two_root)
    one = install(one_root, one_source, mode="shadow")
    two = install(two_root, two_source, mode="enforce")
    assert one.plugin_root != two.plugin_root
    assert one.manifest_path != two.manifest_path
    assert read_json(one.manifest_path)["mode"] == "shadow"
    assert read_json(two.manifest_path)["mode"] == "enforce"
    (two.plugin_root / "agents" / "pact-orchestrator.md").write_text("two only", encoding="utf-8")
    assert (one.plugin_root / "agents" / "pact-orchestrator.md").read_text(encoding="utf-8") == "original agent\n"
    assert source.is_dir()


def test_nested_or_equal_state_roots_are_refused(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    kimi = tmp_path / "kimi"
    with pytest.raises(kimi_code.KimiCodeInstallError, match="distinct"):
        kimi_code.install_kimi_code(source=source, kimi_home=kimi, state_root=kimi, env=environment(tmp_path))
    with pytest.raises(kimi_code.KimiCodeInstallError, match="distinct"):
        kimi_code.install_kimi_code(source=source, kimi_home=kimi, state_root=kimi / "state", env=environment(tmp_path))

    profile = tmp_path / "profile"
    live_kimi = profile / ".kimi-code"
    default_pact = profile / ".pact"
    (default_pact / "memory").mkdir(parents=True)
    (default_pact / "memory" / "memory.db").write_bytes(b"existing non-symlinked memory store")
    default_before = tree_bytes(default_pact)
    dedicated_state = tmp_path / "dedicated-pact-home"
    env = {**environment(tmp_path), "PACT_HOME": str(dedicated_state)}
    result = kimi_code.install_kimi_code(
        source=source,
        kimi_home=live_kimi,
        state_root=dedicated_state,
        mode="shadow",
        env=env,
    )
    assert result.state_root.resolve() == dedicated_state.resolve()
    assert tree_bytes(default_pact) == default_before
    assert not (default_pact / "pact-harness").exists()
    foreign_doctor = kimi_code.doctor_kimi_code(
        kimi_home=live_kimi,
        state_root=default_pact,
        env=env,
        probe_host=False,
    )
    assert foreign_doctor["installed"] is False
    assert any("not installed" in error for error in foreign_doctor["errors"])
    dedicated_doctor = kimi_code.doctor_kimi_code(
        kimi_home=live_kimi,
        state_root=dedicated_state,
        env=env,
        probe_host=False,
    )
    assert dedicated_doctor["errors"] == []
    other_kimi = tmp_path / "other-kimi"
    other_kimi.mkdir()
    wrong_kimi_doctor = kimi_code.doctor_kimi_code(
        kimi_home=other_kimi,
        state_root=dedicated_state,
        env=env,
        probe_host=False,
    )
    assert any("ownership manifest belongs to different" in error for error in wrong_kimi_doctor["errors"])
    with pytest.raises(kimi_code.KimiCodeInstallError):
        kimi_code.uninstall_kimi_code(
            kimi_home=other_kimi,
            state_root=dedicated_state,
            env=env,
        )
    assert (result.plugin_root / "kimi.plugin.json").is_file()


def test_pre_snapshot_refusal_preserves_activation_and_ownership_bytes(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    kimi, state = roots(tmp_path)
    activation = kimi / "plugins" / "installed.json"
    activation.parent.mkdir(parents=True)
    activation.write_bytes(b'{"version":1,"plugins":[{"id":"unrelated","enabled":true}]}\n')
    ownership = state / "pact-harness" / kimi_code.OWNERSHIP_NAME
    ownership.parent.mkdir(parents=True)
    ownership.write_bytes(
        json.dumps(
            {
                "schemaVersion": 1,
                "platform": "kimi-code",
                "kimiHome": str(tmp_path / "different-kimi"),
                "stateRoot": str(tmp_path / "different-state"),
                "files": {},
            }
        ).encode("utf-8")
    )
    activation_before = activation.read_bytes()
    ownership_before = ownership.read_bytes()

    with pytest.raises(kimi_code.KimiCodeInstallError, match="different"):
        install(tmp_path, source)

    assert activation.read_bytes() == activation_before
    assert ownership.read_bytes() == ownership_before


def test_ancestor_alias_is_refused_by_install_uninstall_and_doctor(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(outside, target_is_directory=True)
    with pytest.raises(kimi_code.KimiCodeInstallError, match="symlink|safely|root"):
        kimi_code.install_kimi_code(
            source=source,
            kimi_home=alias / "kimi",
            state_root=tmp_path / "state",
            env=environment(tmp_path),
        )
    assert list(outside.iterdir()) == []

    real_kimi = tmp_path / "real" / "kimi"
    real_state = tmp_path / "real-state"
    result = kimi_code.install_kimi_code(
        source=source,
        kimi_home=real_kimi,
        state_root=real_state,
        env=environment(tmp_path),
    )
    real_alias = tmp_path / "real-alias"
    real_alias.symlink_to(result.kimi_home.parent, target_is_directory=True)
    activation_before = (result.kimi_home / "plugins" / "installed.json").read_bytes()
    with pytest.raises(kimi_code.KimiCodeInstallError, match="symlink|safely|root"):
        kimi_code.uninstall_kimi_code(
            kimi_home=real_alias / "kimi",
            state_root=result.state_root,
            env=environment(tmp_path),
        )
    assert (result.kimi_home / "plugins" / "installed.json").read_bytes() == activation_before
    assert (result.plugin_root / "kimi.plugin.json").is_file()
    payload = kimi_code.doctor_kimi_code(
        kimi_home=real_alias / "kimi",
        state_root=result.state_root,
        env=environment(tmp_path),
        probe_host=False,
    )
    assert payload["errors"]
    assert (result.plugin_root / "kimi.plugin.json").is_file()


def test_default_python_is_absolute_and_verified_under_env_i(tmp_path: Path) -> None:
    import subprocess

    source = make_source(tmp_path)
    env = environment(tmp_path)
    env["PACT_PYTHON"] = "python3"
    kimi, state = roots(tmp_path)
    result = kimi_code.install_kimi_code(
        source=source,
        kimi_home=kimi,
        state_root=state,
        env=env,
    )
    assert Path(result.python).is_absolute()
    completed = subprocess.run(
        [
            "/usr/bin/env",
            "-i",
            result.python,
            "-P",
            "-S",
            "-c",
            "import sys; assert sys.version_info >= (3, 12)",
        ],
        capture_output=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr.decode()
    manifest = read_json(result.plugin_root / "kimi.plugin.json")
    assert Path(manifest["mcpServers"]["pact"]["command"]).is_absolute()
    assert " python3 " not in manifest["hooks"][0]["command"]


def test_invalid_mode_is_rejected_before_install(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    with pytest.raises(kimi_code.KimiCodeInstallError, match="mode"):
        install(tmp_path, source, mode="off")


def test_scrubbed_environment_drops_secrets_and_host_identity(tmp_path: Path) -> None:
    env = kimi_code.scrubbed_environment({"PACT_HOME": str(tmp_path / "state")}, base_env=environment(tmp_path))
    assert env["PACT_HOME"] == str(tmp_path / "state")
    assert "SECRET_TOKEN" not in env
    assert "KIMI_CODE_SESSION_ID" not in env
    assert "KIMI_CODE_WORKSPACE_ID" not in env
    assert env["PYTHONNOUSERSITE"] == "1"
