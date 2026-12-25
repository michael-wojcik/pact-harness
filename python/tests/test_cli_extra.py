"""The planned CLI verbs that are not part of a milestone slice of their own."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from pact_harness import cli, paths

FORCE_PUSH = {
    "hook_event_name": "PreToolUse",
    "session_id": "sess-cli",
    "cwd": ".",
    "tool_name": "Bash",
    "tool_input": {"command": "git push --force origin main"},
}


def pin_plugin_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    candidate = paths.resolve_plugin_root(env={}, harness_root=root)
    if candidate is None or not candidate.is_dir():
        pytest.skip("vendored submodule not checked out")
    return candidate


def run_cli(monkeypatch: pytest.MonkeyPatch, capsys, argv, stdin: str = ""):
    monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
    code = cli.main(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def isolate_doctor_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Give a doctor run a throwaway home.

    On a machine whose memory store has been migrated, the real
    ~/.claude/pact-memory/memory.db is a compat symlink into the live PACT_HOME;
    doctor correctly reports that as drift against a temp state root, so a
    doctor test must never inherit the real home.
    """
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("PACT_TEST_MEMORY_DIR", raising=False)
    return home


#: The host-native tools PACT's task/messaging vocabulary needs in the lead's
#: agent-scoped view. The adapter supplies no fallback (G-21), so a readiness
#: check must require every one of them.
REQUIRED_AGENT_TOOLS = (
    "list_agents",
    "send_message",
    "team_task_create",
    "team_task_get",
    "team_task_list",
    "team_task_update",
    "wait_agent",
)


def agent_tool_capture(names=None) -> dict[str, object]:
    """A fresh agent-scoped capture carrying every required host tool."""
    return {
        "capturedAt": "2026-12-02T00:00:00Z",
        "scope": "agent",
        "names": list(REQUIRED_AGENT_TOOLS if names is None else names),
    }


def write_dsh_activation(state: Path, **overrides) -> Path:
    """Write a complete, ready DSH activation record under ``state``.

    Readiness fails closed, so doctor tests that are not about the readiness
    gate itself must seed the evidence a real mounted session records.
    """
    record = state / "pact-harness" / "dsh-activation.json"
    record.parent.mkdir(parents=True, exist_ok=True)
    payload: dict[str, object] = {
        "schemaVersion": 1,
        "mode": "shadow",
        "enforceGates": ["merge_guard_pre", "git_commit_check"],
        "gates": {},
        "tools": agent_tool_capture(),
        "services": {"agentTeams": True, "subagents": True, "tools": True},
    }
    payload.update(overrides)
    record.write_text(json.dumps(payload))
    return record


def run_dsh_doctor_json(monkeypatch: pytest.MonkeyPatch, capsys, tmp_path: Path, state: Path):
    """Run JSON doctor against an isolated state root and decode its report."""
    from pact_harness.paths import StateRoot

    monkeypatch.setattr(
        "pact_harness.cli.resolve_state_root",
        lambda **kwargs: StateRoot(path=state, source="test"),
    )
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh"))
    monkeypatch.setattr(
        "pact_harness.install.dsh.resolve_dsh_home", lambda *args, **kwargs: tmp_path / "dsh"
    )
    code, out, err = run_cli(monkeypatch, capsys, ["doctor", "--adapter", "dsh", "--json"])
    return code, json.loads(out), err


def test_hook_runs_one_registration(monkeypatch, capsys) -> None:
    plugin = pin_plugin_root()
    frame = dict(FORCE_PUSH)
    frame["cwd"] = str(plugin.parents[1])
    code, out, err = run_cli(
        monkeypatch, capsys, ["hook", "merge_guard_pre", "--plugin-root", str(plugin)], json.dumps(frame)
    )
    assert code == 0, err
    payload = json.loads(out)
    assert payload["registration"]["hook"] == "merge_guard_pre"
    assert payload["problem"] is None
    assert any(item["kind"] == "deny" for item in payload["directives"]), payload["directives"]


def test_hook_raw_reports_the_process_result(monkeypatch, capsys) -> None:
    plugin = pin_plugin_root()
    frame = dict(FORCE_PUSH)
    frame["cwd"] = str(plugin.parents[1])
    code, out, err = run_cli(
        monkeypatch,
        capsys,
        ["hook", "merge_guard_pre", "--plugin-root", str(plugin), "--raw"],
        json.dumps(frame),
    )
    assert code == 0, err
    payload = json.loads(out)
    assert set(payload) == {"hook", "event", "exit", "duration_ms", "stdout", "stderr"}


