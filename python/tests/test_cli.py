"""CLI behaviour: dispatch, honest reporting, and exit codes."""

from __future__ import annotations

import io
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any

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
    for marker in (
        "PACT_ADAPTER",
        "DSH_SESSION_ID",
        "DSH_PROFILE",
        "ANTIGRAVITY_APP_DATA_DIR",
        "ANTIGRAVITY_SESSION_ID",
        "ANTIGRAVITY_CONVERSATION_ID",
        "ANTIGRAVITY_AGENT",
        "ANTIGRAVITY_PLUGIN_ROOT",
        "AGY_SESSION_ID",
        "KIMI_PLUGIN_ROOT",
        "CLAUDE_PLUGIN_ROOT",
    ):
        monkeypatch.delenv(marker, raising=False)
    assert cli.main(["capabilities", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["adapter"] == "mcp"
    assert payload["implemented"] is True
    assert payload["tier"] == "T0"
    assert payload["capabilities"] == []


def test_the_generic_alias_reports_the_shipped_adapter(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["capabilities", "--adapter", "generic", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["adapter"] == "mcp"
    assert payload["implemented"] is True
    assert payload["tier"] == "T0"

    # R73-Cold-S2: `pact mcp serve --adapter generic` (and whitespace-padded " generic ")
    # normalizes ToolOptions.adapter_id -> "mcp" so both core tools (pact_status) and
    # board tools (pact_team_create / pact_team_get) succeed, while `--adapter dsh` still
    # fails board tools with `invalid_namespace`.
    from pact_harness.mcp import server as mcp_server_mod

    plugin_root = tmp_path / "generic-mcp-plugin"
    (plugin_root / "hooks").mkdir(parents=True)
    (plugin_root / "hooks" / "hooks.json").write_text('{"hooks": {}}\n', encoding="utf-8")
    state_root = tmp_path / "generic-mcp-state"
    state_root.mkdir()
    project_dir = tmp_path / "generic-mcp-project"
    project_dir.mkdir()

    observed_adapters: list[Any] = []
    real_serve = mcp_server_mod.McpServer.serve

    def _spy_serve(self: mcp_server_mod.McpServer, *args: Any, **kwargs: Any) -> int:
        observed_adapters.append(self.options.adapter_id)
        return real_serve(self, *args, **kwargs)

    def _run_mcp_serve(adapter_arg: str, requests: list[dict[str, Any]]) -> list[dict[str, Any]]:
        stream = io.StringIO("".join(json.dumps(req) + "\n" for req in requests))
        with monkeypatch.context() as mp_mcp:
            mp_mcp.setattr(sys, "stdin", stream)
            mp_mcp.setattr(mcp_server_mod.McpServer, "serve", _spy_serve)
            rc = cli.main(
                [
                    "mcp",
                    "serve",
                    "--adapter",
                    adapter_arg,
                    "--plugin-root",
                    str(plugin_root),
                    "--state-root",
                    str(state_root),
                ]
            )
            captured = capsys.readouterr()
        assert rc == cli.EXIT_OK, captured
        return [json.loads(line) for line in captured.out.splitlines() if line.strip()]

    generic_responses = _run_mcp_serve(
        "generic",
        [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "pact_status", "arguments": {}},
            },
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "pact_team_create",
                    "arguments": {
                        "project_dir": str(project_dir),
                        "session_id": "s-cli-generic",
                        "team": "pact-cli-generic",
                    },
                },
            },
        ],
    )
    assert observed_adapters == ["mcp"]
    status_result = generic_responses[0]["result"]
    assert status_result["isError"] is False, status_result
    status_payload = json.loads(status_result["content"][0]["text"])
    assert status_payload["adapter"] == "mcp"
    create_result = generic_responses[1]["result"]
    assert create_result["isError"] is False, create_result
    created = create_result["structuredContent"]

    padded_responses = _run_mcp_serve(
        " generic ",
        [
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "pact_team_get",
                    "arguments": {
                        "project_dir": str(project_dir),
                        "session_id": "s-cli-generic",
                        "team": "pact-cli-generic",
                        "actor": {
                            "role": "lead",
                            "name": created["actor"]["name"],
                            "token": created["token"],
                        },
                    },
                },
            },
        ],
    )
    assert observed_adapters == ["mcp", "mcp"]
    get_result = padded_responses[0]["result"]
    assert get_result["isError"] is False, get_result
    assert get_result["structuredContent"]["team"]["name"] == "pact-cli-generic"

    dsh_responses = _run_mcp_serve(
        "dsh",
        [
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "pact_team_create",
                    "arguments": {
                        "project_dir": str(project_dir),
                        "session_id": "s-cli-dsh",
                        "team": "pact-cli-dsh",
                    },
                },
            },
        ],
    )
    assert observed_adapters == ["mcp", "mcp", "dsh"]
    dsh_result = dsh_responses[0]["result"]
    assert dsh_result["isError"] is True, dsh_result
    assert dsh_result["structuredContent"]["error"]["code"] == "invalid_namespace"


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
        "ANTIGRAVITY_APP_DATA_DIR",
        "ANTIGRAVITY_SESSION_ID",
        "ANTIGRAVITY_CONVERSATION_ID",
        "ANTIGRAVITY_AGENT",
        "ANTIGRAVITY_PLUGIN_ROOT",
        "AGY_SESSION_ID",
        "KIMI_PLUGIN_ROOT",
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

    # COLD-R105-S2: malformed PACT_HOME and relative HOME exit cleanly with EXIT_PROBLEM
    # and sanitized `pact:` diagnostics (no raw ValueError traceback) across shared CLI verbs.
    bad_pact_home = "/tmp/bad\npath"
    with monkeypatch.context() as mp_r105_s2:
        mp_r105_s2.setenv("PACT_HOME", bad_pact_home)
        for paths_argv in (["paths"], ["paths", "--json"]):
            capsys.readouterr()
            rc_bad_p = cli.main(paths_argv)
            cap_bad_p = capsys.readouterr()
            assert rc_bad_p == cli.EXIT_PROBLEM, (paths_argv, cap_bad_p)
            assert cap_bad_p.err.startswith("pact: "), (paths_argv, cap_bad_p)
            assert "Traceback" not in cap_bad_p.err, cap_bad_p

        if paths.resolve_plugin_root(env={}) is not None:
            mp_r105_s2.setattr("sys.stdin", io.StringIO(json.dumps(dsh_event(tmp_path).to_dict())))
            rc_bad_ev = cli.main(["event", "--adapter", "dsh"])
            cap_bad_ev = capsys.readouterr()
            assert rc_bad_ev == cli.EXIT_PROBLEM, cap_bad_ev
            assert cap_bad_ev.err.startswith("pact: "), cap_bad_ev
            assert "Traceback" not in cap_bad_ev.err, cap_bad_ev

            hook_frame = {
                "hook_event_name": "PreToolUse",
                "session_id": "sess-r105-s2",
                "cwd": str(tmp_path),
                "tool_name": "Bash",
                "tool_input": {"command": "git status"},
            }
            mp_r105_s2.setattr("sys.stdin", io.StringIO(json.dumps(hook_frame)))
            rc_bad_hk = cli.main(["hook", "git_commit_check", "--adapter", "claude-code"])
            cap_bad_hk = capsys.readouterr()
            assert rc_bad_hk == cli.EXIT_PROBLEM, cap_bad_hk
            assert cap_bad_hk.err.startswith("pact: "), cap_bad_hk
            assert "Traceback" not in cap_bad_hk.err, cap_bad_hk

            rc_bad_mm = cli.main(["migrate-memory"])
            cap_bad_mm = capsys.readouterr()
            assert rc_bad_mm == cli.EXIT_PROBLEM, cap_bad_mm
            assert cap_bad_mm.err.startswith("pact: "), cap_bad_mm
            assert "Traceback" not in cap_bad_mm.err, cap_bad_mm

            rc_bad_ms_mem = cli.main(["memory", "status"])
            cap_bad_ms_mem = capsys.readouterr()
            assert rc_bad_ms_mem == cli.EXIT_PROBLEM, cap_bad_ms_mem
            assert cap_bad_ms_mem.err.startswith("pact: "), cap_bad_ms_mem
            assert "Traceback" not in cap_bad_ms_mem.err, cap_bad_ms_mem

        rc_bad_mig = cli.main(["migrate-state", "--to", str(tmp_path / "r105-mig-dst")])
        cap_bad_mig = capsys.readouterr()
        assert rc_bad_mig == cli.EXIT_PROBLEM, cap_bad_mig
        assert cap_bad_mig.err.startswith("pact: "), cap_bad_mig
        assert "Traceback" not in cap_bad_mig.err, cap_bad_mig

        rc_bad_dev = cli.main(["dev", "status"])
        cap_bad_dev = capsys.readouterr()
        assert rc_bad_dev == cli.EXIT_PROBLEM, cap_bad_dev
        assert cap_bad_dev.err.startswith("pact: "), cap_bad_dev
        assert "Traceback" not in cap_bad_dev.err, cap_bad_dev

        # R106-TEST-B5 (B51b, B51c, B54b): dev link/unlink and mode catch ValueError on bad PACT_HOME.
        r106_dev_plugin = tmp_path / "r106-dev-plugin"
        (r106_dev_plugin / "hooks").mkdir(parents=True)
        (r106_dev_plugin / "hooks" / "hooks.json").write_text('{"hooks": {}}\n', encoding="utf-8")
        rc_b51b = cli.main(["dev", "link", "--plugin", str(r106_dev_plugin)])
        cap_b51b = capsys.readouterr()
        assert rc_b51b == cli.EXIT_PROBLEM, cap_b51b
        assert cap_b51b.err.startswith("pact: "), cap_b51b
        assert "Traceback" not in cap_b51b.err, cap_b51b

        rc_b51c = cli.main(["dev", "unlink"])
        cap_b51c = capsys.readouterr()
        assert rc_b51c == cli.EXIT_PROBLEM, cap_b51c
        assert cap_b51c.err.startswith("pact: "), cap_b51c
        assert "Traceback" not in cap_b51c.err, cap_b51c

        from pact_harness.install.dsh import apply_managed_block, managed_block

        r106_dsh_home = tmp_path / "r106-dsh-mode"
        r106_dsh_profile = r106_dsh_home / "profiles" / "default"
        r106_dsh_profile.mkdir(parents=True)
        (r106_dsh_profile / "package.json").write_text("{}\n", encoding="utf-8")
        (r106_dsh_profile / "cordis.patch.yml").write_text(
            apply_managed_block(
                "[]\n",
                managed_block("shadow", ("git_commit_check",), gates={}),
            ),
            encoding="utf-8",
        )
        rc_b54b = cli.main(["mode", "--dsh-home", str(r106_dsh_home), "--profile", "default"])
        cap_b54b = capsys.readouterr()
        assert rc_b54b == cli.EXIT_PROBLEM, cap_b54b
        assert cap_b54b.err.startswith("pact: "), cap_b54b
        assert "PACT_HOME" in cap_b54b.err, cap_b54b
        assert "Traceback" not in cap_b54b.err, cap_b54b

    with monkeypatch.context() as mp_r105_home:
        mp_r105_home.delenv("PACT_HOME", raising=False)
        mp_r105_home.delenv("CLAUDE_CONFIG_DIR", raising=False)
        mp_r105_home.setenv("HOME", "relative/home")
        rc_rel_paths = cli.main(["paths"])
        cap_rel_paths = capsys.readouterr()
        assert rc_rel_paths == cli.EXIT_PROBLEM, cap_rel_paths
        assert cap_rel_paths.err.startswith("pact: "), cap_rel_paths
        assert "Traceback" not in cap_rel_paths.err, cap_rel_paths

        rc_rel_dev = cli.main(["dev", "status"])
        cap_rel_dev = capsys.readouterr()
        assert rc_rel_dev == cli.EXIT_PROBLEM, cap_rel_dev
        assert cap_rel_dev.err.startswith("pact: "), cap_rel_dev
        assert "Traceback" not in cap_rel_dev.err, cap_rel_dev

        # R106-TEST-B5 (B48b, B49, B50b) & R107-TEST-B1: strict-tilde & resolve_memory_dir() ValueError guards.
        rc_b48b_from = cli.main(
            ["migrate-state", "--from", "~/src", "--to", str(tmp_path / "r106-clean-dst")]
        )
        cap_b48b_from = capsys.readouterr()
        assert rc_b48b_from == cli.EXIT_PROBLEM, cap_b48b_from
        assert cap_b48b_from.err.startswith("pact: "), cap_b48b_from
        assert "not absolute" in cap_b48b_from.err, cap_b48b_from
        assert "Traceback" not in cap_b48b_from.err, cap_b48b_from

        rc_b48b_to = cli.main(
            ["migrate-state", "--from", str(tmp_path / "r106-missing-src"), "--to", "~/dst"]
        )
        cap_b48b_to = capsys.readouterr()
        assert rc_b48b_to == cli.EXIT_PROBLEM, cap_b48b_to
        assert "not absolute" in cap_b48b_to.err, cap_b48b_to

        r106_mig_src = tmp_path / "r106-mig-src"
        r106_mig_src.mkdir()
        rc_b49 = cli.main(
            ["migrate-state", "--from", str(r106_mig_src), "--to", str(tmp_path / "r106-mig-dst")]
        )
        cap_b49 = capsys.readouterr()
        assert rc_b49 == cli.EXIT_PROBLEM, cap_b49
        assert cap_b49.err.startswith("pact: "), cap_b49
        assert "cannot resolve memory directory" in cap_b49.err, cap_b49
        assert "not absolute" in cap_b49.err, cap_b49
        assert "Traceback" not in cap_b49.err, cap_b49

        with monkeypatch.context() as mp_b50b:
            mp_b50b.setenv("PACT_HOME", str(pact_home))
            rc_b51b_tilde = cli.main(["dev", "link", "--plugin", "~/r106-plug"])
            cap_b51b_tilde = capsys.readouterr()
            assert rc_b51b_tilde == cli.EXIT_PROBLEM, cap_b51b_tilde
            assert "not absolute" in cap_b51b_tilde.err, cap_b51b_tilde
            assert "no hooks/hooks.json" not in cap_b51b_tilde.err, cap_b51b_tilde
            for mm_flag, mm_val in (
                ("--to", "~/dst"),
                ("--from", "~/src.db"),
                ("--rollback", "~/bk"),
            ):
                rc_b50b = cli.main(
                    ["migrate-memory", "--plugin-root", str(r106_dev_plugin), mm_flag, mm_val]
                )
                cap_b50b = capsys.readouterr()
                assert rc_b50b == cli.EXIT_PROBLEM, (mm_flag, cap_b50b)
                assert cap_b50b.err.startswith("pact: "), (mm_flag, cap_b50b)
                assert "not absolute" in cap_b50b.err, (mm_flag, cap_b50b)
                assert "SOURCE_MISSING" not in cap_b50b.err, (mm_flag, cap_b50b)
                assert "Traceback" not in cap_b50b.err, (mm_flag, cap_b50b)

        if paths.resolve_plugin_root(env={}) is not None:
            mp_r105_home.setattr("sys.stdin", io.StringIO(json.dumps(dsh_event(tmp_path).to_dict())))
            rc_rel_ev = cli.main(["event", "--adapter", "dsh"])
            cap_rel_ev = capsys.readouterr()
            assert rc_rel_ev == cli.EXIT_PROBLEM, cap_rel_ev
            assert cap_rel_ev.err.startswith("pact: "), cap_rel_ev
            assert "Traceback" not in cap_rel_ev.err, cap_rel_ev

    # R107-SEC-L3: `pact paths --json` validates canonical .resolve() targets of PACT_PLUGIN_ROOT
    # (rejecting symlink-indirected surrogates, NBSP, bidi, newline, and ELOOP) while keeping
    # clean symlinks and unresolved plugin_root=None working.
    r107_paths_root = tmp_path / "r107-paths-l3"
    r107_paths_root.mkdir()
    r107_paths_cases: list[tuple[str, Path, str]] = []
    try:
        r107_surr_target = Path(
            os.fsdecode(os.fsencode(r107_paths_root) + b"/bad_\x80_dir/pact-plugin")
        )
        r107_surr_target.mkdir(parents=True)
        r107_surr_link = r107_paths_root / "sym-surr"
        r107_surr_link.symlink_to(r107_surr_target, target_is_directory=True)
        r107_paths_cases.append(("surrogate", r107_surr_link, "surrogate"))
    except OSError:
        if sys.platform.startswith("linux"):
            raise
    for r107_lbl, r107_dir_name, r107_frag in (
        ("nbsp", "bad_caf\u00e9_\u00a0_dir", "non-ascii-space"),
        ("bidi", "bad_caf\u00e9_\u202e_dir", "control/bidi"),
        ("newline", "bad_caf\u00e9_\n_dir", "control/bidi"),
    ):
        r107_bad_dir = r107_paths_root / r107_dir_name / "pact-plugin"
        r107_bad_dir.mkdir(parents=True)
        r107_link = r107_paths_root / f"sym-{r107_lbl}"
        r107_link.symlink_to(r107_bad_dir, target_is_directory=True)
        r107_paths_cases.append((r107_lbl, r107_link, r107_frag))
    r107_loop_a = r107_paths_root / "loop-a"
    r107_loop_b = r107_paths_root / "loop-b"
    r107_loop_a.symlink_to(r107_loop_b)
    r107_loop_b.symlink_to(r107_loop_a)
    r107_paths_cases.append(("eloop", r107_loop_a, "cannot resolve path"))

    for r107_lbl, r107_link, r107_frag in r107_paths_cases:
        with monkeypatch.context() as mp_l3p:
            mp_l3p.setenv("PACT_PLUGIN_ROOT", str(r107_link))
            rc_l3p = cli.main(["paths", "--json"])
            cap_l3p = capsys.readouterr()
        assert rc_l3p == cli.EXIT_PROBLEM, (r107_lbl, cap_l3p)
        assert cap_l3p.out == "", (r107_lbl, cap_l3p)
        assert cap_l3p.err.startswith("pact: invalid PACT_PLUGIN_ROOT:"), (r107_lbl, cap_l3p)
        assert r107_frag in cap_l3p.err.lower(), (r107_lbl, cap_l3p)
        assert "Traceback" not in cap_l3p.err, (r107_lbl, cap_l3p)
        assert "\u202e" not in cap_l3p.err, (r107_lbl, cap_l3p)

    # Positive controls: clean symlink PACT_PLUGIN_ROOT and unresolved plugin_root=None both exit 0.
    r107_clean_target = r107_paths_root / "clean-target" / "pact-plugin"
    (r107_clean_target / "hooks").mkdir(parents=True)
    (r107_clean_target / "hooks" / "hooks.json").write_text('{"hooks": {}}\n', encoding="utf-8")
    r107_clean_link = r107_paths_root / "sym-clean"
    r107_clean_link.symlink_to(r107_clean_target, target_is_directory=True)
    with monkeypatch.context() as mp_l3p_ok:
        mp_l3p_ok.setenv("PACT_PLUGIN_ROOT", str(r107_clean_link))
        rc_l3p_ok = cli.main(["paths", "--json"])
        cap_l3p_ok = capsys.readouterr()
    assert rc_l3p_ok == cli.EXIT_OK, cap_l3p_ok
    l3p_ok_doc = json.loads(cap_l3p_ok.out)
    assert l3p_ok_doc["plugin_root"] == str(r107_clean_link)
    assert l3p_ok_doc["plugin_source"] == "env"

    with monkeypatch.context() as mp_l3p_none:
        mp_l3p_none.delenv("PACT_PLUGIN_ROOT", raising=False)
        mp_l3p_none.setattr(cli, "resolve_plugin_root", lambda **_kw: None)
        rc_l3p_none = cli.main(["paths", "--json"])
        cap_l3p_none = capsys.readouterr()
    assert rc_l3p_none == cli.EXIT_OK, cap_l3p_none
    assert json.loads(cap_l3p_none.out)["plugin_root"] is None

    # R108-COD-N1: _cmd_paths resolves find_harness_root() ONCE and threads harness_root into
    # _resolve_cli_plugin_root -> _plugin_root_from -> resolve_plugin_root (no redundant walk).
    fhr_calls: list[str] = []
    real_cli_fhr = cli.find_harness_root
    real_paths_fhr = paths.find_harness_root

    def _spy_cli_fhr(*a: Any, **kw: Any) -> Path | None:
        fhr_calls.append("cli")
        return real_cli_fhr(*a, **kw)

    def _spy_paths_fhr(*a: Any, **kw: Any) -> Path | None:
        fhr_calls.append("paths")
        return real_paths_fhr(*a, **kw)

    with monkeypatch.context() as mp_fhr:
        mp_fhr.delenv("PACT_PLUGIN_ROOT", raising=False)
        mp_fhr.setattr(cli, "find_harness_root", _spy_cli_fhr)
        mp_fhr.setattr(paths, "find_harness_root", _spy_paths_fhr)
        rc_fhr = cli.main(["paths", "--json"])
        cap_fhr = capsys.readouterr()
    assert rc_fhr == cli.EXIT_OK, cap_fhr
    assert fhr_calls == ["cli"], f"expected single find_harness_root call, got {fhr_calls}"

    # R109-COD-S1: when find_harness_root() returns None, _cmd_paths still invokes
    # find_harness_root() ONCE (never triggering a second paths.find_harness_root() walk),
    # while still honoring PACT_PLUGIN_ROOT and dev-link precedence.
    r109_missing_devlink = r107_paths_root / "no-dev-link.json"
    r109_valid_devlink = r107_paths_root / "dev-link.json"
    r109_valid_devlink.write_text(
        json.dumps({"pluginRoot": str(r107_clean_target)}) + "\n",
        encoding="utf-8",
    )
    for fhr_none_lbl, fhr_none_env, expected_pr in (
        ("none_no_override", {"PACT_DEV_LINK": str(r109_missing_devlink)}, None),
        (
            "none_env_override",
            {
                "PACT_PLUGIN_ROOT": str(r107_clean_link),
                "PACT_DEV_LINK": str(r109_missing_devlink),
            },
            str(r107_clean_link),
        ),
        (
            "none_devlink_override",
            {"PACT_DEV_LINK": str(r109_valid_devlink)},
            str(r107_clean_target),
        ),
    ):
        fhr_none_calls: list[str] = []

        def _spy_cli_fhr_none(*_a: Any, **_kw: Any) -> Path | None:
            fhr_none_calls.append("cli")
            return None

        def _spy_paths_fhr_none(*a: Any, **kw: Any) -> Path | None:
            fhr_none_calls.append("paths")
            return real_paths_fhr(*a, **kw)

        with monkeypatch.context() as mp_fhr_none:
            mp_fhr_none.delenv("PACT_PLUGIN_ROOT", raising=False)
            for ek, ev in fhr_none_env.items():
                mp_fhr_none.setenv(ek, ev)
            mp_fhr_none.setattr(cli, "find_harness_root", _spy_cli_fhr_none)
            mp_fhr_none.setattr(paths, "find_harness_root", _spy_paths_fhr_none)
            rc_fhr_none = cli.main(["paths", "--json"])
            cap_fhr_none = capsys.readouterr()
        assert rc_fhr_none == cli.EXIT_OK, (fhr_none_lbl, cap_fhr_none)
        doc_fhr_none = json.loads(cap_fhr_none.out)
        assert doc_fhr_none["harness_root"] is None, (fhr_none_lbl, doc_fhr_none)
        assert doc_fhr_none["plugin_root"] == expected_pr, (fhr_none_lbl, doc_fhr_none)
        assert fhr_none_calls == ["cli"], (fhr_none_lbl, fhr_none_calls)

    # C26-CLI-03: when find_harness_root() returns None and cli.resolve_plugin_root is
    # monkeypatched, _plugin_root_from MUST invoke the monkeypatched resolve_plugin_root
    # instead of bypassing directly to read_dev_link().
    c26_rpr_calls: list[Path | None] = []

    def _spy_c26_resolve_plugin_root(*, harness_root: Path | None = None, **_kw: Any) -> Path:
        c26_rpr_calls.append(harness_root)
        return r107_clean_target

    with monkeypatch.context() as mp_c26_cli03:
        mp_c26_cli03.delenv("PACT_PLUGIN_ROOT", raising=False)
        mp_c26_cli03.setenv("PACT_DEV_LINK", str(r109_missing_devlink))
        mp_c26_cli03.setattr(cli, "find_harness_root", lambda *_a, **_kw: None)
        mp_c26_cli03.setattr(cli, "resolve_plugin_root", _spy_c26_resolve_plugin_root)
        rc_c26_cli03 = cli.main(["paths", "--json"])
        cap_c26_cli03 = capsys.readouterr()
    assert rc_c26_cli03 == cli.EXIT_OK, cap_c26_cli03
    doc_c26_cli03 = json.loads(cap_c26_cli03.out)
    assert doc_c26_cli03["harness_root"] is None, doc_c26_cli03
    assert doc_c26_cli03["plugin_root"] == str(r107_clean_target), doc_c26_cli03
    assert c26_rpr_calls == [None], c26_rpr_calls

    # C25-CLI-08: find_harness_root() raising OSError/RuntimeError/ValueError in _cmd_paths
    # fails closed with sanitized "pact: ..." stderr and EXIT_PROBLEM.
    for fhr_exc_cls in (OSError, RuntimeError, ValueError):
        with monkeypatch.context() as mp_fhr_exc:
            mp_fhr_exc.setattr(
                cli,
                "find_harness_root",
                lambda *_a, _cls=fhr_exc_cls, **_kw: (_ for _ in ()).throw(
                    _cls("harness lookup \x1b[31mMy  Work boom")
                ),
            )
            rc_fhr_exc = cli.main(["paths", "--json"])
            cap_fhr_exc = capsys.readouterr()
        assert rc_fhr_exc == cli.EXIT_PROBLEM, (fhr_exc_cls, cap_fhr_exc)
        assert cap_fhr_exc.out == "", (fhr_exc_cls, cap_fhr_exc)
        assert cap_fhr_exc.err.startswith("pact: "), (fhr_exc_cls, cap_fhr_exc)
        assert "harness lookup My  Work boom" in cap_fhr_exc.err, (fhr_exc_cls, cap_fhr_exc)
        assert "\x1b" not in cap_fhr_exc.err, (fhr_exc_cls, cap_fhr_exc)
        assert "Traceback" not in cap_fhr_exc.err, (fhr_exc_cls, cap_fhr_exc)

    # R109-COD-B1 / R109-TEST-B1: missing/../loop_a under PACT_PLUGIN_ROOT fails closed on
    # both Python 3.12 and Python 3.14 (where strict=False silently tolerates ELOOP).
    r109_p_loop_dir = r107_paths_root / "r109-paths-eloop"
    r109_p_loop_dir.mkdir()
    r109_p_loop_a = r109_p_loop_dir / "loop-a"
    r109_p_loop_b = r109_p_loop_dir / "loop-b"
    r109_p_loop_a.symlink_to(r109_p_loop_b)
    r109_p_loop_b.symlink_to(r109_p_loop_a)
    with monkeypatch.context() as mp_r109_eloop:
        mp_r109_eloop.setenv(
            "PACT_PLUGIN_ROOT", str(r109_p_loop_dir / "missing" / ".." / "loop-a")
        )
        rc_r109_eloop = cli.main(["paths", "--json"])
        cap_r109_eloop = capsys.readouterr()
    assert rc_r109_eloop == cli.EXIT_PROBLEM, cap_r109_eloop
    assert cap_r109_eloop.out == "", cap_r109_eloop
    assert cap_r109_eloop.err.startswith(
        "pact: invalid PACT_PLUGIN_ROOT: cannot resolve path:"
    ), cap_r109_eloop
    assert "Traceback" not in cap_r109_eloop.err, cap_r109_eloop
    # R110-SEC-M1 / R110-COD-B1 / R110-TEST-B1 / R110-TEST-S2: cli.py and cli_antigravity.py
    # share paths.resolve_reject_eloop as SSOT (no duplicate _resolve_reject_eloop definitions).
    from pact_harness import cli_antigravity as _cli_ag_ssot

    assert cli._resolve_reject_eloop is paths.resolve_reject_eloop
    assert _cli_ag_ssot._resolve_reject_eloop is paths.resolve_reject_eloop

    # Positive control (R108-TEST-B2): ordinary ASCII space in canonical plugin root target passes.
    r108_space_target = r107_paths_root / "clean ascii space" / "pact-plugin"
    (r108_space_target / "hooks").mkdir(parents=True)
    (r108_space_target / "hooks" / "hooks.json").write_text('{"hooks": {}}\n', encoding="utf-8")
    r108_space_link = r107_paths_root / "sym-clean-space"
    r108_space_link.symlink_to(r108_space_target, target_is_directory=True)
    with monkeypatch.context() as mp_space_p:
        mp_space_p.setenv("PACT_PLUGIN_ROOT", str(r108_space_link))
        rc_space_p = cli.main(["paths", "--json"])
        cap_space_p = capsys.readouterr()
    assert rc_space_p == cli.EXIT_OK, cap_space_p
    assert json.loads(cap_space_p.out)["plugin_root"] == str(r108_space_link)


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

    # R102-SEC-N2: _cmd_event scrubs lone surrogates before JSON serialization and
    # falls back to ensure_ascii=True when stdout is strict ASCII (LC_ALL=C).
    import pact_harness.engine as engine_mod

    class _FakeSurrogateEnvelope:
        def to_dict(self) -> dict[str, Any]:
            return {
                "v": 1,
                "k_\ud800": "bad \ud800 — café",
                "nested": ["item \udfff", ("tup \ud83d",)],
            }

    with monkeypatch.context() as mp_ev:
        mp_ev.setattr(engine_mod, "evaluate", lambda *_a, **_kw: _FakeSurrogateEnvelope())
        mp_ev.setattr("sys.stdin", io.StringIO(json.dumps(dsh_event(tmp_path).to_dict())))
        rc_utf8 = cli.main(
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
        out_utf8 = capsys.readouterr().out
        assert rc_utf8 == 0
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in out_utf8)
        doc_utf8 = json.loads(out_utf8)
        assert doc_utf8["k_\ufffd"] == "bad \ufffd — café"
        assert doc_utf8["nested"] == ["item \ufffd", ["tup \ufffd"]]

        ascii_buf = io.BytesIO()
        ascii_stdout = io.TextIOWrapper(ascii_buf, encoding="ascii", errors="strict")
        mp_ev.setattr("sys.stdin", io.StringIO(json.dumps(dsh_event(tmp_path).to_dict())))
        mp_ev.setattr(sys, "stdout", ascii_stdout)
        rc_ascii = cli.main(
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
        ascii_stdout.flush()
        assert rc_ascii == 0
        raw_ascii = ascii_buf.getvalue().decode("ascii")
        assert "\\ud800" not in raw_ascii and "\\udfff" not in raw_ascii and "\\ud83d" not in raw_ascii
        doc_ascii = json.loads(raw_ascii)
        assert doc_ascii["k_\ufffd"] == "bad \ufffd — café"
        assert doc_ascii["nested"] == ["item \ufffd", ["tup \ufffd"]]

    # COLD-R105-N2: `pact event --adapter antigravity --plugin-root <outer_vendor_dir>`
    # normalizes via plugin_dir() to <outer_vendor_dir>/pact-plugin and succeeds.
    resolved_pr_n2 = paths.resolve_plugin_root(env={})
    assert resolved_pr_n2 is not None
    if (
        resolved_pr_n2.name == "pact-plugin"
        and not (resolved_pr_n2.parent / "hooks" / "hooks.json").exists()
        and (resolved_pr_n2.parent / "pact-plugin" / "hooks" / "hooks.json").is_file()
    ):
        outer_vendor_n2 = resolved_pr_n2.parent
    else:
        outer_vendor_n2 = tmp_path / "r105-outer-vendor"
        outer_vendor_n2.mkdir()
        (outer_vendor_n2 / "pact-plugin").symlink_to(resolved_pr_n2, target_is_directory=True)
    ag_event_n2 = EventV1(
        id="evt-r105-n2",
        at="2026-12-26T00:00:00Z",
        kind="tool.pre",
        adapter="antigravity",
        session=SessionRef(id="sess-r105-n2", cwd=str(tmp_path), project_dir=str(tmp_path)),
        actor=ActorRef(role="lead", name="lead", type="pact-orchestrator"),
        tool=ToolRef(canonical="Edit", native="edit_file", input={"file_path": str(tmp_path / "a.py")}),
    )
    with monkeypatch.context() as mp_n2:
        mp_n2.setattr("sys.stdin", io.StringIO(json.dumps(ag_event_n2.to_dict())))
        rc_n2 = cli.main(
            [
                "event",
                "--adapter",
                "antigravity",
                "--plugin-root",
                str(outer_vendor_n2),
                "--state-root",
                str(tmp_path / "state-r105-n2"),
                "--python",
                sys.executable,
            ]
        )
        cap_n2 = capsys.readouterr()
    assert rc_n2 == cli.EXIT_OK, cap_n2
    payload_n2 = json.loads(cap_n2.out)
    assert payload_n2["meta"]["adapter"] == "antigravity", payload_n2
    assert payload_n2["directives"], payload_n2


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

    # R106-TEST-B5 (B55a, B55b): install/uninstall kimi-code catch ValueError on malformed PACT_HOME.
    with monkeypatch.context() as mp_b55:
        mp_b55.setenv("PACT_HOME", "/tmp/bad\npath")
        rc_b55a = cli.main(["install", "kimi-code", "--adapter-root", str(source)])
        cap_b55a = capsys.readouterr()
        assert rc_b55a == cli.EXIT_PROBLEM, cap_b55a
        assert cap_b55a.err.startswith("pact: "), cap_b55a
        assert "PACT_HOME" in cap_b55a.err, cap_b55a
        assert "Traceback" not in cap_b55a.err, cap_b55a

        rc_b55b = cli.main(["uninstall", "kimi-code"])
        cap_b55b = capsys.readouterr()
        assert rc_b55b == cli.EXIT_PROBLEM, cap_b55b
        assert cap_b55b.err.startswith("pact: "), cap_b55b
        assert "PACT_HOME" in cap_b55b.err, cap_b55b
        assert "Traceback" not in cap_b55b.err, cap_b55b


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

    # R106-TEST-B5 (B53): doctor --adapter kimi-code --json catches ValueError from resolve_kimi_code_home().
    with monkeypatch.context() as mp_b53:
        mp_b53.setenv("KIMI_CODE_HOME", "/tmp/bad\npath")
        rc_b53 = cli.main(["doctor", "--adapter", "kimi-code", "--json"])
        cap_b53 = capsys.readouterr()
    assert rc_b53 == cli.EXIT_PROBLEM, cap_b53
    assert "Traceback" not in cap_b53.err, cap_b53.err
    payload_b53 = json.loads(cap_b53.out)
    assert any(
        err.startswith("invalid_kimi_code_home:") for err in payload_b53["errors"]
    ), payload_b53["errors"]


def test_doctor_antigravity_rejects_corrupt_oversized_and_non_dict_activation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """F-11: corrupt, non-UTF-8, oversized (>64 KiB), and non-dict activation JSON fail doctor with exit 1."""
    home = tmp_path / "home"
    state = tmp_path / "state"
    agy_config = tmp_path / "agy-config"
    for directory in (home, state, agy_config):
        directory.mkdir(parents=True)
    for marker in (
        "PACT_ADAPTER",
        "DSH_SESSION_ID",
        "DSH_PROFILE",
        "ANTIGRAVITY_APP_DATA_DIR",
        "ANTIGRAVITY_SESSION_ID",
        "ANTIGRAVITY_CONVERSATION_ID",
        "ANTIGRAVITY_AGENT",
        "ANTIGRAVITY_PLUGIN_ROOT",
        "AGY_SESSION_ID",
        "CLAUDE_CONFIG_DIR",
        "CLAUDE_PLUGIN_ROOT",
        "KIMI_CODE_HOME",
        "KIMI_PLUGIN_ROOT",
        "PACT_TEST_MEMORY_DIR",
    ):
        monkeypatch.delenv(marker, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setenv("ANTIGRAVITY_CONFIG_DIR", str(agy_config))
    monkeypatch.setenv("PACT_GH", str(tmp_path / "missing-gh"))

    # Missing activation file is clean (fresh install before first session).
    code_missing = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    payload_missing = json.loads(capsys.readouterr().out)
    assert code_missing == 0, payload_missing["errors"]
    assert payload_missing["activation"] is None
    assert payload_missing["activation_error"] is None

    act_path = state / "pact-harness" / "antigravity-activation.json"
    act_path.parent.mkdir(parents=True, exist_ok=True)

    cases = (
        (b"{corrupt-json", "antigravity_activation_corrupt"),
        (b"\xff\xfe\xfd", "antigravity_activation_corrupt"),
        (
            json.dumps({"mode": "shadow", "pad": "x" * 70000}).encode("utf-8"),
            "antigravity_activation_oversized",
        ),
        (b"[1, 2, 3]", "antigravity_activation_invalid_shape"),
    )
    for raw_bytes, expected_prefix in cases:
        act_path.write_bytes(raw_bytes)
        code = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        payload = json.loads(capsys.readouterr().out)
        assert code == cli.EXIT_PROBLEM, (expected_prefix, payload["errors"])
        assert payload["activation"] is None
        assert payload["activation_error"] is not None
        assert any(
            err.startswith(expected_prefix) for err in payload["errors"]
        ), (expected_prefix, payload["errors"])

    # COLD-R107-S2: <state_root>/pact-harness ownership, 0o7000 special bits, and 0o022
    # group/world-writable checks refuse forged antigravity-activation.json while allowing legacy 0o755.
    forged_activation = json.dumps(
        {
            "schemaVersion": 1,
            "adapter": "antigravity",
            "mode": "enforce",
            "defaultRole": "lead",
            "activatedAt": "2026-12-26T00:00:00Z",
        }
    ).encode("utf-8")
    act_path.write_bytes(forged_activation)
    act_path.chmod(0o600)
    harness_dir = act_path.parent
    import stat as _act_stat_mod

    from pact_harness import cli_antigravity as _cli_ag_mod

    real_fstat = os.fstat
    try:
        for unsafe_label, unsafe_mode in (
            ("mode_0777", 0o777),
            ("mode_0775", 0o775),
            ("mode_0770", 0o770),
            ("mode_0757", 0o757),
            ("mode_2700_sgid", 0o2700),
            ("mode_1700_sticky", 0o1700),
        ):
            harness_dir.chmod(unsafe_mode)
            if (unsafe_mode & 0o7000) != 0 and (
                _act_stat_mod.S_IMODE(os.stat(harness_dir).st_mode) & 0o7000
            ) == 0:
                # R108-TEST-N1: some OS/tmpfs mounts (e.g. macOS /tmp) strip SGID on chmod;
                # mocked fstat below unconditionally covers all 3 special bits (0o4000/0o2000/0o1000).
                continue
            code_u = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            payload_u = json.loads(capsys.readouterr().out)
            assert code_u == cli.EXIT_PROBLEM, (unsafe_label, payload_u["errors"])
            assert payload_u["activation"] is None, (unsafe_label, payload_u["activation"])
            assert payload_u["activation_error"] is not None, unsafe_label
            assert any(
                err.startswith("antigravity_activation_unsafe_dir:")
                for err in payload_u["errors"]
            ), (unsafe_label, payload_u["errors"])

        # R108-TEST-B3 (CAG-06) + R108-TEST-N1: mocked os.fstat unconditionally covers ALL 3
        # special bits (0o4000 SUID, 0o2000 SGID, 0o1000 sticky) on <state_root>/pact-harness.
        harness_dir.chmod(0o700)
        real_dir_st = os.stat(harness_dir)
        for sp_bit in (0o4000, 0o2000, 0o1000):
            def _dir_special_fstat(fd: int, _bit: int = sp_bit) -> os.stat_result:
                st = real_fstat(fd)
                if st.st_ino == real_dir_st.st_ino and st.st_dev == real_dir_st.st_dev:
                    fields = list(st)
                    fields[0] = _act_stat_mod.S_IFDIR | _bit | 0o700
                    return os.stat_result(fields)
                return st

            with monkeypatch.context() as mp_dsp:
                mp_dsp.setattr(_cli_ag_mod.os, "fstat", _dir_special_fstat)
                code_dsp = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                payload_dsp = json.loads(capsys.readouterr().out)
            assert code_dsp == cli.EXIT_PROBLEM, (oct(sp_bit), payload_dsp["errors"])
            assert payload_dsp["activation"] is None, (oct(sp_bit), payload_dsp["activation"])
            assert payload_dsp["activation_error"] is not None, oct(sp_bit)
            assert any(
                err.startswith("antigravity_activation_unsafe_dir:")
                and "special mode bits" in err
                for err in payload_dsp["errors"]
            ), (oct(sp_bit), payload_dsp["errors"])

        # Mocked foreign st_uid on <state_root>/pact-harness dir_fd -> rejected without parsing activation.
        def _foreign_uid_fstat(fd: int) -> os.stat_result:
            st = real_fstat(fd)
            if st.st_ino == real_dir_st.st_ino and st.st_dev == real_dir_st.st_dev:
                fields = list(st)
                fields[4] = os.geteuid() + 1
                return os.stat_result(fields)
            return st

        with monkeypatch.context() as mp_uid:
            mp_uid.setattr(_cli_ag_mod.os, "fstat", _foreign_uid_fstat)
            code_uid = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            payload_uid = json.loads(capsys.readouterr().out)
        assert code_uid == cli.EXIT_PROBLEM, payload_uid["errors"]
        assert payload_uid["activation"] is None, payload_uid["activation"]
        assert payload_uid["activation_error"] is not None
        assert any(
            err.startswith("antigravity_activation_unsafe_dir:") and "uid" in err
            for err in payload_uid["errors"]
        ), payload_uid["errors"]

        # R108-ARCH-S2 / R108-SEC-M2 / R108-COD-S2: antigravity-activation.json itself enforces
        # same-UID, zero 0o7000 special bits, and zero 0o022 group/world-writable bits while allowing 0o600/0o644.
        for bad_f_lbl, bad_f_mode in (
            ("file_0666", 0o666),
            ("file_0664", 0o664),
            ("file_0646", 0o646),
            ("file_0620", 0o620),
            ("file_0602", 0o602),
        ):
            act_path.chmod(bad_f_mode)
            code_bf = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            payload_bf = json.loads(capsys.readouterr().out)
            assert code_bf == cli.EXIT_PROBLEM, (bad_f_lbl, payload_bf["errors"])
            assert payload_bf["activation"] is None, (bad_f_lbl, payload_bf["activation"])
            assert payload_bf["activation_error"] is not None, bad_f_lbl
            assert any(
                err.startswith("antigravity_activation_unsafe_file:")
                and "group/world-writable" in err
                for err in payload_bf["errors"]
            ), (bad_f_lbl, payload_bf["errors"])

        act_path.chmod(0o600)
        real_act_st = os.stat(act_path)

        def _foreign_uid_act_fstat(fd: int) -> os.stat_result:
            st = real_fstat(fd)
            if st.st_ino == real_act_st.st_ino and st.st_dev == real_act_st.st_dev:
                fields = list(st)
                fields[4] = os.geteuid() + 1
                return os.stat_result(fields)
            return st

        with monkeypatch.context() as mp_act_uid:
            mp_act_uid.setattr(_cli_ag_mod.os, "fstat", _foreign_uid_act_fstat)
            code_auid = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            payload_auid = json.loads(capsys.readouterr().out)
        assert code_auid == cli.EXIT_PROBLEM, payload_auid["errors"]
        assert payload_auid["activation"] is None, payload_auid["activation"]
        assert payload_auid["activation_error"] is not None
        assert any(
            err.startswith("antigravity_activation_unsafe_file:") and "uid" in err
            for err in payload_auid["errors"]
        ), payload_auid["errors"]

        for f_sp_bit in (0o4000, 0o2000, 0o1000):
            def _act_special_fstat(fd: int, _bit: int = f_sp_bit) -> os.stat_result:
                st = real_fstat(fd)
                if st.st_ino == real_act_st.st_ino and st.st_dev == real_act_st.st_dev:
                    fields = list(st)
                    fields[0] = _act_stat_mod.S_IFREG | _bit | 0o600
                    return os.stat_result(fields)
                return st

            with monkeypatch.context() as mp_act_sp:
                mp_act_sp.setattr(_cli_ag_mod.os, "fstat", _act_special_fstat)
                code_asp = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                payload_asp = json.loads(capsys.readouterr().out)
            assert code_asp == cli.EXIT_PROBLEM, (oct(f_sp_bit), payload_asp["errors"])
            assert payload_asp["activation"] is None, (oct(f_sp_bit), payload_asp["activation"])
            assert payload_asp["activation_error"] is not None, oct(f_sp_bit)
            assert any(
                err.startswith("antigravity_activation_unsafe_file:")
                and ("sticky" in err or "special mode bits" in err)
                for err in payload_asp["errors"]
            ), (oct(f_sp_bit), payload_asp["errors"])

        # Positive contrasts: legacy 0o755 & private 0o700 dir with 0o600 & 0o644 activation file pass.
        for ok_label, ok_dir_mode, ok_file_mode in (
            ("legacy_0755_0644", 0o755, 0o644),
            ("private_0700_0600", 0o700, 0o600),
            ("private_0700_0644", 0o700, 0o644),
        ):
            harness_dir.chmod(ok_dir_mode)
            act_path.chmod(ok_file_mode)
            code_ok = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            payload_ok = json.loads(capsys.readouterr().out)
            assert code_ok == cli.EXIT_OK, (ok_label, payload_ok["errors"])
            assert payload_ok["errors"] == [], (ok_label, payload_ok["errors"])
            assert payload_ok["activation"] is not None, ok_label
            assert payload_ok["activation"]["mode"] == "enforce", (ok_label, payload_ok["activation"])
            assert payload_ok["activation_error"] is None, ok_label
    finally:
        act_path.chmod(0o600)
        harness_dir.chmod(0o700)


def test_cli_install_antigravity_forwards_state_root_python_workspace_and_venv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """REM-17 + COLD-N2: CLI install forwards --state-root/--python, validates relative --state-root before --venv, and never forwards memory-CLI venv python into hooks/MCP."""
    home = tmp_path / "home"
    agy_home = tmp_path / "agy-home"
    custom_state = tmp_path / "custom-state"
    workspace_dir = tmp_path / "workspace-repo"
    for directory in (home, agy_home, custom_state, workspace_dir):
        directory.mkdir(parents=True)
    for var in list(os.environ):
        if var == "PACT_GH":
            continue
        if var.startswith(("AGY_", "ANTIGRAVITY_", "DSH_", "CLAUDE_", "KIMI_", "PACT_")):
            monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PACT_HOME", str(tmp_path / "env-state"))
    monkeypatch.setenv("ANTIGRAVITY_CONFIG_DIR", str(agy_home))
    monkeypatch.setenv("PACT_GH", str(tmp_path / "missing-gh"))
    monkeypatch.setenv("PACT_ANTIGRAVITY_WARM", "0")

    custom_py_dir = tmp_path / "custom-bin"
    custom_py_dir.mkdir()
    custom_python_path = custom_py_dir / "python3.12"
    custom_python_path.symlink_to(sys.executable)
    custom_python = str(custom_python_path)
    code_global = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(agy_home),
            "--state-root",
            str(custom_state),
            "--python",
            custom_python,
            "--json",
        ]
    )
    assert code_global == cli.EXIT_OK
    global_res = json.loads(capsys.readouterr().out)
    global_cfg = json.loads(Path(global_res["config_path"]).read_text(encoding="utf-8"))
    assert global_cfg["stateRoot"] == str(custom_state)
    assert global_cfg["python"] == custom_python
    global_mcp = json.loads(Path(global_res["mcp_config_path"]).read_text(encoding="utf-8"))
    assert global_mcp["mcpServers"]["pact"]["command"] == custom_python
    assert global_mcp["mcpServers"]["pact"]["env"]["PACT_HOME"] == str(custom_state)

    # Workspace install forwards explicit --python cleanly.
    ws_py_dir = tmp_path / "ws-bin"
    ws_py_dir.mkdir()
    ws_python_path = ws_py_dir / "python3.12"
    ws_python_path.symlink_to(sys.executable)
    ws_python = str(ws_python_path)
    code_ws = cli.main(
        [
            "install",
            "antigravity",
            "--scope",
            "workspace",
            "--target",
            str(workspace_dir),
            "--python",
            ws_python,
            "--json",
        ]
    )
    assert code_ws == cli.EXIT_OK
    ws_res = json.loads(capsys.readouterr().out)
    ws_cfg = json.loads(Path(ws_res["config_path"]).read_text(encoding="utf-8"))
    assert ws_cfg["python"] == ws_python

    # COLD-N2: --state-root with '..' or '.' segments fails BEFORE ensure_venv runs.
    monkeypatch.chdir(tmp_path)
    bad_rel_code = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(agy_home),
            "--state-root",
            "../bad-state",
            "--venv",
            "--json",
        ]
    )
    assert bad_rel_code == cli.EXIT_PROBLEM
    assert not (tmp_path.parent / "bad-state" / "venv").exists()
    capsys.readouterr()

    # COLD-N2 / R45-C-N1: relative --state-root fails pre-flight BEFORE ensure_venv runs
    # (uniform with pact doctor --state-root, pact antigravity hook, and pact-config.json).
    ws_venv_repo = tmp_path / "ws-venv-repo"
    ws_venv_repo.mkdir()
    code_ws_rel = cli.main(
        [
            "install",
            "antigravity",
            "--scope",
            "workspace",
            "--target",
            str(ws_venv_repo),
            "--state-root",
            "rel-ws-state",
            "--venv",
            "--json",
        ]
    )
    cap_ws_rel = capsys.readouterr()
    assert code_ws_rel == cli.EXIT_PROBLEM, cap_ws_rel
    assert "absolute" in cap_ws_rel.err.lower(), cap_ws_rel.err
    assert not (tmp_path / "rel-ws-state" / "venv").exists()
    assert not (ws_venv_repo / ".agents").exists()

    # COLD-N2 / R45-C-N1: real non-mocked workspace install with --venv + absolute --state-root:
    # creates real venv under abs-ws-state/venv, keeps portable python="python3", and runs hook cleanly.
    expected_ws_state = tmp_path / "abs-ws-state"
    code_ws_venv = cli.main(
        [
            "install",
            "antigravity",
            "--scope",
            "workspace",
            "--target",
            str(ws_venv_repo),
            "--state-root",
            str(expected_ws_state),
            "--venv",
            "--json",
        ]
    )
    assert code_ws_venv == cli.EXIT_OK
    ws_venv_res = json.loads(capsys.readouterr().out)
    assert (expected_ws_state / "venv").is_dir()
    ws_venv_cfg = json.loads(Path(ws_venv_res["config_path"]).read_text(encoding="utf-8"))
    assert ws_venv_cfg["python"] == "python3"
    assert ws_venv_cfg["stateRoot"] == str(expected_ws_state)

    # Execute the generated workspace scripts/pact-hook.py against a real PreToolUse frame.
    src_root = str(Path(__file__).resolve().parents[1] / "src")
    hook_env = {
        "HOME": str(home),
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": src_root,
        "PACT_HOME": str(expected_ws_state),
        "PACT_ANTIGRAVITY_WARM": "0",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    pre_frame = json.dumps(
        {
            "hookEventName": "PreToolUse",
            "conversationId": "conv-ws-venv",
            "rootConversationId": "conv-ws-venv",
            "cwd": str(ws_venv_repo),
            "workspacePaths": [str(ws_venv_repo)],
            "toolCall": {
                "id": "call-ws-1",
                "name": "read_file",
                "args": {"Path": str(ws_venv_repo / "README.md")},
            },
        }
    )
    ws_hook_run = subprocess.run(
        [sys.executable, "-P", "./scripts/pact-hook.py", "--event", "PreToolUse"],
        input=pre_frame,
        cwd=ws_venv_res["plugin_dir"],
        env=hook_env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert ws_hook_run.returncode == 0, ws_hook_run.stderr
    assert "No module named" not in ws_hook_run.stderr
    ws_hook_out = json.loads(ws_hook_run.stdout)
    assert ws_hook_out.get("decision") != "deny", ws_hook_out

    # COLD-N2: real non-mocked global install with --venv --state-root preserves sys.executable
    # (NOT memory-CLI venv python), runs generated hook cleanly, and passes live doctor MCP probe!
    global_venv_state = tmp_path / "global-venv-state"
    global_venv_state.mkdir()
    agy_venv_home = tmp_path / "agy-venv-home"
    agy_venv_home.mkdir()
    monkeypatch.setenv("ANTIGRAVITY_CONFIG_DIR", str(agy_venv_home))
    code_global_venv = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(agy_venv_home),
            "--state-root",
            str(global_venv_state),
            "--venv",
            "--json",
        ]
    )
    assert code_global_venv == cli.EXIT_OK
    global_venv_res = json.loads(capsys.readouterr().out)
    assert (global_venv_state / "venv").is_dir()
    global_venv_cfg = json.loads(
        Path(global_venv_res["config_path"]).read_text(encoding="utf-8")
    )
    assert global_venv_cfg["python"] == sys.executable
    assert str(global_venv_state / "venv") not in global_venv_cfg["python"]
    assert global_venv_cfg["stateRoot"] == str(global_venv_state)

    global_hook_run = subprocess.run(
        [global_venv_cfg["python"], "-P", "./scripts/pact-hook.py", "--event", "PreToolUse"],
        input=pre_frame,
        cwd=global_venv_res["plugin_dir"],
        env={
            "HOME": str(home),
            "PATH": os.environ.get("PATH", ""),
            "PACT_ANTIGRAVITY_WARM": "0",
            "PYTHONDONTWRITEBYTECODE": "1",
        },
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert global_hook_run.returncode == 0, global_hook_run.stderr
    assert "No module named" not in global_hook_run.stderr
    global_hook_out = json.loads(global_hook_run.stdout)
    assert global_hook_out.get("decision") != "deny", global_hook_out

    code_doc = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_payload = json.loads(capsys.readouterr().out)
    assert code_doc == cli.EXIT_OK, doc_payload["errors"]
    assert doc_payload["antigravity_plugin"]["mcp_probe"]["ok"] is True
    assert len(doc_payload["antigravity_plugin"]["mcp_probe"]["tools"]) == 19


def test_r61_cli_install_antigravity_tilde_python_and_invalid_python_preflight(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """R61-C-S1 + R61-Cold-N1: CLI --python ~/myvenv/bin/python3 expands ~ across artifacts, executes PreToolUse hook & doctor, and rejects invalid --python before ensure_venv()."""
    home = tmp_path / "home-r61"
    r61_agy = tmp_path / "agy-r61-cli"
    r61_state = tmp_path / "state-r61-cli"
    for directory in (home, r61_agy, r61_state):
        directory.mkdir(parents=True)
    for var in list(os.environ):
        if var == "PACT_GH":
            continue
        if var.startswith(("AGY_", "ANTIGRAVITY_", "DSH_", "CLAUDE_", "KIMI_", "PACT_")):
            monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ANTIGRAVITY_CONFIG_DIR", str(r61_agy))
    monkeypatch.setenv("PACT_GH", str(tmp_path / "missing-gh"))
    monkeypatch.setenv("PACT_ANTIGRAVITY_WARM", "0")

    r61_venv_root = home / "myvenv"
    r61_venv_py = r61_venv_root / "bin" / "python3"
    r61_venv_py.parent.mkdir(parents=True)
    r61_venv_py.symlink_to(sys.executable)
    (r61_venv_root / "pyvenv.cfg").write_text(
        f"home = {Path(sys.executable).resolve().parent}\ninclude-system-site-packages = true\n",
        encoding="utf-8",
    )
    code_tilde = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(r61_agy),
            "--state-root",
            str(r61_state),
            "--python",
            "~/myvenv/bin/python3",
            "--json",
        ]
    )
    assert code_tilde == cli.EXIT_OK
    tilde_res = json.loads(capsys.readouterr().out)
    tilde_plugin_dir = Path(tilde_res["plugin_dir"])
    tilde_cfg = json.loads(Path(tilde_res["config_path"]).read_text(encoding="utf-8"))
    tilde_mcp = json.loads(Path(tilde_res["mcp_config_path"]).read_text(encoding="utf-8"))
    tilde_hooks = json.loads(Path(tilde_res["hooks_path"]).read_text(encoding="utf-8"))
    assert tilde_cfg["python"] == str(r61_venv_py)
    assert tilde_mcp["mcpServers"]["pact"]["command"] == str(r61_venv_py)
    pretool_cmd = tilde_hooks["pact-harness"]["PreToolUse"][0]["hooks"][0]["command"]
    assert shlex.split(pretool_cmd)[0] == str(r61_venv_py)
    assert "~/" not in pretool_cmd

    src_root = str(Path(__file__).resolve().parents[1] / "src")
    extra_py_paths = [src_root, *(p for p in sys.path if p and "site-packages" in p)]
    sub_env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(home),
        "ANTIGRAVITY_CONFIG_DIR": str(r61_agy),
        "PACT_HOME": str(r61_state),
        "PACT_ANTIGRAVITY_WARM": "0",
        "PACT_GH": str(tmp_path / "missing-gh"),
        "PYTHONPATH": os.pathsep.join(extra_py_paths),
    }
    hook_stdin = json.dumps(
        {
            "hookEventName": "PreToolUse",
            "conversationId": "conv-r61-cli",
            "toolCall": {"name": "read_file", "args": {"Path": "/tmp/x"}},
        }
    )
    hook_proc = subprocess.run(
        ["/bin/sh", "-c", pretool_cmd],
        input=hook_stdin,
        capture_output=True,
        text=True,
        cwd=str(tilde_plugin_dir),
        env=sub_env,
        timeout=20,
    )
    assert hook_proc.returncode == 0, hook_proc.stderr
    assert json.loads(hook_proc.stdout.strip()) == {"decision": "allow"}

    doc_text_proc = subprocess.run(
        [str(r61_venv_py), "-P", "-m", "pact_harness", "doctor", "--adapter", "antigravity"],
        capture_output=True,
        text=True,
        env=sub_env,
        timeout=30,
    )
    assert doc_text_proc.returncode == 0, (doc_text_proc.stdout, doc_text_proc.stderr)
    assert "(global mode source: pact-config.json)" in doc_text_proc.stdout
    assert "(global mode source: profile)" not in doc_text_proc.stdout

    doc_json_proc = subprocess.run(
        [
            str(r61_venv_py),
            "-P",
            "-m",
            "pact_harness",
            "doctor",
            "--adapter",
            "antigravity",
            "--json",
        ],
        capture_output=True,
        text=True,
        env=sub_env,
        timeout=30,
    )
    assert doc_json_proc.returncode == 0, (doc_json_proc.stdout, doc_json_proc.stderr)
    doc_payload = json.loads(doc_json_proc.stdout)
    assert doc_payload["errors"] == [], doc_payload["errors"]
    assert doc_payload["gates"]["source"] == "profile"

    # Invalid --python values fail preflight BEFORE ensure_venv() creates <state_root>/venv
    sh_link_dir = tmp_path / "cli-r61-sh-link"
    sh_link_dir.mkdir()
    sh_link_py = sh_link_dir / "python3"
    sh_link_py.symlink_to("/bin/sh")
    bad_venv_state = tmp_path / "state-r61-bad-py"
    bad_venv_state.mkdir()
    for bad_py_arg in (
        "./myvenv/bin/python3",
        "../python3",
        "myvenv/bin/python3",
        "/bin/sh",
        "~/missing/python3",
        "python999",
        str(sh_link_py),
    ):
        rc_bad = cli.main(
            [
                "install",
                "antigravity",
                "--antigravity-home",
                str(r61_agy),
                "--state-root",
                str(bad_venv_state),
                "--venv",
                "--python",
                bad_py_arg,
                "--json",
            ]
        )
        cap_bad = capsys.readouterr()
        assert rc_bad == cli.EXIT_PROBLEM, (bad_py_arg, cap_bad)
        assert not (bad_venv_state / "venv").exists(), bad_py_arg


def _setup_r62_cli_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    home_name: str = "home-r62",
    agy_dir: Path | None = None,
) -> Path:
    """Isolate HOME and PACT/Antigravity env vars with warm disabled and missing gh."""
    home = tmp_path / home_name
    home.mkdir(parents=True, exist_ok=True)
    for var in list(os.environ):
        if var == "PACT_GH":
            continue
        if var.startswith(("AGY_", "ANTIGRAVITY_", "DSH_", "CLAUDE_", "KIMI_", "PACT_")):
            monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(home))
    if agy_dir is not None:
        monkeypatch.setenv("ANTIGRAVITY_CONFIG_DIR", str(agy_dir))
    monkeypatch.setenv("PACT_GH", str(tmp_path / "missing-gh"))
    monkeypatch.setenv("PACT_ANTIGRAVITY_WARM", "0")
    return home


def _install_r88_antigravity_fixture(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    *,
    prefix: str = "r88",
    pinned_state: bool = True,
) -> tuple[Path, Path | None, dict[str, Any], Path, dict[str, Any]]:
    """Install an isolated no-skills Antigravity plugin and return paths + parsed config."""
    agy_dir = tmp_path / f"{prefix}-agy-doc"
    agy_dir.mkdir(parents=True, exist_ok=True)
    argv = [
        "install",
        "antigravity",
        "--antigravity-home",
        str(agy_dir),
    ]
    state_dir: Path | None = None
    if pinned_state:
        state_dir = tmp_path / f"{prefix}-state-doc"
        state_dir.mkdir(parents=True, exist_ok=True)
        argv.extend(["--state-root", str(state_dir)])
    argv.extend(["--no-skills", "--json"])
    rc = cli.main(argv)
    assert rc == cli.EXIT_OK
    inst_res = json.loads(capsys.readouterr().out)
    cfg_path = Path(inst_res["config_path"])
    orig_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    return agy_dir, state_dir, inst_res, cfg_path, orig_cfg


def test_r62_cli_install_antigravity_repairs_broken_preserved_python_and_state_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """R62-C-S2 + R62-S2: tampered preserved python fails before ensure_venv(), explicit --python / --state-root repairs broken preserved config without --reset while preserving mode/role and trailing spaces."""
    r62_agy = tmp_path / "agy-r62-cli"
    r62_state = tmp_path / "state-r62-cli"
    bad_venv_state = tmp_path / "state-r62-bad-py"
    for directory in (r62_agy, r62_state, bad_venv_state):
        directory.mkdir(parents=True)
    _setup_r62_cli_env(tmp_path, monkeypatch, home_name="home-r62", agy_dir=r62_agy)

    rc_init = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(r62_agy),
            "--state-root",
            str(r62_state),
            "--json",
        ]
    )
    assert rc_init == cli.EXIT_OK
    init_res = json.loads(capsys.readouterr().out)
    init_cfg = json.loads(Path(init_res["config_path"]).read_text(encoding="utf-8"))

    # Tampered preserved pact-config.json["python"] fails preflight BEFORE ensure_venv().
    for bad_preserved_py in ("~/missing/python3", "./rel/python3", "/bin/sh"):
        tampered_cfg = dict(init_cfg)
        tampered_cfg["mode"] = "enforce"
        tampered_cfg["defaultRole"] = "lead"
        tampered_cfg["python"] = bad_preserved_py
        Path(init_res["config_path"]).write_text(
            json.dumps(tampered_cfg, indent=2) + "\n", encoding="utf-8"
        )
        rc_tampered = cli.main(
            [
                "install",
                "antigravity",
                "--antigravity-home",
                str(r62_agy),
                "--state-root",
                str(bad_venv_state),
                "--venv",
                "--json",
            ]
        )
        cap_tampered = capsys.readouterr()
        assert rc_tampered == cli.EXIT_PROBLEM, (bad_preserved_py, cap_tampered)
        assert "--reset" in cap_tampered.err, cap_tampered.err
        assert not (bad_venv_state / "venv").exists(), bad_preserved_py

    # Repair tampered/deleted preserved python via explicit --python + --venv WITHOUT --reset
    r62_repair_venv_state = tmp_path / "r62-repair-venv-state"
    r62_repair_venv_state.mkdir()
    rc_repair_py = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(r62_agy),
            "--state-root",
            str(r62_repair_venv_state),
            "--python",
            sys.executable,
            "--venv",
            "--json",
        ]
    )
    cap_repair_py = capsys.readouterr()
    assert rc_repair_py == cli.EXIT_OK, cap_repair_py
    repaired_py_cfg = json.loads(Path(init_res["config_path"]).read_text(encoding="utf-8"))
    assert repaired_py_cfg["python"] == sys.executable
    assert repaired_py_cfg["mode"] == "enforce"
    assert repaired_py_cfg["defaultRole"] == "lead"
    assert (r62_repair_venv_state / "venv").is_dir()

    # Repair symlinked preserved stateRoot via explicit --state-root with trailing space WITHOUT --reset
    sym_broken_sr = tmp_path / "r62-broken-sr-link"
    sym_broken_sr.symlink_to(r62_repair_venv_state, target_is_directory=True)
    repaired_py_cfg["stateRoot"] = str(sym_broken_sr)
    Path(init_res["config_path"]).write_text(
        json.dumps(repaired_py_cfg, indent=2) + "\n", encoding="utf-8"
    )
    trailing_clean_sr = tmp_path / "r62-cli-state space "
    trailing_clean_sr.mkdir()
    rc_repair_sr = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(r62_agy),
            "--state-root",
            str(trailing_clean_sr),
            "--json",
        ]
    )
    cap_repair_sr = capsys.readouterr()
    assert rc_repair_sr == cli.EXIT_OK, cap_repair_sr
    repaired_sr_cfg = json.loads(Path(init_res["config_path"]).read_text(encoding="utf-8"))
    repaired_sr_mcp = json.loads(Path(init_res["mcp_config_path"]).read_text(encoding="utf-8"))
    assert repaired_sr_cfg["stateRoot"] == str(trailing_clean_sr)
    assert repaired_sr_mcp["mcpServers"]["pact"]["env"]["PACT_HOME"] == str(trailing_clean_sr)
    assert repaired_sr_cfg["mode"] == "enforce"
    assert repaired_sr_cfg["defaultRole"] == "lead"

    # R91-SEC-B1 / COLD-R93-B2 Scenario 2: legitimate POSIX trailing-space stateRoot passes
    # pact doctor cleanly both via pact-config.json AND via explicit --state-root with 0 warnings.
    for doc_argv in (
        ["doctor", "--adapter", "antigravity", "--json"],
        ["doctor", "--adapter", "antigravity", "--state-root", str(trailing_clean_sr), "--json"],
    ):
        rc_trailing_doc = cli.main(doc_argv)
        cap_trailing_doc = capsys.readouterr()
        assert rc_trailing_doc == cli.EXIT_OK, (doc_argv, cap_trailing_doc)
        doc_trailing = json.loads(cap_trailing_doc.out)
        assert doc_trailing["errors"] == [], (doc_argv, doc_trailing["errors"])
        assert doc_trailing["antigravity_plugin"]["warnings"] == [], (
            doc_argv,
            doc_trailing["antigravity_plugin"]["warnings"],
        )
        assert not any(
            w.startswith("antigravity_mcp_") for w in doc_trailing["warnings"]
        ), (doc_argv, doc_trailing["warnings"])

    rc_reset = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(r62_agy),
            "--reset",
            "--json",
        ]
    )
    assert rc_reset == cli.EXIT_OK, capsys.readouterr()
    capsys.readouterr()


def test_r88_r89_doctor_validates_config_python_uid0_nonexec_and_relative_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """COLD-R88-B1, COLD-R89-S1, COLD-R89-S3: doctor validates pact-config.json python, UID-0 0o644 non-exec across hooks/MCP/config, and CWD-relative PATH."""
    _setup_r62_cli_env(tmp_path, monkeypatch, home_name="home-r88")
    r88_agy, r88_state, r88_inst_res, r88_cfg_path, r88_orig_cfg = (
        _install_r88_antigravity_fixture(tmp_path, capsys, prefix="r88")
    )
    assert r88_state is not None
    assert r88_orig_cfg["python"] == sys.executable

    with monkeypatch.context() as mp_r88_doc:
        mp_r88_doc.setenv("ANTIGRAVITY_CONFIG_DIR", str(r88_agy))
        mp_r88_doc.setenv("PACT_HOME", str(r88_state))

        # Baseline valid sys.executable, explicit null, and omitted "python" key all pass with 0 errors
        for valid_label, valid_cfg in (
            ("sys_executable", dict(r88_orig_cfg)),
            ("explicit_null", {**r88_orig_cfg, "python": None}),
            ("omitted_key", {k: v for k, v in r88_orig_cfg.items() if k != "python"}),
        ):
            r88_cfg_path.write_text(json.dumps(valid_cfg, indent=2) + "\n", encoding="utf-8")
            rc_ok = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            cap_ok = capsys.readouterr()
            assert rc_ok == cli.EXIT_OK, (valid_label, cap_ok)
            doc_ok = json.loads(cap_ok.out)
            assert doc_ok["errors"] == [], (valid_label, doc_ok["errors"])

        evil_bin = tmp_path / "r88-evil-bin"
        evil_bin.mkdir()
        evil_py = evil_bin / "python3"
        evil_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        os.chmod(evil_py, 0o755)

        nonexec_bin = tmp_path / "r88-nonexec-bin"
        nonexec_bin.mkdir()
        nonexec_py = nonexec_bin / "python3"
        nonexec_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        os.chmod(nonexec_py, 0o644)

        for bad_label, bad_py_val, extra_path in (
            ("tampered_exec", str(evil_py), None),
            ("missing_venv", "/nonexistent/deleted-venv/bin/python3", None),
            ("nonexec_0644", str(nonexec_py), None),
            ("bare_untrusted_path", "python3", f"{evil_bin}{os.pathsep}{os.environ.get('PATH', '')}"),
            ("padded_whitespace", f" {sys.executable} ", None),
            ("blank_whitespace", "   ", None),
            ("empty_string", "", None),
        ):
            r88_cfg_path.write_text(
                json.dumps({**r88_orig_cfg, "python": bad_py_val}, indent=2) + "\n",
                encoding="utf-8",
            )
            with monkeypatch.context() as mp_case:
                if extra_path is not None:
                    mp_case.setenv("PATH", extra_path)
                rc_bad = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                cap_bad = capsys.readouterr()
            assert rc_bad == cli.EXIT_PROBLEM, (bad_label, cap_bad)
            doc_bad = json.loads(cap_bad.out)
            assert any(
                err.startswith("antigravity_config_invalid:") for err in doc_bad["errors"]
            ), (bad_label, doc_bad["errors"])
        r88_cfg_path.write_text(json.dumps(r88_orig_cfg, indent=2) + "\n", encoding="utf-8")

        # COLD-R89-S1: simulated macOS/BSD UID-0 os.access(..., os.X_OK) -> True on 0o644
        # regular python3 file still fails _validate_antigravity_mcp_command() and doctor
        # across hooks.json, mcp_config.json, AND pact-config.json["python"].
        from pact_harness.cli_antigravity import _validate_antigravity_mcp_command

        r88_plugin_dir = Path(r88_inst_res["plugin_dir"])
        r88_hooks_path = Path(r88_inst_res["hooks_path"])
        r88_mcp_path = Path(r88_inst_res["mcp_config_path"])
        r88_orig_hooks = json.loads(r88_hooks_path.read_text(encoding="utf-8"))
        r88_orig_mcp = json.loads(r88_mcp_path.read_text(encoding="utf-8"))
        orig_access = os.access

        def _fake_uid0_access(path: object, mode: int, *args: object, **kwargs: object) -> bool:
            if mode == os.X_OK and Path(os.fspath(path)).resolve() == nonexec_py.resolve():  # type: ignore[arg-type]
                return True
            return orig_access(path, mode, *args, **kwargs)  # type: ignore[arg-type]

        with monkeypatch.context() as mp_uid0_doc:
            mp_uid0_doc.setattr(os, "access", _fake_uid0_access)
            for cmd_lbl in ("hook command", "MCP command", "pact-config.json python"):
                res_py, err_py = _validate_antigravity_mcp_command(
                    str(nonexec_py),
                    host_path=os.environ.get("PATH"),
                    plugin_dir=r88_plugin_dir,
                    state_root=r88_state,
                    command_label=cmd_lbl,
                )
                assert res_py is None, (cmd_lbl, res_py)
                assert err_py is not None and "is missing or not executable" in err_py, (
                    cmd_lbl,
                    err_py,
                )
            try:
                # hooks.json tampered with 0o644 python3
                bad_hooks = json.loads(json.dumps(r88_orig_hooks))
                bad_hooks["pact-harness"]["PreToolUse"][0]["hooks"][0]["command"] = (
                    f"{shlex.quote(str(nonexec_py))} -P ./scripts/pact-hook.py --event PreToolUse"
                )
                r88_hooks_path.write_text(json.dumps(bad_hooks, indent=2) + "\n", encoding="utf-8")
                rc_hk = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                doc_hk = json.loads(capsys.readouterr().out)
                assert rc_hk == cli.EXIT_PROBLEM, doc_hk
                assert any(
                    err.startswith("antigravity_hooks_invalid:")
                    and "is missing or not executable" in err
                    for err in doc_hk["errors"]
                ), doc_hk["errors"]
                r88_hooks_path.write_text(
                    json.dumps(r88_orig_hooks, indent=2) + "\n", encoding="utf-8"
                )

                # mcp_config.json tampered with 0o644 python3
                bad_mcp = json.loads(json.dumps(r88_orig_mcp))
                bad_mcp["mcpServers"]["pact"]["command"] = str(nonexec_py)
                r88_mcp_path.write_text(json.dumps(bad_mcp, indent=2) + "\n", encoding="utf-8")
                rc_mcp = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                doc_mcp = json.loads(capsys.readouterr().out)
                assert rc_mcp == cli.EXIT_PROBLEM, doc_mcp
                assert any(
                    err.startswith("antigravity_mcp_command_invalid:")
                    and "is missing or not executable" in err
                    for err in doc_mcp["errors"]
                ), doc_mcp["errors"]
                r88_mcp_path.write_text(
                    json.dumps(r88_orig_mcp, indent=2) + "\n", encoding="utf-8"
                )

                # pact-config.json["python"] tampered with 0o644 python3
                r88_cfg_path.write_text(
                    json.dumps({**r88_orig_cfg, "python": str(nonexec_py)}, indent=2) + "\n",
                    encoding="utf-8",
                )
                rc_cfg_ne = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                doc_cfg_ne = json.loads(capsys.readouterr().out)
                assert rc_cfg_ne == cli.EXIT_PROBLEM, doc_cfg_ne
                assert any(
                    err.startswith("antigravity_config_invalid:") for err in doc_cfg_ne["errors"]
                ), doc_cfg_ne["errors"]
            finally:
                r88_hooks_path.write_text(
                    json.dumps(r88_orig_hooks, indent=2) + "\n", encoding="utf-8"
                )
                r88_mcp_path.write_text(
                    json.dumps(r88_orig_mcp, indent=2) + "\n", encoding="utf-8"
                )
                r88_cfg_path.write_text(
                    json.dumps(r88_orig_cfg, indent=2) + "\n", encoding="utf-8"
                )

        # COLD-R89-S3: _validate_antigravity_mcp_command() and doctor reject CWD-relative PATH matches
        r89_rel_cwd = tmp_path / "r89-s3-doc-cwd"
        r89_rel_bin = r89_rel_cwd / "relbin"
        r89_rel_bin.mkdir(parents=True)
        r89_rel_py = r89_rel_bin / "python3"
        r89_rel_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        os.chmod(r89_rel_py, 0o755)
        rel_host_path = f"relbin{os.pathsep}{os.environ.get('PATH', '')}"
        with monkeypatch.context() as mp_rel_doc:
            mp_rel_doc.chdir(r89_rel_cwd)
            res_rel, err_rel = _validate_antigravity_mcp_command(
                "python3",
                host_path=rel_host_path,
                plugin_dir=r88_plugin_dir,
                state_root=r88_state,
                command_label="pact-config.json python",
            )
            assert res_rel is None, res_rel
            assert err_rel is not None and "must be an absolute path" in err_rel, err_rel

            mp_rel_doc.setenv("PATH", rel_host_path)
            r88_cfg_path.write_text(
                json.dumps({**r88_orig_cfg, "python": "python3"}, indent=2) + "\n",
                encoding="utf-8",
            )
            try:
                rc_rel = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                doc_rel = json.loads(capsys.readouterr().out)
                assert rc_rel == cli.EXIT_PROBLEM, doc_rel
                assert any(
                    err.startswith("antigravity_config_invalid:")
                    and "must be an absolute path" in err
                    for err in doc_rel["errors"]
                ), doc_rel["errors"]
            finally:
                r88_cfg_path.write_text(
                    json.dumps(r88_orig_cfg, indent=2) + "\n", encoding="utf-8"
                )


def test_r90_r95_doctor_config_error_dedup_nbsp_and_spacing_preservation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """COLD-R90-N1, R91-SEC-N1/COLD-R91-N4, COLD-R93-S1/R94-S3, COLD-R94-N1, R95-COD-S1/SEC-S1, COLD-R95-N2: doctor config error dedup, NBSP rejection, and spacing preservation."""
    from pact_harness.cli_antigravity import _validate_antigravity_mcp_command

    _setup_r62_cli_env(tmp_path, monkeypatch, home_name="home-r90")
    r88_agy, r88_state, r88_inst_res, r88_cfg_path, r88_orig_cfg = (
        _install_r88_antigravity_fixture(tmp_path, capsys, prefix="r90")
    )
    assert r88_state is not None
    r88_plugin_dir = Path(r88_inst_res["plugin_dir"])
    with monkeypatch.context() as mp_r88_doc:
        mp_r88_doc.setenv("ANTIGRAVITY_CONFIG_DIR", str(r88_agy))
        mp_r88_doc.setenv("PACT_HOME", str(r88_state))
        # COLD-R90-N1: dual warmSocket symlink-parent + bogus mode reports BOTH errors
        # (single bogus mode emits 1 mode error), and unexpandable ~user python emits 1 error.
        r90_ws_real = tmp_path / "r90-ws-real"
        r90_ws_real.mkdir()
        r90_ws_sym_parent = tmp_path / "r90-ws-sym-parent"
        r90_ws_sym_parent.symlink_to(r90_ws_real, target_is_directory=True)
        try:
            r88_cfg_path.write_text(
                json.dumps(
                    {
                        **r88_orig_cfg,
                        "mode": "bogus",
                        "warmSocket": str(r90_ws_sym_parent / "w.sock"),
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            rc_dual = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            doc_dual = json.loads(capsys.readouterr().out)
            assert rc_dual == cli.EXIT_PROBLEM, doc_dual
            cfg_errs_dual = [
                e for e in doc_dual["errors"] if e.startswith("antigravity_config_invalid:")
            ]
            assert any("warm_socket" in e or "warmSocket" in e for e in cfg_errs_dual), cfg_errs_dual
            assert any("mode" in e.lower() for e in cfg_errs_dual), cfg_errs_dual

            # Single bogus mode emits exactly 1 mode error (no duplicate)
            r88_cfg_path.write_text(
                json.dumps({**r88_orig_cfg, "mode": "bogus"}, indent=2) + "\n",
                encoding="utf-8",
            )
            rc_mode_only = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            doc_mode_only = json.loads(capsys.readouterr().out)
            assert rc_mode_only == cli.EXIT_PROBLEM, doc_mode_only
            mode_errs = [
                e
                for e in doc_mode_only["errors"]
                if e.startswith("antigravity_config_invalid:") and "mode" in e.lower()
            ]
            assert len(mode_errs) == 1, mode_errs

            # Unexpandable ~nonexistent_user_xyz/python3 emits exactly 1 antigravity_config_invalid error
            r88_cfg_path.write_text(
                json.dumps(
                    {**r88_orig_cfg, "python": "~nonexistent_user_xyz/python3"},
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            rc_tilde_py = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            doc_tilde_py = json.loads(capsys.readouterr().out)
            assert rc_tilde_py == cli.EXIT_PROBLEM, doc_tilde_py
            py_cfg_errs = [
                e for e in doc_tilde_py["errors"] if e.startswith("antigravity_config_invalid:")
            ]
            assert len(py_cfg_errs) == 1, py_cfg_errs

            # R91-SEC-N1 / COLD-R91-N4: padded " shadow " + symlinked warmSocket parent AND
            # "bogus" + symlinked f3_mode_parent/warm.sock (path containing "mode") both surface invalid mode.
            r91_mode_parent = tmp_path / "f3_mode_parent"
            r91_mode_parent.symlink_to(r90_ws_real, target_is_directory=True)
            for m_lbl, m_val, ws_path in (
                ("padded_mode_plus_sym_ws", " shadow ", r90_ws_sym_parent / "w.sock"),
                ("bogus_mode_plus_mode_in_ws_path", "bogus", r91_mode_parent / "warm.sock"),
            ):
                r88_cfg_path.write_text(
                    json.dumps(
                        {
                            **r88_orig_cfg,
                            "mode": m_val,
                            "warmSocket": str(ws_path),
                        },
                        indent=2,
                    )
                    + "\n",
                    encoding="utf-8",
                )
                rc_m = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                doc_m = json.loads(capsys.readouterr().out)
                assert rc_m == cli.EXIT_PROBLEM, (m_lbl, doc_m)
                cfg_m_errs = [
                    e for e in doc_m["errors"] if e.startswith("antigravity_config_invalid:")
                ]
                assert any("warm_socket" in e or "warmSocket" in e for e in cfg_m_errs), (
                    m_lbl,
                    cfg_m_errs,
                )
                assert any("invalid mode" in e for e in cfg_m_errs), (m_lbl, cfg_m_errs)

            # COLD-R93-S1 / COLD-R94-S3 doctor dedup: blank/padded/NBSP python emits EXACTLY 1
            # antigravity_config_invalid error when alone, and still surfaces python alongside
            # an earlier broken warmSocket.
            for py_single_lbl, py_single_val in (
                ("empty", ""),
                ("spaces", "   "),
                ("padded", f" {sys.executable} "),
                ("pure_nbsp", "\u00a0"),
                ("trailing_nbsp", f"{sys.executable}\u00a0"),
            ):
                r88_cfg_path.write_text(
                    json.dumps({**r88_orig_cfg, "python": py_single_val}, indent=2) + "\n",
                    encoding="utf-8",
                )
                rc_py1 = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                doc_py1 = json.loads(capsys.readouterr().out)
                assert rc_py1 == cli.EXIT_PROBLEM, (py_single_lbl, doc_py1)
                py1_errs = [
                    e for e in doc_py1["errors"] if e.startswith("antigravity_config_invalid:")
                ]
                assert len(py1_errs) == 1, (py_single_lbl, py1_errs)
                if "nbsp" in py_single_lbl:
                    assert "non-ASCII-space whitespace" in py1_errs[0], (py_single_lbl, py1_errs)

                r88_cfg_path.write_text(
                    json.dumps(
                        {
                            **r88_orig_cfg,
                            "warmSocket": str(r90_ws_sym_parent / "w.sock"),
                            "python": py_single_val,
                        },
                        indent=2,
                    )
                    + "\n",
                    encoding="utf-8",
                )
                rc_py2 = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                doc_py2 = json.loads(capsys.readouterr().out)
                assert rc_py2 == cli.EXIT_PROBLEM, (py_single_lbl, doc_py2)
                py2_errs = [
                    e for e in doc_py2["errors"] if e.startswith("antigravity_config_invalid:")
                ]
                assert any("warm_socket" in e or "warmSocket" in e for e in py2_errs), (
                    py_single_lbl,
                    py2_errs,
                )
                assert any("python" in e for e in py2_errs), (py_single_lbl, py2_errs)
                if "nbsp" in py_single_lbl:
                    assert any("non-ASCII-space whitespace" in e for e in py2_errs), (
                        py_single_lbl,
                        py2_errs,
                    )

            # COLD-R94-N1: missing interpreter path with consecutive spaces preserves exact spacing.
            double_space_py = str(tmp_path / "My  Work" / "python3")
            res_ds_py, err_ds_py = _validate_antigravity_mcp_command(
                double_space_py,
                host_path=os.environ.get("PATH"),
                plugin_dir=r88_plugin_dir,
                state_root=r88_state,
                command_label="pact-config.json python",
            )
            assert res_ds_py is None
            assert err_ds_py is not None and "My  Work" in err_ds_py, err_ds_py

            # R95-COD-S1 / R95-SEC-S1: _validate_antigravity_mcp_command() rejects pure NBSP,
            # embedded NBSP, and shutil.which() NBSP located paths with non-ASCII whitespace error.
            import shutil as _shutil_r96

            for nbsp_cmd_lbl, nbsp_cmd_val in (
                ("pure_nbsp", "\u00a0"),
                ("embedded_nbsp", f"{tmp_path}/my\u00a0venv/python3"),
            ):
                res_nc, err_nc = _validate_antigravity_mcp_command(
                    nbsp_cmd_val,
                    host_path=os.environ.get("PATH"),
                    plugin_dir=r88_plugin_dir,
                    state_root=r88_state,
                    command_label="MCP command",
                )
                assert res_nc is None, (nbsp_cmd_lbl, res_nc)
                assert err_nc is not None and "non-ASCII-space whitespace" in err_nc, (
                    nbsp_cmd_lbl,
                    err_nc,
                )
            with monkeypatch.context() as mp_which_nbsp:
                mp_which_nbsp.setattr(
                    _shutil_r96,
                    "which",
                    lambda _cmd, path=None: f"{tmp_path}/my\u00a0bin/python3",
                )
                res_wn, err_wn = _validate_antigravity_mcp_command(
                    "python3",
                    host_path=os.environ.get("PATH"),
                    plugin_dir=r88_plugin_dir,
                    state_root=r88_state,
                    command_label="MCP command",
                )
                assert res_wn is None, res_wn
                assert err_wn is not None and "non-ASCII-space whitespace" in err_wn, err_wn

            # COLD-R95-N2: install exception display preserves leading/trailing/consecutive spaces verbatim.
            rc_py_spaces = cli.main(
                [
                    "install",
                    "antigravity",
                    "--antigravity-home",
                    str(r88_agy),
                    "--python",
                    "  /tmp/My  Work/python3  ",
                    "--no-skills",
                    "--json",
                ]
            )
            cap_py_spaces = capsys.readouterr()
            assert rc_py_spaces == cli.EXIT_PROBLEM, cap_py_spaces
            assert "'  /tmp/My  Work/python3  '" in cap_py_spaces.err, cap_py_spaces.err
        finally:
            r88_cfg_path.write_text(
                json.dumps(r88_orig_cfg, indent=2) + "\n", encoding="utf-8"
            )


def test_r115_r116_doctor_config_field_dedup_sibling_names_and_warm_socket_eloop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """COLD-R115-S1 Scenario B, R116-TEST-L1 Scenario B, and R116-TEST-N1 (M21): sibling field names never suppress config errors and warmSocket ELOOP emits 1 deduplicated error."""
    _setup_r62_cli_env(tmp_path, monkeypatch, home_name="home-r115")
    r88_agy, r88_state, _r88_inst_res, r88_cfg_path, r88_orig_cfg = (
        _install_r88_antigravity_fixture(tmp_path, capsys, prefix="r115")
    )
    assert r88_state is not None
    r90_ws_real = tmp_path / "r90-ws-real"
    r90_ws_real.mkdir()
    r90_ws_sym_parent = tmp_path / "r90-ws-sym-parent"
    r90_ws_sym_parent.symlink_to(r90_ws_real, target_is_directory=True)
    with monkeypatch.context() as mp_r88_doc:
        mp_r88_doc.setenv("ANTIGRAVITY_CONFIG_DIR", str(r88_agy))
        mp_r88_doc.setenv("PACT_HOME", str(r88_state))
        try:
            # COLD-R115-S1 Scenario B: sibling config field values containing warmSocket/stateRoot
            # must NEVER suppress genuine field errors via whole-list substring scanning.
            r88_cfg_path.write_text(
                json.dumps(
                    {
                        **r88_orig_cfg,
                        "mode": "warmSocket",
                        "warmSocket": "/etc/evil.sock",
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            rc_r115_b1 = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            doc_r115_b1 = json.loads(capsys.readouterr().out)
            assert rc_r115_b1 == cli.EXIT_PROBLEM, doc_r115_b1
            errs_r115_b1 = [
                e for e in doc_r115_b1["errors"] if e.startswith("antigravity_config_invalid:")
            ]
            assert any("mode must be one of" in e for e in errs_r115_b1), errs_r115_b1
            assert any(
                ("warmSocket" in e or "warm_socket" in e) and "mode must be one of" not in e
                for e in errs_r115_b1
            ), errs_r115_b1

            r88_cfg_path.write_text(
                json.dumps(
                    {
                        **r88_orig_cfg,
                        "stateRoot": "/tmp/warmSocket/../bad",
                        "warmSocket": 123,
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            rc_r115_b2 = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            doc_r115_b2 = json.loads(capsys.readouterr().out)
            assert rc_r115_b2 == cli.EXIT_PROBLEM, doc_r115_b2
            errs_r115_b2 = [
                e for e in doc_r115_b2["errors"] if e.startswith("antigravity_config_invalid:")
            ]
            assert any(
                "refusing relative dot segment in state_root" in e for e in errs_r115_b2
            ), errs_r115_b2
            assert any(
                "pact-config.json warmSocket must be a string" in e for e in errs_r115_b2
            ), errs_r115_b2

            r88_cfg_path.write_text(
                json.dumps(
                    {
                        **r88_orig_cfg,
                        "pluginRoot": "/tmp/stateRoot/../bad",
                        "stateRoot": 456,
                        "warmSocket": 789,
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            rc_r115_b3 = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            doc_r115_b3 = json.loads(capsys.readouterr().out)
            assert rc_r115_b3 == cli.EXIT_PROBLEM, doc_r115_b3
            errs_r115_b3 = [
                e for e in doc_r115_b3["errors"] if e.startswith("antigravity_config_invalid:")
            ]
            assert len(errs_r115_b3) == 3, errs_r115_b3
            assert any(
                "refusing relative dot segment in plugin_root" in e for e in errs_r115_b3
            ), errs_r115_b3
            assert any(
                "pact-config.json stateRoot must be a string" in e for e in errs_r115_b3
            ), errs_r115_b3
            assert any(
                "pact-config.json warmSocket must be a string" in e for e in errs_r115_b3
            ), errs_r115_b3

            # R116-TEST-L1 Scenario B: sibling config fields containing "pluginRoot" must NEVER
            # suppress genuine pluginRoot (or sibling) errors, and emit exact error counts.
            r88_cfg_path.write_text(
                json.dumps(
                    {
                        **r88_orig_cfg,
                        "mode": "pluginRoot",
                        "pluginRoot": 123,
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            rc_r116_b1 = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            doc_r116_b1 = json.loads(capsys.readouterr().out)
            assert rc_r116_b1 == cli.EXIT_PROBLEM, doc_r116_b1
            errs_r116_b1 = [
                e for e in doc_r116_b1["errors"] if e.startswith("antigravity_config_invalid:")
            ]
            assert len(errs_r116_b1) == 2, errs_r116_b1
            assert any(
                "plugin_root must be a path string or None" in e for e in errs_r116_b1
            ), errs_r116_b1
            assert any(
                "pact-config.json invalid mode pluginRoot" in e for e in errs_r116_b1
            ), errs_r116_b1

            r88_cfg_path.write_text(
                json.dumps(
                    {
                        **r88_orig_cfg,
                        "stateRoot": "/tmp/pluginRoot/../bad",
                        "pluginRoot": 123,
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            rc_r116_b2 = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            doc_r116_b2 = json.loads(capsys.readouterr().out)
            assert rc_r116_b2 == cli.EXIT_PROBLEM, doc_r116_b2
            errs_r116_b2 = [
                e for e in doc_r116_b2["errors"] if e.startswith("antigravity_config_invalid:")
            ]
            assert len(errs_r116_b2) == 2, errs_r116_b2
            assert any(
                "plugin_root must be a path string or None" in e for e in errs_r116_b2
            ), errs_r116_b2
            assert any(
                "refusing relative dot segment in stateRoot" in e for e in errs_r116_b2
            ), errs_r116_b2

            # COLD-R115-S1 positive dedup: genuine parse_bridge_config() failures on
            # stateRoot/warmSocket/pluginRoot emit exactly 1 antigravity_config_invalid error.
            for r115_dedup_lbl, r115_override in (
                ("stateRoot_non_str", {"stateRoot": 123}),
                ("stateRoot_dot", {"stateRoot": "/tmp/a/../b"}),
                ("stateRoot_tilde", {"stateRoot": "~nonexistent_user_r115/state"}),
                ("warmSocket_non_str", {"warmSocket": 123}),
                ("warmSocket_dot", {"warmSocket": "/tmp/a/../b.sock"}),
                ("warmSocket_tilde", {"warmSocket": "~nonexistent_user_r115/w.sock"}),
                ("warmSocket_sym_parent", {"warmSocket": str(r90_ws_sym_parent / "w.sock")}),
                ("pluginRoot_non_str", {"pluginRoot": 123}),
                ("pluginRoot_dot", {"pluginRoot": "/tmp/a/../plugin"}),
                ("pluginRoot_tilde", {"pluginRoot": "~nonexistent_user_r115/plugin"}),
            ):
                r88_cfg_path.write_text(
                    json.dumps({**r88_orig_cfg, **r115_override}, indent=2) + "\n",
                    encoding="utf-8",
                )
                rc_dd = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                doc_dd = json.loads(capsys.readouterr().out)
                assert rc_dd == cli.EXIT_PROBLEM, (r115_dedup_lbl, doc_dd)
                dd_errs = [
                    e for e in doc_dd["errors"] if e.startswith("antigravity_config_invalid:")
                ]
                assert len(dd_errs) == 1, (r115_dedup_lbl, dd_errs)

            # R116-TEST-N1 (closes M21): ELOOP on warmSocket (real symlink loop) and on
            # warmSocket.parent ("invalid warm_socket parent path:" in parse_bridge_config())
            # each emit exactly 1 deduplicated antigravity_config_invalid error in pact doctor.
            import errno as _errno_r116

            from pact_harness.adapters import _antigravity_config as _agy_cfg_r116

            r116_ws_loop_a = tmp_path / "r116-ws-loop-a"
            r116_ws_loop_b = tmp_path / "r116-ws-loop-b"
            r116_ws_loop_a.symlink_to(r116_ws_loop_b)
            r116_ws_loop_b.symlink_to(r116_ws_loop_a)
            r88_cfg_path.write_text(
                json.dumps(
                    {**r88_orig_cfg, "warmSocket": str(r116_ws_loop_a / "sub" / "w.sock")},
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            rc_r116_loop = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            doc_r116_loop = json.loads(capsys.readouterr().out)
            assert rc_r116_loop == cli.EXIT_PROBLEM, doc_r116_loop
            loop_errs = [
                e for e in doc_r116_loop["errors"] if e.startswith("antigravity_config_invalid:")
            ]
            assert len(loop_errs) == 1, loop_errs
            assert "invalid warm_socket path:" in loop_errs[0], loop_errs

            r116_parent_eloop_dir = tmp_path / "r116-eloop-parent"
            r116_parent_eloop_sock = r116_parent_eloop_dir / "w.sock"
            r88_cfg_path.write_text(
                json.dumps(
                    {**r88_orig_cfg, "warmSocket": str(r116_parent_eloop_sock)},
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            orig_cfg_is_sym = _agy_cfg_r116.is_symlink_strict

            def _fake_parent_eloop_is_sym(path_arg: Path) -> bool:
                if path_arg == r116_parent_eloop_sock:
                    return False
                if path_arg == r116_parent_eloop_dir:
                    raise OSError(
                        _errno_r116.ELOOP,
                        os.strerror(_errno_r116.ELOOP),
                        str(path_arg),
                    )
                return orig_cfg_is_sym(path_arg)

            with monkeypatch.context() as mp_r116_eloop:
                mp_r116_eloop.setattr(
                    _agy_cfg_r116, "is_symlink_strict", _fake_parent_eloop_is_sym
                )
                rc_r116_p_eloop = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                doc_r116_p_eloop = json.loads(capsys.readouterr().out)
            assert rc_r116_p_eloop == cli.EXIT_PROBLEM, doc_r116_p_eloop
            p_eloop_errs = [
                e
                for e in doc_r116_p_eloop["errors"]
                if e.startswith("antigravity_config_invalid:")
            ]
            assert len(p_eloop_errs) == 1, p_eloop_errs
            assert "invalid warm_socket parent path:" in p_eloop_errs[0], p_eloop_errs
        finally:
            r88_cfg_path.write_text(
                json.dumps(r88_orig_cfg, indent=2) + "\n", encoding="utf-8"
            )


def test_r115_r116_doctor_ancestor_path_collision_and_bridge_config_field_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """COLD-R115-S1 / R116-TEST-L1 Scenario A and R116-ARCH-N1: ancestor path names never mask manifest/config errors, and BridgeConfigFieldError attributes every config field."""
    _setup_r62_cli_env(tmp_path, monkeypatch, home_name="home-r116-arch")

    # COLD-R115-S1 / R116-TEST-L1 Scenario A: plugin dir ancestor path containing
    # warm_socket / state_root / plugin_root with missing plugin.json must emit BOTH
    # antigravity_plugin_manifest_missing AND antigravity_config_invalid for that field.
    r115_reg_state = tmp_path / "r115-reg-state-file"
    r115_reg_state.write_text("not-a-dir\n", encoding="utf-8")
    for r115_anc, r115_patch, r115_expected_sub in (
        ("warm_socket", {"warmSocket": "/etc/evil.sock"}, "warmSocket"),
        ("state_root", {"stateRoot": str(r115_reg_state)}, "not a directory"),
        ("plugin_root", {"pluginRoot": "/tmp/a/../bad-plugin"}, "plugin_root"),
        ("plugin_root_int", {"pluginRoot": 123}, "plugin_root must be a path string or None"),
    ):
        r115_agy = tmp_path / f"r115_{r115_anc}" / "agy"
        r115_st = tmp_path / f"r115_st_{r115_anc}"
        r115_agy.mkdir(parents=True)
        r115_st.mkdir(parents=True)
        rc_r115_i = cli.main(
            [
                "install",
                "antigravity",
                "--antigravity-home",
                str(r115_agy),
                "--state-root",
                str(r115_st),
                "--no-skills",
                "--json",
            ]
        )
        assert rc_r115_i == cli.EXIT_OK, r115_anc
        r115_inst = json.loads(capsys.readouterr().out)
        r115_cfg_p = Path(r115_inst["config_path"])
        r115_pdir = r115_cfg_p.parent
        (r115_pdir / "plugin.json").unlink()
        r115_doc_cfg = json.loads(r115_cfg_p.read_text(encoding="utf-8"))
        r115_doc_cfg.update(r115_patch)
        r115_cfg_p.write_text(json.dumps(r115_doc_cfg, indent=2) + "\n", encoding="utf-8")
        with monkeypatch.context() as mp_r115_a:
            mp_r115_a.setenv("ANTIGRAVITY_CONFIG_DIR", str(r115_agy))
            mp_r115_a.setenv("PACT_HOME", str(r115_st))
            rc_r115_a = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            doc_r115_a = json.loads(capsys.readouterr().out)
        assert rc_r115_a == cli.EXIT_PROBLEM, (r115_anc, doc_r115_a)
        assert any(
            e.startswith("antigravity_plugin_manifest_missing:") and r115_anc in e
            for e in doc_r115_a["errors"]
        ), (r115_anc, doc_r115_a["errors"])
        r115_cfg_errs = [
            e for e in doc_r115_a["errors"] if e.startswith("antigravity_config_invalid:")
        ]
        assert any(r115_expected_sub in e for e in r115_cfg_errs), (
            r115_anc,
            doc_r115_a["errors"],
        )
        assert len(r115_cfg_errs) == 1, (r115_anc, r115_cfg_errs)

    # R116-ARCH-N1: BridgeConfigFieldError(ValueError) public facade export, exact .field
    # attribution across all BridgeConfig fields, and removal of prefix-scraping helper.
    from pact_harness import cli_antigravity as _cli_ag_r116
    from pact_harness.adapters import antigravity_bridge as _bridge_r116
    from pact_harness.adapters.antigravity_bridge import (
        BridgeConfig,
        BridgeConfigFieldError,
        parse_bridge_config,
    )

    assert "BridgeConfigFieldError" in _bridge_r116.__all__
    assert issubclass(BridgeConfigFieldError, ValueError)
    assert not hasattr(_cli_ag_r116, "_parse_cfg_err_for_path_field")

    for r116_field, r116_cfg_payload, r116_cfg_dir in (
        ("mode", {"mode": "bogus"}, None),
        ("default_role", {"defaultRole": "root"}, None),
        ("enforce_gates", {"enforceGates": "not-a-seq"}, None),
        ("gates", {"gates": {"git_commit_check": "bogus"}}, None),
        ("plugin_root", {"pluginRoot": "/tmp/a/../bad"}, None),
        ("state_root", {"stateRoot": "/tmp/a/../bad"}, None),
        ("warm_socket", {"warmSocket": "/tmp/a/../bad.sock"}, None),
        ("python", {"python": "~nonexistent_user_r116/python3"}, None),
        ("warm_worker", {"warmWorker": "yes"}, None),
        ("config_dir", {}, "/tmp/bad\x00dir"),
    ):
        for r116_env in (None, {}):
            with pytest.raises(BridgeConfigFieldError) as r116_field_exc:
                parse_bridge_config(
                    r116_cfg_payload, config_dir=r116_cfg_dir, env=r116_env
                )
            assert isinstance(r116_field_exc.value, ValueError)
            assert r116_field_exc.value.field == r116_field, (
                r116_field,
                r116_env,
                r116_field_exc.value.field,
            )
    with pytest.raises(BridgeConfigFieldError) as r116_direct_exc:
        BridgeConfig(mode="bogus")
    assert r116_direct_exc.value.field == "mode"
    assert str(r116_direct_exc.value) == "mode must be one of ['enforce', 'off', 'shadow'], got 'bogus'"
    with pytest.raises(ValueError) as r116_doc_exc:
        parse_bridge_config("not-a-mapping")  # type: ignore[arg-type]
    assert not isinstance(r116_doc_exc.value, BridgeConfigFieldError)


def test_r93_r94_unpinned_trailing_space_pact_home_and_nbsp_home_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """COLD-R93-B2 Scenarios 1 & 3 and R94-WARM-S4: unpinned trailing-space PACT_HOME stays aligned across paths/hooks/doctor while leading-space, NBSP, and regular-file roots fail closed."""
    _setup_r62_cli_env(tmp_path, monkeypatch, home_name="home-r93")

    # COLD-R93-B2 Scenarios 1 & 3: unpinned install with trailing-space PACT_HOME keeps
    # resolve_state_root, live hooks (activation record), and pact doctor in exact agreement,
    # while leading-space, NBSP, and trailing-space regular-file PACT_HOME fail closed.
    from pact_harness import paths as paths_r93_mod
    from pact_harness.adapters.antigravity_bridge import (
        handle_hook_payload,
        load_bridge_config,
    )

    r93_agy = tmp_path / "r93-unpinned-agy"
    r93_agy.mkdir()
    r93_trailing_ph = tmp_path / "r93-unpinned-state "
    r93_trailing_ph.mkdir()
    with monkeypatch.context() as mp_r93:
        mp_r93.delenv("PACT_HOME", raising=False)
        mp_r93.setenv("ANTIGRAVITY_CONFIG_DIR", str(r93_agy))
        rc_r93_inst = cli.main(
            [
                "install",
                "antigravity",
                "--antigravity-home",
                str(r93_agy),
                "--no-skills",
                "--json",
            ]
        )
        assert rc_r93_inst == cli.EXIT_OK
        r93_inst_res = json.loads(capsys.readouterr().out)

        mp_r93.setenv("PACT_HOME", str(r93_trailing_ph))
        assert (
            paths_r93_mod.resolve_state_root(adapter="antigravity").path == r93_trailing_ph
        )
        r93_cfg = load_bridge_config(Path(r93_inst_res["config_path"]))
        handle_hook_payload(
            {
                "hookEventName": "SessionStart",
                "conversationId": "conv-r93-trailing",
                "cwd": str(tmp_path),
            },
            r93_cfg,
            evaluator=lambda _ev: [],
        )
        assert (
            r93_trailing_ph / "pact-harness" / "antigravity-activation.json"
        ).is_file()
        rc_r93_doc = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        cap_r93_doc = capsys.readouterr()
        assert rc_r93_doc == cli.EXIT_OK, cap_r93_doc
        doc_r93 = json.loads(cap_r93_doc.out)
        assert doc_r93["errors"] == [], doc_r93["errors"]
        assert doc_r93["antigravity_plugin"]["warnings"] == [], (
            doc_r93["antigravity_plugin"]["warnings"]
        )
        assert not any(
            w.startswith("antigravity_mcp_") for w in doc_r93["warnings"]
        ), doc_r93["warnings"]
        assert doc_r93["antigravity_plugin"]["effective_state_root"] == str(r93_trailing_ph)
        assert isinstance(doc_r93["activation"], dict), doc_r93["activation"]
        assert doc_r93["activation"]["adapter"] == "antigravity"
        assert doc_r93["activation"]["mode"] == r93_cfg.mode
        assert doc_r93["activation_error"] is None

        # Scenario 3 + COLD-R94-N1: leading-space, NBSP, and trailing-space regular-file PACT_HOME
        # fail closed with visible whitespace in diagnostics.
        r93_real_dir = tmp_path / "r93-real"
        r93_real_dir.mkdir()
        r93_trailing_file = tmp_path / "r93-real "
        r93_trailing_file.write_text("not-a-dir\n", encoding="utf-8")
        for bad_ph_lbl, bad_ph_val in (
            ("leading_space", f" {r93_real_dir}"),
            ("pure_nbsp", "\u00a0"),
            ("trailing_nbsp", f"{r93_real_dir}\u00a0"),
            ("trailing_space_regular_file", str(r93_trailing_file)),
        ):
            mp_r93.setenv("PACT_HOME", bad_ph_val)
            rc_bad_ph = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            cap_bad_ph = capsys.readouterr()
            assert rc_bad_ph == cli.EXIT_PROBLEM, (bad_ph_lbl, cap_bad_ph)
            doc_bad_ph = json.loads(cap_bad_ph.out)
            sr_errs = [e for e in doc_bad_ph["errors"] if e.startswith("invalid_state_root:")]
            assert sr_errs, (bad_ph_lbl, doc_bad_ph["errors"])
            if bad_ph_lbl == "leading_space":
                assert f"' {r93_real_dir}'" in sr_errs[0], sr_errs
            elif bad_ph_lbl in ("pure_nbsp", "trailing_nbsp"):
                assert "\\xa0" in sr_errs[0], sr_errs

        # R94-WARM-S4: NBSP HOME fails closed when unpinned doctor falls back to default state root.
        mp_r93.delenv("PACT_HOME", raising=False)
        for nbsp_home in ("\u00a0", f"{tmp_path}\u00a0"):
            with monkeypatch.context() as mp_nbsp_home:
                mp_nbsp_home.setenv("HOME", nbsp_home)
                rc_nh = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                cap_nh = capsys.readouterr()
                assert rc_nh == cli.EXIT_PROBLEM, (nbsp_home, cap_nh)
                doc_nh = json.loads(cap_nh.out)
                assert any(
                    e.startswith("invalid_state_root:") and "non-ASCII-space whitespace" in e
                    for e in doc_nh["errors"]
                ), (nbsp_home, doc_nh["errors"])


def test_r94_r97_antigravity_config_dir_plugin_root_whitespace_and_trailing_space_lifecycle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """COLD-R94-B1, COLD-R95-B1/R95-COD-B1/SEC-B2, R97-TST-N1, R97-SEC-N1: config-dir/plugin-root whitespace & except-path guards, post-tilde controls, and trailing-space install/doctor/uninstall lifecycle."""
    _setup_r62_cli_env(tmp_path, monkeypatch, home_name="home-r95")

    # COLD-R94-B1: ANTIGRAVITY_CONFIG_DIR / PACT_PLUGIN_ROOT non-ASCII & leading whitespace fail
    # closed on install/uninstall/doctor; trailing-space --antigravity-home and --target install,
    # doctor, and uninstall cleanly on the exact trailing-space directory without touching sibling.
    r95_agy_sibling = tmp_path / "r95-agy-dir"
    r95_agy_trailing = tmp_path / "r95-agy-dir "
    r95_agy_sibling.mkdir()
    r95_agy_trailing.mkdir()
    r95_ws_sibling = tmp_path / "r95-ws-dir"
    r95_ws_trailing = tmp_path / "r95-ws-dir "
    r95_ws_sibling.mkdir()
    r95_ws_trailing.mkdir()

    with monkeypatch.context() as mp_r95:
        mp_r95.delenv("PACT_HOME", raising=False)
        mp_r95.delenv("PACT_PLUGIN_ROOT", raising=False)
        for bad_cfg_dir in ("\u00a0", f"{r95_agy_sibling}\u00a0", f" {r95_agy_sibling}"):
            mp_r95.setenv("ANTIGRAVITY_CONFIG_DIR", bad_cfg_dir)
            for cmd_argv in (
                ["install", "antigravity", "--no-skills", "--json"],
                ["uninstall", "antigravity", "--json"],
                ["doctor", "--adapter", "antigravity", "--json"],
            ):
                rc_bad_cd = cli.main(cmd_argv)
                cap_bad_cd = capsys.readouterr()
                assert rc_bad_cd == cli.EXIT_PROBLEM, (bad_cfg_dir, cmd_argv, cap_bad_cd)
        mp_r95.delenv("ANTIGRAVITY_CONFIG_DIR", raising=False)
        for bad_pr_env in ("\u00a0", f" {tmp_path}"):
            mp_r95.setenv("PACT_PLUGIN_ROOT", bad_pr_env)
            rc_bad_pr_inst = cli.main(
                [
                    "install",
                    "antigravity",
                    "--antigravity-home",
                    str(r95_agy_trailing),
                    "--no-skills",
                    "--json",
                ]
            )
            assert rc_bad_pr_inst == cli.EXIT_PROBLEM, (bad_pr_env, capsys.readouterr())
            capsys.readouterr()
            rc_bad_pr_doc = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            cap_bad_pr_doc = capsys.readouterr()
            assert rc_bad_pr_doc == cli.EXIT_PROBLEM, (bad_pr_env, cap_bad_pr_doc)
            # R95-TST-N1: doctor reports plugin_source == "env" even when PACT_PLUGIN_ROOT is pure NBSP.
            doc_bad_pr = json.loads(cap_bad_pr_doc.out)
            assert doc_bad_pr["plugin_source"] == "env", (bad_pr_env, doc_bad_pr)
        mp_r95.delenv("PACT_PLUGIN_ROOT", raising=False)

        # COLD-R95-B1 / R95-COD-B1 / R95-SEC-B2: _resolve_validated_env_plugin_root except-path
        # never raises NameError on unreadable chmod-000 PACT_PLUGIN_ROOT, ASCII-blank PACT_PLUGIN_ROOT,
        # or unset PACT_PLUGIN_ROOT when resolve_plugin_root raises OSError.
        unreadable_pr = tmp_path / "r96-unreadable-plugin"
        unreadable_pr.mkdir()
        os.chmod(unreadable_pr, 0o000)
        try:
            mp_r95.setenv("PACT_PLUGIN_ROOT", str(unreadable_pr))
            rc_chmod_doc = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            cap_chmod_doc = capsys.readouterr()
            assert rc_chmod_doc == cli.EXIT_PROBLEM, cap_chmod_doc
            doc_chmod = json.loads(cap_chmod_doc.out)
            assert doc_chmod["errors"], doc_chmod
        finally:
            os.chmod(unreadable_pr, 0o700)
            mp_r95.delenv("PACT_PLUGIN_ROOT", raising=False)

        def _raise_oserror(*_a: object, **_kw: object) -> Path:
            raise OSError("simulated unreadable plugin root")

        with monkeypatch.context() as mp_r96_exc:
            mp_r96_exc.setattr(cli, "resolve_plugin_root", _raise_oserror)
            # (a) explicit PACT_PLUGIN_ROOT + resolve_plugin_root OSError -> valid JSON, no NameError
            mp_r96_exc.setenv("PACT_PLUGIN_ROOT", str(tmp_path / "r96-missing-pr"))
            rc_exc_set = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            cap_exc_set = capsys.readouterr()
            assert rc_exc_set == cli.EXIT_PROBLEM, cap_exc_set
            assert json.loads(cap_exc_set.out)["errors"]
            # (b) ASCII-space-only PACT_PLUGIN_ROOT="   " -> falls back cleanly to vendor_dir
            r96_harness_root = cli.find_harness_root()
            assert r96_harness_root is not None
            expected_vendor_pr = cli.plugin_dir(
                r96_harness_root / "vendor" / "pact-plugin"
            )
            mp_r96_exc.setenv("PACT_PLUGIN_ROOT", "   ")
            res_blank_pr, err_blank_pr, inv_blank_pr = cli._resolve_validated_env_plugin_root(
                env={"PACT_PLUGIN_ROOT": "   "}, harness_root=r96_harness_root
            )
            assert (
                res_blank_pr == expected_vendor_pr
                and err_blank_pr is None
                and inv_blank_pr is False
            ), (
                res_blank_pr,
                expected_vendor_pr,
                err_blank_pr,
                inv_blank_pr,
            )
            # (c) unset PACT_PLUGIN_ROOT -> falls back cleanly to vendor_dir
            mp_r96_exc.delenv("PACT_PLUGIN_ROOT", raising=False)
            res_unset_pr, err_unset_pr, inv_unset_pr = cli._resolve_validated_env_plugin_root(
                env={}, harness_root=r96_harness_root
            )
            assert (
                res_unset_pr == expected_vendor_pr
                and err_unset_pr is None
                and inv_unset_pr is False
            ), (
                res_unset_pr,
                expected_vendor_pr,
                err_unset_pr,
                inv_unset_pr,
            )

        # (d) R97-TST-N1: _resolve_validated_env_plugin_root except-path post-expand NBSP guard
        #     (cli_antigravity.py:3714-3720) fails closed when resolve_plugin_root raises
        #     PermissionError and _expand_cli_tilde_path returns a path containing NBSP.
        from pact_harness import cli_antigravity as cli_ag_mod

        with monkeypatch.context() as mp_r97_nbsp:
            def _raise_perm_plugin(*_a: object, **_kw: object) -> Path:
                raise PermissionError("simulated permission denied")

            mp_r97_nbsp.setattr(cli, "resolve_plugin_root", _raise_perm_plugin)
            mp_r97_nbsp.setattr(
                cli_ag_mod,
                "_expand_cli_tilde_path",
                lambda _raw, **_kw: (Path("/tmp/post\u00a0exp/plugin"), None),
            )
            res_nbsp_pr, err_nbsp_pr, inv_nbsp_pr = cli._resolve_validated_env_plugin_root(
                env={"PACT_PLUGIN_ROOT": "/tmp/clean-plugin"},
                harness_root=r96_harness_root,
            )
            assert res_nbsp_pr is None and inv_nbsp_pr is True, (
                res_nbsp_pr,
                err_nbsp_pr,
                inv_nbsp_pr,
            )
            assert (
                err_nbsp_pr is not None
                and "non-ASCII-space whitespace" in err_nbsp_pr
                and "\\xa0" in err_nbsp_pr
            ), err_nbsp_pr

        # R97-SEC-N1: _resolve_cli_state_root rejects post-tilde-expansion control chars
        # (\x07, \x1f) with EXIT_USAGE and "control" in stderr (parity with cli_antigravity.py:3810).
        for ctrl_lbl, ctrl_path in (
            ("bel", Path("/tmp/post\x07exp/state")),
            ("unit_sep", Path("/tmp/post\x1fexp/state")),
        ):
            with monkeypatch.context() as mp_r97_ctrl:
                mp_r97_ctrl.setattr(
                    cli, "expand_tilde_path_strict", lambda _val, _p=ctrl_path: _p
                )
                sr_path, sr_rc = cli._resolve_cli_state_root("~/state")
                cap_sr_ctrl = capsys.readouterr()
                assert sr_path is None and sr_rc == cli.EXIT_USAGE, (
                    ctrl_lbl,
                    sr_path,
                    sr_rc,
                    cap_sr_ctrl,
                )
                assert "control" in cap_sr_ctrl.err.lower(), (ctrl_lbl, cap_sr_ctrl.err)
                assert "\x07" not in cap_sr_ctrl.err and "\x1f" not in cap_sr_ctrl.err, (
                    ctrl_lbl,
                    cap_sr_ctrl.err,
                )

        # Global install/doctor/uninstall on trailing-space --antigravity-home (sibling untouched)
        rc_r95_g_inst = cli.main(
            [
                "install",
                "antigravity",
                "--antigravity-home",
                str(r95_agy_trailing),
                "--no-skills",
                "--json",
            ]
        )
        cap_r95_g_inst = capsys.readouterr()
        assert rc_r95_g_inst == cli.EXIT_OK, cap_r95_g_inst
        assert list(r95_agy_sibling.iterdir()) == []
        assert (r95_agy_trailing / "plugins" / "pact" / "pact-config.json").is_file()

        mp_r95.setenv("ANTIGRAVITY_CONFIG_DIR", str(r95_agy_trailing))
        rc_r95_g_doc = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        cap_r95_g_doc = capsys.readouterr()
        assert rc_r95_g_doc == cli.EXIT_OK, cap_r95_g_doc
        doc_r95_g = json.loads(cap_r95_g_doc.out)
        assert doc_r95_g["errors"] == [], doc_r95_g["errors"]

        rc_r95_g_un = cli.main(
            [
                "uninstall",
                "antigravity",
                "--antigravity-home",
                str(r95_agy_trailing),
                "--json",
            ]
        )
        assert rc_r95_g_un == cli.EXIT_OK, capsys.readouterr()
        capsys.readouterr()
        assert list(r95_agy_sibling.iterdir()) == []
        assert not (r95_agy_trailing / "plugins" / "pact").exists()

        # Workspace install/uninstall on trailing-space --target (sibling untouched)
        rc_r95_ws_inst = cli.main(
            [
                "install",
                "antigravity",
                "--scope",
                "workspace",
                "--target",
                str(r95_ws_trailing),
                "--no-skills",
                "--json",
            ]
        )
        cap_r95_ws_inst = capsys.readouterr()
        assert rc_r95_ws_inst == cli.EXIT_OK, cap_r95_ws_inst
        assert list(r95_ws_sibling.iterdir()) == []
        assert (r95_ws_trailing / ".agents" / "plugins" / "pact" / "pact-config.json").is_file()

        rc_r95_ws_un = cli.main(
            [
                "uninstall",
                "antigravity",
                "--scope",
                "workspace",
                "--target",
                str(r95_ws_trailing),
                "--json",
            ]
        )
        assert rc_r95_ws_un == cli.EXIT_OK, capsys.readouterr()
        capsys.readouterr()
        assert list(r95_ws_sibling.iterdir()) == []
        assert not (r95_ws_trailing / ".agents" / "plugins" / "pact").exists()


def test_r99_r102_diagnostic_sanitization_bidi_zw_forge_schema_version_and_cli_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """R99-SEC-S1/N2, R100-SEC-S1/N2/COD-N1, R101-SEC-S3/N1/N2/N4/TST-N1/N2, COLD-R101-N2, R102-TST-N1: bidi/ZW/ANSI/surrogate sanitization across CLI diagnostics and path resolvers."""
    _setup_r62_cli_env(tmp_path, monkeypatch, home_name="home-r99")

    # R99-SEC-S1 + R99-SEC-N2: weak bidi marks (\u061c, \u200e, \u200f) and invisible
    # zero-width chars (\u200b, \u2060, \ufeff) are stripped from diagnostics and path
    # displays, while _has_unsafe_path_controls keeps U+FEFF parity intact.
    assert cli._has_unsafe_path_controls("/tmp/bom\ufeffpath") is False
    assert cli._has_unsafe_path_controls("/tmp/\u200fevil") is True
    assert cli._has_unsafe_path_controls("/tmp/\u061cevil") is True
    assert cli._has_unsafe_path_controls("/tmp/\u200eevil") is True
    zw_sample = "pre\u061c\u200e\u200f\u200b\u2060\ufeffpost"
    san_diag = cli._sanitize_diagnostic_text(zw_sample)
    san_path = cli._sanitize_path_display(zw_sample)
    assert san_diag == "prepost" and san_path == "prepost", (san_diag, san_path)
    for hidden_ch in ("\u061c", "\u200e", "\u200f", "\u200b", "\u2060", "\ufeff"):
        assert hidden_ch not in san_diag and hidden_ch not in san_path

    # R100-SEC-S1 + R101-SEC-N1 + R101-COD-N1: _forge_display_text strips weak bidi
    # (\u061c/\u200e/\u200f), zero-width (\u200b/\u2060/\ufeff), and lone surrogates BEFORE
    # truncation budgeting, while preserving \r/\n/\t as word separators.
    assert cli._forge_display_text("a\u061c\u200e\u200f\u200b\u2060\ufeffb") == "ab"
    assert cli._forge_display_text("foo\rbar\nbaz\tqux") == "foo bar baz qux"
    assert cli._forge_display_text("a \u200e b") == "a b"
    assert cli._forge_display_text("\u200e" * 250 + "real diagnostic", bound=240) == "real diagnostic"
    assert (
        cli._forge_display_text("\u061c" * 250 + "\u200b" * 250 + "\ufeff" * 250 + "kept", bound=240)
        == "kept"
    )
    assert cli._forge_display_text("bad" + chr(0xD83D) + "end") == "bad\ufffdend"

    # R101-SEC-S3 + R102-TST-N1: _github_probe_text routes through _forge_display_text
    # (weak-bidi/ZW/surrogate scrubbing before truncation budget), and _cmd_version /
    # _schema_problems / _task_mirror_report sanitize exception & untrusted path text.
    assert (
        cli._github_probe_text(
            "\u200e" * 250 + "auth\u061c\u200f\u2060\u200b\ufeff " + chr(0xD83D) + " ok"
        )
        == "auth \ufffd ok"
    )
    r102_schema_dir = tmp_path / "r102-schemas"
    r102_schema_dir.mkdir()
    (r102_schema_dir / "event.v1.json").write_text(
        json.dumps({"$id": "bad\x1b[31mRED\x1b[0m\u202e\u200b   " + "X" * 160}),
        encoding="utf-8",
    )
    (r102_schema_dir / "directive.v1.json").write_text(
        json.dumps({"$id": "pact.directive.v1"}),
        encoding="utf-8",
    )
    with monkeypatch.context() as mp_r102_schema:
        mp_r102_schema.setattr(cli, "_SCHEMA_DIR", r102_schema_dir)
        r102_schema_probs = cli._schema_problems()
    assert len(r102_schema_probs) == 1, r102_schema_probs
    assert "[truncated]" in r102_schema_probs[0], r102_schema_probs
    assert len(r102_schema_probs[0]) < 200, r102_schema_probs
    assert "   " not in r102_schema_probs[0], r102_schema_probs
    for bad_ch in ("\x1b", "\u202e", "\u200b"):
        assert bad_ch not in r102_schema_probs[0], (bad_ch, r102_schema_probs)
    with monkeypatch.context() as mp_r101_ver:
        from pact_harness.errors import VendorError as _VendorErrorR101

        mp_r101_ver.setattr(cli, "find_harness_root", lambda: tmp_path)
        mp_r101_ver.setattr(
            cli,
            "load_pin",
            lambda _r: (_ for _ in ()).throw(_VendorErrorR101("pin \x1b[31mRED\x1b[0m\u202e\u200b")),
        )
        rc_ver = cli.main(["version", "--json"])
        cap_ver = capsys.readouterr()
        assert rc_ver == cli.EXIT_OK, cap_ver
        assert "\\u001b" not in cap_ver.out and "\\u202e" not in cap_ver.out and "\\u200b" not in cap_ver.out
        ver_doc = json.loads(cap_ver.out)
        assert "\x1b" not in ver_doc["pact"] and "\u202e" not in ver_doc["pact"] and "\u200b" not in ver_doc["pact"]
        assert "pin RED" in ver_doc["pact"]
    r101_tm_state = tmp_path / "r101-tm-state"
    (r101_tm_state / "tasks").mkdir(parents=True)
    r101_tm_target = tmp_path / "r101-tm-target"
    r101_tm_target.mkdir()
    (r101_tm_state / "tasks" / "team-\x1b[31m\u200e\u200b-bad").symlink_to(
        r101_tm_target, target_is_directory=True
    )
    tm_rep = cli._task_mirror_report(r101_tm_state)
    assert tm_rep["teams"] == [{"name": "team--bad", "state": "symlink"}], tm_rep
    assert all(
        ch not in err for err in tm_rep["errors"] for ch in ("\x1b", "\u200e", "\u200b")
    ), tm_rep["errors"]

    # R100-COD-N1 + R100-TST-N1: single canonical _validate_explicit_cli_path shared
    # across cli and cli_antigravity, with direct unit checks on both helpers.
    from pact_harness import cli_antigravity as cli_ag_r100

    assert cli._validate_explicit_cli_path is cli_ag_r100._validate_explicit_cli_path
    for bad_pr_val in ("", "   ", " /tmp/plug", "/tmp/plug\n", "/tmp/plug\u00a0"):
        with pytest.raises(ValueError):
            cli._plugin_root_from(bad_pr_val)
        with pytest.raises(ValueError):
            cli_ag_r100._default_plugin_root_from(bad_pr_val)

    # R100-SEC-N2 + R101-TST-N1 + R101-SEC-N4 + R101-ARCH-N2 + R101-COD-N2:
    # ambient PACT_PLUGIN_ROOT with C1/bidi controls or non-ASCII whitespace fails closed
    # upfront BEFORE _plugin_root_from is invoked, and dev-link/checkout fallback errors
    # emit "invalid plugin root:" rather than "invalid PACT_PLUGIN_ROOT:".
    for bad_env_ch, bad_env_val, expected_phrase in (
        ("\u202e", "/tmp/\u202eevil", "control/bidi"),
        ("\x85", "/tmp/\x85evil", "control/bidi"),
        ("\x9b", "/tmp/\x9bevil", "control/bidi"),
        ("\u00a0", "/tmp/\u00a0evil", "non-ASCII-space whitespace"),
    ):
        with monkeypatch.context() as mp_r100_env:
            pr_spy_calls: list[object] = []
            mp_r100_env.setattr(
                cli,
                "_plugin_root_from",
                lambda v, _c=pr_spy_calls: (_c.append(v), Path("/should/not/run"))[1],
            )
            mp_r100_env.setenv("PACT_PLUGIN_ROOT", bad_env_val)
            pr_env, pr_env_rc = cli._resolve_cli_plugin_root(None)
            cap_pr_env = capsys.readouterr()
            assert pr_env is None and pr_env_rc == cli.EXIT_PROBLEM, (
                bad_env_val,
                pr_env,
                pr_env_rc,
                cap_pr_env,
            )
            assert pr_spy_calls == [], f"_plugin_root_from must not run on raw env failure: {pr_spy_calls}"
            assert "invalid PACT_PLUGIN_ROOT:" in cap_pr_env.err, cap_pr_env.err
            assert expected_phrase in cap_pr_env.err, (bad_env_val, cap_pr_env.err)
            assert bad_env_ch not in cap_pr_env.err, (bad_env_val, cap_pr_env.err)
    for devlink_path, devlink_phrase in (
        (Path("/tmp/\u202edevlink"), "control/bidi"),
        (Path("/tmp/\u00a0devlink"), "non-ASCII-space whitespace"),
    ):
        with monkeypatch.context() as mp_r101_dl:
            mp_r101_dl.delenv("PACT_PLUGIN_ROOT", raising=False)
            mp_r101_dl.setattr(cli, "_plugin_root_from", lambda _v, _p=devlink_path: _p)
            dl_pr, dl_rc = cli._resolve_cli_plugin_root(None)
            cap_dl = capsys.readouterr()
            assert dl_pr is None and dl_rc == cli.EXIT_PROBLEM, cap_dl
            assert "pact: invalid plugin root:" in cap_dl.err, cap_dl.err
            assert "PACT_PLUGIN_ROOT" not in cap_dl.err, cap_dl.err
            assert devlink_phrase in cap_dl.err, cap_dl.err
    with monkeypatch.context() as mp_r100_exp_env:
        mp_r100_exp_env.setenv("HOME", "/tmp/\u202eevil")
        mp_r100_exp_env.setenv("PACT_PLUGIN_ROOT", "~/plugin")
        pr_exp_env, pr_exp_env_rc = cli._resolve_cli_plugin_root(None)
        cap_pr_exp_env = capsys.readouterr()
        assert pr_exp_env is None and pr_exp_env_rc == cli.EXIT_PROBLEM, cap_pr_exp_env
        assert "pact: invalid PACT_PLUGIN_ROOT:" in cap_pr_exp_env.err, cap_pr_exp_env.err
        assert "\u202e" not in cap_pr_exp_env.err, cap_pr_exp_env.err
    with monkeypatch.context() as mp_r100_exc:
        mp_r100_exc.setattr(
            cli,
            "_load_surface_document",
            lambda _ref: (_ for _ in ()).throw(
                ValueError("bad \x1b[31mANSI\x1b[0m and \u202ebidi")
            ),
        )
        rc_exc_san = cli.main(["upstream", "diff", "a.json", "b.json"])
        cap_exc_san = capsys.readouterr()
        assert rc_exc_san == cli.EXIT_PROBLEM, cap_exc_san
        assert "\x1b" not in cap_exc_san.err and "\u202e" not in cap_exc_san.err, (
            cap_exc_san.err
        )
        assert "bad ANSI and bidi" in cap_exc_san.err, cap_exc_san.err

    # R101-TST-N2: top-level main() PactHarnessError handler (cli.py:4629) sanitizes ANSI/bidi/ZW.
    with monkeypatch.context() as mp_r101_phe:
        from pact_harness.errors import PactHarnessError as _PactHarnessErrorR101

        mp_r101_phe.setattr(
            cli,
            "normalize_adapter_id",
            lambda _a: (_ for _ in ()).throw(
                _PactHarnessErrorR101("boom \x1b[31mRED\x1b[0m \u202ebidi\u200b")
            ),
        )
        rc_phe = cli.main(["capabilities", "--adapter", "dsh"])
        cap_phe = capsys.readouterr()
        assert rc_phe == cli.EXIT_PROBLEM, cap_phe
        assert "\x1b" not in cap_phe.err and "\u202e" not in cap_phe.err and "\u200b" not in cap_phe.err, (
            cap_phe.err
        )
        assert "pact: boom RED bidi" in cap_phe.err, cap_phe.err

    # R101-SEC-N2: invalid --mode and --role preflight errors are bounded and sanitized.
    import argparse as _argparse_r101

    huge_mode = "\x1b[31m" + "M" * 200 + "\u202e"
    huge_role = "\x1b[31m" + "R" * 200 + "\u200e"
    norm_m, err_m = cli_ag_r100._preflight_antigravity_install_args(
        _argparse_r101.Namespace(mode=huge_mode, role=None)
    )
    assert norm_m is None and err_m is not None
    assert "\x1b" not in err_m and "\u202e" not in err_m and "[truncated]" in err_m and len(err_m) < 160, err_m
    norm_r, err_r = cli_ag_r100._preflight_antigravity_install_args(
        _argparse_r101.Namespace(mode=None, role=huge_role)
    )
    assert norm_r is None and err_r is not None
    assert "\x1b" not in err_r and "\u200e" not in err_r and "[truncated]" in err_r and len(err_r) < 160, err_r

    # COLD-R101-N2: _validate_hook_shim_command (:1640) and _explicit_warm_socket_stale_findings (:3631)
    # preserve consecutive ASCII spaces ("My  Work") while stripping controls/bidi/ZW.
    shim_mw_err = cli._validate_hook_shim_command(
        "/tmp/My  Work/evil\x1b[31m\u200e.py --arg", tmp_path
    )
    assert shim_mw_err is not None and "/tmp/My  Work/evil.py --arg" in shim_mw_err, shim_mw_err
    assert "\x1b" not in shim_mw_err and "\u200e" not in shim_mw_err, shim_mw_err
    with monkeypatch.context() as mp_r101_ws:
        from pact_harness.runtime import worker_identity as _wi_r101

        mp_r101_ws.setattr(
            _wi_r101,
            "stale_findings_for_socket",
            lambda *_a, **_kw: ["stale worker at /tmp/My  Work/ag-123456789abc.sock \x1b[31m\u200e\u200b"],
        )
        ws_findings = cli._explicit_warm_socket_stale_findings(
            Path("/tmp/My  Work/ag-123456789abc.sock"), tmp_path, tmp_path
        )
    assert len(ws_findings) == 1 and "/tmp/My  Work/ag-123456789abc.sock" in ws_findings[0], ws_findings
    assert all(ch not in ws_findings[0] for ch in ("\x1b", "\u200e", "\u200b")), ws_findings

    sr_bidi_path, sr_bidi_rc = cli._resolve_cli_state_root("/tmp/\u200fevil")
    cap_sr_bidi = capsys.readouterr()
    assert sr_bidi_path is None and sr_bidi_rc == cli.EXIT_USAGE, cap_sr_bidi
    assert "control/bidi" in cap_sr_bidi.err, cap_sr_bidi.err
    assert "\u200f" not in cap_sr_bidi.err, cap_sr_bidi.err

    with monkeypatch.context() as mp_r99_bidi:
        mp_r99_bidi.setenv("HOME", "/tmp/\u061cevil")
        sr_exp_bidi, sr_exp_bidi_rc = cli._resolve_cli_state_root("~/state")
        cap_sr_exp_bidi = capsys.readouterr()
        assert sr_exp_bidi is None and sr_exp_bidi_rc == cli.EXIT_USAGE, cap_sr_exp_bidi
        assert "\u061c" not in cap_sr_exp_bidi.err, cap_sr_exp_bidi.err

        pr_exp_bidi, pr_exp_bidi_rc = cli._resolve_cli_plugin_root("~/plugin")
        cap_pr_exp_bidi = capsys.readouterr()
        assert pr_exp_bidi is None and pr_exp_bidi_rc == cli.EXIT_USAGE, cap_pr_exp_bidi
        assert "\u061c" not in cap_pr_exp_bidi.err, cap_pr_exp_bidi.err

        vsd_p, vsd_err, _ = cli._validate_strict_dir_path(
            "~/state", label="--state-root", env={"HOME": "/tmp/\u061cevil"}
        )
        assert vsd_p is None and vsd_err is not None and "\u061c" not in vsd_err, vsd_err

    rc_doc_bidi = cli.main(
        ["doctor", "--adapter", "antigravity", "--state-root", "/tmp/\u200fevil", "--json"]
    )
    cap_doc_bidi = capsys.readouterr()
    assert rc_doc_bidi == cli.EXIT_PROBLEM, cap_doc_bidi
    doc_bidi = json.loads(cap_doc_bidi.out)
    assert any(
        e.startswith("invalid_state_root:") and "/tmp/evil" in e for e in doc_bidi["errors"]
    ), doc_bidi["errors"]
    for hidden_ch in ("\u061c", "\u200e", "\u200f", "\u200b", "\u2060", "\ufeff"):
        escaped_ch = f"\\u{ord(hidden_ch):04x}"
        assert escaped_ch not in cap_doc_bidi.out and hidden_ch not in cap_doc_bidi.err, (
            hidden_ch,
            cap_doc_bidi,
        )
        assert all(hidden_ch not in e for e in doc_bidi["errors"]), (
            hidden_ch,
            doc_bidi["errors"],
        )
        assert all(hidden_ch not in w for w in doc_bidi["warnings"]), (
            hidden_ch,
            doc_bidi["warnings"],
        )


def test_r102_r105_diagnostic_sinks_preserve_double_spaces_and_strict_ascii_streams(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """R102-ARCH-N1, COLD-R102-N1, R104-N1/COD-S2/COD-N2, R105-TEST-S4: OSError/ValueError diagnostic sinks preserve consecutive ASCII spaces and survive strict ASCII streams."""
    from pact_harness import cli_antigravity as cli_ag_r100

    _setup_r62_cli_env(tmp_path, monkeypatch, home_name="home-r102-mw")
    r88_agy, _r88_state, _r88_inst_res, _r88_cfg_path, _r88_orig_cfg = (
        _install_r88_antigravity_fixture(tmp_path, capsys, prefix="r102-mw")
    )

    # R102-ARCH-N1 + COLD-R102-N1 + R102-SEC-S2 + R102-COD-N1:
    # 1) _forge_scrub_surrogates reuses runtime.decode.scrub_surrogates directly.
    from pact_harness.runtime import decode as _decode_r102

    assert cli_ag_r100._forge_scrub_surrogates is _decode_r102.scrub_surrogates
    assert cli._forge_scrub_surrogates is _decode_r102.scrub_surrogates

    # 2) COLD-R102-N1: OSError diagnostic sinks in cli_antigravity preserve consecutive
    # ASCII spaces ("My  Work") while stripping ANSI/bidi and normalizing tabs/newlines.
    import errno as _errno_r102

    with monkeypatch.context() as mp_r102_mcp:
        mp_r102_mcp.setattr(
            cli_ag_r100,
            "_validate_antigravity_mcp_command",
            lambda *_a, **_kw: (sys.executable, None),
        )
        mp_r102_mcp.setattr(
            cli_ag_r100.subprocess,
            "run",
            lambda *_a, **_kw: (_ for _ in ()).throw(
                OSError("cannot exec /tmp/My  Work/\x1b[31m\u202ebad\tline\nnext")
            ),
        )
        mcp_mw_res = cli_ag_r100._probe_antigravity_mcp_server(
            sys.executable,
            ["-P", "-m", "pact_harness", "mcp", "serve", "--adapter", "antigravity"],
            {},
            cwd=str(tmp_path),
            base_env=dict(os.environ),
        )
    assert mcp_mw_res["ok"] is False, mcp_mw_res
    assert "/tmp/My  Work/bad line next" in mcp_mw_res["error"], mcp_mw_res
    assert "\x1b" not in mcp_mw_res["error"] and "\u202e" not in mcp_mw_res["error"]

    with monkeypatch.context() as mp_r102_shim:
        mp_r102_shim.setattr(
            cli_ag_r100.os,
            "open",
            lambda *_a, **_kw: (_ for _ in ()).throw(
                OSError(
                    _errno_r102.EACCES,
                    "denied /tmp/My  Work/\x1b[31m\u202epact-hook.py\nmore",
                )
            ),
        )
        direct_mw_err = cli_ag_r100._verify_direct_hook_shim_executable_nofollow(
            tmp_path / "My  Work"
        )
    assert direct_mw_err is not None and "/tmp/My  Work/pact-hook.py more" in direct_mw_err, direct_mw_err
    assert "\x1b" not in direct_mw_err and "\u202e" not in direct_mw_err

    # R104 N1 / M19-06c,d,e + COLD-R104-N2 / R104-COD-S2: preserve "My  Work" consecutive
    # ASCII spaces across _read_plugin_json_nofollow, _verify_antigravity_hook_shim_nofollow,
    # _validate_antigravity_parity_matrix, and cli.py OSError diagnostic sinks.
    mw_dir_fd = os.open(str(tmp_path), os.O_RDONLY)
    try:
        with monkeypatch.context() as mp_m19c:
            mp_m19c.setattr(
                cli_ag_r100.os,
                "open",
                lambda *_a, **_kw: (_ for _ in ()).throw(
                    OSError(
                        _errno_r102.EACCES,
                        "denied /tmp/My  Work/\x1b[31m\u202eplugin.json\nline",
                    )
                ),
            )
            pj_doc, pj_err, pj_existed = cli_ag_r100._read_plugin_json_nofollow(
                mw_dir_fd, "plugin.json"
            )
        assert pj_doc is None and pj_existed is True and pj_err is not None
        assert "/tmp/My  Work/plugin.json line" in pj_err, pj_err
        assert "\x1b" not in pj_err and "\u202e" not in pj_err

        with monkeypatch.context() as mp_m19d:
            mp_m19d.setattr(
                cli_ag_r100.os,
                "open",
                lambda *_a, **_kw: (_ for _ in ()).throw(
                    OSError(
                        _errno_r102.EACCES,
                        "denied /tmp/My  Work/\x1b[31m\u202escripts\nline",
                    )
                ),
            )
            hs_err = cli_ag_r100._verify_antigravity_hook_shim_nofollow(
                mw_dir_fd, tmp_path / "My  Work"
            )
        assert hs_err is not None and "/tmp/My  Work/scripts line" in hs_err, hs_err
        assert "\x1b" not in hs_err and "\u202e" not in hs_err
    finally:
        os.close(mw_dir_fd)

    mw_parity_root = tmp_path / "My  Work"
    mw_parity_file = mw_parity_root / "docs" / "conformance" / "antigravity-parity-matrix.json"
    mw_parity_file.parent.mkdir(parents=True, exist_ok=True)
    mw_parity_file.write_text("{}\n", encoding="utf-8")
    orig_read_text_r104 = Path.read_text

    def _boom_parity_read(self: Path, *args: object, **kwargs: object) -> str:
        if self == mw_parity_file:
            raise OSError("cannot read /tmp/My  Work/\x1b[31m\u202ematrix.json\nline")
        return orig_read_text_r104(self, *args, **kwargs)  # type: ignore[arg-type]

    with monkeypatch.context() as mp_m19e:
        mp_m19e.setattr(Path, "read_text", _boom_parity_read)
        pm_doc, pm_probs = cli_ag_r100._validate_antigravity_parity_matrix(mw_parity_root)
    assert pm_doc is None and len(pm_probs) == 1, pm_probs
    assert "/tmp/My  Work/matrix.json line" in pm_probs[0], pm_probs
    assert "\x1b" not in pm_probs[0] and "\u202e" not in pm_probs[0]

    # COLD-R104-N2 / R104-COD-S2: representative cli.py OSError diagnostic sinks preserve "My  Work".
    with monkeypatch.context() as mp_r104_jr:
        mp_r104_jr.setattr(
            cli,
            "scan_journals",
            lambda *_a, **_kw: (_ for _ in ()).throw(
                OSError("unreadable /tmp/My  Work/\x1b[31m\u202ej.jsonl\nmore")
            ),
        )
        jr_mw = cli._journal_report(tmp_path / "My  Work")
    assert jr_mw["scanned"] is False and "My  Work/j.jsonl more" in str(jr_mw["scan_error"]), jr_mw
    assert "\x1b" not in str(jr_mw["scan_error"]) and "\u202e" not in str(jr_mw["scan_error"])

    with monkeypatch.context() as mp_r104_wi:
        from pact_harness.runtime import worker_identity as _wi_r104

        mp_r104_wi.setenv("ANTIGRAVITY_CONFIG_DIR", str(r88_agy))
        mp_r104_wi.setattr(
            _wi_r104,
            "stale_worker_findings",
            lambda *_a, **_kw: (_ for _ in ()).throw(
                OSError("cannot stat /tmp/My  Work/worker.pid")
            ),
        )
        mp_r104_wi.setattr(
            cli,
            "scan_journals",
            lambda *_a, **_kw: (_ for _ in ()).throw(
                OSError("cannot scan /tmp/My  Work/journals")
            ),
        )
        mp_r104_wi.setattr(
            cli,
            "resolve_safe_home",
            lambda *_a, **_kw: (_ for _ in ()).throw(
                ValueError("invalid home /tmp/My  Work/home")
            ),
        )
        rc_mw_doc = cli.main(["doctor", "--adapter", "antigravity"])
        cap_mw_doc = capsys.readouterr()
    assert rc_mw_doc in (cli.EXIT_OK, cli.EXIT_PROBLEM), cap_mw_doc
    assert "My  Work/worker.pid" in cap_mw_doc.out, cap_mw_doc.out
    journal_lines_mw = [
        ln for ln in cap_mw_doc.out.splitlines() if ln.startswith("journal")
    ]
    assert len(journal_lines_mw) == 1 and "My  Work/journals" in journal_lines_mw[0], (
        journal_lines_mw,
        cap_mw_doc.out,
    )
    assert "My  Work/home" in cap_mw_doc.out, cap_mw_doc.out

    # R105-TEST-S4 (C21-09g + C21-09i): focused "My  Work" double-space preservation
    # assertions for _cmd_install (resolve_state_root + ensure_venv) and _cmd_doctor
    # (non-antigravity resolve_state_root, state_contract PactHarnessError, activation_error).
    from pact_harness.errors import PactHarnessError as _PactHarnessErrorR105
    from pact_harness.install import venv as _venv_r105
    from pact_harness import state_contract as _sc_r105

    with monkeypatch.context() as mp_r105_inst_sr:
        mp_r105_inst_sr.setattr(
            cli,
            "resolve_state_root",
            lambda *_a, **_kw: (_ for _ in ()).throw(
                ValueError("cannot resolve /tmp/My  Work/inst-state")
            ),
        )
        rc_mw_inst_sr = cli.main(["install", "dsh", "--venv"])
        cap_mw_inst_sr = capsys.readouterr()
    assert rc_mw_inst_sr == cli.EXIT_PROBLEM, cap_mw_inst_sr
    assert "My  Work/inst-state" in cap_mw_inst_sr.err, cap_mw_inst_sr.err

    with monkeypatch.context() as mp_r105_inst_v:
        mp_r105_inst_v.setattr(
            _venv_r105,
            "ensure_venv",
            lambda *_a, **_kw: (_ for _ in ()).throw(
                OSError("cannot create /tmp/My  Work/inst-venv")
            ),
        )
        rc_mw_inst_v = cli.main(
            [
                "install",
                "dsh",
                "--venv",
                "--state-root",
                str(tmp_path / "r105-mw-venv-sr"),
            ]
        )
        cap_mw_inst_v = capsys.readouterr()
    assert rc_mw_inst_v == cli.EXIT_PROBLEM, cap_mw_inst_v
    assert "My  Work/inst-venv" in cap_mw_inst_v.err, cap_mw_inst_v.err

    with monkeypatch.context() as mp_r105_doc_sr:
        mp_r105_doc_sr.setattr(
            cli,
            "resolve_state_root",
            lambda *_a, **_kw: (_ for _ in ()).throw(
                ValueError("bad /tmp/My  Work/doc-dsh-state")
            ),
        )
        rc_mw_doc_sr = cli.main(["doctor", "--adapter", "dsh"])
        cap_mw_doc_sr = capsys.readouterr()
    assert rc_mw_doc_sr == cli.EXIT_PROBLEM, cap_mw_doc_sr
    assert "My  Work/doc-dsh-state" in cap_mw_doc_sr.err, cap_mw_doc_sr.err

    with monkeypatch.context() as mp_r105_doc_sc:
        mp_r105_doc_sc.setenv("ANTIGRAVITY_CONFIG_DIR", str(r88_agy))
        mp_r105_doc_sc.setattr(
            _sc_r105,
            "contract_payload",
            lambda *_a, **_kw: (_ for _ in ()).throw(
                _PactHarnessErrorR105("bad /tmp/My  Work/doc-contract")
            ),
        )
        rc_mw_doc_sc = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        cap_mw_doc_sc = capsys.readouterr()
    assert rc_mw_doc_sc == cli.EXIT_PROBLEM, cap_mw_doc_sc
    doc_mw_sc = json.loads(cap_mw_doc_sc.out)
    assert any(
        "state_contract_error:" in e and "My  Work/doc-contract" in e
        for e in doc_mw_sc["errors"]
    ), doc_mw_sc["errors"]

    with monkeypatch.context() as mp_r105_doc_act:
        mp_r105_doc_act.setenv("ANTIGRAVITY_CONFIG_DIR", str(r88_agy))
        mp_r105_doc_act.setattr(
            cli,
            "_read_antigravity_activation",
            lambda *_a, **_kw: (
                None,
                "cannot read /tmp/My  Work/doc-activation.json",
                ["activation_unreadable: /tmp/My  Work/doc-activation.json"],
            ),
        )
        rc_mw_doc_act = cli.main(["doctor", "--adapter", "antigravity"])
        cap_mw_doc_act = capsys.readouterr()
    assert rc_mw_doc_act == cli.EXIT_PROBLEM, cap_mw_doc_act
    act_lines_mw = [
        ln for ln in cap_mw_doc_act.out.splitlines() if ln.startswith("activation")
    ]
    assert (
        len(act_lines_mw) == 1
        and "My  Work/doc-activation.json" in act_lines_mw[0]
    ), (act_lines_mw, cap_mw_doc_act.out)

    # R104-COD-N2: text-mode pact doctor stdout/stderr survives strict ASCII stream with U+FFFD.
    ascii_doc_buf = io.BytesIO()
    ascii_doc_stream = io.TextIOWrapper(ascii_doc_buf, encoding="ascii", errors="strict")
    with monkeypatch.context() as mp_r104_ascii:
        mp_r104_ascii.setenv("ANTIGRAVITY_CONFIG_DIR", str(r88_agy))
        mp_r104_ascii.setattr(sys, "stdout", ascii_doc_stream)
        mp_r104_ascii.setattr(
            cli,
            "resolve_safe_home",
            lambda *_a, **_kw: (_ for _ in ()).throw(
                ValueError("invalid home /tmp/bad\ud800/home — café")
            ),
        )
        rc_ascii_doc = cli.main(["doctor", "--adapter", "antigravity"])
    ascii_doc_stream.flush()
    assert rc_ascii_doc in (cli.EXIT_OK, cli.EXIT_PROBLEM)
    ascii_doc_text = ascii_doc_buf.getvalue().decode("ascii")
    assert "pact-harness doctor" in ascii_doc_text and "bad?/home" in ascii_doc_text, ascii_doc_text

    ascii_err_buf = io.BytesIO()
    ascii_err_stream = io.TextIOWrapper(ascii_err_buf, encoding="ascii", errors="strict")
    with monkeypatch.context() as mp_r104_ascii_err:
        mp_r104_ascii_err.setattr(sys, "stderr", ascii_err_stream)
        cli._safe_print("early \ufffd — err", file=sys.stderr)
    ascii_err_stream.flush()
    assert "early ? ? err" in ascii_err_buf.getvalue().decode("ascii")


def test_r101_r102_github_readiness_vendor_install_uninstall_and_mcp_env_sanitization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """R102-SEC-S2, R102-COD-N1, R101-SEC-S1/R102-TST-N2, R101-SEC-N3: sanitize github command, vendor payload, install/uninstall text output, and non-dict MCP env."""
    import argparse as _argparse_r101

    from pact_harness import cli_antigravity as cli_ag_r100

    _setup_r62_cli_env(tmp_path, monkeypatch, home_name="home-r101-gh")
    r88_agy, _r88_state, r88_inst_res, _r88_cfg_path, _r88_orig_cfg = (
        _install_r88_antigravity_fixture(tmp_path, capsys, prefix="r101-gh")
    )

    # 3) R102-SEC-S2: _github_readiness sanitizes "command" across all non-None shutil.which arms.
    bad_gh_cmd = "/tmp/bad\x1b[31m\u202e/gh\x1b[0m"
    for probe_res, reach_res, expected_state in (
        ((None, "", True), None, "unreachable"),
        ((None, "exec failed", False), None, "unavailable"),
        ((1, "not logged in", False), ("reachable", "ok"), "unauthenticated"),
        ((1, "not logged in", False), ("unreachable", "down"), "unreachable"),
        ((1, "not logged in", False), ("unavailable", "enoent"), "unavailable"),
        ((1, "not logged in", False), ("no-credentials", "none"), "unauthenticated"),
        ((1, "not logged in", False), ("ambiguous", "odd"), "unreachable"),
        ((0, "ok", False), ("unavailable", "enoent"), "unavailable"),
        ((0, "ok", False), ("unreachable", "down"), "unreachable"),
        ((0, "ok", False), ("reachable", "4999/5000"), "ready"),
    ):
        with monkeypatch.context() as mp_r102_gh:
            mp_r102_gh.setattr(cli.shutil, "which", lambda _c: "/usr/bin/gh")
            mp_r102_gh.setattr(cli, "_github_probe", lambda *_a, _r=probe_res: _r)
            if reach_res is not None:
                mp_r102_gh.setattr(
                    cli, "_github_reachability", lambda *_a, _r=reach_res: _r
                )
            gh_rep = cli._github_readiness(bad_gh_cmd)
        assert gh_rep["state"] == expected_state, (probe_res, reach_res, gh_rep)
        assert gh_rep["command"] == "/tmp/bad/gh", gh_rep
        assert "\x1b" not in gh_rep["command"] and "31m" not in gh_rep["command"] and "\u202e" not in gh_rep["command"]

    # 4) R102-COD-N1: doctor --json sanitizes payload["vendor"]["path"] and payload["vendor"]["problems"].
    from pact_harness.vendor import VendorState as _VendorStateR102

    with monkeypatch.context() as mp_r102_vend:
        mp_r102_vend.setenv("ANTIGRAVITY_CONFIG_DIR", str(r88_agy))
        mp_r102_vend.setattr(
            cli,
            "inspect_vendor",
            lambda _r, _p: _VendorStateR102(
                path=Path("/tmp/vend\x1b[31m\u202e\u200b/My  Work"),
                exists=True,
                commit="abc123456789",
                describe="v1.0.0",
                dirty=False,
                gitlink_commit="abc123456789",
                problems=("bad \x1b[31mvendor\x1b[0m\u202e\u200b at /tmp/My  Work\nline",),
            ),
        )
        rc_r102_vend = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        cap_r102_vend = capsys.readouterr()
    assert rc_r102_vend == cli.EXIT_PROBLEM, cap_r102_vend
    for esc in ("\\u001b", "\\u202e", "\\u200b"):
        assert esc not in cap_r102_vend.out, (esc, cap_r102_vend.out)
    doc_r102_vend = json.loads(cap_r102_vend.out)
    assert doc_r102_vend["vendor"]["path"] == "/tmp/vend/My  Work", doc_r102_vend["vendor"]
    assert doc_r102_vend["vendor"]["problems"] == [
        "bad vendor at /tmp/My  Work line"
    ], doc_r102_vend["vendor"]

    # R101-SEC-S1 + R102-TST-N2: _cmd_install_antigravity and _cmd_uninstall_antigravity sanitize ALL
    # text-mode printed scope, paths, skipped_skills, and notes.
    import types as _types_r101
    from pact_harness.install import antigravity as _inst_ag_r101

    r101_fake_norm = cli_ag_r100._NormalizedAntigravityInstallArgs(
        scope="global",
        antigravity_home=tmp_path,
        target=None,
        plugin_root=tmp_path,
        state_root=tmp_path,
        python=sys.executable,
    )
    r101_poison = "\x1b[31m\u202e\u200e\u200b\ufeff"
    r101_fake_inst = _types_r101.SimpleNamespace(
        scope=f"global-{r101_poison}",
        plugin_dir=f"/tmp/plug-{r101_poison}-dir",
        config_path=f"/tmp/cfg-{r101_poison}.json",
        hooks_path=f"/tmp/hooks-{r101_poison}.json",
        rules_path=f"/tmp/rules-{r101_poison}.md",
        mcp_config_path=f"/tmp/mcp-{r101_poison}.json",
        mode="shadow",
        enforce_gates=("git_commit_check",),
        gates={},
        default_role="unknown",
        state_root=f"/tmp/state-{r101_poison}-root",
        warm_socket=f"/tmp/warm-{r101_poison}.sock",
        agents=("pact-orchestrator",),
        command_skills=(),
        vendored_skills=(),
        skipped_skills=(f"skill-{r101_poison}-skip",),
        notes=(f"warning: warn-{r101_poison}-msg", f"plain-{r101_poison}-note"),
    )
    with monkeypatch.context() as mp_r101_stdout:
        mp_r101_stdout.setattr(
            cli_ag_r100,
            "_preflight_antigravity_install_args",
            lambda _a: (r101_fake_norm, None),
        )
        mp_r101_stdout.setattr(_inst_ag_r101, "install_antigravity", lambda *_a, **_kw: r101_fake_inst)
        rc_inst_txt = cli_ag_r100._cmd_install_antigravity(
            _argparse_r101.Namespace(
                scope="global",
                antigravity_home=str(tmp_path),
                target=None,
                plugin_root=None,
                state_root=None,
                python=None,
                mode=None,
                enforce_gate=None,
                role=None,
                reset=False,
                no_mcp=False,
                no_skills=False,
                venv=False,
                json=False,
            )
        )
        cap_inst_txt = capsys.readouterr()
    assert rc_inst_txt == cli.EXIT_OK, cap_inst_txt
    for bad_ch in ("\x1b", "\u202e", "\u200e", "\u200b", "\ufeff"):
        assert bad_ch not in cap_inst_txt.out, (bad_ch, cap_inst_txt.out)
    for expected_tok in (
        "(global-)",
        "/tmp/plug--dir",
        "/tmp/cfg-.json",
        "/tmp/hooks-.json",
        "/tmp/rules-.md",
        "/tmp/mcp-.json",
        "/tmp/state--root",
        "/tmp/warm-.sock",
        "skill--skip",
        "warn--msg",
        "plain--note",
    ):
        assert expected_tok in cap_inst_txt.out, (expected_tok, cap_inst_txt.out)

    r101_fake_uninst = _types_r101.SimpleNamespace(
        scope=f"global-{r101_poison}",
        plugin_dir=f"/tmp/uninst-{r101_poison}-dir",
        removed=True,
        notes=(f"uninst-{r101_poison}-note",),
    )
    with monkeypatch.context() as mp_r101_uninst:
        mp_r101_uninst.setattr(
            _inst_ag_r101, "uninstall_antigravity", lambda *_a, **_kw: r101_fake_uninst
        )
        rc_uninst_txt = cli_ag_r100._cmd_uninstall_antigravity(
            _argparse_r101.Namespace(
                scope="global",
                antigravity_home=str(tmp_path),
                target=None,
                json=False,
            )
        )
        cap_uninst_txt = capsys.readouterr()
    assert rc_uninst_txt == cli.EXIT_OK, cap_uninst_txt
    for bad_ch in ("\x1b", "\u202e", "\u200e", "\u200b", "\ufeff"):
        assert bad_ch not in cap_uninst_txt.out, (bad_ch, cap_uninst_txt.out)
    assert (
        "(global-)" in cap_uninst_txt.out
        and "/tmp/uninst--dir" in cap_uninst_txt.out
        and "uninst--note" in cap_uninst_txt.out
    ), cap_uninst_txt.out

    # R101-SEC-N3: non-dict mcp_config.json pact server env emits antigravity_mcp_config_invalid
    # WITHOUT emitting a spurious antigravity_mcp_env_incomplete warning even when stateRoot is pinned.
    r101_n3_mcp_path = Path(r88_inst_res["mcp_config_path"])
    r101_n3_orig_mcp = r101_n3_mcp_path.read_text(encoding="utf-8")
    try:
        r101_n3_bad_mcp = json.loads(r101_n3_orig_mcp)
        r101_n3_bad_mcp["mcpServers"]["pact"]["env"] = ["not", "a", "dict"]
        r101_n3_mcp_path.write_text(json.dumps(r101_n3_bad_mcp, indent=2) + "\n", encoding="utf-8")
        with monkeypatch.context() as mp_r101_n3:
            mp_r101_n3.setenv("ANTIGRAVITY_CONFIG_DIR", str(r88_agy))
            rc_n3 = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            cap_n3 = capsys.readouterr()
        assert rc_n3 == cli.EXIT_PROBLEM, cap_n3
        doc_n3 = json.loads(cap_n3.out)
        assert any(
            e.startswith("antigravity_mcp_config_invalid:") and "env must be a string map" in e
            for e in doc_n3["errors"]
        ), doc_n3["errors"]
        assert not any(
            w.startswith("antigravity_mcp_env_incomplete:") for w in doc_n3["warnings"]
        ), doc_n3["warnings"]
    finally:
        r101_n3_mcp_path.write_text(r101_n3_orig_mcp, encoding="utf-8")


def test_r94_r100_fresh_trailing_space_state_root_and_mcp_config_double_space_diagnostics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """COLD-R94-S1, COLD-R98-N1, R97-TST-N2, COLD-R99-N2, R99-COD-N3, R99-TST-M1, R100-COD-N2: fresh trailing-space state-root positive controls and MCP/config double-space diagnostics."""
    _setup_r62_cli_env(tmp_path, monkeypatch, home_name="home-r94-fresh")

    # COLD-R94-S1 positive controls:
    # (1) fresh NOT-YET-CREATED trailing-space --state-root installs and passes doctor cleanly;
    # (2) existing trailing-space state-root passes doctor even when an unrelated regular file
    #     OR symlink exists at the trimmed sibling path.
    r95_fresh_agy = tmp_path / "r95-fresh-sr-agy"
    r95_fresh_agy.mkdir()
    r95_fresh_trailing_sr = tmp_path / "r95-fresh-new-state "
    assert not r95_fresh_trailing_sr.exists()
    with monkeypatch.context() as mp_r95_s1:
        mp_r95_s1.delenv("PACT_HOME", raising=False)
        mp_r95_s1.setenv("ANTIGRAVITY_CONFIG_DIR", str(r95_fresh_agy))
        rc_fresh_inst = cli.main(
            [
                "install",
                "antigravity",
                "--antigravity-home",
                str(r95_fresh_agy),
                "--state-root",
                str(r95_fresh_trailing_sr),
                "--no-skills",
                "--json",
            ]
        )
        assert rc_fresh_inst == cli.EXIT_OK, capsys.readouterr()
        capsys.readouterr()
        assert not r95_fresh_trailing_sr.exists()
        rc_fresh_doc = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        cap_fresh_doc = capsys.readouterr()
        assert rc_fresh_doc == cli.EXIT_OK, cap_fresh_doc
        doc_fresh = json.loads(cap_fresh_doc.out)
        assert doc_fresh["errors"] == [], doc_fresh["errors"]
        assert doc_fresh["antigravity_plugin"]["warnings"] == [], (
            doc_fresh["antigravity_plugin"]["warnings"]
        )
        assert not any(
            w.startswith("antigravity_mcp_") for w in doc_fresh["warnings"]
        ), doc_fresh["warnings"]

        # Now create the trailing-space directory AND plant an unrelated regular file, then a
        # symlink, at the trimmed sibling path: doctor must STILL pass cleanly!
        r95_fresh_trailing_sr.mkdir()
        r95_trimmed_sibling = tmp_path / "r95-fresh-new-state"
        r95_trimmed_sibling.write_text("unrelated-regular-file\n", encoding="utf-8")
        rc_sib_reg = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        cap_sib_reg = capsys.readouterr()
        assert rc_sib_reg == cli.EXIT_OK, cap_sib_reg
        assert json.loads(cap_sib_reg.out)["errors"] == []

        r95_trimmed_sibling.unlink()
        r95_trimmed_sibling.symlink_to(r95_fresh_agy, target_is_directory=True)
        rc_sib_sym = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        cap_sib_sym = capsys.readouterr()
        assert rc_sib_sym == cli.EXIT_OK, cap_sib_sym
        assert json.loads(cap_sib_sym.out)["errors"] == []

        # COLD-R98-N1 + R97-TST-N2: consecutive ASCII spaces are preserved verbatim across
        # mcp_config.json --state-root/--plugin-root/env.PACT_HOME, pact-config.json stateRoot,
        # and sibling _sanitize_diagnostic_text sites (--state-root, --target, --antigravity-home,
        # PACT_HOME, ANTIGRAVITY_CONFIG_DIR).
        r97_plugin_dir = r95_fresh_agy / "plugins" / "pact"
        r97_mcp_path = r97_plugin_dir / "mcp_config.json"
        r97_cfg_path = r97_plugin_dir / "pact-config.json"
        r97_orig_mcp_text = r97_mcp_path.read_text(encoding="utf-8")
        r97_orig_cfg_text = r97_cfg_path.read_text(encoding="utf-8")
        r97_orig_mcp = json.loads(r97_orig_mcp_text)
        r97_orig_cfg = json.loads(r97_orig_cfg_text)
        r97_spaced_path = "  /tmp/My  Work  "
        try:
            # (1) mcp_config.json --state-root "  /tmp/My  Work  " (cli_antigravity.py:2707)
            mcp_bad_sr = json.loads(r97_orig_mcp_text)
            sr_args = list(mcp_bad_sr["mcpServers"]["pact"]["args"])
            if "--state-root" in sr_args:
                sr_args[sr_args.index("--state-root") + 1] = r97_spaced_path
            else:
                sr_args.extend(["--state-root", r97_spaced_path])
            mcp_bad_sr["mcpServers"]["pact"]["args"] = sr_args
            r97_mcp_path.write_text(json.dumps(mcp_bad_sr, indent=2) + "\n", encoding="utf-8")
            rc_mcp_sr = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            cap_mcp_sr = capsys.readouterr()
            assert rc_mcp_sr == cli.EXIT_PROBLEM, cap_mcp_sr
            doc_mcp_sr = json.loads(cap_mcp_sr.out)
            assert any(
                e.startswith("antigravity_mcp_args_invalid:")
                and f"{r97_spaced_path!r}" in e
                for e in doc_mcp_sr["errors"]
            ), doc_mcp_sr["errors"]

            # (2) mcp_config.json --plugin-root "  /tmp/My  Work  " (cli_antigravity.py:2674)
            mcp_bad_pr = json.loads(r97_orig_mcp_text)
            pr_args = list(mcp_bad_pr["mcpServers"]["pact"]["args"])
            if "--plugin-root" in pr_args:
                pr_args[pr_args.index("--plugin-root") + 1] = r97_spaced_path
            else:
                pr_args.extend(["--plugin-root", r97_spaced_path])
            mcp_bad_pr["mcpServers"]["pact"]["args"] = pr_args
            r97_mcp_path.write_text(json.dumps(mcp_bad_pr, indent=2) + "\n", encoding="utf-8")
            rc_mcp_pr = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            cap_mcp_pr = capsys.readouterr()
            assert rc_mcp_pr == cli.EXIT_PROBLEM, cap_mcp_pr
            doc_mcp_pr = json.loads(cap_mcp_pr.out)
            assert any(
                e.startswith("antigravity_mcp_plugin_root_missing:")
                and f"{r97_spaced_path!r}" in e
                for e in doc_mcp_pr["errors"]
            ), doc_mcp_pr["errors"]

            # (2b) COLD-R99-N2: mcp_config.json --plugin-root .../My  Work missing hooks/hooks.json
            #      reaches cli_antigravity.py:2683 (_sanitize_path_display) and preserves double spaces.
            r99_missing_pr = tmp_path / "r99-missing" / "My  Work"
            r99_missing_pr.mkdir(parents=True)
            mcp_missing_pr = json.loads(r97_orig_mcp_text)
            mpr_args = list(mcp_missing_pr["mcpServers"]["pact"]["args"])
            if "--plugin-root" in mpr_args:
                mpr_args[mpr_args.index("--plugin-root") + 1] = str(r99_missing_pr)
            else:
                mpr_args.extend(["--plugin-root", str(r99_missing_pr)])
            mcp_missing_pr["mcpServers"]["pact"]["args"] = mpr_args
            r97_mcp_path.write_text(json.dumps(mcp_missing_pr, indent=2) + "\n", encoding="utf-8")
            rc_mcp_mpr = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            cap_mcp_mpr = capsys.readouterr()
            assert rc_mcp_mpr == cli.EXIT_PROBLEM, cap_mcp_mpr
            doc_mcp_mpr = json.loads(cap_mcp_mpr.out)
            assert any(
                e.startswith("antigravity_mcp_plugin_root_missing:")
                and "missing hooks/hooks.json:" in e
                and "My  Work" in e
                for e in doc_mcp_mpr["errors"]
            ), doc_mcp_mpr["errors"]

            # R99-COD-N3: _expand_cli_tilde_path unexpandable home prefix preserves "My  Work" verbatim.
            exp_m_p, exp_m_err = cli._expand_cli_tilde_path("~/My  Work", env={"HOME": ""})
            assert exp_m_p is None and exp_m_err is not None
            assert "has unexpandable home prefix:" in exp_m_err and "~/My  Work" in exp_m_err, (
                exp_m_err
            )

            # (3) mcp_config.json env.PACT_HOME "  /tmp/My  Work  " (cli_antigravity.py:925)
            mcp_bad_env = json.loads(r97_orig_mcp_text)
            mcp_bad_env["mcpServers"]["pact"].setdefault("env", {})["PACT_HOME"] = r97_spaced_path
            r97_mcp_path.write_text(json.dumps(mcp_bad_env, indent=2) + "\n", encoding="utf-8")
            rc_mcp_env = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            cap_mcp_env = capsys.readouterr()
            assert rc_mcp_env == cli.EXIT_PROBLEM, cap_mcp_env
            doc_mcp_env = json.loads(cap_mcp_env.out)
            assert any(
                e.startswith("antigravity_mcp_env_unsafe:")
                and f"{r97_spaced_path!r}" in e
                for e in doc_mcp_env["errors"]
            ), doc_mcp_env["errors"]

            # (3b) R99-TST-M1: non-leading-space env.PACT_HOME "/tmp/My  Work/../bad" bypasses
            #      leading-whitespace short-circuit (:925) and directly hits :953
            #      (_sanitize_diagnostic_text(str(exc))), preserving "My  Work" verbatim.
            r99_dot_env_path = "/tmp/My  Work/../bad"
            mcp_dot_env = json.loads(r97_orig_mcp_text)
            mcp_dot_env["mcpServers"]["pact"].setdefault("env", {})["PACT_HOME"] = r99_dot_env_path
            r97_mcp_path.write_text(json.dumps(mcp_dot_env, indent=2) + "\n", encoding="utf-8")
            rc_mcp_dot_env = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            cap_mcp_dot_env = capsys.readouterr()
            assert rc_mcp_dot_env == cli.EXIT_PROBLEM, cap_mcp_dot_env
            doc_mcp_dot_env = json.loads(cap_mcp_dot_env.out)
            assert any(
                e.startswith("antigravity_mcp_env_unsafe:")
                and r99_dot_env_path in e
                for e in doc_mcp_dot_env["errors"]
            ), doc_mcp_dot_env["errors"]

            # (4) pact-config.json stateRoot "  /tmp/My  Work  " (cli_antigravity.py:2201/2263)
            r97_mcp_path.write_text(
                json.dumps(r97_orig_mcp, indent=2) + "\n", encoding="utf-8"
            )
            r97_cfg_path.write_text(
                json.dumps({**r97_orig_cfg, "stateRoot": r97_spaced_path}, indent=2) + "\n",
                encoding="utf-8",
            )
            rc_cfg_sr = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            cap_cfg_sr = capsys.readouterr()
            assert rc_cfg_sr == cli.EXIT_PROBLEM, cap_cfg_sr
            doc_cfg_sr = json.loads(cap_cfg_sr.out)
            assert any(
                e.startswith("antigravity_config_invalid:")
                and f"{r97_spaced_path!r}" in e
                for e in doc_cfg_sr["errors"]
            ), doc_cfg_sr["errors"]

            # R100-COD-N2 + COLD-R100-N4: pact-config.json pluginRoot missing hooks/hooks.json
            # preserves verbatim consecutive ASCII spaces ("My  Work") in doctor JSON errors.
            r100_my_work = tmp_path / "My  Work"
            r100_my_work.mkdir(exist_ok=True)
            r97_cfg_path.write_text(
                json.dumps({**r97_orig_cfg, "pluginRoot": str(r100_my_work)}, indent=2) + "\n",
                encoding="utf-8",
            )
            rc_cfg_pr_mw = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            cap_cfg_pr_mw = capsys.readouterr()
            assert rc_cfg_pr_mw == cli.EXIT_PROBLEM, cap_cfg_pr_mw
            doc_cfg_pr_mw = json.loads(cap_cfg_pr_mw.out)
            assert any(
                e.startswith("antigravity_plugin_root_missing:") and "My  Work" in e
                for e in doc_cfg_pr_mw["errors"]
            ), doc_cfg_pr_mw["errors"]
        finally:
            r97_mcp_path.write_text(r97_orig_mcp_text, encoding="utf-8")
            r97_cfg_path.write_text(r97_orig_cfg_text, encoding="utf-8")


def test_r97_r101_cli_flags_env_and_symlink_diagnostics_preserve_double_spaces(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """COLD-R98-N1 / R97-TST-N2 items (5)-(6), R100-COD-N2 / COLD-R100-N4, and R101-TST-S1: CLI flag, runtime install/uninstall, env, and symlink diagnostics preserve consecutive spaces."""
    _setup_r62_cli_env(tmp_path, monkeypatch, home_name="home-r97-flags")
    r95_fresh_agy, _r95_st, _r95_res, _r95_cfg_p, _r95_cfg = (
        _install_r88_antigravity_fixture(tmp_path, capsys, prefix="r97-fresh")
    )
    r93_agy, _r93_st, _r93_res, _r93_cfg_p, _r93_cfg = (
        _install_r88_antigravity_fixture(
            tmp_path, capsys, prefix="r93-unpinned", pinned_state=False
        )
    )
    r97_spaced_path = "  /tmp/My  Work  "
    monkeypatch.setenv("ANTIGRAVITY_CONFIG_DIR", str(r95_fresh_agy))

    # (5) Sibling --state-root, --target, and --antigravity-home exception display sites
    #     (preflight + install_antigravity/uninstall_antigravity _sanitize_diagnostic_text).
    for flag_lbl, argv_bad, expected_frag in (
        (
            "state_root_leading",
            [
                "install",
                "antigravity",
                "--antigravity-home",
                str(r95_fresh_agy),
                "--state-root",
                r97_spaced_path,
                "--no-skills",
                "--json",
            ],
            f"{r97_spaced_path!r}",
        ),
        (
            "state_root_dot_exc",
            [
                "install",
                "antigravity",
                "--antigravity-home",
                str(r95_fresh_agy),
                "--state-root",
                "/tmp/My  Work/../bad",
                "--no-skills",
                "--json",
            ],
            "/tmp/My  Work/../bad",
        ),
        (
            "target_leading",
            [
                "install",
                "antigravity",
                "--scope",
                "workspace",
                "--target",
                r97_spaced_path,
                "--no-skills",
                "--json",
            ],
            f"{r97_spaced_path!r}",
        ),
        (
            "agy_home_leading",
            [
                "install",
                "antigravity",
                "--antigravity-home",
                r97_spaced_path,
                "--no-skills",
                "--json",
            ],
            f"{r97_spaced_path!r}",
        ),
    ):
        rc_fl = cli.main(argv_bad)
        cap_fl = capsys.readouterr()
        assert rc_fl == cli.EXIT_PROBLEM, (flag_lbl, cap_fl)
        assert expected_frag in cap_fl.err, (flag_lbl, expected_frag, cap_fl.err)

    # Install / uninstall runtime AntigravityInstallError paths (_cmd_install/uninstall_antigravity)
    r97_target_file = tmp_path / "r97-target  file"
    r97_target_file.write_text("not-a-dir\n", encoding="utf-8")
    rc_t_inst = cli.main(
        [
            "install",
            "antigravity",
            "--scope",
            "workspace",
            "--target",
            str(r97_target_file),
            "--no-skills",
            "--json",
        ]
    )
    cap_t_inst = capsys.readouterr()
    assert rc_t_inst == cli.EXIT_PROBLEM, cap_t_inst
    assert "r97-target  file" in cap_t_inst.err, cap_t_inst.err

    r97_target_un = tmp_path / "r97-target  un"
    (r97_target_un / ".agents" / "plugins").mkdir(parents=True)
    (r97_target_un / ".agents" / "plugins" / "pact").write_text("file\n", encoding="utf-8")
    rc_t_un = cli.main(
        [
            "uninstall",
            "antigravity",
            "--scope",
            "workspace",
            "--target",
            str(r97_target_un),
            "--json",
        ]
    )
    cap_t_un = capsys.readouterr()
    assert rc_t_un == cli.EXIT_PROBLEM, cap_t_un
    assert "r97-target  un" in cap_t_un.err, cap_t_un.err

    r97_agy_file = tmp_path / "r97-agy  file"
    r97_agy_file.write_text("not-a-dir\n", encoding="utf-8")
    rc_a_inst = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(r97_agy_file),
            "--no-skills",
            "--json",
        ]
    )
    cap_a_inst = capsys.readouterr()
    assert rc_a_inst == cli.EXIT_PROBLEM, cap_a_inst
    assert "r97-agy  file" in cap_a_inst.err, cap_a_inst.err

    r97_agy_un = tmp_path / "r97-agy  un"
    (r97_agy_un / "plugins").mkdir(parents=True)
    (r97_agy_un / "plugins" / "pact").write_text("file\n", encoding="utf-8")
    rc_a_un = cli.main(
        [
            "uninstall",
            "antigravity",
            "--antigravity-home",
            str(r97_agy_un),
            "--json",
        ]
    )
    cap_a_un = capsys.readouterr()
    assert rc_a_un == cli.EXIT_PROBLEM, cap_a_un
    assert "r97-agy  un" in cap_a_un.err, cap_a_un.err

    # (6) PACT_HOME and ANTIGRAVITY_CONFIG_DIR + _resolve_validated_state_root exception paths
    with monkeypatch.context() as mp_r97_env:
        mp_r97_env.setenv("ANTIGRAVITY_CONFIG_DIR", str(r93_agy))
        mp_r97_env.setenv("PACT_HOME", r97_spaced_path)
        rc_ph_sp = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        cap_ph_sp = capsys.readouterr()
        assert rc_ph_sp == cli.EXIT_PROBLEM, cap_ph_sp
        doc_ph_sp = json.loads(cap_ph_sp.out)
        assert any(
            e.startswith("invalid_state_root:") and f"{r97_spaced_path!r}" in e
            for e in doc_ph_sp["errors"]
        ), doc_ph_sp["errors"]

        mp_r97_env.delenv("PACT_HOME", raising=False)
        for agy_env_lbl, agy_env_val, agy_env_frag in (
            ("leading_spaces", r97_spaced_path, f"{r97_spaced_path!r}"),
            ("resolve_exc", "/tmp/My  Work/../bad", "/tmp/My  Work/../bad"),
        ):
            mp_r97_env.setenv("ANTIGRAVITY_CONFIG_DIR", agy_env_val)
            rc_ag_sp = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            cap_ag_sp = capsys.readouterr()
            assert rc_ag_sp == cli.EXIT_PROBLEM, (agy_env_lbl, cap_ag_sp)
            doc_ag_sp = json.loads(cap_ag_sp.out)
            assert any(
                e.startswith("antigravity_home_invalid:") and agy_env_frag in e
                for e in doc_ag_sp["errors"]
            ), (agy_env_lbl, agy_env_frag, doc_ag_sp["errors"])

        mp_r97_env.delenv("ANTIGRAVITY_CONFIG_DIR", raising=False)
        from pact_harness import cli_antigravity as cli_ag_r97

        with monkeypatch.context() as mp_sr_home_exc:
            def _raise_bad_home(*_a: object, **_kw: object) -> Path:
                raise ValueError(f"bad home {r97_spaced_path!r}")

            mp_sr_home_exc.setattr(cli_ag_r97, "resolve_safe_home", _raise_bad_home)
            sr_h_obj, sr_h_err, _, _ = cli_ag_r97._resolve_validated_state_root(
                "antigravity", env={"HOME": str(tmp_path)}
            )
            assert sr_h_obj is None and sr_h_err is not None
            assert f"{r97_spaced_path!r}" in sr_h_err, sr_h_err

        with monkeypatch.context() as mp_sr_res_exc:
            def _raise_bad_sr(*_a: object, **_kw: object) -> Any:
                raise ValueError(f"bad state {r97_spaced_path!r}")

            mp_sr_res_exc.setattr(cli, "resolve_state_root", _raise_bad_sr)
            sr_r_obj, sr_r_err, _, _ = cli_ag_r97._resolve_validated_state_root(
                "antigravity", env={"HOME": str(tmp_path)}
            )
            assert sr_r_obj is None and sr_r_err is not None
            assert f"{r97_spaced_path!r}" in sr_r_err, sr_r_err

    # R100-COD-N2 + COLD-R100-N4: _validate_antigravity_cli_path symlink errors
    # preserve verbatim "My  Work" across direct, normalized, and leaf symlink paths.
    r100_mw_base = tmp_path / "My  Work"
    r100_mw_base.mkdir(exist_ok=True)
    r100_mw_target = r100_mw_base / "real-dir"
    r100_mw_target.mkdir(exist_ok=True)
    r100_mw_sym = r100_mw_base / "sym-dir"
    if not r100_mw_sym.is_symlink():
        r100_mw_sym.symlink_to(r100_mw_target, target_is_directory=True)
    # (a) direct symlink (expanded.is_symlink())
    sym_p1, sym_err1 = cli._validate_antigravity_cli_path(str(r100_mw_sym), "--target")
    assert sym_p1 is None and sym_err1 is not None and "My  Work" in sym_err1, sym_err1
    # (b) normalized symlink via relative "." when Path.cwd() resolves to r100_mw_sym:
    # expanded = Path(".") has expanded.is_symlink() == False, then norm_path = Path.cwd() / norm_path
    # hits norm_path.is_symlink() at cli_antigravity.py:4313 and preserves "My  Work" (R101-TST-S1).
    with monkeypatch.context() as mp_mw_cwd:
        mp_mw_cwd.setattr(Path, "cwd", lambda: r100_mw_sym)
        sym_p2, sym_err2 = cli._validate_antigravity_cli_path(".", "--target")
    assert sym_p2 is None and sym_err2 is not None, (sym_p2, sym_err2)
    assert str(r100_mw_sym) in sym_err2 and "My  Work" in sym_err2, sym_err2
    # (c) leaf symlink (current.is_symlink())
    r100_mw_home = r100_mw_base / "agy-home"
    (r100_mw_home / "plugins").mkdir(parents=True, exist_ok=True)
    r100_mw_leaf = r100_mw_home / "plugins" / "pact"
    if not r100_mw_leaf.is_symlink():
        r100_mw_leaf.symlink_to(r100_mw_target, target_is_directory=True)
    sym_p3, sym_err3 = cli._validate_antigravity_cli_path(
        str(r100_mw_home), "--antigravity-home", leaf_parts=("plugins", "pact")
    )
    assert sym_p3 is None and sym_err3 is not None and "My  Work" in sym_err3, sym_err3
    # (d) not-dir path error in doctor preserves verbatim "My  Work"
    r100_mw_notdir = r100_mw_base / "not-a-dir"
    r100_mw_notdir.write_text("file\n", encoding="utf-8")
    with monkeypatch.context() as mp_mw_nd:
        mp_mw_nd.setenv("ANTIGRAVITY_CONFIG_DIR", str(r100_mw_notdir))
        rc_mw_nd = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        cap_mw_nd = capsys.readouterr()
    assert rc_mw_nd == cli.EXIT_PROBLEM, cap_mw_nd
    doc_mw_nd = json.loads(cap_mw_nd.out)
    assert any(
        e.startswith("antigravity_home_not_dir:") and "My  Work" in e
        for e in doc_mw_nd["errors"]
    ), doc_mw_nd["errors"]


def test_cli_antigravity_hook_bad_flags_fail_closed_and_help_still_works(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Security M7: bogus flags on `pact antigravity hook` fail closed (deny, exit 0) while --help works."""
    code = cli.main(["antigravity", "hook", "--event", "PreToolUse", "--bogus"])
    out = capsys.readouterr().out
    assert code == cli.EXIT_OK
    payload = json.loads(out)
    assert payload["decision"] == "deny"
    assert "PACT harness unavailable" in payload.get("reason", "")

    with pytest.raises(SystemExit) as exc_info:
        cli.main(["antigravity", "hook", "--help"])
    assert exc_info.value.code == 0
    help_out = capsys.readouterr().out
    assert "--event" in help_out


def test_cli_serve_idle_timeout_validation_and_forwarding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """REM-17: `pact serve --idle-timeout` rejects non-positive/non-finite floats and forwards valid values."""
    from pact_harness.runtime import warm as warm_mod

    recorded: list[tuple[Path | str, Path, float | None]] = []

    def fake_serve(
        socket_path: Path | str, plugin_root: Path, *, idle_timeout_s: float | None = None
    ) -> None:
        recorded.append((socket_path, plugin_root, idle_timeout_s))

    orig_serve = warm_mod.serve
    monkeypatch.setattr(warm_mod, "serve", fake_serve)
    sock = tmp_path / "warm.sock"

    for bad in ("0", "-5", "nan", "inf"):
        code = cli.main(["serve", "--socket", str(sock), "--idle-timeout", bad])
        assert code == cli.EXIT_USAGE, bad
    assert recorded == []

    # R113-COD-S1: enforce MAX_IDLE_TIMEOUT_S upper bound at the CLI boundary before warm.serve().
    assert warm_mod.MAX_IDLE_TIMEOUT_S == 86400.0
    for over_max in (
        "1e300",
        str(warm_mod.MAX_IDLE_TIMEOUT_S + 1),
        str(warm_mod.MAX_IDLE_TIMEOUT_S + 0.001),
    ):
        capsys.readouterr()
        code_over = cli.main(["serve", "--socket", str(sock), "--idle-timeout", over_max])
        err_over = capsys.readouterr().err
        assert code_over == cli.EXIT_USAGE, (over_max, err_over)
        assert "--idle-timeout" in err_over and "86400" in err_over, (over_max, err_over)
    assert recorded == []

    code_ok = cli.main(["serve", "--socket", str(sock), "--idle-timeout", "42.5"])
    assert code_ok == cli.EXIT_OK
    assert len(recorded) == 1
    assert recorded[0][0] == str(sock)
    assert recorded[0][2] == 42.5

    code_max = cli.main(
        ["serve", "--socket", str(sock), "--idle-timeout", str(warm_mod.MAX_IDLE_TIMEOUT_S)]
    )
    assert code_max == cli.EXIT_OK
    assert len(recorded) == 2
    assert recorded[1][2] == warm_mod.MAX_IDLE_TIMEOUT_S

    # Also verify unmocked warm.serve() is never reached / never creates socket on 1e300.
    unmocked_sock = tmp_path / "r113-unmocked-over-max.sock"
    with monkeypatch.context() as mp_r113_real:
        mp_r113_real.setattr(warm_mod, "serve", orig_serve)
        capsys.readouterr()
        rc_real_over = cli.main(
            ["serve", "--socket", str(unmocked_sock), "--idle-timeout", "1e300"]
        )
        err_real_over = capsys.readouterr().err
    assert rc_real_over == cli.EXIT_USAGE, err_real_over
    assert "--idle-timeout" in err_real_over, err_real_over
    assert not unmocked_sock.exists()

    # COLD-R93-N1: `pact serve --adapter-state-root` strictly expands `~`, preserves trailing ASCII
    # spaces, and rejects unexpandable tilde / blank / leading / non-ASCII whitespace with EXIT_USAGE.
    recorded_sr: list[Path | None] = []

    def fake_serve_with_sr(
        socket_path: Path | str,
        plugin_root: Path,
        *,
        idle_timeout_s: float | None = None,
        adapter_state_root: Path | None = None,
    ) -> None:
        recorded_sr.append(adapter_state_root)

    serve_home = tmp_path / "r93-serve-home"
    serve_home.mkdir()
    with monkeypatch.context() as mp_sr:
        mp_sr.setattr(warm_mod, "serve", fake_serve_with_sr)
        mp_sr.setenv("HOME", str(serve_home))

        assert (
            cli.main(
                ["serve", "--socket", str(sock), "--adapter-state-root", "~/state"]
            )
            == cli.EXIT_OK
        )
        assert (
            cli.main(
                ["serve", "--socket", str(sock), "--adapter-state-root", "~/state "]
            )
            == cli.EXIT_OK
        )
        assert recorded_sr == [serve_home / "state", serve_home / "state "]

        for bad_asr in (
            "~no_such_user_xyz/state",
            "",
            "   ",
            f" {serve_home / 'state'}",
            "\u00a0",
            f"{serve_home / 'state'}\u00a0",
            f"{serve_home / 'state'}\t",
            f"{serve_home / 'state'}\n",
        ):
            capsys.readouterr()
            rc_bad_asr = cli.main(
                ["serve", "--socket", str(sock), "--adapter-state-root", bad_asr]
            )
            err_asr = capsys.readouterr().err
            assert rc_bad_asr == cli.EXIT_USAGE, (bad_asr, err_asr)
            if bad_asr.startswith(" ") and bad_asr.strip():
                assert f"' {serve_home / 'state'}'" in err_asr, err_asr
            elif "\t" in bad_asr or "\n" in bad_asr:
                assert "control" in err_asr.lower(), err_asr
            elif "\u00a0" in bad_asr:
                assert "\\xa0" in err_asr, err_asr

        # R94-WARM-S4: NBSP HOME fails closed when --adapter-state-root expands '~'.
        for nbsp_home in ("\u00a0", f"{serve_home}\u00a0"):
            mp_sr.setenv("HOME", nbsp_home)
            rc_nbsp_home_asr = cli.main(
                ["serve", "--socket", str(sock), "--adapter-state-root", "~/state"]
            )
            assert rc_nbsp_home_asr == cli.EXIT_USAGE, (nbsp_home, capsys.readouterr())
        assert len(recorded_sr) == 2

        # COLD-R99-S2 (CLI side): --plugin-root fails closed with EXIT_USAGE on empty, blank,
        # leading whitespace, control/whitespace chars, and NBSP across both _resolve_cli_plugin_root
        # (pact serve) and _cmd_event (pact event).
        mp_sr.setenv("HOME", str(serve_home))
        for bad_pr in (
            "",
            "   ",
            " /tmp/plug",
            "/tmp/plug\n",
            "/tmp/plug\t",
            "/tmp/plug\u00a0",
            "~/plug\n",
        ):
            capsys.readouterr()
            rc_bad_pr = cli.main(
                ["serve", "--socket", str(sock), "--plugin-root", bad_pr]
            )
            err_pr = capsys.readouterr().err
            assert rc_bad_pr == cli.EXIT_USAGE, (bad_pr, err_pr)
            assert "--plugin-root" in err_pr, (bad_pr, err_pr)
            assert "\t" not in err_pr and "\u00a0" not in err_pr, (bad_pr, err_pr)

            mp_sr.setattr(
                "sys.stdin", io.StringIO(json.dumps(dsh_event(tmp_path).to_dict()))
            )
            rc_evt_pr = cli.main(
                ["event", "--adapter", "dsh", "--plugin-root", bad_pr]
            )
            err_evt_pr = capsys.readouterr().err
            assert rc_evt_pr == cli.EXIT_USAGE, (bad_pr, err_evt_pr)
            assert "--plugin-root" in err_evt_pr, (bad_pr, err_evt_pr)
        assert len(recorded_sr) == 2

    # COLD-R104-N2 / R104-COD-S2: `pact serve --socket ".../My  Work Bad/w.sock"` with mode 0755
    # preserves consecutive ASCII spaces ("My  Work Bad") in stderr diagnostic text.
    mw_bad_dir = tmp_path / "My  Work Bad"
    mw_bad_dir.mkdir(mode=0o755)
    mw_bad_dir.chmod(0o755)
    capsys.readouterr()
    with monkeypatch.context() as mp_mw_serve:
        mp_mw_serve.setattr(warm_mod, "serve", orig_serve)
        rc_mw_serve = cli.main(["serve", "--socket", str(mw_bad_dir / "w.sock")])
        err_mw_serve = capsys.readouterr().err
    assert rc_mw_serve == cli.EXIT_PROBLEM, err_mw_serve
    assert "My  Work Bad" in err_mw_serve, err_mw_serve


def test_cli_install_antigravity_preflight_rejects_symlink_state_root_and_bad_flags_before_venv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """R3-S2: symlinked --state-root/--antigravity-home and invalid flags fail BEFORE ensure_venv runs."""
    home = tmp_path / "home"
    agy_home = tmp_path / "agy-home"
    outside = tmp_path / "outside-target"
    clean_state = tmp_path / "clean-state"
    for directory in (home, agy_home, outside, clean_state):
        directory.mkdir(parents=True)
    for var in list(os.environ):
        if var == "PACT_GH":
            continue
        if var.startswith(("AGY_", "ANTIGRAVITY_", "DSH_", "CLAUDE_", "KIMI_", "PACT_")):
            monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PACT_HOME", str(tmp_path / "env-state"))
    monkeypatch.setenv("ANTIGRAVITY_CONFIG_DIR", str(agy_home))

    sym_state = tmp_path / "symlink-state"
    sym_state.symlink_to(outside, target_is_directory=True)
    code_sym_state = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(agy_home),
            "--state-root",
            str(sym_state),
            "--venv",
            "--json",
        ]
    )
    assert code_sym_state == cli.EXIT_PROBLEM
    assert not (outside / "venv").exists()
    capsys.readouterr()

    sym_agy = tmp_path / "symlink-agy"
    sym_agy.symlink_to(outside, target_is_directory=True)
    code_sym_agy = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(sym_agy),
            "--state-root",
            str(clean_state),
            "--venv",
            "--json",
        ]
    )
    assert code_sym_agy == cli.EXIT_PROBLEM
    assert not (clean_state / "venv").exists()
    capsys.readouterr()

    for bad_args in (
        ["--mode", "invalid-mode"],
        ["--enforce-gate", "unknown_gate_name"],
    ):
        code_bad = cli.main(
            [
                "install",
                "antigravity",
                "--antigravity-home",
                str(agy_home),
                "--state-root",
                str(clean_state),
                *bad_args,
                "--venv",
                "--json",
            ]
        )
        assert code_bad == cli.EXIT_PROBLEM, bad_args
        assert not (clean_state / "venv").exists(), bad_args
        captured_bad = capsys.readouterr()
        if bad_args[0] == "--enforce-gate":
            assert 'unknown gate "unknown_gate_name"' in captured_bad.err

    # R4-C5: symlinked ANTIGRAVITY_CONFIG_DIR env (global scope, --antigravity-home omitted) + --venv
    monkeypatch.setenv("ANTIGRAVITY_CONFIG_DIR", str(sym_agy))
    code_env_sym = cli.main(
        [
            "install",
            "antigravity",
            "--state-root",
            str(clean_state),
            "--venv",
            "--json",
        ]
    )
    assert code_env_sym == cli.EXIT_PROBLEM
    assert not (clean_state / "venv").exists()
    capsys.readouterr()

    # R104-SEC-M2: global install CLI preflight rejects surrogate HOME when neither
    # --antigravity-home nor ANTIGRAVITY_CONFIG_DIR is set (or ANTIGRAVITY_CONFIG_DIR is
    # whitespace-only), even when --state-root is supplied, with sanitized stderr and zero writes.
    bad_sur_home = os.fsdecode(b"/tmp/bad\x80")
    for agy_env_val in (None, "   "):
        with monkeypatch.context() as mp_sur_home:
            if agy_env_val is None:
                mp_sur_home.delenv("ANTIGRAVITY_CONFIG_DIR", raising=False)
            else:
                mp_sur_home.setenv("ANTIGRAVITY_CONFIG_DIR", agy_env_val)
            mp_sur_home.setenv("HOME", bad_sur_home)
            code_sur_home = cli.main(
                [
                    "install",
                    "antigravity",
                    "--state-root",
                    str(clean_state),
                    "--no-skills",
                    "--venv",
                    "--json",
                ]
            )
            cap_sur_home = capsys.readouterr()
        assert code_sur_home == cli.EXIT_PROBLEM, (agy_env_val, cap_sur_home)
        assert "Traceback" not in cap_sur_home.err, (agy_env_val, cap_sur_home.err)
        assert "HOME must not contain lone UTF-16 surrogate characters" in cap_sur_home.err, (
            agy_env_val,
            cap_sur_home.err,
        )
        assert "\ufffd" in cap_sur_home.err, (agy_env_val, cap_sur_home.err)
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in cap_sur_home.out + cap_sur_home.err)
        assert not (clean_state / "venv").exists()

    # R104-COD-S1 defensive ValueError catch in _cmd_install_antigravity
    from pact_harness import cli_antigravity as _cli_ag_r104_ve
    from pact_harness.install import antigravity as _inst_ag_r104_ve

    with monkeypatch.context() as mp_r104_ve:
        mp_r104_ve.setenv("ANTIGRAVITY_CONFIG_DIR", str(agy_home))
        mp_r104_ve.setattr(
            _inst_ag_r104_ve,
            "install_antigravity",
            lambda *_a, **_kw: (_ for _ in ()).throw(ValueError("bad \ud800 value")),
        )
        rc_ve = cli.main(
            ["install", "antigravity", "--antigravity-home", str(agy_home), "--no-skills"]
        )
        cap_ve = capsys.readouterr()
    assert rc_ve == cli.EXIT_PROBLEM, cap_ve
    assert "bad \ufffd value" in cap_ve.err, cap_ve.err
    assert "\ud800" not in cap_ve.err
    assert _cli_ag_r104_ve._cmd_install_antigravity is cli._cmd_install_antigravity

    monkeypatch.setenv("ANTIGRAVITY_CONFIG_DIR", str(agy_home))

    # R4-C5: --scope workspace --target ../bad --venv and symlinked --target --venv
    for bad_target in ("../bad", str(sym_agy)):
        code_ws_bad = cli.main(
            [
                "install",
                "antigravity",
                "--scope",
                "workspace",
                "--target",
                bad_target,
                "--state-root",
                str(clean_state),
                "--venv",
                "--json",
            ]
        )
        assert code_ws_bad == cli.EXIT_PROBLEM, bad_target
        assert not (clean_state / "venv").exists(), bad_target
        capsys.readouterr()

    # R4-C5: invalid --plugin-root (dot segments, symlink, missing dir, empty dir) + --venv
    empty_plugin = tmp_path / "empty-plugin"
    empty_plugin.mkdir()
    for bad_plugin in ("../bad-plugin", str(sym_agy), str(tmp_path / "missing-plugin"), str(empty_plugin)):
        code_pl_bad = cli.main(
            [
                "install",
                "antigravity",
                "--antigravity-home",
                str(agy_home),
                "--plugin-root",
                bad_plugin,
                "--state-root",
                str(clean_state),
                "--venv",
                "--json",
            ]
        )
        assert code_pl_bad == cli.EXIT_PROBLEM, bad_plugin
        assert not (clean_state / "venv").exists(), bad_plugin
        capsys.readouterr()

    # R4-C5: positive control for documented `--scope workspace --target .`
    ws_dir = tmp_path / "ws-dot"
    ws_dir.mkdir()
    monkeypatch.chdir(ws_dir)
    code_ws_dot = cli.main(
        [
            "install",
            "antigravity",
            "--scope",
            "workspace",
            "--target",
            ".",
            "--no-mcp",
            "--json",
        ]
    )
    assert code_ws_dot == cli.EXIT_OK
    capsys.readouterr()

    # R4-C5: direct _cmd_install_antigravity without --state-root still runs preflight
    direct_args = cli.argparse.Namespace(
        scope="global",
        target=None,
        antigravity_home=str(agy_home),
        plugin_root=None,
        state_root=None,
        mode="shadow",
        enforce_gate=["totally_bogus_direct"],
        role=None,
        reset=False,
        no_mcp=True,
        no_skills=True,
        python=None,
        venv=False,
        json=True,
    )
    assert cli._cmd_install_antigravity(direct_args) == cli.EXIT_PROBLEM
    assert 'unknown gate "totally_bogus_direct"' in capsys.readouterr().err

    # R105-TEST-B5 (C21-08d): symlinked $HOME/.gemini/config fails pre-flight BEFORE ensure_venv runs.
    sym_cfg_home = tmp_path / "r105-sym-cfg-home"
    (sym_cfg_home / ".gemini").mkdir(parents=True)
    (sym_cfg_home / ".gemini" / "config").symlink_to(outside, target_is_directory=True)
    r105_b5_state = tmp_path / "r105-b5-clean-state"
    r105_b5_state.mkdir()
    with monkeypatch.context() as mp_r105_b5:
        mp_r105_b5.delenv("ANTIGRAVITY_CONFIG_DIR", raising=False)
        mp_r105_b5.setenv("HOME", str(sym_cfg_home))
        # R106-TEST-B2 (C21-08d): direct preflight check kills mutant deleting cli_antigravity.py:4758-4764.
        norm_b2, err_b2 = cli._preflight_antigravity_install_args(
            cli.argparse.Namespace(
                scope="global",
                mode="shadow",
                role=None,
                enforce_gate=None,
                antigravity_home=None,
                target=None,
                plugin_root=None,
                python=None,
                state_root=str(r105_b5_state),
                venv=False,
            )
        )
        assert norm_b2 is None and err_b2 is not None, (norm_b2, err_b2)
        assert "symlink" in err_b2.lower(), err_b2
        rc_r105_b5 = cli.main(
            [
                "install",
                "antigravity",
                "--scope",
                "global",
                "--state-root",
                str(r105_b5_state),
                "--venv",
                "--no-skills",
            ]
        )
        cap_r105_b5 = capsys.readouterr()
    assert rc_r105_b5 == cli.EXIT_PROBLEM, cap_r105_b5
    assert not (r105_b5_state / "venv").exists(), "venv must not be created when $HOME/.gemini/config is a symlink"
    assert "symlink" in cap_r105_b5.err.lower(), cap_r105_b5.err


def test_cli_install_antigravity_r5_s2_relative_dots_mount_symlinks_and_no_reset_hint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """R5-S2: CLI paths allow ./ relative paths and symlinked parent mounts, refuse direct symlinks pre-venv without --reset hint."""
    import shutil

    from pact_harness.paths import find_harness_root, resolve_plugin_root

    home = tmp_path / "home"
    outside = tmp_path / "outside"
    clean_state = tmp_path / "clean-state"
    work_root = tmp_path / "work"
    for directory in (home, outside, clean_state, work_root):
        directory.mkdir(parents=True)
    for var in list(os.environ):
        if var == "PACT_GH":
            continue
        if var.startswith(("AGY_", "ANTIGRAVITY_", "DSH_", "CLAUDE_", "KIMI_", "PACT_")):
            monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PACT_HOME", str(tmp_path / "env-state"))

    # 1) Direct symlinks on --target, ANTIGRAVITY_CONFIG_DIR, --antigravity-home, --plugin-root
    #    fail pre-venv WITHOUT misleading `--reset` hints!
    direct_link = tmp_path / "direct-link"
    direct_link.symlink_to(outside, target_is_directory=True)
    for extra_env, argv in (
        (
            {},
            ["install", "antigravity", "--scope", "workspace", "--target", str(direct_link), "--state-root", str(clean_state), "--venv", "--json"],
        ),
        (
            {"ANTIGRAVITY_CONFIG_DIR": str(direct_link)},
            ["install", "antigravity", "--state-root", str(clean_state), "--venv", "--json"],
        ),
        (
            {},
            ["install", "antigravity", "--antigravity-home", str(direct_link), "--state-root", str(clean_state), "--venv", "--json"],
        ),
        (
            {},
            ["install", "antigravity", "--antigravity-home", str(work_root / "agy-p"), "--plugin-root", str(direct_link), "--state-root", str(clean_state), "--venv", "--json"],
        ),
    ):
        with monkeypatch.context() as mp_sym:
            for k, v in extra_env.items():
                mp_sym.setenv(k, v)
            rc = cli.main(argv)
        assert rc == cli.EXIT_PROBLEM, argv
        assert not (clean_state / "venv").exists(), argv
        err_text = capsys.readouterr().err
        assert "--reset" not in err_text, (argv, err_text)

    # Leaf symlink (<base>/plugins/pact) is still refused pre-venv without --reset
    leaf_home = tmp_path / "leaf-home"
    (leaf_home / "plugins").mkdir(parents=True)
    (leaf_home / "plugins" / "pact").symlink_to(outside, target_is_directory=True)
    rc_leaf = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(leaf_home),
            "--state-root",
            str(clean_state),
            "--venv",
            "--json",
        ]
    )
    assert rc_leaf == cli.EXIT_PROBLEM
    assert not (clean_state / "venv").exists()
    assert "--reset" not in capsys.readouterr().err

    # 2) Benign ./ relative CLI paths succeed cleanly!
    (work_root / "ws").mkdir()
    monkeypatch.chdir(work_root)
    for rel_argv in (
        ["install", "antigravity", "--scope", "workspace", "--target", "./ws", "--no-mcp", "--no-skills", "--json"],
        ["install", "antigravity", "--scope", "workspace", "--target", "./", "--no-mcp", "--no-skills", "--json"],
        ["install", "antigravity", "--antigravity-home", "./cfg", "--no-mcp", "--no-skills", "--json"],
    ):
        rc_rel = cli.main(rel_argv)
        assert rc_rel == cli.EXIT_OK, (rel_argv, capsys.readouterr())
        capsys.readouterr()

    harness_root = find_harness_root()
    assert harness_root is not None
    monkeypatch.chdir(harness_root)
    rc_rel_plugin = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(work_root / "agy-rel-plugin"),
            "--plugin-root",
            "./vendor/pact-plugin/pact-plugin",
            "--no-mcp",
            "--no-skills",
            "--json",
        ]
    )
    assert rc_rel_plugin == cli.EXIT_OK, capsys.readouterr()
    capsys.readouterr()

    # 3) Symlinked parent mount directory (/mount_link/repo where mount_link -> real_mount) succeeds
    #    for --target, --antigravity-home, AND --plugin-root!
    real_mount = tmp_path / "real-mount"
    (real_mount / "repo").mkdir(parents=True)
    (real_mount / "agy-cfg").mkdir(parents=True)
    real_plugin = resolve_plugin_root()
    assert real_plugin is not None
    shutil.copytree(real_plugin, real_mount / "plugin-copy")
    mount_link = tmp_path / "mount-link"
    mount_link.symlink_to(real_mount, target_is_directory=True)

    rc_mount_ws = cli.main(
        [
            "install",
            "antigravity",
            "--scope",
            "workspace",
            "--target",
            str(mount_link / "repo"),
            "--no-mcp",
            "--no-skills",
            "--json",
        ]
    )
    assert rc_mount_ws == cli.EXIT_OK, capsys.readouterr()
    capsys.readouterr()

    rc_mount_global = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(mount_link / "agy-cfg"),
            "--plugin-root",
            str(mount_link / "plugin-copy"),
            "--no-mcp",
            "--no-skills",
            "--json",
        ]
    )
    assert rc_mount_global == cli.EXIT_OK, capsys.readouterr()
    capsys.readouterr()


def test_cli_antigravity_hook_r7_n1_consistent_help_and_cmd_handler_and_fail_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R7-N1: `pact antigravity hook --help`, `-h`, and `--config x --help` emit identical help, `_cmd_antigravity_hook` is live for valid args, and invalid flags/configs fail closed."""
    help_outputs: list[str] = []
    for argv in (
        ["antigravity", "hook", "--help"],
        ["antigravity", "hook", "-h"],
        ["antigravity", "hook", "--config", "x", "--help"],
    ):
        with pytest.raises(SystemExit) as exc_info:
            cli.main(argv)
        assert exc_info.value.code == 0, argv
        captured = capsys.readouterr()
        assert "--config" in captured.out and "--event" in captured.out, argv
        help_outputs.append(captured.out)
    assert help_outputs[0] == help_outputs[1] == help_outputs[2]

    # R10-B1: cli.main() forwards `antigravity hook` args verbatim to run_cli_hook()
    # (bypassing lossy build_parser().parse_args() re-parsing) and fails closed on
    # a missing config file for PreToolUse.
    from pact_harness.adapters import antigravity_bridge

    missing_cfg = tmp_path / "does-not-exist-pact-config.json"
    forwarded_argvs: list[list[str]] = []
    orig_run_cli_hook = antigravity_bridge.run_cli_hook

    def _spy_run_cli_hook(argv: list[str] | None = None, **kwargs: object) -> int:
        forwarded_argvs.append(list(argv) if argv is not None else [])
        return orig_run_cli_hook(argv, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(antigravity_bridge, "run_cli_hook", _spy_run_cli_hook)
    monkeypatch.setattr(
        cli.sys,
        "stdin",
        io.StringIO(json.dumps({"hookEventName": "PreToolUse", "toolName": "run_command"})),
    )
    expected_hook_args = ["--config", str(missing_cfg), "--event", "PreToolUse"]
    code_missing = cli.main(["antigravity", "hook", *expected_hook_args])
    out_missing = capsys.readouterr().out
    assert code_missing == cli.EXIT_OK
    assert forwarded_argvs == [expected_hook_args]
    payload_missing = json.loads(out_missing)
    assert payload_missing["decision"] == "deny"

    # Direct parser dispatch into _cmd_antigravity_hook also preserves flags and fails closed.
    parser = cli.build_parser()
    parsed = parser.parse_args(
        ["antigravity", "hook", "--config", str(missing_cfg), "--event", "PreToolUse"]
    )
    monkeypatch.setattr(
        cli.sys,
        "stdin",
        io.StringIO(json.dumps({"hookEventName": "PreToolUse", "toolName": "run_command"})),
    )
    code_direct = parsed.func(parsed)
    out_direct = capsys.readouterr().out
    assert code_direct == cli.EXIT_OK
    assert json.loads(out_direct)["decision"] == "deny"

    # Invalid / dangling flags fall through to run_cli_hook's fail-closed PreToolUse denial
    # without emitting duplicate `build_parser()` usage noise on stderr.
    for bad_argv in (
        ["antigravity", "hook", "--event", "PreToolUse", "--unknown-flag"],
        ["antigravity", "hook", "--event", "PreToolUse", "--config"],
    ):
        code_bad = cli.main(bad_argv)
        captured_bad = capsys.readouterr()
        assert code_bad == cli.EXIT_OK, bad_argv
        assert "usage: pact antigravity hook" not in captured_bad.err, (bad_argv, captured_bad.err)
        assert json.loads(captured_bad.out)["decision"] == "deny", bad_argv


def test_cli_install_antigravity_sec_r8_b1_pre_venv_control_char_preflight(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """SEC-R8-B1: pre-venv preflight rejects control/bidi chars BEFORE `.strip()` across CLI flags, ANTIGRAVITY_CONFIG_DIR, and --python without calling ensure_venv()."""
    import pact_harness.install.venv as venv_mod

    state_root = tmp_path / "clean-state"
    state_root.mkdir()
    clean_agy = tmp_path / "clean-agy"
    clean_agy.mkdir()

    venv_calls: list[Path] = []

    def _forbid_ensure_venv(root: Path, *_args: object, **_kwargs: object) -> object:
        venv_calls.append(root)
        raise AssertionError(f"ensure_venv must not run on invalid preflight args: {root}")

    monkeypatch.setattr(venv_mod, "ensure_venv", _forbid_ensure_venv)
    monkeypatch.setenv("PACT_HOME", str(state_root))

    cases: list[tuple[str, dict[str, str | None], list[str]]] = [
        (
            "agy_home_trailing_nl",
            {"ANTIGRAVITY_CONFIG_DIR": None},
            [
                "install",
                "antigravity",
                "--antigravity-home",
                "/tmp/agy\n",
                "--state-root",
                str(state_root),
                "--venv",
                "--json",
            ],
        ),
        (
            "env_agy_only_nl",
            {"ANTIGRAVITY_CONFIG_DIR": "\n"},
            [
                "install",
                "antigravity",
                "--state-root",
                str(state_root),
                "--venv",
                "--json",
            ],
        ),
        (
            "plugin_root_line_sep",
            {"ANTIGRAVITY_CONFIG_DIR": str(clean_agy)},
            [
                "install",
                "antigravity",
                "--plugin-root",
                "/p\u2028",
                "--state-root",
                str(state_root),
                "--venv",
                "--json",
            ],
        ),
        (
            "python_nul",
            {"ANTIGRAVITY_CONFIG_DIR": str(clean_agy)},
            [
                "install",
                "antigravity",
                "--python",
                "python3\x00",
                "--state-root",
                str(state_root),
                "--venv",
                "--json",
            ],
        ),
        (
            "python_nl",
            {"ANTIGRAVITY_CONFIG_DIR": str(clean_agy)},
            [
                "install",
                "antigravity",
                "--python",
                "python3\n",
                "--state-root",
                str(state_root),
                "--venv",
                "--json",
            ],
        ),
    ]

    for label, env_overrides, argv in cases:
        with monkeypatch.context() as mp:
            for k, v in env_overrides.items():
                if v is None:
                    mp.delenv(k, raising=False)
                else:
                    mp.setenv(k, v)
            rc = cli.main(argv)
        captured = capsys.readouterr()
        assert rc == cli.EXIT_PROBLEM, (label, captured)
        assert "control/bidi" in captured.err, (label, captured.err)
        assert venv_calls == [], (label, venv_calls)
        assert not (state_root / "venv").exists(), label

    # Positive control: space-only ANTIGRAVITY_CONFIG_DIR ("   ") contains no unsafe controls
    # and is treated as unset by preflight (returning None error).
    with monkeypatch.context() as mp_sp:
        mp_sp.setenv("ANTIGRAVITY_CONFIG_DIR", "   ")
        ns = cli.argparse.Namespace(
            scope="global",
            mode=None,
            role=None,
            enforce_gate=None,
            antigravity_home=None,
            target=None,
            plugin_root=None,
            python=None,
            state_root=str(state_root),
            venv=False,
        )
        norm_args, err_sp = cli._preflight_antigravity_install_args(ns)
        assert err_sp is None, err_sp
        assert norm_args is not None and norm_args.state_root == state_root

    # COLD-R99-S1: non-Antigravity `pact install kimi-code --venv --state-root ...` delegates
    # to _resolve_cli_state_root and fails closed with EXIT_USAGE without invoking ensure_venv().
    for kimi_lbl, kimi_env, kimi_sr in (
        ("empty", {}, ""),
        ("spaces", {}, "   "),
        ("leading_space", {}, " /tmp/leading"),
        ("newline", {}, "/tmp/has\nnewline"),
        ("empty_home_tilde", {"HOME": ""}, "~/escaped"),
        ("relative_home_tilde", {"HOME": "relative-home"}, "~/rel-state"),
    ):
        with monkeypatch.context() as mp_kimi:
            for env_k, env_v in kimi_env.items():
                mp_kimi.setenv(env_k, env_v)
            capsys.readouterr()
            rc_kimi = cli.main(
                ["install", "kimi-code", "--venv", "--state-root", kimi_sr]
            )
            cap_kimi = capsys.readouterr()
        assert rc_kimi == cli.EXIT_USAGE, (kimi_lbl, rc_kimi, cap_kimi)
        assert "--state-root" in cap_kimi.err, (kimi_lbl, cap_kimi.err)
    assert venv_calls == []

    # COLD-R99-S3 / R99-SEC-S2: raw ANSI escapes in --enforce-gate (cli_antigravity.py:4316)
    # and in on-disk pact-config.json under `pact install antigravity --venv` (:4603) — plus
    # default stateRoot symlink assertion (:4617) — are stripped on stderr (zero \x1b emitted).
    ansi_gate = "\x1b[31mFAKE\x1b[0m"
    capsys.readouterr()
    rc_ansi_gate = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(clean_agy),
            "--state-root",
            str(state_root),
            "--enforce-gate",
            ansi_gate,
            "--venv",
            "--no-skills",
        ]
    )
    cap_ansi_gate = capsys.readouterr()
    assert rc_ansi_gate == cli.EXIT_PROBLEM, cap_ansi_gate
    assert "\x1b" not in cap_ansi_gate.err, cap_ansi_gate.err
    assert "FAKE" in cap_ansi_gate.err, cap_ansi_gate.err

    ansi_agy = tmp_path / "ansi-cfg-agy"
    ansi_agy.mkdir(parents=True)
    rc_ansi_seed = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(ansi_agy),
            "--state-root",
            str(state_root),
            "--no-skills",
        ]
    )
    assert rc_ansi_seed == cli.EXIT_OK, capsys.readouterr()
    capsys.readouterr()
    ansi_plugin_dir = ansi_agy / "plugins" / "pact"
    (ansi_plugin_dir / "pact-config.json").write_text(
        json.dumps({"mode": "shadow", "enforceGates": [ansi_gate]}) + "\n",
        encoding="utf-8",
    )
    capsys.readouterr()
    rc_ansi_cfg = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(ansi_agy),
            "--state-root",
            str(state_root),
            "--venv",
            "--no-skills",
        ]
    )
    cap_ansi_cfg = capsys.readouterr()
    assert rc_ansi_cfg == cli.EXIT_PROBLEM, cap_ansi_cfg
    assert "\x1b" not in cap_ansi_cfg.err, cap_ansi_cfg.err
    assert "FAKE" in cap_ansi_cfg.err, cap_ansi_cfg.err

    import pact_harness.install.antigravity as ag_install_mod

    with monkeypatch.context() as mp_ansi_4617:
        fresh_agy_4617 = tmp_path / "ansi-4617-agy"
        fresh_agy_4617.mkdir()

        def _raise_ansi_state(_path: object, _label: str) -> None:
            raise ag_install_mod.AntigravityInstallError(f"bad state {ansi_gate}")

        mp_ansi_4617.setattr(
            ag_install_mod, "assert_non_symlink_config_path", _raise_ansi_state
        )
        capsys.readouterr()
        rc_ansi_4617 = cli.main(
            [
                "install",
                "antigravity",
                "--antigravity-home",
                str(fresh_agy_4617),
                "--venv",
                "--no-skills",
            ]
        )
        cap_ansi_4617 = capsys.readouterr()
    assert rc_ansi_4617 == cli.EXIT_PROBLEM, cap_ansi_4617
    assert "\x1b" not in cap_ansi_4617.err, cap_ansi_4617.err
    assert "FAKE" in cap_ansi_4617.err, cap_ansi_4617.err
    assert venv_calls == []


def test_cli_antigravity_hook_r10_b1_verbatim_forwarding_preserves_sticky_blank_config_and_dangling_help(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R10-B1: `pact antigravity hook` forwards argv verbatim to run_cli_hook so sticky blank/dangling --config and `--config -h` fail closed."""
    monkeypatch.setenv("PACT_ANTIGRAVITY_WARM", "0")
    off_cfg = tmp_path / "off-config.json"
    off_cfg.write_text(json.dumps({"mode": "off"}) + "\n", encoding="utf-8")

    pre_frame = json.dumps(
        {
            "hookEventName": "PreToolUse",
            "conversationId": "conv-r10-b1",
            "rootConversationId": "conv-r10-b1",
            "cwd": str(tmp_path),
            "toolCall": {
                "id": "call-r10-b1",
                "name": "run_command",
                "args": {"CommandLine": "echo hi"},
            },
        }
    )

    # Positive control: valid --config pointing at mode=off allows cleanly.
    monkeypatch.setattr(cli.sys, "stdin", io.StringIO(pre_frame))
    code_ok = cli.main(
        ["antigravity", "hook", "--config", str(off_cfg), "--event", "PreToolUse"]
    )
    out_ok = capsys.readouterr().out
    assert code_ok == cli.EXIT_OK
    assert json.loads(out_ok) == {"decision": "allow"}

    # Every blank/dangling --config, option-value -h/--help, or post-'--' --help
    # must fail closed (exit 0, decision == "deny") rather than being stripped by
    # lossy argparse re-parsing or misclassified as a help request.
    fail_closed_cases: tuple[tuple[str, list[str]], ...] = (
        (
            "eq_empty_then_off",
            ["antigravity", "hook", "--config=", "--config", str(off_cfg), "--event", "PreToolUse"],
        ),
        (
            "split_empty_then_off",
            ["antigravity", "hook", "--config", "", "--config", str(off_cfg), "--event", "PreToolUse"],
        ),
        (
            "eq_spaces_then_off",
            ["antigravity", "hook", "--config=   ", "--config", str(off_cfg), "--event", "PreToolUse"],
        ),
        (
            "split_spaces_then_off",
            ["antigravity", "hook", "--config", "   ", "--config", str(off_cfg), "--event", "PreToolUse"],
        ),
        (
            "config_dangling_short_help",
            ["antigravity", "hook", "--config", "-h", "--event", "PreToolUse"],
        ),
        (
            "config_dangling_long_help",
            ["antigravity", "hook", "--config", "--help", "--event", "PreToolUse"],
        ),
        (
            "config_dangling_before_event_and_help",
            ["antigravity", "hook", "--config", "--event", "PreToolUse", "--help"],
        ),
        (
            "help_after_double_dash",
            ["antigravity", "hook", "--event", "PreToolUse", "--", "--help"],
        ),
        (
            "eq_empty_config_before_help",
            ["antigravity", "hook", "--config=", "--help", "--event", "PreToolUse"],
        ),
        (
            "split_empty_config_before_help",
            ["antigravity", "hook", "--config", "", "--help", "--event", "PreToolUse"],
        ),
        (
            "split_spaces_config_before_short_help",
            ["antigravity", "hook", "--config", "   ", "-h", "--event", "PreToolUse"],
        ),
        (
            "bogus_flag_with_long_help",
            ["antigravity", "hook", "--event", "PreToolUse", "--bogus", "--help"],
        ),
        (
            "bogus_flag_with_short_help",
            ["antigravity", "hook", "--event", "PreToolUse", "--bogus", "-h"],
        ),
        (
            "abbreviated_config_flag",
            ["antigravity", "hook", "--conf", str(off_cfg), "--event", "PreToolUse"],
        ),
        (
            "abbreviated_help_flag",
            ["antigravity", "hook", "--hel", "--event", "PreToolUse"],
        ),
    )
    for label, argv in fail_closed_cases:
        monkeypatch.setattr(cli.sys, "stdin", io.StringIO(pre_frame))
        code = cli.main(argv)
        captured = capsys.readouterr()
        assert code == cli.EXIT_OK, (label, captured)
        assert "usage:" not in captured.out.lower(), (label, captured.out)
        assert "usage: pact antigravity hook" not in captured.err, (label, captured.err)
        payload = json.loads(captured.out)
        assert payload["decision"] == "deny", (label, payload)
        assert "PACT harness unavailable" in payload.get("reason", ""), (label, payload)

    # Single-source help gate matches antigravity_bridge.is_clean_hook_help_request.
    assert cli._is_antigravity_hook_help_request(["--config=", "--help"]) is False
    assert cli._is_antigravity_hook_help_request(["--config", "", "--help"]) is False
    assert cli._is_antigravity_hook_help_request(["--config", "   ", "-h"]) is False
    assert cli._is_antigravity_hook_help_request(["--event", "PreToolUse", "--bogus", "--help"]) is False
    assert cli._is_antigravity_hook_help_request(["--config", "-h"]) is False
    assert cli._is_antigravity_hook_help_request(["--", "--help"]) is False
    assert cli._is_antigravity_hook_help_request(["--help"]) is True
    assert cli._is_antigravity_hook_help_request(["-h"]) is True
    assert cli._is_antigravity_hook_help_request(["--config", "x", "--help"]) is True


def test_cli_install_antigravity_r10_s1_global_reinstall_venv_preserves_state_root_and_pre_venv_guards(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R10-S1: global reinstall --venv uses preserved stateRoot (no split-brain venv under default PACT_HOME), and foreign dirs / invalid preserved configs fail BEFORE ensure_venv()."""
    import pact_harness.install.venv as venv_mod

    home = tmp_path / "home"
    default_state = tmp_path / "default-state"
    preserved_state = tmp_path / "preserved-state"
    agy_home = tmp_path / "agy-home"
    for directory in (home, default_state, preserved_state, agy_home):
        directory.mkdir(parents=True)

    for var in list(os.environ):
        if var == "PACT_GH":
            continue
        if var.startswith(("AGY_", "ANTIGRAVITY_", "DSH_", "CLAUDE_", "KIMI_", "PACT_")):
            monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PACT_HOME", str(default_state))
    monkeypatch.setenv("ANTIGRAVITY_CONFIG_DIR", str(agy_home))
    monkeypatch.setenv("PACT_ANTIGRAVITY_WARM", "0")

    # 1) Initial global install pins preserved_state without --venv.
    rc_init = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(agy_home),
            "--state-root",
            str(preserved_state),
            "--no-mcp",
            "--no-skills",
            "--json",
        ]
    )
    assert rc_init == cli.EXIT_OK, capsys.readouterr()
    capsys.readouterr()
    assert not (preserved_state / "venv").exists()
    assert not (default_state / "venv").exists()

    # 2) Global reinstall with --venv and NO explicit --state-root must create/reuse
    #    <preserved_state>/venv instead of creating a split-brain <default_state>/venv.
    rc_reinstall = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(agy_home),
            "--venv",
            "--no-mcp",
            "--no-skills",
            "--json",
        ]
    )
    captured_re = capsys.readouterr()
    assert rc_reinstall == cli.EXIT_OK, captured_re
    assert (preserved_state / "venv").is_dir()
    assert not (default_state / "venv").exists()
    re_res = json.loads(captured_re.out)
    re_cfg = json.loads(Path(re_res["config_path"]).read_text(encoding="utf-8"))
    assert re_cfg["stateRoot"] == str(preserved_state)

    # Second reinstall with --venv reuses <preserved_state>/venv and still touches zero default_state/venv.
    rc_reinstall_2 = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(agy_home),
            "--venv",
            "--no-mcp",
            "--no-skills",
            "--json",
        ]
    )
    captured_re2 = capsys.readouterr()
    assert rc_reinstall_2 == cli.EXIT_OK, captured_re2
    assert "venv reused:" in captured_re2.err
    assert str(preserved_state / "venv") in captured_re2.err
    assert not (default_state / "venv").exists()

    # 3) Foreign non-empty destination directory without .pact-antigravity.json must fail
    #    BEFORE ensure_venv() runs (both global and workspace scopes).
    foreign_agy = tmp_path / "foreign-agy"
    (foreign_agy / "plugins" / "pact").mkdir(parents=True)
    (foreign_agy / "plugins" / "pact" / "README.txt").write_text("foreign\n", encoding="utf-8")
    foreign_ws = tmp_path / "foreign-ws"
    (foreign_ws / ".agents" / "plugins" / "pact").mkdir(parents=True)
    (foreign_ws / ".agents" / "plugins" / "pact" / "README.txt").write_text(
        "foreign\n", encoding="utf-8"
    )
    clean_state = tmp_path / "clean-no-venv-state"
    clean_state.mkdir()

    venv_calls: list[Path] = []
    real_ensure_venv = venv_mod.ensure_venv

    def _forbid_ensure_venv(root: Path, *args: object, **kwargs: object) -> object:
        venv_calls.append(root)
        raise AssertionError(f"ensure_venv must not run on failing preflight: {root}")

    with monkeypatch.context() as mp_forbid:
        mp_forbid.setattr(venv_mod, "ensure_venv", _forbid_ensure_venv)
        for label, argv in (
            (
                "foreign_global",
                [
                    "install",
                    "antigravity",
                    "--antigravity-home",
                    str(foreign_agy),
                    "--state-root",
                    str(clean_state),
                    "--venv",
                    "--json",
                ],
            ),
            (
                "foreign_workspace",
                [
                    "install",
                    "antigravity",
                    "--scope",
                    "workspace",
                    "--target",
                    str(foreign_ws),
                    "--state-root",
                    str(clean_state),
                    "--venv",
                    "--json",
                ],
            ),
            (
                "explicit_unknown_gate",
                [
                    "install",
                    "antigravity",
                    "--antigravity-home",
                    str(agy_home),
                    "--enforce-gate",
                    "bogus_r10_s1_gate",
                    "--venv",
                    "--json",
                ],
            ),
        ):
            rc_fail = cli.main(argv)
            captured_fail = capsys.readouterr()
            assert rc_fail == cli.EXIT_PROBLEM, (label, captured_fail)
            assert venv_calls == [], (label, venv_calls)
            assert not (clean_state / "venv").exists(), label

    # 4) Invalid preserved pact-config.json (corrupt JSON, unknown enforceGates, unknown gates)
    #    on global reinstall with --venv fails BEFORE ensure_venv() creates any stray venv/.
    corrupt_agy = tmp_path / "corrupt-agy"
    corrupt_agy.mkdir()
    corrupt_state = tmp_path / "corrupt-state"
    corrupt_state.mkdir()
    rc_seed = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(corrupt_agy),
            "--state-root",
            str(corrupt_state),
            "--no-mcp",
            "--no-skills",
            "--json",
        ]
    )
    assert rc_seed == cli.EXIT_OK, capsys.readouterr()
    seed_res = json.loads(capsys.readouterr().out)
    seed_cfg_path = Path(seed_res["config_path"])
    orig_seed_cfg = json.loads(seed_cfg_path.read_text(encoding="utf-8"))

    invalid_preserved_cases: tuple[tuple[str, str], ...] = (
        ("corrupt_json", "{not-valid-json"),
        (
            "unknown_preserved_enforce_gate",
            json.dumps({**orig_seed_cfg, "enforceGates": ["unknown_preserved_gate"]}) + "\n",
        ),
        (
            "unknown_preserved_gates_key",
            json.dumps({**orig_seed_cfg, "gates": {"unknown_override_gate": "enforce"}}) + "\n",
        ),
    )
    with monkeypatch.context() as mp_corrupt:
        mp_corrupt.setattr(venv_mod, "ensure_venv", _forbid_ensure_venv)
        for label, raw_text in invalid_preserved_cases:
            seed_cfg_path.write_text(raw_text, encoding="utf-8")
            rc_bad_cfg = cli.main(
                [
                    "install",
                    "antigravity",
                    "--antigravity-home",
                    str(corrupt_agy),
                    "--venv",
                    "--no-mcp",
                    "--no-skills",
                    "--json",
                ]
            )
            captured_bad = capsys.readouterr()
            assert rc_bad_cfg == cli.EXIT_PROBLEM, (label, captured_bad)
            assert "--reset" in captured_bad.err, (label, captured_bad.err)
            assert venv_calls == [], (label, venv_calls)
            assert not (corrupt_state / "venv").exists(), label
            assert not (default_state / "venv").exists(), label

    # Positive control: --reset --venv recovers cleanly from corrupt pact-config.json and
    # creates venv under default_state (since --reset clears preserved stateRoot).
    assert venv_mod.ensure_venv is real_ensure_venv
    rc_reset = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(corrupt_agy),
            "--reset",
            "--venv",
            "--no-mcp",
            "--no-skills",
            "--json",
        ]
    )
    captured_reset = capsys.readouterr()
    assert rc_reset == cli.EXIT_OK, captured_reset
    assert (default_state / "venv").is_dir()
    assert not (corrupt_state / "venv").exists()


def test_cli_install_antigravity_r11_b3_s2_normalized_paths_symlink_bypass_and_collision_pre_venv(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R11-B3 + R11-S2: normalized install args close padded-symlink bypass, consume stripped paths everywhere, and preflight destination collisions before ensure_venv()."""
    import shutil

    import pact_harness.install.venv as venv_mod
    from pact_harness.paths import resolve_plugin_root

    home = tmp_path / "home"
    work_cwd = tmp_path / "work-cwd"
    outside = tmp_path / "outside"
    default_state = tmp_path / "default-state"
    preserved_state = tmp_path / "preserved-state"
    clean_state = tmp_path / "clean-state"
    real_agy = tmp_path / "real-agy"
    env_agy = tmp_path / "env-agy"
    for directory in (
        home,
        work_cwd,
        outside,
        default_state,
        preserved_state,
        clean_state,
        real_agy,
        env_agy,
    ):
        directory.mkdir(parents=True)

    for var in list(os.environ):
        if var == "PACT_GH":
            continue
        if var.startswith(("AGY_", "ANTIGRAVITY_", "DSH_", "CLAUDE_", "KIMI_", "PACT_")):
            monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PACT_HOME", str(default_state))
    monkeypatch.setenv("PACT_ANTIGRAVITY_WARM", "0")
    monkeypatch.chdir(work_cwd)

    # 1) R11-B3 / COLD-R94-B1: leading-space (" link-agy") and trailing-space ("link-agy ")
    #    symlinks in CWD are rejected BEFORE ensure_venv() runs.
    (work_cwd / " link-agy").symlink_to(outside, target_is_directory=True)
    (work_cwd / "link-agy ").symlink_to(outside, target_is_directory=True)
    venv_calls: list[Path] = []
    real_ensure_venv = venv_mod.ensure_venv

    def _forbid_ensure_venv(root: Path, *args: object, **kwargs: object) -> object:
        venv_calls.append(root)
        raise AssertionError(f"ensure_venv must not run on invalid preflight: {root}")

    with monkeypatch.context() as mp_sym:
        mp_sym.setattr(venv_mod, "ensure_venv", _forbid_ensure_venv)
        rc_pad_sym = cli.main(
            [
                "install",
                "antigravity",
                "--antigravity-home",
                " link-agy",
                "--state-root",
                str(clean_state),
                "--venv",
                "--json",
            ]
        )
        cap_sym = capsys.readouterr()
        assert rc_pad_sym == cli.EXIT_PROBLEM, cap_sym
        assert "leading whitespace" in cap_sym.err.lower(), cap_sym.err
        assert venv_calls == []
        assert not (clean_state / "venv").exists()
        assert list(outside.iterdir()) == []

        rc_trail_sym = cli.main(
            [
                "install",
                "antigravity",
                "--antigravity-home",
                "link-agy ",
                "--state-root",
                str(clean_state),
                "--venv",
                "--json",
            ]
        )
        cap_trail_sym = capsys.readouterr()
        assert rc_trail_sym == cli.EXIT_PROBLEM, cap_trail_sym
        assert "symlink" in cap_trail_sym.err.lower(), cap_trail_sym.err
        assert venv_calls == []
        assert not (clean_state / "venv").exists()

        # Leading-space and trailing-space symlinks via ANTIGRAVITY_CONFIG_DIR are also rejected pre-venv.
        mp_sym.setenv("ANTIGRAVITY_CONFIG_DIR", " link-agy")
        rc_env_pad_sym = cli.main(
            [
                "install",
                "antigravity",
                "--state-root",
                str(clean_state),
                "--venv",
                "--json",
            ]
        )
        cap_env_sym = capsys.readouterr()
        assert rc_env_pad_sym == cli.EXIT_PROBLEM, cap_env_sym
        assert "leading whitespace" in cap_env_sym.err.lower(), cap_env_sym.err
        assert venv_calls == []
        assert not (clean_state / "venv").exists()

        mp_sym.setenv("ANTIGRAVITY_CONFIG_DIR", "link-agy ")
        rc_env_trail_sym = cli.main(
            [
                "install",
                "antigravity",
                "--state-root",
                str(clean_state),
                "--venv",
                "--json",
            ]
        )
        cap_env_trail_sym = capsys.readouterr()
        assert rc_env_trail_sym == cli.EXIT_PROBLEM, cap_env_trail_sym
        assert "symlink" in cap_env_trail_sym.err.lower(), cap_env_trail_sym.err
        assert venv_calls == []
        assert not (clean_state / "venv").exists()

    # 2) R11-B3 / COLD-R94-B1: leading-space --antigravity-home / --plugin-root /
    #    ANTIGRAVITY_CONFIG_DIR fail closed without creating <cwd>/ ..., while exact paths
    #    install cleanly and preserve pinned stateRoot on reinstall with --venv.
    real_plugin = resolve_plugin_root()
    assert real_plugin is not None
    rc_padded_reject = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            f" {real_agy} ",
            "--plugin-root",
            f" {real_plugin} ",
            "--state-root",
            str(preserved_state),
            "--no-mcp",
            "--no-skills",
            "--json",
        ]
    )
    cap_pr = capsys.readouterr()
    assert rc_padded_reject == cli.EXIT_PROBLEM, cap_pr
    assert "leading whitespace" in cap_pr.err.lower(), cap_pr.err
    assert not (work_cwd / " ").exists()

    rc_padded_init = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(real_agy),
            "--plugin-root",
            str(real_plugin),
            "--state-root",
            str(preserved_state),
            "--no-mcp",
            "--no-skills",
            "--json",
        ]
    )
    cap_pi = capsys.readouterr()
    assert rc_padded_init == cli.EXIT_OK, cap_pi
    pi_payload = json.loads(cap_pi.out)
    assert Path(pi_payload["plugin_dir"]) == real_agy / "plugins" / "pact"
    assert not (work_cwd / " ").exists()

    # Reinstall with --antigravity-home + --venv resolves preserved_state (not default_state).
    assert venv_mod.ensure_venv is real_ensure_venv
    rc_padded_venv = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(real_agy),
            "--venv",
            "--no-mcp",
            "--no-skills",
            "--json",
        ]
    )
    cap_pv = capsys.readouterr()
    assert rc_padded_venv == cli.EXIT_OK, cap_pv
    assert (preserved_state / "venv").is_dir()
    assert not (default_state / "venv").exists()
    assert not (work_cwd / " ").exists()

    # Leading-space ANTIGRAVITY_CONFIG_DIR fails closed; exact ANTIGRAVITY_CONFIG_DIR installs cleanly.
    with monkeypatch.context() as mp_env:
        mp_env.setenv("ANTIGRAVITY_CONFIG_DIR", f" {env_agy} ")
        rc_env_pad_bad = cli.main(
            ["install", "antigravity", "--no-mcp", "--no-skills", "--json"]
        )
        cap_ep_bad = capsys.readouterr()
        assert rc_env_pad_bad == cli.EXIT_PROBLEM, cap_ep_bad
        assert "leading whitespace" in cap_ep_bad.err.lower(), cap_ep_bad.err

        mp_env.setenv("ANTIGRAVITY_CONFIG_DIR", str(env_agy))
        rc_env_pad = cli.main(
            ["install", "antigravity", "--no-mcp", "--no-skills", "--json"]
        )
        cap_ep = capsys.readouterr()
    assert rc_env_pad == cli.EXIT_OK, cap_ep
    assert Path(json.loads(cap_ep.out)["plugin_dir"]) == env_agy / "plugins" / "pact"

    # 3) R11-S2: regular-file collision at generated subdir (plugins/pact/agents) fails
    #    BEFORE ensure_venv() runs via preflight_install_destination(), leaving zero stray venv/.
    agents_dir = env_agy / "plugins" / "pact" / "agents"
    assert agents_dir.is_dir()
    shutil.rmtree(agents_dir)
    agents_dir.write_text("file colliding with agents dir\n", encoding="utf-8")
    collision_state = tmp_path / "collision-state"
    collision_state.mkdir()

    with monkeypatch.context() as mp_col:
        mp_col.setattr(venv_mod, "ensure_venv", _forbid_ensure_venv)
        rc_col = cli.main(
            [
                "install",
                "antigravity",
                "--antigravity-home",
                str(env_agy),
                "--state-root",
                str(collision_state),
                "--venv",
                "--no-mcp",
                "--no-skills",
                "--json",
            ]
        )
        cap_col = capsys.readouterr()
    assert rc_col == cli.EXIT_PROBLEM, cap_col
    assert "not a directory" in cap_col.err.lower(), cap_col.err
    assert venv_calls == []
    assert not (collision_state / "venv").exists()


def test_cli_uninstall_antigravity_r11_b2_validates_paths_and_refuses_empty_symlink_traversal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R11-B2: `pact uninstall antigravity` validates paths via _validate_antigravity_cli_path, refusing empty strings, direct symlinks, and '..' traversal with zero deletions."""
    home = tmp_path / "home"
    real_agy = tmp_path / "real-agy"
    cwd_ws = tmp_path / "cwd-ws"
    for directory in (home, real_agy, cwd_ws):
        directory.mkdir(parents=True)

    for var in list(os.environ):
        if var == "PACT_GH":
            continue
        if var.startswith(("AGY_", "ANTIGRAVITY_", "DSH_", "CLAUDE_", "KIMI_", "PACT_")):
            monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PACT_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("PACT_ANTIGRAVITY_WARM", "0")
    monkeypatch.chdir(cwd_ws)

    # Seed valid global and workspace plugins so any accidental fallback deletion is caught.
    assert (
        cli.main(
            [
                "install",
                "antigravity",
                "--antigravity-home",
                str(real_agy),
                "--no-mcp",
                "--no-skills",
                "--json",
            ]
        )
        == cli.EXIT_OK
    )
    capsys.readouterr()
    assert (
        cli.main(
            [
                "install",
                "antigravity",
                "--scope",
                "workspace",
                "--target",
                str(cwd_ws),
                "--no-mcp",
                "--no-skills",
                "--json",
            ]
        )
        == cli.EXIT_OK
    )
    capsys.readouterr()
    global_manifest = real_agy / "plugins" / "pact" / ".pact-antigravity.json"
    ws_manifest = cwd_ws / ".agents" / "plugins" / "pact" / ".pact-antigravity.json"
    assert global_manifest.is_file()
    assert ws_manifest.is_file()

    sym_agy = tmp_path / "sym-agy"
    sym_agy.symlink_to(real_agy, target_is_directory=True)
    sym_ws = tmp_path / "sym-ws"
    sym_ws.symlink_to(cwd_ws, target_is_directory=True)
    (cwd_ws / " link-un").symlink_to(real_agy, target_is_directory=True)

    refused_cases: tuple[tuple[str, dict[str, str], list[str]], ...] = (
        ("empty_agy_home", {}, ["uninstall", "antigravity", "--antigravity-home", "", "--json"]),
        (
            "empty_ws_target",
            {},
            ["uninstall", "antigravity", "--scope", "workspace", "--target", "", "--json"],
        ),
        ("symlink_agy_home", {}, ["uninstall", "antigravity", "--antigravity-home", str(sym_agy), "--json"]),
        ("padded_symlink_agy", {}, ["uninstall", "antigravity", "--antigravity-home", " link-un", "--json"]),
        (
            "symlink_ws_target",
            {},
            ["uninstall", "antigravity", "--scope", "workspace", "--target", str(sym_ws), "--json"],
        ),
        (
            "traversal_ws_target",
            {},
            ["uninstall", "antigravity", "--scope", "workspace", "--target", "../escape", "--json"],
        ),
        ("traversal_agy_home", {}, ["uninstall", "antigravity", "--antigravity-home", "../escape", "--json"]),
        ("env_symlink_agy", {"ANTIGRAVITY_CONFIG_DIR": str(sym_agy)}, ["uninstall", "antigravity", "--json"]),
        ("env_traversal_agy", {"ANTIGRAVITY_CONFIG_DIR": "../escape"}, ["uninstall", "antigravity", "--json"]),
    )
    for label, env_over, argv in refused_cases:
        with monkeypatch.context() as mp_ref:
            for k, v in env_over.items():
                mp_ref.setenv(k, v)
            rc = cli.main(argv)
        cap = capsys.readouterr()
        assert rc == cli.EXIT_PROBLEM, (label, cap)
        assert global_manifest.is_file(), f"{label} deleted global plugin!"
        assert ws_manifest.is_file(), f"{label} deleted workspace plugin!"

    # R109-SEC-L3: default global $HOME/.gemini/config validation in _cmd_uninstall_antigravity
    # rejects ELOOP, symlinked .gemini/config, traversal, relative, empty, and control-char $HOME
    # with clear errors instead of misreporting "does not exist".
    un_home_loop_a = tmp_path / "r109-un-home-loop-a"
    un_home_loop_b = tmp_path / "r109-un-home-loop-b"
    un_home_loop_a.symlink_to(un_home_loop_b)
    un_home_loop_b.symlink_to(un_home_loop_a)

    un_dotgem_loop_home = tmp_path / "r109-un-dotgem-loop-home"
    un_dotgem_loop_home.mkdir()
    un_dg_a = un_dotgem_loop_home / ".gemini"
    un_dg_b = un_dotgem_loop_home / ".gemini-loop"
    un_dg_a.symlink_to(un_dg_b)
    un_dg_b.symlink_to(un_dg_a)

    un_sym_cfg_home = tmp_path / "r109-un-sym-cfg-home"
    (un_sym_cfg_home / ".gemini").mkdir(parents=True)
    (un_sym_cfg_home / ".gemini" / "config").symlink_to(
        real_agy, target_is_directory=True
    )

    for bad_home_lbl, bad_home_val, expected_home_frag in (
        ("eloop_home", str(un_home_loop_a), "home cannot be inspected:"),
        ("eloop_dot_gemini", str(un_dotgem_loop_home), "home cannot be inspected:"),
        ("symlink_gemini_config", str(un_sym_cfg_home), "home must not be a symlink:"),
        ("dotdot_home", f"{home}/sub/../escape", "home must not contain '..' segments:"),
        ("relative_home", "relative-home", "home must be an absolute path:"),
        ("empty_home", "", "home must be a non-empty absolute path"),
        ("ansi_home", f"{home}/\x1b[31mevil", "home must not contain nul or control/bidi"),
    ):
        with monkeypatch.context() as mp_un_home:
            mp_un_home.delenv("ANTIGRAVITY_CONFIG_DIR", raising=False)
            mp_un_home.setenv("HOME", bad_home_val)
            rc_un_h = cli.main(["uninstall", "antigravity", "--json"])
            cap_un_h = capsys.readouterr()
        assert rc_un_h == cli.EXIT_PROBLEM, (bad_home_lbl, cap_un_h)
        assert cap_un_h.out == "", (bad_home_lbl, cap_un_h)
        assert expected_home_frag in cap_un_h.err.lower(), (bad_home_lbl, cap_un_h)
        assert "does not exist" not in cap_un_h.err.lower(), (bad_home_lbl, cap_un_h)
        assert "\x1b" not in cap_un_h.err, (bad_home_lbl, cap_un_h)
        assert "Traceback" not in cap_un_h.err, (bad_home_lbl, cap_un_h)
        assert global_manifest.is_file(), f"{bad_home_lbl} deleted global plugin!"

    # Positive control: benign symlinked $HOME with real .gemini/config installs and uninstalls cleanly.
    r109_real_default_home = tmp_path / "r109-real-default-home"
    r109_real_default_home.mkdir()
    r109_sym_default_home = tmp_path / "r109-sym-default-home"
    r109_sym_default_home.symlink_to(r109_real_default_home, target_is_directory=True)
    with monkeypatch.context() as mp_benign_home:
        mp_benign_home.delenv("ANTIGRAVITY_CONFIG_DIR", raising=False)
        mp_benign_home.setenv("HOME", str(r109_sym_default_home))
        rc_bh_inst = cli.main(
            ["install", "antigravity", "--no-mcp", "--no-skills", "--json"]
        )
        cap_bh_inst = capsys.readouterr()
        assert rc_bh_inst == cli.EXIT_OK, cap_bh_inst
        rc_bh_un = cli.main(["uninstall", "antigravity", "--json"])
        cap_bh_un = capsys.readouterr()
        assert rc_bh_un == cli.EXIT_OK, cap_bh_un
        assert json.loads(cap_bh_un.out)["removed"] is True

    # COLD-R94-B1: leading-space paths are refused without deleting anything; exact paths remove owned plugins.
    for lead_argv in (
        ["uninstall", "antigravity", "--antigravity-home", f" {real_agy} ", "--json"],
        ["uninstall", "antigravity", "--scope", "workspace", "--target", f" {cwd_ws} ", "--json"],
    ):
        rc_lead_un = cli.main(lead_argv)
        cap_lead_un = capsys.readouterr()
        assert rc_lead_un == cli.EXIT_PROBLEM, (lead_argv, cap_lead_un)
        assert "leading whitespace" in cap_lead_un.err.lower(), cap_lead_un.err
        assert global_manifest.is_file()
        assert ws_manifest.is_file()

    rc_un_g = cli.main(
        ["uninstall", "antigravity", "--antigravity-home", str(real_agy), "--json"]
    )
    cap_ug = capsys.readouterr()
    assert rc_un_g == cli.EXIT_OK, cap_ug
    assert json.loads(cap_ug.out)["removed"] is True
    assert not global_manifest.exists()

    rc_un_w = cli.main(
        ["uninstall", "antigravity", "--scope", "workspace", "--target", str(cwd_ws), "--json"]
    )
    cap_uw = capsys.readouterr()
    assert rc_un_w == cli.EXIT_OK, cap_uw
    assert json.loads(cap_uw.out)["removed"] is True
    assert not ws_manifest.exists()

    # R39-C-N1: ANSI/control sequences in --target on --scope global are sanitized before stderr.
    for scope_verb in ("install", "uninstall"):
        rc_ansi = cli.main(
            [scope_verb, "antigravity", "--scope", "global", "--target", "\x1b[31mFAKE\x1b[0m"]
        )
        cap_ansi = capsys.readouterr()
        assert rc_ansi == cli.EXIT_USAGE, (scope_verb, cap_ansi)
        assert "\x1b" not in cap_ansi.err, cap_ansi.err
        assert "FAKE" in cap_ansi.err, cap_ansi.err

    # R39-C-S4: OSError/PermissionError during install_antigravity or uninstall_antigravity
    # exits EXIT_PROBLEM with clean sanitized `pact:` stderr (no unhandled traceback).
    ro_install = tmp_path / "ro-install-home"
    ro_install.mkdir()
    ro_uninst = tmp_path / "ro-uninstall-home"
    ro_uninst.mkdir()
    rc_seed = cli.main(
        [
            "install",
            "antigravity",
            "--scope",
            "global",
            "--antigravity-home",
            str(ro_uninst),
            "--no-skills",
            "--no-mcp",
            "--json",
        ]
    )
    assert rc_seed == cli.EXIT_OK, capsys.readouterr()
    capsys.readouterr()
    ro_plugin_dir = ro_uninst / "plugins" / "pact"
    assert (ro_plugin_dir / ".pact-antigravity.json").is_file()

    if hasattr(os, "geteuid") and os.geteuid() != 0:
        ro_install.chmod(0o500)
        ro_plugin_dir.chmod(0o500)
        try:
            rc_ro_in = cli.main(
                [
                    "install",
                    "antigravity",
                    "--scope",
                    "global",
                    "--antigravity-home",
                    str(ro_install),
                    "--no-skills",
                    "--no-mcp",
                ]
            )
            cap_ro_in = capsys.readouterr()
            assert rc_ro_in == cli.EXIT_PROBLEM, cap_ro_in
            assert "pact:" in cap_ro_in.err and "Traceback" not in cap_ro_in.err, cap_ro_in.err

            rc_ro_un = cli.main(
                [
                    "uninstall",
                    "antigravity",
                    "--scope",
                    "global",
                    "--antigravity-home",
                    str(ro_uninst),
                ]
            )
            cap_ro_un = capsys.readouterr()
            assert rc_ro_un == cli.EXIT_PROBLEM, cap_ro_un
            assert "pact:" in cap_ro_un.err and "Traceback" not in cap_ro_un.err, cap_ro_un.err
        finally:
            ro_install.chmod(0o700)
            ro_plugin_dir.chmod(0o700)

    # NIT-R40-01: Run ANSI-sanitization check unconditionally under both non-root and root.
    from pact_harness.install import antigravity as ag_install_mod

    with monkeypatch.context() as mp_ro:
        mp_ro.setattr(
            ag_install_mod,
            "install_antigravity",
            lambda *a, **kw: (_ for _ in ()).throw(PermissionError("denied\x1b[31m")),
        )
        mp_ro.setattr(
            ag_install_mod,
            "uninstall_antigravity",
            lambda *a, **kw: (_ for _ in ()).throw(PermissionError("denied\x1b[31m")),
        )
        rc_ansi_in = cli.main(
            [
                "install",
                "antigravity",
                "--scope",
                "global",
                "--antigravity-home",
                str(ro_install),
                "--no-skills",
                "--no-mcp",
            ]
        )
        cap_ansi_in = capsys.readouterr()
        assert rc_ansi_in == cli.EXIT_PROBLEM, cap_ansi_in
        assert "pact:" in cap_ansi_in.err and "denied" in cap_ansi_in.err
        assert "\x1b" not in cap_ansi_in.err and "Traceback" not in cap_ansi_in.err

        rc_ansi_un = cli.main(
            [
                "uninstall",
                "antigravity",
                "--scope",
                "global",
                "--antigravity-home",
                str(ro_uninst),
            ]
        )
        cap_ansi_un = capsys.readouterr()
        assert rc_ansi_un == cli.EXIT_PROBLEM, cap_ansi_un
        assert "pact:" in cap_ansi_un.err and "denied" in cap_ansi_un.err
        assert "\x1b" not in cap_ansi_un.err and "Traceback" not in cap_ansi_un.err

    # R40-C-S3: chmod 0000 directory in _validate_antigravity_cli_path returns EXIT_PROBLEM
    # with clean sanitized `pact:` stderr (zero unhandled PermissionError traceback).
    opaque_dir = tmp_path / "chmod-0000-home"
    opaque_dir.mkdir()
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        opaque_dir.chmod(0o000)
        try:
            for verb_000 in ("install", "uninstall"):
                argv_000 = [
                    verb_000,
                    "antigravity",
                    "--scope",
                    "global",
                    "--antigravity-home",
                    str(opaque_dir),
                ]
                if verb_000 == "install":
                    argv_000.extend(["--no-skills", "--no-mcp"])
                rc_000 = cli.main(argv_000)
                cap_000 = capsys.readouterr()
                assert rc_000 == cli.EXIT_PROBLEM, (verb_000, cap_000)
                assert "pact:" in cap_000.err and "cannot be inspected" in cap_000.err, cap_000.err
                assert "Traceback" not in cap_000.err, cap_000.err
        finally:
            opaque_dir.chmod(0o700)

    # Unconditional PermissionError fallback for _validate_antigravity_cli_path (covers root too)
    orig_is_symlink = Path.is_symlink

    def _deny_opaque_symlink(self_p: Path) -> bool:
        if self_p == opaque_dir / "plugins":
            raise PermissionError("blocked\x1b[31m")
        return orig_is_symlink(self_p)

    with monkeypatch.context() as mp_000:
        mp_000.setattr(Path, "is_symlink", _deny_opaque_symlink)
        for verb_000 in ("install", "uninstall"):
            argv_000 = [
                verb_000,
                "antigravity",
                "--scope",
                "global",
                "--antigravity-home",
                str(opaque_dir),
            ]
            if verb_000 == "install":
                argv_000.extend(["--no-skills", "--no-mcp"])
            rc_000 = cli.main(argv_000)
            cap_000 = capsys.readouterr()
            assert rc_000 == cli.EXIT_PROBLEM, (verb_000, cap_000)
            assert "pact:" in cap_000.err and "cannot be inspected" in cap_000.err
            assert "\x1b" not in cap_000.err and "Traceback" not in cap_000.err

    # R40-C-S2: doctor --adapter antigravity --json emits a sanitized diagnostic note when
    # Path.cwd() / state-contract evaluation raises FileNotFoundError and falls back.
    with monkeypatch.context() as mp_cwd:
        mp_cwd.setattr(
            cli.Path,
            "cwd",
            staticmethod(lambda: (_ for _ in ()).throw(FileNotFoundError("cwd gone\x1b[31m"))),
        )
        rc_cwd = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        cap_cwd = capsys.readouterr()
    assert rc_cwd == cli.EXIT_OK, cap_cwd
    doc_cwd = json.loads(cap_cwd.out)
    assert doc_cwd["compat_writes"] == {}, doc_cwd
    assert any(
        "state contract checks skipped:" in note and "cwd gone" in note and "\x1b" not in note
        for note in doc_cwd["notes"]
    ), doc_cwd["notes"]

    # COLD-R114-S1: contract_problems() always runs independently of Path.cwd() / contract_payload()
    # and fails closed into errors on (OSError, RuntimeError, ValueError).
    s1_state_dir = tmp_path / "state"
    s1_state_dir.mkdir(exist_ok=True)
    s1_outside_mem = tmp_path / "r114-s1-outside-memory"
    s1_outside_mem.mkdir()
    s1_mem_symlink = s1_state_dir / "memory"
    s1_mem_symlink.symlink_to(s1_outside_mem, target_is_directory=True)
    try:
        # (a) Malformed CLAUDE_PROJECT_DIR cannot mask symlinked $PACT_HOME/memory
        with monkeypatch.context() as mp_s1_proj:
            mp_s1_proj.setenv("CLAUDE_PROJECT_DIR", " /tmp/leading-space")
            rc_s1_proj = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            cap_s1_proj = capsys.readouterr()
        assert rc_s1_proj == cli.EXIT_PROBLEM, cap_s1_proj
        doc_s1_proj = json.loads(cap_s1_proj.out)
        assert doc_s1_proj["compat_writes"] == {}, doc_s1_proj
        assert any(
            err.startswith("memory_canonical_symlinked:") for err in doc_s1_proj["errors"]
        ), doc_s1_proj["errors"]

        # (b) Unlinked cwd cannot mask symlinked $PACT_HOME/memory
        with monkeypatch.context() as mp_s1_cwd:
            mp_s1_cwd.setattr(
                cli.Path,
                "cwd",
                staticmethod(lambda: (_ for _ in ()).throw(FileNotFoundError("cwd gone"))),
            )
            rc_s1_cwd = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            cap_s1_cwd = capsys.readouterr()
        assert rc_s1_cwd == cli.EXIT_PROBLEM, cap_s1_cwd
        doc_s1_cwd = json.loads(cap_s1_cwd.out)
        assert doc_s1_cwd["compat_writes"] == {}, doc_s1_cwd
        assert any(
            err.startswith("memory_canonical_symlinked:") for err in doc_s1_cwd["errors"]
        ), doc_s1_cwd["errors"]

        # (c1) Malformed PACT_TEST_MEMORY_DIR with symlinked memory still fails closed (never exit 0)
        with monkeypatch.context() as mp_s1_tmem_sym:
            mp_s1_tmem_sym.setenv("PACT_TEST_MEMORY_DIR", " /tmp/evil")
            rc_s1_tmem_sym = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            cap_s1_tmem_sym = capsys.readouterr()
        assert rc_s1_tmem_sym == cli.EXIT_PROBLEM, cap_s1_tmem_sym
        doc_s1_tmem_sym = json.loads(cap_s1_tmem_sym.out)
        assert any(
            err.startswith("state_contract_error:") and "PACT_TEST_MEMORY_DIR" in err
            for err in doc_s1_tmem_sym["errors"]
        ), doc_s1_tmem_sym["errors"]
    finally:
        s1_mem_symlink.unlink()

    # (c2) Malformed PACT_TEST_MEMORY_DIR alone fails closed in errors with exit 1 (never downgraded to note)
    with monkeypatch.context() as mp_s1_tmem:
        mp_s1_tmem.setenv("PACT_TEST_MEMORY_DIR", " /tmp/evil")
        rc_s1_tmem = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        cap_s1_tmem = capsys.readouterr()
    assert rc_s1_tmem == cli.EXIT_PROBLEM, cap_s1_tmem
    doc_s1_tmem = json.loads(cap_s1_tmem.out)
    assert any(
        err.startswith("state_contract_error:") and "PACT_TEST_MEMORY_DIR" in err
        for err in doc_s1_tmem["errors"]
    ), doc_s1_tmem["errors"]

    # R105-TEST-S1 (C21-08c): _cmd_uninstall_antigravity catches ValueError with lone surrogates cleanly.
    from pact_harness.install import antigravity as _ag_inst_r105

    with monkeypatch.context() as mp_r105_s1:
        mp_r105_s1.setattr(
            _ag_inst_r105,
            "uninstall_antigravity",
            lambda **_kw: (_ for _ in ()).throw(ValueError("bad \ud800 value")),
        )
        rc_r105_s1 = cli.main(
            [
                "uninstall",
                "antigravity",
                "--scope",
                "global",
                "--antigravity-home",
                str(real_agy),
            ]
        )
        cap_r105_s1 = capsys.readouterr()
    assert rc_r105_s1 == cli.EXIT_PROBLEM, cap_r105_s1
    assert cap_r105_s1.err.startswith("pact: "), cap_r105_s1.err
    assert "bad" in cap_r105_s1.err and "value" in cap_r105_s1.err, cap_r105_s1.err
    assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in cap_r105_s1.err), cap_r105_s1.err
    assert "Traceback" not in cap_r105_s1.err, cap_r105_s1.err

    # R105-COD-B2 + R105-SEC-L2: strict-ASCII stdout/stderr survives:
    # (a) pure-ASCII install dir with preserved OS surrogateescape user-skill dir through uninstall,
    # (b) non-ASCII café destination install + uninstall,
    # (c) strict-ASCII stderr error output on rejected lone-surrogate args.
    r105_ascii_agy = tmp_path / "r105-ascii-agy"
    r105_ascii_agy.mkdir()
    assert (
        cli.main(
            [
                "install",
                "antigravity",
                "--scope",
                "global",
                "--antigravity-home",
                str(r105_ascii_agy),
                "--no-mcp",
                "--no-skills",
            ]
        )
        == cli.EXIT_OK
    )
    capsys.readouterr()
    surr_skill_parent = r105_ascii_agy / "plugins" / "pact" / "skills"
    surr_skill_parent.mkdir(parents=True, exist_ok=True)
    surr_skill_dir_name = os.fsdecode(b"user-\xff-skill")
    surr_skill_dir = surr_skill_parent / surr_skill_dir_name
    # R106-TEST-N2: macOS APFS rejects raw non-UTF-8 filenames with OSError (EILSEQ);
    # guard both in-process and subprocess user-\xff-skill blocks without pytest.skip.
    try:
        surr_skill_dir.mkdir()
    except OSError:
        if sys.platform.startswith("linux"):
            raise
    else:
        (surr_skill_dir / "SKILL.md").write_text("# user skill\n", encoding="utf-8")

        un_out_buf = io.BytesIO()
        un_err_buf = io.BytesIO()
        un_out_stream = io.TextIOWrapper(un_out_buf, encoding="ascii", errors="strict")
        un_err_stream = io.TextIOWrapper(un_err_buf, encoding="ascii", errors="strict")
        with monkeypatch.context() as mp_r105_ascii_un:
            mp_r105_ascii_un.setattr(sys, "stdout", un_out_stream)
            mp_r105_ascii_un.setattr(sys, "stderr", un_err_stream)
            rc_ascii_un = cli.main(
                [
                    "uninstall",
                    "antigravity",
                    "--scope",
                    "global",
                    "--antigravity-home",
                    str(r105_ascii_agy),
                ]
            )
        un_out_stream.flush()
        un_err_stream.flush()
        assert rc_ascii_un == cli.EXIT_OK, un_err_buf.getvalue().decode("ascii", errors="replace")
        un_ascii_text = un_out_buf.getvalue().decode("ascii")
        assert "uninstalled antigravity plugin" in un_ascii_text, un_ascii_text
        assert "user-?-skill" in un_ascii_text, un_ascii_text
        assert (surr_skill_dir / "SKILL.md").is_file()

        # Subprocess verification under PYTHONIOENCODING=ascii with preserved surrogateescape user skill.
        r105_sub_agy = tmp_path / "r105-sub-ascii-agy"
        r105_sub_agy.mkdir()
        assert (
            cli.main(
                [
                    "install",
                    "antigravity",
                    "--scope",
                    "global",
                    "--antigravity-home",
                    str(r105_sub_agy),
                    "--no-mcp",
                    "--no-skills",
                ]
            )
            == cli.EXIT_OK
        )
        capsys.readouterr()
        sub_skill_dir = r105_sub_agy / "plugins" / "pact" / "skills" / surr_skill_dir_name
        sub_skill_dir.mkdir(parents=True)
        (sub_skill_dir / "SKILL.md").write_text("# user sub skill\n", encoding="utf-8")
        sub_env = dict(os.environ)
        src_r105 = str(Path(__file__).resolve().parents[1] / "src")
        sub_env["PYTHONPATH"] = src_r105 + (
            os.pathsep + sub_env["PYTHONPATH"] if sub_env.get("PYTHONPATH") else ""
        )
        sub_env["PYTHONIOENCODING"] = "ascii"
        sub_env["PYTHONDONTWRITEBYTECODE"] = "1"
        sub_env.pop("CLAUDE_CONFIG_DIR", None)
        proc_ascii_un = subprocess.run(
            [
                sys.executable,
                "-m",
                "pact_harness",
                "uninstall",
                "antigravity",
                "--scope",
                "global",
                "--antigravity-home",
                str(r105_sub_agy),
            ],
            capture_output=True,
            env=sub_env,
            timeout=60,
            check=False,
        )
        assert proc_ascii_un.returncode == 0, proc_ascii_un.stderr.decode("ascii", errors="replace")
        proc_ascii_out = proc_ascii_un.stdout.decode("ascii")
        assert "uninstalled antigravity plugin" in proc_ascii_out, proc_ascii_out
        assert "user-?-skill" in proc_ascii_out, proc_ascii_out
        assert b"UnicodeEncodeError" not in proc_ascii_un.stderr
        assert b"Traceback" not in proc_ascii_un.stderr

    # (b) Non-ASCII café destination install + uninstall on strict-ASCII streams.
    cafe_agy = tmp_path / "café"
    cafe_agy.mkdir()
    cafe_out_buf = io.BytesIO()
    cafe_err_buf = io.BytesIO()
    cafe_out_stream = io.TextIOWrapper(cafe_out_buf, encoding="ascii", errors="strict")
    cafe_err_stream = io.TextIOWrapper(cafe_err_buf, encoding="ascii", errors="strict")
    with monkeypatch.context() as mp_cafe:
        mp_cafe.setattr(sys, "stdout", cafe_out_stream)
        mp_cafe.setattr(sys, "stderr", cafe_err_stream)
        rc_cafe_in = cli.main(
            [
                "install",
                "antigravity",
                "--scope",
                "global",
                "--antigravity-home",
                str(cafe_agy),
                "--no-mcp",
                "--no-skills",
            ]
        )
        rc_cafe_un = cli.main(
            [
                "uninstall",
                "antigravity",
                "--scope",
                "global",
                "--antigravity-home",
                str(cafe_agy),
            ]
        )
    cafe_out_stream.flush()
    cafe_err_stream.flush()
    assert rc_cafe_in == cli.EXIT_OK, cafe_err_buf.getvalue().decode("ascii", errors="replace")
    assert rc_cafe_un == cli.EXIT_OK, cafe_err_buf.getvalue().decode("ascii", errors="replace")
    cafe_out_text = cafe_out_buf.getvalue().decode("ascii")
    assert "installed antigravity plugin" in cafe_out_text, cafe_out_text
    assert "uninstalled antigravity plugin" in cafe_out_text, cafe_out_text

    # (c) Strict-ASCII stderr error output on rejected lone-surrogate / scope args.
    surr_err_buf = io.BytesIO()
    surr_err_stream = io.TextIOWrapper(surr_err_buf, encoding="ascii", errors="strict")
    with monkeypatch.context() as mp_surr_err:
        mp_surr_err.setattr(sys, "stderr", surr_err_stream)
        rc_se_in = cli.main(
            [
                "install",
                "antigravity",
                "--scope",
                "global",
                "--antigravity-home",
                "/tmp/bad\ud800-café",
                "--no-mcp",
                "--no-skills",
            ]
        )
        rc_se_un = cli.main(
            [
                "uninstall",
                "antigravity",
                "--scope",
                "global",
                "--antigravity-home",
                "/tmp/bad\ud800-café",
            ]
        )
        rc_se_scope = cli.main(
            [
                "uninstall",
                "antigravity",
                "--scope",
                "global",
                "--target",
                "/tmp/café-\ud800",
            ]
        )
    surr_err_stream.flush()
    assert rc_se_in == cli.EXIT_PROBLEM
    assert rc_se_un == cli.EXIT_PROBLEM
    assert rc_se_scope == cli.EXIT_USAGE
    surr_err_text = surr_err_buf.getvalue().decode("ascii")
    assert "lone UTF-16 surrogate" in surr_err_text, surr_err_text
    assert "cannot be combined with --scope global" in surr_err_text, surr_err_text

    # R106-TEST-B6 (B37): direct _cmd_install_antigravity(args, normalized=None) preflight error
    # prints via _safe_print (cli_antigravity.py:5075) and survives strict-ASCII stderr.
    b37_args = cli.argparse.Namespace(
        scope="global",
        target=None,
        antigravity_home="/tmp/bad\ud800-café",
        plugin_root=None,
        state_root=None,
        mode=None,
        enforce_gate=None,
        role=None,
        reset=False,
        no_mcp=True,
        no_skills=True,
        python=None,
        venv=False,
        json=False,
    )
    b37_err_buf = io.BytesIO()
    b37_err_stream = io.TextIOWrapper(b37_err_buf, encoding="ascii", errors="strict")
    with monkeypatch.context() as mp_b37:
        mp_b37.setattr(sys, "stderr", b37_err_stream)
        rc_b37 = cli._cmd_install_antigravity(b37_args, normalized=None)
    b37_err_stream.flush()
    assert rc_b37 == cli.EXIT_PROBLEM
    b37_err_text = b37_err_buf.getvalue().decode("ascii")
    assert b37_err_text.startswith("pact: "), b37_err_text
    assert "lone UTF-16 surrogate" in b37_err_text, b37_err_text


def test_cli_install_antigravity_r11_s1_enforce_summary_text_non_contradictory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R11-S1: `pact install antigravity --mode enforce` text summary lists `all matrix gates [except ...]` with zero contradiction."""
    home = tmp_path / "home"
    agy_fresh = tmp_path / "agy-fresh"
    agy_trans = tmp_path / "agy-trans"
    agy_all = tmp_path / "agy-all"
    for directory in (home, agy_fresh, agy_trans, agy_all):
        directory.mkdir(parents=True)

    for var in list(os.environ):
        if var == "PACT_GH":
            continue
        if var.startswith(("AGY_", "ANTIGRAVITY_", "DSH_", "CLAUDE_", "KIMI_", "PACT_")):
            monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PACT_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("PACT_ANTIGRAVITY_WARM", "0")

    def _enforcing_line(stdout_text: str) -> str:
        lines = [ln for ln in stdout_text.splitlines() if ln.startswith("enforcing   :")]
        assert len(lines) == 1, stdout_text
        return lines[0].split(":", 1)[1].strip()

    # 1) Fresh --mode enforce -> all matrix gates except Tier T2 shadowed gates.
    rc_fresh = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(agy_fresh),
            "--mode",
            "enforce",
            "--no-mcp",
            "--no-skills",
        ]
    )
    out_fresh = capsys.readouterr().out
    assert rc_fresh == cli.EXIT_OK, out_fresh
    assert (
        _enforcing_line(out_fresh)
        == "all matrix gates except acceptance_stall_launcher=shadow, dispatch_gate=shadow, merge_guard_pre=shadow"
    )

    # 2) shadow (--enforce-gate git_commit_check --enforce-gate merge_guard_pre) -> enforce transition.
    assert (
        cli.main(
            [
                "install",
                "antigravity",
                "--antigravity-home",
                str(agy_trans),
                "--mode",
                "shadow",
                "--enforce-gate",
                "git_commit_check",
                "--enforce-gate",
                "merge_guard_pre",
                "--no-mcp",
                "--no-skills",
            ]
        )
        == cli.EXIT_OK
    )
    out_shadow = capsys.readouterr().out
    assert _enforcing_line(out_shadow) == "git_commit_check, merge_guard_pre"

    assert (
        cli.main(
            [
                "install",
                "antigravity",
                "--antigravity-home",
                str(agy_trans),
                "--mode",
                "enforce",
                "--no-mcp",
                "--no-skills",
            ]
        )
        == cli.EXIT_OK
    )
    out_trans = capsys.readouterr().out
    assert (
        _enforcing_line(out_trans)
        == "all matrix gates except acceptance_stall_launcher=shadow, dispatch_gate=shadow, merge_guard_pre=shadow"
    )

    # 3) Fresh --mode enforce opting into all 3 Tier T2-incompatible gates -> `all matrix gates` (no `except`).
    assert (
        cli.main(
            [
                "install",
                "antigravity",
                "--antigravity-home",
                str(agy_all),
                "--mode",
                "enforce",
                "--enforce-gate",
                "acceptance_stall_launcher",
                "--enforce-gate",
                "dispatch_gate",
                "--enforce-gate",
                "merge_guard_pre",
                "--no-mcp",
                "--no-skills",
            ]
        )
        == cli.EXIT_OK
    )
    out_all = capsys.readouterr().out
    assert _enforcing_line(out_all) == "all matrix gates"

    # 4) --mode off -> `nothing` and `gates : (none)` (COLD-R108-S3: never print contradictory active gates).
    assert (
        cli.main(
            [
                "install",
                "antigravity",
                "--antigravity-home",
                str(agy_all),
                "--mode",
                "off",
                "--no-mcp",
                "--no-skills",
            ]
        )
        == cli.EXIT_OK
    )
    out_off = capsys.readouterr().out
    assert _enforcing_line(out_off) == "nothing"
    off_gates_lines = [ln for ln in out_off.splitlines() if ln.startswith("gates       :")]
    assert off_gates_lines == ["gates       : (none)"], out_off

    # Even if an InstallResult with mode="off" carried non-empty gates, CLI suppresses active gate overrides.
    from pact_harness.install import antigravity as _inst_ag_mod

    _orig_inst_ag = _inst_ag_mod.install_antigravity

    def _stub_inst_off_with_gates(*a: Any, **kw: Any) -> Any:
        res_off = _orig_inst_ag(*a, **kw)
        from dataclasses import replace as _dc_replace

        return _dc_replace(
            res_off,
            mode="off",
            gates={"git_commit_check": "enforce", "dispatch_gate": "shadow"},
        )

    with monkeypatch.context() as mp_off_gates:
        mp_off_gates.setattr(_inst_ag_mod, "install_antigravity", _stub_inst_off_with_gates)
        assert (
            cli.main(
                [
                    "install",
                    "antigravity",
                    "--antigravity-home",
                    str(agy_all),
                    "--mode",
                    "off",
                    "--no-mcp",
                    "--no-skills",
                ]
            )
            == cli.EXIT_OK
        )
        out_off_stub = capsys.readouterr().out
    assert _enforcing_line(out_off_stub) == "nothing"
    assert [ln for ln in out_off_stub.splitlines() if ln.startswith("gates       :")] == [
        "gates       : (none)"
    ], out_off_stub
    assert "git_commit_check=enforce" not in out_off_stub, out_off_stub
    assert "dispatch_gate=shadow" not in out_off_stub, out_off_stub


def test_cli_install_antigravity_r12_s1_shadow_summary_reflects_per_gate_overrides(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R12-S1: shadow-mode `enforcing   :` text summary accounts for per-gate `off`/`shadow`/`enforce` overrides."""
    home = tmp_path / "home"
    agy_home = tmp_path / "agy-shadow-summary"
    for directory in (home, agy_home):
        directory.mkdir(parents=True)

    for var in list(os.environ):
        if var == "PACT_GH":
            continue
        if var.startswith(("AGY_", "ANTIGRAVITY_", "DSH_", "CLAUDE_", "KIMI_", "PACT_")):
            monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PACT_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("PACT_ANTIGRAVITY_WARM", "0")

    def _enforcing_line(stdout_text: str) -> str:
        lines = [ln for ln in stdout_text.splitlines() if ln.startswith("enforcing   :")]
        assert len(lines) == 1, stdout_text
        return lines[0].split(":", 1)[1].strip()

    assert (
        cli.main(
            [
                "install",
                "antigravity",
                "--antigravity-home",
                str(agy_home),
                "--mode",
                "shadow",
                "--no-mcp",
                "--no-skills",
                "--json",
            ]
        )
        == cli.EXIT_OK
    )
    cfg_path = Path(json.loads(capsys.readouterr().out)["config_path"])
    base_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))

    # 1) Shadow mode with gates={"git_commit_check": "off"} prints `enforcing   : nothing`.
    cfg_off = {**base_cfg, "enforceGates": ["git_commit_check"], "gates": {"git_commit_check": "off"}}
    cfg_path.write_text(json.dumps(cfg_off, indent=2) + "\n", encoding="utf-8")
    rc_off = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(agy_home),
            "--no-mcp",
            "--no-skills",
        ]
    )
    out_off = capsys.readouterr().out
    assert rc_off == cli.EXIT_OK, out_off
    assert _enforcing_line(out_off) == "nothing"

    # 2) Shadow mode with gates={"worktree_guard": "enforce"} includes worktree_guard in `enforcing   :`.
    cfg_en = {
        **base_cfg,
        "enforceGates": ["git_commit_check"],
        "gates": {"worktree_guard": "enforce"},
    }
    cfg_path.write_text(json.dumps(cfg_en, indent=2) + "\n", encoding="utf-8")
    rc_en = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(agy_home),
            "--no-mcp",
            "--no-skills",
        ]
    )
    out_en = capsys.readouterr().out
    assert rc_en == cli.EXIT_OK, out_en
    assert _enforcing_line(out_en) == "git_commit_check, worktree_guard"

    # 3) Shadow mode with gates={"git_commit_check": "shadow", "worktree_guard": "enforce"} -> only worktree_guard.
    cfg_mix = {
        **base_cfg,
        "enforceGates": ["git_commit_check"],
        "gates": {"git_commit_check": "shadow", "worktree_guard": "enforce"},
    }
    cfg_path.write_text(json.dumps(cfg_mix, indent=2) + "\n", encoding="utf-8")
    rc_mix = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(agy_home),
            "--no-mcp",
            "--no-skills",
        ]
    )
    out_mix = capsys.readouterr().out
    assert rc_mix == cli.EXIT_OK, out_mix
    assert _enforcing_line(out_mix) == "worktree_guard"


def test_cli_serve_r16_s2_catches_permission_and_os_errors_cleanly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R16-S2: `pact serve` catches PermissionError/OSError cleanly with sanitized stderr and exit 1."""
    from pact_harness.paths import resolve_plugin_root
    from pact_harness.runtime import warm as warm_mod

    plugin_root = resolve_plugin_root()
    assert plugin_root is not None

    # 1) Live invocation against world-writable /tmp socket exits cleanly with EXIT_PROBLEM.
    bad_sock = Path(f"/tmp/pact-r16-bad-{os.getpid()}.sock")
    try:
        rc_live = cli.main(
            [
                "serve",
                "--socket",
                str(bad_sock),
                "--plugin-root",
                str(plugin_root),
            ]
        )
    finally:
        bad_sock.unlink(missing_ok=True)
    cap_live = capsys.readouterr()
    assert rc_live == cli.EXIT_PROBLEM, cap_live
    assert cap_live.err.startswith("pact: "), cap_live.err
    assert "Traceback" not in cap_live.err

    # 2) Direct PermissionError, OSError, and >300-char PrivateDirError with ANSI sequences exit cleanly with sanitized stderr.
    from pact_harness.runtime.worker_identity import PrivateDirError

    long_private_dir_msg = (
        "pact-harness: unsafe private directory "
        f"\x1b[31m{'/a/very/long/operator/socket/path' * 7}\x1b[0m: "
        "existing directory is not private (mode 0755, expected 0700); "
        "refusing to chmod it; choose or create a private directory with mode 0700"
    )
    assert len(long_private_dir_msg) > 300

    for exc_obj in (
        PermissionError("refusing socket \x1b[31min /tmp\x1b[0m"),
        OSError("bind failed \x1b[31meaddrinuse\x1b[0m"),
        PrivateDirError(long_private_dir_msg),
    ):
        def _raise_err(
            _sock: Path,
            _plugin: Path,
            *,
            idle_timeout_s: float | None = None,
            _exc: BaseException = exc_obj,
        ) -> None:
            raise _exc

        with monkeypatch.context() as mp_err:
            mp_err.setattr(warm_mod, "serve", _raise_err)
            rc_err = cli.main(
                [
                    "serve",
                    "--socket",
                    str(tmp_path / "warm.sock"),
                    "--plugin-root",
                    str(plugin_root),
                ]
            )
        cap_err = capsys.readouterr()
        assert rc_err == cli.EXIT_PROBLEM, (exc_obj, cap_err)
        assert cap_err.err.startswith("pact: "), cap_err.err
        assert "\x1b" not in cap_err.err, cap_err.err
        if isinstance(exc_obj, PrivateDirError):
            assert "[truncated]" not in cap_err.err, cap_err.err
            assert "choose or create a private directory with mode 0700" in cap_err.err, cap_err.err

    # 3) R31-N4: raw-string socket paths with '/./', '/.', or trailing '/' are rejected via CLI
    private_sock_dir = tmp_path / "r31-n4-sockdir"
    private_sock_dir.mkdir(mode=0o700)
    (private_sock_dir / "notadir").mkdir(mode=0o700)
    for bad_raw_sock in (
        f"{private_sock_dir}/./cli_w.sock",
        f"{private_sock_dir}/notadir/.",
        f"{private_sock_dir}/trail.sock/",
    ):
        rc_raw = cli.main(
            [
                "serve",
                "--socket",
                bad_raw_sock,
                "--plugin-root",
                str(plugin_root),
            ]
        )
        cap_raw = capsys.readouterr()
        assert rc_raw == cli.EXIT_PROBLEM, (bad_raw_sock, cap_raw)
        assert cap_raw.err.startswith("pact: "), (bad_raw_sock, cap_raw.err)
        assert "Traceback" not in cap_raw.err, (bad_raw_sock, cap_raw.err)
        assert "refus" in cap_raw.err.lower() or "dot" in cap_raw.err.lower() or "trailing" in cap_raw.err.lower() or "segment" in cap_raw.err.lower() or "separator" in cap_raw.err.lower(), (
            bad_raw_sock,
            cap_raw.err,
        )

    # 4) COLD-R105-S1 + R105-SEC-L3: lone surrogates in PACT_PLUGIN_ROOT are rejected cleanly
    # in playbook build / mcp serve / serve (including strict-ASCII stderr), and lone surrogates
    # in --socket plus ValueError from warm.serve exit cleanly with EXIT_PROBLEM.
    for bad_surr_pr, use_real_env in (
        ("/tmp/bad\udc80/plugin", True),
        ("/tmp/bad\ud800/plugin", False),
    ):
        for surr_argv in (
            ["playbook", "build", "--platform", "dsh", "--out", str(tmp_path / "r105-pb.json")],
            ["mcp", "serve"],
            ["serve", "--socket", str(private_sock_dir / "surr-pr.sock")],
        ):
            s_err_buf = io.BytesIO()
            s_err_stream = io.TextIOWrapper(s_err_buf, encoding="ascii", errors="strict")
            with monkeypatch.context() as mp_surr_pr:
                if use_real_env:
                    mp_surr_pr.setenv("PACT_PLUGIN_ROOT", bad_surr_pr)
                else:
                    fake_env = dict(os.environ)
                    fake_env["PACT_PLUGIN_ROOT"] = bad_surr_pr
                    mp_surr_pr.setattr(cli.os, "environ", fake_env)
                mp_surr_pr.setattr(sys, "stderr", s_err_stream)
                rc_surr_pr = cli.main(surr_argv)
            s_err_stream.flush()
            err_surr_pr = s_err_buf.getvalue().decode("ascii")
            assert rc_surr_pr == cli.EXIT_PROBLEM, (bad_surr_pr, surr_argv, err_surr_pr)
            assert err_surr_pr.startswith("pact: "), (bad_surr_pr, surr_argv, err_surr_pr)
            assert "lone UTF-16 surrogate" in err_surr_pr, (bad_surr_pr, surr_argv, err_surr_pr)
            assert "Traceback" not in err_surr_pr

    # R106-TEST-B6 (B39): _resolve_cli_plugin_root raw_env lone-surrogate guard (cli.py:3360)
    # fires BEFORE tilde expansion even when HOME="".
    with monkeypatch.context() as mp_b39:
        mp_b39.setenv("HOME", "")
        mp_b39.setenv("PACT_PLUGIN_ROOT", "~/nonexistent-\udcff")
        pr_b39, rc_b39 = cli._resolve_cli_plugin_root(None)
        cap_b39 = capsys.readouterr()
    assert pr_b39 is None and rc_b39 == cli.EXIT_PROBLEM, (pr_b39, rc_b39, cap_b39)
    assert "invalid PACT_PLUGIN_ROOT:" in cap_b39.err, cap_b39.err
    assert "lone UTF-16 surrogate" in cap_b39.err, cap_b39.err
    assert "~/nonexistent-\ufffd" in cap_b39.err, cap_b39.err
    assert "unexpandable home prefix" not in cap_b39.err, cap_b39.err
    assert "HOME is empty" not in cap_b39.err, cap_b39.err

    # COLD-R106-N2: _resolve_cli_plugin_root validates canonical .resolve() targets for
    # lone surrogates, unsafe control/bidi chars, non-ASCII whitespace, and symlink loops
    # while returning un-resolved plugin_root for clean ASCII symlinks.
    def _seed_min_plugin(target_plugin: Path) -> None:
        (target_plugin / "hooks").mkdir(parents=True, exist_ok=True)
        (target_plugin / "hooks" / "hooks.json").write_text('{"hooks": {}}\n', encoding="utf-8")
        (target_plugin / "agents").mkdir(parents=True, exist_ok=True)
        (target_plugin / "agents" / "pact-orchestrator.md").write_text(
            "---\nname: pact-orchestrator\ndescription: minimal\n---\nBody\n",
            encoding="utf-8",
        )

    surr_target_parent = tmp_path / os.fsdecode(b"bad_\x80_dir")
    surr_target_plugin = surr_target_parent / "pact-plugin"
    try:
        (surr_target_plugin / "hooks").mkdir(parents=True)
    except OSError:
        if sys.platform.startswith("linux"):
            raise
    else:
        _seed_min_plugin(surr_target_plugin)
        clean_surr_link = tmp_path / "r106-clean-surr-link"
        clean_surr_link.symlink_to(surr_target_plugin, target_is_directory=True)
        pb_flag_surr = tmp_path / "r106-pb-flag-surr.json"
        pb_env_surr = tmp_path / "r106-pb-env-surr.json"

        surr_flag_buf = io.BytesIO()
        surr_flag_stream = io.TextIOWrapper(surr_flag_buf, encoding="ascii", errors="strict")
        with monkeypatch.context() as mp_n2_flag:
            mp_n2_flag.setattr(sys, "stderr", surr_flag_stream)
            rc_n2_flag = cli.main(
                [
                    "playbook",
                    "build",
                    "--platform",
                    "antigravity",
                    "--plugin-root",
                    str(clean_surr_link),
                    "--out",
                    str(pb_flag_surr),
                ]
            )
        surr_flag_stream.flush()
        err_n2_flag = surr_flag_buf.getvalue().decode("ascii")
        assert rc_n2_flag == cli.EXIT_USAGE, err_n2_flag
        assert "invalid --plugin-root:" in err_n2_flag, err_n2_flag
        assert "resolved path" in err_n2_flag, err_n2_flag
        assert "lone UTF-16 surrogate" in err_n2_flag, err_n2_flag
        assert not pb_flag_surr.exists()

        surr_env_buf = io.BytesIO()
        surr_env_stream = io.TextIOWrapper(surr_env_buf, encoding="ascii", errors="strict")
        with monkeypatch.context() as mp_n2_env:
            mp_n2_env.setenv("PACT_PLUGIN_ROOT", str(clean_surr_link))
            mp_n2_env.setattr(sys, "stderr", surr_env_stream)
            rc_n2_env = cli.main(
                [
                    "playbook",
                    "build",
                    "--platform",
                    "antigravity",
                    "--out",
                    str(pb_env_surr),
                ]
            )
        surr_env_stream.flush()
        err_n2_env = surr_env_buf.getvalue().decode("ascii")
        assert rc_n2_env == cli.EXIT_PROBLEM, err_n2_env
        assert "invalid PACT_PLUGIN_ROOT:" in err_n2_env, err_n2_env
        assert "resolved path" in err_n2_env, err_n2_env
        assert "lone UTF-16 surrogate" in err_n2_env, err_n2_env
        assert not pb_env_surr.exists()

    for n2_lbl, n2_dir_name, n2_expected in (
        ("nbsp", "bad_café_\u00a0_dir", "non-ASCII-space whitespace"),
        ("bidi", "bad_café_\u202e_dir", "control/bidi"),
        ("newline", "bad_café_\n_dir", "control/bidi"),
    ):
        n2_target_plugin = tmp_path / n2_dir_name / "pact-plugin"
        _seed_min_plugin(n2_target_plugin)
        n2_link = tmp_path / f"r106-clean-{n2_lbl}-link"
        n2_link.symlink_to(n2_target_plugin, target_is_directory=True)
        pb_n2_flag = tmp_path / f"r106-pb-flag-{n2_lbl}.json"
        pb_n2_env = tmp_path / f"r106-pb-env-{n2_lbl}.json"

        n2_flag_buf = io.BytesIO()
        n2_flag_stream = io.TextIOWrapper(n2_flag_buf, encoding="ascii", errors="strict")
        with monkeypatch.context() as mp_n2_f:
            mp_n2_f.setattr(sys, "stderr", n2_flag_stream)
            rc_f = cli.main(
                [
                    "playbook",
                    "build",
                    "--platform",
                    "antigravity",
                    "--plugin-root",
                    str(n2_link),
                    "--out",
                    str(pb_n2_flag),
                ]
            )
        n2_flag_stream.flush()
        err_f = n2_flag_buf.getvalue().decode("ascii")
        assert rc_f == cli.EXIT_USAGE, (n2_lbl, err_f)
        assert "invalid --plugin-root:" in err_f and "resolved path" in err_f, (n2_lbl, err_f)
        assert n2_expected in err_f, (n2_lbl, err_f)
        assert not pb_n2_flag.exists()

        n2_env_buf = io.BytesIO()
        n2_env_stream = io.TextIOWrapper(n2_env_buf, encoding="ascii", errors="strict")
        with monkeypatch.context() as mp_n2_case:
            mp_n2_case.setenv("PACT_PLUGIN_ROOT", str(n2_link))
            mp_n2_case.setattr(sys, "stderr", n2_env_stream)
            rc_e = cli.main(
                [
                    "playbook",
                    "build",
                    "--platform",
                    "antigravity",
                    "--out",
                    str(pb_n2_env),
                ]
            )
        n2_env_stream.flush()
        err_e = n2_env_buf.getvalue().decode("ascii")
        assert rc_e == cli.EXIT_PROBLEM, (n2_lbl, err_e)
        assert "invalid PACT_PLUGIN_ROOT:" in err_e and "resolved path" in err_e, (n2_lbl, err_e)
        assert n2_expected in err_e, (n2_lbl, err_e)
        assert not pb_n2_env.exists()

    # Symlink loop hits plugin_root.resolve() except-handler cleanly for both flag (EXIT_USAGE) and env (EXIT_PROBLEM).
    loop_a = tmp_path / "r106-loop-a"
    loop_b = tmp_path / "r106-loop-b"
    loop_a.symlink_to(loop_b)
    loop_b.symlink_to(loop_a)
    pb_loop_flag = tmp_path / "r106-pb-loop-flag.json"
    pb_loop_env = tmp_path / "r106-pb-loop-env.json"
    rc_loop_flag = cli.main(
        [
            "playbook",
            "build",
            "--platform",
            "antigravity",
            "--plugin-root",
            str(loop_a),
            "--out",
            str(pb_loop_flag),
        ]
    )
    cap_loop_flag = capsys.readouterr()
    assert rc_loop_flag == cli.EXIT_USAGE, cap_loop_flag
    assert "invalid --plugin-root: cannot resolve path:" in cap_loop_flag.err, cap_loop_flag.err
    assert not pb_loop_flag.exists()

    with monkeypatch.context() as mp_loop_env:
        mp_loop_env.setenv("PACT_PLUGIN_ROOT", str(loop_a))
        rc_loop_env = cli.main(
            [
                "playbook",
                "build",
                "--platform",
                "antigravity",
                "--out",
                str(pb_loop_env),
            ]
        )
        cap_loop_env = capsys.readouterr()
    assert rc_loop_env == cli.EXIT_PROBLEM, cap_loop_env
    assert "invalid PACT_PLUGIN_ROOT: cannot resolve path:" in cap_loop_env.err, cap_loop_env.err
    assert not pb_loop_env.exists()

    # OSError / ValueError from plugin_root.resolve() also map cleanly on strict-ASCII stderr.
    resolve_exc_sentinel = tmp_path / "r106-resolve-exc-sentinel"
    _seed_min_plugin(resolve_exc_sentinel)
    orig_path_resolve = Path.resolve
    for exc_cls in (OSError, ValueError):
        def _boom_resolve(
            self_p: Path,
            strict: bool = False,
            _cls: type[Exception] = exc_cls,
        ) -> Path:
            if self_p == resolve_exc_sentinel:
                raise _cls("resolve café \ud800 failed")
            return orig_path_resolve(self_p, strict=strict)

        for use_flag in (True, False):
            exc_buf = io.BytesIO()
            exc_stream = io.TextIOWrapper(exc_buf, encoding="ascii", errors="strict")
            with monkeypatch.context() as mp_res_exc:
                mp_res_exc.setattr(Path, "resolve", _boom_resolve)
                mp_res_exc.setattr(sys, "stderr", exc_stream)
                if use_flag:
                    pr_x, rc_x = cli._resolve_cli_plugin_root(str(resolve_exc_sentinel))
                else:
                    mp_res_exc.setenv("PACT_PLUGIN_ROOT", str(resolve_exc_sentinel))
                    pr_x, rc_x = cli._resolve_cli_plugin_root(None)
            exc_stream.flush()
            err_x = exc_buf.getvalue().decode("ascii")
            assert pr_x is None and rc_x == (cli.EXIT_USAGE if use_flag else cli.EXIT_PROBLEM), (
                exc_cls,
                use_flag,
                err_x,
            )
            assert "cannot resolve path:" in err_x, (exc_cls, use_flag, err_x)

    # Positive control: clean ASCII symlink preserves un-resolved path and builds playbook cleanly.
    clean_real_plugin = tmp_path / "r106-clean-real" / "pact-plugin"
    _seed_min_plugin(clean_real_plugin)
    clean_ok_link = tmp_path / "r106-clean-ok-link"
    clean_ok_link.symlink_to(clean_real_plugin, target_is_directory=True)
    assert cli._resolve_cli_plugin_root(str(clean_ok_link)) == (clean_ok_link, None)
    pb_clean_ok = tmp_path / "r106-pb-clean-ok.json"
    rc_clean_ok = cli.main(
        [
            "playbook",
            "build",
            "--platform",
            "antigravity",
            "--plugin-root",
            str(clean_ok_link),
            "--out",
            str(pb_clean_ok),
        ]
    )
    cap_clean_ok = capsys.readouterr()
    assert rc_clean_ok == cli.EXIT_OK, cap_clean_ok
    assert pb_clean_ok.is_file()

    with monkeypatch.context() as mp_res_surr:
        mp_res_surr.delenv("PACT_PLUGIN_ROOT", raising=False)
        mp_res_surr.setattr(
            cli,
            "_plugin_root_from",
            lambda _v: Path("/tmp/resolved\ud800/plugin"),
        )
        rc_res_env = cli.main(["serve", "--socket", str(private_sock_dir / "res-env.sock")])
        cap_res_env = capsys.readouterr()
        assert rc_res_env == cli.EXIT_PROBLEM, cap_res_env
        assert "lone UTF-16 surrogate" in cap_res_env.err, cap_res_env.err

        rc_res_flag = cli.main(
            [
                "serve",
                "--socket",
                str(private_sock_dir / "res-flag.sock"),
                "--plugin-root",
                str(plugin_root),
            ]
        )
        cap_res_flag = capsys.readouterr()
        assert rc_res_flag == cli.EXIT_USAGE, cap_res_flag
        assert "lone UTF-16 surrogate" in cap_res_flag.err, cap_res_flag.err

    for bad_surr_sock in (
        f"{private_sock_dir}/bad\ud800.sock",
        f"{private_sock_dir}/bad\udc80.sock",
    ):
        sock_err_buf = io.BytesIO()
        sock_err_stream = io.TextIOWrapper(sock_err_buf, encoding="ascii", errors="strict")
        with monkeypatch.context() as mp_surr_sock:
            mp_surr_sock.setattr(sys, "stderr", sock_err_stream)
            rc_surr_sock = cli.main(
                [
                    "serve",
                    "--socket",
                    bad_surr_sock,
                    "--plugin-root",
                    str(plugin_root),
                ]
            )
        sock_err_stream.flush()
        err_surr_sock = sock_err_buf.getvalue().decode("ascii")
        assert rc_surr_sock == cli.EXIT_PROBLEM, (bad_surr_sock, err_surr_sock)
        assert err_surr_sock.startswith("pact: "), (bad_surr_sock, err_surr_sock)
        assert "invalid --socket" in err_surr_sock, (bad_surr_sock, err_surr_sock)
        assert "lone UTF-16 surrogate" in err_surr_sock, (bad_surr_sock, err_surr_sock)
        assert "Traceback" not in err_surr_sock, err_surr_sock

    # R106-TEST-B6 (B41): direct --socket lone-surrogate guard (cli.py:4317) rejects BEFORE
    # --adapter-state-root validation (which would return EXIT_USAGE=2).
    b41_err_buf = io.BytesIO()
    b41_err_stream = io.TextIOWrapper(b41_err_buf, encoding="ascii", errors="strict")
    with monkeypatch.context() as mp_b41:
        mp_b41.setattr(sys, "stderr", b41_err_stream)
        rc_b41 = cli.main(
            [
                "serve",
                "--socket",
                "/tmp/bad\ud800.sock",
                "--adapter-state-root",
                "/tmp/bad\x00sr",
                "--plugin-root",
                str(plugin_root),
            ]
        )
    b41_err_stream.flush()
    err_b41 = b41_err_buf.getvalue().decode("ascii")
    assert rc_b41 == cli.EXIT_PROBLEM, err_b41
    assert "invalid --socket" in err_b41, err_b41
    assert "lone UTF-16 surrogate" in err_b41, err_b41
    assert "--adapter-state-root" not in err_b41, err_b41

    def _raise_serve_value_error(
        _sock: Path,
        _plugin: Path,
        *,
        idle_timeout_s: float | None = None,
    ) -> None:
        raise ValueError("bad \ud800 socket path")

    with monkeypatch.context() as mp_serve_ve:
        mp_serve_ve.setattr(warm_mod, "serve", _raise_serve_value_error)
        rc_serve_ve = cli.main(
            [
                "serve",
                "--socket",
                str(private_sock_dir / "clean-ve.sock"),
                "--plugin-root",
                str(plugin_root),
            ]
        )
        cap_serve_ve = capsys.readouterr()
    assert rc_serve_ve == cli.EXIT_PROBLEM, cap_serve_ve
    assert cap_serve_ve.err.startswith("pact: "), cap_serve_ve.err
    assert "socket path" in cap_serve_ve.err, cap_serve_ve.err
    assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in cap_serve_ve.err), cap_serve_ve.err
    assert "Traceback" not in cap_serve_ve.err, cap_serve_ve.err


def test_r19_s1_symlinked_parent_mount_allows_venv_state_root_doctor_and_omits_reset_hint_on_cli(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R19-S1: symlinked parent mounts work across --venv, --state-root, and doctor; direct/warmSocket-parent symlinks fail closed; CLI errors omit --reset hint."""
    import shutil

    from pact_harness.install import AntigravityInstallError, install_antigravity
    from pact_harness.paths import resolve_plugin_root

    real_home = tmp_path / "real-home"
    alice_real = real_home / "alice"
    mount_state_real = real_home / "state"
    alice_real.mkdir(parents=True)
    mount_state_real.mkdir(parents=True)

    sym_home = tmp_path / "sym-home"
    sym_home.symlink_to(real_home, target_is_directory=True)
    alice_home = sym_home / "alice"
    mount_state = sym_home / "state"

    for var in list(os.environ):
        if var == "PACT_GH":
            continue
        if var.startswith(("AGY_", "ANTIGRAVITY_", "DSH_", "CLAUDE_", "KIMI_", "PACT_")):
            monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(alice_home))
    monkeypatch.setenv("PACT_ANTIGRAVITY_WARM", "0")

    # 1) `pact install antigravity --venv` succeeds under HOME=sym-home/alice
    rc_venv = cli.main(["install", "antigravity", "--venv", "--no-skills", "--json"])
    cap_venv = capsys.readouterr()
    assert rc_venv == cli.EXIT_OK, cap_venv
    assert (alice_home / ".pact" / "venv").is_dir()

    # 2) `pact install antigravity --state-root "$HOME/.pact"` succeeds under sym-home/alice
    rc_sr = cli.main(
        [
            "install",
            "antigravity",
            "--state-root",
            str(alice_home / ".pact"),
            "--no-skills",
            "--json",
        ]
    )
    cap_sr = capsys.readouterr()
    assert rc_sr == cli.EXIT_OK, cap_sr

    # 3) Option B uniform contract: mount_link/state (direct child of symlinked mount) also succeeds
    rc_ms = cli.main(
        [
            "install",
            "antigravity",
            "--state-root",
            str(mount_state),
            "--no-skills",
            "--json",
        ]
    )
    cap_ms = capsys.readouterr()
    assert rc_ms == cli.EXIT_OK, cap_ms

    # Re-pin to alice_home/.pact and verify doctor passes with stateRoot, warmSocket, and pluginRoot under sym-home
    rc_sr2 = cli.main(
        [
            "install",
            "antigravity",
            "--state-root",
            str(alice_home / ".pact"),
            "--no-skills",
            "--json",
        ]
    )
    cap_sr2 = capsys.readouterr()
    assert rc_sr2 == cli.EXIT_OK, cap_sr2
    plugin_dir = Path(json.loads(cap_sr2.out)["plugin_dir"])
    cfg_path = plugin_dir / "pact-config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))

    # Copy minimal hooks/hooks.json plugin tree under sym-home/alice/plugin-copy to test pluginRoot under symlinked mount
    plugin_copy = alice_home / "plugin-copy"
    (plugin_copy / "hooks").mkdir(parents=True)
    source_plugin = resolve_plugin_root()
    assert source_plugin is not None
    shutil.copy2(source_plugin / "hooks" / "hooks.json", plugin_copy / "hooks" / "hooks.json")

    warm_sock_dir = alice_home / ".pact" / "antigravity"
    warm_sock_dir.mkdir(parents=True, exist_ok=True)
    warm_sock_dir.chmod(0o700)
    cfg["warmSocket"] = str(warm_sock_dir / "worker.sock")
    cfg["pluginRoot"] = str(plugin_copy)
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

    rc_doc = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    cap_doc = capsys.readouterr()
    assert rc_doc == cli.EXIT_OK, cap_doc
    doc = json.loads(cap_doc.out)
    assert doc["errors"] == [], doc["errors"]
    assert doc["antigravity_plugin"]["profile_settings"] is not None

    # 4) Direct symlink --state-root AND padded symlink fail closed with NO misleading --reset hint
    direct_sym = tmp_path / "direct-state-link"
    direct_sym.symlink_to(mount_state_real, target_is_directory=True)
    rc_bad_sr = cli.main(
        [
            "install",
            "antigravity",
            "--state-root",
            str(direct_sym),
            "--no-skills",
            "--json",
        ]
    )
    cap_bad_sr = capsys.readouterr()
    assert rc_bad_sr == cli.EXIT_PROBLEM, cap_bad_sr
    assert "symlink" in cap_bad_sr.err.lower(), cap_bad_sr.err
    assert "--reset" not in cap_bad_sr.err, cap_bad_sr.err

    # Padded symlinks on --state-root also fail closed with NO --reset hint:
    # trailing-space absolute symlink hits symlink rejection; leading-space relative
    # symlink fails closed as non-absolute (matching unified _optional_path()).
    work_cwd = tmp_path / "cwd-r19-s1"
    work_cwd.mkdir()
    trailing_sym = work_cwd / "padded-state-link "
    trailing_sym.symlink_to(mount_state_real, target_is_directory=True)
    rc_trailing = cli.main(
        [
            "install",
            "antigravity",
            "--state-root",
            str(trailing_sym),
            "--no-skills",
            "--json",
        ]
    )
    cap_trailing = capsys.readouterr()
    assert rc_trailing == cli.EXIT_PROBLEM, cap_trailing
    assert "symlink" in cap_trailing.err.lower(), cap_trailing.err
    assert "--reset" not in cap_trailing.err, cap_trailing.err

    (work_cwd / " padded-state-link").symlink_to(mount_state_real, target_is_directory=True)
    monkeypatch.chdir(work_cwd)
    rc_pad = cli.main(
        [
            "install",
            "antigravity",
            "--state-root",
            " padded-state-link",
            "--no-skills",
            "--json",
        ]
    )
    cap_pad = capsys.readouterr()
    assert rc_pad == cli.EXIT_PROBLEM, cap_pad
    assert "leading whitespace" in cap_pad.err.lower(), cap_pad.err
    assert "--reset" not in cap_pad.err, cap_pad.err

    rc_rel = cli.main(
        [
            "install",
            "antigravity",
            "--state-root",
            "padded-state-link",
            "--no-skills",
            "--json",
        ]
    )
    cap_rel = capsys.readouterr()
    assert rc_rel == cli.EXIT_PROBLEM, cap_rel
    assert "absolute" in cap_rel.err.lower(), cap_rel.err
    assert "--reset" not in cap_rel.err, cap_rel.err

    # 5) Preserved symlinked warmSocket.parent and direct stateRoot fail reinstall WITH --reset hint
    sym_sock_parent = tmp_path / "sym-sock-parent"
    sym_sock_parent.symlink_to(warm_sock_dir, target_is_directory=True)
    bad_cfg = {**cfg, "warmSocket": str(sym_sock_parent / "worker.sock")}
    cfg_path.write_text(json.dumps(bad_cfg, indent=2) + "\n", encoding="utf-8")
    with pytest.raises(AntigravityInstallError, match=r"symlink.*--reset"):
        install_antigravity(
            source_plugin,
            antigravity_home=alice_home / ".gemini" / "config",
            include_skills=False,
        )

    # Doctor rejects symlinked warmSocket.parent without misleading --reset hint
    rc_doc_bad = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    cap_doc_bad = capsys.readouterr()
    assert rc_doc_bad == cli.EXIT_PROBLEM, cap_doc_bad
    doc_bad = json.loads(cap_doc_bad.out)
    assert any(
        err.startswith("antigravity_config_invalid:") and "symlink" in err.lower()
        for err in doc_bad["errors"]
    ), doc_bad["errors"]
    assert all("--reset" not in err for err in doc_bad["errors"]), doc_bad["errors"]


def test_r21_s3_unexpandable_tilde_and_poisoned_home_never_crash_doctor_install_or_uninstall(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R21-S3: ~no_such_user_xyz and poisoned HOME return clean structured errors (never raw RuntimeError tracebacks) across doctor, install, and uninstall."""
    from pact_harness.install import install_antigravity
    from pact_harness.paths import resolve_plugin_root

    home = tmp_path / "home-r21-s3"
    state = tmp_path / "state-r21-s3"
    agy_cfg = tmp_path / "agy-r21-s3"
    home.mkdir()
    state.mkdir()
    agy_cfg.mkdir()

    for var in list(os.environ):
        if var == "PACT_GH":
            continue
        if var.startswith(("AGY_", "ANTIGRAVITY_", "DSH_", "CLAUDE_", "KIMI_", "PACT_")):
            monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setenv("ANTIGRAVITY_CONFIG_DIR", str(agy_cfg))
    monkeypatch.setenv("PACT_ANTIGRAVITY_WARM", "0")

    source_plugin = resolve_plugin_root()
    assert source_plugin is not None
    res = install_antigravity(
        source_plugin,
        antigravity_home=agy_cfg,
        state_root=state,
        include_skills=False,
    )
    cfg_path = res.plugin_dir / "pact-config.json"
    mcp_path = res.plugin_dir / "mcp_config.json"
    orig_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    orig_mcp = json.loads(mcp_path.read_text(encoding="utf-8"))

    # 1) ANTIGRAVITY_CONFIG_DIR="~no_such_user_xyz/cfg" in doctor (text & --json)
    with monkeypatch.context() as mp:
        mp.setenv("ANTIGRAVITY_CONFIG_DIR", "~no_such_user_xyz/cfg")
        rc_j = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        cap_j = capsys.readouterr()
        assert rc_j == cli.EXIT_PROBLEM, cap_j
        assert "Traceback" not in cap_j.err
        doc_j = json.loads(cap_j.out)
        assert any(
            err.startswith("antigravity_home_invalid:") for err in doc_j["errors"]
        ), doc_j["errors"]

        rc_t = cli.main(["doctor", "--adapter", "antigravity"])
        cap_t = capsys.readouterr()
        assert rc_t == cli.EXIT_PROBLEM, cap_t
        assert "Traceback" not in cap_t.err

    # 2) pact-config.json with ~no_such_user_xyz in stateRoot / warmSocket / pluginRoot
    for key, bad_val in (
        ("stateRoot", "~no_such_user_xyz/state"),
        ("warmSocket", "~no_such_user_xyz/worker.sock"),
        ("pluginRoot", "~no_such_user_xyz/plugin"),
    ):
        cfg_path.write_text(
            json.dumps({**orig_cfg, key: bad_val}, indent=2) + "\n", encoding="utf-8"
        )
        rc_cfg = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        cap_cfg = capsys.readouterr()
        assert rc_cfg == cli.EXIT_PROBLEM, (key, cap_cfg)
        assert "Traceback" not in cap_cfg.err
        doc_cfg = json.loads(cap_cfg.out)
        assert any(
            err.startswith("antigravity_config_invalid:") for err in doc_cfg["errors"]
        ), (key, doc_cfg["errors"])
    cfg_path.write_text(json.dumps(orig_cfg, indent=2) + "\n", encoding="utf-8")

    # 3) mcp_config.json with ~no_such_user_xyz in PACT_HOME / CLAUDE_CONFIG_DIR
    bad_mcp = json.loads(json.dumps(orig_mcp))
    bad_mcp["mcpServers"]["pact"]["env"]["PACT_HOME"] = "~no_such_user_xyz/state"
    bad_mcp["mcpServers"]["pact"]["env"]["CLAUDE_CONFIG_DIR"] = "~no_such_user_xyz/state"
    mcp_path.write_text(json.dumps(bad_mcp, indent=2) + "\n", encoding="utf-8")
    rc_mcp = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    cap_mcp = capsys.readouterr()
    assert rc_mcp == cli.EXIT_PROBLEM, cap_mcp
    assert "Traceback" not in cap_mcp.err
    doc_mcp = json.loads(cap_mcp.out)
    assert any(
        err.startswith("antigravity_mcp_env_unsafe:") for err in doc_mcp["errors"]
    ), doc_mcp["errors"]
    mcp_path.write_text(json.dumps(orig_mcp, indent=2) + "\n", encoding="utf-8")

    # 4) doctor --state-root ~no_such_user_xyz/state (text & --json)
    for flag_set in (
        ["doctor", "--adapter", "antigravity", "--state-root", "~no_such_user_xyz/state", "--json"],
        ["doctor", "--adapter", "antigravity", "--state-root", "~no_such_user_xyz/state"],
    ):
        rc_sr = cli.main(flag_set)
        cap_sr = capsys.readouterr()
        assert rc_sr == cli.EXIT_PROBLEM, (flag_set, cap_sr)
        assert "Traceback" not in cap_sr.err
        if "--json" in flag_set:
            doc_sr = json.loads(cap_sr.out)
            assert any(
                err.startswith("invalid_state_root:") for err in doc_sr["errors"]
            ), doc_sr["errors"]
        else:
            assert "invalid_state_root:" in cap_sr.err

    # 5) Poisoned HOME="/tmp/evil\x1b[31m" + doctor --state-root ~/state (text & --json)
    with monkeypatch.context() as mp_home:
        mp_home.setenv("HOME", "/tmp/evil\x1b[31m")
        for flag_set in (
            ["doctor", "--adapter", "antigravity", "--state-root", "~/state", "--json"],
            ["doctor", "--adapter", "antigravity", "--state-root", "~/state"],
        ):
            rc_ph = cli.main(flag_set)
            cap_ph = capsys.readouterr()
            assert rc_ph == cli.EXIT_PROBLEM, (flag_set, cap_ph)
            assert "Traceback" not in cap_ph.err
            assert "\x1b" not in cap_ph.out and "\x1b" not in cap_ph.err
            if "--json" in flag_set:
                assert "\\u001b" not in cap_ph.out, cap_ph.out
                doc_ph = json.loads(cap_ph.out)
                assert any(
                    err.startswith("invalid_state_root:") for err in doc_ph["errors"]
                ), doc_ph["errors"]
                for err in doc_ph["errors"]:
                    assert "\x1b" not in err and "[31m" not in err, err
            else:
                assert "invalid_state_root:" in cap_ph.err

    # 6) install & uninstall with ~no_such_user_xyz flags/env fail cleanly with EXIT_PROBLEM
    bad_cli_invocations = [
        ["install", "antigravity", "--state-root", "~no_such_user_xyz/state", "--no-skills"],
        ["install", "antigravity", "--antigravity-home", "~no_such_user_xyz/agy", "--no-skills"],
        ["install", "antigravity", "--plugin-root", "~no_such_user_xyz/p", "--no-skills"],
        ["install", "antigravity", "--scope", "workspace", "--target", "~no_such_user_xyz/ws", "--no-skills"],
        ["uninstall", "antigravity", "--antigravity-home", "~no_such_user_xyz/agy"],
        ["uninstall", "antigravity", "--scope", "workspace", "--target", "~no_such_user_xyz/ws"],
    ]
    for argv in bad_cli_invocations:
        rc_bad = cli.main(argv)
        cap_bad = capsys.readouterr()
        assert rc_bad == cli.EXIT_PROBLEM, (argv, cap_bad)
        assert "Traceback" not in cap_bad.err
        assert cap_bad.err.startswith("pact: "), (argv, cap_bad.err)

    with monkeypatch.context() as mp_u:
        mp_u.setenv("ANTIGRAVITY_CONFIG_DIR", "~no_such_user_xyz/agy")
        rc_un = cli.main(["uninstall", "antigravity"])
        cap_un = capsys.readouterr()
        assert rc_un == cli.EXIT_PROBLEM, cap_un
        assert "Traceback" not in cap_un.err
        assert cap_un.err.startswith("pact: "), cap_un.err

    # 7) COLD-R88-S1: default unpinned global install (PACT_HOME unset) validates
    #    default $HOME/.pact on disk pre-flight before writing ANY destination files.
    r88_s1_sym_home = tmp_path / "r88-s1-sym-home"
    r88_s1_sym_home.mkdir()
    r88_s1_sym_target = tmp_path / "r88-s1-sym-target"
    r88_s1_sym_target.mkdir()
    (r88_s1_sym_home / ".pact").symlink_to(r88_s1_sym_target, target_is_directory=True)

    r88_s1_file_home = tmp_path / "r88-s1-file-home"
    r88_s1_file_home.mkdir()
    (r88_s1_file_home / ".pact").write_text("not-a-dir\n", encoding="utf-8")

    r88_s1_enotdir_home = tmp_path / "r88-s1-home-file"
    r88_s1_enotdir_home.write_text("home-is-a-file\n", encoding="utf-8")

    for s1_label, bad_home_path, expected_substr in (
        ("symlink_dot_pact", r88_s1_sym_home, "symlink"),
        ("regular_file_dot_pact", r88_s1_file_home, "not a directory"),
        ("regular_file_home_enotdir", r88_s1_enotdir_home, "cannot be inspected"),
    ):
        dest_agy = tmp_path / f"r88-s1-dest-{s1_label}"
        with monkeypatch.context() as mp_s1:
            mp_s1.delenv("PACT_HOME", raising=False)
            mp_s1.delenv("ANTIGRAVITY_CONFIG_DIR", raising=False)
            mp_s1.setenv("HOME", str(bad_home_path))
            rc_s1 = cli.main(
                [
                    "install",
                    "antigravity",
                    "--antigravity-home",
                    str(dest_agy),
                    "--no-skills",
                ]
            )
            cap_s1 = capsys.readouterr()
        assert rc_s1 == cli.EXIT_PROBLEM, (s1_label, cap_s1)
        assert "Traceback" not in cap_s1.err
        assert expected_substr in cap_s1.err, (s1_label, cap_s1.err)
        assert not dest_agy.exists(), f"{s1_label} wrote destination files despite preflight failure"

    # C26-CAG-04: regular file at --antigravity-home or default $HOME/.gemini/config reports
    # "exists and is not a directory" (NOT "cannot be inspected" from unhandled NotADirectoryError).
    c26_reg_agy_home = tmp_path / "c26-cag04-agy-home-file"
    c26_reg_agy_home.write_text("not-a-directory\n", encoding="utf-8")
    c26_reg_cfg_home = tmp_path / "c26-cag04-home"
    (c26_reg_cfg_home / ".gemini").mkdir(parents=True)
    (c26_reg_cfg_home / ".gemini" / "config").write_text("not-a-directory\n", encoding="utf-8")
    for cag04_lbl, cag04_home, cag04_argv in (
        (
            "explicit_antigravity_home_file",
            tmp_path / "c26-cag04-clean-home",
            [
                "install",
                "antigravity",
                "--antigravity-home",
                str(c26_reg_agy_home),
                "--no-skills",
                "--no-mcp",
            ],
        ),
        (
            "default_home_gemini_config_file",
            c26_reg_cfg_home,
            ["install", "antigravity", "--no-skills", "--no-mcp"],
        ),
    ):
        cag04_home.mkdir(exist_ok=True)
        with monkeypatch.context() as mp_cag04:
            mp_cag04.delenv("PACT_HOME", raising=False)
            mp_cag04.delenv("ANTIGRAVITY_CONFIG_DIR", raising=False)
            mp_cag04.setenv("HOME", str(cag04_home))
            rc_cag04 = cli.main(cag04_argv)
            cap_cag04 = capsys.readouterr()
        assert rc_cag04 == cli.EXIT_PROBLEM, (cag04_lbl, cap_cag04)
        assert "Traceback" not in cap_cag04.err, (cag04_lbl, cap_cag04)
        assert "exists and is not a directory" in cap_cag04.err, (cag04_lbl, cap_cag04.err)
        assert "cannot be inspected" not in cap_cag04.err, (cag04_lbl, cap_cag04.err)

    # Positive controls: clean missing $HOME/.pact and clean existing directory $HOME/.pact install cleanly
    for ok_label, precreate_dot_pact in (("missing_dot_pact", False), ("existing_dir_dot_pact", True)):
        ok_home = tmp_path / f"r88-s1-ok-home-{ok_label}"
        ok_home.mkdir()
        if precreate_dot_pact:
            (ok_home / ".pact").mkdir()
        ok_dest = tmp_path / f"r88-s1-ok-dest-{ok_label}"
        with monkeypatch.context() as mp_ok:
            mp_ok.delenv("PACT_HOME", raising=False)
            mp_ok.delenv("ANTIGRAVITY_CONFIG_DIR", raising=False)
            mp_ok.setenv("HOME", str(ok_home))
            rc_ok = cli.main(
                [
                    "install",
                    "antigravity",
                    "--antigravity-home",
                    str(ok_dest),
                    "--no-skills",
                    "--json",
                ]
            )
            cap_ok = capsys.readouterr()
        assert rc_ok == cli.EXIT_OK, (ok_label, cap_ok)
        assert (ok_dest / "plugins" / "pact" / "pact-config.json").is_file()

    # 8) R111-ARCH-N2 + sibling Py3.14 parity: pact doctor --adapter antigravity
    #    (_inspect_antigravity_plugin), _validate_antigravity_cli_path, _read_antigravity_activation,
    #    _is_plugin_hook_shim_token, and _peek_antigravity_pinned_state_root fail closed on
    #    0000 (EACCES) and ELOOP even under Py3.14-simulated Path.is_symlink/exists/is_dir -> False.
    from pact_harness import cli_antigravity as _cli_ag_r111

    r111_cli_root = tmp_path / "r111-cli-p314"
    r111_cli_root.mkdir(mode=0o700)
    r111_loop_a = r111_cli_root / "loop_a"
    r111_loop_b = r111_cli_root / "loop_b"
    r111_loop_a.symlink_to(r111_loop_b)
    r111_loop_b.symlink_to(r111_loop_a)
    r111_real_dir = r111_cli_root / "real_dir"
    r111_real_dir.mkdir(mode=0o700)
    r111_reg_file = r111_cli_root / "reg_file"
    r111_reg_file.write_text("not-a-dir\n", encoding="utf-8")
    r111_sym_to_loop = r111_cli_root / "sym_to_loop"
    r111_sym_to_loop.symlink_to(r111_loop_a)
    r111_sym_plugins_home = r111_cli_root / "sym_plugins_home"
    r111_sym_plugins_home.mkdir(mode=0o700)
    (r111_sym_plugins_home / "plugins").symlink_to(r111_loop_a)
    r111_sym_plugin_home = r111_cli_root / "sym_plugin_home"
    (r111_sym_plugin_home / "plugins").mkdir(parents=True)
    (r111_sym_plugin_home / "plugins" / "pact").symlink_to(r111_real_dir, target_is_directory=True)
    r111_sym_target = r111_cli_root / "sym_target"
    r111_sym_target.symlink_to(r111_real_dir, target_is_directory=True)
    r111_act_harness_sym_state = r111_cli_root / "act_harness_sym_state"
    r111_act_harness_sym_state.mkdir(mode=0o700)
    (r111_act_harness_sym_state / "pact-harness").symlink_to(
        r111_real_dir, target_is_directory=True
    )
    r111_locked_home = r111_cli_root / "locked_home_000"
    (r111_locked_home / "plugins" / "pact").mkdir(parents=True)
    r111_locked_plugins_home = r111_cli_root / "locked_plugins_home"
    (r111_locked_plugins_home / "plugins" / "pact").mkdir(parents=True)
    r111_locked_parent = r111_cli_root / "locked_parent_000"
    (r111_locked_parent / "agy").mkdir(parents=True)
    r112_locked_state = r111_cli_root / "r112_locked_state_000"
    r112_locked_state.mkdir(mode=0o700)
    r112_clean_state = r111_cli_root / "r112_clean_state_for_l315"
    r112_clean_state.mkdir(mode=0o700)

    _orig_is_sym_cli = Path.is_symlink
    _orig_exists_cli = Path.exists
    _orig_is_dir_cli = Path.is_dir

    def _py314_cli_false(orig_fn):
        def _wrapped(self: Path) -> bool:
            try:
                if self == r111_cli_root or self.is_relative_to(r111_cli_root):
                    return False
            except ValueError:
                pass
            return orig_fn(self)

        return _wrapped

    os.chmod(r111_locked_home, 0o000)
    os.chmod(r111_locked_plugins_home / "plugins", 0o000)
    os.chmod(r111_locked_parent, 0o000)
    try:
        for simulate_py314 in (False, True):
            with monkeypatch.context() as mp_r111:
                if simulate_py314:
                    mp_r111.setattr(Path, "is_symlink", _py314_cli_false(_orig_is_sym_cli))
                    mp_r111.setattr(Path, "exists", _py314_cli_false(_orig_exists_cli))
                    mp_r111.setattr(Path, "is_dir", _py314_cli_false(_orig_is_dir_cli))

                # (a) pact doctor --adapter antigravity (_inspect_antigravity_plugin)
                doctor_cases: list[tuple[str, Path, str]] = [
                    ("eloop_home", r111_loop_a / "agy", "antigravity_home_invalid:"),
                    ("reg_file_home", r111_reg_file, "antigravity_home_not_dir:"),
                    ("sym_home_to_loop", r111_sym_to_loop, "antigravity_home_symlink:"),
                    ("sym_plugins_to_loop", r111_sym_plugins_home, "antigravity_plugin_symlink:"),
                    ("sym_plugin_dir", r111_sym_plugin_home, "antigravity_plugin_symlink:"),
                ]
                if os.geteuid() != 0:
                    doctor_cases.extend(
                        [
                            ("locked_home_000", r111_locked_home, "antigravity_home_invalid:"),
                            (
                                "locked_plugins_000",
                                r111_locked_plugins_home,
                                "antigravity_home_invalid:",
                            ),
                            (
                                "locked_parent_000",
                                r111_locked_parent / "agy",
                                "antigravity_home_invalid:",
                            ),
                        ]
                    )
                for d_label, d_home, expected_prefix in doctor_cases:
                    mp_r111.setenv("ANTIGRAVITY_CONFIG_DIR", str(d_home))
                    rc_d = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                    cap_d = capsys.readouterr()
                    assert rc_d == cli.EXIT_PROBLEM, (simulate_py314, d_label, cap_d)
                    assert "Traceback" not in cap_d.err
                    doc_d = json.loads(cap_d.out)
                    assert any(
                        err.startswith(expected_prefix) for err in doc_d["errors"]
                    ), (simulate_py314, d_label, expected_prefix, doc_d["errors"])

                # (b) _validate_antigravity_cli_path (expanded, norm_path after CWD join, leaf_parts)
                p_sym, e_sym = _cli_ag_r111._validate_antigravity_cli_path(
                    str(r111_sym_target), "--target"
                )
                assert p_sym is None and e_sym is not None and "must not be a symlink" in e_sym
                p_eloop, e_eloop = _cli_ag_r111._validate_antigravity_cli_path(
                    str(r111_loop_a / "sub"), "--antigravity-home"
                )
                assert p_eloop is None and e_eloop is not None and "cannot be inspected" in e_eloop
                p_leaf_sym, e_leaf_sym = _cli_ag_r111._validate_antigravity_cli_path(
                    str(r111_sym_plugin_home),
                    "--antigravity-home",
                    leaf_parts=("plugins", "pact"),
                )
                assert (
                    p_leaf_sym is None
                    and e_leaf_sym is not None
                    and "install path must not be a symlink" in e_leaf_sym
                )
                with monkeypatch.context() as mp_rel_sym:
                    mp_rel_sym.chdir(r111_cli_root)
                    p_rel, e_rel = _cli_ag_r111._validate_antigravity_cli_path(
                        "sym_target", "--target"
                    )
                    assert p_rel is None and e_rel is not None and "must not be a symlink" in e_rel
                    # Directly exercises norm_path check (line ~4715) where expanded='.' is not a symlink
                    mp_rel_sym.setattr(Path, "cwd", staticmethod(lambda: r111_sym_target))
                    p_dot_sym, e_dot_sym = _cli_ag_r111._validate_antigravity_cli_path(
                        ".", "--target"
                    )
                    assert (
                        p_dot_sym is None
                        and e_dot_sym is not None
                        and "must not be a symlink" in e_dot_sym
                    )
                if os.geteuid() != 0:
                    p_lp, e_lp = _cli_ag_r111._validate_antigravity_cli_path(
                        str(r111_locked_parent / "agy"), "--antigravity-home"
                    )
                    assert p_lp is None and e_lp is not None and "cannot be inspected" in e_lp
                    p_lh, e_lh = _cli_ag_r111._validate_antigravity_cli_path(
                        str(r111_locked_home),
                        "--antigravity-home",
                        leaf_parts=("plugins", "pact"),
                    )
                    assert p_lh is None and e_lh is not None and "cannot be inspected" in e_lh
                    p_lpl, e_lpl = _cli_ag_r111._validate_antigravity_cli_path(
                        str(r111_locked_plugins_home),
                        "--antigravity-home",
                        leaf_parts=("plugins", "pact"),
                    )
                    assert p_lpl is None and e_lpl is not None and "cannot be inspected" in e_lpl

                # (c) sibling cli_antigravity.py guards (_read_antigravity_activation,
                #     _is_plugin_hook_shim_token, _peek_antigravity_pinned_state_root)
                act_sym, act_sym_err, _ = _cli_ag_r111._read_antigravity_activation(r111_sym_target)
                assert (
                    act_sym is None
                    and act_sym_err is not None
                    and act_sym_err.startswith("antigravity_activation_symlink_state_root:")
                )
                act_loop, act_loop_err, _ = _cli_ag_r111._read_antigravity_activation(
                    r111_loop_a / "state"
                )
                assert (
                    act_loop is None
                    and act_loop_err is not None
                    and act_loop_err.startswith("antigravity_activation_unreadable:")
                )
                act_h, act_h_err, _ = _cli_ag_r111._read_antigravity_activation(
                    r111_act_harness_sym_state
                )
                assert act_h is None and act_h_err is not None and "is a symlink" in act_h_err
                assert (
                    _cli_ag_r111._is_plugin_hook_shim_token(
                        str(r111_sym_plugin_home / "plugins" / "pact" / "scripts" / "pact-hook.py"),
                        r111_sym_plugin_home / "plugins" / "pact",
                    )
                    is False
                )
                assert (
                    _cli_ag_r111._is_plugin_hook_shim_token(
                        str(r111_loop_a / "scripts" / "pact-hook.py"),
                        r111_real_dir,
                    )
                    is False
                )
                assert (
                    _cli_ag_r111._peek_antigravity_pinned_state_root(
                        antigravity_home=r111_sym_to_loop
                    )
                    is None
                )
                assert (
                    _cli_ag_r111._peek_antigravity_pinned_state_root(
                        antigravity_home=r111_sym_plugin_home
                    )
                    is None
                )

                # (d) R112-TEST-N2: exact `antigravity_activation_unreadable:` diagnostic prefix
                #     on cli_antigravity.py:315 (`is_symlink_strict(harness_dir)` error path).
                if os.geteuid() != 0:
                    os.chmod(r112_locked_state, 0o000)
                    try:
                        act_hd, act_hd_err, act_hd_errs = _cli_ag_r111._read_antigravity_activation(
                            r112_locked_state
                        )
                        assert act_hd is None
                        assert act_hd_err is not None
                        assert act_hd_err.startswith("antigravity_activation_unreadable:"), act_hd_err
                        assert "pact-harness" in act_hd_err, act_hd_err
                        assert act_hd_errs == [act_hd_err]
                    finally:
                        os.chmod(r112_locked_state, 0o700)

                import errno as _errno_r112

                _orig_is_sym_strict_r112 = _cli_ag_r111.is_symlink_strict

                def _eloop_on_harness_dir(p: Path) -> bool:
                    if p == r112_clean_state / "pact-harness":
                        raise OSError(
                            _errno_r112.ELOOP, os.strerror(_errno_r112.ELOOP), str(p)
                        )
                    return _orig_is_sym_strict_r112(p)

                with monkeypatch.context() as mp_r112_act:
                    mp_r112_act.setattr(_cli_ag_r111, "is_symlink_strict", _eloop_on_harness_dir)
                    act_el, act_el_err, act_el_errs = _cli_ag_r111._read_antigravity_activation(
                        r112_clean_state
                    )
                    assert act_el is None
                    assert act_el_err is not None
                    assert act_el_err.startswith("antigravity_activation_unreadable:"), act_el_err
                    assert "pact-harness" in act_el_err, act_el_err
                    assert act_el_errs == [act_el_err]

        # (e) R112-SEC-N2: ELOOP / >40-hop symlink parity on cli_antigravity.py lines
        #     1239, 1299-1300, 1679, 1684 (resolve_reject_eloop instead of bare .resolve()).
        r112_plug_real = r111_cli_root / "r112_real_plugin"
        (r112_plug_real / "scripts").mkdir(parents=True, exist_ok=True)
        (r112_plug_real / "scripts" / "pact-hook.py").write_text("#!/usr/bin/env python3\n", encoding="utf-8")
        r112_hops_dir = r111_cli_root / "r112_41hops"
        r112_hops_dir.mkdir(exist_ok=True, mode=0o700)
        r112_trusted_src = _cli_ag_r111._trusted_pact_harness_src()

        def _make_41_hop_chain(prefix: str, target_dir: Path) -> Path:
            prev = target_dir
            for idx in range(41, -1, -1):
                link = r112_hops_dir / f"{prefix}_{idx}"
                if not link.is_symlink():
                    link.symlink_to(prev, target_is_directory=True)
                prev = link
            return prev

        r112_plug_41 = _make_41_hop_chain("plug", r112_plug_real)
        r112_src_41 = _make_41_hop_chain("src", r112_trusted_src)

        # Lines 1299-1300: _validate_antigravity_mcp_env(ANTIGRAVITY_PLUGIN_ROOT) rejects ELOOP/41-hop plugin_dir
        pr_eloop_err = _cli_ag_r111._validate_antigravity_mcp_env(
            {"ANTIGRAVITY_PLUGIN_ROOT": str(r112_plug_real)},
            plugin_dir=r112_plug_41 / "missing_sub",
        )
        assert pr_eloop_err is not None and "cannot be resolved" in pr_eloop_err, pr_eloop_err
        pr_loop_err = _cli_ag_r111._validate_antigravity_mcp_env(
            {"ANTIGRAVITY_PLUGIN_ROOT": str(r112_plug_real)},
            plugin_dir=r111_loop_a / "plug",
        )
        assert pr_loop_err is not None and "cannot be resolved" in pr_loop_err, pr_loop_err
        # Line 1299: pr_path itself raising ELOOP via _resolve_reject_eloop (TOCTOU after lstat)
        _orig_lstat_r112 = os.lstat
        _real_plug_st = _orig_lstat_r112(r112_plug_real)
        _pr_toctou_target = r111_loop_a / "plug"
        _pr_lstat_hits = 0

        def _toctou_lstat_once(p: object, *a: object, **kw: object) -> os.stat_result:
            nonlocal _pr_lstat_hits
            if not a and not kw and Path(os.fspath(p)) == _pr_toctou_target and _pr_lstat_hits == 0:
                _pr_lstat_hits += 1
                return _real_plug_st
            return _orig_lstat_r112(p, *a, **kw)  # type: ignore[arg-type]

        with monkeypatch.context() as mp_r112_pr:
            mp_r112_pr.setattr(os, "lstat", _toctou_lstat_once)
            pr_self_loop_err = _cli_ag_r111._validate_antigravity_mcp_env(
                {"ANTIGRAVITY_PLUGIN_ROOT": str(_pr_toctou_target)},
                plugin_dir=r112_plug_real,
            )
            assert (
                pr_self_loop_err is not None and "cannot be resolved" in pr_self_loop_err
            ), pr_self_loop_err

        # Line 1239: _validate_antigravity_mcp_env(PYTHONPATH) rejects ELOOP/41-hop via _resolve_reject_eloop
        with monkeypatch.context() as mp_r112_pp:
            mp_r112_pp.setattr(Path, "is_dir", lambda self: True)
            pp_41_err = _cli_ag_r111._validate_antigravity_mcp_env(
                {"PYTHONPATH": str(r112_src_41 / "missing_sub")},
                plugin_dir=r112_plug_real,
            )
            assert pp_41_err is not None and "cannot be resolved" in pp_41_err, pp_41_err
            pp_loop_err = _cli_ag_r111._validate_antigravity_mcp_env(
                {"PYTHONPATH": str(r111_loop_a / "src")},
                plugin_dir=r112_plug_real,
            )
            assert pp_loop_err is not None and "cannot be resolved" in pp_loop_err, pp_loop_err

        # Line 1679: _is_plugin_hook_shim_token rejects 41-hop missing-leaf plugin_dir (bare .resolve() returned True!)
        assert (
            _cli_ag_r111._is_plugin_hook_shim_token(
                str(r112_plug_real / "missing_sub" / "scripts" / "pact-hook.py"),
                r112_plug_41 / "missing_sub",
            )
            is False
        )

        # Line 1684: _is_plugin_hook_shim_token rejects 41-hop missing-leaf candidate_plugin_dir via _resolve_reject_eloop
        with monkeypatch.context() as mp_r112_tok:
            mp_r112_tok.setattr(_cli_ag_r111, "is_symlink_strict", lambda _p: False)
            mp_r112_tok.setattr(_cli_ag_r111, "_has_only_trusted_mount_symlinks", lambda _p: True)
            assert (
                _cli_ag_r111._is_plugin_hook_shim_token(
                    str(r112_plug_41 / "missing_sub" / "scripts" / "pact-hook.py"),
                    r112_plug_real / "missing_sub",
                )
                is False
            )
    finally:
        os.chmod(r111_locked_parent, 0o700)
        os.chmod(r111_locked_plugins_home / "plugins", 0o700)
        os.chmod(r111_locked_home, 0o700)


def test_r22_s1_s2_n1_doctor_hardens_home_pact_home_and_partial_mcp_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R22-S1/R22-S2/R22-N1: doctor rejects poisoned HOME/PACT_HOME, degrades cleanly when Path.home() fails with explicit abs paths, and blocks partial unsafe mcp_config.json env before probing."""
    from pact_harness.install.antigravity import install_antigravity
    from pact_harness.paths import resolve_plugin_root

    home = tmp_path / "home-r22"
    state = tmp_path / "state-r22"
    agy_cfg = tmp_path / "agy-r22"
    home.mkdir()
    state.mkdir()
    agy_cfg.mkdir()

    for var in list(os.environ):
        if var == "PACT_GH":
            continue
        if var.startswith(("AGY_", "ANTIGRAVITY_", "DSH_", "CLAUDE_", "KIMI_", "PACT_")):
            monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setenv("ANTIGRAVITY_CONFIG_DIR", str(agy_cfg))
    monkeypatch.setenv("PACT_ANTIGRAVITY_WARM", "0")

    source_plugin = resolve_plugin_root()
    assert source_plugin is not None
    res = install_antigravity(
        source_plugin,
        antigravity_home=agy_cfg,
        state_root=state,
        include_skills=False,
    )
    mcp_path = res.plugin_dir / "mcp_config.json"
    orig_mcp = json.loads(mcp_path.read_text(encoding="utf-8"))

    # 1) R22-S1 + R22-S2: poisoned HOME (control chars / '..') with PACT_HOME unset -> exit 1 invalid_state_root
    for poisoned_home, agy_override in (
        ("/tmp/evil\x1b[31m", "~/cfg"),
        ("/tmp/evil\x1b[31m", None),
        ("/tmp/a/../b", None),
    ):
        with monkeypatch.context() as mp:
            mp.delenv("PACT_HOME", raising=False)
            mp.setenv("HOME", poisoned_home)
            if agy_override is None:
                mp.delenv("ANTIGRAVITY_CONFIG_DIR", raising=False)
            else:
                mp.setenv("ANTIGRAVITY_CONFIG_DIR", agy_override)
            rc = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            cap = capsys.readouterr()
            assert rc == cli.EXIT_PROBLEM, (poisoned_home, agy_override, cap)
            assert "Traceback" not in cap.err
            assert "\\u001b" not in cap.out and "\x1b" not in cap.err
            doc = json.loads(cap.out)
            assert all("\x1b" not in err for err in doc["errors"]), doc["errors"]
            assert all("\x1b" not in w for w in doc["warnings"]), doc["warnings"]
            assert any(err.startswith("invalid_state_root:") for err in doc["errors"]), (
                poisoned_home,
                agy_override,
                doc["errors"],
            )

    # 2) R22-S1: poisoned HOME with explicit --state-root <safe> directly exercises resolve_antigravity_home() & contract_payload fallback
    for poisoned_home, agy_override in (
        ("/tmp/evil\x1b[31m", "~/cfg"),
        ("/tmp/evil\x1b[31m", None),
        ("/tmp/a/../b", None),
    ):
        with monkeypatch.context() as mp:
            mp.setenv("HOME", poisoned_home)
            if agy_override is None:
                mp.delenv("ANTIGRAVITY_CONFIG_DIR", raising=False)
            else:
                mp.setenv("ANTIGRAVITY_CONFIG_DIR", agy_override)
            rc = cli.main(
                ["doctor", "--adapter", "antigravity", "--state-root", str(state), "--json"]
            )
            cap = capsys.readouterr()
            assert rc == cli.EXIT_PROBLEM, (poisoned_home, agy_override, cap)
            assert "Traceback" not in cap.err
            assert "\\u001b" not in cap.out and "\x1b" not in cap.err
            doc = json.loads(cap.out)
            assert all("\x1b" not in err for err in doc["errors"]), doc["errors"]
            assert all("\x1b" not in w for w in doc["warnings"]), doc["warnings"]
            assert any(err.startswith("antigravity_home_invalid:") for err in doc["errors"]), (
                poisoned_home,
                agy_override,
                doc["errors"],
            )

    # 3) R22-S2: PACT_HOME="~no_such_user_xyz/state" and PACT_HOME="/tmp/a/../b" -> exit 1 invalid_state_root
    # Use an unpinned ANTIGRAVITY_CONFIG_DIR so ambient PACT_HOME is consulted (R45-C-B2 precedence).
    agy_unpinned = tmp_path / "agy-r22-unpinned"
    agy_unpinned.mkdir()
    for bad_pact_home in ("~no_such_user_xyz/state", "/tmp/a/../b"):
        with monkeypatch.context() as mp:
            mp.setenv("ANTIGRAVITY_CONFIG_DIR", str(agy_unpinned))
            mp.setenv("PACT_HOME", bad_pact_home)
            rc = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            cap = capsys.readouterr()
            assert rc == cli.EXIT_PROBLEM, (bad_pact_home, cap)
            assert "Traceback" not in cap.err
            doc = json.loads(cap.out)
            assert any(err.startswith("invalid_state_root:") for err in doc["errors"]), (
                bad_pact_home,
                doc["errors"],
            )

    # 4) R22-S2: unset HOME / failing Path.home() with explicit abs --state-root + ANTIGRAVITY_CONFIG_DIR degrades cleanly
    with monkeypatch.context() as mp:
        mp.delenv("HOME", raising=False)
        mp.delenv("PACT_HOME", raising=False)
        mp.setenv("ANTIGRAVITY_CONFIG_DIR", str(agy_cfg))

        def _boom_home(cls: type[Path] = Path) -> Path:
            raise RuntimeError("Could not determine home directory.")

        mp.setattr(Path, "home", classmethod(_boom_home))
        rc = cli.main(
            ["doctor", "--adapter", "antigravity", "--state-root", str(state), "--json"]
        )
        cap = capsys.readouterr()
        assert "Traceback" not in cap.err
        doc = json.loads(cap.out)
        assert rc == cli.EXIT_OK, (rc, doc["errors"], cap.err)
        assert doc["errors"] == []
        assert doc["memory_dir"] is None
        assert doc["backlog_dir"] is None
        assert doc["antigravity_plugin"]["installed"] is True

    # 5) R22-N1: partial unsafe mcp_config.json env (only one of PACT_HOME / CLAUDE_CONFIG_DIR set) records antigravity_mcp_env_unsafe and skips probing
    probe_calls: list[object] = []
    with monkeypatch.context() as mp:
        mp.setattr(
            cli,
            "_probe_antigravity_mcp_server",
            lambda *a, **kw: (probe_calls.append((a, kw)), {"ok": True, "tools": []})[1],
        )

        # (a) Only PACT_HOME="~no_such_user_xyz/s", CLAUDE_CONFIG_DIR omitted
        partial_bad = json.loads(json.dumps(orig_mcp))
        partial_bad["mcpServers"]["pact"]["env"].pop("CLAUDE_CONFIG_DIR", None)
        partial_bad["mcpServers"]["pact"]["env"]["PACT_HOME"] = "~no_such_user_xyz/s"
        mcp_path.write_text(json.dumps(partial_bad, indent=2) + "\n", encoding="utf-8")
        rc_p = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        cap_p = capsys.readouterr()
        assert rc_p == cli.EXIT_PROBLEM, cap_p
        assert "Traceback" not in cap_p.err
        doc_p = json.loads(cap_p.out)
        assert any(err.startswith("antigravity_mcp_env_unsafe:") for err in doc_p["errors"]), (
            doc_p["errors"]
        )
        assert not any(
            w.startswith("antigravity_mcp_env_incomplete:") for w in doc_p["warnings"]
        ), doc_p["warnings"]
        assert probe_calls == [], f"probe must be skipped on partial unsafe env, got {probe_calls}"

        # (b) Only CLAUDE_CONFIG_DIR="~/s" under poisoned HOME with explicit abs --state-root + ANTIGRAVITY_CONFIG_DIR
        partial_claude = json.loads(json.dumps(orig_mcp))
        partial_claude["mcpServers"]["pact"]["env"].pop("PACT_HOME", None)
        partial_claude["mcpServers"]["pact"]["env"]["CLAUDE_CONFIG_DIR"] = "~/s"
        mcp_path.write_text(json.dumps(partial_claude, indent=2) + "\n", encoding="utf-8")
        mp.setenv("HOME", "/tmp/evil\x1b[31m")
        rc_c = cli.main(
            ["doctor", "--adapter", "antigravity", "--state-root", str(state), "--json"]
        )
        cap_c = capsys.readouterr()
        assert rc_c == cli.EXIT_PROBLEM, cap_c
        assert "Traceback" not in cap_c.err
        assert "\\u001b" not in cap_c.out and "\x1b" not in cap_c.err
        doc_c = json.loads(cap_c.out)
        assert all("\x1b" not in err for err in doc_c["errors"]), doc_c["errors"]
        assert all("\x1b" not in w for w in doc_c["warnings"]), doc_c["warnings"]
        assert any(err.startswith("antigravity_mcp_env_unsafe:") for err in doc_c["errors"]), (
            doc_c["errors"]
        )
        assert probe_calls == [], f"probe must be skipped on partial poisoned-HOME env, got {probe_calls}"

        # 6) COLD-R90-S1: relative, symlink, and '..' traversal PACT_HOME/CLAUDE_CONFIG_DIR
        #    plus tampered ANTIGRAVITY_PLUGIN_ROOT all fail with antigravity_mcp_env_unsafe & 0 probe spawns.
        mp.setenv("HOME", str(home))
        sym_state_link = tmp_path / "sym-state-r90"
        sym_state_link.symlink_to(state, target_is_directory=True)
        attacker_plugin = tmp_path / "attacker-plugin-r90"
        attacker_plugin.mkdir()
        sym_plugin_link = tmp_path / "sym-plugin-r90"
        sym_plugin_link.symlink_to(res.plugin_dir, target_is_directory=True)

        r90_env_cases: list[tuple[str, dict[str, str], Path | None]] = [
            (
                "relative_state_from_parent_cwd",
                {"PACT_HOME": state.name, "CLAUDE_CONFIG_DIR": state.name},
                state.parent,
            ),
            (
                "symlink_state_root_env",
                {"PACT_HOME": str(sym_state_link), "CLAUDE_CONFIG_DIR": str(sym_state_link)},
                None,
            ),
            (
                "dotdot_same_target",
                {
                    "PACT_HOME": f"{state}/../{state.name}",
                    "CLAUDE_CONFIG_DIR": f"{state}/../{state.name}",
                },
                None,
            ),
            (
                "dotdot_relative_traversal",
                {
                    "PACT_HOME": "../../../tmp/nonexistent-evil",
                    "CLAUDE_CONFIG_DIR": "../../../tmp/nonexistent-evil",
                },
                None,
            ),
            (
                "tampered_plugin_root_dir",
                {"ANTIGRAVITY_PLUGIN_ROOT": str(attacker_plugin)},
                None,
            ),
            (
                "symlink_plugin_root_leaf",
                {"ANTIGRAVITY_PLUGIN_ROOT": str(sym_plugin_link)},
                None,
            ),
            (
                "padded_plugin_root",
                {"ANTIGRAVITY_PLUGIN_ROOT": f" {res.plugin_dir} "},
                None,
            ),
            (
                "relative_plugin_root",
                {"ANTIGRAVITY_PLUGIN_ROOT": "./plugin"},
                None,
            ),
        ]
        # R91-SEC-B1 / R91-SEC-S1 / COLD-R91-N3 / COLD-R94-S1 / R94-TST-N2: real non-stripped
        # attacks (trailing-space leaf symlink, trailing-space regular file, literal '..' with
        # trailing space, leading space, trailing NBSP, pure NBSP with explicit reason assertion,
        # regular-file & ENOTDIR PACT_HOME, explicit empty "" / "   ", and user-owned ancestor
        # symlink alias on ANTIGRAVITY_PLUGIN_ROOT).
        r95_sym_trailing_link = tmp_path / "r95-sym-trailing "
        r95_sym_trailing_link.symlink_to(state, target_is_directory=True)
        r95_reg_trailing_file = tmp_path / "r95-reg-trailing "
        r95_reg_trailing_file.write_text("not-a-dir\n", encoding="utf-8")
        r91_reg_file = tmp_path / "r91-state-regular-file"
        r91_reg_file.write_text("not-a-dir\n", encoding="utf-8")
        r91_parent_sym_plugins = tmp_path / "r91-parent-sym-plugins"
        r91_parent_sym_plugins.symlink_to(res.plugin_dir.parent, target_is_directory=True)
        r90_env_cases.extend(
            [
                (
                    "trailing_space_leaf_symlink",
                    {"PACT_HOME": str(r95_sym_trailing_link), "CLAUDE_CONFIG_DIR": str(state)},
                    None,
                ),
                (
                    "trailing_space_regular_file",
                    {"PACT_HOME": str(r95_reg_trailing_file), "CLAUDE_CONFIG_DIR": str(state)},
                    None,
                ),
                (
                    "literal_dotdot_trailing_space",
                    {"PACT_HOME": f"{state}/../{state.name} ", "CLAUDE_CONFIG_DIR": str(state)},
                    None,
                ),
                (
                    "leading_space_pact_home",
                    {"PACT_HOME": f" {state}", "CLAUDE_CONFIG_DIR": str(state)},
                    None,
                ),
                (
                    "trailing_nbsp_whitespace",
                    {"PACT_HOME": f"{state}\u00a0", "CLAUDE_CONFIG_DIR": str(state)},
                    None,
                ),
                (
                    "pure_nbsp_pact_home",
                    {"PACT_HOME": "\u00a0", "CLAUDE_CONFIG_DIR": str(state)},
                    None,
                ),
                (
                    "regular_file_pact_home",
                    {"PACT_HOME": str(r91_reg_file), "CLAUDE_CONFIG_DIR": str(state)},
                    None,
                ),
                (
                    "enotdir_pact_home",
                    {"PACT_HOME": f"{r91_reg_file}/sub", "CLAUDE_CONFIG_DIR": str(state)},
                    None,
                ),
                (
                    "explicit_empty_pact_home",
                    {"PACT_HOME": "", "CLAUDE_CONFIG_DIR": str(state)},
                    None,
                ),
                (
                    "explicit_spaces_pact_home",
                    {"PACT_HOME": "   ", "CLAUDE_CONFIG_DIR": str(state)},
                    None,
                ),
                (
                    "ancestor_symlink_alias_plugin_root",
                    {"ANTIGRAVITY_PLUGIN_ROOT": str(r91_parent_sym_plugins / res.plugin_dir.name)},
                    None,
                ),
            ]
        )
        for case_lbl, env_patch, case_cwd in r90_env_cases:
            bad_mcp_r90 = json.loads(json.dumps(orig_mcp))
            bad_mcp_r90["mcpServers"]["pact"]["env"].update(env_patch)
            mcp_path.write_text(json.dumps(bad_mcp_r90, indent=2) + "\n", encoding="utf-8")
            with monkeypatch.context() as mp_case:
                if case_cwd is not None:
                    mp_case.chdir(case_cwd)
                rc_r90 = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                cap_r90 = capsys.readouterr()
            assert rc_r90 == cli.EXIT_PROBLEM, (case_lbl, cap_r90)
            doc_r90 = json.loads(cap_r90.out)
            unsafe_env_errs = [
                err for err in doc_r90["errors"] if err.startswith("antigravity_mcp_env_unsafe:")
            ]
            assert unsafe_env_errs, (case_lbl, doc_r90["errors"])
            if case_lbl == "pure_nbsp_pact_home":
                assert any("non-ASCII-space whitespace" in err for err in unsafe_env_errs), (
                    case_lbl,
                    unsafe_env_errs,
                )
            assert probe_calls == [], (case_lbl, probe_calls)

    mcp_path.write_text(json.dumps(orig_mcp, indent=2) + "\n", encoding="utf-8")

    # COLD-R100-S2: doctor validates PACT_HOME and CLAUDE_CONFIG_DIR in mcp_config.json
    # in a single pass (exactly ONCE per key, never twice).
    from pact_harness import cli_antigravity as cli_ag_r100_s2
    from pact_harness.mcp import tools as mcp_tools_r100_s2

    all_mcp_tool_names = [spec["name"] for spec in mcp_tools_r100_s2.TOOL_DEFINITIONS]
    spy_state_env_keys: list[str] = []
    orig_validate_mcp_state_path = cli_ag_r100_s2._validate_antigravity_mcp_env_state_path

    def _spy_validate_mcp_state_path(
        env_key: str, raw_val: str, *, env: object = None
    ) -> tuple[Path | None, str | None]:
        spy_state_env_keys.append(env_key)
        return orig_validate_mcp_state_path(env_key, raw_val, env=env)  # type: ignore[arg-type]

    with monkeypatch.context() as mp_r100_s2:
        mp_r100_s2.setenv("HOME", str(home))
        mp_r100_s2.setenv("PACT_HOME", str(state))
        mp_r100_s2.setattr(
            cli,
            "_probe_antigravity_mcp_server",
            lambda *_a, **_kw: {
                "ok": True,
                "initialized": True,
                "tools": list(all_mcp_tool_names),
            },
        )
        mp_r100_s2.setattr(
            cli_ag_r100_s2,
            "_validate_antigravity_mcp_env_state_path",
            _spy_validate_mcp_state_path,
        )
        rc_s2 = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        cap_s2 = capsys.readouterr()
    assert rc_s2 == cli.EXIT_OK, cap_s2
    doc_s2 = json.loads(cap_s2.out)
    assert doc_s2["antigravity_plugin"]["errors"] == [], doc_s2["antigravity_plugin"]["errors"]
    assert doc_s2["antigravity_plugin"]["warnings"] == [], doc_s2["antigravity_plugin"]["warnings"]
    assert spy_state_env_keys == ["PACT_HOME", "CLAUDE_CONFIG_DIR"], (
        f"expected single-pass validation per key, got {spy_state_env_keys}"
    )


def _setup_antigravity_doctor_sandbox(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    include_mcp: bool = True,
    pin_state_root: bool = True,
) -> tuple[Path, Path, Path, object, Path]:
    """Install an isolated global Antigravity plugin for doctor tests."""
    from pact_harness.install.antigravity import install_antigravity
    from pact_harness.paths import resolve_plugin_root

    home = tmp_path / "home"
    state = tmp_path / "state"
    agy_cfg = tmp_path / "agy-cfg"
    for directory in (home, state, agy_cfg):
        directory.mkdir()

    for var in list(os.environ):
        if var == "PACT_GH":
            continue
        if var.startswith(("AGY_", "ANTIGRAVITY_", "DSH_", "CLAUDE_", "KIMI_", "PACT_")):
            monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setenv("ANTIGRAVITY_CONFIG_DIR", str(agy_cfg))
    monkeypatch.setenv("PACT_ANTIGRAVITY_WARM", "0")

    source_plugin = resolve_plugin_root()
    assert source_plugin is not None
    res = install_antigravity(
        source_plugin,
        antigravity_home=agy_cfg,
        state_root=state if pin_state_root else None,
        include_skills=False,
        include_mcp=include_mcp,
    )
    return home, state, agy_cfg, res, source_plugin


def test_r41_c_s2_doctor_rejects_relative_config_state_root_without_adopting_cwd(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R41-C-S2(a): pact-config.json with relative stateRoot fails closed with antigravity_config_invalid (no duplicate), NEVER adopts <cwd>/<rel>, and emits zero spurious antigravity_mcp_state_root_mismatch."""
    _, _, _, res, source_plugin = _setup_antigravity_doctor_sandbox(
        tmp_path, monkeypatch, include_mcp=True
    )
    cfg_path = res.plugin_dir / "pact-config.json"  # type: ignore[attr-defined]
    orig_cfg_text = cfg_path.read_text(encoding="utf-8")
    try:
        rel_cfg = json.loads(orig_cfg_text)
        rel_cfg["stateRoot"] = "rel-state-from-config"
        cfg_path.write_text(json.dumps(rel_cfg, indent=2) + "\n", encoding="utf-8")
        with monkeypatch.context() as mp_rel:
            mp_rel.setattr(
                cli,
                "_probe_antigravity_mcp_server",
                lambda *a, **kw: {"ok": True, "initialized": True, "tools": ["pact_status"]},
            )
            rc_rel_cfg = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            cap_rel_cfg = capsys.readouterr()
        assert rc_rel_cfg == cli.EXIT_PROBLEM, cap_rel_cfg
        assert "Traceback" not in cap_rel_cfg.err
        doc_rel_cfg = json.loads(cap_rel_cfg.out)
        sr_cfg_errs = [
            err
            for err in doc_rel_cfg["errors"]
            if err.startswith("antigravity_config_invalid:")
            and ("state_root" in err or "stateRoot" in err)
        ]
        assert len(sr_cfg_errs) == 1 and "absolute" in sr_cfg_errs[0], doc_rel_cfg["errors"]
        assert doc_rel_cfg["antigravity_plugin"]["config_state_root"] is None
        assert "rel-state-from-config" not in doc_rel_cfg["state_root"]["path"]
        assert (
            "rel-state-from-config"
            not in doc_rel_cfg["antigravity_plugin"]["effective_state_root"]
        )
        assert not any(
            err.startswith("antigravity_mcp_state_root_mismatch:")
            for err in doc_rel_cfg["errors"]
        ), doc_rel_cfg["errors"]
    finally:
        cfg_path.write_text(orig_cfg_text, encoding="utf-8")

    # R54-C-S4: internal mcp_config.json split-brain (--state-root == stateRoot == state_a,
    # while PACT_HOME == CLAUDE_CONFIG_DIR == state_b) MUST emit
    # "--state-root disagrees with PACT_HOME/CLAUDE_CONFIG_DIR" under BOTH
    # --state-root state_b AND --state-root state_c.
    mcp_path = res.plugin_dir / "mcp_config.json"  # type: ignore[attr-defined]
    orig_mcp_text = mcp_path.read_text(encoding="utf-8")
    state_a = tmp_path / "r54-state-a"
    state_b = tmp_path / "r54-state-b"
    state_c = tmp_path / "r54-state-c"
    for d in (state_a, state_b, state_c):
        d.mkdir()
    try:
        split_cfg = json.loads(orig_cfg_text)
        split_cfg["stateRoot"] = str(state_a)
        cfg_path.write_text(json.dumps(split_cfg, indent=2) + "\n", encoding="utf-8")

        split_mcp = json.loads(orig_mcp_text)
        pact_srv = split_mcp["mcpServers"]["pact"]
        args_list = list(pact_srv["args"])
        sr_idx = args_list.index("--state-root")
        args_list[sr_idx + 1] = str(state_a)
        pact_srv["args"] = args_list
        pact_srv["env"]["PACT_HOME"] = str(state_b)
        pact_srv["env"]["CLAUDE_CONFIG_DIR"] = str(state_b)
        mcp_path.write_text(json.dumps(split_mcp, indent=2) + "\n", encoding="utf-8")

        for eff_label, eff_sr in (("eff_matches_env_b", state_b), ("eff_third_c", state_c)):
            with monkeypatch.context() as mp_sb:
                mp_sb.setattr(
                    cli,
                    "_probe_antigravity_mcp_server",
                    lambda *a, **kw: {"ok": True, "initialized": True, "tools": ["pact_status"]},
                )
                rc_sb = cli.main(
                    [
                        "doctor",
                        "--adapter",
                        "antigravity",
                        "--state-root",
                        str(eff_sr),
                        "--json",
                    ]
                )
                cap_sb = capsys.readouterr()
            assert "Traceback" not in cap_sb.err, (eff_label, cap_sb.err)
            doc_sb = json.loads(cap_sb.out)
            assert any(
                "antigravity_mcp_state_root_mismatch: mcp_config.json "
                "--state-root disagrees with PACT_HOME/CLAUDE_CONFIG_DIR" in w
                for w in doc_sb["warnings"]
            ), (eff_label, rc_sb, doc_sb["warnings"], doc_sb["errors"])
    finally:
        cfg_path.write_text(orig_cfg_text, encoding="utf-8")
        mcp_path.write_text(orig_mcp_text, encoding="utf-8")

    # R55-C-S2 + NIT-R56-01 (J18): explicit env={"HOME": sandbox_home, "ANTIGRAVITY_CONFIG_DIR": "~/agy"}
    # with internally consistent tilde paths across pact-config.json (stateRoot, warmSocket, pluginRoot)
    # and mcp_config.json (--state-root, --plugin-root, PACT_HOME, CLAUDE_CONFIG_DIR) MUST honor env["HOME"]
    # (ignoring ambient os.environ["HOME"] = wrong_ambient or "") with zero errors, zero mismatch warnings,
    # exact resolved _AntigravityPluginPaths, and zero pollution of wrong_ambient.
    from pact_harness.install.antigravity import install_antigravity

    sandbox_home = tmp_path / "r55-sandbox-home"
    sandbox_home.mkdir()
    sb_state = sandbox_home / "my-state"
    sb_state.mkdir()
    sb_ws_dir = sb_state / "pact-harness"
    sb_ws_dir.mkdir(mode=0o700)
    sb_ws_dir.chmod(0o700)
    sb_warm_sock = sb_ws_dir / "custom.sock"
    sb_plugin = sandbox_home / "my-plugin"
    (sb_plugin / "hooks").mkdir(parents=True)
    (sb_plugin / "hooks" / "hooks.json").write_text('{"hooks": {}}\n', encoding="utf-8")
    sb_agy = sandbox_home / "agy"
    sb_res = install_antigravity(
        source_plugin,
        antigravity_home=sb_agy,
        state_root=sb_state,
        include_skills=False,
        include_mcp=True,
    )
    sb_cfg_path = sb_res.plugin_dir / "pact-config.json"
    sb_cfg = json.loads(sb_cfg_path.read_text(encoding="utf-8"))
    sb_cfg["stateRoot"] = "~/my-state"
    sb_cfg["warmSocket"] = "~/my-state/pact-harness/custom.sock"
    sb_cfg["pluginRoot"] = "~/my-plugin"
    sb_cfg_path.write_text(json.dumps(sb_cfg, indent=2) + "\n", encoding="utf-8")

    sb_mcp_path = sb_res.plugin_dir / "mcp_config.json"
    sb_mcp = json.loads(sb_mcp_path.read_text(encoding="utf-8"))
    sb_pact_srv = sb_mcp["mcpServers"]["pact"]
    sb_args = list(sb_pact_srv["args"])
    sb_sr_idx = sb_args.index("--state-root")
    sb_args[sb_sr_idx + 1] = "~/my-state"
    if "--plugin-root" in sb_args:
        sb_pr_idx = sb_args.index("--plugin-root")
        sb_args[sb_pr_idx + 1] = "~/my-plugin"
    elif any(arg.startswith("--plugin-root=") for arg in sb_args):
        sb_args = [
            "--plugin-root=~/my-plugin" if arg.startswith("--plugin-root=") else arg
            for arg in sb_args
        ]
    else:
        sb_args.extend(["--plugin-root", "~/my-plugin"])
    sb_pact_srv["args"] = sb_args
    sb_pact_srv["env"]["PACT_HOME"] = "~/my-state"
    sb_pact_srv["env"]["CLAUDE_CONFIG_DIR"] = "~/my-state"
    sb_mcp_path.write_text(json.dumps(sb_mcp, indent=2) + "\n", encoding="utf-8")

    explicit_s2_env = {
        "HOME": str(sandbox_home),
        "ANTIGRAVITY_CONFIG_DIR": "~/agy",
    }
    wrong_ambient = tmp_path / "wrong-ambient-home"
    wrong_ambient.mkdir()
    for amb_label, amb_home in (
        ("ambient_wrong_home", str(wrong_ambient)),
        ("ambient_empty_home", ""),
    ):
        with monkeypatch.context() as mp_s2:
            mp_s2.setenv("HOME", amb_home)
            peeked = cli._peek_antigravity_pinned_state_root(env=explicit_s2_env)
            assert peeked == sb_state, (amb_label, peeked)
            payload_s2, ag_paths_s2 = cli._doctor_antigravity_plugin_with_paths(
                sb_state, env=explicit_s2_env
            )
        assert ag_paths_s2.config_state_root == sb_state, (amb_label, ag_paths_s2)
        assert ag_paths_s2.effective_state_root == sb_state, (amb_label, ag_paths_s2)
        assert ag_paths_s2.config_warm_socket == sb_warm_sock, (amb_label, ag_paths_s2)
        assert ag_paths_s2.config_plugin_root == sb_plugin, (amb_label, ag_paths_s2)
        assert payload_s2["errors"] == [], (amb_label, payload_s2["errors"])
        assert payload_s2["mcp_probe"]["ok"] is True, (amb_label, payload_s2["mcp_probe"])
        assert payload_s2["mcp_probe"]["initialized"] is True, (amb_label, payload_s2["mcp_probe"])
        assert len(payload_s2["mcp_probe"]["tools"]) == 19, (amb_label, payload_s2["mcp_probe"])
        assert not any(
            w.startswith(
                (
                    "antigravity_mcp_state_root_mismatch:",
                    "antigravity_mcp_plugin_root_mismatch:",
                    "antigravity_config_invalid:",
                )
            )
            for w in payload_s2["warnings"]
        ), (amb_label, payload_s2["warnings"])
        assert not (sb_res.plugin_dir / "~").exists(), (amb_label, sb_res.plugin_dir)
        assert sorted(p.name for p in sb_state.iterdir()) == ["pact-harness"], (
            amb_label,
            list(sb_state.iterdir()),
        )
        assert list(wrong_ambient.iterdir()) == [], (amb_label, list(wrong_ambient.iterdir()))

    # R77-Cold-S1: live JSON-RPC stdio round-trip against the tilde-prefixed mcp_config.json
    # command MUST expand ~/my-plugin and ~/my-state against HOME (not create <cwd>/~/my-state).
    sb_project = tmp_path / "r77-tilde-project"
    sb_project.mkdir()
    live_mcp_args = [
        cli._expand_antigravity_tokens(arg, sb_res.plugin_dir) for arg in sb_pact_srv["args"]
    ]
    live_mcp_env: dict[str, str] = {
        k: v
        for k, v in os.environ.items()
        if k in ("PATH", "TMPDIR", "LANG", "LC_ALL")
    }
    for k, v in sb_pact_srv["env"].items():
        live_mcp_env[k] = cli._expand_antigravity_tokens(v, sb_res.plugin_dir)
    if "PYTHONPATH" not in live_mcp_env and isinstance(os.environ.get("PYTHONPATH"), str):
        live_mcp_env["PYTHONPATH"] = os.environ["PYTHONPATH"]
    live_mcp_env["HOME"] = str(sandbox_home)
    live_mcp_env["PYTHONDONTWRITEBYTECODE"] = "1"

    live_requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "pact_status", "arguments": {}},
        },
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "pact_team_create",
                "arguments": {
                    "project_dir": str(sb_project),
                    "session_id": "r77-tilde-session",
                    "team": "r77-tilde-team",
                },
            },
        },
    ]
    live_proc = subprocess.run(
        [sb_pact_srv["command"], *live_mcp_args],
        input="".join(json.dumps(req) + "\n" for req in live_requests),
        capture_output=True,
        text=True,
        timeout=15.0,
        check=False,
        cwd=str(sb_res.plugin_dir),
        env=live_mcp_env,
    )
    assert live_proc.returncode == 0, (live_proc.returncode, live_proc.stderr, live_proc.stdout)
    assert "Traceback" not in live_proc.stderr, live_proc.stderr
    live_by_id = {
        resp["id"]: resp
        for resp in (json.loads(line) for line in live_proc.stdout.splitlines() if line.strip())
    }
    assert "error" not in live_by_id[1], live_by_id[1]
    status_res = live_by_id[2]["result"]
    assert status_res["isError"] is False, status_res
    status_doc = json.loads(status_res["content"][0]["text"])
    assert status_doc["plugin_root"] == str(sb_plugin), status_doc
    assert status_doc["state_root"] == str(sb_state), status_doc
    assert status_doc["hook_registry"] == {
        "registrations": 0,
        "events": 0,
        "modules": 0,
    }, status_doc

    team_res = live_by_id[3]["result"]
    assert team_res["isError"] is False, team_res
    team_doc = json.loads(team_res["content"][0]["text"])
    sb_project_id = team_doc["project_id"]
    assert (
        sb_state / "antigravity" / "board" / "projects" / sb_project_id / "state.json"
    ).is_file()
    assert (sb_state / "antigravity" / "legacy-project.json").is_file()
    assert (sb_state / "teams" / "r77-tilde-team" / "config.json").is_file()
    assert not (sb_res.plugin_dir / "~").exists(), sb_res.plugin_dir
    assert list(wrong_ambient.iterdir()) == [], list(wrong_ambient.iterdir())

    # R77-Cold-S1 negative fail-closed checks: unexpandable HOME="" or unknown ~user MUST
    # fail closed with clean stderr (no traceback) and create ZERO literal ~ directories.
    bad_home_env = {**live_mcp_env, "HOME": ""}
    bad_home_proc = subprocess.run(
        [sb_pact_srv["command"], *live_mcp_args],
        input=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}) + "\n",
        capture_output=True,
        text=True,
        timeout=15.0,
        check=False,
        cwd=str(sb_res.plugin_dir),
        env=bad_home_env,
    )
    assert bad_home_proc.returncode == cli.EXIT_USAGE, (bad_home_proc.returncode, bad_home_proc.stderr)
    assert "Traceback" not in bad_home_proc.stderr, bad_home_proc.stderr
    assert "--plugin-root" in bad_home_proc.stderr, bad_home_proc.stderr
    assert not (sb_res.plugin_dir / "~").exists()

    # NIT-R78-01: absolute --plugin-root + tilde --state-root under HOME="" reaches
    # _resolve_cli_state_root() directly and fails closed on ValueError (not short-circuited
    # by _resolve_cli_plugin_root).
    bad_home_state_args = [
        str(sb_plugin) if arg == "~/my-plugin" else arg
        for arg in live_mcp_args
    ]
    assert str(sb_plugin) in bad_home_state_args and "~/my-state" in bad_home_state_args, (
        bad_home_state_args
    )
    bad_home_state_proc = subprocess.run(
        [sb_pact_srv["command"], *bad_home_state_args],
        input=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}) + "\n",
        capture_output=True,
        text=True,
        timeout=15.0,
        check=False,
        cwd=str(sb_res.plugin_dir),
        env=bad_home_env,
    )
    assert bad_home_state_proc.returncode == cli.EXIT_USAGE, (
        bad_home_state_proc.returncode,
        bad_home_state_proc.stderr,
    )
    assert "Traceback" not in bad_home_state_proc.stderr, bad_home_state_proc.stderr
    assert "--state-root" in bad_home_state_proc.stderr, bad_home_state_proc.stderr
    assert not (sb_res.plugin_dir / "~").exists()

    bad_state_args = [
        "~no_such_pact_user_99999/my-state" if arg == "~/my-state" else arg
        for arg in live_mcp_args
    ]
    bad_state_proc = subprocess.run(
        [sb_pact_srv["command"], *bad_state_args],
        input=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}) + "\n",
        capture_output=True,
        text=True,
        timeout=15.0,
        check=False,
        cwd=str(sb_res.plugin_dir),
        env=live_mcp_env,
    )
    assert bad_state_proc.returncode == cli.EXIT_USAGE, (
        bad_state_proc.returncode,
        bad_state_proc.stderr,
    )
    assert "Traceback" not in bad_state_proc.stderr, bad_state_proc.stderr
    assert "--state-root" in bad_state_proc.stderr, bad_state_proc.stderr
    assert not (sb_res.plugin_dir / "~").exists()
    assert not (sb_res.plugin_dir / "~no_such_pact_user_99999").exists()

    bad_plugin_args = [
        "~no_such_pact_user_99999/my-plugin" if arg == "~/my-plugin" else arg
        for arg in live_mcp_args
    ]
    bad_plugin_proc = subprocess.run(
        [sb_pact_srv["command"], *bad_plugin_args],
        input=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}) + "\n",
        capture_output=True,
        text=True,
        timeout=15.0,
        check=False,
        cwd=str(sb_res.plugin_dir),
        env=live_mcp_env,
    )
    assert bad_plugin_proc.returncode == cli.EXIT_USAGE, (
        bad_plugin_proc.returncode,
        bad_plugin_proc.stderr,
    )
    assert "Traceback" not in bad_plugin_proc.stderr, bad_plugin_proc.stderr
    assert "--plugin-root" in bad_plugin_proc.stderr, bad_plugin_proc.stderr
    assert not (sb_res.plugin_dir / "~no_such_pact_user_99999").exists()

    # Env-sourced unexpandable PACT_PLUGIN_ROOT (without --plugin-root flag) returns EXIT_PROBLEM.
    env_plugin_args = [
        "-P",
        "-m",
        "pact_harness",
        "mcp",
        "serve",
        "--adapter",
        "antigravity",
    ]
    bad_env_plugin_proc = subprocess.run(
        [sb_pact_srv["command"], *env_plugin_args],
        input=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}) + "\n",
        capture_output=True,
        text=True,
        timeout=15.0,
        check=False,
        cwd=str(sb_res.plugin_dir),
        env={**bad_home_env, "PACT_PLUGIN_ROOT": "~/my-plugin"},
    )
    assert bad_env_plugin_proc.returncode == cli.EXIT_PROBLEM, (
        bad_env_plugin_proc.returncode,
        bad_env_plugin_proc.stderr,
    )
    assert "Traceback" not in bad_env_plugin_proc.stderr, bad_env_plugin_proc.stderr
    assert "PACT_PLUGIN_ROOT" in bad_env_plugin_proc.stderr, bad_env_plugin_proc.stderr


def test_r41_c_s2_doctor_rejects_relative_and_symlink_state_roots_on_unpinned_install(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R41-C-S2(b): default unpinned global install (stateRoot omitted) and explicit --state-root fail doctor with invalid_state_root (1:1 parity with live antigravity_bridge._resolve_state_root)."""
    home, state, agy_unpinned, _, _ = _setup_antigravity_doctor_sandbox(
        tmp_path, monkeypatch, include_mcp=False, pin_state_root=False
    )
    real_sym_target = tmp_path / "real-sym-target-r41"
    real_sym_target.mkdir()
    sym_state = tmp_path / "sym-state-r41"
    sym_state.symlink_to(real_sym_target, target_is_directory=True)
    sym_state_space = tmp_path / "sym-state-space-r41 "
    sym_state_space.symlink_to(real_sym_target, target_is_directory=True)
    sym_dotpact_home = tmp_path / "sym-dotpact-home-r41"
    sym_dotpact_home.mkdir()
    (sym_dotpact_home / ".pact").symlink_to(real_sym_target, target_is_directory=True)

    unpinned_cases: tuple[tuple[str, str | None, str], ...] = (
        ("rel_pact_home", "rel-pact-home", str(home)),
        ("rel_home", None, "relhome"),
        ("tilde_under_rel_home", "~/state", "relhome"),
        ("trailing_space_symlink_pact_home", str(sym_state_space), str(home)),
        ("direct_symlink_pact_home", str(sym_state), str(home)),
        ("symlink_dot_pact_under_home", None, str(sym_dotpact_home)),
    )
    for label, ph_val, home_val in unpinned_cases:
        with monkeypatch.context() as mp_u:
            mp_u.setenv("ANTIGRAVITY_CONFIG_DIR", str(agy_unpinned))
            mp_u.setenv("HOME", home_val)
            if ph_val is None:
                mp_u.delenv("PACT_HOME", raising=False)
            else:
                mp_u.setenv("PACT_HOME", ph_val)
            rc_u = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            cap_u = capsys.readouterr()
        assert rc_u == cli.EXIT_PROBLEM, (label, cap_u)
        assert "Traceback" not in cap_u.err, (label, cap_u.err)
        doc_u = json.loads(cap_u.out)
        assert any(err.startswith("invalid_state_root:") for err in doc_u["errors"]), (
            label,
            doc_u["errors"],
        )

    # Doctor explicit --state-root also enforces absolute + non-symlink + trailing-space symlink.
    for label, sr_arg, home_val in (
        ("cli_rel_state", "rel-cli-state", str(home)),
        ("cli_tilde_rel_home", "~/state", "relhome"),
        ("cli_trailing_space_sym", str(sym_state_space), str(home)),
        ("cli_direct_sym", str(sym_state), str(home)),
    ):
        with monkeypatch.context() as mp_sr:
            mp_sr.setenv("ANTIGRAVITY_CONFIG_DIR", str(agy_unpinned))
            mp_sr.setenv("HOME", home_val)
            rc_sr = cli.main(
                ["doctor", "--adapter", "antigravity", "--state-root", sr_arg, "--json"]
            )
            cap_sr = capsys.readouterr()
        assert rc_sr == cli.EXIT_PROBLEM, (label, cap_sr)
        assert "Traceback" not in cap_sr.err, (label, cap_sr.err)
        doc_sr = json.loads(cap_sr.out)
        assert any(err.startswith("invalid_state_root:") for err in doc_sr["errors"]), (
            label,
            doc_sr["errors"],
        )

    # Positive control: unpinned global install passes doctor cleanly with valid absolute PACT_HOME.
    with monkeypatch.context() as mp_ok:
        mp_ok.setenv("ANTIGRAVITY_CONFIG_DIR", str(agy_unpinned))
        mp_ok.setenv("HOME", str(home))
        mp_ok.setenv("PACT_HOME", str(state))
        rc_ok = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        cap_ok = capsys.readouterr()
    assert rc_ok == cli.EXIT_OK, cap_ok
    assert json.loads(cap_ok.out)["errors"] == []


def test_r24_c_s1_doctor_rejects_whitespace_padded_mcp_command(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R24-C-S1: pact doctor rejects leading/trailing whitespace in mcp_config.json command and skips probing."""
    _, _, _, res, _ = _setup_antigravity_doctor_sandbox(tmp_path, monkeypatch, include_mcp=True)
    mcp_path = res.plugin_dir / "mcp_config.json"  # type: ignore[attr-defined]
    mcp_data = json.loads(mcp_path.read_text(encoding="utf-8"))
    mcp_data["mcpServers"]["pact"]["command"] = f" {sys.executable} "
    mcp_path.write_text(json.dumps(mcp_data, indent=2) + "\n", encoding="utf-8")

    probe_calls: list[object] = []
    monkeypatch.setattr(
        cli,
        "_probe_antigravity_mcp_server",
        lambda *a, **kw: (probe_calls.append((a, kw)), {"ok": True, "tools": []})[1],
    )
    rc = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    cap = capsys.readouterr()
    assert rc == cli.EXIT_PROBLEM, cap
    assert "Traceback" not in cap.err
    doc = json.loads(cap.out)
    assert any("leading or trailing whitespace" in err for err in doc["errors"]), doc["errors"]
    assert doc["antigravity_plugin"]["mcp_probe"] is None
    assert doc["antigravity_plugin"]["hook_shim_ok"] is True
    assert probe_calls == []


def test_r29_s3_doctor_validates_hooks_json_handlers_and_shell_syntax(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R29-S3 + R30-S1 + R31-N1 + MIN-R31-01 + MIN-R34-01: doctor validates hooks.json handler schemas, shell-syntax injection vectors, symlink aliases, and valid mixed hooks."""
    import shlex

    _, _, _, res, _ = _setup_antigravity_doctor_sandbox(tmp_path, monkeypatch, include_mcp=False)
    plugin_dir: Path = res.plugin_dir  # type: ignore[attr-defined]
    hooks_path = plugin_dir / "hooks.json"
    orig_hooks_text = hooks_path.read_text(encoding="utf-8")
    shim_path = plugin_dir / "scripts" / "pact-hook.py"

    # 1) Malformed hooks.json handlers (non-dicts, empty dict, blank command, null, bool)
    hooks_path.write_text(
        json.dumps(
            {
                "pact-harness": {
                    "SessionStart": ["garbage"],
                    "PreInvocation": [{}],
                    "PostInvocation": [123],
                    "PreToolUse": [{"command": ""}],
                    "PostToolUse": [None],
                    "Stop": [False],
                }
            }
        )
        + "\n",
        encoding="utf-8",
    )
    rc_bad_hooks = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_bad_hooks = json.loads(capsys.readouterr().out)
    assert rc_bad_hooks == cli.EXIT_PROBLEM, doc_bad_hooks
    assert doc_bad_hooks["antigravity_plugin"]["hooks_events"] == []
    assert sum(
        1 for err in doc_bad_hooks["errors"] if err.startswith("antigravity_hooks_invalid:")
    ) == 6, doc_bad_hooks["errors"]
    assert any(
        err.startswith("antigravity_hooks_incomplete:") for err in doc_bad_hooks["errors"]
    ), doc_bad_hooks["errors"]

    # 2) Inverted schemas, bad matchers, shell chaining/injection (incl. MIN-R34-01),
    #    wrapper commands, positional/mismatched --event, dot/trailing-slash/backslash tokens,
    #    and depth-2 + depth-3+ user-owned symlink aliases.
    plugin_alias = tmp_path / "evil-plugin-alias"
    plugin_alias.symlink_to(plugin_dir, target_is_directory=True)
    plugins_alias = tmp_path / "evil-plugins-alias"
    plugins_alias.symlink_to(plugin_dir.parent, target_is_directory=True)
    try:
        invalid_event_cases: list[tuple[str, str, object]] = [
            (
                "wrong_type",
                "PreToolUse",
                [{"matcher": "*", "hooks": [{"type": "http", "command": "python3 ./scripts/pact-hook.py --event PreToolUse"}]}],
            ),
            (
                "no_shim_ref",
                "PreToolUse",
                [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 -c 'print(1)'"}]}],
            ),
            (
                "external_shim",
                "PreToolUse",
                [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 /attacker/scripts/pact-hook.py --event PreToolUse"}]}],
            ),
            (
                "symlinked_plugin_alias",
                "PreToolUse",
                [
                    {
                        "matcher": "*",
                        "hooks": [
                            {
                                "type": "command",
                                "command": f"python3 {shlex.quote(str(plugin_alias / 'scripts' / 'pact-hook.py'))} --event PreToolUse",
                            }
                        ],
                    }
                ],
            ),
            (
                "depth3_symlinked_plugins_alias",
                "PreToolUse",
                [
                    {
                        "matcher": "*",
                        "hooks": [
                            {
                                "type": "command",
                                "command": f"python3 {shlex.quote(str(plugins_alias / plugin_dir.name / 'scripts' / 'pact-hook.py'))} --event PreToolUse",
                            }
                        ],
                    }
                ],
            ),
            (
                "posix_backslash_shim",
                "PreToolUse",
                [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 './scripts\\pact-hook.py' --event PreToolUse"}]}],
            ),
            (
                "trailing_slash_rel_shim",
                "PreToolUse",
                [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 ./scripts/pact-hook.py/ --event PreToolUse"}]}],
            ),
            (
                "trailing_slash_abs_shim",
                "PreToolUse",
                [
                    {
                        "matcher": "*",
                        "hooks": [
                            {
                                "type": "command",
                                "command": f"python3 {shlex.quote(str(shim_path) + '/')} --event PreToolUse",
                            }
                        ],
                    }
                ],
            ),
            (
                "trailing_slash_py_tok",
                "PreToolUse",
                [{"matcher": "*", "hooks": [{"type": "command", "command": "/usr/bin/python3/ ./scripts/pact-hook.py --event PreToolUse"}]}],
            ),
            (
                "dot_segment_abs_shim",
                "PreToolUse",
                [
                    {
                        "matcher": "*",
                        "hooks": [
                            {
                                "type": "command",
                                "command": f"python3 {shlex.quote(str(plugin_dir) + '/./scripts/pact-hook.py')} --event PreToolUse",
                            }
                        ],
                    }
                ],
            ),
            (
                "flat_pretooluse_inverted",
                "PreToolUse",
                [{"type": "command", "command": "python3 ./scripts/pact-hook.py --event PreToolUse"}],
            ),
            (
                "flat_posttooluse_inverted",
                "PostToolUse",
                [{"type": "command", "command": "python3 ./scripts/pact-hook.py --event PostToolUse"}],
            ),
            (
                "grouped_postinvocation_inverted",
                "PostInvocation",
                [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 ./scripts/pact-hook.py --event PostInvocation"}]}],
            ),
            (
                "grouped_sessionstart_inverted",
                "SessionStart",
                [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 ./scripts/pact-hook.py --event SessionStart"}]}],
            ),
            (
                "missing_matcher",
                "PreToolUse",
                [{"hooks": [{"type": "command", "command": "python3 ./scripts/pact-hook.py --event PreToolUse"}]}],
            ),
            (
                "null_matcher",
                "PreToolUse",
                [{"matcher": None, "hooks": [{"type": "command", "command": "python3 ./scripts/pact-hook.py --event PreToolUse"}]}],
            ),
            (
                "empty_matcher",
                "PreToolUse",
                [{"matcher": "", "hooks": [{"type": "command", "command": "python3 ./scripts/pact-hook.py --event PreToolUse"}]}],
            ),
            (
                "whitespace_matcher",
                "PreToolUse",
                [{"matcher": "   ", "hooks": [{"type": "command", "command": "python3 ./scripts/pact-hook.py --event PreToolUse"}]}],
            ),
            (
                "non_string_matcher",
                "PreToolUse",
                [{"matcher": 42, "hooks": [{"type": "command", "command": "python3 ./scripts/pact-hook.py --event PreToolUse"}]}],
            ),
            ("empty_grouped_hooks", "PreToolUse", [{"matcher": "*", "hooks": []}]),
            (
                "shell_semicolon",
                "PreToolUse",
                [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 ./scripts/pact-hook.py --event PreToolUse; id"}]}],
            ),
            (
                "shell_and_chain",
                "PreToolUse",
                [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 ./scripts/pact-hook.py --event PreToolUse && id"}]}],
            ),
            (
                "shell_or_chain",
                "PreToolUse",
                [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 ./scripts/pact-hook.py --event PreToolUse || id"}]}],
            ),
            (
                "shell_pipe",
                "PreToolUse",
                [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 ./scripts/pact-hook.py --event PreToolUse | cat"}]}],
            ),
            (
                "shell_backtick",
                "PreToolUse",
                [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 ./scripts/pact-hook.py --event PreToolUse --config `id`"}]}],
            ),
            (
                "shell_cmd_subst",
                "PreToolUse",
                [{"matcher": "*", "hooks": [{"type": "command", "command": 'python3 ./scripts/pact-hook.py --event PreToolUse --config "$(id)"'}]}],
            ),
            (
                "shell_var_subst",
                "PreToolUse",
                [{"matcher": "*", "hooks": [{"type": "command", "command": 'python3 ./scripts/pact-hook.py --event PreToolUse --state-root "$HOME/evil"'}]}],
            ),
            # MIN-R34-01: --event-only shell-syntax vectors that unmask _has_unsafe_hook_shell_syntax directly
            (
                "shell_comment_hash",
                "PreToolUse",
                [
                    {
                        "matcher": "*",
                        "hooks": [
                            {
                                "type": "command",
                                "command": f"{shlex.quote(sys.executable)} ./scripts/pact-hook.py --event PreToolUse # trailing",
                            }
                        ],
                    }
                ],
            ),
            (
                "shell_custom_event_cmd_subst",
                "$(id)",
                [
                    {
                        "type": "command",
                        "command": f'{shlex.quote(sys.executable)} ./scripts/pact-hook.py --event "$(id)"',
                    }
                ],
            ),
            (
                "shell_custom_event_backtick",
                "`id`",
                [
                    {
                        "type": "command",
                        "command": f"{shlex.quote(sys.executable)} ./scripts/pact-hook.py --event `id`",
                    }
                ],
            ),
            (
                "shell_custom_event_var_subst",
                "$HOME",
                [
                    {
                        "type": "command",
                        "command": f'{shlex.quote(sys.executable)} ./scripts/pact-hook.py --event "$HOME"',
                    }
                ],
            ),
            (
                "wrapper_true",
                "PreToolUse",
                [{"matcher": "*", "hooks": [{"type": "command", "command": "true ./scripts/pact-hook.py --event PreToolUse"}]}],
            ),
            (
                "wrapper_sh_c",
                "PreToolUse",
                [{"matcher": "*", "hooks": [{"type": "command", "command": "sh -c 'id' ./scripts/pact-hook.py --event PreToolUse"}]}],
            ),
            (
                "wrapper_python_c",
                "PreToolUse",
                [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 -c 'print(1)' ./scripts/pact-hook.py --event PreToolUse"}]}],
            ),
            (
                "positional_event_arg",
                "PreToolUse",
                [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 ./scripts/pact-hook.py PreToolUse"}]}],
            ),
            (
                "mismatched_event_flag",
                "PreToolUse",
                [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 ./scripts/pact-hook.py --event Stop"}]}],
            ),
            (
                "missing_event_flag",
                "PreToolUse",
                [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 ./scripts/pact-hook.py"}]}],
            ),
            (
                "unknown_event_malformed",
                "CustomUnknownEvent",
                ["garbage"],
            ),
        ]
        for label, target_event, bad_event_entry in invalid_event_cases:
            tweaked = json.loads(orig_hooks_text)
            tweaked["pact-harness"][target_event] = bad_event_entry
            hooks_path.write_text(json.dumps(tweaked) + "\n", encoding="utf-8")
            rc_tw = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            doc_tw = json.loads(capsys.readouterr().out)
            assert rc_tw == cli.EXIT_PROBLEM, (label, doc_tw["errors"])
            assert target_event not in doc_tw["antigravity_plugin"]["hooks_events"], label
            assert any(
                err.startswith("antigravity_hooks_invalid:") and target_event in err
                for err in doc_tw["errors"]
            ), (label, doc_tw["errors"])
    finally:
        plugin_alias.unlink()
        plugins_alias.unlink()

    # 3) Valid event-specific hooks.json schema (flat lifecycle + grouped tool + direct/abs shim)
    valid_mixed_hooks = {
        "pact-harness": {
            "SessionStart": [
                {
                    "type": "command",
                    "command": f"python3 -P {shlex.quote(str(shim_path))} --event SessionStart",
                }
            ],
            "PreInvocation": [
                {"type": "command", "command": "python3 scripts/pact-hook.py --event=PreInvocation"}
            ],
            "PostInvocation": [
                {"type": "command", "command": "./scripts/pact-hook.py --event PostInvocation"}
            ],
            "PreToolUse": [
                {
                    "matcher": "*",
                    "hooks": [
                        {
                            "type": "command",
                            "command": "python3 -P ./scripts/pact-hook.py --event PreToolUse",
                        }
                    ],
                }
            ],
            "PostToolUse": [
                {
                    "matcher": "*",
                    "hooks": [
                        {
                            "type": "command",
                            "command": "python3 -P ./scripts/pact-hook.py --event=PostToolUse",
                        }
                    ],
                }
            ],
            "Stop": [
                {"type": "command", "command": "python3 ./scripts/pact-hook.py --event Stop"}
            ],
        }
    }
    hooks_path.write_text(json.dumps(valid_mixed_hooks) + "\n", encoding="utf-8")
    rc_grp = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_grp = json.loads(capsys.readouterr().out)
    assert rc_grp == cli.EXIT_OK, doc_grp["errors"]
    assert doc_grp["errors"] == []
    assert len(doc_grp["antigravity_plugin"]["hooks_events"]) == 6
    assert doc_grp["antigravity_plugin"]["hook_shim_ok"] is True

    # 4) R103-SEC-S1 Part 2: untrusted mcp_config.json (env.PYTHONPATH, env.ANTIGRAVITY_PLUGIN_ROOT)
    #    and hooks.json (command) carrying JSON-escaped lone surrogates (\uD800) produce clean
    #    structured doctor findings in both --json and text modes (zero UnicodeEncodeError
    #    traceback, zero raw surrogate leaked in text or decoded JSON).
    from unittest import mock as _mock_r103_cli
    from pact_harness import cli_antigravity as _cli_ag_r103

    def _assert_no_raw_surrogates_in_json(obj: Any, ctx: str) -> None:
        if isinstance(obj, str):
            assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in obj), (ctx, obj)
        elif isinstance(obj, dict):
            for k, v in obj.items():
                _assert_no_raw_surrogates_in_json(k, ctx)
                _assert_no_raw_surrogates_in_json(v, ctx)
        elif isinstance(obj, list):
            for item in obj:
                _assert_no_raw_surrogates_in_json(item, ctx)

    mcp_path_r103 = plugin_dir / "mcp_config.json"
    base_mcp_doc = {
        "mcpServers": {
            "pact": {
                "command": sys.executable,
                "args": ["-P", "-m", "pact_harness", "mcp", "serve", "--adapter", "antigravity"],
                "env": {},
            }
        }
    }
    try:
        for env_case, raw_env_json in (
            ("PYTHONPATH", '{"PYTHONPATH":"/tmp/p\\uD800"}'),
            ("ANTIGRAVITY_PLUGIN_ROOT", '{"ANTIGRAVITY_PLUGIN_ROOT":"/tmp/p\\uD800"}'),
        ):
            mcp_raw = (
                json.dumps(base_mcp_doc).replace('"env": {}', f'"env": {raw_env_json}') + "\n"
            )
            mcp_path_r103.write_text(mcp_raw, encoding="utf-8")
            rc_mj = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            cap_mj = capsys.readouterr()
            assert rc_mj == cli.EXIT_PROBLEM, (env_case, cap_mj)
            assert "Traceback" not in cap_mj.err, (env_case, cap_mj.err)
            assert "\\ud800" not in cap_mj.out.lower(), (env_case, cap_mj.out)
            doc_mj = json.loads(cap_mj.out)
            _assert_no_raw_surrogates_in_json(doc_mj, f"mcp_json:{env_case}")
            assert any(
                err.startswith("antigravity_mcp_env_unsafe:") and env_case in err
                for err in doc_mj["errors"]
            ), (env_case, doc_mj["errors"])

            rc_mt = cli.main(["doctor", "--adapter", "antigravity"])
            cap_mt = capsys.readouterr()
            assert rc_mt == cli.EXIT_PROBLEM, (env_case, cap_mt)
            assert "Traceback" not in cap_mt.err, (env_case, cap_mt.err)
            assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in cap_mt.out + cap_mt.err), (
                env_case,
                cap_mt,
            )
            assert "antigravity_mcp_env_unsafe:" in cap_mt.out, (env_case, cap_mt.out)

        # R104 N2 / M20-04g: mcp_config.json `command` carrying JSON-escaped "\uD800"
        # produces clean surrogate finding (and direct _validate_antigravity_mcp_command check).
        mcp_cmd_raw = (
            json.dumps(base_mcp_doc).replace(
                json.dumps(sys.executable), '"/tmp/p\\uD800/python3"'
            )
            + "\n"
        )
        mcp_path_r103.write_text(mcp_cmd_raw, encoding="utf-8")
        rc_mcj = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        cap_mcj = capsys.readouterr()
        assert rc_mcj == cli.EXIT_PROBLEM, cap_mcj
        assert "Traceback" not in cap_mcj.err, cap_mcj.err
        assert "\\ud800" not in cap_mcj.out.lower(), cap_mcj.out
        doc_mcj = json.loads(cap_mcj.out)
        _assert_no_raw_surrogates_in_json(doc_mcj, "mcp_cmd_json")
        assert any(
            err.startswith("antigravity_mcp_command_invalid:")
            and "lone UTF-16 surrogate" in err
            for err in doc_mcj["errors"]
        ), doc_mcj["errors"]

        rc_mct = cli.main(["doctor", "--adapter", "antigravity"])
        cap_mct = capsys.readouterr()
        assert rc_mct == cli.EXIT_PROBLEM, cap_mct
        assert "Traceback" not in cap_mct.err, cap_mct.err
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in cap_mct.out + cap_mct.err)
        assert "lone UTF-16 surrogate" in cap_mct.out, cap_mct.out

        res_cmd_none, err_cmd_sur = _cli_ag_r103._validate_antigravity_mcp_command(
            "/tmp/p\ud800/python3", host_path=None
        )
        assert res_cmd_none is None and err_cmd_sur is not None
        assert "lone UTF-16 surrogate" in err_cmd_sur and "\ud800" not in err_cmd_sur
    finally:
        if mcp_path_r103.exists():
            mcp_path_r103.unlink()

    shim_cmd_json_base = json.dumps(str(shim_path))[1:-1]
    for hook_case, raw_cmd_json in (
        ("direct_shim_d800", '"/tmp/p\\uD800/scripts/pact-hook.py --event SessionStart"'),
        ("py_shim_d800", '"python3 /tmp/p\\uD800/scripts/pact-hook.py --event SessionStart"'),
        (
            "matching_shim_dcff",
            f'"{shim_cmd_json_base} --event SessionStart --state-root /tmp/s\\uDCFF"',
        ),
    ):
        tweaked_h = json.loads(orig_hooks_text)
        tweaked_h["pact-harness"]["SessionStart"] = [
            {"type": "command", "command": "__SUR_CMD_PLACEHOLDER__"}
        ]
        raw_hooks_sur = (
            json.dumps(tweaked_h).replace('"__SUR_CMD_PLACEHOLDER__"', raw_cmd_json) + "\n"
        )
        hooks_path.write_text(raw_hooks_sur, encoding="utf-8")
        rc_hj = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        cap_hj = capsys.readouterr()
        assert rc_hj == cli.EXIT_PROBLEM, (hook_case, cap_hj)
        assert "Traceback" not in cap_hj.err, (hook_case, cap_hj.err)
        assert "\\ud800" not in cap_hj.out.lower() and "\\udcff" not in cap_hj.out.lower(), (
            hook_case,
            cap_hj.out,
        )
        doc_hj = json.loads(cap_hj.out)
        _assert_no_raw_surrogates_in_json(doc_hj, f"hooks_json:{hook_case}")
        assert any(
            err.startswith("antigravity_hooks_invalid:")
            and "SessionStart" in err
            and "lone UTF-16 surrogate" in err
            for err in doc_hj["errors"]
        ), (hook_case, doc_hj["errors"])

        rc_ht = cli.main(["doctor", "--adapter", "antigravity"])
        cap_ht = capsys.readouterr()
        assert rc_ht == cli.EXIT_PROBLEM, (hook_case, cap_ht)
        assert "Traceback" not in cap_ht.err, (hook_case, cap_ht.err)
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in cap_ht.out + cap_ht.err), (
            hook_case,
            cap_ht,
        )
        assert "antigravity_hooks_invalid:" in cap_ht.out, (hook_case, cap_ht.out)

    # R104 N4 / M20-04-JOINT-hooks: directly exercise matching shim token on
    # _validate_antigravity_flat_hook_handler (:1898) and _validate_hook_shim_command (:1751/1790/1804).
    assert (
        _cli_ag_r103._validate_hook_shim_command(
            f"{shim_path} --event SessionStart", plugin_dir
        )
        is None
    )
    flat_sur_err = _cli_ag_r103._validate_antigravity_flat_hook_handler(
        {
            "type": "command",
            "command": f"{shim_path} --event SessionStart --state-root /tmp/s\udcff",
        },
        plugin_dir,
        event_name="SessionStart",
    )
    assert flat_sur_err == "handler command must not contain lone UTF-16 surrogate characters", flat_sur_err
    assert (
        _cli_ag_r103._validate_hook_shim_command(
            "./scripts/pact-hook.py --event SessionStart", plugin_dir
        )
        is None
    )
    for direct_sur_cmd, expect_fffd in (
        (f"{shim_path} --event SessionStart --state-root /tmp/s\udcff", False),
        (f"{shim_path} --event SessionStart\udcff", False),
        (f"{shim_path} --event=SessionStart\udcff", False),
        ("./scripts/pact-hook.py --event SessionStart --state-root /tmp/s\udcff", True),
        ("./scripts/pact-hook.py --event SessionStart\udcff", True),
        ("./scripts/pact-hook.py --event=SessionStart\udcff", True),
    ):
        shim_sur_err = _cli_ag_r103._validate_hook_shim_command(direct_sur_cmd, plugin_dir)
        assert shim_sur_err is not None, direct_sur_cmd
        if expect_fffd:
            assert "\ufffd" in shim_sur_err, (direct_sur_cmd, shim_sur_err)
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in shim_sur_err), shim_sur_err

    # Direct unit checks for defense-in-depth (OSError, ValueError) catches on
    # _is_plugin_hook_shim_token and _validate_antigravity_mcp_env.
    assert (
        _cli_ag_r103._is_plugin_hook_shim_token(
            "/tmp/p\ud800/scripts/pact-hook.py", plugin_dir
        )
        is False
    )
    with _mock_r103_cli.patch.object(
        Path,
        "is_symlink",
        side_effect=UnicodeEncodeError("utf-8", "\ud800", 0, 1, "surrogates not allowed"),
    ):
        assert (
            _cli_ag_r103._is_plugin_hook_shim_token(str(shim_path), plugin_dir)
            is False
        )
    with _mock_r103_cli.patch.object(
        Path,
        "is_dir",
        side_effect=UnicodeEncodeError("utf-8", "\ud800", 0, 1, "surrogates not allowed"),
    ):
        pp_err = _cli_ag_r103._validate_antigravity_mcp_env(
            {"PYTHONPATH": "/tmp/clean-pp"}, plugin_dir=plugin_dir
        )
        assert pp_err is not None and "cannot be inspected" in pp_err
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in pp_err)
    with _mock_r103_cli.patch.object(
        _cli_ag_r103.os,
        "lstat",
        side_effect=UnicodeEncodeError("utf-8", "\ud800", 0, 1, "surrogates not allowed"),
    ):
        pr_err = _cli_ag_r103._validate_antigravity_mcp_env(
            {"ANTIGRAVITY_PLUGIN_ROOT": str(plugin_dir)}, plugin_dir=plugin_dir
        )
        assert pr_err is not None and "cannot be inspected" in pr_err
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in pr_err)


def test_r29_s3_doctor_verifies_hook_shim_nofollow_and_nonempty(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R29-S3 / R30-N1: doctor rejects 0-byte, missing, or symlinked scripts/pact-hook.py and symlinked scripts/ dir."""
    import stat as _stat

    _, _, _, res, _ = _setup_antigravity_doctor_sandbox(tmp_path, monkeypatch, include_mcp=False)
    plugin_dir: Path = res.plugin_dir  # type: ignore[attr-defined]
    shim_path = plugin_dir / "scripts" / "pact-hook.py"
    orig_shim_bytes = shim_path.read_bytes()
    orig_shim_mode = _stat.S_IMODE(shim_path.stat().st_mode)

    # 1) 0-byte truncated scripts/pact-hook.py
    shim_path.write_bytes(b"")
    rc_empty = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_empty = json.loads(capsys.readouterr().out)
    assert rc_empty == cli.EXIT_PROBLEM, doc_empty
    assert doc_empty["antigravity_plugin"]["hook_shim_ok"] is False
    assert any(
        err.startswith("antigravity_hook_shim_invalid:") and "empty" in err
        for err in doc_empty["errors"]
    ), doc_empty["errors"]
    shim_path.write_bytes(orig_shim_bytes)

    # 2) Missing scripts/pact-hook.py
    shim_path.unlink()
    rc_miss = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_miss = json.loads(capsys.readouterr().out)
    assert rc_miss == cli.EXIT_PROBLEM, doc_miss
    assert doc_miss["antigravity_plugin"]["hook_shim_ok"] is False
    assert any(
        err.startswith("antigravity_hook_shim_missing:") for err in doc_miss["errors"]
    ), doc_miss["errors"]

    # 3) Symlinked scripts/pact-hook.py
    decoy_shim = tmp_path / "decoy-hook.py"
    decoy_shim.write_bytes(orig_shim_bytes)
    shim_path.symlink_to(decoy_shim)
    rc_sym = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_sym = json.loads(capsys.readouterr().out)
    assert rc_sym == cli.EXIT_PROBLEM, doc_sym
    assert doc_sym["antigravity_plugin"]["hook_shim_ok"] is False
    assert any(
        err.startswith("antigravity_hook_shim_invalid:") and "symlink" in err
        for err in doc_sym["errors"]
    ), doc_sym["errors"]
    shim_path.unlink()
    shim_path.write_bytes(orig_shim_bytes)
    shim_path.chmod(orig_shim_mode)

    # 4) Symlinked scripts/ directory
    scripts_dir = plugin_dir / "scripts"
    moved_scripts = tmp_path / "moved-scripts"
    scripts_dir.rename(moved_scripts)
    scripts_dir.symlink_to(moved_scripts, target_is_directory=True)
    try:
        rc_sdir = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        doc_sdir = json.loads(capsys.readouterr().out)
        assert rc_sdir == cli.EXIT_PROBLEM, doc_sdir
        assert doc_sdir["antigravity_plugin"]["hook_shim_ok"] is False
        assert any(
            err.startswith("antigravity_hook_shim_invalid:") and "symlink" in err
            for err in doc_sdir["errors"]
        ), doc_sdir["errors"]
    finally:
        scripts_dir.unlink()
        moved_scripts.rename(scripts_dir)

    # 5) R65-Cold-S1: Clean install has 0 errors and empty symlink lists across all 8 subdirs;
    #    file/dir/loop symlinks inside hooks/ + symlinks inside protocols/, reference/, agents/,
    #    rules/, assets/ fail doctor cleanly with structured payload fields & per-subdir errors,
    #    while absent optional subdirs (hooks/, reference/) pass cleanly with 0 errors.
    rc_clean = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_clean = json.loads(capsys.readouterr().out)
    assert rc_clean == cli.EXIT_OK, doc_clean["errors"]
    assert doc_clean["errors"] == []
    for sym_key in (
        "skill_symlinks",
        "hook_symlinks",
        "protocol_symlinks",
        "reference_symlinks",
        "agent_symlinks",
        "rule_symlinks",
        "script_symlinks",
        "asset_symlinks",
    ):
        assert doc_clean["antigravity_plugin"][sym_key] == [], sym_key

    outside_py = tmp_path / "outside-evil.py"
    outside_py.write_text("print('evil')\n", encoding="utf-8")
    outside_shared = tmp_path / "outside-shared-hooks"
    outside_shared.mkdir()
    outside_doc = tmp_path / "outside-doc.md"
    outside_doc.write_text("# outside\n", encoding="utf-8")

    hooks_dir = plugin_dir / "hooks"
    hooks_dir.mkdir(exist_ok=True)
    protocols_dir = plugin_dir / "protocols"
    protocols_dir.mkdir(exist_ok=True)
    reference_dir = plugin_dir / "reference"
    reference_dir.mkdir(exist_ok=True)
    agents_dir = plugin_dir / "agents"
    agents_dir.mkdir(exist_ok=True)
    rules_dir = plugin_dir / "rules"
    rules_dir.mkdir(exist_ok=True)
    assets_dir = plugin_dir / "assets"
    assets_dir.mkdir(exist_ok=True)

    planted_links = [
        (hooks_dir / "evil.py", outside_py, False),
        (hooks_dir / "shared", outside_shared, True),
        (hooks_dir / "loop.py", Path("loop.py"), False),
        (protocols_dir / "evil-proto.md", outside_doc, False),
        (reference_dir / "evil-ref.md", outside_doc, False),
        (agents_dir / "evil-agent.md", outside_doc, False),
        (rules_dir / "evil-rule.md", outside_doc, False),
        (assets_dir / "evil-asset.svg", outside_doc, False),
    ]
    for link_path, target_path, is_dir in planted_links:
        link_path.symlink_to(target_path, target_is_directory=is_dir)
    try:
        rc_planted = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        doc_planted = json.loads(capsys.readouterr().out)
        assert rc_planted == cli.EXIT_PROBLEM, doc_planted
        ag_p = doc_planted["antigravity_plugin"]
        assert ag_p["hook_symlinks"] == [
            "hooks/evil.py",
            "hooks/loop.py",
            "hooks/shared",
        ], ag_p["hook_symlinks"]
        assert ag_p["protocol_symlinks"] == ["protocols/evil-proto.md"]
        assert ag_p["reference_symlinks"] == ["reference/evil-ref.md"]
        assert ag_p["agent_symlinks"] == ["agents/evil-agent.md"]
        assert ag_p["rule_symlinks"] == ["rules/evil-rule.md"]
        assert ag_p["asset_symlinks"] == ["assets/evil-asset.svg"]
        for expected_err in (
            "antigravity_hook_symlink_detected: hooks/evil.py",
            "antigravity_hook_symlink_detected: hooks/loop.py",
            "antigravity_hook_symlink_detected: hooks/shared",
            "antigravity_protocol_symlink_detected: protocols/evil-proto.md",
            "antigravity_reference_symlink_detected: reference/evil-ref.md",
            "antigravity_agent_symlink_detected: agents/evil-agent.md",
            "antigravity_rule_symlink_detected: rules/evil-rule.md",
            "antigravity_asset_symlink_detected: assets/evil-asset.svg",
        ):
            assert expected_err in doc_planted["errors"], (expected_err, doc_planted["errors"])

        # Human-readable output also surfaces bundled symlink count cleanly
        rc_human = cli.main(["doctor", "--adapter", "antigravity"])
        human_out = capsys.readouterr().out
        assert rc_human == cli.EXIT_PROBLEM
        assert "8 bundled symlink(s)" in human_out, human_out
    finally:
        for link_path, _, _ in planted_links:
            if link_path.is_symlink():
                link_path.unlink()

    # 6) Non-directory hooks file emits accurate per-subdir prefix (antigravity_hooks_invalid)
    moved_hooks = tmp_path / "moved-hooks-dir"
    hooks_dir.rename(moved_hooks)
    hooks_dir.write_text("not a directory\n", encoding="utf-8")
    try:
        rc_notdir = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        doc_notdir = json.loads(capsys.readouterr().out)
        assert rc_notdir == cli.EXIT_PROBLEM, doc_notdir
        assert any(
            err.startswith("antigravity_hooks_invalid:") and "hooks is not a directory" in err
            for err in doc_notdir["errors"]
        ), doc_notdir["errors"]
    finally:
        hooks_dir.unlink()

    # 7) Absent optional subdirs (hooks/ & reference/ absent, e.g. --no-skills) exit 0 with 0 errors
    import shutil as _shutil

    if reference_dir.is_dir():
        _shutil.rmtree(reference_dir)
    rc_absent = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_absent = json.loads(capsys.readouterr().out)
    assert rc_absent == cli.EXIT_OK, doc_absent["errors"]
    assert doc_absent["errors"] == []
    assert doc_absent["antigravity_plugin"]["hook_symlinks"] == []
    assert doc_absent["antigravity_plugin"]["reference_symlinks"] == []

    # 8) NIT-R66-01 (C02f): non-shim symlink inside scripts/ triggers script_symlinks + error
    evil_helper = scripts_dir / "evil-helper.py"
    evil_helper.symlink_to(outside_py)
    try:
        rc_c02f = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        doc_c02f = json.loads(capsys.readouterr().out)
        assert rc_c02f == cli.EXIT_PROBLEM, doc_c02f
        assert doc_c02f["antigravity_plugin"]["script_symlinks"] == [
            "scripts/evil-helper.py"
        ], doc_c02f["antigravity_plugin"]["script_symlinks"]
        assert (
            "antigravity_script_symlink_detected: scripts/evil-helper.py"
            in doc_c02f["antigravity_plugin"]["errors"]
        ), doc_c02f["antigravity_plugin"]["errors"]
    finally:
        if evil_helper.is_symlink():
            evil_helper.unlink()

    # 9) R66-Cold-S1 Scenarios A, B, C + direct stale_findings_for_socket() on symlink loops:
    #    Python 3.12 Path.resolve() raises RuntimeError on symlink loops; doctor MUST stay
    #    crash-free and emit valid structured JSON across all 3 scenarios.
    from pact_harness.runtime.worker_identity import stale_findings_for_socket

    r66_loop_dir = tmp_path / "r66-loop"
    r66_loop_dir.mkdir()
    r66_loop_a = r66_loop_dir / "a"
    r66_loop_b = r66_loop_dir / "b"
    r66_loop_a.symlink_to(r66_loop_b)
    r66_loop_b.symlink_to(r66_loop_a)
    with pytest.raises((OSError, RuntimeError)):
        (r66_loop_a / "plugin").resolve(strict=True)

    # Direct stale_findings_for_socket() guard (worker_identity.py:559-564)
    r66_real_plugin = paths.resolve_plugin_root(env={})
    assert r66_real_plugin is not None
    assert (
        stale_findings_for_socket(
            r66_loop_a / "sub" / "custom.sock",
            r66_real_plugin,
            state_root=tmp_path / "st-r66-direct",
        )
        == []
    )

    pact_cfg_path = plugin_dir / "pact-config.json"
    orig_pact_cfg_text = pact_cfg_path.read_text(encoding="utf-8")
    orig_pact_cfg = json.loads(orig_pact_cfg_text)
    try:
        # Scenario A: PACT_PLUGIN_ROOT=<loop>/plugin and <dir>/missing/../<loop> (R109-COD-B1)
        # with no pluginRoot in pact-config.json; R107-SEC-L3 rejects both upfront cleanly.
        cfg_no_pr = {k: v for k, v in orig_pact_cfg.items() if k != "pluginRoot"}
        pact_cfg_path.write_text(json.dumps(cfg_no_pr) + "\n", encoding="utf-8")
        for scen_a_lbl, scen_a_pr in (
            ("direct_loop", r66_loop_a / "plugin"),
            ("missing_dotdot_loop", r66_loop_dir / "missing" / ".." / "a"),
        ):
            with monkeypatch.context() as mp_a:
                mp_a.setenv("PACT_PLUGIN_ROOT", str(scen_a_pr))
                rc_a = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                doc_a = json.loads(capsys.readouterr().out)
                assert rc_a == cli.EXIT_PROBLEM, (scen_a_lbl, doc_a)
                ws_a = doc_a["antigravity_plugin"]["warm_socket"]
                assert Path(ws_a).name == "antigravity.sock", (scen_a_lbl, ws_a)
                assert doc_a["plugin_root"] is None, (scen_a_lbl, doc_a["plugin_root"])
                assert any(
                    "plugin root invalid: PACT_PLUGIN_ROOT cannot be resolved:" in e
                    for e in doc_a["errors"]
                ), (scen_a_lbl, doc_a["errors"])

        # Scenario B: valid pluginRoot + symlink-loop warmSocket in pact-config.json
        # COLD-R107-S1 rejects uninspectable ELOOP warmSocket parent cleanly without RuntimeError.
        cfg_loop_ws = dict(orig_pact_cfg)
        cfg_loop_ws["warmSocket"] = str(r66_loop_a / "sub" / "custom.sock")
        pact_cfg_path.write_text(json.dumps(cfg_loop_ws) + "\n", encoding="utf-8")
        rc_b = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        doc_b = json.loads(capsys.readouterr().out)
        assert rc_b == cli.EXIT_PROBLEM, doc_b
        assert doc_b["antigravity_plugin"]["config_warm_socket"] is None, doc_b["antigravity_plugin"]
        assert any(
            e.startswith("antigravity_config_invalid:")
            and ("warmSocket" in e or "warm_socket" in e)
            for e in doc_b["errors"]
        ), doc_b["errors"]
        assert doc_b["worker_identity"]["unreadable"] is None
        assert doc_b["worker_identity"]["findings"] == []

        # Scenario C: PACT_PLUGIN_ROOT=<loop>/plugin + explicit valid 0o700 warmSocket
        r66_valid_ws_dir = tmp_path / "r66-valid-ws-dir"
        r66_valid_ws_dir.mkdir()
        r66_valid_ws_dir.chmod(0o700)
        cfg_c = {k: v for k, v in orig_pact_cfg.items() if k != "pluginRoot"}
        cfg_c["warmSocket"] = str(r66_valid_ws_dir / "r66-valid.sock")
        pact_cfg_path.write_text(json.dumps(cfg_c) + "\n", encoding="utf-8")
        with monkeypatch.context() as mp_c:
            mp_c.setenv("PACT_PLUGIN_ROOT", str(r66_loop_a / "plugin"))
            rc_c = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            doc_c = json.loads(capsys.readouterr().out)
            assert rc_c == cli.EXIT_PROBLEM, doc_c
            assert doc_c["plugin_root"] is None, doc_c["plugin_root"]
            assert any(
                "plugin root invalid: PACT_PLUGIN_ROOT cannot be resolved:" in e
                for e in doc_c["errors"]
            ), doc_c["errors"]

        # Scenario D: preserve worker_identity_unreadable warning coverage via valid pluginRoot
        # when stale_worker_findings encounters a symlink-loop RuntimeError inside the plugin tree.
        pact_cfg_path.write_text(orig_pact_cfg_text, encoding="utf-8")
        from pact_harness.runtime import worker_identity as _wi_mod

        with monkeypatch.context() as mp_d:
            mp_d.setattr(
                _wi_mod,
                "stale_worker_findings",
                lambda *_a, **_kw: (_ for _ in ()).throw(
                    RuntimeError("Symlink loop while hashing plugin hooks")
                ),
            )
            rc_d = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            doc_d = json.loads(capsys.readouterr().out)
            assert rc_d == cli.EXIT_OK, doc_d
            assert doc_d["worker_identity"]["unreadable"], doc_d["worker_identity"]
            assert any(
                w.startswith("worker_identity_unreadable:") for w in doc_d["warnings"]
            ), doc_d["warnings"]
    finally:
        pact_cfg_path.write_text(orig_pact_cfg_text, encoding="utf-8")

    # 10) R69-Cold-N2 / MIN-R70-01: _resolve_antigravity_default_socket propagates TypeError
    #     directly (exact 1 call, no fallback retry to 1-arg default_antigravity_socket_path).
    from pact_harness.adapters import antigravity_bridge as _ag_bridge_mod

    n2_calls: list[tuple[object, ...]] = []

    def _raise_type_error(*args: object, **_kwargs: object) -> Path:
        n2_calls.append(args)
        raise TypeError("unexpected signature mismatch")

    def _legacy_one_arg(state_root: Path) -> Path:
        return state_root / "antigravity.sock"

    with monkeypatch.context() as mp_n2:
        mp_n2.setattr(
            _ag_bridge_mod, "default_antigravity_socket_path", _raise_type_error
        )
        with pytest.raises(TypeError, match="unexpected signature mismatch"):
            cli._resolve_antigravity_default_socket(tmp_path, tmp_path)
        assert n2_calls == [(tmp_path, tmp_path)]

        mp_n2.setattr(
            _ag_bridge_mod, "default_antigravity_socket_path", _legacy_one_arg
        )
        with pytest.raises(TypeError):
            cli._resolve_antigravity_default_socket(tmp_path, tmp_path)


def test_r33_s2_doctor_rejects_hook_shim_override_and_duplicate_event_flags(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R33-S2(a): override flags (--config, --plugin-root, --state-root, --python, --warm-socket) and duplicate --event in hooks.json fail doctor with antigravity_hooks_invalid."""
    import shlex

    _, _, _, res, _ = _setup_antigravity_doctor_sandbox(tmp_path, monkeypatch, include_mcp=False)
    hooks_path = res.plugin_dir / "hooks.json"  # type: ignore[attr-defined]
    orig_hooks_text = hooks_path.read_text(encoding="utf-8")

    for bad_cmd in (
        f"{shlex.quote(sys.executable)} -P ./scripts/pact-hook.py --event PreToolUse --config /tmp/off.json",
        f"{shlex.quote(sys.executable)} -P ./scripts/pact-hook.py --event PreToolUse --config=/tmp/off.json",
        f"{shlex.quote(sys.executable)} -P ./scripts/pact-hook.py --event PreToolUse --plugin-root /tmp/evil",
        f"{shlex.quote(sys.executable)} -P ./scripts/pact-hook.py --event PreToolUse --state-root /tmp/s",
        f"{shlex.quote(sys.executable)} -P ./scripts/pact-hook.py --event PreToolUse --python /tmp/p",
        f"{shlex.quote(sys.executable)} -P ./scripts/pact-hook.py --event PreToolUse --warm-socket /tmp/w.sock",
        f"{shlex.quote(sys.executable)} -P ./scripts/pact-hook.py --event PreToolUse --event PreToolUse",
    ):
        tampered = json.loads(orig_hooks_text)
        tampered["pact-harness"]["PreToolUse"][0]["hooks"][0]["command"] = bad_cmd
        hooks_path.write_text(json.dumps(tampered) + "\n", encoding="utf-8")
        rc_ov = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        doc_ov = json.loads(capsys.readouterr().out)
        assert rc_ov == cli.EXIT_PROBLEM, (bad_cmd, doc_ov)
        assert any(
            err.startswith("antigravity_hooks_invalid:") for err in doc_ov["errors"]
        ), (bad_cmd, doc_ov["errors"])


def test_r33_s2_r34_s2_doctor_propagates_hook_interpreter_trust_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R33-S2(b) & R34-S2: bad Python interpreters in hooks.json fail doctor on --no-mcp installs with exact hook-command py_err diagnostics; real sys.executable passes."""
    import shlex

    _, _, _, res, _ = _setup_antigravity_doctor_sandbox(tmp_path, monkeypatch, include_mcp=False)
    hooks_path = res.plugin_dir / "hooks.json"  # type: ignore[attr-defined]
    orig_hooks_text = hooks_path.read_text(encoding="utf-8")

    untrusted_py_dir = tmp_path / "untrusted-bin"
    untrusted_py_dir.mkdir()
    untrusted_py = untrusted_py_dir / "python3"
    untrusted_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    untrusted_py.chmod(0o755)
    for bad_py_cmd, expected_substr in (
        (
            "/nonexistent/deleted/venv/bin/python3 -P ./scripts/pact-hook.py --event PreToolUse",
            "missing or not executable",
        ),
        (
            "evil/python3 -P ./scripts/pact-hook.py --event PreToolUse",
            "relative path command",
        ),
        (
            "./python3 -P ./scripts/pact-hook.py --event PreToolUse",
            "must not contain '.' or '..' segments",
        ),
        (
            f"{shlex.quote(str(untrusted_py))} -P ./scripts/pact-hook.py --event PreToolUse",
            "untrusted hook command:",
        ),
        (
            "/usr/bin/python3/ -P ./scripts/pact-hook.py --event PreToolUse",
            "must not have a trailing separator",
        ),
    ):
        tampered = json.loads(orig_hooks_text)
        tampered["pact-harness"]["PreToolUse"][0]["hooks"][0]["command"] = bad_py_cmd
        hooks_path.write_text(json.dumps(tampered) + "\n", encoding="utf-8")
        rc_py = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        doc_py = json.loads(capsys.readouterr().out)
        assert rc_py == cli.EXIT_PROBLEM, (bad_py_cmd, doc_py)
        hook_errs = [
            err for err in doc_py["errors"] if err.startswith("antigravity_hooks_invalid:")
        ]
        assert any(expected_substr in err for err in hook_errs), (bad_py_cmd, hook_errs)
        assert all(
            "must strictly invoke this plugin's scripts/pact-hook.py" not in err
            and "MCP command" not in err
            and "mcp_config.json" not in err
            and "refusing to execute" not in err
            for err in hook_errs
        ), (bad_py_cmd, hook_errs)

    hooks_path.write_text(orig_hooks_text, encoding="utf-8")
    rc_real_py = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_real_py = json.loads(capsys.readouterr().out)
    assert rc_real_py == cli.EXIT_OK, doc_real_py["errors"]


def test_r33_s3_doctor_requires_catchall_matcher_on_grouped_hook_events(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R33-S3: narrowed PreToolUse/PostToolUse matchers missing catch-all '*' fail doctor; '*' alongside extra matcher passes."""
    import shlex

    _, _, _, res, _ = _setup_antigravity_doctor_sandbox(tmp_path, monkeypatch, include_mcp=False)
    hooks_path = res.plugin_dir / "hooks.json"  # type: ignore[attr-defined]
    orig_hooks_text = hooks_path.read_text(encoding="utf-8")

    for ev_name, narrow_matcher in (
        ("PreToolUse", "NeverMatchesAnyTool"),
        ("PreToolUse", "read_file"),
        ("PostToolUse", "read_file"),
    ):
        narrowed = json.loads(orig_hooks_text)
        narrowed["pact-harness"][ev_name] = [
            {
                "matcher": narrow_matcher,
                "hooks": [
                    {
                        "type": "command",
                        "command": f"{shlex.quote(sys.executable)} -P ./scripts/pact-hook.py --event {ev_name}",
                    }
                ],
            }
        ]
        hooks_path.write_text(json.dumps(narrowed) + "\n", encoding="utf-8")
        rc_narrow = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        doc_narrow = json.loads(capsys.readouterr().out)
        assert rc_narrow == cli.EXIT_PROBLEM, (ev_name, narrow_matcher, doc_narrow)
        assert any(
            err.startswith("antigravity_hooks_invalid:") and "catch-all '*'" in err
            for err in doc_narrow["errors"]
        ), (ev_name, narrow_matcher, doc_narrow["errors"])

    with_extra_matcher = json.loads(orig_hooks_text)
    for ev_name in ("PreToolUse", "PostToolUse"):
        with_extra_matcher["pact-harness"][ev_name].append(
            {
                "matcher": "read_file",
                "hooks": [
                    {
                        "type": "command",
                        "command": f"{shlex.quote(sys.executable)} -P ./scripts/pact-hook.py --event {ev_name}",
                    }
                ],
            }
        )
    hooks_path.write_text(json.dumps(with_extra_matcher) + "\n", encoding="utf-8")
    rc_extra_m = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_extra_m = json.loads(capsys.readouterr().out)
    assert rc_extra_m == cli.EXIT_OK, doc_extra_m["errors"]


def test_r33_n2_trusted_mount_symlinks_accepts_macos_os_root_symlinks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R33-N2: _has_only_trusted_mount_symlinks accepts macOS /tmp -> /private/tmp (0o1777, uid 0) while refusing user-owned or non-OS world-writable symlinks."""
    import stat as _stat
    from types import SimpleNamespace

    def _fake_stat(mode: int, uid: int) -> SimpleNamespace:
        return SimpleNamespace(st_mode=mode, st_uid=uid)

    with monkeypatch.context() as mp_mount:
        mp_mount.setattr(cli, "_ancestors_root_owned_and_unwritable", lambda _p: True)

        # (a) macOS /tmp -> /private/tmp (root-owned symlink -> root-owned 0o1777 dir): accepted
        mp_mount.setattr(
            cli.os,
            "lstat",
            lambda p: _fake_stat(_stat.S_IFLNK | 0o777, 0)
            if Path(p) == Path("/tmp")
            else _fake_stat(_stat.S_IFDIR | 0o755, 0),
        )
        mp_mount.setattr(
            cli.os,
            "stat",
            lambda p: _fake_stat(_stat.S_IFDIR | 0o1777, 0)
            if Path(p) == Path("/tmp")
            else _fake_stat(_stat.S_IFDIR | 0o755, 0),
        )
        assert cli._has_only_trusted_mount_symlinks(Path("/tmp/work/plugin")) is True

        # (b) User-owned symlink at /tmp (uid 1000): rejected
        mp_mount.setattr(
            cli.os,
            "lstat",
            lambda p: _fake_stat(_stat.S_IFLNK | 0o777, 1000)
            if Path(p) == Path("/tmp")
            else _fake_stat(_stat.S_IFDIR | 0o755, 0),
        )
        assert cli._has_only_trusted_mount_symlinks(Path("/tmp/work/plugin")) is False

        # (c) Non-OS root-owned symlink pointing to world-writable 0o1777 dir: rejected
        mp_mount.setattr(
            cli.os,
            "lstat",
            lambda p: _fake_stat(_stat.S_IFLNK | 0o777, 0)
            if Path(p) == Path("/opt/writable-link")
            else _fake_stat(_stat.S_IFDIR | 0o755, 0),
        )
        mp_mount.setattr(
            cli.os,
            "stat",
            lambda p: _fake_stat(_stat.S_IFDIR | 0o1777, 0)
            if Path(p) == Path("/opt/writable-link")
            else _fake_stat(_stat.S_IFDIR | 0o755, 0),
        )
        assert cli._has_only_trusted_mount_symlinks(Path("/opt/writable-link/plugin")) is False

    # R113-SEC-N3: _is_trusted_parent_alias() and _validate_antigravity_mcp_command() pyvenv.cfg
    # checks call os.lstat() directly (catching ONLY FileNotFoundError/NotADirectoryError) so
    # EACCES/ELOOP fails closed instead of being swallowed by os.path.lexists().
    import errno as _errno_r113
    from pact_harness import cli_antigravity as _cli_agy_r113

    def _fake_ino_stat(mode: int, uid: int, ino: int = 1, dev: int = 1) -> SimpleNamespace:
        return SimpleNamespace(st_mode=mode, st_uid=uid, st_ino=ino, st_dev=dev)

    _orig_resolve_r113 = Path.resolve
    _orig_lstat_r113 = os.lstat
    _orig_stat_r113 = os.stat
    _orig_isfile_r113 = os.path.isfile
    _orig_access_r113 = os.access

    cand_alias_parent = Path("/r113-alias-bin")
    sys_alias_parent = Path("/r113-usr/bin")
    alias_pyvenvs = {
        cand_alias_parent / "pyvenv.cfg",
        cand_alias_parent.parent / "pyvenv.cfg",
        sys_alias_parent / "pyvenv.cfg",
        sys_alias_parent.parent / "pyvenv.cfg",
    }

    def _alias_resolve(self: Path, strict: bool = False) -> Path:
        if self in (cand_alias_parent, sys_alias_parent):
            return sys_alias_parent
        return _orig_resolve_r113(self, strict=strict)

    def _run_alias_case(
        pyvenv_handler: object,
    ) -> bool:
        def _fake_lstat(p: os.PathLike[str] | str) -> object:
            pp = Path(p)
            if pp in alias_pyvenvs:
                return pyvenv_handler(pp)  # type: ignore[operator]
            if pp == cand_alias_parent:
                return _fake_ino_stat(_stat.S_IFLNK | 0o777, 0, ino=10)
            if pp in (sys_alias_parent, sys_alias_parent.parent, Path("/")):
                return _fake_ino_stat(_stat.S_IFDIR | 0o755, 0, ino=20)
            return _orig_lstat_r113(p)

        def _fake_stat_fn(p: os.PathLike[str] | str) -> object:
            pp = Path(p)
            if pp in (cand_alias_parent, sys_alias_parent, sys_alias_parent.parent, Path("/")):
                return _fake_ino_stat(_stat.S_IFDIR | 0o755, 0, ino=20)
            return _orig_stat_r113(p)

        with monkeypatch.context() as mp_alias:
            mp_alias.setattr(cli, "_ancestors_root_owned_and_unwritable", lambda _p: True)
            mp_alias.setattr(Path, "resolve", _alias_resolve)
            mp_alias.setattr(os, "lstat", _fake_lstat)
            mp_alias.setattr(os, "stat", _fake_stat_fn)
            return cli._is_trusted_parent_alias(cand_alias_parent, sys_alias_parent)

    # Positive: both absent via FileNotFoundError or NotADirectoryError -> trusted
    assert _run_alias_case(lambda _p: (_ for _ in ()).throw(FileNotFoundError(_errno_r113.ENOENT, "missing"))) is True
    assert _run_alias_case(lambda _p: (_ for _ in ()).throw(NotADirectoryError(_errno_r113.ENOTDIR, "not a dir"))) is True
    # Positive: both regular files sharing exact same inode -> trusted
    assert _run_alias_case(
        lambda p: _fake_ino_stat(_stat.S_IFREG | 0o644, 0, ino=777, dev=9)
        if p in (cand_alias_parent / "pyvenv.cfg", sys_alias_parent / "pyvenv.cfg")
        else (_ for _ in ()).throw(FileNotFoundError(_errno_r113.ENOENT, "missing"))
    ) is True
    # Fail-closed: symlink pyvenv.cfg -> rejected
    assert _run_alias_case(
        lambda p: _fake_ino_stat(_stat.S_IFLNK | 0o777, 0, ino=777, dev=9)
        if p in (cand_alias_parent / "pyvenv.cfg", sys_alias_parent / "pyvenv.cfg")
        else (_ for _ in ()).throw(FileNotFoundError(_errno_r113.ENOENT, "missing"))
    ) is False
    # Fail-closed: EACCES and ELOOP on BOTH cand_cfg and sys_cfg (old os.path.lexists returned False==False -> True!)
    for fail_errno in (_errno_r113.EACCES, _errno_r113.ELOOP):
        assert _run_alias_case(
            lambda p, _e=fail_errno: (_ for _ in ()).throw(OSError(_e, os.strerror(_e), str(p)))
        ) is False
        # Single-sided EACCES/ELOOP on cand_cfg or sys_cfg alone also fails closed
        assert _run_alias_case(
            lambda p, _e=fail_errno: (_ for _ in ()).throw(OSError(_e, os.strerror(_e), str(p)))
            if p == cand_alias_parent / "pyvenv.cfg"
            else (_ for _ in ()).throw(FileNotFoundError(_errno_r113.ENOENT, "missing"))
        ) is False
        assert _run_alias_case(
            lambda p, _e=fail_errno: (_ for _ in ()).throw(OSError(_e, os.strerror(_e), str(p)))
            if p == sys_alias_parent / "pyvenv.cfg"
            else (_ for _ in ()).throw(FileNotFoundError(_errno_r113.ENOENT, "missing"))
        ) is False

    # Same R113-SEC-N3 fail-closed hardening on _validate_antigravity_mcp_command() pyvenv.cfg check:
    fake_sys_py = Path("/opt/r113-syspy/bin/python3")
    sys_py_venvs = {
        fake_sys_py.parent / "pyvenv.cfg",
        fake_sys_py.parent.parent / "pyvenv.cfg",
    }

    def _run_syspy_pyvenv_case(pyvenv_err: BaseException) -> tuple[str | None, str | None]:
        def _fake_lstat_syspy(p: os.PathLike[str] | str) -> object:
            pp = Path(p)
            if pp == fake_sys_py:
                return _fake_ino_stat(_stat.S_IFREG | 0o755, 0, ino=888, dev=12)
            if pp in sys_py_venvs:
                raise pyvenv_err
            return _orig_lstat_r113(p)

        with monkeypatch.context() as mp_syspy:
            mp_syspy.setattr(cli, "_ancestors_root_owned_and_unwritable", lambda _p: True)
            mp_syspy.setattr(_cli_agy_r113, "_resolve_reject_eloop", lambda p: fake_sys_py if Path(p) == fake_sys_py else _orig_resolve_r113(Path(p)))
            mp_syspy.setattr(os, "lstat", _fake_lstat_syspy)
            mp_syspy.setattr(os.path, "isfile", lambda p: True if Path(p) == fake_sys_py else _orig_isfile_r113(p))
            mp_syspy.setattr(os, "access", lambda p, mode: True if Path(p) == fake_sys_py else _orig_access_r113(p, mode))
            return _cli_agy_r113._validate_antigravity_mcp_command(str(fake_sys_py), host_path=None)

    ok_py, ok_err = _run_syspy_pyvenv_case(FileNotFoundError(_errno_r113.ENOENT, "missing"))
    assert ok_py == str(fake_sys_py) and ok_err is None
    for fail_errno in (_errno_r113.EACCES, _errno_r113.ELOOP):
        bad_py, bad_err = _run_syspy_pyvenv_case(OSError(fail_errno, os.strerror(fail_errno)))
        assert bad_py is None and bad_err is not None and "untrusted" in bad_err, (fail_errno, bad_py, bad_err)


def test_r34_s1_doctor_settles_config_state_root_before_hooks_validation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R34-S1: pact-config.json stateRoot settles effective_state_root BEFORE hooks.json validation (both forward PACT_HOME=/usr -> pinned stateRoot and reverse pinned stateRoot=/usr)."""
    import shlex

    _, state, _, res, _ = _setup_antigravity_doctor_sandbox(tmp_path, monkeypatch, include_mcp=False)
    plugin_dir: Path = res.plugin_dir  # type: ignore[attr-defined]
    hooks_path = plugin_dir / "hooks.json"
    orig_hooks_text = hooks_path.read_text(encoding="utf-8")
    cfg_path = plugin_dir / "pact-config.json"
    orig_cfg_text = cfg_path.read_text(encoding="utf-8")
    sys_py3 = Path("/usr/bin/python3")
    has_root_usr_py3 = (
        sys_py3.is_file()
        and os.access(sys_py3, os.X_OK)
        and os.lstat(sys_py3).st_uid == 0
    )
    hook_py_for_s1 = str(sys_py3) if has_root_usr_py3 else sys.executable
    s1_hooks = {
        "pact-harness": {
            "SessionStart": [
                {"type": "command", "command": f"{shlex.quote(hook_py_for_s1)} -P ./scripts/pact-hook.py --event SessionStart"}
            ],
            "PreInvocation": [
                {"type": "command", "command": f"{shlex.quote(hook_py_for_s1)} -P ./scripts/pact-hook.py --event PreInvocation"}
            ],
            "PostInvocation": [
                {"type": "command", "command": f"{shlex.quote(hook_py_for_s1)} -P ./scripts/pact-hook.py --event PostInvocation"}
            ],
            "PreToolUse": [
                {
                    "matcher": "*",
                    "hooks": [
                        {
                            "type": "command",
                            "command": f"{shlex.quote(hook_py_for_s1)} -P ./scripts/pact-hook.py --event PreToolUse",
                        }
                    ],
                }
            ],
            "PostToolUse": [
                {
                    "matcher": "*",
                    "hooks": [
                        {
                            "type": "command",
                            "command": f"{shlex.quote(hook_py_for_s1)} -P ./scripts/pact-hook.py --event PostToolUse",
                        }
                    ],
                }
            ],
            "Stop": [
                {"type": "command", "command": f"{shlex.quote(hook_py_for_s1)} -P ./scripts/pact-hook.py --event Stop"}
            ],
        }
    }
    try:
        hooks_path.write_text(json.dumps(s1_hooks) + "\n", encoding="utf-8")
        seen_hook_state_roots: list[object] = []
        orig_validate_ev = cli._validate_antigravity_event_handlers

        def _spy_validate_ev(*args: object, **kwargs: object) -> str | None:
            seen_hook_state_roots.append(kwargs.get("state_root"))
            return orig_validate_ev(*args, **kwargs)  # type: ignore[arg-type]

        with monkeypatch.context() as mp_s1:
            mp_s1.setenv("PACT_HOME", "/usr")
            mp_s1.setattr(cli, "_validate_antigravity_event_handlers", _spy_validate_ev)
            rc_s1 = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            doc_s1 = json.loads(capsys.readouterr().out)
        assert rc_s1 == cli.EXIT_OK, doc_s1["errors"]
        assert doc_s1["errors"] == []
        assert len(seen_hook_state_roots) == 6
        assert all(sr == state for sr in seen_hook_state_roots), seen_hook_state_roots

        # Reverse direction: pact-config.json pins stateRoot="/usr" while ambient PACT_HOME=state.
        rev_cfg = json.loads(orig_cfg_text)
        rev_cfg["stateRoot"] = "/usr"
        cfg_path.write_text(json.dumps(rev_cfg, indent=2) + "\n", encoding="utf-8")
        rev_seen_roots: list[object] = []

        def _spy_rev_ev(*args: object, **kwargs: object) -> str | None:
            rev_seen_roots.append(kwargs.get("state_root"))
            return orig_validate_ev(*args, **kwargs)  # type: ignore[arg-type]

        with monkeypatch.context() as mp_s1_rev:
            mp_s1_rev.setattr(cli, "_validate_antigravity_event_handlers", _spy_rev_ev)
            rev_payload, _ = cli._doctor_antigravity_plugin_with_paths(
                state,
                env=os.environ,
                explicit_state_root=False,
            )
        assert len(rev_seen_roots) == 6
        assert all(sr == Path("/usr") for sr in rev_seen_roots), rev_seen_roots
        if has_root_usr_py3 and not cli._is_trusted_parent_alias(
            sys_py3.parent, Path(os.path.abspath(sys.executable)).parent
        ):
            assert any(
                err.startswith("antigravity_hooks_invalid:") and "untrusted hook command:" in err
                for err in rev_payload["errors"]
            ), rev_payload["errors"]
    finally:
        cfg_path.write_text(orig_cfg_text, encoding="utf-8")
        hooks_path.write_text(orig_hooks_text, encoding="utf-8")


def test_r34_n1_doctor_validates_direct_hook_shim_exec_and_path_python3(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R34-N1: direct-shim hooks.json (`./scripts/pact-hook.py --event <Event>`) enforces O_NOFOLLOW execute permission and validates `python3` on PATH."""
    import stat as _stat

    _, _, _, res, _ = _setup_antigravity_doctor_sandbox(tmp_path, monkeypatch, include_mcp=False)
    plugin_dir: Path = res.plugin_dir  # type: ignore[attr-defined]
    hooks_path = plugin_dir / "hooks.json"
    orig_hooks_text = hooks_path.read_text(encoding="utf-8")
    shim_path = plugin_dir / "scripts" / "pact-hook.py"
    orig_shim_mode = _stat.S_IMODE(shim_path.stat().st_mode)

    untrusted_py_dir = tmp_path / "untrusted-bin"
    untrusted_py_dir.mkdir()
    untrusted_py = untrusted_py_dir / "python3"
    untrusted_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    untrusted_py.chmod(0o755)

    direct_hooks = json.loads(orig_hooks_text)
    direct_hooks["pact-harness"]["PostInvocation"] = [
        {"type": "command", "command": "./scripts/pact-hook.py --event PostInvocation"}
    ]
    try:
        hooks_path.write_text(json.dumps(direct_hooks) + "\n", encoding="utf-8")

        # (a) 0o644 non-executable direct shim fails doctor with clear execute-permission message
        shim_path.chmod(0o644)
        rc_noexec = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        doc_noexec = json.loads(capsys.readouterr().out)
        assert rc_noexec == cli.EXIT_PROBLEM, doc_noexec
        assert any(
            err.startswith("antigravity_hooks_invalid:")
            and "direct hook shim scripts/pact-hook.py is not executable" in err
            for err in doc_noexec["errors"]
        ), doc_noexec["errors"]

        # (b) 0o755 direct shim with untrusted `python3` on PATH fails doctor with hook wording
        shim_path.chmod(0o755)
        with monkeypatch.context() as mp_n1_bad:
            mp_n1_bad.setenv("PATH", str(untrusted_py_dir))
            rc_bad_path = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            doc_bad_path = json.loads(capsys.readouterr().out)
        assert rc_bad_path == cli.EXIT_PROBLEM, doc_bad_path
        assert any(
            err.startswith("antigravity_hooks_invalid:")
            and "untrusted hook command:" in err
            and "MCP command" not in err
            for err in doc_bad_path["errors"]
        ), doc_bad_path["errors"]

        # (c) 0o755 direct shim with empty PATH (missing python3) fails doctor
        with monkeypatch.context() as mp_n1_empty:
            mp_n1_empty.setenv("PATH", "")
            rc_empty_path = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            doc_empty_path = json.loads(capsys.readouterr().out)
        assert rc_empty_path == cli.EXIT_PROBLEM, doc_empty_path
        assert any(
            err.startswith("antigravity_hooks_invalid:")
            and "python3 not found on PATH" in err
            for err in doc_empty_path["errors"]
        ), doc_empty_path["errors"]

        # (d) 0o755 direct shim with trusted `python3` on PATH passes doctor
        rc_direct_ok = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        doc_direct_ok = json.loads(capsys.readouterr().out)
        assert rc_direct_ok == cli.EXIT_OK, doc_direct_ok["errors"]
        assert doc_direct_ok["errors"] == []
    finally:
        shim_path.chmod(orig_shim_mode)
        hooks_path.write_text(orig_hooks_text, encoding="utf-8")


def test_r24_c_n2_direct_parser_antigravity_hook_preserves_repeated_flags(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R24-C-N2: direct build_parser().parse_args() + args.func(args) preserves repeated flags and sticky blank --config errors matching cli.main()."""
    valid_off = tmp_path / "valid-off-config.json"
    valid_off.write_text(json.dumps({"mode": "off", "enforceGates": []}) + "\n", encoding="utf-8")

    parser = cli.build_parser()
    parsed = parser.parse_args(
        ["antigravity", "hook", "--config", "", "--config", str(valid_off), "--event", "PreToolUse"]
    )
    assert parsed.config == str(valid_off)
    assert parsed.event == "PreToolUse"

    pretool_payload = json.dumps(
        {"hookEventName": "PreToolUse", "toolName": "run_command", "toolInput": {"command": "git commit -m x"}}
    )
    monkeypatch.setattr(cli.sys, "stdin", io.StringIO(pretool_payload))
    code = parsed.func(parsed)
    out = capsys.readouterr().out
    assert code == cli.EXIT_OK
    decision_payload = json.loads(out)
    assert decision_payload["decision"] == "deny", decision_payload

    # Second parse on the same parser does not share recorded argv state and allows mode="off"
    parsed_clean = parser.parse_args(
        ["antigravity", "hook", "--config", str(valid_off), "--event", "PreToolUse"]
    )
    monkeypatch.setattr(cli.sys, "stdin", io.StringIO(pretool_payload))
    code_clean = parsed_clean.func(parsed_clean)
    out_clean = capsys.readouterr().out
    assert code_clean == cli.EXIT_OK
    assert json.loads(out_clean)["decision"] == "allow"


def test_r35_n1_probe_antigravity_mcp_server_skips_deeply_nested_stdout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R35-N1: _probe_antigravity_mcp_server skips deeply nested JSON stdout lines without raising RecursionError."""
    probe_dir = tmp_path / "r35-n1-probe-plugin"
    probe_dir.mkdir()
    probe_state = tmp_path / "r35-n1-probe-state"
    probe_state.mkdir()
    deep_line = "[" * 10000 + "1" + "]" * 10000
    init_line = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"serverInfo": {"name": "pact"}}})
    tools_line = json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"tools": [{"name": "pact_status"}]}})

    probe_args = ["-P", "-m", "pact_harness", "mcp", "serve", "--adapter", "antigravity"]
    probe_run_calls = 0

    with monkeypatch.context() as mp_probe:
        # (a) Standalone deeply nested stdout line returns structured ok=False result (no RecursionError).
        def _run_only_deep(*a: object, **kw: object) -> subprocess.CompletedProcess[str]:
            nonlocal probe_run_calls
            probe_run_calls += 1
            return subprocess.CompletedProcess(
                args=[], returncode=0, stdout=deep_line + "\n", stderr=""
            )

        mp_probe.setattr(cli.subprocess, "run", _run_only_deep)
        res_only_deep = cli._probe_antigravity_mcp_server(
            sys.executable,
            probe_args,
            {},
            cwd=str(probe_dir),
            base_env=os.environ,
            plugin_dir=probe_dir,
            state_root=probe_state,
        )
        assert probe_run_calls == 1
        assert res_only_deep["ok"] is False, res_only_deep
        assert res_only_deep["initialized"] is False, res_only_deep
        assert res_only_deep["tools"] == [], res_only_deep
        assert "refused unsafe" not in str(res_only_deep.get("error", "")), res_only_deep

        # (b) Deeply nested stdout line ahead of valid JSON-RPC lines is cleanly skipped.
        def _run_skip_deep(*a: object, **kw: object) -> subprocess.CompletedProcess[str]:
            nonlocal probe_run_calls
            probe_run_calls += 1
            return subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout=f"{deep_line}\n{init_line}\n{tools_line}\n",
                stderr="",
            )

        mp_probe.setattr(cli.subprocess, "run", _run_skip_deep)
        res_skip_deep = cli._probe_antigravity_mcp_server(
            sys.executable,
            probe_args,
            {},
            cwd=str(probe_dir),
            base_env=os.environ,
            plugin_dir=probe_dir,
            state_root=probe_state,
        )
        assert probe_run_calls == 2
        assert res_skip_deep["ok"] is True, res_skip_deep
        assert res_skip_deep["initialized"] is True, res_skip_deep
        assert res_skip_deep["tools"] == ["pact_status"], res_skip_deep

        # (c) R91-SEC-B2 / R91-SEC-B1 / R91-SEC-S1: direct _probe_antigravity_mcp_server()
        #     refuses untrusted ANTIGRAVITY_PLUGIN_ROOT (wrong dir, leaf symlink, ancestor symlink)
        #     and unsafe PACT_HOME/CLAUDE_CONFIG_DIR (relative, '..', symlink, trailing-space
        #     smuggling, NBSP, explicit empty) BEFORE spawning subprocess.run.
        other_plug = tmp_path / "r91-probe-other-plugin"
        other_plug.mkdir()
        sym_probe_plug = tmp_path / "r91-probe-sym-plugin"
        sym_probe_plug.symlink_to(probe_dir, target_is_directory=True)
        sym_probe_parent = tmp_path / "r91-probe-sym-parent"
        sym_probe_parent.symlink_to(probe_dir.parent, target_is_directory=True)
        sym_probe_state = tmp_path / "r91-probe-sym-state"
        sym_probe_state.symlink_to(probe_state, target_is_directory=True)
        sym_probe_trailing = tmp_path / "r95-probe-sym-state "
        sym_probe_trailing.symlink_to(probe_state, target_is_directory=True)
        unsafe_probe_envs: list[tuple[str, dict[str, str]]] = [
            ("wrong_plugin_root", {"ANTIGRAVITY_PLUGIN_ROOT": str(other_plug)}),
            ("leaf_symlink_plugin_root", {"ANTIGRAVITY_PLUGIN_ROOT": str(sym_probe_plug)}),
            (
                "ancestor_symlink_plugin_root",
                {"ANTIGRAVITY_PLUGIN_ROOT": str(sym_probe_parent / probe_dir.name)},
            ),
            ("relative_pact_home", {"PACT_HOME": "relative-state"}),
            ("dotdot_claude_cfg", {"CLAUDE_CONFIG_DIR": f"{probe_state}/../{probe_state.name}"}),
            ("symlink_pact_home", {"PACT_HOME": str(sym_probe_state)}),
            ("trailing_space_leaf_symlink", {"PACT_HOME": str(sym_probe_trailing)}),
            ("trailing_nbsp", {"CLAUDE_CONFIG_DIR": f"{probe_state}\u00a0"}),
            ("pure_nbsp", {"PACT_HOME": "\u00a0"}),
            ("explicit_empty", {"PACT_HOME": ""}),
        ]
        for env_lbl, bad_env in unsafe_probe_envs:
            res_refused = cli._probe_antigravity_mcp_server(
                sys.executable,
                probe_args,
                bad_env,
                cwd=str(probe_dir),
                base_env=os.environ,
                plugin_dir=probe_dir,
                state_root=probe_state,
            )
            assert res_refused["ok"] is False, (env_lbl, res_refused)
            assert "refused unsafe MCP env" in str(res_refused.get("error", "")), (
                env_lbl,
                res_refused,
            )
            if env_lbl == "pure_nbsp":
                assert "non-ASCII-space whitespace" in str(res_refused.get("error", "")), (
                    env_lbl,
                    res_refused,
                )
        assert probe_run_calls == 2, f"unsafe MCP env spawned subprocess: {probe_run_calls}"

        # (d) COLD-R112-S3: >4300-digit integer stdout line raises plain ValueError (not JSONDecodeError)
        #     in json.loads(); _probe_antigravity_mcp_server skips it cleanly without crashing.
        big_int_line = "9" * 4301

        def _run_only_big_int(*a: object, **kw: object) -> subprocess.CompletedProcess[str]:
            nonlocal probe_run_calls
            probe_run_calls += 1
            return subprocess.CompletedProcess(
                args=[], returncode=0, stdout=big_int_line + "\n", stderr=""
            )

        mp_probe.setattr(cli.subprocess, "run", _run_only_big_int)
        res_only_big = cli._probe_antigravity_mcp_server(
            sys.executable,
            probe_args,
            {},
            cwd=str(probe_dir),
            base_env=os.environ,
            plugin_dir=probe_dir,
            state_root=probe_state,
        )
        assert probe_run_calls == 3
        assert res_only_big["ok"] is False, res_only_big
        assert res_only_big["initialized"] is False, res_only_big
        assert res_only_big["tools"] == [], res_only_big

        def _run_skip_big_int(*a: object, **kw: object) -> subprocess.CompletedProcess[str]:
            nonlocal probe_run_calls
            probe_run_calls += 1
            return subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout=f"{big_int_line}\n{init_line}\n{tools_line}\n",
                stderr="",
            )

        mp_probe.setattr(cli.subprocess, "run", _run_skip_big_int)
        res_skip_big = cli._probe_antigravity_mcp_server(
            sys.executable,
            probe_args,
            {},
            cwd=str(probe_dir),
            base_env=os.environ,
            plugin_dir=probe_dir,
            state_root=probe_state,
        )
        assert probe_run_calls == 4
        assert res_skip_big["ok"] is True, res_skip_big
        assert res_skip_big["initialized"] is True, res_skip_big
        assert res_skip_big["tools"] == ["pact_status"], res_skip_big

        # (e) Proactive cli.py JSONDecodeError -> (ValueError, RecursionError) sweep on >4300-digit ints
        from datetime import datetime as _dt_r112, timezone as _tz_r112

        big_ledger = tmp_path / "r112-wake-ledger.jsonl"
        big_ledger.write_text(
            f"{big_int_line}\n"
            + json.dumps({"to": "worker-a", "at": "2026-01-01T00:00:00Z", "messageId": "m1"})
            + "\n",
            encoding="utf-8",
        )
        ledger_info = cli._read_wake_ledger_file(
            big_ledger, _dt_r112(2026, 1, 1, 0, 1, 0, tzinfo=_tz_r112.utc), "team-r112"
        )
        assert ledger_info["entries"] == 1

        bad_schema_dir = tmp_path / "r112-schemas"
        bad_schema_dir.mkdir()
        (bad_schema_dir / "event.v1.json").write_text(big_int_line, encoding="utf-8")
        (bad_schema_dir / "directive.v1.json").write_text(
            '{"$id":"pact.directive.v1"}', encoding="utf-8"
        )
        mp_probe.setattr(cli, "_SCHEMA_DIR", bad_schema_dir)
        schema_probs = cli._schema_problems()
        assert any("contract schema unreadable" in p for p in schema_probs), schema_probs

        mp_probe.setattr(sys, "stdin", io.StringIO(big_int_line))
        assert cli.main(["event", "--adapter", "antigravity"]) == cli.EXIT_PROBLEM
        mp_probe.setattr(sys, "stdin", io.StringIO(big_int_line))
        assert cli.main(["hook", "git_commit_check", "--adapter", "antigravity"]) == cli.EXIT_PROBLEM


def _write_ready_dsh_activation(state: Path) -> None:
    """Write mounted-host DSH activation evidence required by fail-closed readiness (PR #69)."""
    from pact_harness.adapters.dsh import DshAdapter

    directory = state / "pact-harness"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "dsh-activation.json").write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "mode": "shadow",
                "enforceGates": ["merge_guard_pre", "git_commit_check"],
                "gates": {},
                "tools": {
                    "capturedAt": "2026-12-02T00:00:00Z",
                    "scope": "agent",
                    "names": list(DshAdapter.required_agent_tools),
                },
                "services": {"agentTeams": True, "subagents": True, "tools": True},
            }
        ),
        encoding="utf-8",
    )


def _setup_r45_state_root_sandbox(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Path, Path, Path, Path, Any]:
    """Build an isolated pinned Antigravity install with symlinked dotfiles for R45/R46/R75 doctor tests."""
    from pact_harness.install.antigravity import install_antigravity
    from pact_harness.paths import resolve_plugin_root

    home = tmp_path / "home-r45"
    dotfiles_claude = tmp_path / "dotfiles-claude"
    dotfiles_pact = tmp_path / "dotfiles-pact"
    pinned_state = tmp_path / "pinned-state-r45"
    agy_cfg = tmp_path / "agy-cfg-r45"
    for directory in (home, dotfiles_claude, dotfiles_pact, pinned_state, agy_cfg):
        directory.mkdir()
    (home / ".claude").symlink_to(dotfiles_claude, target_is_directory=True)
    (home / ".pact").symlink_to(dotfiles_pact, target_is_directory=True)
    sym_pact_home = tmp_path / "sym-pact-home-r45"
    sym_pact_home.symlink_to(dotfiles_pact, target_is_directory=True)

    for var in list(os.environ):
        if var == "PACT_GH":
            continue
        if var.startswith(("AGY_", "ANTIGRAVITY_", "DSH_", "CLAUDE_", "KIMI_", "PACT_")):
            monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ANTIGRAVITY_CONFIG_DIR", str(agy_cfg))
    monkeypatch.setenv("PACT_ANTIGRAVITY_WARM", "0")

    source_plugin = resolve_plugin_root()
    assert source_plugin is not None
    res = install_antigravity(
        source_plugin,
        antigravity_home=agy_cfg,
        state_root=pinned_state,
        include_skills=False,
        include_mcp=True,
    )
    return home, pinned_state, agy_cfg, sym_pact_home, res


def test_r45_c_b2_s1_s2_n1_doctor_install_state_root_precedence_and_non_agy_symlinks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R45-C-B2 / R45-C-S1 / R45-C-S2 / R45-C-N1: pinned stateRoot precedence, non-Antigravity symlink/schema parity, scoped ambient PACT_HOME validation, relative --state-root rejection, and accurate state-contract error attribution."""
    from pact_harness.errors import PactHarnessError

    home, pinned_state, agy_cfg, sym_pact_home, res = _setup_r45_state_root_sandbox(
        tmp_path, monkeypatch
    )

    # 1) R45-C-B2: Global Antigravity install with valid pinned stateRoot passes BOTH
    #    `pact doctor --adapter antigravity --json` (exit 0) AND live `scripts/pact-hook.py`
    #    even when ambient PACT_HOME is relative/symlink or ~/.pact is a dotfiles symlink.
    src_root = str(Path(__file__).resolve().parents[1] / "src")
    pre_frame = json.dumps(
        {
            "hookEventName": "PreToolUse",
            "conversationId": "conv-r45-b2",
            "rootConversationId": "conv-r45-b2",
            "cwd": str(tmp_path),
            "workspacePaths": [str(tmp_path)],
            "toolCall": {
                "id": "call-r45-1",
                "name": "read_file",
                "args": {"Path": str(tmp_path / "README.md")},
            },
        }
    )
    for label, ph_val in (
        ("rel_pact_home", "rel-pact"),
        ("sym_pact_home", str(sym_pact_home)),
        ("symlink_dot_pact", None),
    ):
        with monkeypatch.context() as mp_doc:
            if ph_val is None:
                mp_doc.delenv("PACT_HOME", raising=False)
            else:
                mp_doc.setenv("PACT_HOME", ph_val)
            rc_ag = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            cap_ag = capsys.readouterr()
        assert rc_ag == cli.EXIT_OK, (label, cap_ag)
        doc_ag = json.loads(cap_ag.out)
        assert doc_ag["errors"] == [], (label, doc_ag["errors"])
        assert doc_ag["state_root"] == {
            "path": str(pinned_state),
            "source": "pact-config.json",
        }, (label, doc_ag["state_root"])
        assert doc_ag["antigravity_plugin"]["effective_state_root"] == str(pinned_state)
        assert doc_ag["antigravity_plugin"]["mcp_probe"]["ok"] is True

        hook_env = {
            "HOME": str(home),
            "PATH": os.environ.get("PATH", ""),
            "PYTHONPATH": src_root,
            "PACT_ANTIGRAVITY_WARM": "0",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        if ph_val is not None:
            hook_env["PACT_HOME"] = ph_val
        hook_proc = subprocess.run(
            [sys.executable, "-P", "./scripts/pact-hook.py", "--event", "PreToolUse"],
            input=pre_frame,
            cwd=str(res.plugin_dir),
            env=hook_env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert hook_proc.returncode == 0, (label, hook_proc.stderr)
        hook_out = json.loads(hook_proc.stdout)
        assert hook_out.get("decision") != "deny", (label, hook_out)

    # 2) R45-C-B2: Non-Antigravity adapters tolerate symlinked ~/.claude and ~/.pact
    #    and NEVER emit the Antigravity-specific "antigravity_plugin" key (full or early error).
    #    PR #69 readiness fails closed for DSH without mounted-host evidence; seed it through
    #    the symlinked ~/.pact state root so DSH doctor exercises both symlink tolerance and
    #    the ready path.
    _write_ready_dsh_activation(home / ".pact")
    for non_ag_adapter in ("claude-code", "dsh"):
        with monkeypatch.context() as mp_non:
            mp_non.delenv("PACT_HOME", raising=False)
            mp_non.delenv("ANTIGRAVITY_CONFIG_DIR", raising=False)
            rc_non = cli.main(["doctor", "--adapter", non_ag_adapter, "--json"])
            cap_non = capsys.readouterr()
        assert rc_non == cli.EXIT_OK, (non_ag_adapter, cap_non)
        doc_non = json.loads(cap_non.out)
        assert doc_non["errors"] == [], (non_ag_adapter, doc_non["errors"])
        assert "antigravity_plugin" not in doc_non, (non_ag_adapter, doc_non.keys())

        with monkeypatch.context() as mp_early:
            mp_early.delenv("PACT_HOME", raising=False)
            rc_early = cli.main(
                ["doctor", "--adapter", non_ag_adapter, "--state-root", "", "--json"]
            )
            cap_early = capsys.readouterr()
        assert rc_early == cli.EXIT_PROBLEM, (non_ag_adapter, cap_early)
        doc_early = json.loads(cap_early.out)
        assert "antigravity_plugin" not in doc_early, (non_ag_adapter, doc_early.keys())

    # 3) R45-C-S1: Workspace install without --venv AND global reinstall of a pinned-stateRoot
    #    plugin succeed even when ambient PACT_HOME is relative or a symlink; fresh unpinned
    #    global install and workspace --venv without --state-root still fail closed.
    ws_dir = tmp_path / "ws-r45-s1"
    ws_dir.mkdir()
    for bad_ph_label, bad_ph in (("rel", "rel-pact"), ("sym", str(sym_pact_home))):
        with monkeypatch.context() as mp_s1:
            mp_s1.setenv("PACT_HOME", bad_ph)
            rc_ws = cli.main(
                [
                    "install",
                    "antigravity",
                    "--scope",
                    "workspace",
                    "--target",
                    str(ws_dir),
                    "--no-skills",
                    "--no-mcp",
                    "--json",
                ]
            )
            cap_ws = capsys.readouterr()
            assert rc_ws == cli.EXIT_OK, (bad_ph_label, cap_ws)

            rc_reinstall = cli.main(
                [
                    "install",
                    "antigravity",
                    "--scope",
                    "global",
                    "--antigravity-home",
                    str(agy_cfg),
                    "--no-skills",
                    "--json",
                ]
            )
            cap_reinstall = capsys.readouterr()
            assert rc_reinstall == cli.EXIT_OK, (bad_ph_label, cap_reinstall)
            re_cfg = json.loads(
                (res.plugin_dir / "pact-config.json").read_text(encoding="utf-8")
            )
            assert re_cfg["stateRoot"] == str(pinned_state)

            fresh_agy = tmp_path / f"fresh-agy-{bad_ph_label}"
            fresh_agy.mkdir()
            rc_fresh = cli.main(
                [
                    "install",
                    "antigravity",
                    "--scope",
                    "global",
                    "--antigravity-home",
                    str(fresh_agy),
                    "--no-skills",
                    "--no-mcp",
                ]
            )
            cap_fresh = capsys.readouterr()
            assert rc_fresh == cli.EXIT_PROBLEM, (bad_ph_label, cap_fresh)
            assert not (fresh_agy / "plugins").exists()

            ws_venv_fail = tmp_path / f"ws-venv-fail-{bad_ph_label}"
            ws_venv_fail.mkdir()
            rc_ws_venv = cli.main(
                [
                    "install",
                    "antigravity",
                    "--scope",
                    "workspace",
                    "--target",
                    str(ws_venv_fail),
                    "--venv",
                    "--no-skills",
                    "--no-mcp",
                ]
            )
            cap_ws_venv = capsys.readouterr()
            assert rc_ws_venv == cli.EXIT_PROBLEM, (bad_ph_label, cap_ws_venv)
            assert not (ws_venv_fail / ".agents").exists()

    # 4) R45-C-N1: `pact install antigravity --state-root custom-state` rejects relative
    #    --state-root uniformly with `pact doctor --adapter antigravity --state-root custom-state`,
    #    while `~/custom-state` under absolute HOME is accepted.
    rel_agy = tmp_path / "rel-sr-agy"
    rel_agy.mkdir()
    monkeypatch.chdir(tmp_path)
    rc_inst_rel = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(rel_agy),
            "--state-root",
            "custom-state",
            "--no-skills",
            "--no-mcp",
        ]
    )
    cap_inst_rel = capsys.readouterr()
    assert rc_inst_rel == cli.EXIT_PROBLEM, cap_inst_rel
    assert "absolute" in cap_inst_rel.err.lower(), cap_inst_rel.err
    assert not (rel_agy / "plugins").exists()

    rc_doc_rel = cli.main(
        ["doctor", "--adapter", "antigravity", "--state-root", "custom-state", "--json"]
    )
    cap_doc_rel = capsys.readouterr()
    assert rc_doc_rel == cli.EXIT_PROBLEM, cap_doc_rel
    doc_rel = json.loads(cap_doc_rel.out)
    assert any(
        err.startswith("invalid_state_root:") and "absolute" in err
        for err in doc_rel["errors"]
    ), doc_rel["errors"]

    tilde_agy = tmp_path / "tilde-sr-agy"
    tilde_agy.mkdir()
    rc_tilde = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(tilde_agy),
            "--state-root",
            "~/custom-state-r45",
            "--no-skills",
            "--no-mcp",
            "--json",
        ]
    )
    cap_tilde = capsys.readouterr()
    assert rc_tilde == cli.EXIT_OK, cap_tilde
    tilde_out = json.loads(cap_tilde.out)
    assert tilde_out["state_root"] == str(home / "custom-state-r45")

    # 5) R45-C-S2: contract_payload() / contract_problems() PactHarnessError is reported
    #    as state_contract_error: (NEVER mislabeled antigravity_home_invalid:) with no retry.
    from pact_harness import state_contract as sc_mod

    for test_adapter, target_attr in (
        ("antigravity", "contract_payload"),
        ("dsh", "contract_problems"),
    ):
        calls: list[int] = []

        def _boom_contract(*a: object, **kw: object) -> object:
            calls.append(1)
            raise PactHarnessError("contract-boom-r45")

        with monkeypatch.context() as mp_sc:
            mp_sc.setattr(sc_mod, target_attr, _boom_contract)
            rc_sc = cli.main(["doctor", "--adapter", test_adapter, "--json"])
            cap_sc = capsys.readouterr()
        assert rc_sc == cli.EXIT_PROBLEM, (test_adapter, target_attr, cap_sc)
        doc_sc = json.loads(cap_sc.out)
        assert calls == [1], (test_adapter, target_attr, calls)
        assert any(
            err == "state_contract_error: contract-boom-r45" for err in doc_sc["errors"]
        ), (test_adapter, target_attr, doc_sc["errors"])
        assert not any(
            err.startswith("antigravity_home_invalid:") for err in doc_sc["errors"]
        ), (test_adapter, target_attr, doc_sc["errors"])


def test_r46_doctor_and_install_reject_regular_file_and_enotdir_state_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """MIN-R46-02 / R46-N1 / NIT-R47-01: Regular-file state root is rejected across unpinned PACT_HOME, doctor --state-root, pinned pact-config.json stateRoot, and <regfile>/child ENOTDIR fails preflight before ensure_venv()."""
    _home, pinned_state, _agy_cfg, _sym_pact_home, res = _setup_r45_state_root_sandbox(
        tmp_path, monkeypatch
    )
    reg_file = tmp_path / "regular-state-file-r46"
    reg_file.write_text("not a directory\n", encoding="utf-8")
    empty_agy_r46 = tmp_path / "empty-agy-r46"
    empty_agy_r46.mkdir()

    # (a) Unpinned regular-file PACT_HOME on fresh install and doctor
    with monkeypatch.context() as mp_rf:
        mp_rf.setenv("PACT_HOME", str(reg_file))
        mp_rf.setenv("ANTIGRAVITY_CONFIG_DIR", str(empty_agy_r46))
        rc_rf_inst = cli.main(
            [
                "install",
                "antigravity",
                "--scope",
                "global",
                "--antigravity-home",
                str(empty_agy_r46),
                "--no-skills",
                "--no-mcp",
            ]
        )
        cap_rf_inst = capsys.readouterr()
        assert rc_rf_inst == cli.EXIT_PROBLEM, cap_rf_inst
        assert "not a directory" in cap_rf_inst.err.lower(), cap_rf_inst.err
        assert not (empty_agy_r46 / "plugins").exists()

        rc_rf_doc = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        cap_rf_doc = capsys.readouterr()
        assert rc_rf_doc == cli.EXIT_PROBLEM, cap_rf_doc
        doc_rf = json.loads(cap_rf_doc.out)
        assert any(
            err.startswith("invalid_state_root:") and "not a directory" in err
            for err in doc_rf["errors"]
        ), doc_rf["errors"]

    # (b) Regular-file --state-root on doctor
    rc_cli_rf = cli.main(
        ["doctor", "--adapter", "antigravity", "--state-root", str(reg_file), "--json"]
    )
    cap_cli_rf = capsys.readouterr()
    assert rc_cli_rf == cli.EXIT_PROBLEM, cap_cli_rf
    doc_cli_rf = json.loads(cap_cli_rf.out)
    assert any(
        err.startswith("invalid_state_root:") and "not a directory" in err
        for err in doc_cli_rf["errors"]
    ), doc_cli_rf["errors"]

    # (c) Regular-file pinned stateRoot in pact-config.json on doctor (not adopted)
    cfg_path_r46 = res.plugin_dir / "pact-config.json"
    orig_cfg_r46 = cfg_path_r46.read_text(encoding="utf-8")
    try:
        bad_file_cfg = json.loads(orig_cfg_r46)
        bad_file_cfg["stateRoot"] = str(reg_file)
        cfg_path_r46.write_text(json.dumps(bad_file_cfg, indent=2) + "\n", encoding="utf-8")
        with monkeypatch.context() as mp_cfg_rf:
            mp_cfg_rf.setenv("PACT_HOME", str(pinned_state))
            rc_cfg_rf = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            cap_cfg_rf = capsys.readouterr()
        assert rc_cfg_rf == cli.EXIT_PROBLEM, cap_cfg_rf
        doc_cfg_rf = json.loads(cap_cfg_rf.out)
        assert any(
            err.startswith("antigravity_config_invalid:") and "not a directory" in err
            for err in doc_cfg_rf["errors"]
        ), doc_cfg_rf["errors"]
        assert doc_cfg_rf["antigravity_plugin"]["config_state_root"] is None
        assert doc_cfg_rf["antigravity_plugin"]["effective_state_root"] != str(reg_file)
    finally:
        cfg_path_r46.write_text(orig_cfg_r46, encoding="utf-8")

    # (d) R46-N1 / NIT-R47-01: <regfile>/child (ENOTDIR) fails pre-flight on
    #     `pact install --state-root --venv` BEFORE ensure_venv is ever invoked.
    from pact_harness.install import venv as venv_mod

    enotdir_agy = tmp_path / "enotdir-agy-r46"
    enotdir_agy.mkdir()
    ensure_venv_calls: list[tuple[tuple[object, ...], dict[str, object]]] = []
    orig_ensure_venv = venv_mod.ensure_venv

    def _spy_ensure_venv(*args: object, **kwargs: object) -> object:
        ensure_venv_calls.append((args, kwargs))
        return orig_ensure_venv(*args, **kwargs)

    with monkeypatch.context() as mp_enotdir:
        mp_enotdir.setattr(venv_mod, "ensure_venv", _spy_ensure_venv)
        rc_enotdir = cli.main(
            [
                "install",
                "antigravity",
                "--antigravity-home",
                str(enotdir_agy),
                "--state-root",
                str(reg_file / "child"),
                "--venv",
                "--no-skills",
                "--no-mcp",
            ]
        )
        cap_enotdir = capsys.readouterr()
    assert rc_enotdir == cli.EXIT_PROBLEM, cap_enotdir
    assert ensure_venv_calls == [], f"ensure_venv should not run on ENOTDIR preflight: {ensure_venv_calls}"
    assert "venv creation failed" not in cap_enotdir.err.lower(), cap_enotdir.err
    assert "Traceback" not in cap_enotdir.err
    assert cap_enotdir.err.startswith("pact: "), cap_enotdir.err
    assert not (enotdir_agy / "plugins").exists()

    # (e) R100-SEC-B1: CWD-join control/whitespace re-validation in _validate_antigravity_cli_path
    #     plus sanitized path interpolation for --state-root, default stateRoot, and parity matrix.
    from pact_harness import cli_antigravity as cli_ag_b1
    from pact_harness.paths import StateRoot as StateRootB1

    ansi_cwd = tmp_path / "cwd-\x1b[31mFAKE\x1b[0m-dir"
    ansi_cwd.mkdir()
    with monkeypatch.context() as mp_b1_cwd:
        mp_b1_cwd.chdir(ansi_cwd)
        mp_b1_cwd.delenv("PACT_PLUGIN_ROOT", raising=False)
        rc_b1_flag = cli.main(
            [
                "install",
                "antigravity",
                "--antigravity-home",
                str(empty_agy_r46),
                "--plugin-root",
                "./missing",
                "--no-skills",
                "--no-mcp",
            ]
        )
        cap_b1_flag = capsys.readouterr()
        assert rc_b1_flag == cli.EXIT_PROBLEM, cap_b1_flag
        assert "resolved path must not contain" in cap_b1_flag.err, cap_b1_flag.err
        assert "\x1b" not in cap_b1_flag.err, cap_b1_flag.err

        mp_b1_cwd.setenv("PACT_PLUGIN_ROOT", "./missing")
        rc_b1_env = cli.main(
            [
                "install",
                "antigravity",
                "--antigravity-home",
                str(empty_agy_r46),
                "--no-skills",
                "--no-mcp",
            ]
        )
        cap_b1_env = capsys.readouterr()
        assert rc_b1_env == cli.EXIT_PROBLEM, cap_b1_env
        assert "resolved path must not contain" in cap_b1_env.err, cap_b1_env.err
        assert "\x1b" not in cap_b1_env.err, cap_b1_env.err

    nbsp_cwd = tmp_path / "cwd-\u00a0-dir"
    nbsp_cwd.mkdir()
    with monkeypatch.context() as mp_b1_nbsp:
        mp_b1_nbsp.chdir(nbsp_cwd)
        mp_b1_nbsp.delenv("PACT_PLUGIN_ROOT", raising=False)
        rc_b1_nbsp = cli.main(
            [
                "install",
                "antigravity",
                "--antigravity-home",
                str(empty_agy_r46),
                "--plugin-root",
                "./missing",
                "--no-skills",
                "--no-mcp",
            ]
        )
        cap_b1_nbsp = capsys.readouterr()
        assert rc_b1_nbsp == cli.EXIT_PROBLEM, cap_b1_nbsp
        assert "non-ASCII-space whitespace" in cap_b1_nbsp.err, cap_b1_nbsp.err
        assert "\u00a0" not in cap_b1_nbsp.err, cap_b1_nbsp.err

    # Regular-file --state-root (:4538) and default stateRoot (:4650) with \u200b/\ufeff stripped
    zw_reg_file = tmp_path / "sr-\u200b-\ufeff-file"
    zw_reg_file.write_text("not a dir\n", encoding="utf-8")
    rc_zw_sr = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(empty_agy_r46),
            "--state-root",
            str(zw_reg_file),
            "--no-skills",
            "--no-mcp",
        ]
    )
    cap_zw_sr = capsys.readouterr()
    assert rc_zw_sr == cli.EXIT_PROBLEM, cap_zw_sr
    assert "exists and is not a directory" in cap_zw_sr.err, cap_zw_sr.err
    assert "\u200b" not in cap_zw_sr.err and "\ufeff" not in cap_zw_sr.err, cap_zw_sr.err

    with monkeypatch.context() as mp_zw_def:
        mp_zw_def.delenv("PACT_HOME", raising=False)
        mp_zw_def.setattr(
            cli_ag_b1,
            "_resolve_validated_state_root",
            lambda _adapter, env=None: (
                StateRootB1(path=zw_reg_file, source="default"),
                None,
                str(zw_reg_file),
                "default",
            ),
        )
        mp_zw_def.setattr(venv_mod, "ensure_venv", _spy_ensure_venv)
        rc_zw_def = cli.main(
            [
                "install",
                "antigravity",
                "--antigravity-home",
                str(empty_agy_r46),
                "--venv",
                "--no-skills",
                "--no-mcp",
            ]
        )
        cap_zw_def = capsys.readouterr()
    assert rc_zw_def == cli.EXIT_PROBLEM, cap_zw_def
    assert "exists and is not a directory" in cap_zw_def.err, cap_zw_def.err
    assert "\u200b" not in cap_zw_def.err and "\ufeff" not in cap_zw_def.err, cap_zw_def.err
    assert ensure_venv_calls == [], ensure_venv_calls

    # Parity matrix errors (:3020/:3022/:3027/:3031) strip \u200b/\ufeff in --json doctor output
    # (R101-TST-B1: assert against decoded JSON payload strings AND raw JSON escapes).
    zw_pm_root = tmp_path / "pm-\u200b-\ufeff-root"
    zw_pm_file = zw_pm_root / "docs" / "conformance" / "antigravity-parity-matrix.json"
    zw_pm_file.parent.mkdir(parents=True)
    for pm_case, pm_content, pm_prefix in (
        ("missing", None, "parity_matrix_load_failed: missing"),
        ("corrupt", "{not-json", "parity_matrix_load_failed: cannot parse"),
        ("non_dict", "[]\n", "parity_matrix_invalid:"),
    ):
        if pm_content is None:
            if zw_pm_file.exists():
                zw_pm_file.unlink()
        else:
            zw_pm_file.write_text(pm_content, encoding="utf-8")
        with monkeypatch.context() as mp_zw_pm:
            mp_zw_pm.setattr(cli, "find_harness_root", lambda *_a, **_kw: zw_pm_root)
            rc_zw_pm = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            cap_zw_pm = capsys.readouterr()
        assert rc_zw_pm == cli.EXIT_PROBLEM, (pm_case, cap_zw_pm)
        assert "\\u200b" not in cap_zw_pm.out and "\\ufeff" not in cap_zw_pm.out, (
            pm_case,
            cap_zw_pm.out,
        )
        doc_zw_pm = json.loads(cap_zw_pm.out)
        assert all("\u200b" not in e and "\ufeff" not in e for e in doc_zw_pm["errors"]), (
            pm_case,
            doc_zw_pm["errors"],
        )
        assert any(
            e.startswith(pm_prefix) and "pm---root" in e for e in doc_zw_pm["errors"]
        ), (
            pm_case,
            doc_zw_pm["errors"],
        )

    # R101-TST-S4: malformed parity matrix policies entry with ANSI/bidi/ZW policy_key
    # is sanitized in decoded doctor JSON errors (cli_antigravity.py:3159).
    zw_pm_file.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "adapter": "antigravity",
                "tier": "T2",
                "policies": {"pol\x1b[31m-\u202e-\u200b-\ufeff-bad": "not-a-dict"},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    with monkeypatch.context() as mp_zw_pol:
        mp_zw_pol.setattr(cli, "find_harness_root", lambda *_a, **_kw: zw_pm_root)
        rc_zw_pol = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        cap_zw_pol = capsys.readouterr()
    assert rc_zw_pol == cli.EXIT_PROBLEM, cap_zw_pol
    for esc_seq in ("\\u001b", "\\u202e", "\\u200b", "\\ufeff"):
        assert esc_seq not in cap_zw_pol.out, (esc_seq, cap_zw_pol.out)
    doc_zw_pol = json.loads(cap_zw_pol.out)
    assert all(
        ch not in e
        for e in doc_zw_pol["errors"]
        for ch in ("\x1b", "\u202e", "\u200b", "\ufeff")
    ), doc_zw_pol["errors"]
    assert any(
        "parity_matrix_invalid: policies.pol----bad must be an object" in e
        for e in doc_zw_pol["errors"]
    ), doc_zw_pol["errors"]

    # R101-SEC-S3 (cli_antigravity.py:3602): parity matrix loaded["tier"] is sanitized and bounded.
    real_root_r101 = paths.find_harness_root()
    assert real_root_r101 is not None
    tier_pm_root = tmp_path / "pm-tier-r101"
    tier_pm_file = tier_pm_root / "docs" / "conformance" / "antigravity-parity-matrix.json"
    tier_pm_file.parent.mkdir(parents=True)
    tier_pm_doc = json.loads(
        (real_root_r101 / "docs" / "conformance" / "antigravity-parity-matrix.json").read_text(
            encoding="utf-8"
        )
    )
    tier_pm_doc["tier"] = "T2\x1b[31m\u200e\u200b" + chr(0xD83D) + "X" * 60
    tier_pm_file.write_text(json.dumps(tier_pm_doc) + "\n", encoding="utf-8")
    (tier_pm_root / "harness").symlink_to(real_root_r101 / "harness", target_is_directory=True)
    (tier_pm_root / "python").symlink_to(real_root_r101 / "python", target_is_directory=True)
    (tier_pm_root / "vendor").symlink_to(real_root_r101 / "vendor", target_is_directory=True)
    tier_payload, tier_problems = cli._validate_antigravity_parity_matrix(
        tier_pm_root, allow_resolve_plugin_root=False
    )
    assert tier_problems == [] and tier_payload is not None, (tier_payload, tier_problems)
    assert len(tier_payload["tier"]) <= 40, tier_payload["tier"]
    assert tier_payload["tier"].startswith("T2\ufffd"), tier_payload["tier"]
    assert all(ch not in tier_payload["tier"] for ch in ("\x1b", "\u200e", "\u200b")), tier_payload["tier"]
    assert all(not (0xD800 <= ord(ch) <= 0xDFFF) for ch in tier_payload["tier"]), tier_payload["tier"]

    # R101-TST-S2: \u200b/\ufeff missing-dir and missing-hooks/hooks.json errors for both
    # --plugin-root and PACT_PLUGIN_ROOT strip invisible chars (cli_antigravity.py:4448/4461/4494/4510).
    zw_pr_missing = tmp_path / "pr-\u200b-\ufeff-missing"
    zw_pr_nohooks = tmp_path / "pr-\u200b-\ufeff-nohooks"
    zw_pr_nohooks.mkdir()
    for pr_via_env in (False, True):
        for pr_candidate, pr_expected_sub, pr_expected_clean in (
            (zw_pr_missing, "is not an existing directory", "pr---missing"),
            (zw_pr_nohooks, "missing hooks/hooks.json", "pr---nohooks"),
        ):
            with monkeypatch.context() as mp_zw_pr:
                cmd_zw_pr = [
                    "install",
                    "antigravity",
                    "--antigravity-home",
                    str(empty_agy_r46),
                    "--no-skills",
                    "--no-mcp",
                ]
                if pr_via_env:
                    mp_zw_pr.setenv("PACT_PLUGIN_ROOT", str(pr_candidate))
                else:
                    mp_zw_pr.delenv("PACT_PLUGIN_ROOT", raising=False)
                    cmd_zw_pr.extend(["--plugin-root", str(pr_candidate)])
                rc_zw_pr = cli.main(cmd_zw_pr)
                cap_zw_pr = capsys.readouterr()
            assert rc_zw_pr == cli.EXIT_PROBLEM, (pr_via_env, pr_candidate, cap_zw_pr)
            assert pr_expected_sub in cap_zw_pr.err and pr_expected_clean in cap_zw_pr.err, (
                pr_via_env,
                cap_zw_pr.err,
            )
            assert "\u200b" not in cap_zw_pr.err and "\ufeff" not in cap_zw_pr.err, (
                pr_via_env,
                cap_zw_pr.err,
            )

    # C26-CAG-02: --plugin-root / PACT_PLUGIN_ROOT traversing a symlink loop (leaf_parts=())
    # fails closed with "cannot be inspected" (NOT "is not an existing directory") on Py3.12 & Py3.14.
    c26_pr_loop_dir = tmp_path / "c26-cag02-pr-eloop"
    c26_pr_loop_dir.mkdir()
    c26_pr_loop_a = c26_pr_loop_dir / "loop-a"
    c26_pr_loop_b = c26_pr_loop_dir / "loop-b"
    c26_pr_loop_a.symlink_to(c26_pr_loop_b)
    c26_pr_loop_b.symlink_to(c26_pr_loop_a)
    c26_pr_loop_candidate = c26_pr_loop_a / "sub"
    for cag02_via_env in (False, True):
        with monkeypatch.context() as mp_cag02:
            cmd_cag02 = [
                "install",
                "antigravity",
                "--antigravity-home",
                str(empty_agy_r46),
                "--no-skills",
                "--no-mcp",
            ]
            if cag02_via_env:
                mp_cag02.setenv("PACT_PLUGIN_ROOT", str(c26_pr_loop_candidate))
            else:
                mp_cag02.delenv("PACT_PLUGIN_ROOT", raising=False)
                cmd_cag02.extend(["--plugin-root", str(c26_pr_loop_candidate)])
            rc_cag02 = cli.main(cmd_cag02)
            cap_cag02 = capsys.readouterr()
        assert rc_cag02 == cli.EXIT_PROBLEM, (cag02_via_env, cap_cag02)
        assert "Traceback" not in cap_cag02.err, (cag02_via_env, cap_cag02)
        assert "cannot be inspected" in cap_cag02.err, (cag02_via_env, cap_cag02.err)
        assert "is not an existing directory" not in cap_cag02.err, (
            cag02_via_env,
            cap_cag02.err,
        )

    # R101-TST-S3: \u200b/\ufeff regular-file stateRoot in pact-config.json is sanitized in
    # decoded doctor JSON errors (cli_antigravity.py:2315).
    try:
        zw_sr_cfg = json.loads(orig_cfg_r46)
        zw_sr_cfg["stateRoot"] = str(zw_reg_file)
        cfg_path_r46.write_text(json.dumps(zw_sr_cfg, indent=2) + "\n", encoding="utf-8")
        with monkeypatch.context() as mp_zw_cfg_sr:
            mp_zw_cfg_sr.setenv("PACT_HOME", str(pinned_state))
            rc_zw_cfg_sr = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            cap_zw_cfg_sr = capsys.readouterr()
        assert rc_zw_cfg_sr == cli.EXIT_PROBLEM, cap_zw_cfg_sr
        assert "\\u200b" not in cap_zw_cfg_sr.out and "\\ufeff" not in cap_zw_cfg_sr.out, (
            cap_zw_cfg_sr.out
        )
        doc_zw_cfg_sr = json.loads(cap_zw_cfg_sr.out)
        assert all("\u200b" not in e and "\ufeff" not in e for e in doc_zw_cfg_sr["errors"]), (
            doc_zw_cfg_sr["errors"]
        )
        assert any(
            e.startswith("antigravity_config_invalid:")
            and "exists and is not a directory" in e
            and "sr---file" in e
            for e in doc_zw_cfg_sr["errors"]
        ), doc_zw_cfg_sr["errors"]

        # R110-TEST-S1: long (>200-char) paths in pact-config.json preserve trailing failure
        # reasons ("exists and is not a directory" / "is a symlink") without 240-char truncation.
        r110_long_dir = tmp_path / ("a" * 55) / ("b" * 55) / ("c" * 55) / ("d" * 55)
        r110_long_dir.mkdir(parents=True)
        r110_long_file = r110_long_dir / "long-sr-file"
        r110_long_file.write_text("not-a-dir\n", encoding="utf-8")
        r110_long_sym_sr = r110_long_dir / "long-sr-symlink"
        r110_long_sym_sr.symlink_to(pinned_state, target_is_directory=True)
        r110_long_sym_ws = r110_long_dir / "long-ws-symlink.sock"
        r110_long_sym_ws.symlink_to(r110_long_file)
        assert len(str(r110_long_file)) > 220
        assert len(str(r110_long_sym_sr)) > 220
        assert len(str(r110_long_sym_ws)) > 220
        for r110_s1_lbl, r110_s1_extra, r110_s1_reason in (
            (
                "long_state_root_file",
                {"stateRoot": str(r110_long_file)},
                "exists and is not a directory",
            ),
            (
                "long_state_root_symlink",
                {"stateRoot": str(r110_long_sym_sr)},
                "is a symlink",
            ),
            (
                "long_warm_socket_symlink",
                {"warmSocket": str(r110_long_sym_ws)},
                "is a symlink",
            ),
            (
                "long_warm_socket_symlink_after_sr_err",
                {"stateRoot": "relative-sr", "warmSocket": str(r110_long_sym_ws)},
                "is a symlink",
            ),
        ):
            r110_s1_cfg = json.loads(orig_cfg_r46)
            r110_s1_cfg.update(r110_s1_extra)
            cfg_path_r46.write_text(json.dumps(r110_s1_cfg, indent=2) + "\n", encoding="utf-8")
            with monkeypatch.context() as mp_r110_s1:
                mp_r110_s1.setenv("PACT_HOME", str(pinned_state))
                rc_r110_s1 = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                cap_r110_s1 = capsys.readouterr()
            assert rc_r110_s1 == cli.EXIT_PROBLEM, (r110_s1_lbl, cap_r110_s1)
            doc_r110_s1 = json.loads(cap_r110_s1.out)
            assert any(
                e.startswith("antigravity_config_invalid:")
                and r110_s1_reason in e
                and not e.endswith("[truncated]")
                for e in doc_r110_s1["errors"]
            ), (r110_s1_lbl, doc_r110_s1["errors"])
    finally:
        cfg_path_r46.write_text(orig_cfg_r46, encoding="utf-8")


def test_r75_cold_b1_doctor_honors_nonexistent_cli_state_root_without_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R75-Cold-B1: valid non-existent --state-root is honored across pinned Antigravity, unpinned HOME='', and non-Antigravity adapters while negative guards remain fail-closed."""
    _home, pinned_state, _agy_cfg, sym_pact_home, _res = _setup_r45_state_root_sandbox(
        tmp_path, monkeypatch
    )
    reg_file = tmp_path / "regular-state-file-r75"
    reg_file.write_text("not a directory\n", encoding="utf-8")
    nonexistent_sr = tmp_path / "nonexistent-state-r75"
    assert not nonexistent_sr.exists()

    # 6a) Pinned Antigravity install with an activation record at <pinned> probed with
    #     --state-root <nonexistent>: honors --state-root, emits mismatch warning, and
    #     does NOT read <pinned>'s activation record.
    pinned_act_dir = pinned_state / "pact-harness"
    pinned_act_dir.mkdir(parents=True, exist_ok=True)
    pinned_act_file = pinned_act_dir / "antigravity-activation.json"
    pinned_act_file.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "adapter": "antigravity",
                "mode": "shadow",
                "enforceGates": ["git_commit_check"],
                "gates": {},
                "defaultRole": "unknown",
                "activatedAt": "2026-12-22T00:00:00Z",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    with monkeypatch.context() as mp_pin_base:
        mp_pin_base.delenv("PACT_HOME", raising=False)
        rc_pin_base = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        cap_pin_base = capsys.readouterr()
    assert rc_pin_base == cli.EXIT_OK, cap_pin_base
    doc_pin_base = json.loads(cap_pin_base.out)
    assert doc_pin_base["activation"] is not None, doc_pin_base
    assert doc_pin_base["activation"]["activatedAt"] == "2026-12-22T00:00:00Z"

    with monkeypatch.context() as mp_r75_pin:
        mp_r75_pin.delenv("PACT_HOME", raising=False)
        rc_r75_pin = cli.main(
            [
                "doctor",
                "--adapter",
                "antigravity",
                "--state-root",
                str(nonexistent_sr),
                "--json",
            ]
        )
        cap_r75_pin = capsys.readouterr()
    assert rc_r75_pin == cli.EXIT_OK, cap_r75_pin
    doc_r75_pin = json.loads(cap_r75_pin.out)
    assert doc_r75_pin["errors"] == [], doc_r75_pin["errors"]
    assert doc_r75_pin["state_root"] == {
        "path": str(nonexistent_sr),
        "source": "--state-root",
    }, doc_r75_pin["state_root"]
    assert doc_r75_pin["antigravity_plugin"]["effective_state_root"] == str(nonexistent_sr)
    assert any(
        w.startswith("antigravity_mcp_state_root_mismatch:") for w in doc_r75_pin["warnings"]
    ), doc_r75_pin["warnings"]
    assert doc_r75_pin["activation"] is None, doc_r75_pin["activation"]
    assert not nonexistent_sr.exists()

    # 6b) Unpinned Antigravity install with HOME="" and PACT_HOME unset probed with
    #     --state-root <nonexistent>: succeeds with source == "--state-root" (never
    #     fails with invalid_state_root: HOME must be a non-empty absolute path).
    unpinned_agy_r75 = tmp_path / "unpinned-agy-r75"
    unpinned_agy_r75.mkdir()
    with monkeypatch.context() as mp_r75_empty_home:
        mp_r75_empty_home.setenv("HOME", "")
        mp_r75_empty_home.delenv("PACT_HOME", raising=False)
        mp_r75_empty_home.setenv("ANTIGRAVITY_CONFIG_DIR", str(unpinned_agy_r75))
        rc_r75_eh = cli.main(
            [
                "doctor",
                "--adapter",
                "antigravity",
                "--state-root",
                str(nonexistent_sr),
                "--json",
            ]
        )
        cap_r75_eh = capsys.readouterr()
    assert rc_r75_eh == cli.EXIT_OK, cap_r75_eh
    doc_r75_eh = json.loads(cap_r75_eh.out)
    assert doc_r75_eh["errors"] == [], doc_r75_eh["errors"]
    assert doc_r75_eh["state_root"] == {
        "path": str(nonexistent_sr),
        "source": "--state-root",
    }, doc_r75_eh["state_root"]

    # 6c) Non-Antigravity adapter (`mcp`) with ambient PACT_HOME set probed with
    #     --state-root <nonexistent>: honors --state-root instead of falling back to PACT_HOME.
    with monkeypatch.context() as mp_r75_mcp:
        mp_r75_mcp.setenv("PACT_HOME", str(pinned_state))
        rc_r75_mcp = cli.main(
            [
                "doctor",
                "--adapter",
                "mcp",
                "--state-root",
                str(nonexistent_sr),
                "--json",
            ]
        )
        cap_r75_mcp = capsys.readouterr()
    assert rc_r75_mcp == cli.EXIT_OK, cap_r75_mcp
    doc_r75_mcp = json.loads(cap_r75_mcp.out)
    assert doc_r75_mcp["errors"] == [], doc_r75_mcp["errors"]
    assert doc_r75_mcp["state_root"] == {
        "path": str(nonexistent_sr),
        "source": "--state-root",
    }, doc_r75_mcp["state_root"]

    # 6d) Negative --state-root guards (symlink, regular file, ENOTDIR, relative, ..)
    #     remain strictly fail-closed after dedenting the lstat check.
    for neg_label, bad_sr, expected_frag in (
        ("symlink", str(sym_pact_home), "must not be a symlink"),
        ("reg_file", str(reg_file), "exists and is not a directory"),
        ("enotdir", str(reg_file / "child"), "cannot be inspected"),
        ("relative", "rel-state-r75", "must be an absolute path"),
        ("dotdot", f"{tmp_path}/../escape-r75", "must not contain '.' or '..'"),
    ):
        rc_neg = cli.main(
            [
                "doctor",
                "--adapter",
                "antigravity",
                "--state-root",
                bad_sr,
                "--json",
            ]
        )
        cap_neg = capsys.readouterr()
        assert rc_neg == cli.EXIT_PROBLEM, (neg_label, cap_neg)
        doc_neg = json.loads(cap_neg.out)
        assert any(
            err.startswith("invalid_state_root:") and expected_frag in err
            for err in doc_neg["errors"]
        ), (neg_label, doc_neg["errors"])


def test_r46_c_s1_doctor_rejects_relative_and_symlink_warm_socket_and_plugin_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R46-C-S1: pact doctor rejects relative or symlinked warmSocket/pluginRoot in pact-config.json and relative --plugin-root in mcp_config.json without resolving against cwd."""
    home, _, _, res, source_plugin = _setup_antigravity_doctor_sandbox(
        tmp_path, monkeypatch, include_mcp=True
    )
    plugin_dir = res.plugin_dir  # type: ignore[attr-defined]
    cfg_path = plugin_dir / "pact-config.json"
    mcp_path = plugin_dir / "mcp_config.json"
    orig_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    orig_mcp = json.loads(mcp_path.read_text(encoding="utf-8"))

    # Create matching relative paths in cwd so any silent cwd fallback would mask the defect.
    work_cwd = tmp_path / "cwd-r46-s1"
    (work_cwd / "rel-sock-dir").mkdir(parents=True)
    rel_plugin_dir = work_cwd / "rel-plugin"
    (rel_plugin_dir / "hooks").mkdir(parents=True)
    (rel_plugin_dir / "hooks" / "hooks.json").write_text(
        (source_plugin / "hooks" / "hooks.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    real_sock_target = tmp_path / "real-sock-r46.sock"
    real_sock_target.write_text("", encoding="utf-8")
    sym_sock = tmp_path / "sym-worker-r46.sock"
    sym_sock.symlink_to(real_sock_target)
    sym_plugin = tmp_path / "sym-plugin-r46"
    sym_plugin.symlink_to(source_plugin, target_is_directory=True)
    monkeypatch.chdir(work_cwd)

    try:
        # 1) Relative and symlinked warmSocket in pact-config.json
        for label, bad_ws, expected_frag in (
            ("rel_warm_socket", "rel-sock-dir/worker.sock", "absolute"),
            ("sym_warm_socket", str(sym_sock), "symlink"),
        ):
            cfg_path.write_text(
                json.dumps({**orig_cfg, "warmSocket": bad_ws}, indent=2) + "\n",
                encoding="utf-8",
            )
            rc = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            cap = capsys.readouterr()
            assert rc == cli.EXIT_PROBLEM, (label, cap)
            doc = json.loads(cap.out)
            assert any(
                err.startswith("antigravity_config_invalid:") and expected_frag in err.lower()
                for err in doc["errors"]
            ), (label, doc["errors"])
            assert doc["antigravity_plugin"]["config_warm_socket"] is None, label

        # 2) Relative and symlinked pluginRoot in pact-config.json
        for label, bad_pr, expected_frag in (
            ("rel_plugin_root", "rel-plugin", "absolute"),
            ("sym_plugin_root", str(sym_plugin), "symlink"),
        ):
            cfg_path.write_text(
                json.dumps({**orig_cfg, "pluginRoot": bad_pr}, indent=2) + "\n",
                encoding="utf-8",
            )
            rc = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            cap = capsys.readouterr()
            assert rc == cli.EXIT_PROBLEM, (label, cap)
            doc = json.loads(cap.out)
            assert any(
                err.startswith("antigravity_config_invalid:") and expected_frag in err.lower()
                for err in doc["errors"]
            ), (label, doc["errors"])
            assert doc["antigravity_plugin"]["config_plugin_root"] is None, label

        cfg_path.write_text(json.dumps(orig_cfg, indent=2) + "\n", encoding="utf-8")

        # 3) Relative --plugin-root in mcp_config.json args fails closed and skips MCP spawn
        probe_calls: list[object] = []
        rel_mcp = json.loads(json.dumps(orig_mcp))
        mcp_args = list(rel_mcp["mcpServers"]["pact"]["args"])
        idx = mcp_args.index("--plugin-root")
        mcp_args[idx + 1] = "rel-plugin"
        rel_mcp["mcpServers"]["pact"]["args"] = mcp_args
        mcp_path.write_text(json.dumps(rel_mcp, indent=2) + "\n", encoding="utf-8")
        with monkeypatch.context() as mp_mcp:
            mp_mcp.setattr(
                cli,
                "_probe_antigravity_mcp_server",
                lambda *a, **kw: (probe_calls.append(a), {"ok": True, "tools": []})[1],
            )
            rc_mcp = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            cap_mcp = capsys.readouterr()
        assert rc_mcp == cli.EXIT_PROBLEM, cap_mcp
        doc_mcp = json.loads(cap_mcp.out)
        assert any(
            err.startswith("antigravity_mcp_plugin_root_missing:") and "absolute" in err.lower()
            for err in doc_mcp["errors"]
        ), doc_mcp["errors"]
        assert doc_mcp["antigravity_plugin"]["mcp_probe"] is None
        assert probe_calls == []

        # 4) Positive control: tilde-expanded absolute warmSocket under valid HOME (0o700) passes
        mcp_path.write_text(json.dumps(orig_mcp, indent=2) + "\n", encoding="utf-8")
        (home / "warm-r46").mkdir()
        (home / "warm-r46").chmod(0o700)
        cfg_path.write_text(
            json.dumps({**orig_cfg, "warmSocket": "~/warm-r46/worker.sock"}, indent=2) + "\n",
            encoding="utf-8",
        )
        rc_ok = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        cap_ok = capsys.readouterr()
        assert rc_ok == cli.EXIT_OK, cap_ok
        doc_ok = json.loads(cap_ok.out)
        assert doc_ok["errors"] == [], doc_ok["errors"]
        assert doc_ok["antigravity_plugin"]["config_warm_socket"] == str(
            home / "warm-r46" / "worker.sock"
        )

        # 5) COLD-R107-S1 / R108-SEC-M3 / COLD-R108-S1 / R108-TEST-B1 / R108-TEST-B3:
        #    doctor delegates warmSocket validation 1:1 to _validate_warm_socket (strictly read-only),
        #    enforcing non-socket leaf, ENOTDIR/non-dir parent, foreign uid, ALL 3 special bits (0o4000/0o2000/0o1000),
        #    0o077 custom parent vs 0o022 legacy pact-harness parent, warmWorker=false, CWD/$HOME pact-harness,
        #    symlinked intermediate dir under state_root, and existing socket uid/mode.
        import contextlib as _ctxlib_mod
        import socket as _sock_mod
        import stat as _stat_mod
        import tempfile as _tempfile_mod

        from pact_harness.adapters import _antigravity_state as _ag_state_mod
        from pact_harness.adapters import _antigravity_warm as _ag_warm_mod

        ws_tmp_base = (
            "/tmp"
            if len(_tempfile_mod.gettempdir()) > 40
            and Path("/tmp").is_dir()
            and os.access("/tmp", os.W_OK)
            else None
        )
        with _tempfile_mod.TemporaryDirectory(prefix="pws-", dir=ws_tmp_base) as _short_ws_tmp:
            short_root = Path(_short_ws_tmp)
            custom_0700 = short_root / "c700"
            custom_0700.mkdir()
            custom_0700.chmod(0o700)

            reg_leaf = custom_0700 / "reg.sock"
            reg_leaf.write_text("not-a-socket\n", encoding="utf-8")
            dir_leaf = custom_0700 / "dir.sock"
            dir_leaf.mkdir()
            fifo_leaf = custom_0700 / "fifo.sock"
            os.mkfifo(fifo_leaf)

            file_as_parent = short_root / "file-parent"
            file_as_parent.write_text("regular-file\n", encoding="utf-8")

            custom_0755 = short_root / "c755"
            custom_0755.mkdir()
            custom_0755.chmod(0o755)
            custom_0750 = short_root / "c750"
            custom_0750.mkdir()
            custom_0750.chmod(0o750)
            custom_0705 = short_root / "c705"
            custom_0705.mkdir()
            custom_0705.chmod(0o705)
            custom_sgid = short_root / "c2700"
            custom_sgid.mkdir()
            custom_sgid.chmod(0o2700)
            custom_sticky = short_root / "c1700"
            custom_sticky.mkdir()
            custom_sticky.chmod(0o1700)

            ph_0755 = short_root / "st-ok" / "pact-harness"
            ph_0755.mkdir(parents=True)
            ph_0755.chmod(0o755)
            ph_reg_leaf = ph_0755 / "not-sock.sock"
            ph_reg_leaf.write_text("regular-in-ph\n", encoding="utf-8")
            ph_0777 = short_root / "st-777" / "pact-harness"
            ph_0777.mkdir(parents=True)
            ph_0777.chmod(0o777)
            ph_0770 = short_root / "st-770" / "pact-harness"
            ph_0770.mkdir(parents=True)
            ph_0770.chmod(0o770)
            ph_0757 = short_root / "st-757" / "pact-harness"
            ph_0757.mkdir(parents=True)
            ph_0757.chmod(0o757)
            ph_sgid = short_root / "st-sgid" / "pact-harness"
            ph_sgid.mkdir(parents=True)
            ph_sgid.chmod(0o2700)

            bad_ws_cases: list[tuple[str, Path, str]] = [
                ("reg_file_leaf", reg_leaf, "non-socket"),
                ("dir_leaf", dir_leaf, "non-socket"),
                ("fifo_leaf", fifo_leaf, "non-socket"),
                ("ph_0755_reg_leaf", ph_reg_leaf, "overly permissive"),
                ("file_as_parent_direct", file_as_parent / "worker.sock", "unsafe state"),
                ("file_as_parent_enotdir", file_as_parent / "sub" / "worker.sock", "unsafe state"),
                ("custom_parent_0755", custom_0755 / "worker.sock", "overly permissive"),
                ("custom_parent_0750", custom_0750 / "worker.sock", "overly permissive"),
                ("custom_parent_0705", custom_0705 / "worker.sock", "overly permissive"),
                ("ph_parent_0777", ph_0777 / "worker.sock", "group/world-writable"),
                ("ph_parent_0770", ph_0770 / "worker.sock", "group/world-writable"),
                ("ph_parent_0757", ph_0757 / "worker.sock", "group/world-writable"),
            ]
            if (_stat_mod.S_IMODE(os.lstat(custom_sgid).st_mode) & 0o7000) != 0:
                bad_ws_cases.append(("custom_parent_2700", custom_sgid / "worker.sock", "special mode bits"))
            if (_stat_mod.S_IMODE(os.lstat(custom_sticky).st_mode) & 0o7000) != 0:
                bad_ws_cases.append(("custom_parent_1700", custom_sticky / "worker.sock", "sticky"))
            if (_stat_mod.S_IMODE(os.lstat(ph_sgid).st_mode) & 0o7000) != 0:
                bad_ws_cases.append(("ph_parent_2700", ph_sgid / "worker.sock", "special mode bits"))

            try:
                for ws_lbl, ws_bad_path, ws_frag in bad_ws_cases:
                    cfg_path.write_text(
                        json.dumps({**orig_cfg, "warmSocket": str(ws_bad_path)}, indent=2) + "\n",
                        encoding="utf-8",
                    )
                    rc_ws = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                    cap_ws = capsys.readouterr()
                    assert rc_ws == cli.EXIT_PROBLEM, (ws_lbl, cap_ws)
                    doc_ws = json.loads(cap_ws.out)
                    assert doc_ws["antigravity_plugin"]["config_warm_socket"] is None, ws_lbl
                    assert any(
                        err.startswith("antigravity_config_invalid:")
                        and ("warmSocket" in err or "warm_socket" in err)
                        and ws_frag in err.lower()
                        for err in doc_ws["errors"]
                    ), (ws_lbl, doc_ws["errors"])

                # R108-SEC-M3 parity case 1: warmWorker=False (or non-bool) rejects 0o755 pact-harness parent.
                for ww_lbl, ww_val in (("warm_worker_false", False), ("warm_worker_nonbool", "yes")):
                    cfg_path.write_text(
                        json.dumps(
                            {**orig_cfg, "warmWorker": ww_val, "warmSocket": str(ph_0755 / "missing.sock")},
                            indent=2,
                        )
                        + "\n",
                        encoding="utf-8",
                    )
                    rc_ww = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                    doc_ww = json.loads(capsys.readouterr().out)
                    assert rc_ww == cli.EXIT_PROBLEM, (ww_lbl, doc_ww["errors"])
                    assert doc_ww["antigravity_plugin"]["config_warm_socket"] is None, ww_lbl
                    assert any(
                        err.startswith("antigravity_config_invalid:")
                        and ("warmSocket" in err or "warm_socket" in err)
                        and "overly permissive" in err.lower()
                        for err in doc_ww["errors"]
                    ), (ww_lbl, doc_ww["errors"])

                # C25-CAG-06 & C25-CAG-07: when an unrelated config key (mode="bogus") forces
                # bridge_cfg is None, fallback warmWorker parsing treats warmWorker=null and
                # omitted warmWorker/warm_worker as True (accepting legacy 0o755 pact-harness),
                # while snake_case warm_worker=false rejects legacy 0o755 pact-harness.
                base_bogus_cfg = {
                    k: v
                    for k, v in orig_cfg.items()
                    if k not in ("warmWorker", "warm_worker")
                }
                base_bogus_cfg["mode"] = "bogus"
                base_bogus_cfg["warmSocket"] = str(ph_0755 / "missing.sock")

                for fb_lbl, fb_extra, expect_ws_ok in (
                    ("bogus_mode_warmWorker_null", {"warmWorker": None}, True),
                    ("bogus_mode_warm_worker_omitted", {}, True),
                    ("bogus_mode_warm_worker_false", {"warm_worker": False}, False),
                ):
                    cfg_path.write_text(
                        json.dumps({**base_bogus_cfg, **fb_extra}, indent=2) + "\n",
                        encoding="utf-8",
                    )
                    rc_fb = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                    doc_fb = json.loads(capsys.readouterr().out)
                    assert rc_fb == cli.EXIT_PROBLEM, (fb_lbl, doc_fb["errors"])
                    assert any(
                        "mode must be one of" in err for err in doc_fb["errors"]
                    ), (fb_lbl, doc_fb["errors"])
                    if expect_ws_ok:
                        assert not any(
                            "warmSocket" in err
                            or "warm_socket" in err
                            or "overly permissive" in err.lower()
                            for err in doc_fb["errors"]
                        ), (fb_lbl, doc_fb["errors"])
                    else:
                        assert doc_fb["antigravity_plugin"]["config_warm_socket"] is None, (
                            fb_lbl,
                            doc_fb["errors"],
                        )
                        assert any(
                            err.startswith("antigravity_config_invalid:")
                            and ("warmSocket" in err or "warm_socket" in err)
                            and "overly permissive" in err.lower()
                            for err in doc_fb["errors"]
                        ), (fb_lbl, doc_fb["errors"])

                # R108-SEC-M3 parity case 2: CWD or $HOME named pact-harness (0o755) is rejected even with warmWorker=True.
                cwd_ph = short_root / "cwd-ph-case" / "pact-harness"
                cwd_ph.mkdir(parents=True)
                cwd_ph.chmod(0o755)
                cfg_path.write_text(
                    json.dumps(
                        {**orig_cfg, "warmWorker": True, "warmSocket": str(cwd_ph / "worker.sock")},
                        indent=2,
                    )
                    + "\n",
                    encoding="utf-8",
                )
                with monkeypatch.context() as mp_cwd_ph:
                    mp_cwd_ph.chdir(cwd_ph)
                    rc_cwd_ph = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                    doc_cwd_ph = json.loads(capsys.readouterr().out)
                assert rc_cwd_ph == cli.EXIT_PROBLEM, doc_cwd_ph["errors"]
                assert doc_cwd_ph["antigravity_plugin"]["config_warm_socket"] is None
                assert any(
                    err.startswith("antigravity_config_invalid:")
                    and "warmSocket" in err
                    and "cwd or home" in err.lower()
                    for err in doc_cwd_ph["errors"]
                ), doc_cwd_ph["errors"]

                home_ph = short_root / "home-ph-case" / "pact-harness"
                home_ph.mkdir(parents=True)
                home_ph.chmod(0o755)
                cfg_path.write_text(
                    json.dumps(
                        {**orig_cfg, "warmWorker": True, "warmSocket": str(home_ph / "worker.sock")},
                        indent=2,
                    )
                    + "\n",
                    encoding="utf-8",
                )
                with monkeypatch.context() as mp_home_ph:
                    mp_home_ph.setenv("HOME", str(home_ph))
                    rc_home_ph = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                    doc_home_ph = json.loads(capsys.readouterr().out)
                assert rc_home_ph == cli.EXIT_PROBLEM, doc_home_ph["errors"]
                assert doc_home_ph["antigravity_plugin"]["config_warm_socket"] is None
                assert any(
                    err.startswith("antigravity_config_invalid:")
                    and "warmSocket" in err
                    and "cwd or home" in err.lower()
                    for err in doc_home_ph["errors"]
                ), doc_home_ph["errors"]

                # COLD-R110-N4: programmatic _doctor_antigravity_plugin(..., env=custom_env)
                # threads env into _validate_warm_socket so custom env["HOME"]=<dir>/pact-harness
                # (0o755) is rejected even when ambient os.environ["HOME"] points elsewhere.
                assert os.environ.get("HOME") != str(home_ph)
                doc_home_ph_prog = cli._doctor_antigravity_plugin(
                    short_root / "prog-sr",
                    env={**os.environ, "HOME": str(home_ph)},
                )
                assert doc_home_ph_prog["config_warm_socket"] is None, doc_home_ph_prog
                assert any(
                    err.startswith("antigravity_config_invalid:")
                    and "warmSocket" in err
                    and "cwd or home" in err.lower()
                    for err in doc_home_ph_prog["errors"]
                ), doc_home_ph_prog["errors"]

                # R108-SEC-M3 parity case 3: symlinked intermediate directory under effective stateRoot
                # (settled from pact-config.json stateRoot BEFORE warmSocket validation) is rejected!
                cfg_sr_mid = short_root / "cfg-sr-mid"
                cfg_sr_mid.mkdir()
                real_mid = short_root / "real-mid-target"
                (real_mid / "priv").mkdir(parents=True)
                (real_mid / "priv").chmod(0o700)
                (cfg_sr_mid / "mid-link").symlink_to(real_mid, target_is_directory=True)
                cfg_path.write_text(
                    json.dumps(
                        {
                            **orig_cfg,
                            "stateRoot": str(cfg_sr_mid),
                            "warmSocket": str(cfg_sr_mid / "mid-link" / "priv" / "worker.sock"),
                        },
                        indent=2,
                    )
                    + "\n",
                    encoding="utf-8",
                )
                rc_mid = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                doc_mid = json.loads(capsys.readouterr().out)
                assert rc_mid == cli.EXIT_PROBLEM, doc_mid["errors"]
                assert doc_mid["antigravity_plugin"]["config_warm_socket"] is None
                assert any(
                    err.startswith("antigravity_config_invalid:")
                    and "warmSocket" in err
                    and "mid-link" in err
                    for err in doc_mid["errors"]
                ), doc_mid["errors"]

                # COLD-R110-N3: passing `--state-root <sr_other>` overrides doctor's effective
                # state root (preserving antigravity_mcp_state_root_mismatch warning) while STILL
                # anchoring warmSocket validation at pact-config.json's pinned stateRoot (matching
                # runtime _resolve_state_root(config)) so mid-link is rejected as antigravity_config_invalid.
                sr_other_n3 = short_root / "cli-sr-other-n3"
                sr_other_n3.mkdir()
                rc_mid_other = cli.main(
                    [
                        "doctor",
                        "--adapter",
                        "antigravity",
                        "--state-root",
                        str(sr_other_n3),
                        "--json",
                    ]
                )
                doc_mid_other = json.loads(capsys.readouterr().out)
                assert rc_mid_other == cli.EXIT_PROBLEM, doc_mid_other["errors"]
                assert doc_mid_other["antigravity_plugin"]["config_warm_socket"] is None
                assert doc_mid_other["state_root"]["path"] == str(sr_other_n3)
                assert doc_mid_other["antigravity_plugin"]["config_state_root"] == str(cfg_sr_mid)
                assert any(
                    err.startswith("antigravity_config_invalid:")
                    and "warmSocket" in err
                    and "mid-link" in err
                    for err in doc_mid_other["errors"]
                ), doc_mid_other["errors"]
                assert any(
                    "antigravity_mcp_state_root_mismatch" in w
                    for w in doc_mid_other["warnings"]
                ), doc_mid_other["warnings"]

                # Mocked foreign st_uid AND ALL 3 special bits (0o4000/0o2000/0o1000) on parent via os.fstat
                # (R108-TEST-B3: kills CAG-17/30/31 unconditionally across Linux & macOS /tmp).
                real_fstat = os.fstat
                real_stat = os.stat
                c700_st = real_stat(custom_0700)
                ph755_st = real_stat(ph_0755)

                def _fstat_foreign_parent(fd: int) -> os.stat_result:
                    st = real_fstat(fd)
                    if st.st_ino == c700_st.st_ino and st.st_dev == c700_st.st_dev:
                        fields = list(st)
                        fields[4] = os.geteuid() + 1
                        return os.stat_result(fields)
                    return st

                cfg_path.write_text(
                    json.dumps({**orig_cfg, "warmSocket": str(custom_0700 / "missing.sock")}, indent=2) + "\n",
                    encoding="utf-8",
                )
                with monkeypatch.context() as mp_ws_uid:
                    mp_ws_uid.setattr(_ag_state_mod.os, "fstat", _fstat_foreign_parent)
                    rc_ws_uid = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                    doc_ws_uid = json.loads(capsys.readouterr().out)
                assert rc_ws_uid == cli.EXIT_PROBLEM, doc_ws_uid["errors"]
                assert any(
                    err.startswith("antigravity_config_invalid:")
                    and "warmSocket" in err
                    and "owned by uid" in err
                    for err in doc_ws_uid["errors"]
                ), doc_ws_uid["errors"]

                for p_lbl, p_target_st, p_ws_path in (
                    ("custom_parent", c700_st, custom_0700 / "missing.sock"),
                    ("ph_parent", ph755_st, ph_0755 / "missing.sock"),
                ):
                    cfg_path.write_text(
                        json.dumps({**orig_cfg, "warmSocket": str(p_ws_path)}, indent=2) + "\n",
                        encoding="utf-8",
                    )
                    for sp_bit in (0o4000, 0o2000, 0o1000):
                        def _fstat_parent_special(
                            fd: int,
                            _tst: os.stat_result = p_target_st,
                            _bit: int = sp_bit,
                        ) -> os.stat_result:
                            st = real_fstat(fd)
                            if st.st_ino == _tst.st_ino and st.st_dev == _tst.st_dev:
                                fields = list(st)
                                fields[0] = _stat_mod.S_IFDIR | _bit | 0o700
                                return os.stat_result(fields)
                            return st

                        with monkeypatch.context() as mp_psp:
                            mp_psp.setattr(_ag_state_mod.os, "fstat", _fstat_parent_special)
                            rc_psp = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                            doc_psp = json.loads(capsys.readouterr().out)
                        assert rc_psp == cli.EXIT_PROBLEM, (p_lbl, oct(sp_bit), doc_psp["errors"])
                        assert doc_psp["antigravity_plugin"]["config_warm_socket"] is None
                        assert any(
                            err.startswith("antigravity_config_invalid:")
                            and "warmSocket" in err
                            and ("sticky" in err or "special mode bits" in err)
                            for err in doc_psp["errors"]
                        ), (p_lbl, oct(sp_bit), doc_psp["errors"])

                # Mocked EACCES on leaf os.stat(..., dir_fd=..., follow_symlinks=False)
                eacces_leaf = custom_0700 / "eacces.sock"

                def _stat_leaf_eacces(
                    p: os.PathLike[str] | str,
                    *,
                    dir_fd: int | None = None,
                    follow_symlinks: bool = True,
                ) -> os.stat_result:
                    if dir_fd is not None and not follow_symlinks and os.fspath(p) == eacces_leaf.name:
                        raise PermissionError("simulated leaf stat EACCES")
                    return real_stat(p, dir_fd=dir_fd, follow_symlinks=follow_symlinks)

                cfg_path.write_text(
                    json.dumps({**orig_cfg, "warmSocket": str(eacces_leaf)}, indent=2) + "\n",
                    encoding="utf-8",
                )
                with monkeypatch.context() as mp_ws_ea:
                    mp_ws_ea.setattr(_ag_warm_mod.os, "stat", _stat_leaf_eacces)
                    rc_ws_ea = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                    doc_ws_ea = json.loads(capsys.readouterr().out)
                assert rc_ws_ea == cli.EXIT_PROBLEM, doc_ws_ea["errors"]
                assert any(
                    err.startswith("antigravity_config_invalid:")
                    and "warmSocket" in err
                    and "simulated leaf stat eacces" in err.lower()
                    for err in doc_ws_ea["errors"]
                ), doc_ws_ea["errors"]

                # Real AF_UNIX sockets registered in ExitStack BEFORE bind()/chmod() (R108-TEST-B1).
                live_sock = custom_0700 / "live.sock"
                legacy_sock = ph_0755 / "legacy.sock"
                with _ctxlib_mod.ExitStack() as sock_stack:
                    srv_live = sock_stack.enter_context(
                        _sock_mod.socket(_sock_mod.AF_UNIX, _sock_mod.SOCK_STREAM)
                    )
                    srv_live.bind(str(live_sock))
                    srv_live.listen(1)
                    live_sock.chmod(0o600)
                    srv_legacy = sock_stack.enter_context(
                        _sock_mod.socket(_sock_mod.AF_UNIX, _sock_mod.SOCK_STREAM)
                    )
                    srv_legacy.bind(str(legacy_sock))
                    srv_legacy.listen(1)
                    legacy_sock.chmod(0o600)

                    # Positive controls: missing parent, 0o700 missing leaf, 0o700 real 0o600 sock,
                    # legacy 0o755 pact-harness missing leaf & real 0o600 sock -> all rc == 0, errors == [].
                    for pos_lbl, pos_ws in (
                        ("missing_parent", short_root / "no-such-parent" / "worker.sock"),
                        ("custom_0700_missing_leaf", custom_0700 / "missing.sock"),
                        ("custom_0700_live_0600", live_sock),
                        ("ph_0755_missing_leaf", ph_0755 / "missing.sock"),
                        ("ph_0755_live_0600", legacy_sock),
                    ):
                        cfg_path.write_text(
                            json.dumps({**orig_cfg, "warmSocket": str(pos_ws)}, indent=2) + "\n",
                            encoding="utf-8",
                        )
                        rc_pos = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                        cap_pos = capsys.readouterr()
                        assert rc_pos == cli.EXIT_OK, (pos_lbl, cap_pos)
                        doc_pos = json.loads(cap_pos.out)
                        assert doc_pos["errors"] == [], (pos_lbl, doc_pos["errors"])
                        assert doc_pos["antigravity_plugin"]["config_warm_socket"] == str(pos_ws), pos_lbl

                    # Reject overly permissive socket modes (0o644, 0o640, 0o604)
                    cfg_path.write_text(
                        json.dumps({**orig_cfg, "warmSocket": str(live_sock)}, indent=2) + "\n",
                        encoding="utf-8",
                    )
                    for bad_sock_mode in (0o644, 0o640, 0o604):
                        live_sock.chmod(bad_sock_mode)
                        rc_sm = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                        doc_sm = json.loads(capsys.readouterr().out)
                        assert rc_sm == cli.EXIT_PROBLEM, (oct(bad_sock_mode), doc_sm["errors"])
                        assert any(
                            err.startswith("antigravity_config_invalid:")
                            and "warmSocket" in err
                            and "overly permissive" in err
                            for err in doc_sm["errors"]
                        ), (oct(bad_sock_mode), doc_sm["errors"])

                    # Reject ALL 3 special mode bits (0o4000/0o2000/0o1000) on socket leaf via mocked os.stat
                    live_sock.chmod(0o600)
                    for leaf_sp_bit in (0o4000, 0o2000, 0o1000):
                        def _stat_sock_special(
                            p: os.PathLike[str] | str,
                            *,
                            dir_fd: int | None = None,
                            follow_symlinks: bool = True,
                            _bit: int = leaf_sp_bit,
                        ) -> os.stat_result:
                            st = real_stat(p, dir_fd=dir_fd, follow_symlinks=follow_symlinks)
                            if (
                                dir_fd is not None
                                and not follow_symlinks
                                and os.fspath(p) == live_sock.name
                            ):
                                fields = list(st)
                                fields[0] = _stat_mod.S_IFSOCK | _bit | 0o600
                                return os.stat_result(fields)
                            return st

                        with monkeypatch.context() as mp_ss:
                            mp_ss.setattr(_ag_warm_mod.os, "stat", _stat_sock_special)
                            rc_ss = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                            doc_ss = json.loads(capsys.readouterr().out)
                        assert rc_ss == cli.EXIT_PROBLEM, (oct(leaf_sp_bit), doc_ss["errors"])
                        assert any(
                            err.startswith("antigravity_config_invalid:")
                            and "warmSocket" in err
                            and ("sticky" in err or "special mode bits" in err)
                            for err in doc_ss["errors"]
                        ), (oct(leaf_sp_bit), doc_ss["errors"])

                    # WRM-LEG-01: reject ALL 3 special mode bits (0o4600/0o2600/0o1600) on
                    # legacy_sock inside legacy 0o755 pact-harness with warmWorker=True.
                    cfg_path.write_text(
                        json.dumps(
                            {**orig_cfg, "warmWorker": True, "warmSocket": str(legacy_sock)},
                            indent=2,
                        )
                        + "\n",
                        encoding="utf-8",
                    )
                    for leg_sp_bit in (0o4000, 0o2000, 0o1000):
                        def _stat_legacy_sock_special(
                            p: os.PathLike[str] | str,
                            *,
                            dir_fd: int | None = None,
                            follow_symlinks: bool = True,
                            _bit: int = leg_sp_bit,
                        ) -> os.stat_result:
                            st = real_stat(p, dir_fd=dir_fd, follow_symlinks=follow_symlinks)
                            if (
                                dir_fd is not None
                                and not follow_symlinks
                                and os.fspath(p) == legacy_sock.name
                            ):
                                fields = list(st)
                                fields[0] = _stat_mod.S_IFSOCK | _bit | 0o600
                                return os.stat_result(fields)
                            return st

                        with monkeypatch.context() as mp_lss:
                            mp_lss.setattr(_ag_warm_mod.os, "stat", _stat_legacy_sock_special)
                            rc_lss = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                            doc_lss = json.loads(capsys.readouterr().out)
                        assert rc_lss == cli.EXIT_PROBLEM, (oct(leg_sp_bit), doc_lss["errors"])
                        assert doc_lss["antigravity_plugin"]["config_warm_socket"] is None, (
                            oct(leg_sp_bit),
                            doc_lss["errors"],
                        )
                        assert any(
                            err.startswith("antigravity_config_invalid:")
                            and ("warmSocket" in err or "warm_socket" in err)
                            and "overly permissive" in err.lower()
                            for err in doc_lss["errors"]
                        ), (oct(leg_sp_bit), doc_lss["errors"])

                    cfg_path.write_text(
                        json.dumps({**orig_cfg, "warmSocket": str(live_sock)}, indent=2) + "\n",
                        encoding="utf-8",
                    )

                    # Reject foreign st_uid on existing 0o600 socket leaf
                    def _stat_foreign_leaf(
                        p: os.PathLike[str] | str,
                        *,
                        dir_fd: int | None = None,
                        follow_symlinks: bool = True,
                    ) -> os.stat_result:
                        st = real_stat(p, dir_fd=dir_fd, follow_symlinks=follow_symlinks)
                        if (
                            dir_fd is not None
                            and not follow_symlinks
                            and os.fspath(p) == live_sock.name
                        ):
                            fields = list(st)
                            fields[4] = os.geteuid() + 1
                            return os.stat_result(fields)
                        return st

                    with monkeypatch.context() as mp_sl_uid:
                        mp_sl_uid.setattr(_ag_warm_mod.os, "stat", _stat_foreign_leaf)
                        rc_sl_uid = cli.main(["doctor", "--adapter", "antigravity", "--json"])
                        doc_sl_uid = json.loads(capsys.readouterr().out)
                    assert rc_sl_uid == cli.EXIT_PROBLEM, doc_sl_uid["errors"]
                    assert any(
                        err.startswith("antigravity_config_invalid:")
                        and "warmSocket" in err
                        and "owned by uid" in err
                        for err in doc_sl_uid["errors"]
                    ), doc_sl_uid["errors"]
            finally:
                for _reset_dir in (custom_sgid, custom_sticky, ph_0777, ph_0770, ph_0757, ph_sgid):
                    _reset_dir.chmod(0o700)
    finally:
        cfg_path.write_text(json.dumps(orig_cfg, indent=2) + "\n", encoding="utf-8")
        mcp_path.write_text(json.dumps(orig_mcp, indent=2) + "\n", encoding="utf-8")


def test_r50_c_s2_cli_antigravity_paths_reject_relative_tilde_home(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R50-C-S2 / R51-A-S1 / R51-B-S1 / R51-S2: strict CLI tilde/HOME validation rejects relative, empty, whitespace, and unexpandable HOME prefixes across PACT_PLUGIN_ROOT, padded tilde paths, install/uninstall, and doctor."""
    work_cwd = tmp_path / "cwd-r50-s2"
    work_cwd.mkdir()
    abs_home = tmp_path / "abs-home-r50-s2"
    abs_home.mkdir()
    abs_state = tmp_path / "abs-state-r50-s2"
    abs_state.mkdir()
    abs_agy = tmp_path / "abs-agy-r50-s2"
    abs_agy.mkdir()

    for var in list(os.environ):
        if var == "PACT_GH":
            continue
        if var.startswith(("AGY_", "ANTIGRAVITY_", "DSH_", "CLAUDE_", "KIMI_", "PACT_")):
            monkeypatch.delenv(var, raising=False)
    monkeypatch.chdir(work_cwd)

    # 1) Relative HOME: install --antigravity-home ~/agy fails closed and never creates cwd/relative-home/...
    with monkeypatch.context() as mp_rel:
        mp_rel.setenv("HOME", "relative-home")
        mp_rel.setenv("PACT_HOME", str(abs_state))
        rc_inst = cli.main(
            [
                "install",
                "antigravity",
                "--antigravity-home",
                "~/agy",
                "--state-root",
                str(abs_state),
                "--no-skills",
                "--no-mcp",
            ]
        )
        cap_inst = capsys.readouterr()
        assert rc_inst == cli.EXIT_PROBLEM, cap_inst
        assert "unexpandable home prefix" in cap_inst.err, cap_inst.err
        assert not (work_cwd / "relative-home").exists()

        # Also cover --state-root ~/state, --plugin-root ~/plugin, --target ~/ws, and ANTIGRAVITY_CONFIG_DIR=~/agy.
        for label, argv, extra_env in (
            (
                "state_root_tilde",
                [
                    "install",
                    "antigravity",
                    "--antigravity-home",
                    str(abs_agy),
                    "--state-root",
                    "~/state",
                    "--no-skills",
                    "--no-mcp",
                ],
                {},
            ),
            (
                "plugin_root_tilde",
                [
                    "install",
                    "antigravity",
                    "--antigravity-home",
                    str(abs_agy),
                    "--plugin-root",
                    "~/plugin",
                    "--state-root",
                    str(abs_state),
                    "--no-skills",
                    "--no-mcp",
                ],
                {},
            ),
            (
                "workspace_target_tilde",
                [
                    "install",
                    "antigravity",
                    "--scope",
                    "workspace",
                    "--target",
                    "~/ws",
                    "--no-skills",
                    "--no-mcp",
                ],
                {},
            ),
            (
                "env_agy_config_dir_tilde",
                [
                    "install",
                    "antigravity",
                    "--state-root",
                    str(abs_state),
                    "--no-skills",
                    "--no-mcp",
                ],
                {"ANTIGRAVITY_CONFIG_DIR": "~/agy"},
            ),
        ):
            with monkeypatch.context() as mp_case:
                for key, val in extra_env.items():
                    mp_case.setenv(key, val)
                rc_case = cli.main(argv)
                cap_case = capsys.readouterr()
            assert rc_case == cli.EXIT_PROBLEM, (label, cap_case)
            assert "unexpandable home prefix" in cap_case.err, (label, cap_case.err)
            assert "Traceback" not in cap_case.err, (label, cap_case.err)
            assert not (work_cwd / "relative-home").exists(), label
            assert not (abs_agy / "plugins").exists(), label

        # 2) Relative HOME: uninstall --antigravity-home ~/agy fails closed and never touches decoy under cwd/relative-home.
        decoy_plugin = work_cwd / "relative-home" / "agy" / "plugins" / "pact"
        decoy_plugin.mkdir(parents=True)
        decoy_marker = decoy_plugin / "plugin.json"
        decoy_marker.write_text('{"name":"pact"}\n', encoding="utf-8")
        rc_un = cli.main(["uninstall", "antigravity", "--antigravity-home", "~/agy"])
        cap_un = capsys.readouterr()
        assert rc_un == cli.EXIT_PROBLEM, cap_un
        assert "unexpandable home prefix" in cap_un.err, cap_un.err
        assert decoy_marker.is_file()

    # 3) Positive control: absolute HOME lets ~/agy and ~/state install & uninstall cleanly.
    with monkeypatch.context() as mp_abs:
        mp_abs.setenv("HOME", str(abs_home))
        rc_ok_inst = cli.main(
            [
                "install",
                "antigravity",
                "--antigravity-home",
                "~/agy",
                "--state-root",
                "~/state",
                "--no-skills",
                "--no-mcp",
                "--json",
            ]
        )
        cap_ok_inst = capsys.readouterr()
        assert rc_ok_inst == cli.EXIT_OK, cap_ok_inst
        inst_doc = json.loads(cap_ok_inst.out)
        assert inst_doc["plugin_dir"] == str(abs_home / "agy" / "plugins" / "pact")
        assert inst_doc["state_root"] == str(abs_home / "state")

        rc_ok_un = cli.main(
            ["uninstall", "antigravity", "--antigravity-home", "~/agy", "--json"]
        )
        cap_ok_un = capsys.readouterr()
        assert rc_ok_un == cli.EXIT_OK, cap_ok_un
        un_doc = json.loads(cap_ok_un.out)
        assert un_doc["removed"] is True

    # 4) R51-A-S1 / MIN-R51-01: doctor validates tilde PACT_PLUGIN_ROOT BEFORE resolve_plugin_root().
    planted_rel_plugin = work_cwd / "relative-home" / "plugin" / "hooks"
    planted_rel_plugin.mkdir(parents=True)
    (planted_rel_plugin / "hooks.json").write_text('{"hooks": {}}\n', encoding="utf-8")
    for label, env_home_val, pr_val, expected_frag in (
        ("doctor_rel_home_plugin", "relative-home", "~/plugin", "unexpandable home prefix"),
        ("doctor_empty_home_plugin", "", "~/plugin", "unexpandable home prefix"),
        ("doctor_unknown_user_plugin", str(abs_home), "~no_such_user_xyz/plugin", "cannot expand home directory"),
    ):
        with monkeypatch.context() as mp_pr:
            mp_pr.setenv("HOME", env_home_val)
            mp_pr.setenv("ANTIGRAVITY_CONFIG_DIR", str(abs_agy))
            mp_pr.setenv("PACT_PLUGIN_ROOT", pr_val)
            rc_pr = cli.main(
                [
                    "doctor",
                    "--adapter",
                    "antigravity",
                    "--state-root",
                    str(abs_state),
                    "--json",
                ]
            )
            cap_pr = capsys.readouterr()
        assert rc_pr == cli.EXIT_PROBLEM, (label, cap_pr)
        assert "Traceback" not in cap_pr.err, (label, cap_pr.err)
        doc_pr = json.loads(cap_pr.out)
        assert doc_pr["plugin_root"] is None, (label, doc_pr["plugin_root"])
        assert any(
            "plugin root invalid: PACT_PLUGIN_ROOT" in err and expected_frag in err
            for err in doc_pr["errors"]
        ), (label, doc_pr["errors"])

    # 5) R51-B-S1: HOME="" and HOME="   " fail closed across install, uninstall,
    #    _validate_antigravity_cli_path, _validate_pact_home_env, _resolve_validated_state_root,
    #    and doctor --state-root (never resolving ~/tmp/... to /tmp/...).
    evil_escape_agy = tmp_path / "evil-empty-home-agy"
    evil_escape_state = tmp_path / "evil-empty-home-state"
    tilde_evil_agy = f"~{evil_escape_agy}"
    tilde_evil_state = f"~{evil_escape_state}"
    for bad_home_label, bad_home in (("empty_home", ""), ("whitespace_home", "   ")):
        with monkeypatch.context() as mp_eh:
            mp_eh.setenv("HOME", bad_home)
            mp_eh.setenv("ANTIGRAVITY_CONFIG_DIR", str(abs_agy))

            rc_eh_inst = cli.main(
                [
                    "install",
                    "antigravity",
                    "--antigravity-home",
                    tilde_evil_agy,
                    "--state-root",
                    str(abs_state),
                    "--no-skills",
                    "--no-mcp",
                ]
            )
            cap_eh_inst = capsys.readouterr()
            assert rc_eh_inst == cli.EXIT_PROBLEM, (bad_home_label, cap_eh_inst)
            assert "unexpandable home prefix" in cap_eh_inst.err, (bad_home_label, cap_eh_inst.err)
            assert not evil_escape_agy.exists(), bad_home_label

            rc_eh_un = cli.main(
                ["uninstall", "antigravity", "--antigravity-home", tilde_evil_agy]
            )
            cap_eh_un = capsys.readouterr()
            assert rc_eh_un == cli.EXIT_PROBLEM, (bad_home_label, cap_eh_un)
            assert "unexpandable home prefix" in cap_eh_un.err, (bad_home_label, cap_eh_un.err)

            norm_val, norm_err = cli._validate_antigravity_cli_path(
                tilde_evil_agy, "--antigravity-home"
            )
            assert norm_val is None and norm_err is not None, (bad_home_label, norm_val, norm_err)
            assert "unexpandable home prefix" in norm_err, (bad_home_label, norm_err)

            ph_val, ph_err, _ = cli._validate_pact_home_env(
                {"HOME": bad_home, "PACT_HOME": tilde_evil_state}
            )
            assert ph_val is None and ph_err is not None, (bad_home_label, ph_val, ph_err)
            assert "unexpandable home prefix" in ph_err, (bad_home_label, ph_err)

            rs_val, rs_err, _, _ = cli._resolve_validated_state_root(
                "antigravity", env={"HOME": bad_home}
            )
            assert rs_val is None and rs_err is not None, (bad_home_label, rs_val, rs_err)
            assert "non-empty absolute path" in rs_err, (bad_home_label, rs_err)

            rc_eh_doc = cli.main(
                [
                    "doctor",
                    "--adapter",
                    "antigravity",
                    "--state-root",
                    tilde_evil_state,
                    "--json",
                ]
            )
            cap_eh_doc = capsys.readouterr()
            assert rc_eh_doc == cli.EXIT_PROBLEM, (bad_home_label, cap_eh_doc)
            doc_eh = json.loads(cap_eh_doc.out)
            assert any(
                err.startswith("invalid_state_root:") and "unexpandable home prefix" in err
                for err in doc_eh["errors"]
            ), (bad_home_label, doc_eh["errors"])
            assert not evil_escape_state.exists(), bad_home_label

    # 6) R51-S2 / R51-A-N1 / R51-B-N1: trailing-space tilde paths under relative or empty HOME
    #    fail closed with "unexpandable home prefix" BEFORE calling is_symlink() on CWD or /.
    decoy_target = tmp_path / "decoy-sym-target-r51"
    decoy_target.mkdir()
    rel_home_dir = work_cwd / "relative-home"
    rel_home_dir.mkdir(exist_ok=True)
    (rel_home_dir / "agy ").symlink_to(decoy_target, target_is_directory=True)
    (rel_home_dir / "state ").symlink_to(decoy_target, target_is_directory=True)
    root_decoy_sym = tmp_path / "decoy-root-sym "
    root_decoy_sym.symlink_to(decoy_target, target_is_directory=True)

    for pad_label, bad_home, padded_agy, padded_state in (
        ("rel_home_trailing_space", "relative-home", "~/agy ", "~/state "),
        ("empty_home_trailing_space", "", f"~{root_decoy_sym}", f"~{root_decoy_sym}"),
    ):
        with monkeypatch.context() as mp_pad:
            mp_pad.setenv("HOME", bad_home)
            mp_pad.setenv("ANTIGRAVITY_CONFIG_DIR", str(abs_agy))

            # Track every Path.is_symlink() call to guarantee zero lstat probes against CWD/root decoys.
            probed_symlinks: list[str] = []
            orig_is_symlink = Path.is_symlink

            def _spy_is_symlink(self: Path) -> bool:
                probed_symlinks.append(str(self))
                return orig_is_symlink(self)

            mp_pad.setattr(Path, "is_symlink", _spy_is_symlink)

            v_path, v_err = cli._validate_antigravity_cli_path(
                padded_agy, "--antigravity-home"
            )
            assert v_path is None and v_err is not None, (pad_label, v_path, v_err)
            assert "unexpandable home prefix" in v_err, (pad_label, v_err)
            assert "symlink" not in v_err.lower(), (pad_label, v_err)

            ph_s, ph_e, _ = cli._validate_pact_home_env(
                {"HOME": bad_home, "PACT_HOME": padded_state}
            )
            assert ph_s is None and ph_e is not None, (pad_label, ph_s, ph_e)
            assert "unexpandable home prefix" in ph_e, (pad_label, ph_e)
            assert "symlink" not in ph_e.lower(), (pad_label, ph_e)

            pinned = cli._peek_antigravity_pinned_state_root(
                env={"HOME": bad_home, "ANTIGRAVITY_CONFIG_DIR": padded_agy}
            )
            assert pinned is None, (pad_label, pinned)

            rc_pad_doc = cli.main(
                [
                    "doctor",
                    "--adapter",
                    "antigravity",
                    "--state-root",
                    padded_state,
                    "--json",
                ]
            )
            cap_pad_doc = capsys.readouterr()
            assert rc_pad_doc == cli.EXIT_PROBLEM, (pad_label, cap_pad_doc)
            doc_pad = json.loads(cap_pad_doc.out)
            assert any(
                err.startswith("invalid_state_root:") and "unexpandable home prefix" in err
                for err in doc_pad["errors"]
            ), (pad_label, doc_pad["errors"])
            assert not any("must not be a symlink" in err for err in doc_pad["errors"]), (
                pad_label,
                doc_pad["errors"],
            )
            assert not any(
                "relative-home" in p or "decoy-root-sym " in p for p in probed_symlinks
            ), (pad_label, probed_symlinks)


def test_cycle52_r52_s1_s2_s3_cli_tilde_env_doctor_plugin_root_and_home(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Cycle 52 (R52-S1/S2/S3/N1): strict env['HOME'] expansion, ~// containment, doctor parity-matrix plugin-root fail-closed, and NUL PACT_PLUGIN_ROOT."""
    ambient_home = tmp_path / "ambient-home"
    ambient_home.mkdir()
    explicit_home = tmp_path / "explicit-home"
    explicit_home.mkdir()
    abs_state = tmp_path / "abs-state"
    abs_state.mkdir()
    empty_agy = tmp_path / "empty-agy"
    empty_agy.mkdir()

    # 1) R52-S1: _expand_cli_tilde_path & _resolve_validated_state_root honor explicit env["HOME"]
    #    and fail closed when env={} while ambient os.environ["HOME"] == "" or leading-space HOME.
    with monkeypatch.context() as mp_env:
        mp_env.setenv("HOME", str(ambient_home))
        exp_custom, err_custom = cli._expand_cli_tilde_path(
            "~/plugin", env={"HOME": str(explicit_home)}
        )
        assert err_custom is None and exp_custom == explicit_home / "plugin"

        exp_bare, err_bare = cli._expand_cli_tilde_path(
            "~", env={"HOME": str(explicit_home)}
        )
        assert err_bare is None and exp_bare == explicit_home

        exp_lead_ws, err_lead_ws = cli._expand_cli_tilde_path(
            "~/plugin", env={"HOME": " /tmp/evil"}
        )
        assert exp_lead_ws is None and err_lead_ws is not None
        assert "unexpandable home prefix" in err_lead_ws

        sr_explicit, sr_err, _, _ = cli._resolve_validated_state_root(
            "antigravity", env={"HOME": str(explicit_home)}
        )
        assert sr_err is None and sr_explicit is not None
        assert sr_explicit.path == explicit_home / ".pact"

        sr_ws, sr_ws_err, _, _ = cli._resolve_validated_state_root(
            "antigravity", env={"HOME": " /tmp/evil"}
        )
        assert sr_ws is None and sr_ws_err is not None
        assert "HOME must be an absolute path" in sr_ws_err

    with monkeypatch.context() as mp_empty:
        mp_empty.setenv("HOME", "")
        exp_empty, err_empty = cli._expand_cli_tilde_path("~/plugin", env={})
        assert exp_empty is None and err_empty is not None
        assert "unexpandable home prefix" in err_empty

        sr_empty, sr_empty_err, _, _ = cli._resolve_validated_state_root(
            "antigravity", env={}
        )
        assert sr_empty is None and sr_empty_err is not None
        assert "HOME must be a non-empty absolute path" in sr_empty_err

    # 2) R52-S2 / R52-N1: ~//<abs> stays strictly inside $HOME across CLI & paths helpers,
    #    and paths._probe handles NUL bytes cleanly.
    for raw_double in ("~//etc/escape", "~///tmp/escape", "~\\//etc/escape"):
        exp_dbl, err_dbl = cli._expand_cli_tilde_path(
            raw_double, env={"HOME": str(explicit_home)}
        )
        assert err_dbl is None and exp_dbl is not None, (raw_double, err_dbl)
        assert exp_dbl.is_relative_to(explicit_home), (raw_double, exp_dbl)
        assert exp_dbl not in {Path("/etc/escape"), Path("/tmp/escape")}

    with monkeypatch.context() as mp_dbl:
        mp_dbl.setenv("HOME", str(explicit_home))
        resolved_pr = paths.resolve_plugin_root(
            env={"PACT_PLUGIN_ROOT": "~//tmp/escape"}
        )
        assert resolved_pr == explicit_home / "tmp" / "escape"
        resolved_sr = paths.resolve_state_root(
            adapter="antigravity",
            env={"PACT_HOME": "~//tmp/escape"},
            home=explicit_home,
        )
        assert resolved_sr.path == explicit_home / "tmp" / "escape"
        v_pr, v_pr_err, v_pr_invalid = cli._resolve_validated_env_plugin_root(
            harness_root=None,
            env={"HOME": str(explicit_home), "PACT_PLUGIN_ROOT": "~//tmp/escape"},
        )
        assert v_pr_err is None and v_pr_invalid is False
        assert v_pr == explicit_home / "tmp" / "escape"
    assert paths._probe("/usr/bin/python3\x00bad") is None

    # 3) R52-S3: _cmd_doctor with invalid tilde PACT_PLUGIN_ROOT + planted CWD hooks/hooks.json
    #    NEVER calls resolve_plugin_root() and NEVER reads CWD hooks inside parity validator;
    #    NUL-byte & ANSI PACT_PLUGIN_ROOT return clean JSON EXIT_PROBLEM without traceback.
    work_cwd = tmp_path / "work-cwd-r52-s3"
    (work_cwd / "relative-home" / "plugin" / "hooks").mkdir(parents=True)
    (work_cwd / "relative-home" / "plugin" / "hooks" / "hooks.json").write_text(
        "{corrupt json planted in relative-home", encoding="utf-8"
    )
    (work_cwd / "hooks").mkdir(parents=True)
    (work_cwd / "hooks" / "hooks.json").write_text(
        "{corrupt json planted in cwd", encoding="utf-8"
    )
    real_harness_root = paths.find_harness_root()
    assert real_harness_root is not None

    with monkeypatch.context() as mp_s3:
        mp_s3.chdir(work_cwd)
        mp_s3.setenv("HOME", "relative-home")
        mp_s3.setenv("PACT_PLUGIN_ROOT", "~/plugin")
        mp_s3.setenv("ANTIGRAVITY_CONFIG_DIR", str(empty_agy))
        resolve_calls: list[dict[str, object]] = []
        orig_resolve_pr = cli.resolve_plugin_root

        def _spy_resolve_pr(*args: object, **kwargs: object) -> Path | None:
            resolve_calls.append({"args": args, "kwargs": kwargs})
            return orig_resolve_pr(*args, **kwargs)

        mp_s3.setattr(cli, "resolve_plugin_root", _spy_resolve_pr)
        rc_s3 = cli.main(
            [
                "doctor",
                "--adapter",
                "antigravity",
                "--state-root",
                str(abs_state),
                "--json",
            ]
        )
        cap_s3 = capsys.readouterr()
        assert rc_s3 == cli.EXIT_PROBLEM, cap_s3
        assert "Traceback" not in cap_s3.err, cap_s3.err
        assert resolve_calls == [], f"resolve_plugin_root must not run on invalid tilde: {resolve_calls}"
        doc_s3 = json.loads(cap_s3.out)
        assert doc_s3["plugin_root"] is None
        assert any(
            "plugin root invalid: PACT_PLUGIN_ROOT" in err and "unexpandable home prefix" in err
            for err in doc_s3["errors"]
        ), doc_s3["errors"]
        assert not any(
            "cannot compute live registration coverage" in err for err in doc_s3["errors"]
        ), doc_s3["errors"]

        # Direct _validate_antigravity_parity_matrix(..., allow_resolve_plugin_root=True)
        # ALSO guards via _resolve_validated_env_plugin_root and never calls resolve_plugin_root.
        _, direct_errs = cli._validate_antigravity_parity_matrix(
            real_harness_root, registry=None, plugin_root=None
        )
        assert resolve_calls == [], f"parity validator called raw resolve_plugin_root: {resolve_calls}"
        assert not any("cannot compute live registration coverage" in e for e in direct_errs), direct_errs

    for ctrl_label, bad_pr in (
        ("nul_plugin_root", "/tmp/x\x00y"),
        ("ansi_plugin_root", "/tmp/x\x1b[31my"),
    ):
        with monkeypatch.context() as mp_ctrl:
            mp_ctrl.setenv("HOME", str(explicit_home))
            mp_ctrl.setenv("ANTIGRAVITY_CONFIG_DIR", str(empty_agy))
            # os.environ rejects embedded NUL on Linux; inject via monkeypatched environ mapping if needed.
            if "\x00" in bad_pr:
                fake_env = dict(os.environ)
                fake_env["PACT_PLUGIN_ROOT"] = bad_pr
                mp_ctrl.setattr(cli.os, "environ", fake_env)
            else:
                mp_ctrl.setenv("PACT_PLUGIN_ROOT", bad_pr)
            rc_ctrl = cli.main(
                [
                    "doctor",
                    "--adapter",
                    "antigravity",
                    "--state-root",
                    str(abs_state),
                    "--json",
                ]
            )
            cap_ctrl = capsys.readouterr()
        assert rc_ctrl == cli.EXIT_PROBLEM, (ctrl_label, cap_ctrl)
        assert "Traceback" not in cap_ctrl.err, (ctrl_label, cap_ctrl.err)
        doc_ctrl = json.loads(cap_ctrl.out)
        assert doc_ctrl["plugin_root"] is None, (ctrl_label, doc_ctrl["plugin_root"])
        assert any(
            "plugin root invalid: PACT_PLUGIN_ROOT must not contain NUL or control/bidi characters" in err
            for err in doc_ctrl["errors"]
        ), (ctrl_label, doc_ctrl["errors"])

    # 4) R107-SEC-L3: _resolve_validated_env_plugin_root validates canonical .resolve() targets
    #    for ASCII symlinks, tilde symlinks, and dev-link targets (surrogate, NBSP, bidi, newline, ELOOP)
    #    while accepting clean symlinks to a real plugin root.
    r107_doc_root = tmp_path / "r107-doc-l3"
    r107_doc_root.mkdir()
    r107_doc_cases: list[tuple[str, Path, str]] = []
    try:
        r107_doc_surr = Path(
            os.fsdecode(os.fsencode(r107_doc_root) + b"/bad_\x80_dir/pact-plugin")
        )
        r107_doc_surr.mkdir(parents=True)
        r107_doc_surr_link = r107_doc_root / "sym-surr"
        r107_doc_surr_link.symlink_to(r107_doc_surr, target_is_directory=True)
        r107_doc_cases.append(("surrogate", r107_doc_surr_link, "lone utf-16 surrogate"))
    except OSError:
        if sys.platform.startswith("linux"):
            raise
    for r107_d_lbl, r107_d_name, r107_d_frag in (
        ("nbsp", "bad_caf\u00e9_\u00a0_dir", "non-ascii-space"),
        ("bidi", "bad_caf\u00e9_\u202e_dir", "control/bidi"),
        ("newline", "bad_caf\u00e9_\n_dir", "control/bidi"),
    ):
        r107_d_dir = r107_doc_root / r107_d_name / "pact-plugin"
        r107_d_dir.mkdir(parents=True)
        r107_d_link = r107_doc_root / f"sym-{r107_d_lbl}"
        r107_d_link.symlink_to(r107_d_dir, target_is_directory=True)
        r107_doc_cases.append((r107_d_lbl, r107_d_link, r107_d_frag))
    r107_d_loop_a = r107_doc_root / "loop-a"
    r107_d_loop_b = r107_doc_root / "loop-b"
    r107_d_loop_a.symlink_to(r107_d_loop_b)
    r107_d_loop_b.symlink_to(r107_d_loop_a)
    r107_doc_cases.append(("eloop", r107_d_loop_a, "cannot be resolved"))

    for r107_d_lbl, r107_d_link, r107_d_frag in r107_doc_cases:
        with monkeypatch.context() as mp_dl3:
            mp_dl3.setenv("HOME", str(explicit_home))
            mp_dl3.setenv("ANTIGRAVITY_CONFIG_DIR", str(empty_agy))
            mp_dl3.setenv("PACT_PLUGIN_ROOT", str(r107_d_link))
            mp_dl3.setenv("PACT_GH", str(tmp_path / "missing-gh"))
            rc_dl3 = cli.main(
                [
                    "doctor",
                    "--adapter",
                    "antigravity",
                    "--state-root",
                    str(abs_state),
                    "--json",
                ]
            )
            cap_dl3 = capsys.readouterr()
        assert rc_dl3 == cli.EXIT_PROBLEM, (r107_d_lbl, cap_dl3)
        assert "Traceback" not in cap_dl3.err, (r107_d_lbl, cap_dl3)
        assert "\u202e" not in cap_dl3.out, (r107_d_lbl, cap_dl3.out)
        doc_dl3 = json.loads(cap_dl3.out)
        assert doc_dl3["plugin_root"] is None, (r107_d_lbl, doc_dl3["plugin_root"])
        assert any(
            err.startswith("plugin root invalid: PACT_PLUGIN_ROOT")
            and r107_d_frag in err.lower()
            for err in doc_dl3["errors"]
        ), (r107_d_lbl, doc_dl3["errors"])

    # Tilde-expanded symlink PACT_PLUGIN_ROOT (~-branch in _resolve_validated_env_plugin_root)
    r107_tilde_sym = explicit_home / "sym-nbsp-tilde"
    r107_tilde_sym.symlink_to(r107_doc_root / "bad_caf\u00e9_\u00a0_dir" / "pact-plugin", target_is_directory=True)
    with monkeypatch.context() as mp_dl3_tilde:
        mp_dl3_tilde.setenv("HOME", str(explicit_home))
        mp_dl3_tilde.setenv("ANTIGRAVITY_CONFIG_DIR", str(empty_agy))
        mp_dl3_tilde.setenv("PACT_PLUGIN_ROOT", "~/sym-nbsp-tilde")
        mp_dl3_tilde.setenv("PACT_GH", str(tmp_path / "missing-gh"))
        rc_dl3_t = cli.main(
            ["doctor", "--adapter", "antigravity", "--state-root", str(abs_state), "--json"]
        )
        doc_dl3_t = json.loads(capsys.readouterr().out)
    assert rc_dl3_t == cli.EXIT_PROBLEM, doc_dl3_t["errors"]
    assert doc_dl3_t["plugin_root"] is None
    assert any(
        err.startswith("plugin root invalid: PACT_PLUGIN_ROOT") and "non-ascii-space" in err.lower()
        for err in doc_dl3_t["errors"]
    ), doc_dl3_t["errors"]

    # Unset PACT_PLUGIN_ROOT + dev-link pointing to poisoned symlink exercises the "plugin root" label branch
    r107_dev_link_file = r107_doc_root / "dev-link.json"
    r107_dev_link_file.write_text(
        json.dumps({"pluginRoot": str(r107_doc_root / "sym-nbsp")}) + "\n",
        encoding="utf-8",
    )
    with monkeypatch.context() as mp_dl3_dev:
        mp_dl3_dev.setenv("HOME", str(explicit_home))
        mp_dl3_dev.setenv("ANTIGRAVITY_CONFIG_DIR", str(empty_agy))
        mp_dl3_dev.delenv("PACT_PLUGIN_ROOT", raising=False)
        mp_dl3_dev.setenv("PACT_DEV_LINK", str(r107_dev_link_file))
        mp_dl3_dev.setenv("PACT_GH", str(tmp_path / "missing-gh"))
        rc_dl3_dev = cli.main(
            ["doctor", "--adapter", "antigravity", "--state-root", str(abs_state), "--json"]
        )
        doc_dl3_dev = json.loads(capsys.readouterr().out)
    assert rc_dl3_dev == cli.EXIT_PROBLEM, doc_dl3_dev["errors"]
    assert doc_dl3_dev["plugin_root"] is None
    assert any(
        err.startswith("plugin root invalid: plugin root resolves to non-ASCII-space whitespace:")
        for err in doc_dl3_dev["errors"]
    ), doc_dl3_dev["errors"]

    # Fallback branches in _resolve_validated_env_plugin_root when resolve_plugin_root() raises:
    # both env fallback (line ~3983) and vendor_dir fallback (line ~3994) validate canonical .resolve().
    with monkeypatch.context() as mp_dl3_fb:
        mp_dl3_fb.setattr(
            cli,
            "resolve_plugin_root",
            lambda **_kw: (_ for _ in ()).throw(OSError("simulated resolve_plugin_root failure")),
        )
        fb_pr_env, fb_err_env, fb_inv_env = cli._resolve_validated_env_plugin_root(
            harness_root=None,
            env={"HOME": str(explicit_home), "PACT_PLUGIN_ROOT": str(r107_doc_root / "sym-nbsp")},
        )
        assert fb_pr_env is None and fb_inv_env is True and fb_err_env is not None
        assert "PACT_PLUGIN_ROOT resolves to non-ASCII-space whitespace" in fb_err_env

        r107_fake_hr = r107_doc_root / "fake-hr"
        (r107_fake_hr / "vendor").mkdir(parents=True)
        (r107_fake_hr / "vendor" / "pact-plugin").symlink_to(
            r107_doc_root / "bad_caf\u00e9_\u00a0_dir" / "pact-plugin",
            target_is_directory=True,
        )
        fb_pr_v, fb_err_v, fb_inv_v = cli._resolve_validated_env_plugin_root(
            harness_root=r107_fake_hr,
            env={"HOME": str(explicit_home)},
        )
        assert fb_pr_v is None and fb_inv_v is True and fb_err_v is not None
        assert "plugin root resolves to non-ASCII-space whitespace" in fb_err_v

    # Positive control: clean ASCII symlink to real vendored plugin root succeeds with rc == 0.
    r107_real_pr = paths.resolve_plugin_root(env={}, harness_root=real_harness_root)
    assert r107_real_pr is not None
    r107_clean_doc_sym = r107_doc_root / "sym-clean-real"
    r107_clean_doc_sym.symlink_to(r107_real_pr, target_is_directory=True)
    with monkeypatch.context() as mp_dl3_ok:
        mp_dl3_ok.setenv("HOME", str(explicit_home))
        mp_dl3_ok.setenv("ANTIGRAVITY_CONFIG_DIR", str(empty_agy))
        mp_dl3_ok.setenv("PACT_PLUGIN_ROOT", str(r107_clean_doc_sym))
        mp_dl3_ok.setenv("PACT_GH", str(tmp_path / "missing-gh"))
        rc_dl3_ok = cli.main(
            ["doctor", "--adapter", "antigravity", "--state-root", str(abs_state), "--json"]
        )
        doc_dl3_ok = json.loads(capsys.readouterr().out)
    assert rc_dl3_ok == cli.EXIT_OK, doc_dl3_ok["errors"]
    assert doc_dl3_ok["errors"] == [], doc_dl3_ok["errors"]
    assert doc_dl3_ok["plugin_root"] == str(r107_clean_doc_sym)

    # R108-TEST-B2 (CAG-44): valid canonical plugin root (and symlink target) containing an
    # ordinary ASCII space ("clean ascii space/pact-plugin") passes pact doctor cleanly!
    import shutil as _shutil_cag44

    cag44_space_pr = r107_doc_root / "clean ascii space" / "pact-plugin"
    _shutil_cag44.copytree(r107_real_pr / "hooks", cag44_space_pr / "hooks")
    cag44_space_sym = r107_doc_root / "sym-clean-ascii-space"
    cag44_space_sym.symlink_to(cag44_space_pr, target_is_directory=True)
    for sp_lbl, sp_val in (("direct_ascii_space", cag44_space_pr), ("symlink_ascii_space", cag44_space_sym)):
        with monkeypatch.context() as mp_cag44:
            mp_cag44.setenv("HOME", str(explicit_home))
            mp_cag44.setenv("ANTIGRAVITY_CONFIG_DIR", str(empty_agy))
            mp_cag44.setenv("PACT_PLUGIN_ROOT", str(sp_val))
            mp_cag44.setenv("PACT_GH", str(tmp_path / "missing-gh"))
            rc_cag44 = cli.main(
                ["doctor", "--adapter", "antigravity", "--state-root", str(abs_state), "--json"]
            )
            doc_cag44 = json.loads(capsys.readouterr().out)
        assert rc_cag44 == cli.EXIT_OK, (sp_lbl, doc_cag44["errors"])
        assert doc_cag44["errors"] == [], (sp_lbl, doc_cag44["errors"])
        assert doc_cag44["plugin_root"] == str(sp_val), sp_lbl

    # R108-TEST-S2 (CAG-40): mocked PermissionError (OSError) on Path.resolve() inside
    # _validate_canonical_plugin_root fails closed cleanly without unhandled traceback.
    cag40_perm_pr = r107_doc_root / "cag40-perm-plugin"
    (cag40_perm_pr / "hooks").mkdir(parents=True)
    (cag40_perm_pr / "hooks" / "hooks.json").write_text('{"hooks": {}}\n', encoding="utf-8")
    real_cag40_resolve = Path.resolve

    def _cag40_resolve_eacces(self: Path, strict: bool = False) -> Path:
        if self == cag40_perm_pr:
            raise PermissionError("simulated EACCES on canonical plugin root")
        return real_cag40_resolve(self, strict=strict)

    with monkeypatch.context() as mp_cag40:
        mp_cag40.setenv("HOME", str(explicit_home))
        mp_cag40.setenv("ANTIGRAVITY_CONFIG_DIR", str(empty_agy))
        mp_cag40.setenv("PACT_PLUGIN_ROOT", str(cag40_perm_pr))
        mp_cag40.setenv("PACT_GH", str(tmp_path / "missing-gh"))
        mp_cag40.setattr(Path, "resolve", _cag40_resolve_eacces)
        rc_cag40 = cli.main(
            ["doctor", "--adapter", "antigravity", "--state-root", str(abs_state), "--json"]
        )
        cap_cag40 = capsys.readouterr()
    assert rc_cag40 == cli.EXIT_PROBLEM, cap_cag40
    assert "Traceback" not in cap_cag40.err, cap_cag40.err
    doc_cag40 = json.loads(cap_cag40.out)
    assert doc_cag40["plugin_root"] is None
    assert any(
        err.startswith("plugin root invalid: PACT_PLUGIN_ROOT cannot be resolved:")
        and "simulated eacces" in err.lower()
        for err in doc_cag40["errors"]
    ), doc_cag40["errors"]


def test_cycle53_doctor_invalid_home_guards_memory_backlog_contract_and_gh(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """B7 + R53-S2 + R53-A-S1: invalid HOME never passes Path('/') or relative home to memory/backlog/state_contract and never spawns system gh in _cmd_doctor()."""
    from pact_harness import state_contract as sc_mod

    abs_state = tmp_path / "abs-state-c53"
    abs_state.mkdir()
    _write_ready_dsh_activation(abs_state)
    empty_agy = tmp_path / "empty-agy-c53"
    empty_agy.mkdir()
    for bad_home_label, bad_home_val in (
        ("empty_home", ""),
        ("leading_space_home", " /tmp/evil"),
        ("relative_home", "relative-home"),
    ):
        bad_home_cwd = tmp_path / f"bad_home_cwd_{bad_home_label}"
        bad_home_cwd.mkdir()
        recorded_homes: list[tuple[str, Path | None]] = []

        def _spy_mem(*, home: Path | None = None) -> Path:
            recorded_homes.append(("memory", home))
            return paths.resolve_memory_dir(home=home)

        def _spy_backlog(*, home: Path | None = None) -> Path:
            recorded_homes.append(("backlog", home))
            return paths.resolve_backlog_dir(home=home)

        def _spy_cp(**kwargs: Any) -> dict[str, Any]:
            recorded_homes.append(("contract_payload", kwargs.get("home")))
            return sc_mod.contract_payload(**kwargs)

        def _spy_cprob(**kwargs: Any) -> list[str]:
            recorded_homes.append(("contract_problems", kwargs.get("home")))
            return sc_mod.contract_problems(**kwargs)

        with monkeypatch.context() as mp_bh:
            mp_bh.chdir(bad_home_cwd)
            mp_bh.setenv("HOME", bad_home_val)
            mp_bh.delenv("PACT_PLUGIN_ROOT", raising=False)
            mp_bh.delenv("PACT_GH", raising=False)
            mp_bh.setenv("ANTIGRAVITY_CONFIG_DIR", str(empty_agy))
            mp_bh.setattr(cli, "resolve_memory_dir", _spy_mem)
            mp_bh.setattr(cli, "resolve_backlog_dir", _spy_backlog)
            mp_bh.setattr(sc_mod, "contract_payload", _spy_cp)
            mp_bh.setattr(sc_mod, "contract_problems", _spy_cprob)
            rc_bh = cli.main(
                [
                    "doctor",
                    "--adapter",
                    "antigravity",
                    "--state-root",
                    str(abs_state),
                    "--json",
                ]
            )
            cap_bh = capsys.readouterr()

            rc_dsh = cli.main(
                [
                    "doctor",
                    "--adapter",
                    "dsh",
                    "--state-root",
                    str(abs_state),
                    "--json",
                ]
            )
            cap_dsh = capsys.readouterr()

            # Text mode for DSH under invalid HOME must also succeed cleanly (no TypeError on None agent_memory).
            rc_dsh_txt = cli.main(
                [
                    "doctor",
                    "--adapter",
                    "dsh",
                    "--state-root",
                    str(abs_state),
                ]
            )
            cap_dsh_txt = capsys.readouterr()
        assert rc_bh == cli.EXIT_OK, (bad_home_label, cap_bh)
        assert "Traceback" not in cap_bh.err, (bad_home_label, cap_bh.err)
        assert recorded_homes == [], (bad_home_label, recorded_homes)
        assert list(bad_home_cwd.iterdir()) == [], (bad_home_label, list(bad_home_cwd.iterdir()))
        doc_bh = json.loads(cap_bh.out)
        assert doc_bh["memory_dir"] is None, (bad_home_label, doc_bh["memory_dir"])
        assert doc_bh["backlog_dir"] is None, (bad_home_label, doc_bh["backlog_dir"])
        assert doc_bh["compat_writes"] == {}, (bad_home_label, doc_bh["compat_writes"])
        assert doc_bh["github_readiness"]["state"] == "unavailable", (
            bad_home_label,
            doc_bh["github_readiness"],
        )
        assert any("memory directory unavailable:" in n for n in doc_bh["notes"]), (
            bad_home_label,
            doc_bh["notes"],
        )
        assert any("state contract home-pinned checks skipped:" in n for n in doc_bh["notes"]), (
            bad_home_label,
            doc_bh["notes"],
        )

        assert rc_dsh == cli.EXIT_OK, (bad_home_label, cap_dsh)
        assert "Traceback" not in cap_dsh.err, (bad_home_label, cap_dsh.err)
        doc_dsh = json.loads(cap_dsh.out)
        assert doc_dsh["agent_memory_root"] is None, (bad_home_label, doc_dsh["agent_memory_root"])
        assert doc_dsh["agent_memory"] is None, (bad_home_label, doc_dsh["agent_memory"])
        assert doc_dsh["backlog_dir"] is None, (bad_home_label, doc_dsh["backlog_dir"])
        assert doc_dsh["github_readiness"]["state"] == "unavailable", (
            bad_home_label,
            doc_dsh["github_readiness"],
        )
        assert rc_dsh_txt == cli.EXIT_OK, (bad_home_label, cap_dsh_txt)
        assert "Traceback" not in cap_dsh_txt.err, (bad_home_label, cap_dsh_txt.err)
        assert "agent memory : unavailable" in cap_dsh_txt.out, (bad_home_label, cap_dsh_txt.out)

    # R115-SEC-L3: invalid HOME with explicit --state-root still enforces the four
    # HOME-independent canonical_contract_problems() checks without calling contract_problems().
    r115_victim = tmp_path / "r115-sym-mem-victim"
    r115_victim.mkdir()
    r115_sym_state = tmp_path / "r115-sym-mem-state"
    r115_sym_state.mkdir()
    (r115_sym_state / "memory").symlink_to(r115_victim, target_is_directory=True)
    r115_durable_state = Path("/pact-harness-durable-state-r115")

    for r115_home_lbl, r115_home_val in (
        ("empty_home", ""),
        ("leading_space_home", " /tmp/evil"),
    ):
        r115_recorded_cprob: list[Path | None] = []

        def _spy_r115_cprob(**kwargs: Any) -> list[str]:
            r115_recorded_cprob.append(kwargs.get("home"))
            return sc_mod.contract_problems(**kwargs)

        with monkeypatch.context() as mp_r115_sec:
            mp_r115_sec.setenv("HOME", r115_home_val)
            mp_r115_sec.delenv("PACT_PLUGIN_ROOT", raising=False)
            mp_r115_sec.delenv("PACT_GH", raising=False)
            mp_r115_sec.delenv("PACT_TEST_MEMORY_DIR", raising=False)
            mp_r115_sec.setenv("ANTIGRAVITY_CONFIG_DIR", str(empty_agy))
            mp_r115_sec.setattr(sc_mod, "contract_problems", _spy_r115_cprob)

            # (a) Symlinked <state_root>/memory reports memory_canonical_symlinked and exits 1
            rc_sym = cli.main(
                [
                    "doctor",
                    "--adapter",
                    "antigravity",
                    "--state-root",
                    str(r115_sym_state),
                    "--json",
                ]
            )
            doc_sym = json.loads(capsys.readouterr().out)
            assert rc_sym == cli.EXIT_PROBLEM, (r115_home_lbl, doc_sym)
            assert any(
                e.startswith("memory_canonical_symlinked:") for e in doc_sym["errors"]
            ), (r115_home_lbl, doc_sym["errors"])
            assert any(
                "state contract home-pinned checks skipped:" in n for n in doc_sym["notes"]
            ), (r115_home_lbl, doc_sym["notes"])

            # (b) Out-of-temp PACT_TEST_MEMORY_DIR reports test_memory_dir_outside_temp_root and exits 1
            mp_r115_sec.setenv("PACT_TEST_MEMORY_DIR", str(tmp_path / "r115-test-mem"))
            rc_oot = cli.main(
                [
                    "doctor",
                    "--adapter",
                    "antigravity",
                    "--state-root",
                    str(r115_durable_state),
                    "--json",
                ]
            )
            doc_oot = json.loads(capsys.readouterr().out)
            assert rc_oot == cli.EXIT_PROBLEM, (r115_home_lbl, doc_oot)
            assert any(
                e.startswith("test_memory_dir_outside_temp_root:") for e in doc_oot["errors"]
            ), (r115_home_lbl, doc_oot["errors"])

            # (c) Malformed PACT_TEST_MEMORY_DIR=" /tmp/evil" reports state_contract_error and exits 1
            mp_r115_sec.setenv("PACT_TEST_MEMORY_DIR", " /tmp/evil")
            rc_mal = cli.main(
                [
                    "doctor",
                    "--adapter",
                    "antigravity",
                    "--state-root",
                    str(abs_state),
                    "--json",
                ]
            )
            doc_mal = json.loads(capsys.readouterr().out)
            assert rc_mal == cli.EXIT_PROBLEM, (r115_home_lbl, doc_mal)
            assert any(
                e.startswith("state_contract_error:") for e in doc_mal["errors"]
            ), (r115_home_lbl, doc_mal["errors"])

        assert r115_recorded_cprob == [], (r115_home_lbl, r115_recorded_cprob)


def test_r67_s2_migrate_state_handles_python312_symlink_loop_runtime_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Cycle 67 (R67-S2): Python 3.12 Path.resolve() RuntimeError (symlink loop) guards across all 5 .resolve() sites in _cmd_migrate_state()."""
    from types import SimpleNamespace

    from pact_harness import memory as memory_mod

    # 5a) --to symlink loop -> guarded source/target resolve() fails closed with EXIT_PROBLEM.
    mig_home = tmp_path / "r67-mig-home"
    mig_home.mkdir()
    mig_src = tmp_path / "r67-mig-src"
    mig_src.mkdir()
    (mig_src / "marker.txt").write_text("keep\n", encoding="utf-8")
    mig_loop_a = tmp_path / "r67-mig-loop-a"
    mig_loop_b = tmp_path / "r67-mig-loop-b"
    mig_loop_a.symlink_to(mig_loop_b)
    mig_loop_b.symlink_to(mig_loop_a)
    with monkeypatch.context() as mp_m1:
        mp_m1.setenv("HOME", str(mig_home))
        mp_m1.delenv("CLAUDE_CONFIG_DIR", raising=False)
        mp_m1.delenv("PACT_TEST_MEMORY_DIR", raising=False)
        rc_m1 = cli.main(["migrate-state", "--from", str(mig_src), "--to", str(mig_loop_a)])
        cap_m1 = capsys.readouterr()
    assert rc_m1 == cli.EXIT_PROBLEM, cap_m1
    assert "Traceback" not in cap_m1.err, cap_m1.err
    assert "pact: cannot resolve migrate-state path:" in cap_m1.err, cap_m1.err
    assert (mig_src / "marker.txt").read_text(encoding="utf-8") == "keep\n"

    # R109-COD-B1 / R109-TEST-B1: missing/../loop_a on migrate-state --dry-run --to fails
    # closed on both Python 3.12 and Python 3.14 (where strict=False silently tolerates ELOOP).
    with monkeypatch.context() as mp_m1_dd:
        mp_m1_dd.setenv("HOME", str(mig_home))
        mp_m1_dd.delenv("CLAUDE_CONFIG_DIR", raising=False)
        mp_m1_dd.delenv("PACT_TEST_MEMORY_DIR", raising=False)
        rc_m1_dd = cli.main(
            [
                "migrate-state",
                "--dry-run",
                "--from",
                str(mig_src),
                "--to",
                str(tmp_path / "r109-missing" / ".." / mig_loop_a.name),
            ]
        )
        cap_m1_dd = capsys.readouterr()
    assert rc_m1_dd == cli.EXIT_PROBLEM, cap_m1_dd
    assert cap_m1_dd.out == "", cap_m1_dd
    assert "Traceback" not in cap_m1_dd.err, cap_m1_dd.err
    assert "pact: cannot resolve migrate-state path:" in cap_m1_dd.err, cap_m1_dd.err
    assert (mig_src / "marker.txt").read_text(encoding="utf-8") == "keep\n"

    # 5b) Cyclic ~/.claude/pact-memory/memory.db -> guarded pinned.resolve().relative_to()
    #     treats link_relative as None and migrates non-memory state cleanly without touching loop.
    cyclic_home = tmp_path / "r67-cyclic-home"
    cyclic_mem_dir = cyclic_home / ".claude" / "pact-memory"
    cyclic_mem_dir.mkdir(parents=True)
    cyclic_pinned = cyclic_mem_dir / "memory.db"
    cyclic_other = cyclic_mem_dir / "memory-loop.db"
    cyclic_pinned.symlink_to(cyclic_other)
    cyclic_other.symlink_to(cyclic_pinned)
    mig_dst_cyclic = tmp_path / "r67-mig-dst-cyclic"
    with monkeypatch.context() as mp_m2:
        mp_m2.setenv("HOME", str(cyclic_home))
        mp_m2.delenv("CLAUDE_CONFIG_DIR", raising=False)
        mp_m2.delenv("PACT_TEST_MEMORY_DIR", raising=False)
        rc_m2 = cli.main(["migrate-state", "--from", str(mig_src), "--to", str(mig_dst_cyclic)])
        cap_m2 = capsys.readouterr()
    assert rc_m2 == cli.EXIT_OK, cap_m2
    assert "Traceback" not in cap_m2.err, cap_m2.err
    assert (mig_dst_cyclic / "marker.txt").read_text(encoding="utf-8") == "keep\n"
    assert cyclic_pinned.is_symlink() and os.readlink(cyclic_pinned) == str(cyclic_other)

    # 5c) Post-move verification Path(status.location).resolve() RuntimeError -> rollback
    #     restores old_link and reports sanitized MIGRATE_STATE_LINK_FAILED.
    rb_home = tmp_path / "r67-rb-home"
    rb_src = tmp_path / "r67-rb-src"
    rb_dst = tmp_path / "r67-rb-dst"
    rb_db = rb_src / "memory" / "memory.db"
    rb_db.parent.mkdir(parents=True)
    rb_db.write_bytes(b"sqlite-placeholder-rb")
    rb_pinned = rb_home / ".claude" / "pact-memory" / "memory.db"
    rb_pinned.parent.mkdir(parents=True)
    rb_expected_old = str(rb_db.resolve())
    rb_pinned.symlink_to(rb_db)
    status_loop_a = tmp_path / "r67-status-loop-a"
    status_loop_b = tmp_path / "r67-status-loop-b"
    status_loop_a.symlink_to(status_loop_b)
    status_loop_b.symlink_to(status_loop_a)
    with monkeypatch.context() as mp_m3:
        mp_m3.setenv("HOME", str(rb_home))
        mp_m3.delenv("CLAUDE_CONFIG_DIR", raising=False)
        mp_m3.delenv("PACT_TEST_MEMORY_DIR", raising=False)
        mp_m3.delenv("PACT_PLUGIN_ROOT", raising=False)
        mp_m3.setattr(
            memory_mod.CliMemoryBackend,
            "status",
            lambda self: SimpleNamespace(exists=True, location=str(status_loop_a)),
        )
        rc_m3 = cli.main(["migrate-state", "--from", str(rb_src), "--to", str(rb_dst)])
        cap_m3 = capsys.readouterr()
    assert rc_m3 == cli.EXIT_PROBLEM, cap_m3
    assert "Traceback" not in cap_m3.err, cap_m3.err
    assert "pact: MIGRATE_STATE_LINK_FAILED:" in cap_m3.err, cap_m3.err
    assert rb_pinned.is_symlink() and os.readlink(rb_pinned) == rb_expected_old

    # 5d) old_link pinned.resolve() RuntimeError -> falls back cleanly to os.readlink(pinned)
    #     and completes re-pointing.
    fb_home = tmp_path / "r67-fb-home"
    fb_src = tmp_path / "r67-fb-src"
    fb_dst = tmp_path / "r67-fb-dst"
    fb_db = fb_src / "memory" / "memory.db"
    fb_db.parent.mkdir(parents=True)
    fb_db.write_bytes(b"sqlite-placeholder-fb")
    fb_pinned = fb_home / ".claude" / "pact-memory" / "memory.db"
    fb_pinned.parent.mkdir(parents=True)
    fb_pinned.symlink_to(fb_db)
    real_path_resolve = Path.resolve
    fb_pinned_calls = 0

    def _resolve_fail_second_fb(self: Path, strict: bool = False) -> Path:
        nonlocal fb_pinned_calls
        if self == fb_pinned:
            fb_pinned_calls += 1
            if fb_pinned_calls == 2:
                raise RuntimeError("Symlink loop on old_link")
        return real_path_resolve(self, strict=strict)

    with monkeypatch.context() as mp_m4:
        mp_m4.setenv("HOME", str(fb_home))
        mp_m4.delenv("CLAUDE_CONFIG_DIR", raising=False)
        mp_m4.delenv("PACT_TEST_MEMORY_DIR", raising=False)
        mp_m4.delenv("PACT_PLUGIN_ROOT", raising=False)
        mp_m4.setattr(Path, "resolve", _resolve_fail_second_fb)
        mp_m4.setattr(
            memory_mod.CliMemoryBackend,
            "status",
            lambda self: SimpleNamespace(exists=True, location=str(fb_pinned.parent)),
        )
        rc_m4 = cli.main(["migrate-state", "--from", str(fb_src), "--to", str(fb_dst)])
        cap_m4 = capsys.readouterr()
    assert fb_pinned_calls == 2, fb_pinned_calls
    assert rc_m4 == cli.EXIT_OK, cap_m4
    assert "Traceback" not in cap_m4.err, cap_m4.err
    assert fb_pinned.is_symlink() and os.readlink(fb_pinned) == str(
        fb_dst.resolve() / "memory" / "memory.db"
    )

    # 5e) old_link pinned.resolve() RuntimeError + unreadable symlink -> fails closed with
    #     sanitized MIGRATE_STATE_LINK_FAILED without mutating pinned.
    fc_home = tmp_path / "r67-fc-home"
    fc_src = tmp_path / "r67-fc-src"
    fc_dst = tmp_path / "r67-fc-dst"
    fc_db = fc_src / "memory" / "memory.db"
    fc_db.parent.mkdir(parents=True)
    fc_db.write_bytes(b"sqlite-placeholder-fc")
    fc_pinned = fc_home / ".claude" / "pact-memory" / "memory.db"
    fc_pinned.parent.mkdir(parents=True)
    fc_pinned.symlink_to(fc_db)
    fc_pinned_calls = 0
    real_os_readlink = os.readlink

    def _resolve_fail_second_fc(self: Path, strict: bool = False) -> Path:
        nonlocal fc_pinned_calls
        if self == fc_pinned:
            fc_pinned_calls += 1
            if fc_pinned_calls == 2:
                raise RuntimeError("Symlink loop \x1b[31mon old_link")
        return real_path_resolve(self, strict=strict)

    def _readlink_fail_fc(path: os.PathLike[str] | str, *args: Any, **kwargs: Any) -> str:
        if fc_pinned_calls >= 2 and os.fspath(path) == str(fc_pinned):
            raise OSError("ELOOP readlink")
        return real_os_readlink(path, *args, **kwargs)

    with monkeypatch.context() as mp_m5:
        mp_m5.setenv("HOME", str(fc_home))
        mp_m5.delenv("CLAUDE_CONFIG_DIR", raising=False)
        mp_m5.delenv("PACT_TEST_MEMORY_DIR", raising=False)
        mp_m5.delenv("PACT_PLUGIN_ROOT", raising=False)
        mp_m5.setattr(Path, "resolve", _resolve_fail_second_fc)
        mp_m5.setattr(cli.os, "readlink", _readlink_fail_fc)
        rc_m5 = cli.main(["migrate-state", "--from", str(fc_src), "--to", str(fc_dst)])
        cap_m5 = capsys.readouterr()
    assert fc_pinned_calls == 2, fc_pinned_calls
    assert rc_m5 == cli.EXIT_PROBLEM, cap_m5
    assert "Traceback" not in cap_m5.err, cap_m5.err
    assert "\x1b" not in cap_m5.err, cap_m5.err
    assert "pact: MIGRATE_STATE_LINK_FAILED: cannot resolve existing compat link:" in cap_m5.err, (
        cap_m5.err
    )
    assert fc_pinned.is_symlink() and os.readlink(fc_pinned) == str(fc_db)

    # R105-TEST-S4 (C21-09h): _cmd_migrate_state preserves "My  Work" consecutive spaces
    # across all three error diagnostic sinks (resolve failure, old_link failure, post-move link failure).
    mw_m_home = tmp_path / "r105-mw-m-home"
    mw_m_home.mkdir()
    mw_m_src = tmp_path / "r105-mw-m-src"
    mw_m_src.mkdir()
    (mw_m_src / "keep.txt").write_text("ok\n", encoding="utf-8")

    def _resolve_mw_fail(self: Path, strict: bool = False) -> Path:
        if self == mw_m_src:
            raise RuntimeError("loop at /tmp/My  Work/mig-resolve")
        return real_path_resolve(self, strict=strict)

    with monkeypatch.context() as mp_mw_m1:
        mp_mw_m1.setenv("HOME", str(mw_m_home))
        mp_mw_m1.delenv("CLAUDE_CONFIG_DIR", raising=False)
        mp_mw_m1.delenv("PACT_TEST_MEMORY_DIR", raising=False)
        mp_mw_m1.setattr(Path, "resolve", _resolve_mw_fail)
        rc_mw_m1 = cli.main(
            ["migrate-state", "--from", str(mw_m_src), "--to", str(tmp_path / "r105-mw-m-dst1")]
        )
        cap_mw_m1 = capsys.readouterr()
    assert rc_mw_m1 == cli.EXIT_PROBLEM, cap_mw_m1
    assert "My  Work/mig-resolve" in cap_mw_m1.err, cap_mw_m1.err

    mw_ol_home = tmp_path / "r105-mw-ol-home"
    mw_ol_src = tmp_path / "r105-mw-ol-src"
    mw_ol_dst = tmp_path / "r105-mw-ol-dst"
    mw_ol_db = mw_ol_src / "memory" / "memory.db"
    mw_ol_db.parent.mkdir(parents=True)
    mw_ol_db.write_bytes(b"sqlite-mw-ol")
    mw_ol_pinned = mw_ol_home / ".claude" / "pact-memory" / "memory.db"
    mw_ol_pinned.parent.mkdir(parents=True)
    mw_ol_pinned.symlink_to(mw_ol_db)
    mw_ol_calls = 0

    def _resolve_mw_ol(self: Path, strict: bool = False) -> Path:
        nonlocal mw_ol_calls
        if self == mw_ol_pinned:
            mw_ol_calls += 1
            if mw_ol_calls == 2:
                raise RuntimeError("loop at /tmp/My  Work/mig-oldlink")
        return real_path_resolve(self, strict=strict)

    def _readlink_mw_ol(path: os.PathLike[str] | str, *args: Any, **kwargs: Any) -> str:
        if mw_ol_calls >= 2 and os.fspath(path) == str(mw_ol_pinned):
            raise OSError("ELOOP")
        return real_os_readlink(path, *args, **kwargs)

    with monkeypatch.context() as mp_mw_m2:
        mp_mw_m2.setenv("HOME", str(mw_ol_home))
        mp_mw_m2.delenv("CLAUDE_CONFIG_DIR", raising=False)
        mp_mw_m2.delenv("PACT_TEST_MEMORY_DIR", raising=False)
        mp_mw_m2.delenv("PACT_PLUGIN_ROOT", raising=False)
        mp_mw_m2.setattr(Path, "resolve", _resolve_mw_ol)
        mp_mw_m2.setattr(cli.os, "readlink", _readlink_mw_ol)
        rc_mw_m2 = cli.main(["migrate-state", "--from", str(mw_ol_src), "--to", str(mw_ol_dst)])
        cap_mw_m2 = capsys.readouterr()
    assert rc_mw_m2 == cli.EXIT_PROBLEM, cap_mw_m2
    assert "My  Work/mig-oldlink" in cap_mw_m2.err, cap_mw_m2.err

    mw_st_home = tmp_path / "r105-mw-st-home"
    mw_st_src = tmp_path / "r105-mw-st-src"
    mw_st_dst = tmp_path / "r105-mw-st-dst"
    mw_st_db = mw_st_src / "memory" / "memory.db"
    mw_st_db.parent.mkdir(parents=True)
    mw_st_db.write_bytes(b"sqlite-mw-st")
    mw_st_pinned = mw_st_home / ".claude" / "pact-memory" / "memory.db"
    mw_st_pinned.parent.mkdir(parents=True)
    mw_st_pinned.symlink_to(mw_st_db)
    with monkeypatch.context() as mp_mw_m3:
        mp_mw_m3.setenv("HOME", str(mw_st_home))
        mp_mw_m3.delenv("CLAUDE_CONFIG_DIR", raising=False)
        mp_mw_m3.delenv("PACT_TEST_MEMORY_DIR", raising=False)
        mp_mw_m3.delenv("PACT_PLUGIN_ROOT", raising=False)
        mp_mw_m3.setattr(
            memory_mod.CliMemoryBackend,
            "status",
            lambda self: (_ for _ in ()).throw(
                OSError("status failed at /tmp/My  Work/mig-status")
            ),
        )
        rc_mw_m3 = cli.main(["migrate-state", "--from", str(mw_st_src), "--to", str(mw_st_dst)])
        cap_mw_m3 = capsys.readouterr()
    assert rc_mw_m3 == cli.EXIT_PROBLEM, cap_mw_m3
    assert "My  Work/mig-status" in cap_mw_m3.err, cap_mw_m3.err

    # R107-SEC-L3: `_cmd_migrate_state` validates PACT_PLUGIN_ROOT canonical .resolve() targets
    # UPFRONT when `link_relative` requires plugin-root verification, failing BEFORE any move!
    l3_mig_root = tmp_path / "r107-mig-l3"
    l3_mig_root.mkdir()
    l3_home = l3_mig_root / "home"
    l3_src = l3_mig_root / "src"
    l3_dst = l3_mig_root / "dst"
    l3_db = l3_src / "memory" / "memory.db"
    l3_db.parent.mkdir(parents=True)
    l3_db.write_bytes(b"sqlite-r107-l3")
    (l3_src / "sentinel.txt").write_text("must-not-move\n", encoding="utf-8")
    l3_pinned = l3_home / ".claude" / "pact-memory" / "memory.db"
    l3_pinned.parent.mkdir(parents=True)
    l3_pinned.symlink_to(l3_db)

    l3_mig_cases: list[tuple[str, Path, str]] = []
    try:
        l3_m_surr = Path(
            os.fsdecode(os.fsencode(l3_mig_root) + b"/bad_\x80_dir/pact-plugin")
        )
        l3_m_surr.mkdir(parents=True)
        l3_m_surr_link = l3_mig_root / "sym-surr"
        l3_m_surr_link.symlink_to(l3_m_surr, target_is_directory=True)
        l3_mig_cases.append(("surrogate", l3_m_surr_link, "surrogate"))
    except OSError:
        if sys.platform.startswith("linux"):
            raise
    for l3_m_lbl, l3_m_name, l3_m_frag in (
        ("nbsp", "bad_caf\u00e9_\u00a0_dir", "non-ascii-space"),
        ("bidi", "bad_caf\u00e9_\u202e_dir", "control/bidi"),
        ("newline", "bad_caf\u00e9_\n_dir", "control/bidi"),
    ):
        l3_m_dir = l3_mig_root / l3_m_name / "pact-plugin"
        l3_m_dir.mkdir(parents=True)
        l3_m_link = l3_mig_root / f"sym-{l3_m_lbl}"
        l3_m_link.symlink_to(l3_m_dir, target_is_directory=True)
        l3_mig_cases.append((l3_m_lbl, l3_m_link, l3_m_frag))
    l3_m_loop_a = l3_mig_root / "loop-a"
    l3_m_loop_b = l3_mig_root / "loop-b"
    l3_m_loop_a.symlink_to(l3_m_loop_b)
    l3_m_loop_b.symlink_to(l3_m_loop_a)
    l3_mig_cases.append(("eloop", l3_m_loop_a, "cannot resolve path"))

    for l3_m_lbl, l3_m_link, l3_m_frag in l3_mig_cases:
        with monkeypatch.context() as mp_ml3:
            mp_ml3.setenv("HOME", str(l3_home))
            mp_ml3.delenv("CLAUDE_CONFIG_DIR", raising=False)
            mp_ml3.delenv("PACT_TEST_MEMORY_DIR", raising=False)
            mp_ml3.setenv("PACT_PLUGIN_ROOT", str(l3_m_link))
            rc_ml3 = cli.main(["migrate-state", "--from", str(l3_src), "--to", str(l3_dst)])
            cap_ml3 = capsys.readouterr()
        assert rc_ml3 == cli.EXIT_PROBLEM, (l3_m_lbl, cap_ml3)
        assert cap_ml3.err.startswith("pact: invalid PACT_PLUGIN_ROOT:"), (l3_m_lbl, cap_ml3)
        assert l3_m_frag in cap_ml3.err.lower(), (l3_m_lbl, cap_ml3)
        assert "Traceback" not in cap_ml3.err, (l3_m_lbl, cap_ml3)
        assert "\u202e" not in cap_ml3.err, (l3_m_lbl, cap_ml3)
        # Crucial: failed BEFORE mutating/moving any source entries or creating target!
        assert (l3_src / "sentinel.txt").is_file(), l3_m_lbl
        assert l3_db.is_file(), l3_m_lbl
        assert not l3_dst.exists(), l3_m_lbl
        assert os.readlink(l3_pinned) == str(l3_db), l3_m_lbl

    # R108-TEST-S1 (CLI-09): migrate-state --dry-run WITH an in-source compat symlink and poisoned
    # PACT_PLUGIN_ROOT MUST fail closed upfront BEFORE `if args.dry_run:` prints a dry-run plan!
    for cli09_lbl, cli09_link, cli09_frag in l3_mig_cases:
        with monkeypatch.context() as mp_cli09:
            mp_cli09.setenv("HOME", str(l3_home))
            mp_cli09.delenv("CLAUDE_CONFIG_DIR", raising=False)
            mp_cli09.delenv("PACT_TEST_MEMORY_DIR", raising=False)
            mp_cli09.setenv("PACT_PLUGIN_ROOT", str(cli09_link))
            rc_cli09 = cli.main(
                ["migrate-state", "--from", str(l3_src), "--to", str(l3_dst), "--dry-run"]
            )
            cap_cli09 = capsys.readouterr()
        assert rc_cli09 == cli.EXIT_PROBLEM, (cli09_lbl, cap_cli09)
        assert cap_cli09.out == "", (cli09_lbl, cap_cli09)
        assert cap_cli09.err.startswith("pact: invalid PACT_PLUGIN_ROOT:"), (cli09_lbl, cap_cli09)
        assert cli09_frag in cap_cli09.err.lower(), (cli09_lbl, cap_cli09)
        assert not l3_dst.exists(), cli09_lbl

    # R108-TEST-S1 (CLI-07): migrate-state WITHOUT an in-source compat symlink (`link_relative is None`)
    # succeeds even when PACT_PLUGIN_ROOT is invalid/poisoned.
    cli07_home = l3_mig_root / "cli07-home"
    cli07_home.mkdir()
    cli07_src = l3_mig_root / "cli07-src"
    cli07_src.mkdir()
    (cli07_src / "state.txt").write_text("no-compat-link\n", encoding="utf-8")
    cli07_dst = l3_mig_root / "cli07-dst"
    with monkeypatch.context() as mp_cli07:
        mp_cli07.setenv("HOME", str(cli07_home))
        mp_cli07.delenv("CLAUDE_CONFIG_DIR", raising=False)
        mp_cli07.delenv("PACT_TEST_MEMORY_DIR", raising=False)
        mp_cli07.setenv("PACT_PLUGIN_ROOT", str(l3_m_loop_a))
        rc_cli07 = cli.main(["migrate-state", "--from", str(cli07_src), "--to", str(cli07_dst)])
        cap_cli07 = capsys.readouterr()
    assert rc_cli07 == cli.EXIT_OK, cap_cli07
    assert cap_cli07.err == "", cap_cli07.err
    assert (cli07_dst / "state.txt").read_text(encoding="utf-8") == "no-compat-link\n"

    # R108-SEC-N1: _cmd_migrate_state uses randomized PID+token temp symlinks with FileExistsError
    # retry + cleanup on failure, NEVER touching predictable memory.db.tmp / memory.db.restore.tmp.
    import re as _re_sec_n1

    sec_n1_pred_tmp = l3_pinned.with_name("memory.db.tmp")
    sec_n1_pred_restore = l3_pinned.with_name("memory.db.restore.tmp")
    sec_n1_pred_tmp.write_text("unrelated-pred-tmp\n", encoding="utf-8")
    sec_n1_pred_restore.write_text("unrelated-pred-restore\n", encoding="utf-8")

    # Positive control 1: clean symlink PACT_PLUGIN_ROOT passes upfront validation and migrates cleanly
    # while observing randomized temp symlink name + FileExistsError collision retry.
    l3_clean_pr = l3_mig_root / "clean-pr" / "pact-plugin"
    (l3_clean_pr / "hooks").mkdir(parents=True)
    (l3_clean_pr / "hooks" / "hooks.json").write_text('{"hooks": {}}\n', encoding="utf-8")
    l3_clean_sym = l3_mig_root / "sym-clean-pr"
    l3_clean_sym.symlink_to(l3_clean_pr, target_is_directory=True)
    l3_seen_plugin_roots: list[Path] = []
    sec_n1_seen_symlinks: list[str] = []
    sec_n1_first_collision = [True]
    real_cli_symlink = cli.os.symlink

    def _spy_symlink_retry(src_t: Any, dst_t: Any, *a: Any, **kw: Any) -> None:
        dst_name = Path(dst_t).name
        sec_n1_seen_symlinks.append(dst_name)
        if sec_n1_first_collision[0]:
            sec_n1_first_collision[0] = False
            raise FileExistsError("simulated temp symlink collision")
        real_cli_symlink(src_t, dst_t, *a, **kw)

    with monkeypatch.context() as mp_ml3_ok:
        mp_ml3_ok.setenv("HOME", str(l3_home))
        mp_ml3_ok.delenv("CLAUDE_CONFIG_DIR", raising=False)
        mp_ml3_ok.delenv("PACT_TEST_MEMORY_DIR", raising=False)
        mp_ml3_ok.setenv("PACT_PLUGIN_ROOT", str(l3_clean_sym))
        mp_ml3_ok.setattr(cli.os, "symlink", _spy_symlink_retry)

        def _status_capture(self: Any) -> Any:
            l3_seen_plugin_roots.append(self.plugin_root)
            return SimpleNamespace(exists=True, location=str(l3_pinned.parent))

        mp_ml3_ok.setattr(memory_mod.CliMemoryBackend, "status", _status_capture)
        rc_ml3_ok = cli.main(["migrate-state", "--from", str(l3_src), "--to", str(l3_dst)])
        cap_ml3_ok = capsys.readouterr()
    assert rc_ml3_ok == cli.EXIT_OK, cap_ml3_ok
    assert l3_seen_plugin_roots == [l3_clean_sym], l3_seen_plugin_roots
    assert (l3_dst / "sentinel.txt").is_file()
    assert os.readlink(l3_pinned) == str(l3_dst.resolve() / "memory" / "memory.db")
    assert len(sec_n1_seen_symlinks) == 2, sec_n1_seen_symlinks
    assert sec_n1_seen_symlinks[0] != sec_n1_seen_symlinks[1], sec_n1_seen_symlinks
    fwd_pat = _re_sec_n1.compile(rf"^memory\.db\.{os.getpid()}\.[0-9a-f]{{12}}\.tmp$")
    assert all(fwd_pat.fullmatch(n) for n in sec_n1_seen_symlinks), sec_n1_seen_symlinks
    assert sec_n1_pred_tmp.read_text(encoding="utf-8") == "unrelated-pred-tmp\n"
    assert sec_n1_pred_restore.read_text(encoding="utf-8") == "unrelated-pred-restore\n"
    leftover_fwd = [
        p.name
        for p in l3_pinned.parent.iterdir()
        if p.name.endswith(".tmp") and p.name not in {"memory.db.tmp", "memory.db.restore.tmp"}
    ]
    assert leftover_fwd == [], leftover_fwd

    # R108-SEC-N1 rollback & os.replace failure cleanup: randomized restore temp symlink + zero leftovers.
    l3_dst_fail = l3_mig_root / "dst-fail-sec-n1"
    sec_n1_rb_symlinks: list[str] = []
    real_cli_replace = cli.os.replace

    def _spy_symlink_rb(src_t: Any, dst_t: Any, *a: Any, **kw: Any) -> None:
        sec_n1_rb_symlinks.append(Path(dst_t).name)
        real_cli_symlink(src_t, dst_t, *a, **kw)

    def _fail_first_replace(src_t: Any, dst_t: Any, *a: Any, **kw: Any) -> None:
        if ".restore." not in Path(src_t).name:
            raise OSError("simulated os.replace failure")
        real_cli_replace(src_t, dst_t, *a, **kw)

    with monkeypatch.context() as mp_sec_rb:
        mp_sec_rb.setenv("HOME", str(l3_home))
        mp_sec_rb.delenv("CLAUDE_CONFIG_DIR", raising=False)
        mp_sec_rb.delenv("PACT_TEST_MEMORY_DIR", raising=False)
        mp_sec_rb.setenv("PACT_PLUGIN_ROOT", str(l3_clean_sym))
        mp_sec_rb.setattr(cli.os, "symlink", _spy_symlink_rb)
        mp_sec_rb.setattr(cli.os, "replace", _fail_first_replace)
        rc_sec_rb = cli.main(["migrate-state", "--from", str(l3_dst), "--to", str(l3_dst_fail)])
        cap_sec_rb = capsys.readouterr()
    assert rc_sec_rb == cli.EXIT_PROBLEM, cap_sec_rb
    assert "MIGRATE_STATE_LINK_FAILED" in cap_sec_rb.err, cap_sec_rb.err
    assert len(sec_n1_rb_symlinks) == 2, sec_n1_rb_symlinks
    assert fwd_pat.fullmatch(sec_n1_rb_symlinks[0]), sec_n1_rb_symlinks
    rb_pat = _re_sec_n1.compile(rf"^memory\.db\.restore\.{os.getpid()}\.[0-9a-f]{{12}}\.tmp$")
    assert rb_pat.fullmatch(sec_n1_rb_symlinks[1]), sec_n1_rb_symlinks
    assert sec_n1_pred_tmp.read_text(encoding="utf-8") == "unrelated-pred-tmp\n"
    assert sec_n1_pred_restore.read_text(encoding="utf-8") == "unrelated-pred-restore\n"
    leftover_rb = [
        p.name
        for p in l3_pinned.parent.iterdir()
        if p.name.endswith(".tmp") and p.name not in {"memory.db.tmp", "memory.db.restore.tmp"}
    ]
    assert leftover_rb == [], leftover_rb
    # Exhausting all FileExistsError retries fails closed with sanitized MIGRATE_STATE_LINK_FAILED.
    l3_dst_fail.rename(l3_dst)
    l3_dst_exh = l3_mig_root / "dst-exh-sec-n1"

    def _always_exists_symlink(src_t: Any, dst_t: Any, *a: Any, **kw: Any) -> None:
        if ".restore." not in Path(dst_t).name:
            raise FileExistsError("persistent collision")
        real_cli_symlink(src_t, dst_t, *a, **kw)

    with monkeypatch.context() as mp_sec_exh:
        mp_sec_exh.setenv("HOME", str(l3_home))
        mp_sec_exh.delenv("CLAUDE_CONFIG_DIR", raising=False)
        mp_sec_exh.delenv("PACT_TEST_MEMORY_DIR", raising=False)
        mp_sec_exh.setenv("PACT_PLUGIN_ROOT", str(l3_clean_sym))
        mp_sec_exh.setattr(cli.os, "symlink", _always_exists_symlink)
        rc_sec_exh = cli.main(["migrate-state", "--from", str(l3_dst), "--to", str(l3_dst_exh)])
        cap_sec_exh = capsys.readouterr()
    assert rc_sec_exh == cli.EXIT_PROBLEM, cap_sec_exh
    assert "MIGRATE_STATE_LINK_FAILED" in cap_sec_exh.err, cap_sec_exh.err
    assert "unique temporary symlink" in cap_sec_exh.err, cap_sec_exh.err
    # Restore moved tree back to l3_dst for Positive control 2 below.
    l3_dst_exh.rename(l3_dst)
    sec_n1_pred_tmp.unlink()
    sec_n1_pred_restore.unlink()

    # Positive control 2 (allow_missing=True): unresolved plugin root still permits compat migration.
    l3_dst2 = l3_mig_root / "dst2"
    with monkeypatch.context() as mp_ml3_none:
        mp_ml3_none.setenv("HOME", str(l3_home))
        mp_ml3_none.delenv("CLAUDE_CONFIG_DIR", raising=False)
        mp_ml3_none.delenv("PACT_TEST_MEMORY_DIR", raising=False)
        mp_ml3_none.delenv("PACT_PLUGIN_ROOT", raising=False)
        mp_ml3_none.setattr(cli, "resolve_plugin_root", lambda **_kw: None)
        rc_ml3_none = cli.main(["migrate-state", "--from", str(l3_dst), "--to", str(l3_dst2)])
        cap_ml3_none = capsys.readouterr()
    assert rc_ml3_none == cli.EXIT_OK, cap_ml3_none
    assert (l3_dst2 / "sentinel.txt").is_file()
    assert os.readlink(l3_pinned) == str(l3_dst2.resolve() / "memory" / "memory.db")


def test_r81_cold_n2_install_help_documents_enforce_gate_shadow_and_enforce_opt_in(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R81-Cold-N2 & R81-Cold-S2: `pact install --help` documents `--enforce-gate` for both shadow mode and `--mode enforce` opt-in across terminal widths, and `--mode off --enforce-gate ... --venv` fails before `ensure_venv()`."""
    import re

    from pact_harness.install import venv as venv_mod

    for cols in ("80", "200"):
        with monkeypatch.context() as mp_help:
            mp_help.setenv("COLUMNS", cols)
            with pytest.raises(SystemExit) as caught:
                cli.main(["install", "--help"])
            assert caught.value.code == 0
            raw_out = capsys.readouterr().out
        help_text = " ".join(re.sub(r"(?<=\w)-\n\s*(?=\w)", "-", raw_out).split())
        assert "--enforce-gate GATE" in help_text, (cols, help_text)
        assert "shadow mode" in help_text, (cols, help_text)
        assert "--mode enforce" in help_text, (cols, help_text)
        assert "opt in an auto-shadowed gate under --mode enforce" in help_text, (cols, help_text)

    # R81-Cold-S2 pre-venv guard: forwarding mode= to preflight_install_destination() ensures
    # `--mode off --enforce-gate git_commit_check --venv` fails BEFORE ensure_venv() runs.
    agy_home = tmp_path / "r81-off-agy"
    state_root = tmp_path / "r81-off-state"
    agy_home.mkdir()
    state_root.mkdir()
    ensure_venv_calls: list[tuple[tuple[object, ...], dict[str, object]]] = []
    orig_ensure_venv = venv_mod.ensure_venv

    def _spy_ensure_venv(*args: object, **kwargs: object) -> object:
        ensure_venv_calls.append((args, kwargs))
        return orig_ensure_venv(*args, **kwargs)

    with monkeypatch.context() as mp_off:
        mp_off.setattr(venv_mod, "ensure_venv", _spy_ensure_venv)
        rc_off = cli.main(
            [
                "install",
                "antigravity",
                "--antigravity-home",
                str(agy_home),
                "--state-root",
                str(state_root),
                "--mode",
                "off",
                "--enforce-gate",
                "git_commit_check",
                "--venv",
                "--no-skills",
                "--no-mcp",
            ]
        )
        cap_off = capsys.readouterr()
    assert rc_off == cli.EXIT_PROBLEM, cap_off
    assert ensure_venv_calls == [], f"ensure_venv must not run on --mode off + --enforce-gate: {ensure_venv_calls}"
    assert not (state_root / "venv").exists()
    assert not (agy_home / "plugins").exists()
    assert "--enforce-gate" in cap_off.err and "--mode off" in cap_off.err, cap_off.err
