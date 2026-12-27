"""The committed state contract: doc/code parity, resolvers and the two guards."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from pact_harness import state_contract
from pact_harness.install.dsh import resolve_dsh_home
from pact_harness.install.venv import venv_root

artifact = Path(__file__).resolve().parents[2] / "docs" / "state-contract.md"

HEADER = "| Path | Resolved under | Owner | Mechanism | Evidence |"
FIELDS = ("path", "resolved_under", "owner", "mechanism", "evidence")


def table_rows() -> list[tuple[str, ...]]:
    """Parse the committed table from docs/state-contract.md."""
    lines = artifact.read_text(encoding="utf-8").splitlines()
    start = lines.index(HEADER)
    rows: list[tuple[str, ...]] = []
    for line in lines[start + 2:]:
        if not line.startswith("|"):
            break
        cells = [cell.strip() for cell in line.strip().strip("|").split(" | ")]
        rows.append(tuple(cells))
    return rows


def test_artifact_is_committed() -> None:
    assert artifact.is_file(), artifact


def test_doc_and_code_rows_match() -> None:
    expected = [
        tuple(row.to_dict()[field] for field in FIELDS)
        for row in state_contract.CONTRACT
    ]
    assert table_rows() == expected
    # COLD-R110-N2: stale `.drain.*` pattern is removed from both doc and code contract.
    assert ".drain." not in artifact.read_text(encoding="utf-8")
    assert all(".drain." not in row.resolved_under for row in state_contract.CONTRACT)


def test_contract_has_one_row_per_path_and_a_known_owner() -> None:
    names = [row.path for row in state_contract.CONTRACT]
    assert len(names) == len(set(names)) == 27
    for row in state_contract.CONTRACT:
        assert row.owner in state_contract.OWNERS, row.path


def test_every_vendor_hardcoded_row_is_covered_by_a_compat_class() -> None:
    hardcoded = {row.path for row in state_contract.CONTRACT
                 if row.owner == state_contract.VENDOR_HARDCODED}
    # Rule (c): every vendor-hardcoded path must name a declared compat class.
    assert hardcoded <= set(state_contract.ROW_COMPAT)
    # Every declared compat class maps back to a row, and the ceiling holds.
    declared = {row.path for row in state_contract.CONTRACT}
    assert set(state_contract.ROW_COMPAT) <= declared
    assert sorted(state_contract.ROW_COMPAT.values()) == sorted(state_contract.COMPAT_WRITES)
    assert len(state_contract.COMPAT_WRITES) == 4  # the ceiling (rule b)


def test_every_row_resolves(tmp_path: Path) -> None:
    for row in state_contract.CONTRACT:
        resolved = state_contract.resolve_row(
            row.path,
            state_root=tmp_path / "state",
            env={},
            home=tmp_path / "home",
            cwd=tmp_path / "project",
        )
        assert resolved, row.path
        assert all(isinstance(path, Path) for path in resolved), row.path


def test_an_unknown_row_is_a_contract_the_code_cannot_back(tmp_path: Path) -> None:
    with pytest.raises(KeyError):
        state_contract.resolve_row(
            "a path nobody declared",
            state_root=tmp_path / "state",
            env={},
            home=tmp_path / "home",
            cwd=tmp_path / "project",
        )


def test_is_temp_root_accepts_both_macos_roots() -> None:
    # D2: the G-06 lane workdirs under /tmp while macOS TMPDIR is /var/folders;
    # accepting only one root would refuse that lane (design section 4.3).
    assert state_contract.is_temp_root(Path("/tmp/pact-state-contract-probe"))
    assert state_contract.is_temp_root(Path(tempfile.gettempdir()) / "pact-probe")


def test_is_temp_root_refuses_a_durable_root() -> None:
    assert not state_contract.is_temp_root(Path("/pact-harness-durable-state"))


def test_compat_writes_resolve_where_the_vendor_looks(tmp_path: Path) -> None:
    home = tmp_path / "home"
    project = tmp_path / "project"
    writes = state_contract.resolved_compat_writes(env={}, home=home, cwd=project)
    assert writes["memory-db"].path == home / ".claude" / "pact-memory" / "memory.db"
    assert writes["backlog"].path == home / ".claude" / "pact-backlog"
    assert writes["agent-memory"].path == home / ".claude" / "agent-memory"
    assert writes["project-memory"].path == project / ".claude" / "CLAUDE.md"
    assert set(writes) == set(state_contract.COMPAT_WRITES)


def test_vendored_filler_state_is_pact_home_owned_and_host_hermetic(tmp_path: Path) -> None:
    plugin = artifact.parents[1] / "vendor" / "pact-plugin" / "pact-plugin"
    if not (plugin / "hooks" / "wait_filler_gate.py").is_file():
        pytest.skip("vendored submodule not checked out")
    state = tmp_path / "state"
    home = tmp_path / "home"
    kimi = tmp_path / "kimi"
    project = tmp_path / "project"
    for directory in (state, home, kimi, project):
        directory.mkdir()
    env = {
        "HOME": str(home),
        "KIMI_CODE_HOME": str(kimi),
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "CLAUDE_CONFIG_DIR": str(state),
        "CLAUDE_PLUGIN_ROOT": str(plugin),
        "CLAUDE_PROJECT_DIR": str(project),
    }
    frame = {
        "hook_event_name": "PreToolUse",
        "session_id": "filler-contract",
        "cwd": str(project),
        "tool_name": "Bash",
        "tool_input": {"command": "true"},
    }
    completed = subprocess.run(
        [sys.executable, str(plugin / "hooks" / "wait_filler_gate.py")],
        input=json.dumps(frame),
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert completed.returncode == 2, completed.stderr
    filler = state / "pact-filler-state" / "filler-contract.json"
    assert filler.is_file() and not filler.is_symlink()
    assert state_contract.resolve_row(
        "filler + acceptance-wait state",
        state_root=state,
        env={},
        home=home,
        cwd=project,
    ) == (state / "pact-filler-state",)
    assert set(state_contract.resolved_compat_writes(env={}, home=home, cwd=project)) == {
        "memory-db",
        "project-memory",
        "backlog",
        "agent-memory",
    }
    assert list(home.iterdir()) == []
    assert list(kimi.iterdir()) == []


def test_test_memory_dir_and_project_dir_are_honoured(tmp_path: Path) -> None:
    home = tmp_path / "home"
    env = {"PACT_TEST_MEMORY_DIR": "~/mem", "CLAUDE_PROJECT_DIR": str(tmp_path / "elsewhere")}
    writes = state_contract.resolved_compat_writes(env=env, home=home, cwd=tmp_path)
    assert writes["memory-db"].path == home / "mem" / "memory.db"
    assert writes["project-memory"].path == tmp_path / "elsewhere" / ".claude" / "CLAUDE.md"


def test_payload_carries_the_design_keys(tmp_path: Path) -> None:
    payload = state_contract.contract_payload(state_root=tmp_path / "state", env={}, home=tmp_path)
    assert payload["compat_root"] == str(tmp_path / "state" / "claude-compat")
    assert payload["contract_artifact"] == "docs/state-contract.md"
    assert len(payload["state_contract"]) == len(state_contract.CONTRACT)
    assert set(payload["compat_writes"]) == set(state_contract.COMPAT_WRITES)


def test_kimi_board_and_journal_resolve_under_the_same_project_root(tmp_path: Path) -> None:
    projects = tmp_path / "state" / "kimi-code" / "board" / "projects"
    for row_id in ("Kimi PACT board", "Kimi canonical HANDOFF journal"):
        assert state_contract.resolve_row(
            row_id,
            state_root=tmp_path / "state",
            env={},
            home=tmp_path / "home",
            cwd=tmp_path / "project",
        ) == (projects,)


def test_antigravity_board_and_journal_resolve_under_the_same_project_root(tmp_path: Path) -> None:
    projects = tmp_path / "state" / "antigravity" / "board" / "projects"
    for row_id in ("Antigravity PACT board", "Antigravity canonical HANDOFF journal"):
        assert state_contract.resolve_row(
            row_id,
            state_root=tmp_path / "state",
            env={},
            home=tmp_path / "home",
            cwd=tmp_path / "project",
        ) == (projects,)
    assert "antigravity" in state_contract.AUDITOR_ALLOWED_TOP
    assert len(state_contract.AUDITOR_ALLOWED_TOP) == 17
    plugin_row = next(
        row for row in state_contract.CONTRACT if row.path == "Antigravity plugin (host config)"
    )
    assert "installer destination override" in plugin_row.mechanism
    assert "zero external symlinks" in plugin_row.mechanism
    bridge_row = next(
        row for row in state_contract.CONTRACT if row.path == "antigravity bridge state"
    )
    assert "PostInvocation" in bridge_row.mechanism
    assert ".legacy-projection.lock" in bridge_row.resolved_under
    assert ".antigravity-worker.start.lock" in bridge_row.resolved_under
    assert ".antigravity-pending.lock" in bridge_row.resolved_under
    assert ".antigravity-roles.json.lock" in bridge_row.resolved_under
    assert ".antigravity-shadow.jsonl.lock" in bridge_row.resolved_under
    assert "antigravity-shadow.jsonl.1" in bridge_row.resolved_under
    assert "*.identity.json" in bridge_row.resolved_under
    board_row = next(
        row for row in state_contract.CONTRACT if row.path == "Antigravity PACT board"
    )
    assert "legacy-project.json" in board_row.resolved_under
    assert "legacy.lock" in board_row.resolved_under


def test_doctor_flags_a_missing_memory_compat_symlink(tmp_path: Path) -> None:
    state = tmp_path / "state"
    canonical = state / "memory" / "memory.db"
    canonical.parent.mkdir(parents=True)
    canonical.write_bytes(b"canonical")
    pinned = tmp_path / "home" / ".claude" / "pact-memory" / "memory.db"
    pinned.parent.mkdir(parents=True)
    pinned.write_bytes(b"stale")
    problems = state_contract.contract_problems(
        state_root=state, env={}, home=tmp_path / "home", cwd=tmp_path
    )
    assert any("memory_compat_symlink_missing" in problem for problem in problems)


def test_doctor_accepts_the_compat_symlink(tmp_path: Path) -> None:
    state = tmp_path / "state"
    canonical = state / "memory" / "memory.db"
    canonical.parent.mkdir(parents=True)
    canonical.write_bytes(b"canonical")
    pinned = tmp_path / "home" / ".claude" / "pact-memory" / "memory.db"
    pinned.parent.mkdir(parents=True)
    pinned.symlink_to(canonical)
    problems = state_contract.contract_problems(
        state_root=state, env={}, home=tmp_path / "home", cwd=tmp_path
    )
    assert not any("memory_compat_symlink_missing" in problem for problem in problems)


def test_doctor_refuses_the_test_override_outside_a_temp_root(tmp_path: Path) -> None:
    durable = Path("/pact-harness-durable-state")
    problems = state_contract.contract_problems(
        state_root=durable,
        env={"PACT_TEST_MEMORY_DIR": str(tmp_path / "mem")},
        home=tmp_path / "home",
        cwd=tmp_path,
    )
    assert any("test_memory_dir_outside_temp_root" in problem for problem in problems)
    temp_problems = state_contract.contract_problems(
        state_root=tmp_path / "state",
        env={"PACT_TEST_MEMORY_DIR": str(tmp_path / "mem")},
        home=tmp_path / "home",
        cwd=tmp_path,
    )
    assert not any("test_memory_dir_outside_temp_root" in problem for problem in temp_problems)


def test_doctor_flags_a_symlinked_memory_directory(tmp_path: Path) -> None:
    # S2: PACT_HOME/memory as a symlink puts the canonical DB outside PACT_HOME
    # while the compat link still resolves; equality alone would stay green.
    state = tmp_path / "state"
    victim = tmp_path / "victim"
    victim.mkdir(parents=True)
    (victim / "memory.db").write_bytes(b"outside")
    state.mkdir()
    (state / "memory").symlink_to(victim, target_is_directory=True)
    pinned = tmp_path / "home" / ".claude" / "pact-memory" / "memory.db"
    pinned.parent.mkdir(parents=True)
    pinned.symlink_to(state / "memory" / "memory.db")
    problems = state_contract.contract_problems(
        state_root=state, env={}, home=tmp_path / "home", cwd=tmp_path
    )
    assert any("memory_canonical_symlinked" in problem for problem in problems)


def test_doctor_flags_a_symlinked_canonical_store(tmp_path: Path) -> None:
    state = tmp_path / "state"
    (state / "memory").mkdir(parents=True)
    victim = tmp_path / "victim.db"
    victim.write_bytes(b"outside")
    (state / "memory" / "memory.db").symlink_to(victim)
    problems = state_contract.contract_problems(
        state_root=state, env={}, home=tmp_path / "home", cwd=tmp_path
    )
    assert any("memory_canonical_symlinked" in problem for problem in problems)


def test_doctor_flags_a_pinned_target_outside_pact_home(tmp_path: Path) -> None:
    state = tmp_path / "state"
    (state / "memory").mkdir(parents=True)
    (state / "memory" / "memory.db").write_bytes(b"inside")
    victim = tmp_path / "victim" / "memory.db"
    victim.parent.mkdir()
    victim.write_bytes(b"outside")
    pinned = tmp_path / "home" / ".claude" / "pact-memory" / "memory.db"
    pinned.parent.mkdir(parents=True)
    pinned.symlink_to(victim)
    problems = state_contract.contract_problems(
        state_root=state, env={}, home=tmp_path / "home", cwd=tmp_path
    )
    assert any("memory_compat_target_outside_pact_home" in problem for problem in problems)


def test_doctor_flags_a_dangling_compat_symlink(tmp_path: Path) -> None:
    # C4: a symlink whose canonical target was deleted must be drift, not green.
    state = tmp_path / "state"
    (state / "memory").mkdir(parents=True)  # canonical store absent
    pinned = tmp_path / "home" / ".claude" / "pact-memory" / "memory.db"
    pinned.parent.mkdir(parents=True)
    pinned.symlink_to(state / "memory" / "memory.db")  # dangling
    problems = state_contract.contract_problems(
        state_root=state, env={}, home=tmp_path / "home", cwd=tmp_path
    )
    assert any("memory_compat_target_missing" in problem for problem in problems)
    assert not any("memory_compat_unreadable" in problem for problem in problems)

    # COLD-R114-S2: when the canonical store exists but the pinned compat link loops (ELOOP),
    # emit memory_compat_unreadable rather than falsely reporting memory_compat_target_missing.
    (state / "memory" / "memory.db").write_bytes(b"canonical")
    loop_home = tmp_path / "loop-home"
    loop_dir = loop_home / ".claude" / "pact-memory"
    loop_dir.mkdir(parents=True)
    (loop_dir / "memory.db").symlink_to(Path("memory.db"))
    loop_problems = state_contract.contract_problems(
        state_root=state, env={}, home=loop_home, cwd=tmp_path
    )
    assert any(
        p.startswith("memory_compat_unreadable:") and "cannot resolve pinned compat symlink" in p
        for p in loop_problems
    ), loop_problems
    assert not any(
        p.startswith("memory_compat_target_missing:") for p in loop_problems
    ), loop_problems


def test_install_paths_already_follow_pact_home_and_dsh_home(tmp_path: Path) -> None:
    # Design section 7: no install/ change. venv_root is state-root based and
    # the profile dir derives from DSH_HOME (install/dsh.py:334-338).
    state = tmp_path / "state"
    assert venv_root(state_root=state) == state / "venv"
    assert resolve_dsh_home(env={"DSH_HOME": str(tmp_path / "dsh")}) == tmp_path / "dsh"
    assert resolve_dsh_home(env={}, home=tmp_path / "home") == tmp_path / "home" / ".dsh"
    # C7: the contract row must agree with the real install resolver, including
    # its "~/" expansion -- this is not a tautology about our own copy.
    env = {"DSH_HOME": "~/dsh"}
    assert state_contract.resolve_row(
        "DSH profile (host config)", state_root=state, env=env, home=tmp_path
    ) == (resolve_dsh_home(env=env, home=tmp_path) / "profiles",)
    assert state_contract.resolve_row(
        "DSH profile (host config)", state_root=state, env={}, home=tmp_path
    ) == (tmp_path / ".dsh" / "profiles",)

    # Antigravity state contract entries bind to the real install resolver and pact-harness dir.
    from pact_harness.install.antigravity import PLUGIN_NAME, resolve_antigravity_home

    agy_env = {"ANTIGRAVITY_CONFIG_DIR": "~/custom-agy"}
    assert state_contract.resolve_row(
        "Antigravity plugin (host config)", state_root=state, env=agy_env, home=tmp_path
    ) == (resolve_antigravity_home(env=agy_env, home=tmp_path) / "plugins" / PLUGIN_NAME,)
    assert state_contract.resolve_row(
        "Antigravity plugin (host config)", state_root=state, env={}, home=tmp_path
    ) == (tmp_path / ".gemini" / "config" / "plugins" / PLUGIN_NAME,)
    assert state_contract.resolve_row(
        "antigravity bridge state", state_root=state, env={}, home=tmp_path
    ) == (state / "pact-harness",)


def test_the_auditor_allowlist_is_bound_to_the_contract() -> None:
    # T-B1: a contract row missing from the auditor, or an auditor top with no
    # contract row, must fail this test in both directions.
    state = Path("/pact-state-probe")
    probe_env = {"DSH_HOME": str(state / "dsh")}
    tops: set[str] = set()
    for row in state_contract.CONTRACT:
        # HOST is included for the DSH profile, which the sandbox pins inside
        # PACT_HOME; the auditor must allow that top too.
        if row.owner not in (state_contract.PACT_HOME, state_contract.HOST):
            continue
        for path in state_contract.resolve_row(
            row.path, state_root=state, env=probe_env, home=Path("/home/probe"), cwd=Path("/work/probe")
        ):
            rel = os.path.relpath(path, state)
            if rel.startswith(".."):
                continue
            tops.add(Path(rel).parts[0])
    compat_top = Path(
        os.path.relpath(
            state_contract.resolve_row(
                "compat root", state_root=state, env=probe_env, home=Path("/home/probe"), cwd=Path("/work/probe")
            )[0],
            state,
        )
    ).parts[0]
    assert compat_top == state_contract.AUDITOR_COMPAT_ROOT_TOP
    tops.discard(compat_top)
    assert tops == set(state_contract.AUDITOR_ALLOWED_TOP)


def test_the_auditor_compat_home_classes_are_bound_to_the_contract() -> None:
    home = Path("/home/probe")
    writes = state_contract.resolved_compat_writes(env={}, home=home, cwd=Path("/work/probe"))
    names = {
        Path(os.path.relpath(writes[class_id].path, home / ".claude")).parts[0]
        for class_id in ("memory-db", "backlog", "agent-memory")
    }
    assert names == set(state_contract.AUDITOR_ALLOWED_COMPAT_HOME)


def test_the_auditor_project_allowance_is_bound_to_the_contract() -> None:
    project = Path("/work/probe")
    resolved = state_contract.resolve_row(
        "project memory", state_root=Path("/state"), env={}, home=Path("/home/probe"), cwd=project
    )
    assert tuple(os.path.relpath(path, project) for path in resolved) == state_contract.AUDITOR_ALLOWED_PROJECT
    assert state_contract.AUDITOR_ALLOWED_PROJECT_LOCK == ".claude/.CLAUDE.md.lock"
    # T-B1: the old, unwritten root-CLAUDE.md allowance must not come back.
    assert "CLAUDE.md" not in state_contract.AUDITOR_ALLOWED_PROJECT
    assert state_contract.AUDITOR_LANE_SCAFFOLDING == (".git",)


def test_the_auditor_asset_link_locations_are_an_exact_contract_set() -> None:
    # Final hardening: exact-set binding, not prose containment. A row that
    # declares an "asset link" contributes its resolved top; the auditor list
    # must equal exactly that set (adding "logs" or dropping "dsh" fails).
    state = Path("/pact-state-probe")
    env = {"DSH_HOME": str(state / "dsh")}
    declared: set[str] = set()
    compat_rows: list[str] = []
    for row in state_contract.CONTRACT:
        text = (row.resolved_under + " " + row.mechanism).lower()
        if "asset link" not in text:
            continue
        compat_rows.append(row.resolved_under)
        for path in state_contract.resolve_row(
            row.path, state_root=state, env=env, home=Path("/home/probe"), cwd=Path("/work/probe")
        ):
            rel = os.path.relpath(path, state)
            if rel.startswith(".."):
                continue
            declared.add(Path(rel).parts[0])
    assert declared == set(state_contract.AUDITOR_ASSET_LINK_TOP)
    assert any(
        state_contract.AUDITOR_ASSET_LINK_COMPAT_PART in text and "claude-compat" in text
        for text in compat_rows
    )


def test_doctor_reports_the_contract_payload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # T-S5: the CLI doctor must surface the contract payload; dropping it fails here.
    from pact_harness import cli

    monkeypatch.setenv("PACT_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for marker in (
        "PACT_TEST_MEMORY_DIR",
        "PACT_ADAPTER",
        "DSH_SESSION_ID",
        "DSH_PROFILE",
        "ANTIGRAVITY_APP_DATA_DIR",
        "ANTIGRAVITY_CONVERSATION_ID",
        "ANTIGRAVITY_AGENT",
        "ANTIGRAVITY_PLUGIN_ROOT",
        "ANTIGRAVITY_SESSION_ID",
        "ANTIGRAVITY_CONFIG_DIR",
        "AGY_SESSION_ID",
        "CLAUDE_PLUGIN_ROOT",
        "KIMI_PLUGIN_ROOT",
    ):
        monkeypatch.delenv(marker, raising=False)
    # Hermetic adapter selection: ambient DSH selectors (for example an inherited
    # DSH_PROFILE) must not route this contract-payload check through the DSH
    # readiness gate. PACT_ADAPTER takes precedence over every detected host env.
    monkeypatch.setenv("PACT_ADAPTER", "mcp")
    code = cli.main(["doctor", "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert "compat_root" in payload
    assert sorted(payload["compat_writes"]) == sorted(state_contract.COMPAT_WRITES)
    assert len(payload["state_contract"]) == len(state_contract.CONTRACT) == 27
    assert payload["contract_artifact"] == "docs/state-contract.md"

    # R37-S2 / R48-C-S2: source tools/state-contract-lane.sh directly (zero side effects)
    # and invoke the real sandbox_env() and migration_sandbox_env() functions to prove
    # ANTIGRAVITY_CONFIG_DIR is pinned under $WORK (outside $PACT_HOME) and host adapter/session
    # auto-detection env vars are unset so `pact doctor --json` never escapes to the caller's live plugin.
    repo_root = Path(__file__).resolve().parents[2]
    lane_script = repo_root / "tools" / "state-contract-lane.sh"

    # Verify sourcing alone causes zero side effects (no output, no EXIT trap, no mktemp).
    source_only = subprocess.run(
        ["bash", "-c", 'set -euo pipefail; source "$LANE_SCRIPT"; trap -p EXIT'],
        cwd=str(repo_root),
        env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANE_SCRIPT": str(lane_script)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert source_only.returncode == 0, (source_only.stdout, source_only.stderr)
    assert source_only.stdout == "", source_only.stdout
    assert source_only.stderr == "", source_only.stderr

    poisoned_agy = tmp_path / "poisoned-agy"
    broken_plugin = poisoned_agy / "plugins" / "pact"
    broken_plugin.mkdir(parents=True)
    (broken_plugin / "plugin.json").write_text("{broken\n", encoding="utf-8")
    (broken_plugin / "hooks.json").write_text("{broken\n", encoding="utf-8")
    (broken_plugin / "pact-config.json").write_text("{broken\n", encoding="utf-8")

    host_adapter_vars = (
        "PACT_ADAPTER",
        "ANTIGRAVITY_PLUGIN_ROOT",
        "ANTIGRAVITY_CONVERSATION_ID",
        "ANTIGRAVITY_SESSION_ID",
        "AGY_SESSION_ID",
        "ANTIGRAVITY_APP_DATA_DIR",
        "ANTIGRAVITY_AGENT",
        "DSH_SESSION_ID",
        "DSH_PROFILE",
        "KIMI_CODE_SESSION_ID",
        "KIMI_PLUGIN_ROOT",
        "CLAUDE_PLUGIN_ROOT",
    )
    poisoned_env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "PYTHONPATH": str(repo_root / "python" / "src"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "LANE_SCRIPT": str(lane_script),
        "ANTIGRAVITY_CONFIG_DIR": str(poisoned_agy),
        "PACT_ADAPTER": "antigravity",
        "ANTIGRAVITY_PLUGIN_ROOT": str(broken_plugin),
        "ANTIGRAVITY_CONVERSATION_ID": "host-conv",
        "ANTIGRAVITY_SESSION_ID": "host-sess",
        "AGY_SESSION_ID": "host-agy",
        "ANTIGRAVITY_APP_DATA_DIR": str(tmp_path / "host-app-data"),
        "ANTIGRAVITY_AGENT": "pact-orchestrator",
        "DSH_SESSION_ID": "host-dsh",
        "DSH_PROFILE": "host-prof",
        "KIMI_CODE_SESSION_ID": "host-kimi",
        "KIMI_PLUGIN_ROOT": str(tmp_path / "host-kimi-plugin"),
        "CLAUDE_PLUGIN_ROOT": str(tmp_path / "host-claude-plugin"),
        "PACT_TEST_MEMORY_DIR": str(tmp_path / "host-test-mem"),
        "XDG_DATA_HOME": str(tmp_path / "host-xdg-data"),
        "XDG_STATE_HOME": str(tmp_path / "host-xdg-state"),
    }

    sb_work = tmp_path / "lane-sandbox-work"
    sb_work.mkdir()
    sb_script = (
        "set -euo pipefail\n"
        'source "$LANE_SCRIPT"\n'
        "sandbox_env\n"
        '"$PYTHON" -c "import json, os, sys; '
        'open(sys.argv[1], \'w\').write(json.dumps(dict(os.environ)))" "$WORK/env.json"\n'
        '"$PYTHON" -m pact_harness doctor --json > "$WORK/doctor.json"\n'
    )
    sb_res = subprocess.run(
        ["bash", "-c", sb_script],
        cwd=str(repo_root),
        env={**poisoned_env, "WORK": str(sb_work), "PYTHON": sys.executable},
        capture_output=True,
        text=True,
        check=False,
    )
    assert sb_res.returncode == 0, (sb_res.stdout, sb_res.stderr)
    sb_env = json.loads((sb_work / "env.json").read_text(encoding="utf-8"))
    assert sb_env["ANTIGRAVITY_CONFIG_DIR"] == str(sb_work / "antigravity-config")
    assert not Path(sb_env["ANTIGRAVITY_CONFIG_DIR"]).is_relative_to(Path(sb_env["PACT_HOME"]))
    assert sb_env["XDG_DATA_HOME"] == str(Path(sb_env["PACT_HOME"]) / "cache" / "xdg-data")
    assert sb_env["XDG_STATE_HOME"] == str(Path(sb_env["PACT_HOME"]) / "cache" / "xdg-state")
    for key in host_adapter_vars:
        assert key not in sb_env, (key, sb_env.get(key))
    sb_doc_text = (sb_work / "doctor.json").read_text(encoding="utf-8")
    sb_doc = json.loads(sb_doc_text)
    assert sb_doc["adapter"] == "mcp", sb_doc
    assert sb_doc.get("antigravity_plugin") is None, sb_doc
    assert sb_doc["errors"] == [], sb_doc
    assert str(poisoned_agy) not in sb_doc_text and str(poisoned_agy) not in sb_res.stderr

    mig_work = tmp_path / "lane-migration-work"
    mig_work.mkdir()
    mig_script = (
        "set -euo pipefail\n"
        'source "$LANE_SCRIPT"\n'
        "migration_sandbox_env\n"
        '"$PYTHON" -c "import json, os, sys; '
        'open(sys.argv[1], \'w\').write(json.dumps(dict(os.environ)))" "$WORK/mig-env.json"\n'
        '"$PYTHON" -m pact_harness doctor --json > "$WORK/mig-doctor.json"\n'
    )
    mig_res = subprocess.run(
        ["bash", "-c", mig_script],
        cwd=str(repo_root),
        env={**poisoned_env, "WORK": str(mig_work), "PYTHON": sys.executable},
        capture_output=True,
        text=True,
        check=False,
    )
    assert mig_res.returncode == 0, (mig_res.stdout, mig_res.stderr)
    mig_env = json.loads((mig_work / "mig-env.json").read_text(encoding="utf-8"))
    assert mig_env["ANTIGRAVITY_CONFIG_DIR"] == str(mig_work / "migration" / "antigravity-config")
    assert not Path(mig_env["ANTIGRAVITY_CONFIG_DIR"]).is_relative_to(Path(mig_env["PACT_HOME"]))
    # COLD-R100-N3: migration_sandbox_env matches sandbox_env XDG data/state isolation under $PACT_HOME/cache/.
    assert mig_env["XDG_DATA_HOME"] == str(Path(mig_env["PACT_HOME"]) / "cache" / "xdg-data")
    assert mig_env["XDG_STATE_HOME"] == str(Path(mig_env["PACT_HOME"]) / "cache" / "xdg-state")
    for key in (*host_adapter_vars, "PACT_TEST_MEMORY_DIR"):
        assert key not in mig_env, (key, mig_env.get(key))
    mig_doc_text = (mig_work / "mig-doctor.json").read_text(encoding="utf-8")
    mig_doc = json.loads(mig_doc_text)
    assert mig_doc["adapter"] == "mcp", mig_doc
    assert mig_doc.get("antigravity_plugin") is None, mig_doc
    assert mig_doc["errors"] == [], mig_doc
    assert str(poisoned_agy) not in mig_doc_text and str(poisoned_agy) not in mig_res.stderr


def test_r23_c_s1_resolve_row_is_lazy_for_antigravity_config_dir(tmp_path: Path) -> None:
    """R23-C-S1: malformed ANTIGRAVITY_CONFIG_DIR must not break unrelated rows or unknown-row KeyError."""
    from pact_harness.install.antigravity import AntigravityInstallError

    state = tmp_path / "state"
    home = tmp_path / "home"
    for bad_agy_dir in ("../escape", "~no_such_user_99999/cfg", "/tmp/evil\x1b[31m"):
        bad_env = {"ANTIGRAVITY_CONFIG_DIR": bad_agy_dir}
        assert state_contract.resolve_row(
            "sessions", state_root=state, env=bad_env, home=home
        ) == (state / "pact-sessions",)
        assert state_contract.resolve_row(
            "DSH profile (host config)", state_root=state, env=bad_env, home=home
        ) == (home / ".dsh" / "profiles",)
        assert state_contract.resolve_row(
            "Kimi PACT board", state_root=state, env=bad_env, home=home
        ) == (state / "kimi-code" / "board" / "projects",)
        with pytest.raises(KeyError):
            state_contract.resolve_row(
                "nonexistent-row", state_root=state, env=bad_env, home=home
            )
        with pytest.raises(AntigravityInstallError):
            state_contract.resolve_row(
                "Antigravity plugin (host config)", state_root=state, env=bad_env, home=home
            )


def test_cycle52_r52_n1_tilde_double_slash_contained_in_home(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cycle 52 (R52-N1/R52-S2/B1/B2): ~//<abs> stays strictly inside home across paths & state_contract, and home=None uses resolve_safe_home."""
    from pact_harness import paths

    fake_home = tmp_path / "fake-home"
    fake_home.mkdir()
    other_home = tmp_path / "other-home"
    other_home.mkdir()
    state = tmp_path / "state"
    state.mkdir()

    # 1) Direct _expand / _expanded containment across ~//, ~///, ~\//, ~\\
    for raw_val, expected_rel in (
        ("~//etc/escape", Path("etc/escape")),
        ("~///tmp/escape", Path("tmp/escape")),
        ("~\\//tmp/escape", Path("tmp/escape")),
        ("~\\\\etc/escape", Path("etc/escape")),
        ("~/", Path(".")),
        ("~//", Path(".")),
        ("~\\", Path(".")),
        ("~", Path(".")),
        ("~/sub/dir", Path("sub/dir")),
    ):
        expected = fake_home if expected_rel == Path(".") else fake_home / expected_rel
        assert paths._expanded(raw_val, fake_home) == expected, raw_val
        assert state_contract._expand(raw_val, fake_home) == expected, raw_val
        assert paths.expand_tilde_path_strict(raw_val, home=fake_home) == expected, raw_val

    assert paths._expanded("/abs/path", fake_home) == Path("/abs/path")
    assert state_contract._expand("rel/path", fake_home) == Path("rel/path")

    # 2) End-to-end state_contract & paths env expansion never escapes home on ~//<abs>
    escape_env = {
        "CLAUDE_PROJECT_DIR": "~//etc/escape",
        "PACT_TEST_MEMORY_DIR": "~//tmp/escape",
        "PACT_HOME": "~//tmp/escape",
    }
    writes = state_contract.resolved_compat_writes(env=escape_env, home=fake_home, cwd=tmp_path)
    assert writes["project-memory"].path == fake_home / "etc" / "escape" / ".claude" / "CLAUDE.md"
    assert writes["memory-db"].path == fake_home / "tmp" / "escape" / "memory.db"
    assert state_contract.resolve_row(
        "project memory", state_root=state, env=escape_env, home=fake_home, cwd=tmp_path
    ) == (fake_home / "etc" / "escape" / ".claude" / "CLAUDE.md",)
    assert (
        paths.resolve_state_root(
            adapter="antigravity", env=escape_env, home=fake_home
        ).path
        == fake_home / "tmp" / "escape"
    )

    # 3) resolve_safe_home & state_contract home=None enforce strict HOME invariants
    with monkeypatch.context() as mp:
        mp.setenv("HOME", str(other_home))
        assert paths.resolve_safe_home(env={"HOME": str(fake_home)}) == fake_home
        writes_env = state_contract.resolved_compat_writes(
            env={"HOME": str(fake_home)}, cwd=tmp_path
        )
        assert writes_env["backlog"].path == fake_home / ".claude" / "pact-backlog"
        assert state_contract.resolve_row(
            "backlog", state_root=state, env={"HOME": str(fake_home)}, cwd=tmp_path
        ) == (fake_home / ".claude" / "pact-backlog",)
        assert state_contract.contract_problems(
            state_root=state, env={"HOME": str(fake_home)}, cwd=tmp_path
        ) == []

    for bad_home in ("", "   ", " /tmp/evil", "relative-home", "/tmp/bad\x00home"):
        with pytest.raises(ValueError):
            paths.resolve_safe_home(env={"HOME": bad_home})
        with pytest.raises(ValueError):
            paths.resolve_safe_home(home=bad_home)
        with pytest.raises(ValueError):
            state_contract.resolved_compat_writes(env={"HOME": bad_home}, cwd=tmp_path)
        with pytest.raises(ValueError):
            state_contract.resolve_row("backlog", state_root=state, env={"HOME": bad_home}, cwd=tmp_path)
        with pytest.raises(ValueError):
            state_contract.contract_problems(state_root=state, env={"HOME": bad_home}, cwd=tmp_path)

    # R63-C-N1: explicit home= is symmetrically validated via resolve_safe_home()
    # across resolve_row, resolved_compat_writes, contract_payload, and contract_problems.
    for bad_explicit_home in (
        Path("relative-home"),
        Path("/tmp/a\x00b"),
        Path(" /tmp/evil"),
        Path(""),
    ):
        with pytest.raises(ValueError):
            state_contract.resolve_row(
                "agent memory / ledger", state_root=state, env={}, home=bad_explicit_home
            )
        with pytest.raises(ValueError):
            state_contract.resolve_row(
                "project memory", state_root=state, env={}, home=bad_explicit_home
            )
        with pytest.raises(ValueError):
            state_contract.resolved_compat_writes(env={}, home=bad_explicit_home, cwd=tmp_path)
        with pytest.raises(ValueError):
            state_contract.contract_problems(
                state_root=state, env={}, home=bad_explicit_home, cwd=tmp_path
            )

    # Empty ambient os.environ["HOME"] fails closed even when explicit env omits "HOME"
    with monkeypatch.context() as mp_amb:
        mp_amb.setenv("HOME", "")
        with pytest.raises(ValueError):
            paths.resolve_safe_home(env={})
        with pytest.raises(ValueError):
            paths.expand_tilde_path_strict("~/cfg", env={})

    # Lead refinement: valid ambient os.environ["HOME"] still falls through to Path.home()
    # so monkeypatched/OS Path.home() errors surface, while explicit env["HOME"] bypasses Path.home().
    with monkeypatch.context() as mp_home_err:
        mp_home_err.setenv("HOME", str(other_home))

        def _boom_home(cls: type[Path] = Path) -> Path:
            raise RuntimeError("Could not determine home directory.")

        mp_home_err.setattr(Path, "home", classmethod(_boom_home))
        assert paths.resolve_safe_home(env={"HOME": str(fake_home)}) == fake_home
        with pytest.raises(RuntimeError, match="Could not determine home directory"):
            paths.resolve_safe_home(env={})
        with pytest.raises(RuntimeError, match="Could not determine home directory"):
            paths.resolve_safe_home(env=os.environ)
        with pytest.raises(RuntimeError, match="Could not determine home directory"):
            paths.expand_tilde_path_strict("~/cfg", env=os.environ)

    # 4) Frozen state-contract count pins remain exact
    assert len(state_contract.CONTRACT) == 27
    assert len(state_contract.COMPAT_WRITES) == 4
    assert len(state_contract.AUDITOR_ALLOWED_TOP) == 17

    # 5) R110-COD-B1 / R110-SEC-M1 / R111-SEC-L1: state_contract._inside rejects
    #    missing/../loop/.. and symlink-target bypasses via unified resolve_reject_eloop.
    sc_loop_dir = tmp_path / "r110-sc-eloop"
    sc_loop_dir.mkdir()
    (sc_loop_dir / "a").symlink_to("b")
    (sc_loop_dir / "b").symlink_to("a")
    (sc_loop_dir / "okdir").mkdir()
    sc_sym_bypass = sc_loop_dir / "sym_bypass"
    sc_sym_bypass.symlink_to("missing/../a/../okdir")
    sc_missing_up = sc_loop_dir / "missing" / ".." / "a" / ".."
    for bad_cand in (sc_missing_up, sc_sym_bypass):
        assert state_contract._inside(bad_cand, sc_loop_dir) is False
        assert state_contract._inside(sc_loop_dir / "okdir", bad_cand) is False

    # 6) COLD-R112-N2: CLAUDE_PROJECT_DIR and PACT_TEST_MEMORY_DIR preserve trailing POSIX ASCII
    #    spaces, treat empty/ASCII-spaces as unset, and reject NUL/control/non-ASCII-ws/surrogates/leading-space.
    trail_proj = tmp_path / "proj-trailing "
    trail_mem = tmp_path / "mem-trailing "
    trail_env = {
        "CLAUDE_PROJECT_DIR": str(trail_proj),
        "PACT_TEST_MEMORY_DIR": str(trail_mem),
    }
    trail_writes = state_contract.resolved_compat_writes(
        env=trail_env, home=fake_home, cwd=tmp_path
    )
    assert trail_writes["project-memory"].path == trail_proj / ".claude" / "CLAUDE.md"
    assert trail_writes["memory-db"].path == trail_mem / "memory.db"
    assert state_contract.resolve_row(
        "project memory", state_root=state, env=trail_env, home=fake_home, cwd=tmp_path
    ) == (trail_proj / ".claude" / "CLAUDE.md",)

    tilde_trail_writes = state_contract.resolved_compat_writes(
        env={"CLAUDE_PROJECT_DIR": "~/proj ", "PACT_TEST_MEMORY_DIR": "~/mem "},
        home=fake_home,
        cwd=tmp_path,
    )
    assert tilde_trail_writes["project-memory"].path == fake_home / "proj " / ".claude" / "CLAUDE.md"
    assert tilde_trail_writes["memory-db"].path == fake_home / "mem " / "memory.db"

    blank_env_writes = state_contract.resolved_compat_writes(
        env={"CLAUDE_PROJECT_DIR": "   ", "PACT_TEST_MEMORY_DIR": "   "},
        home=fake_home,
        cwd=tmp_path,
    )
    assert blank_env_writes["project-memory"].path == tmp_path / ".claude" / "CLAUDE.md"
    assert blank_env_writes["memory-db"].path == fake_home / ".claude" / "pact-memory" / "memory.db"
    assert (
        state_contract.contract_problems(
            state_root=Path("/non-temp-state-r112"),
            env={"PACT_TEST_MEMORY_DIR": "   "},
            home=fake_home,
            cwd=tmp_path,
        )
        == []
    )
    non_temp_trail_problems = state_contract.contract_problems(
        state_root=Path("/non-temp-state-r112"),
        env={"PACT_TEST_MEMORY_DIR": "~/mem "},
        home=fake_home,
        cwd=tmp_path,
    )
    assert any("test_memory_dir_outside_temp_root:" in p for p in non_temp_trail_problems)

    for bad_env_var in ("CLAUDE_PROJECT_DIR", "PACT_TEST_MEMORY_DIR"):
        for bad_env_val in (
            "/tmp/bad\x00path",
            "/tmp/bad\x1bpath",
            "/tmp/bad\u00a0path",
            "/tmp/bad\ud800path",
            " /tmp/leading-space",
        ):
            with pytest.raises(ValueError):
                state_contract.resolved_compat_writes(
                    env={bad_env_var: bad_env_val}, home=fake_home, cwd=tmp_path
                )
            if bad_env_var == "CLAUDE_PROJECT_DIR":
                with pytest.raises(ValueError):
                    state_contract.resolve_row(
                        "project memory",
                        state_root=state,
                        env={bad_env_var: bad_env_val},
                        home=fake_home,
                        cwd=tmp_path,
                    )
            else:
                with pytest.raises(ValueError):
                    state_contract.contract_problems(
                        state_root=state,
                        env={bad_env_var: bad_env_val},
                        home=fake_home,
                        cwd=tmp_path,
                    )

    # 7) R112-SEC-N3: _kind() and contract_problems() use os.lstat/is_symlink_strict so Py3.14
    #    EACCES/ELOOP cannot fail open as missing.
    r112_sc_dir = tmp_path / "r112-sec-n3"
    r112_sc_dir.mkdir(mode=0o700)
    r112_reg = r112_sc_dir / "regfile"
    r112_reg.write_text("x\n", encoding="utf-8")
    r112_sub = r112_sc_dir / "subdir"
    r112_sub.mkdir(mode=0o700)
    r112_sym = r112_sc_dir / "symentry"
    r112_sym.symlink_to(r112_reg)

    r112_locked_mem_state = r112_sc_dir / "locked-mem-state"
    r112_locked_mem_dir = r112_locked_mem_state / "memory"
    r112_locked_mem_dir.mkdir(parents=True)
    (r112_locked_mem_dir / "memory.db").write_text("db\n", encoding="utf-8")

    r112_locked_pin_home = r112_sc_dir / "locked-pin-home"
    r112_locked_pin_dir = r112_locked_pin_home / ".claude" / "pact-memory"
    r112_locked_pin_dir.mkdir(parents=True)
    (r112_locked_pin_dir / "memory.db").write_text("pin\n", encoding="utf-8")

    r112_locked_target_home = r112_sc_dir / "locked-target-home"
    (r112_locked_target_home / ".claude" / "pact-memory").mkdir(parents=True)
    (r112_locked_target_home / ".claude" / "pact-memory" / "memory.db").symlink_to(
        r112_locked_mem_dir / "memory.db"
    )

    os.chmod(r112_locked_mem_dir, 0o000)
    os.chmod(r112_locked_pin_dir, 0o000)
    try:
        with monkeypatch.context() as mp_n3:
            mp_n3.setattr(Path, "is_symlink", lambda self: False)
            mp_n3.setattr(Path, "is_file", lambda self: False)
            mp_n3.setattr(Path, "is_dir", lambda self: False)
            mp_n3.setattr(Path, "exists", lambda self: False)

            assert state_contract._kind(r112_sc_dir / "absent") == (False, "missing", None)
            assert state_contract._kind(r112_reg / "child") == (False, "missing", None)
            assert state_contract._kind(r112_reg) == (True, "file", None)
            assert state_contract._kind(r112_sub) == (True, "directory", None)
            assert state_contract._kind(r112_sym) == (True, "symlink", str(r112_reg.resolve()))
            assert state_contract._kind(sc_loop_dir / "a" / "child") == (False, "unreadable", None)

            eloop_canon_probs = state_contract.contract_problems(
                state_root=sc_loop_dir / "a" / "state", env={}, home=fake_home
            )
            eloop_canon_unreadable = [
                p for p in eloop_canon_probs if p.startswith("memory_canonical_unreadable:")
            ]
            assert len(eloop_canon_unreadable) == 1 and (
                "cannot inspect canonical memory directory" in eloop_canon_unreadable[0]
            ), eloop_canon_probs
            eloop_pin_probs = state_contract.contract_problems(
                state_root=state, env={}, home=sc_loop_dir / "a" / "home"
            )
            assert any(p.startswith("memory_compat_unreadable:") for p in eloop_pin_probs), (
                eloop_pin_probs
            )

            if os.geteuid() != 0:
                assert state_contract._kind(r112_locked_mem_dir / "memory.db") == (
                    False,
                    "unreadable",
                    None,
                )
                eacces_canon_probs = state_contract.contract_problems(
                    state_root=r112_locked_mem_state, env={}, home=fake_home
                )
                assert any(
                    p.startswith("memory_canonical_unreadable:")
                    and "cannot inspect canonical store" in p
                    for p in eacces_canon_probs
                ), eacces_canon_probs
                # R113-TEST-S2 (kill M11): chmod 0000 state_root makes memory_dir itself unreadable
                # and emits exactly one memory_canonical_unreadable naming "canonical memory directory".
                r113_locked_state_root = r112_sc_dir / "locked-state-root"
                (r113_locked_state_root / "memory").mkdir(parents=True)
                os.chmod(r113_locked_state_root, 0o000)
                try:
                    eacces_root_probs = state_contract.contract_problems(
                        state_root=r113_locked_state_root, env={}, home=fake_home
                    )
                finally:
                    os.chmod(r113_locked_state_root, 0o700)
                root_unreadable = [
                    p for p in eacces_root_probs if p.startswith("memory_canonical_unreadable:")
                ]
                assert len(root_unreadable) == 1 and (
                    "cannot inspect canonical memory directory" in root_unreadable[0]
                ), eacces_root_probs
                eacces_pin_probs = state_contract.contract_problems(
                    state_root=state, env={}, home=r112_locked_pin_home
                )
                assert any(
                    p.startswith("memory_compat_unreadable:") for p in eacces_pin_probs
                ), eacces_pin_probs
                eacces_target_probs = state_contract.contract_problems(
                    state_root=r112_locked_mem_state, env={}, home=r112_locked_target_home
                )
                assert any(
                    p.startswith("memory_compat_unreadable:") for p in eacces_target_probs
                ), eacces_target_probs
    finally:
        os.chmod(r112_locked_mem_dir, 0o700)
        os.chmod(r112_locked_pin_dir, 0o700)

    # R113-ARCH-S2: docs/state-contract.md and contract_problems() docstring enumerate all 8 errors.
    contract_doc_text = (Path(__file__).resolve().parents[2] / "docs" / "state-contract.md").read_text(
        encoding="utf-8"
    )
    assert "eight contract errors:" in contract_doc_text
    for err_code in (
        "memory_compat_symlink_missing",
        "memory_canonical_symlinked",
        "memory_canonical_outside_pact_home",
        "memory_canonical_unreadable",
        "memory_compat_target_outside_pact_home",
        "memory_compat_target_missing",
        "memory_compat_unreadable",
        "test_memory_dir_outside_temp_root",
    ):
        assert err_code in contract_doc_text, err_code
        assert err_code in (state_contract.contract_problems.__doc__ or ""), err_code

    # 8) R115-SEC-L3: canonical_contract_problems() runs all four HOME-independent checks
    #    under invalid HOME without calling resolve_safe_home(), and validates
    #    PACT_TEST_MEMORY_DIR even when state_root is None.
    r115_sym_victim = tmp_path / "r115-sc-sym-victim"
    r115_sym_victim.mkdir()
    (r115_sym_victim / "memory.db").write_bytes(b"outside")
    r115_sym_state = tmp_path / "r115-sc-sym-state"
    r115_sym_state.mkdir()
    (r115_sym_state / "memory").symlink_to(r115_sym_victim, target_is_directory=True)

    for r115_bad_home in ("", " /tmp/evil", "relative-home"):
        assert (
            state_contract.canonical_contract_problems(
                state_root=state, env={"HOME": r115_bad_home}
            )
            == []
        )
        r115_sym_probs = state_contract.canonical_contract_problems(
            state_root=r115_sym_state, env={"HOME": r115_bad_home}
        )
        assert any(
            p.startswith("memory_canonical_symlinked:") for p in r115_sym_probs
        ), (r115_bad_home, r115_sym_probs)
        assert any(
            p.startswith("memory_canonical_outside_pact_home:") for p in r115_sym_probs
        ), (r115_bad_home, r115_sym_probs)

        r115_eloop_probs = state_contract.canonical_contract_problems(
            state_root=sc_loop_dir / "a" / "state", env={"HOME": r115_bad_home}
        )
        assert any(
            p.startswith("memory_canonical_unreadable:") for p in r115_eloop_probs
        ), (r115_bad_home, r115_eloop_probs)

        r115_oot_probs = state_contract.canonical_contract_problems(
            state_root=Path("/pact-harness-durable-state-r115"),
            env={
                "HOME": r115_bad_home,
                "PACT_TEST_MEMORY_DIR": str(tmp_path / "r115-mem"),
            },
        )
        assert any(
            p.startswith("test_memory_dir_outside_temp_root:") for p in r115_oot_probs
        ), (r115_bad_home, r115_oot_probs)

        assert (
            state_contract.canonical_contract_problems(
                state_root=None,
                env={
                    "HOME": r115_bad_home,
                    "PACT_TEST_MEMORY_DIR": str(tmp_path / "r115-mem"),
                },
            )
            == []
        )
        for r115_bad_tmd in (" /tmp/evil", "/tmp/bad\x00path", "/tmp/bad\u00a0path"):
            with pytest.raises(ValueError):
                state_contract.canonical_contract_problems(
                    state_root=state,
                    env={"HOME": r115_bad_home, "PACT_TEST_MEMORY_DIR": r115_bad_tmd},
                )
            with pytest.raises(ValueError):
                state_contract.canonical_contract_problems(
                    state_root=None,
                    env={"HOME": r115_bad_home, "PACT_TEST_MEMORY_DIR": r115_bad_tmd},
                )

    for canonical_err_code in (
        "memory_canonical_symlinked",
        "memory_canonical_outside_pact_home",
        "memory_canonical_unreadable",
        "test_memory_dir_outside_temp_root",
    ):
        assert canonical_err_code in (
            state_contract.canonical_contract_problems.__doc__ or ""
        ), canonical_err_code