def test_hook_runs_a_matcher_gated_hook_when_no_tool_name_resolves(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    plugin = pin_plugin_root()
    frame = {"hook_event_name": "PostToolUse", "tool_input": "nope"}
    code, out, err = run_cli(
        monkeypatch,
        capsys,
        [
            "hook",
            "track_files",
            "--adapter",
            "claude-code",
            "--passthrough",
            "--plugin-root",
            str(plugin),
            "--state-root",
            str(tmp_path),
        ],
        json.dumps(frame),
    )
    assert code == 0, err
    assert out.strip() == '{"suppressOutput": true}'


def test_hook_rejects_an_unknown_name(monkeypatch, capsys) -> None:
    plugin = pin_plugin_root()
    code, out, err = run_cli(
        monkeypatch, capsys, ["hook", "no_such_gate", "--plugin-root", str(plugin)], json.dumps(FORCE_PUSH)
    )
    assert code != 0
    assert "no registration named" in err


def test_hook_rejects_unreadable_stdin(monkeypatch, capsys) -> None:
    plugin = pin_plugin_root()
    code, out, err = run_cli(
        monkeypatch, capsys, ["hook", "merge_guard_pre", "--plugin-root", str(plugin)], "{not json"
    )
    assert code != 0
    assert "not JSON" in err


def test_install_claude_code_reports_native_mode(monkeypatch, capsys) -> None:
    code, out, err = run_cli(monkeypatch, capsys, ["install", "claude-code"])
    assert code == 0, err
    assert "nothing to install" in out
    assert "35 registrations" in out


def test_bridged_mode_requires_its_own_directory(monkeypatch, capsys) -> None:
    code, out, err = run_cli(monkeypatch, capsys, ["install", "claude-code", "--mode", "bridged"])
    assert code != 0
    assert "pass --target" in err


def test_doctor_reports_modules_and_the_last_activation(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    from pact_harness.paths import StateRoot

    state = tmp_path / "state"
    record = state / "pact-harness" / "dsh-activation.json"
    record.parent.mkdir(parents=True)
    record.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "mode": "shadow",
                "activatedAt": "2026-11-24T19:48:36.085Z",
                "enforceGates": ["merge_guard_pre", "git_commit_check"],
            }
        )
    )
    monkeypatch.setattr(
        "pact_harness.cli.resolve_state_root",
        lambda **kwargs: StateRoot(path=state, source="test"),
    )
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh"))
    code, out, err = run_cli(monkeypatch, capsys, ["doctor", "--adapter", "dsh", "--json"])
    payload = json.loads(out)
    assert payload["modules"] is not None
    assert len(payload["modules"]) == 29
    async_modules = {module["hook"] for module in payload["modules"] if module["async"]}
    assert async_modules == {"file_tracker", "pin_marker_writer", "session_end"}
    assert payload["activation"]["mode"] == "shadow"
    assert payload["activation_error"] is None


def test_migrate_state_moves_a_root(tmp_path: Path, monkeypatch, capsys) -> None:
    source = tmp_path / "old"
    (source / "sessions").mkdir(parents=True)
    (source / "sessions" / "one.json").write_text("{}")
    target = tmp_path / "new"
    code, out, err = run_cli(
        monkeypatch, capsys, ["migrate-state", "--from", str(source), "--to", str(target)]
    )
    assert code == 0, err
    assert (target / "sessions" / "one.json").is_file()
    assert not source.exists()


def test_migrate_state_dry_run_moves_nothing(tmp_path: Path, monkeypatch, capsys) -> None:
    source = tmp_path / "old"
    source.mkdir()
    (source / "file.txt").write_text("x")
    target = tmp_path / "new"
    code, out, err = run_cli(
        monkeypatch,
        capsys,
        ["migrate-state", "--from", str(source), "--to", str(target), "--dry-run"],
    )
    assert code == 0
    assert "would move" in out
    assert (source / "file.txt").is_file()
    assert not target.exists()


def test_migrate_state_refuses_a_partial_move(tmp_path: Path, monkeypatch, capsys) -> None:
    source = tmp_path / "old"
    (source / "sessions").mkdir(parents=True)
    target = tmp_path / "new"
    (target / "sessions").mkdir(parents=True)
    code, out, err = run_cli(
        monkeypatch, capsys, ["migrate-state", "--from", str(source), "--to", str(target)]
    )
    assert code != 0
    assert "refusing a partial move" in err
    assert (source / "sessions").is_dir()


def test_migrate_state_rejects_nested_targets(tmp_path: Path, monkeypatch, capsys) -> None:
    source = tmp_path / "old"
    source.mkdir()
    code, out, err = run_cli(
        monkeypatch, capsys, ["migrate-state", "--from", str(source), "--to", str(source / "inner")]
    )
    assert code != 0
    assert "must not contain" in err


def test_doctor_reports_the_catalog_and_the_gate_matrix(tmp_path: Path, monkeypatch, capsys) -> None:
    from pact_harness.paths import StateRoot

    state = tmp_path / "state"
    monkeypatch.setattr(
        "pact_harness.cli.resolve_state_root",
        lambda **kwargs: StateRoot(path=state, source="test"),
    )
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setattr(
        "pact_harness.install.dsh.resolve_dsh_home", lambda *args, **kwargs: tmp_path / "dsh"
    )
    code, out, err = run_cli(monkeypatch, capsys, ["doctor", "--adapter", "dsh", "--json"])
    payload = json.loads(out)
    assert payload["gate_matrix_error"] is None
    assert payload["gates"]["enforced"] == ["merge_guard_pre", "git_commit_check"]
    # PR #65 demotes merge_guard_pre's static promotion declaration to eligible:false
    # under its archived-R38-receipt blocker while keeping its runtime enforcement.
    # Doctor counts that static governance declaration truthfully as ineligible.
    assert payload["gates"]["ineligible"] == 14
    assert payload["gates"]["rows"][0]["parity"] == "proven"
    assert payload["gates"]["source"] == "default"
    catalog = payload["tool_catalog"]
    assert catalog is not None
    assert catalog["failures"] == []
    assert catalog["summary"]["declared"] >= 50
    assert catalog["summary"]["unverified"] == 2
    assert any("catalog_row_unverified" in warning for warning in payload["warnings"])


