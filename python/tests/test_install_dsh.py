"""Installing the bridge into a DSH profile."""

from __future__ import annotations

from pathlib import Path

import pytest

from pact_harness.install.dsh import (
    _DEFAULT_GATES,
    MANAGED_BEGIN,
    MANAGED_END,
    InstallError,
    apply_managed_block,
    install_dsh,
    managed_block,
    uninstall_dsh,
)
from pact_harness.install.modes import (
    ModeTableError,
    ProfileTarget,
    edit_profile_table,
    parse_profile_table,
    read_profile_table,
)


class Completed:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def recorder(returncode: int = 0):
    calls: list[list[str]] = []

    def runner(argv, **kwargs):
        calls.append(list(argv))
        return Completed(returncode)

    return calls, runner


def adapter(tmp_path: Path) -> Path:
    directory = tmp_path / "adapter"
    directory.mkdir(exist_ok=True)
    (directory / "package.json").write_text("{}")
    return directory


def test_managed_block_is_a_yaml_sequence_entry() -> None:
    text = managed_block("shadow", ("merge_guard_pre", "git_commit_check"))
    assert text.startswith(MANAGED_BEGIN)
    assert text.rstrip().endswith(MANAGED_END)
    assert "- id: pact-dsh" in text
    assert "mode: shadow" in text
    assert "      - merge_guard_pre" in text


def test_managed_block_pins_the_interpreter() -> None:
    text = managed_block("shadow", ("a",), interpreter="/opt/pact/bin/python")
    assert '    python: "/opt/pact/bin/python"' in text
    assert "python:" not in managed_block("shadow", ("a",))
    parsed = parse_profile_table(text)
    assert parsed is not None and parsed.interpreter == "/opt/pact/bin/python"


def test_block_replaces_an_empty_sequence() -> None:
    result = apply_managed_block("[]\n", managed_block("shadow", ("a",)))
    assert result.startswith(MANAGED_BEGIN)
    assert "[]" not in result


def test_block_preserves_comments() -> None:
    existing = "# my profile notes\n[]\n"
    result = apply_managed_block(existing, managed_block("shadow", ("a",)))
    assert "# my profile notes" in result
    assert "- id: pact-dsh" in result


def test_block_appends_to_existing_entries() -> None:
    existing = "- id: something-else\n  config:\n    x: 1\n"
    result = apply_managed_block(existing, managed_block("shadow", ("a",)))
    assert result.startswith("- id: something-else")
    assert "- id: pact-dsh" in result


def test_install_is_idempotent() -> None:
    block = managed_block("shadow", ("a",))
    once = apply_managed_block("[]\n", block)
    twice = apply_managed_block(once, block)
    assert twice.count(MANAGED_BEGIN) == 1
    assert twice.count(MANAGED_END) == 1


def test_install_writes_the_patch_and_reports_it(tmp_path: Path) -> None:
    home = tmp_path / "dsh"
    result = install_dsh(
        profile="pact",
        dsh_home=home,
        adapter_dir=adapter(tmp_path),
        register=False,
    )
    patch = home / "profiles" / "pact" / "cordis.patch.yml"
    assert result.patch_path == patch
    assert patch.is_file()
    text = patch.read_text()
    assert "- id: pact-dsh" in text
    assert "merge_guard_pre" in text
    assert any("skipped dsh plugin add" in note for note in result.notes)


def test_install_materialises_a_bootable_profile_then_registers(tmp_path: Path) -> None:
    calls, runner = recorder()
    result = install_dsh(
        profile="pact",
        dsh_home=tmp_path / "dsh",
        adapter_dir=adapter(tmp_path),
        cli="/usr/local/bin/dsh",
        runner=runner,
        register=True,
    )
    assert calls == [
        [
            "/usr/local/bin/dsh",
            "--profile",
            "pact",
            "--from-default-profile",
            "headless",
            "--dump-config",
        ],
        [
            "/usr/local/bin/dsh",
            "plugin",
            "--profile",
            "pact",
            "add",
            str(adapter(tmp_path)),
        ],
    ]
    assert [command.returncode for command in result.commands] == [0, 0]


