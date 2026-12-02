"""The committed state contract: doc/code parity, resolvers and the two guards."""

from __future__ import annotations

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


def test_contract_has_one_row_per_path_and_a_known_owner() -> None:
    names = [row.path for row in state_contract.CONTRACT]
    assert len(names) == len(set(names)) == 18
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


def test_install_paths_already_follow_pact_home_and_dsh_home(tmp_path: Path) -> None:
    # Design section 7: no install/ change. venv_root is state-root based and
    # the profile dir derives from DSH_HOME (install/dsh.py:334-338).
    state = tmp_path / "state"
    assert venv_root(state_root=state) == state / "venv"
    assert resolve_dsh_home(env={"DSH_HOME": str(tmp_path / "dsh")}) == tmp_path / "dsh"
    assert resolve_dsh_home(env={}, home=tmp_path / "home") == tmp_path / "home" / ".dsh"
    profile_home = resolve_dsh_home(env={"DSH_HOME": str(tmp_path / "dsh")})
    assert (profile_home / "profiles" / "p").parent == tmp_path / "dsh" / "profiles"