def test_doctor_text_prints_the_catalog_and_gate_matrix(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    from pact_harness.paths import StateRoot

    isolate_doctor_home(monkeypatch, tmp_path)

    state = tmp_path / "state"
    monkeypatch.setattr(
        "pact_harness.cli.resolve_state_root",
        lambda **kwargs: StateRoot(path=state, source="test"),
    )
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setattr(
        "pact_harness.install.dsh.resolve_dsh_home", lambda *args, **kwargs: tmp_path / "dsh"
    )
    write_dsh_activation(state)
    code, out, err = run_cli(monkeypatch, capsys, ["doctor", "--adapter", "dsh"])
    assert code == 0, err
    assert "tool catalog : " in out
    # Two gates remain enforced at runtime; merge_guard_pre's promotion declaration
    # is now static eligible:false (PR #65), so doctor reports 14 ineligible.
    assert "gate matrix : 15 controls (13 gates + 2 policies), 2 enforced, 14 ineligible" in out
    # The seeded record is the realistic mounted-session evidence; readiness
    # no longer lets an absent record fall through to the default-mode view.
    assert "(global mode source: activation)" in out
    assert "  merge_guard_pre" in out


def test_doctor_reports_the_claim_matrix(tmp_path: Path, monkeypatch, capsys) -> None:
    """P6 §1.9: the claim matrix renders as a summary plus one line per row."""
    from pact_harness.paths import StateRoot

    isolate_doctor_home(monkeypatch, tmp_path)

    state = tmp_path / "state"
    monkeypatch.setattr(
        "pact_harness.cli.resolve_state_root",
        lambda **kwargs: StateRoot(path=state, source="test"),
    )
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setattr(
        "pact_harness.install.dsh.resolve_dsh_home", lambda *args, **kwargs: tmp_path / "dsh"
    )
    write_dsh_activation(state)
    code, out, err = run_cli(monkeypatch, capsys, ["doctor", "--adapter", "dsh", "--json"])
    payload = json.loads(out)
    claim_matrix = payload["claim_matrix"]
    assert claim_matrix is not None, payload["warnings"]
    assert claim_matrix["failures"] == [], claim_matrix["failures"]
    summary = claim_matrix["summary"]
    assert summary["rows"] == 30
    assert summary["claimed"] == 23
    assert summary["unproven"] == 0
    assert summary["declared_unsupported"] == 7
    assert summary["evidence_profile"]["captureScope"] == "sdk-bindings"
    assert code == 0, payload["errors"]

    code, out, err = run_cli(monkeypatch, capsys, ["doctor", "--adapter", "dsh"])
    assert code == 0, err
    assert "claim matrix : 30 rows (23 claimed, 0 unproven, 7 declared-unsupported)" in out
    assert "evidence profile pact @ 0.2.2-rc.5, sdk-bindings capture" in out
    assert "  event.session.start" in out
    assert "  native.transcript" in out


def test_doctor_reports_an_unreadable_claim_matrix_as_a_warning(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """S1: a non-UTF-8 matrix is the documented warning, not a traceback."""
    from pact_harness.adapters.dsh import DshAdapter
    from pact_harness.paths import StateRoot

    isolate_doctor_home(monkeypatch, tmp_path)
    state = tmp_path / "state"
    monkeypatch.setattr(
        "pact_harness.cli.resolve_state_root",
        lambda **kwargs: StateRoot(path=state, source="test"),
    )
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setattr(
        "pact_harness.install.dsh.resolve_dsh_home", lambda *args, **kwargs: tmp_path / "dsh"
    )
    broken = tmp_path / "claim-matrix.json"
    broken.write_bytes(b'{"schemaVersion": 1, "adapter": "' + bytes([255]) + b'"}')
    monkeypatch.setattr(DshAdapter, "claim_matrix", str(broken))
    write_dsh_activation(state)

    code, out, err = run_cli(monkeypatch, capsys, ["doctor", "--adapter", "dsh", "--json"])
    payload = json.loads(out)
    assert payload["claim_matrix"] is None
    assert any(
        warning.startswith("claim matrix unavailable:") for warning in payload["warnings"]
    ), payload["warnings"]
    assert code == 0, payload["errors"]


def test_doctor_reports_the_plugin_bundles_as_declared_or_mounted(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """C2 (P6 §6): mounted vs declared-not-mounted; a legacy record is unknown."""
    from pact_harness.paths import StateRoot

    isolate_doctor_home(monkeypatch, tmp_path)

    state = tmp_path / "state"
    monkeypatch.setattr(
        "pact_harness.cli.resolve_state_root",
        lambda **kwargs: StateRoot(path=state, source="test"),
    )
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setattr(
        "pact_harness.install.dsh.resolve_dsh_home", lambda *args, **kwargs: tmp_path / "dsh"
    )
    def assert_bundles(expected: dict, text: str) -> None:
        code, out, err = run_cli(monkeypatch, capsys, ["doctor", "--adapter", "dsh", "--json"])
        payload = json.loads(out)
        assert payload["bundles"] == expected
        code, out, err = run_cli(monkeypatch, capsys, ["doctor", "--adapter", "dsh"])
        assert code == 0, err
        assert text in out

    # 1. A ready record from an older bridge: nothing was probed, so nothing
    # is asserted (absence of the record itself is covered by the fail-closed
    # readiness tests below).
    record = write_dsh_activation(state)
    assert_bundles(
        {"plugin_market": None, "plugin_manager": None, "source": "legacy"},
        "bundles      : plugin market not probed by this record; "
        "plugin manager not probed by this record (PACT never invokes it)",
    )

    # 2. A record from a bridge that predates the bundle probe: legacy, null flags.
    record.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "mode": "shadow",
                "tools": agent_tool_capture(),
                "services": {
                    "agentTeams": True,
                    "subagents": True,
                    "tools": True,
                    "sandboxPolicy": True,
                },
            }
        )
    )
    assert_bundles(
        {"plugin_market": None, "plugin_manager": None, "source": "legacy"},
        "bundles      : plugin market not probed by this record; "
        "plugin manager not probed by this record (PACT never invokes it)",
    )

    # 3. A probed record marking both declared-but-not-mounted.
    record.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "mode": "shadow",
                "tools": agent_tool_capture(),
                "services": {
                    "agentTeams": True,
                    "subagents": True,
                    "tools": True,
                    "pluginMarket": False,
                    "pluginManager": False,
                },
            }
        )
    )
    assert_bundles(
        {"plugin_market": False, "plugin_manager": False, "source": "services"},
        "bundles      : plugin market not mounted (probed); "
        "plugin manager not mounted (probed) (PACT never invokes it)",
    )

    # 4. A probed record marking both mounted.
    record.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "mode": "shadow",
                "tools": agent_tool_capture(),
                "services": {
                    "agentTeams": True,
                    "subagents": True,
                    "tools": True,
                    "pluginMarket": True,
                    "pluginManager": True,
                },
            }
        )
    )
    assert_bundles(
        {"plugin_market": True, "plugin_manager": True, "source": "services"},
        "bundles      : plugin market mounted; plugin manager mounted",
    )