def test_an_existing_profile_is_not_recreated(tmp_path: Path) -> None:
    home = tmp_path / "dsh"
    profile = home / "profiles" / "pact"
    profile.mkdir(parents=True)
    (profile / "package.json").write_text("{}")
    calls, runner = recorder()
    install_dsh(
        profile="pact",
        dsh_home=home,
        adapter_dir=adapter(tmp_path),
        cli="/usr/local/bin/dsh",
        runner=runner,
        register=True,
    )
    assert calls == [
        ["/usr/local/bin/dsh", "plugin", "--profile", "pact", "add", str(adapter(tmp_path))]
    ]


def test_base_profile_can_be_disabled(tmp_path: Path) -> None:
    calls, runner = recorder()
    install_dsh(
        profile="pact",
        dsh_home=tmp_path / "dsh",
        adapter_dir=adapter(tmp_path),
        cli="/usr/local/bin/dsh",
        runner=runner,
        register=True,
        base_profile=None,
    )
    assert len(calls) == 1
    assert calls[0][1] == "plugin"


def test_a_failed_registration_stops_the_install(tmp_path: Path) -> None:
    calls, runner = recorder(returncode=1)
    with pytest.raises(InstallError, match="dsh plugin add failed"):
        install_dsh(
            profile="pact",
            dsh_home=tmp_path / "dsh",
            adapter_dir=adapter(tmp_path),
            cli="/usr/local/bin/dsh",
            runner=runner,
        )


def test_off_mode_enforces_nothing(tmp_path: Path) -> None:
    result = install_dsh(
        profile="pact",
        dsh_home=tmp_path / "dsh",
        adapter_dir=adapter(tmp_path),
        mode="off",
        register=False,
    )
    assert result.mode == "off"
    assert result.enforce_gates == ()


def test_an_unknown_mode_is_refused(tmp_path: Path) -> None:
    with pytest.raises(InstallError, match="mode must be"):
        install_dsh(
            profile="pact",
            dsh_home=tmp_path / "dsh",
            adapter_dir=adapter(tmp_path),
            mode="sometimes",
            register=False,
        )


def test_uninstall_removes_only_the_block(tmp_path: Path) -> None:
    home = tmp_path / "dsh"
    install_dsh(profile="pact", dsh_home=home, adapter_dir=adapter(tmp_path), register=False)
    patch = home / "profiles" / "pact" / "cordis.patch.yml"
    patch.write_text("# keep me\n- id: someone-else\n  config:\n    x: 1\n" + patch.read_text())
    result = uninstall_dsh(profile="pact", dsh_home=home, unregister=False)
    assert result.block_removed is True
    text = patch.read_text()
    assert MANAGED_BEGIN not in text
    assert "- id: someone-else" in text
    assert "# keep me" in text


def test_install_writes_a_playbook_and_references_it(tmp_path: Path) -> None:
    home = tmp_path / "dsh"
    result = install_dsh(
        profile="pact",
        dsh_home=home,
        adapter_dir=adapter(tmp_path),
        register=False,
    )
    playbook = result.profile_dir / "pact-playbook.json"
    text = result.patch_path.read_text()
    if playbook.is_file():
        parsed = parse_profile_table(text)
        assert parsed is not None
        assert parsed.playbook == str(playbook)
    else:
        # Compilation is best-effort; when it fails the install says why.
        assert any("playbook not built" in note for note in result.notes)


def test_uninstall_removes_the_generated_playbook(tmp_path: Path) -> None:
    home = tmp_path / "dsh"
    install_dsh(profile="pact", dsh_home=home, adapter_dir=adapter(tmp_path), register=False)
    playbook = home / "profiles" / "pact" / "pact-playbook.json"
    uninstall_dsh(profile="pact", dsh_home=home, unregister=False)
    assert not playbook.exists()


def test_uninstall_reports_an_absent_block(tmp_path: Path) -> None:
    home = tmp_path / "dsh"
    profile = home / "profiles" / "pact"
    profile.mkdir(parents=True)
    (profile / "cordis.patch.yml").write_text("[]\n")
    result = uninstall_dsh(profile="pact", dsh_home=home, unregister=False)
    assert result.block_removed is False


