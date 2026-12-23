"""CLI behaviour: dispatch, honest reporting, and exit codes."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from pact_harness import cli, paths
from pact_harness.contract import ActorRef, EventV1, SessionRef, ToolRef


def test_bare_invocation_is_a_passthrough() -> None:
    assert cli._should_passthrough([])


def test_flag_only_invocation_is_a_passthrough() -> None:
    assert cli._should_passthrough(["--resume", "abc"])
    assert cli._should_passthrough(["--model", "x"])


def test_help_and_version_stay_with_the_harness() -> None:
    assert not cli._should_passthrough(["--help"])
    assert not cli._should_passthrough(["-h"])
    assert not cli._should_passthrough(["--version"])
    assert not cli._should_passthrough(["-V"])


def test_subcommands_are_not_passthrough() -> None:
    assert not cli._should_passthrough(["doctor"])


def test_passthrough_without_claude_reports_clearly(capsys: pytest.CaptureFixture[str]) -> None:
    code = cli._launch_claude([], env={}, which=lambda name: None)
    assert code == 127
    captured = capsys.readouterr()
    assert "no claude executable on PATH" in captured.err


def test_version_json(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["version", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    from pact_harness import __version__

    assert payload["harness"] == __version__
    assert payload["contract"] == 1
    assert "pact" in payload


def test_an_unmarked_host_resolves_to_the_shipped_mcp_adapter(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # G-17: detection used to answer `generic`, which get_adapter refused and the
    # doctor reported as unimplemented, while the shipped id was `mcp`. An
    # unmarked host now resolves to the adapter that actually ships and claims
    # its honest T0.
    for marker in ("PACT_ADAPTER", "DSH_SESSION_ID", "DSH_PROFILE", "CLAUDE_PLUGIN_ROOT"):
        monkeypatch.delenv(marker, raising=False)
    assert cli.main(["capabilities", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["adapter"] == "mcp"
    assert payload["implemented"] is True
    assert payload["tier"] == "T0"
    assert payload["capabilities"] == []


def test_the_generic_alias_reports_the_shipped_adapter(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["capabilities", "--adapter", "generic", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["adapter"] == "mcp"
    assert payload["implemented"] is True
    assert payload["tier"] == "T0"


def test_a_plain_reinstall_preserves_the_block_and_reset_restores_defaults(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # G-44 wiring: --mode defaults to None so a plain reinstall preserves the
    # block's mode/enforceGates; --reset restores the flag/default values.
    from pact_harness.install.dsh import _DEFAULT_GATES, apply_managed_block, managed_block
    from pact_harness.install.modes import parse_profile_table

    home = tmp_path / "dsh"
    profile = home / "profiles" / "pact"
    profile.mkdir(parents=True)
    (profile / "package.json").write_text("{}\n", encoding="utf-8")
    (profile / "cordis.patch.yml").write_text("[]\n", encoding="utf-8")
    argv = ["install", "dsh", "--profile", "pact", "--dsh-home", str(home), "--no-register"]
    assert cli.main(argv) == 0
    patch = profile / "cordis.patch.yml"
    patch.write_text(
        apply_managed_block(
            patch.read_text(encoding="utf-8"),
            managed_block("enforce", ("worktree_guard",), gates={}),
        ),
        encoding="utf-8",
    )
    capsys.readouterr()

    assert cli.main(argv) == 0
    parsed = parse_profile_table(patch.read_text(encoding="utf-8"))
    assert parsed is not None
    assert parsed.mode == "enforce"
    assert parsed.enforce_gates == ("worktree_guard",)

    assert cli.main([*argv, "--reset"]) == 0
    parsed = parse_profile_table(patch.read_text(encoding="utf-8"))
    assert parsed is not None
    assert parsed.mode == "shadow"
    assert parsed.enforce_gates == _DEFAULT_GATES


def test_install_without_a_harness_checkout_prints_the_remedies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # The pip-only failure a user sees on stderr must carry the fix, not just
    # the diagnosis.
    monkeypatch.setattr("pact_harness.paths.find_harness_root", lambda *args, **kwargs: None)
    code = cli.main(
        [
            "install",
            "dsh",
            "--profile",
            "pact",
            "--dsh-home",
            str(tmp_path / "dsh"),
            "--no-register",
        ]
    )
    assert code == 1
    err = capsys.readouterr().err
    for phrase in (
        "harness root not found",
        "--editable",
        "pip install -e ./python",
        "PYTHONPATH=python/src",
        "dsh plugin --profile",
        "add @pact-harness/dsh",
    ):
        assert phrase in err, f"the CLI refusal does not name the remedy: {phrase!r}"


def test_install_of_a_desktop_profile_says_restart_not_dump(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # G-19: the desktop profile is app-managed, so the CLI must not tell the user
    # to compose/dump it from the command line (that is the boot the design
    # forbids); it says restart the app instead.
    home = tmp_path / "dsh"
    profile = home / "profiles" / "desktop"
    profile.mkdir(parents=True)
    (profile / "package.json").write_text("{}\n", encoding="utf-8")
    (profile / "cordis.patch.yml").write_text("[]\n", encoding="utf-8")
    code = cli.main(
        ["install", "dsh", "--profile", "desktop", "--dsh-home", str(home), "--no-register"]
    )
    assert code == 0
    out = capsys.readouterr().out
    assert "restart DeepSeek Harness" in out
    assert "--dump-config" not in out


def test_claude_code_declares_the_reference_tier(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["capabilities", "--adapter", "claude-code", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["implemented"] is True
    assert payload["tier"] == "T3"
    assert "control.tool.veto" in payload["capabilities"]


def test_doctor_reports_the_live_hook_registry(capsys: pytest.CaptureFixture[str]) -> None:
    if paths.find_harness_root() is None:
        pytest.skip("not running inside the harness checkout")
    cli.main(["doctor", "--adapter", "claude-code", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["registry"] == {"registrations": 35, "events": 13, "modules": 29}
    assert payload["adapter_implemented"] is True
    assert payload["tier"] == "T3"


def test_unimplemented_adapter_is_a_note_not_a_claim(capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["doctor", "--adapter", "cursor", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["adapter_implemented"] is False
    assert payload["tier"] == "T0"
    assert any("not implemented" in note for note in payload["notes"])
    assert code == (1 if payload["errors"] else 0)


def test_dsh_declares_the_enforced_tier(capsys: pytest.CaptureFixture[str]) -> None:
    # T3 needs PreCompact; DSH cannot render the hook's custom_instructions, so
    # the deliberate correction (G-03) is T2.
    assert cli.main(["capabilities", "--adapter", "dsh", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["implemented"] is True
    assert payload["tier"] == "T2"


def _isolate_paths_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path, Path]:
    """Point every root the paths command consults at a deterministic tmp tree.

    The roots deliberately do not exist yet: the command must report them without
    creating state. Marker variables are cleared so adapter detection and plugin
    lookup cannot read the caller's environment or live state.
    """
    home = tmp_path / "home"
    pact_home = tmp_path / "pact-home"  # deliberately not named .pact
    claude_config = tmp_path / "claude-config"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PACT_HOME", str(pact_home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude_config))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path / "project"))
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh-home"))
    monkeypatch.setenv("TMPDIR", str(tmp_path / "tmp"))
    for marker in (
        "PACT_ADAPTER",
        "DSH_SESSION_ID",
        "DSH_PROFILE",
        "CLAUDE_PLUGIN_ROOT",
        "PACT_DEV_LINK",
        "PACT_PLUGIN_ROOT",
        "PACT_TEST_MEMORY_DIR",
    ):
        monkeypatch.delenv(marker, raising=False)
    return home, pact_home, claude_config


def _paths_written(tmp_path: Path) -> list[Path]:
    return sorted(path.relative_to(tmp_path) for path in tmp_path.rglob("*"))


def test_paths_json_reports_separate_memory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    home, pact_home, _ = _isolate_paths_environment(tmp_path, monkeypatch)
    assert pact_home.name == "pact-home"
    assert pact_home != home / ".pact"

    assert cli.main(["paths", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)

    # An explicit PACT_HOME is authoritative for the state root even when its
    # final component is not .pact. Memory is home-pinned and independent of it.
    assert payload["adapter"] == "mcp"
    assert payload["state_root"] == str(pact_home)
    assert payload["state_root_source"] == "PACT_HOME"
    assert payload["compat_root"] == str(pact_home / "claude-compat")
    assert payload["memory_dir"] == str(home / ".claude" / "pact-memory")
    assert payload["backlog_dir"] == str(home / ".claude" / "pact-backlog")
    assert Path(payload["memory_dir"]).is_relative_to(home)
    assert not Path(payload["memory_dir"]).is_relative_to(pact_home)
    assert _paths_written(tmp_path) == []
    state = paths.resolve_state_root(adapter=payload["adapter"])
    assert payload["state_root"] == str(state.path)
    assert payload["state_root_source"] == state.source
    assert payload["memory_dir"].startswith(str(paths.Path.home()))
    assert "pact-memory" in payload["memory_dir"]


def test_paths_pact_home_precedes_claude_code_config_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    home, pact_home, claude_config = _isolate_paths_environment(tmp_path, monkeypatch)
    assert pact_home != claude_config

    assert cli.main(["paths", "--json", "--adapter", "claude-code"]) == 0
    payload = json.loads(capsys.readouterr().out)

    # CLAUDE_CONFIG_DIR is a fallback for claude-code only; PACT_HOME wins over it.
    assert payload["adapter"] == "claude-code"
    assert payload["state_root"] == str(pact_home)
    assert payload["state_root_source"] == "PACT_HOME"
    assert Path(payload["state_root"]) != claude_config
    assert payload["memory_dir"] == str(home / ".claude" / "pact-memory")
    assert not Path(payload["memory_dir"]).is_relative_to(pact_home)
    assert _paths_written(tmp_path) == []


@pytest.mark.parametrize(
    ("adapter", "with_claude_config", "expected_root_parts", "expected_source"),
    [
        pytest.param(
            "claude-code",
            True,
            ("claude-config",),
            "CLAUDE_CONFIG_DIR",
            id="claude-code-config-dir",
        ),
        pytest.param(
            "claude-code",
            False,
            ("home", ".claude"),
            "claude-code default",
            id="claude-code-default",
        ),
        pytest.param(
            "mcp", True, ("home", ".pact"), "adapter default", id="mcp-ignores-config-dir"
        ),
        pytest.param(
            "dsh", True, ("home", ".pact"), "adapter default", id="dsh-ignores-config-dir"
        ),
    ],
)
def test_paths_state_root_fallbacks_without_pact_home(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    adapter: str,
    with_claude_config: bool,
    expected_root_parts: tuple[str, ...],
    expected_source: str,
) -> None:
    home, pact_home, claude_config = _isolate_paths_environment(tmp_path, monkeypatch)
    monkeypatch.delenv("PACT_HOME", raising=False)
    if not with_claude_config:
        monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    expected_root = tmp_path.joinpath(*expected_root_parts)

    assert cli.main(["paths", "--json", "--adapter", adapter]) == 0
    payload = json.loads(capsys.readouterr().out)

    assert payload["adapter"] == adapter
    assert payload["state_root"] == str(expected_root)
    assert payload["state_root_source"] == expected_source
    assert payload["compat_root"] == str(expected_root / "claude-compat")
    # None of these fallbacks move the home-pinned memory root into the state root.
    assert payload["memory_dir"] == str(home / ".claude" / "pact-memory")
    assert payload["backlog_dir"] == str(home / ".claude" / "pact-backlog")
    if adapter != "claude-code":
        assert Path(payload["state_root"]) != claude_config
        assert Path(payload["state_root"]) != pact_home
    state = paths.resolve_state_root(adapter=adapter)
    assert payload["state_root"] == str(state.path)
    assert payload["state_root_source"] == state.source
    assert _paths_written(tmp_path) == []


def test_doctor_exit_code_matches_its_own_errors(capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["doctor", "--adapter", "cursor", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["tier"] == "T0"
    assert payload["contract"] == 1
    assert code == (1 if payload["errors"] else 0)


def test_doctor_fails_a_tier_requirement_it_cannot_meet(capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["doctor", "--adapter", "cursor", "--require-tier", "T2", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 1
    assert any("below the required T2" in item for item in payload["errors"])


def test_a_shipped_adapter_can_meet_its_tier_requirement(capsys: pytest.CaptureFixture[str]) -> None:
    if paths.find_harness_root() is None:
        pytest.skip("not running inside the harness checkout")
    code = cli.main(["doctor", "--adapter", "dsh", "--require-tier", "T2", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["tier"] == "T2"
    assert code == (1 if payload["errors"] else 0)


def test_doctor_rejects_an_unknown_tier(capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["doctor", "--require-tier", "T9", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 1
    assert any("--require-tier must be one of" in item for item in payload["errors"])


def test_doctor_reports_the_vendor_pin(capsys: pytest.CaptureFixture[str], pin) -> None:
    cli.main(["doctor", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["pin"]["pact_version"] == pin.pact_version
    assert payload["vendor"] is not None
    assert payload["vendor"]["at_pin"] is True


def test_unknown_subcommand_exits_two() -> None:
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["nonsense"])
    assert excinfo.value.code == 2


def test_contract_schemas_are_present_and_identified() -> None:
    assert cli._schema_problems() == []


def dsh_event(tmp_path: Path) -> EventV1:
    return EventV1(
        id="evt_cli_1",
        kind="tool.pre",
        at="2026-11-24T12:00:00Z",
        adapter="dsh",
        session=SessionRef(id="sess-cli", cwd=str(tmp_path), project_dir=str(tmp_path)),
        actor=ActorRef(role="lead", name="lead", type="pact-orchestrator"),
        tool=ToolRef(canonical="Edit", native="edit", input={"file_path": str(tmp_path / "a.py")}),
    )


def test_event_command_prints_an_envelope(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    if paths.resolve_plugin_root(env={}) is None:
        pytest.skip("vendored submodule not checked out")
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(dsh_event(tmp_path).to_dict())))
    code = cli.main(
        [
            "event",
            "--adapter",
            "dsh",
            "--state-root",
            str(tmp_path / "state"),
            "--python",
            sys.executable,
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["v"] == 1
    assert payload["meta"]["adapter"] == "dsh"
    assert payload["meta"]["event"] == "tool.pre"
    assert payload["directives"]


def test_event_command_rejects_non_json(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("{oops"))
    assert cli.main(["event", "--adapter", "dsh"]) == 1
    assert "not JSON" in capsys.readouterr().err


def test_event_command_works_as_a_process(tmp_path: Path) -> None:
    if paths.resolve_plugin_root(env={}) is None:
        pytest.skip("vendored submodule not checked out")
    env = dict(os.environ)
    src = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = src + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "pact_harness",
            "event",
            "--adapter",
            "dsh",
            "--state-root",
            str(tmp_path / "state"),
            "--python",
            sys.executable,
        ],
        input=json.dumps(dsh_event(tmp_path).to_dict()).encode("utf-8"),
        capture_output=True,
        env=env,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr.decode()
    payload = json.loads(completed.stdout)
    assert payload["directives"]
    assert payload["meta"]["adapter"] == "dsh"


def _playbook_plugin_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    candidate = paths.resolve_plugin_root(env={}, harness_root=root)
    if candidate is None or not candidate.is_dir():
        pytest.skip("vendored submodule not checked out")
    return candidate


def test_playbook_build_surfaces_the_notes_channel(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # G-15 follow-up: the telegram exclusion is a note, not a warning, so the
    # build output must carry it rather than silently dropping the information.
    root = _playbook_plugin_root()
    out = tmp_path / "out"
    assert cli.main(["playbook", "build", "--plugin-root", str(root), "--out", str(out)]) == 0
    text = capsys.readouterr().out
    assert f"playbook     : {out / 'playbook.json'}" in text
    assert "note         : excluded commands/telegram-setup.md" in text
    assert "warning      :" not in text
    document = json.loads((out / "playbook.json").read_text(encoding="utf-8"))
    assert document["notes"] == [
        "excluded commands/telegram-setup.md: not applicable off Claude Code"
    ]
    assert document["warnings"] == []


def test_playbook_build_json_summary_carries_the_notes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _playbook_plugin_root()
    out = tmp_path / "playbook.json"
    assert cli.main(
        ["playbook", "build", "--plugin-root", str(root), "--out", str(out), "--json"]
    ) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["notes"] == [
        "excluded commands/telegram-setup.md: not applicable off Claude Code"
    ]
    assert payload["warnings"] == []


def test_kimi_install_and_uninstall_cli_round_trip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from test_install_kimi_code import environment, make_source

    source = make_source(tmp_path)
    for name, value in environment(tmp_path).items():
        monkeypatch.setenv(name, value)
    kimi = tmp_path / "cli-kimi"
    state = tmp_path / "cli-state"
    argv = [
        "install",
        "kimi-code",
        "--adapter-root",
        str(source),
        "--kimi-home",
        str(kimi),
        "--state-root",
        str(state),
        "--mode",
        "enforce",
        "--main-agent",
        "pact-orchestrator",
        "--json",
    ]
    assert cli.main(argv) == 0
    installed = json.loads(capsys.readouterr().out)
    assert installed["mode"] == "enforce"
    assert installed["main_agent"] == "pact-orchestrator"
    assert installed["plugin_root"] == str(kimi / "plugins" / "managed" / "pact-harness")
    assert (kimi / "plugins" / "installed.json").is_file()

    assert cli.main(["uninstall", "kimi-code", "--kimi-home", str(kimi), "--state-root", str(state), "--json"]) == 0
    removed = json.loads(capsys.readouterr().out)
    assert removed["removed"] > 0
    assert not Path(installed["plugin_root"]).exists()


def test_kimi_install_cli_rejects_an_invalid_mode(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["install", "kimi-code", "--mode", "off"]) == cli.EXIT_USAGE
    assert "shadow or enforce" in capsys.readouterr().err


def test_kimi_doctor_cli_reports_healthy_activation_without_host_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from types import SimpleNamespace
    from test_install_kimi_code import environment, install, make_source

    source = make_source(tmp_path)
    result = install(tmp_path, source)
    for name, value in environment(tmp_path).items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("KIMI_CODE_HOME", str(result.kimi_home))
    monkeypatch.setenv("PACT_HOME", str(result.state_root))
    monkeypatch.setenv("PACT_GH", str(tmp_path / "missing-gh"))
    monkeypatch.setattr(cli, "available_adapters", lambda: ("claude-code", "dsh", "kimi-code", "mcp"))
    dsh_capabilities = cli.capabilities_for("dsh")
    monkeypatch.setattr(cli, "capabilities_for", lambda adapter: dsh_capabilities)
    monkeypatch.setattr(
        cli,
        "inspect_vendor",
        lambda *args: SimpleNamespace(exists=True, problems=(), to_dict=lambda: {"at_pin": True}),
    )
    root = paths.find_harness_root()
    assert root is not None
    vendored = paths.resolve_plugin_root(env={}, harness_root=root)
    assert vendored is not None
    real_registry = cli.HookRegistry.from_plugin_root
    monkeypatch.setattr(
        cli.HookRegistry,
        "from_plugin_root",
        lambda _plugin: real_registry(vendored),
    )
    from pact_harness.install import kimi_code

    real_doctor = kimi_code.doctor_kimi_code
    monkeypatch.setattr(
        kimi_code,
        "doctor_kimi_code",
        lambda **kwargs: real_doctor(**{**kwargs, "probe_host": False}),
    )
    assert cli.main(["doctor", "--adapter", "kimi-code", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["adapter"] == "kimi-code"
    assert payload["adapter_implemented"] is True
    assert payload["activation"]["enabled"] is True
    assert payload["kimi_code"]["errors"] == []
    assert payload["errors"] == []
    assert payload["kimi_code"]["host_limitations"]