def test_doctor_errors_when_the_task_board_is_not_mounted(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    from pact_harness.paths import StateRoot

    state = tmp_path / "state"
    record = state / "pact-harness" / "dsh-activation.json"
    record.parent.mkdir(parents=True)
    record.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "mode": "shadow",
                "enforceGates": ["merge_guard_pre", "git_commit_check"],
                "gates": {},
                "services": {"agentTeams": False, "subagents": True, "tools": True},
            }
        )
    )
    monkeypatch.setattr(
        "pact_harness.cli.resolve_state_root",
        lambda **kwargs: StateRoot(path=state, source="test"),
    )
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setattr(
        "pact_harness.install.dsh.resolve_dsh_home", lambda *args, **kwargs: tmp_path / "dsh"
    )
    code, out, err = run_cli(monkeypatch, capsys, ["doctor", "--adapter", "dsh", "--json"])
    payload = json.loads(out)
    assert code != 0
    unavailable = [e for e in payload["errors"] if "task board unavailable" in e]
    assert unavailable, payload["errors"]
    assert unavailable == [
        "task board unavailable: agentTeams is not mounted; "
        "PACT provides no fallback task tools (G-21)"
    ]
    # G-21: PACT supplies no fallback task tools, so doctor must never claim
    # that some fallback is required or available.
    assert not any("fallback tools are required" in error for error in payload["errors"])


def test_doctor_blocks_when_a_required_host_tool_is_missing(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """A mounted board is not enough: the lead must be able to see its tools."""
    from pact_harness.paths import StateRoot

    isolate_doctor_home(monkeypatch, tmp_path)

    state = tmp_path / "state"
    record = state / "pact-harness" / "dsh-activation.json"
    record.parent.mkdir(parents=True)
    record.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "mode": "shadow",
                "enforceGates": ["merge_guard_pre", "git_commit_check"],
                "gates": {},
                "tools": agent_tool_capture(
                    name for name in REQUIRED_AGENT_TOOLS if name != "team_task_create"
                ),
                "services": {"agentTeams": True, "subagents": True, "tools": True},
            }
        )
    )
    monkeypatch.setattr(
        "pact_harness.cli.resolve_state_root",
        lambda **kwargs: StateRoot(path=state, source="test"),
    )
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh"))
    code, out, err = run_cli(monkeypatch, capsys, ["doctor", "--adapter", "dsh", "--json"])
    payload = json.loads(out)
    assert code != 0
    missing = [error for error in payload["errors"] if "team_task_create" in error]
    assert missing, payload["errors"]
    assert "missing" in missing[0]
    # The error names the exact missing host capability, not the whole catalog.
    assert "send_message" not in missing[0]


def test_doctor_fails_closed_without_an_agent_scoped_capture(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """No fresh capture means readiness was never verified -- not ready."""
    from pact_harness.paths import StateRoot

    isolate_doctor_home(monkeypatch, tmp_path)

    state = tmp_path / "state"
    record = state / "pact-harness" / "dsh-activation.json"
    record.parent.mkdir(parents=True)
    record.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "mode": "shadow",
                "enforceGates": ["git_commit_check"],
                "gates": {},
                "services": {"agentTeams": True, "subagents": True, "tools": True},
            }
        )
    )
    monkeypatch.setattr(
        "pact_harness.cli.resolve_state_root",
        lambda **kwargs: StateRoot(path=state, source="test"),
    )
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh"))
    code, out, err = run_cli(monkeypatch, capsys, ["doctor", "--adapter", "dsh", "--json"])
    payload = json.loads(out)
    assert code != 0
    assert any(
        "readiness unverified" in error and "agent-scoped" in error
        for error in payload["errors"]
    ), payload["errors"]


def test_doctor_rejects_a_global_capture_as_tool_readiness(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """The deployment-global view is the structural subset, not the lead's list."""
    from pact_harness.paths import StateRoot

    isolate_doctor_home(monkeypatch, tmp_path)

    state = tmp_path / "state"
    record = state / "pact-harness" / "dsh-activation.json"
    record.parent.mkdir(parents=True)
    capture = agent_tool_capture()
    capture["scope"] = "global"
    record.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "mode": "shadow",
                "enforceGates": ["git_commit_check"],
                "gates": {},
                "tools": capture,
                "services": {"agentTeams": True, "subagents": True, "tools": True},
            }
        )
    )
    monkeypatch.setattr(
        "pact_harness.cli.resolve_state_root",
        lambda **kwargs: StateRoot(path=state, source="test"),
    )
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh"))
    code, out, err = run_cli(monkeypatch, capsys, ["doctor", "--adapter", "dsh", "--json"])
    payload = json.loads(out)
    assert code != 0
    assert any(
        "readiness unverified" in error and "global" in error
        for error in payload["errors"]
    ), payload["errors"]


def test_doctor_accepts_an_agent_scoped_capture_with_every_required_tool(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    from pact_harness.paths import StateRoot

    isolate_doctor_home(monkeypatch, tmp_path)

    state = tmp_path / "state"
    record = state / "pact-harness" / "dsh-activation.json"
    record.parent.mkdir(parents=True)
    record.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "mode": "shadow",
                "enforceGates": ["git_commit_check"],
                "gates": {},
                "tools": agent_tool_capture(),
                "services": {"agentTeams": True, "subagents": True, "tools": True},
            }
        )
    )
    monkeypatch.setattr(
        "pact_harness.cli.resolve_state_root",
        lambda **kwargs: StateRoot(path=state, source="test"),
    )
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh"))
    code, out, err = run_cli(monkeypatch, capsys, ["doctor", "--adapter", "dsh", "--json"])
    payload = json.loads(out)
    assert code == 0, payload["errors"]
    assert not any("readiness" in error for error in payload["errors"])