def test_uninstall_calls_the_remove_command(tmp_path: Path) -> None:
    calls, runner = recorder()
    uninstall_dsh(
        profile="pact",
        dsh_home=tmp_path / "dsh",
        cli="/usr/local/bin/dsh",
        runner=runner,
        unregister=True,
    )
    assert calls == [
        [
            "/usr/local/bin/dsh",
            "plugin",
            "--profile",
            "pact",
            "remove",
            "@pact-harness/dsh",
        ]
    ]


def test_managed_block_seeds_an_empty_gates_table() -> None:
    text = managed_block("shadow", ("a",))
    assert "    gates: {}" in text
    parsed = parse_profile_table(text)
    assert parsed is not None
    assert parsed.gates == {}


def test_managed_block_renders_an_explicit_gates_table() -> None:
    text = managed_block("shadow", ("a",), gates={"worktree_guard": "enforce"})
    parsed = parse_profile_table(text)
    assert parsed is not None
    assert dict(parsed.gates) == {"worktree_guard": "enforce"}


def test_install_writes_the_seeded_gates_table(tmp_path: Path) -> None:
    home = tmp_path / "dsh"
    install_dsh(profile="pact", dsh_home=home, adapter_dir=adapter(tmp_path), register=False)
    text = (home / "profiles" / "pact" / "cordis.patch.yml").read_text()
    assert "    gates: {}" in text
    parsed = parse_profile_table(text)
    assert parsed is not None
    assert parsed.gates == {}


def test_reinstall_preserves_an_edited_gates_table(tmp_path: Path) -> None:
    # F1: re-running `pact install` used to rewrite the managed block with
    # gates: {}, silently discarding edits made through `pact mode`. The
    # edit is user state and a reinstall is a redeploy, not a reset.
    home = tmp_path / "dsh"
    install_dsh(profile="pact", dsh_home=home, adapter_dir=adapter(tmp_path), register=False)
    patch = home / "profiles" / "pact" / "cordis.patch.yml"
    target = ProfileTarget(profile="pact", profile_dir=patch.parent, patch_path=patch)
    edit_profile_table(target, {"bootstrap_gate": "enforce"})
    edited = read_profile_table(target)
    assert edited is not None
    assert dict(edited.gates) == {"bootstrap_gate": "enforce"}

    install_dsh(profile="pact", dsh_home=home, adapter_dir=adapter(tmp_path), register=False)

    after = read_profile_table(target)
    assert after is not None
    assert dict(after.gates) == {"bootstrap_gate": "enforce"}
    text = patch.read_text()
    assert "bootstrap_gate: enforce" in text
    assert "gates: {}" not in text


def test_reinstall_preserves_an_explicit_empty_table(tmp_path: Path) -> None:
    home = tmp_path / "dsh"
    install_dsh(profile="pact", dsh_home=home, adapter_dir=adapter(tmp_path), register=False)
    install_dsh(profile="pact", dsh_home=home, adapter_dir=adapter(tmp_path), register=False)
    patch = home / "profiles" / "pact" / "cordis.patch.yml"
    text = patch.read_text()
    assert "    gates: {}" in text
    parsed = parse_profile_table(text)
    assert parsed is not None
    assert parsed.gates == {}


def test_an_unknown_enforce_gate_is_refused(tmp_path: Path) -> None:
    with pytest.raises(InstallError, match='unknown gate "not_a_gate"'):
        install_dsh(
            profile="pact",
            dsh_home=tmp_path / "dsh",
            adapter_dir=adapter(tmp_path),
            register=False,
            enforce_gates=["not_a_gate"],
        )


def test_a_traversal_profile_is_refused(tmp_path: Path) -> None:
    # The install path must validate the profile exactly like pact mode: one
    # directory name, never a path that escapes profiles/.
    with pytest.raises(ModeTableError, match="single path component"):
        install_dsh(profile="../x", dsh_home=tmp_path / "dsh", register=False)
    with pytest.raises(ModeTableError, match="single path component"):
        install_dsh(profile="a/b", dsh_home=tmp_path / "dsh", register=False)