def test_dsh_adapter_required_agent_tools_match_the_host_vocabulary() -> None:
    from pact_harness.adapters.dsh import DshAdapter

    assert tuple(DshAdapter.required_agent_tools) == REQUIRED_AGENT_TOOLS
    assert len(set(REQUIRED_AGENT_TOOLS)) == len(REQUIRED_AGENT_TOOLS)


@pytest.mark.parametrize("missing_tool", REQUIRED_AGENT_TOOLS)
def test_doctor_rejects_a_capture_missing_each_required_host_tool(
    tmp_path: Path, monkeypatch, capsys, missing_tool: str
) -> None:
    """F-08: no required tool can silently disappear from the readiness check."""
    isolate_doctor_home(monkeypatch, tmp_path)
    state = tmp_path / "state"
    write_dsh_activation(
        state,
        tools=agent_tool_capture(name for name in REQUIRED_AGENT_TOOLS if name != missing_tool),
    )
    code, payload, _ = run_dsh_doctor_json(monkeypatch, capsys, tmp_path, state)
    assert code != 0
    failed = [
        error
        for error in payload["errors"]
        if "task tool readiness failed" in error and missing_tool in error
    ]
    assert failed, payload["errors"]
    assert "missing required host tool(s)" in failed[0]
    for present in REQUIRED_AGENT_TOOLS:
        if present != missing_tool:
            assert present not in failed[0]


def test_doctor_fails_closed_without_any_activation_record(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """F-02: an absent record is not evidence of readiness."""
    isolate_doctor_home(monkeypatch, tmp_path)
    state = tmp_path / "state"
    assert not (state / "pact-harness" / "dsh-activation.json").exists()
    code, payload, _ = run_dsh_doctor_json(monkeypatch, capsys, tmp_path, state)
    assert code != 0
    assert any(
        "task tool readiness unverified" in error
        and "no readable DSH activation record" in error
        and "team_task_create" in error
        for error in payload["errors"]
    ), payload["errors"]


def test_doctor_fails_closed_on_a_garbled_activation_record(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    isolate_doctor_home(monkeypatch, tmp_path)
    state = tmp_path / "state"
    record = state / "pact-harness" / "dsh-activation.json"
    record.parent.mkdir(parents=True)
    record.write_text('{"schemaVersion": 1, "mode": "shadow",')
    code, payload, _ = run_dsh_doctor_json(monkeypatch, capsys, tmp_path, state)
    assert code != 0
    assert any(
        "task tool readiness unverified" in error and "activation record" in error
        for error in payload["errors"]
    ), payload["errors"]


@pytest.mark.parametrize("raw", ["[]", "null", '"ready"', "42", "true"])
def test_doctor_fails_closed_on_a_non_object_activation_record(
    tmp_path: Path, monkeypatch, capsys, raw: str
) -> None:
    isolate_doctor_home(monkeypatch, tmp_path)
    state = tmp_path / "state"
    record = state / "pact-harness" / "dsh-activation.json"
    record.parent.mkdir(parents=True)
    record.write_text(raw)
    code, payload, _ = run_dsh_doctor_json(monkeypatch, capsys, tmp_path, state)
    assert code != 0
    assert any(
        "task tool readiness unverified" in error and "no readable DSH activation record" in error
        for error in payload["errors"]
    ), payload["errors"]


def test_doctor_fails_closed_when_the_services_block_is_absent(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    isolate_doctor_home(monkeypatch, tmp_path)
    state = tmp_path / "state"
    record = state / "pact-harness" / "dsh-activation.json"
    record.parent.mkdir(parents=True)
    record.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "mode": "shadow",
                "tools": agent_tool_capture(),
            }
        )
    )
    code, payload, _ = run_dsh_doctor_json(monkeypatch, capsys, tmp_path, state)
    assert code != 0
    assert any(
        "task tool readiness unverified" in error
        and "no services block" in error
        and "team_task_list" in error
        for error in payload["errors"]
    ), payload["errors"]


@pytest.mark.parametrize(
    ("services", "fragment"),
    [
        (None, "no services block"),
        ("mounted", "no services block"),
        ([], "no services block"),
        ({"subagents": True, "tools": True}, "does not report services.agentTeams"),
        ({"agentTeams": "true"}, "not a boolean"),
        ({"agentTeams": 1}, "not a boolean"),
        ({"agentTeams": 0}, "not a boolean"),
        ({"agentTeams": None}, "not a boolean"),
    ],
)
def test_doctor_fails_closed_on_incomplete_task_board_evidence(
    tmp_path: Path, monkeypatch, capsys, services, fragment: str
) -> None:
    """F-02: missing/null/non-boolean agentTeams evidence cannot prove readiness."""
    isolate_doctor_home(monkeypatch, tmp_path)
    state = tmp_path / "state"
    write_dsh_activation(state, services=services)
    code, payload, _ = run_dsh_doctor_json(monkeypatch, capsys, tmp_path, state)
    assert code != 0
    assert any(
        "task tool readiness unverified" in error and fragment in error
        for error in payload["errors"]
    ), payload["errors"]


@pytest.mark.parametrize("mode", ["OFF", "off ", "shadow", ""])
def test_doctor_does_not_exempt_unrecognized_or_active_modes(
    tmp_path: Path, monkeypatch, capsys, mode: str
) -> None:
    isolate_doctor_home(monkeypatch, tmp_path)
    state = tmp_path / "state"
    write_dsh_activation(state, mode=mode, services=None, tools=None)
    code, payload, _ = run_dsh_doctor_json(monkeypatch, capsys, tmp_path, state)
    assert code != 0
    assert any(
        "task tool readiness unverified" in error for error in payload["errors"]
    ), payload["errors"]


def test_doctor_fails_closed_when_a_mode_off_record_lacks_task_board_evidence(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """R03-F-01: a fabricated mode-off record is not readiness evidence.

    A real off-mode install writes no activation record (apply() returns
    before wiring or recording), so the missing-record error is the contract
    for that install. A legacy or hand-written record labelled off earns no
    exemption and must still prove the mounted board and agent-scoped tools.
    """
    isolate_doctor_home(monkeypatch, tmp_path)
    state = tmp_path / "state"
    write_dsh_activation(state, mode="off", services=None, tools=None)
    code, payload, err = run_dsh_doctor_json(monkeypatch, capsys, tmp_path, state)
    assert code != 0, (payload["errors"], err)
    assert any(
        "task tool readiness unverified" in error and "no services block" in error
        for error in payload["errors"]
    ), payload["errors"]


def test_doctor_reports_a_gate_env_conflict_from_the_activation_record(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    from pact_harness.paths import StateRoot

    isolate_doctor_home(monkeypatch, tmp_path)

    state = tmp_path / "state"
    record = state / "pact-harness" / "dsh-activation.json"
    record.parent.mkdir(parents=True)
    record.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "mode": "shadow",
                "enforceGates": ["merge_guard_pre", "git_commit_check"],
                "gates": {"dispatch_gate": "enforce"},
                "vendorModes": {"PACT_DISPATCH_INLINE_MISSION_MODE": "warn"},
                "tools": agent_tool_capture(),
                "services": {"agentTeams": True, "subagents": True, "tools": True},
            }
        )
    )
    monkeypatch.setattr(
        "pact_harness.cli.resolve_state_root",
        lambda **kwargs: StateRoot(path=state, source="test"),
    )
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setattr(
        "pact_harness.install.dsh.resolve_dsh_home", lambda *args, **kwargs: tmp_path / "dsh"
    )
    code, out, err = run_cli(monkeypatch, capsys, ["doctor", "--adapter", "dsh", "--json"])
    payload = json.loads(out)
    assert any(
        warning.startswith(
            "gate_env_conflict: dispatch_gate bridge=enforce PACT_DISPATCH_INLINE_MISSION_MODE=warn"
        )
        for warning in payload["warnings"]
    ), payload["warnings"]
    # B1: runtime enforcement of an unproven gate is a warning, not an error.
    assert any(
        warning == "gate_enforced_without_parity_runtime: dispatch_gate (source: activation)"
        for warning in payload["warnings"]
    ), payload["warnings"]
    row = next(row for row in payload["gates"]["rows"] if row["gate"] == "dispatch_gate")
    assert row["mode"] == "enforce"
    assert not any("gate_enforced_without_parity:" in error for error in payload["errors"])
    assert code == 0, payload["errors"]


def test_doctor_fails_for_an_incomplete_tool_catalog(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    from pact_harness.paths import StateRoot

    catalog_file = tmp_path / "tool-catalog.json"
    catalog_file.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "observed": {"dshVersion": "test", "profile": "pact", "at": "2026-12-02"},
                "snapshot": {"source": "test", "tools": ["bash"]},
                "unsupportedCanonical": [],
                "tools": [
                    {
                        "native": "bash",
                        "canonical": "Bash",
                        "mutating": True,
                        "channel": "tool",
                        "policy": "gated",
                        "gate": "merge_guard_pre",
                        "appliesTo": ["dsh"],
                        "availability": "live",
                        "evidence": "witness",
                    }
                ],
            }
        )
    )
    monkeypatch.setattr(
        "pact_harness.adapters.dsh.DshAdapter.tool_catalog", str(catalog_file)
    )
    state = tmp_path / "state"
    monkeypatch.setattr(
        "pact_harness.cli.resolve_state_root",
        lambda **kwargs: StateRoot(path=state, source="test"),
    )
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setattr(
        "pact_harness.install.dsh.resolve_dsh_home", lambda *args, **kwargs: tmp_path / "dsh"
    )
    code, out, err = run_cli(monkeypatch, capsys, ["doctor", "--adapter", "dsh", "--json"])
    payload = json.loads(out)
    assert code != 0
    assert any(
        error.startswith("mutating_tool_unmapped:") for error in payload["errors"]
    ), payload["errors"]


def test_doctor_reports_live_tool_drift_from_the_activation_record(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    from pact_harness.paths import StateRoot

    state = tmp_path / "state"
    record = state / "pact-harness" / "dsh-activation.json"
    record.parent.mkdir(parents=True)
    record.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "mode": "shadow",
                "enforceGates": ["merge_guard_pre", "git_commit_check"],
                "gates": {},
                "tools": {"capturedAt": "2026-12-02T00:00:00Z", "names": ["bash", "phantom_tool"]},
                "services": {"agentTeams": True, "subagents": True, "tools": True},
            }
        )
    )
    monkeypatch.setattr(
        "pact_harness.cli.resolve_state_root",
        lambda **kwargs: StateRoot(path=state, source="test"),
    )
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setattr(
        "pact_harness.install.dsh.resolve_dsh_home", lambda *args, **kwargs: tmp_path / "dsh"
    )
    code, out, err = run_cli(monkeypatch, capsys, ["doctor", "--adapter", "dsh", "--json"])
    payload = json.loads(out)
    assert "live_tool_not_in_catalog: phantom_tool" in payload["warnings"]
    assert any(
        warning.startswith("catalog_tool_not_live: ") for warning in payload["warnings"]
    )
    # P6 §2.6: this record predates the scope field, so the doctor says so
    # instead of silently treating the capture as global or agent.
    assert (
        "catalog_capture_scope_unknown: the activation record predates the scope field"
        in payload["warnings"]
    )