def test_a_crafted_enforce_gate_scalar_cannot_inject_yaml(tmp_path: Path, monkeypatch) -> None:
    # The renderer validates every enforceGates id, so a crafted value cannot
    # break out of the block even when the matrix (and its membership check) is
    # unavailable.
    crafted_values = (
        "x" + chr(10) + "    gates: {}",
        "merge_guard_pre: enforce",
        "- merge_guard_pre",
    )
    for crafted in crafted_values:
        with pytest.raises(ModeTableError, match="invalid gate id"):
            managed_block("shadow", (crafted,))
    text = managed_block("shadow", ("merge_guard_pre",))
    assert "      - merge_guard_pre" in text

    monkeypatch.setattr("pact_harness.install.dsh._known_gate_ids", lambda: None)
    with pytest.raises(ModeTableError, match="invalid gate id"):
        install_dsh(
            profile="pact",
            dsh_home=tmp_path / "dsh",
            adapter_dir=adapter(tmp_path),
            register=False,
            enforce_gates=["x" + chr(10) + "    gates: {}"],
        )


def _matrix_enforce_rows() -> tuple[str, ...]:
    from pact_harness import paths
    from pact_harness.conformance.gates import harness_matrix_path, load_matrix

    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    matrix = load_matrix(harness_matrix_path(root))
    return tuple(row.gate for row in matrix.rows if row.mode == "enforce")


def test_the_default_enforce_seed_is_derived_from_the_matrix(tmp_path: Path) -> None:
    # S2: the constants are the wheel fallback, not a second SSOT. Bind them to
    # the matrix's enforce rows and to what an install actually writes.
    expected = _matrix_enforce_rows()
    assert _DEFAULT_GATES == expected
    result = install_dsh(
        profile="pact",
        dsh_home=tmp_path / "dsh",
        adapter_dir=adapter(tmp_path),
        register=False,
    )
    assert result.enforce_gates == expected


def test_the_wheel_fallback_uses_the_default_constants(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr("pact_harness.install.dsh._load_matrix", lambda: None)
    result = install_dsh(
        profile="pact",
        dsh_home=tmp_path / "dsh",
        adapter_dir=adapter(tmp_path),
        register=False,
    )
    assert result.enforce_gates == _DEFAULT_GATES


def test_install_may_enforce_a_known_unproven_gate(tmp_path: Path) -> None:
    # B1c: opt-in enforcement for a known matrix id needs no --force.
    result = install_dsh(
        profile="pact",
        dsh_home=tmp_path / "dsh",
        adapter_dir=adapter(tmp_path),
        register=False,
        mode="enforce",
        enforce_gates=["worktree_guard"],
    )
    assert result.enforce_gates == ("worktree_guard",)


def test_a_corrupt_matrix_refuses_the_install(tmp_path: Path, monkeypatch) -> None:
    # N2: a checkout with a broken matrix must not silently skip the
    # enforceGates membership check and write the typo.
    from pact_harness.conformance.gates import GateMatrixError

    def broken(*args, **kwargs):
        raise GateMatrixError("synthetic corruption")

    monkeypatch.setattr("pact_harness.conformance.gates.load_matrix", broken)
    with pytest.raises(InstallError, match="gate matrix unreadable"):
        install_dsh(
            profile="pact",
            dsh_home=tmp_path / "dsh",
            adapter_dir=adapter(tmp_path),
            register=False,
            enforce_gates=["typo"],
        )


def test_a_wheel_install_keeps_format_only_validation(
    tmp_path: Path, monkeypatch
) -> None:
    # N2: no checkout means no membership list, but the id grammar still holds.
    monkeypatch.setattr("pact_harness.paths.find_harness_root", lambda *args, **kwargs: None)
    result = install_dsh(
        profile="pact",
        dsh_home=tmp_path / "dsh",
        adapter_dir=adapter(tmp_path),
        register=False,
        enforce_gates=["worktree_guard"],
    )
    assert result.enforce_gates == ("worktree_guard",)
    with pytest.raises(ModeTableError, match="invalid gate id"):
        install_dsh(
            profile="pact",
            dsh_home=tmp_path / "dsh2",
            adapter_dir=adapter(tmp_path),
            register=False,
            enforce_gates=["Bad-ID"],
        )