def test_a_claude_code_doctor_is_not_failed_by_dsh_activation_state(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    # S6: the gate-matrix block is adapter-scoped. A DSH activation record with
    # invalid gates and an unmounted board must not fail a claude-code doctor.
    from pact_harness.paths import StateRoot

    state = tmp_path / "state"
    record = state / "pact-harness" / "dsh-activation.json"
    record.parent.mkdir(parents=True)
    record.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "mode": "enforce",
                "enforceGates": ["not_a_gate"],
                "gates": {"also_not_a_gate": "enforce"},
                "services": {"agentTeams": False},
            }
        )
    )
    monkeypatch.setattr(
        "pact_harness.cli.resolve_state_root",
        lambda **kwargs: StateRoot(path=state, source="test"),
    )
    monkeypatch.setenv("PACT_HOME", str(state))
    code, out, err = run_cli(monkeypatch, capsys, ["doctor", "--adapter", "claude-code", "--json"])
    payload = json.loads(out)
    assert payload["gates"] is None
    assert payload["tool_catalog"] is None
    assert payload["activation"] is None
    assert not any("unknown_gate_id" in item for item in payload["errors"])
    assert not any("task board unavailable" in item for item in payload["errors"])


def test_doctor_global_off_does_not_raise_parity_errors(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    from pact_harness.paths import StateRoot

    isolate_doctor_home(monkeypatch, tmp_path)

    state = tmp_path / "state"
    record = state / "pact-harness" / "dsh-activation.json"
    record.parent.mkdir(parents=True)
    record.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "mode": "off",
                "enforceGates": ["merge_guard_pre"],
                "gates": {"worktree_guard": "enforce"},
                "services": {"agentTeams": True, "subagents": True, "tools": True},
            }
        )
    )
    monkeypatch.setattr(
        "pact_harness.cli.resolve_state_root",
        lambda **kwargs: StateRoot(path=state, source="test"),
    )
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh"))
    code, out, err = run_cli(monkeypatch, capsys, ["doctor", "--adapter", "dsh", "--json"])
    payload = json.loads(out)
    assert payload["gates"]["enforced"] == []
    assert {row["mode"] for row in payload["gates"]["rows"]} == {"off"}
    assert not any(
        error.startswith("gate_enforced_without_parity:")
        for error in payload["errors"]
    ), payload["errors"]
    assert any(
        warning.startswith("gate_ignored_under_global_off: worktree_guard")
        for warning in payload["warnings"]
    ), payload["warnings"]
    # The fabricated mode-off record still drives gate evaluation (all gates
    # off, no parity errors), but it cannot prove task-board readiness.
    assert code != 0, payload["errors"]
    assert any(
        "task tool readiness unverified" in error
        and "no agent-scoped tool capture" in error
        for error in payload["errors"]
    ), payload["errors"]


def test_doctor_warns_when_a_proven_gate_is_turned_down(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    from pact_harness.paths import StateRoot

    isolate_doctor_home(monkeypatch, tmp_path)

    state = tmp_path / "state"
    record = state / "pact-harness" / "dsh-activation.json"
    record.parent.mkdir(parents=True)
    record.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "mode": "shadow",
                "enforceGates": ["git_commit_check"],
                "gates": {"merge_guard_pre": "shadow"},
                "tools": agent_tool_capture(),
                "services": {"agentTeams": True, "subagents": True, "tools": True},
            }
        )
    )
    monkeypatch.setattr(
        "pact_harness.cli.resolve_state_root",
        lambda **kwargs: StateRoot(path=state, source="test"),
    )
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh"))
    code, out, err = run_cli(monkeypatch, capsys, ["doctor", "--adapter", "dsh", "--json"])
    payload = json.loads(out)
    assert any(
        warning.startswith(
            "gate_proven_gate_not_enforced: merge_guard_pre parity=proven mode=shadow"
        )
        for warning in payload["warnings"]
    ), payload["warnings"]
    assert code == 0, payload["errors"]


def test_install_refuses_a_traversal_profile(tmp_path: Path, monkeypatch, capsys) -> None:
    code, out, err = run_cli(
        monkeypatch,
        capsys,
        ["install", "dsh", "--profile", "../x", "--no-register", "--dsh-home", str(tmp_path / "dsh")],
    )
    assert code == 2
    assert "pact:" in err
    assert "single path component" in err
    assert not (tmp_path / "dsh" / "profiles").exists()


def test_doctor_runtime_enforcement_warns_not_errors(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    from pact_harness.paths import StateRoot

    isolate_doctor_home(monkeypatch, tmp_path)

    state = tmp_path / "state"
    record = state / "pact-harness" / "dsh-activation.json"
    record.parent.mkdir(parents=True)
    record.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "mode": "shadow",
                "enforceGates": ["merge_guard_pre", "git_commit_check"],
                "gates": {"worktree_guard": "enforce"},
                "tools": agent_tool_capture(),
                "services": {"agentTeams": True, "subagents": True, "tools": True},
            }
        )
    )
    monkeypatch.setattr(
        "pact_harness.cli.resolve_state_root",
        lambda **kwargs: StateRoot(path=state, source="test"),
    )
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh"))
    code, out, err = run_cli(monkeypatch, capsys, ["doctor", "--adapter", "dsh", "--json"])
    payload = json.loads(out)
    assert code == 0, payload["errors"]
    assert any(
        warning == "gate_enforced_without_parity_runtime: worktree_guard (source: activation)"
        for warning in payload["warnings"]
    ), payload["warnings"]
    row = next(row for row in payload["gates"]["rows"] if row["gate"] == "worktree_guard")
    assert row["mode"] == "enforce"


def test_a_corrupt_matrix_in_a_checkout_is_an_error(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    from pact_harness.conformance.gates import GateMatrixError
    from pact_harness.paths import StateRoot

    state = tmp_path / "state"
    monkeypatch.setattr(
        "pact_harness.cli.resolve_state_root",
        lambda **kwargs: StateRoot(path=state, source="test"),
    )
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh"))

    def broken(*args, **kwargs):
        raise GateMatrixError("gate matrix unreadable: synthetic corruption")

    monkeypatch.setattr("pact_harness.conformance.gates.load_matrix", broken)
    code, out, err = run_cli(monkeypatch, capsys, ["doctor", "--adapter", "dsh", "--json"])
    payload = json.loads(out)
    assert code != 0
    assert any(
        error.startswith("gate_matrix_load_failed:") for error in payload["errors"]
    ), payload["errors"]
    assert payload["gates"] is None
    assert payload["gate_matrix_error"] is not None


def test_a_matrix_less_wheel_keeps_the_load_failure_as_a_warning(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    from pact_harness.paths import StateRoot

    state = tmp_path / "state"
    monkeypatch.setattr(
        "pact_harness.cli.resolve_state_root",
        lambda **kwargs: StateRoot(path=state, source="test"),
    )
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh"))
    monkeypatch.setattr("pact_harness.cli.find_harness_root", lambda: None)
    code, out, err = run_cli(monkeypatch, capsys, ["doctor", "--adapter", "dsh", "--json"])
    payload = json.loads(out)
    assert payload["gates"] is None
    assert not any(
        error.startswith("gate_matrix_load_failed:") for error in payload["errors"]
    ), payload["errors"]
    assert any(
        warning.startswith("gate matrix unavailable:") for warning in payload["warnings"]
    ), payload["warnings"]


def _write_profile_block(profile_dir: Path, text: str) -> None:
    profile_dir.mkdir(parents=True, exist_ok=True)
    (profile_dir / "cordis.patch.yml").write_text(text + chr(10), encoding="utf-8")


def test_doctor_errors_on_invalid_profile_state(tmp_path: Path, monkeypatch, capsys) -> None:
    from pact_harness.paths import StateRoot

    state = tmp_path / "state"
    dsh = tmp_path / "dsh"
    _write_profile_block(
        dsh / "profiles" / "pact",
        chr(10).join(
            [
                "# >>> pact-harness managed (pact install dsh)",
                "- id: pact-dsh",
                "  config:",
                "    mode: sometimes",
                "    enforceGates:",
                "      - merge_guard_pre",
                "    gates:",
                "      worktree_guard: bogus",
                "# <<< pact-harness managed",
            ]
        ),
    )
    monkeypatch.setattr(
        "pact_harness.cli.resolve_state_root",
        lambda **kwargs: StateRoot(path=state, source="test"),
    )
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setenv("DSH_HOME", str(dsh))
    code, out, err = run_cli(monkeypatch, capsys, ["doctor", "--adapter", "dsh", "--json"])
    payload = json.loads(out)
    assert code != 0
    assert "invalid_profile_global_mode: sometimes" in payload["errors"], payload["errors"]
    assert (
        "invalid_profile_gate_mode: worktree_guard=bogus" in payload["errors"]
    ), payload["errors"]


def test_doctor_warns_when_multiple_profiles_make_drift_ambiguous(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    from pact_harness.install.modes import render_managed_block
    from pact_harness.paths import StateRoot

    state = tmp_path / "state"
    dsh = tmp_path / "dsh"
    block = render_managed_block(
        "shadow",
        ("merge_guard_pre", "git_commit_check"),
        gates={},
        interpreter="/usr/bin/python3",
    )
    _write_profile_block(dsh / "profiles" / "pact", block)
    _write_profile_block(dsh / "profiles" / "other", block)
    monkeypatch.setattr(
        "pact_harness.cli.resolve_state_root",
        lambda **kwargs: StateRoot(path=state, source="test"),
    )
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setenv("DSH_HOME", str(dsh))
    code, out, err = run_cli(monkeypatch, capsys, ["doctor", "--adapter", "dsh", "--json"])
    payload = json.loads(out)
    assert any(
        warning.startswith("gate_profile_ambiguous:") for warning in payload["warnings"]
    ), payload["warnings"]
    ambiguous = next(
        warning for warning in payload["warnings"]
        if warning.startswith("gate_profile_ambiguous:")
    )
    assert "pact" in ambiguous and "other" in ambiguous, ambiguous


def test_a_missing_matrix_in_a_checkout_is_an_error(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    # Ruling (3): a missing matrix is the same SSOT failure as a corrupt one.
    from pact_harness.paths import StateRoot

    state = tmp_path / "state"
    monkeypatch.setattr(
        "pact_harness.cli.resolve_state_root",
        lambda **kwargs: StateRoot(path=state, source="test"),
    )
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh"))
    monkeypatch.setattr(
        "pact_harness.conformance.gates.harness_matrix_path",
        lambda root: tmp_path / "missing-gate-matrix.json",
    )
    code, out, err = run_cli(monkeypatch, capsys, ["doctor", "--adapter", "dsh", "--json"])
    payload = json.loads(out)
    assert code != 0
    assert any(
        error.startswith("gate_matrix_load_failed:") and "missing" in error
        for error in payload["errors"]
    ), payload["errors"]
    assert payload["gates"] is None


def test_doctor_errors_on_profile_shape_problems(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    from pact_harness.paths import StateRoot

    state = tmp_path / "state"
    dsh = tmp_path / "dsh"
    profile = dsh / "profiles" / "pact"
    profile.mkdir(parents=True)
    (profile / "cordis.patch.yml").write_text(
        chr(10).join(
            [
                "# >>> pact-harness managed (pact install dsh)",
                "- id: pact-dsh",
                "  config:",
                "    mode: shadow",
                "    enforceGates: merge_guard_pre",
                "    gates: {}",
                "# <<< pact-harness managed",
            ]
        )
        + chr(10),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "pact_harness.cli.resolve_state_root",
        lambda **kwargs: StateRoot(path=state, source="test"),
    )
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setenv("DSH_HOME", str(dsh))
    code, out, err = run_cli(monkeypatch, capsys, ["doctor", "--adapter", "dsh", "--json"])
    payload = json.loads(out)
    assert code != 0
    assert "profile_shape_invalid: enforceGates must be a list" in payload["errors"], payload["errors"]
