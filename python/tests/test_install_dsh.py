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
    resolve_adapter_dir,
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


def test_a_missing_harness_root_names_the_remedies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # UX (pip/uv-tool-only): the failure is true but used to be a dead end. The
    # message must name the checkout requirement and the ways out.
    monkeypatch.setattr("pact_harness.paths.find_harness_root", lambda *args, **kwargs: None)
    with pytest.raises(InstallError) as caught:
        install_dsh(profile="pact", dsh_home=tmp_path / "dsh", register=False)
    message = str(caught.value)
    for phrase in (
        "harness root not found",
        "checkout",
        "--editable",
        "pip install -e ./python",
        "PYTHONPATH=python/src",
        "install dsh --profile",
        "dsh plugin --profile",
        "add @pact-harness/dsh",
    ):
        assert phrase in message, f"the refusal does not name the remedy: {phrase!r}"


def test_an_incomplete_harness_checkout_names_the_remedies(tmp_path: Path) -> None:
    # Same checkout-confusion class: a root exists but has no adapters/dsh.
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    with pytest.raises(InstallError) as caught:
        resolve_adapter_dir(checkout)
    message = str(caught.value)
    assert "bridge package not found" in message
    for phrase in (
        "checkout",
        "--editable",
        "pip install -e ./python",
        "PYTHONPATH=python/src",
        "dsh plugin --profile",
        "add @pact-harness/dsh",
    ):
        assert phrase in message, f"the refusal does not name the remedy: {phrase!r}"


def test_managed_block_is_a_yaml_sequence_entry() -> None:
    text = managed_block("shadow", ("merge_guard_pre", "git_commit_check"))
    assert text.startswith(MANAGED_BEGIN)
    assert text.rstrip().endswith(MANAGED_END)
    assert "- id: pact-dsh" in text
    assert "mode: shadow" in text
    assert "      - merge_guard_pre" in text


def test_an_empty_enforce_list_renders_as_an_explicit_yaml_list() -> None:
    # G-45: a bare `enforceGates:` key is YAML null, and the bridge's loader
    # requires an array. The empty render must be the explicit `[]`.
    text = managed_block("off", ())
    assert "    enforceGates: []" in text
    assert "    enforceGates:\n" not in text
    parsed = parse_profile_table(text)
    assert parsed is not None
    assert parsed.enforce_gates == ()


def test_an_off_mode_install_writes_a_list_not_a_null(tmp_path: Path) -> None:
    home = tmp_path / "dsh"
    result = install_dsh(
        profile="pact",
        dsh_home=home,
        adapter_dir=adapter(tmp_path),
        mode="off",
        register=False,
    )
    text = result.patch_path.read_text(encoding="utf-8")
    assert "    enforceGates: []" in text
    assert "    enforceGates:\n" not in text
    parsed = parse_profile_table(text)
    assert parsed is not None and parsed.enforce_gates == ()


def _edit_block(patch: Path, *, mode: str, enforce: tuple[str, ...]) -> None:
    """Simulate a user edit of the block's install-owned settings (G-44)."""
    existing = patch.read_text(encoding="utf-8")
    patch.write_text(
        apply_managed_block(existing, managed_block(mode, enforce, gates={})),
        encoding="utf-8",
    )


def test_reinstall_preserves_mode_and_enforce_gates(tmp_path: Path) -> None:
    # G-44: a plain reinstall must not recompute mode/enforceGates from the
    # install flags. The F1 fix preserved only the per-gate table.
    home = tmp_path / "dsh"
    install_dsh(profile="pact", dsh_home=home, adapter_dir=adapter(tmp_path), register=False)
    patch = home / "profiles" / "pact" / "cordis.patch.yml"
    _edit_block(patch, mode="enforce", enforce=("worktree_guard",))

    result = install_dsh(
        profile="pact", dsh_home=home, adapter_dir=adapter(tmp_path), register=False
    )

    parsed = parse_profile_table(patch.read_text(encoding="utf-8"))
    assert parsed is not None
    assert parsed.mode == "enforce", "the reinstall reverted the block's mode"
    assert parsed.enforce_gates == ("worktree_guard",)
    assert (result.mode, result.enforce_gates) == ("enforce", ("worktree_guard",))


def test_a_reset_restores_the_flag_values(tmp_path: Path) -> None:
    # G-44: the escape hatch still resets mode/enforceGates to the defaults.
    home = tmp_path / "dsh"
    install_dsh(profile="pact", dsh_home=home, adapter_dir=adapter(tmp_path), register=False)
    patch = home / "profiles" / "pact" / "cordis.patch.yml"
    _edit_block(patch, mode="enforce", enforce=("worktree_guard",))

    install_dsh(
        profile="pact",
        dsh_home=home,
        adapter_dir=adapter(tmp_path),
        register=False,
        reset=True,
    )

    parsed = parse_profile_table(patch.read_text(encoding="utf-8"))
    assert parsed is not None
    assert parsed.mode == "shadow"
    assert parsed.enforce_gates == _DEFAULT_GATES


def test_explicit_flags_still_apply_on_reinstall(tmp_path: Path) -> None:
    # G-44: an explicit --mode/--enforce-gate is not preservation state; it wins.
    home = tmp_path / "dsh"
    install_dsh(profile="pact", dsh_home=home, adapter_dir=adapter(tmp_path), register=False)
    patch = home / "profiles" / "pact" / "cordis.patch.yml"
    _edit_block(patch, mode="enforce", enforce=("worktree_guard",))

    result = install_dsh(
        profile="pact",
        dsh_home=home,
        adapter_dir=adapter(tmp_path),
        mode="off",
        register=False,
    )

    parsed = parse_profile_table(patch.read_text(encoding="utf-8"))
    assert parsed is not None
    assert parsed.mode == "off"
    assert parsed.enforce_gates == ()
    assert "    enforceGates: []" in patch.read_text(encoding="utf-8")
    assert result.mode == "off"


def test_a_corrupt_preserved_enforce_gate_names_the_reset(tmp_path: Path) -> None:
    # Amendment: preservation is not auto-repair, but the failure must name the
    # escape hatch a user can run to recover.
    home = tmp_path / "dsh"
    install_dsh(profile="pact", dsh_home=home, adapter_dir=adapter(tmp_path), register=False)
    patch = home / "profiles" / "pact" / "cordis.patch.yml"
    _edit_block(patch, mode="shadow", enforce=("not_a_gate",))

    with pytest.raises(InstallError) as caught:
        install_dsh(profile="pact", dsh_home=home, adapter_dir=adapter(tmp_path), register=False)
    message = str(caught.value)
    assert 'unknown gate "not_a_gate"' in message
    assert "--reset" in message, "the refusal does not name the recovery flag"
    assert "--profile pact" in message


def test_a_corrupt_preserved_mode_names_the_reset(tmp_path: Path) -> None:
    home = tmp_path / "dsh"
    install_dsh(profile="pact", dsh_home=home, adapter_dir=adapter(tmp_path), register=False)
    patch = home / "profiles" / "pact" / "cordis.patch.yml"
    corrupted = patch.read_text(encoding="utf-8").replace(
        "    mode: shadow", "    mode: sometimes", 1
    )
    patch.write_text(corrupted, encoding="utf-8")

    with pytest.raises(InstallError) as caught:
        install_dsh(profile="pact", dsh_home=home, adapter_dir=adapter(tmp_path), register=False)
    message = str(caught.value)
    assert "sometimes" in message
    assert "--reset" in message, "the refusal does not name the recovery flag"


def _profile_dir(home: Path) -> Path:
    profile = home / "profiles" / "pact"
    profile.mkdir(parents=True)
    return profile


def test_install_follows_a_symlinked_profile(tmp_path: Path) -> None:
    # G-46: a dotfiles-managed profile patch is a symlink; the install must
    # update the target and leave the link in place, exactly like pact mode.
    home = tmp_path / "dsh"
    profile = _profile_dir(home)
    real = tmp_path / "dotfiles" / "cordis.patch.yml"
    real.parent.mkdir()
    real.write_text("[]\n", encoding="utf-8")
    patch = profile / "cordis.patch.yml"
    patch.symlink_to(real)

    install_dsh(profile="pact", dsh_home=home, adapter_dir=adapter(tmp_path), register=False)

    assert patch.is_symlink(), "the install must not replace the dotfiles link"
    assert MANAGED_BEGIN in real.read_text(encoding="utf-8")


def test_install_refuses_a_symlink_cycle_cleanly(tmp_path: Path) -> None:
    # G-46: a cycle used to surface as a raw OSError traceback; it must be the
    # clean ModeTableError class pact mode uses.
    home = tmp_path / "dsh"
    profile = _profile_dir(home)
    first = tmp_path / "a.yml"
    second = tmp_path / "b.yml"
    first.symlink_to(second)
    second.symlink_to(first)
    (profile / "cordis.patch.yml").symlink_to(first)

    with pytest.raises(ModeTableError, match="symlink cycle"):
        install_dsh(profile="pact", dsh_home=home, adapter_dir=adapter(tmp_path), register=False)


def test_install_refuses_a_dangling_profile_symlink(tmp_path: Path) -> None:
    # G-46: a dangling link must be refused, not materialised as a new file.
    home = tmp_path / "dsh"
    profile = _profile_dir(home)
    missing = tmp_path / "missing.yml"
    (profile / "cordis.patch.yml").symlink_to(missing)

    with pytest.raises(ModeTableError, match="symlink target does not exist"):
        install_dsh(profile="pact", dsh_home=home, adapter_dir=adapter(tmp_path), register=False)
    assert not missing.exists(), "a dangling link must not be materialised"


def test_install_refuses_a_read_only_patch_naming_the_resolved_target(
    tmp_path: Path,
) -> None:
    # G-46: the refusal names the link AND the target whose mode forbids it.
    home = tmp_path / "dsh"
    profile = _profile_dir(home)
    real = tmp_path / "dotfiles" / "cordis.patch.yml"
    real.parent.mkdir()
    real.write_text("[]\n", encoding="utf-8")
    real.chmod(0o444)
    (profile / "cordis.patch.yml").symlink_to(real)

    with pytest.raises(ModeTableError) as caught:
        install_dsh(profile="pact", dsh_home=home, adapter_dir=adapter(tmp_path), register=False)
    message = str(caught.value)
    assert "read-only" in message
    assert "0444" in message
    assert str(real) in message, "the refusal no longer names the resolved target"


def test_uninstall_refuses_a_symlink_cycle_cleanly(tmp_path: Path) -> None:
    home = tmp_path / "dsh"
    profile = _profile_dir(home)
    first = tmp_path / "a.yml"
    second = tmp_path / "b.yml"
    first.symlink_to(second)
    second.symlink_to(first)
    (profile / "cordis.patch.yml").symlink_to(first)

    with pytest.raises(ModeTableError, match="symlink cycle"):
        uninstall_dsh(profile="pact", dsh_home=home, unregister=False)


def test_uninstall_refuses_a_dangling_symlink(tmp_path: Path) -> None:
    home = tmp_path / "dsh"
    profile = _profile_dir(home)
    (profile / "cordis.patch.yml").symlink_to(tmp_path / "missing.yml")

    with pytest.raises(ModeTableError, match="symlink target does not exist"):
        uninstall_dsh(profile="pact", dsh_home=home, unregister=False)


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


GUI_PROFILE_PATCH = """# Your patch layer for this dsh profile, applied after every bundle layer:
# a top-level YAML array of loader patch entries (id-targeted config overrides,
# disables, and insert lists).
- id: ui-settings-general
  name: "@deepseek-ai/dsh-client-ui-settings-general"
  config:
    welcomeNoticeVersion: 2026-08-13.1
- id: agent-default-model
  name: "@deepseek-ai/dsh-agent-default-model"
  config:
    provider: deepseek-account
    model: deepseek-flash
    reasoningEffort: max
"""


def gui_profile(tmp_path: Path) -> Path:
    """A representative app-managed desktop profile: rows plus unrelated files."""
    home = tmp_path / "dsh"
    profile = home / "profiles" / "desktop"
    profile.mkdir(parents=True)
    (profile / "package.json").write_text('{"name": "dsh-desktop"}\n', encoding="utf-8")
    (profile / "cordis.patch.yml").write_text(GUI_PROFILE_PATCH, encoding="utf-8")
    (profile / "cordis.yml").write_text("entries: []\n", encoding="utf-8")
    (profile / "settings.json").write_text('{"theme": "dark"}\n', encoding="utf-8")
    (profile / ".plugin-manager").mkdir()
    (profile / ".plugin-manager" / "state.json").write_text("{}\n", encoding="utf-8")
    return home


def profile_files(profile_dir: Path) -> dict[str, bytes]:
    """Every file in a profile, keyed by relative path."""
    return {
        str(path.relative_to(profile_dir)): path.read_bytes()
        for path in sorted(profile_dir.rglob("*"))
        if path.is_file()
    }


def test_w_gui_1_install_appends_only_the_block_and_uninstall_restores_bytes(
    tmp_path: Path,
) -> None:
    # W-GUI-1 (G-19): a supported desktop install touches only its managed block
    # and the playbook it generates; uninstall restores the patch byte for byte.
    home = gui_profile(tmp_path)
    profile_dir = home / "profiles" / "desktop"
    patch = profile_dir / "cordis.patch.yml"
    before = patch.read_bytes()
    installed_files = {
        name: content
        for name, content in profile_files(profile_dir).items()
        if name != "cordis.patch.yml"
    }

    result = install_dsh(
        profile="desktop",
        dsh_home=home,
        adapter_dir=adapter(tmp_path),
        register=False,
    )

    after = patch.read_bytes()
    assert after.startswith(before), "install rewrote bytes it does not own"
    appended = after[len(before) :].decode()
    assert appended.count(MANAGED_BEGIN) == 1
    assert appended.startswith(MANAGED_BEGIN)
    assert "gates: {}" in appended
    assert result.patch_path == patch
    assert (profile_dir / "pact-playbook.json").is_file()
    still_installed = {
        name: content
        for name, content in profile_files(profile_dir).items()
        if name != "cordis.patch.yml" and name != "pact-playbook.json"
    }
    assert still_installed == installed_files

    uninstall = uninstall_dsh(profile="desktop", dsh_home=home, unregister=False)
    assert uninstall.block_removed is True
    assert patch.read_bytes() == before, "uninstall did not restore the patch byte for byte"
    assert not (profile_dir / "pact-playbook.json").exists()
    assert {
        name: content
        for name, content in profile_files(profile_dir).items()
        if name != "cordis.patch.yml"
    } == installed_files


def test_w_gui_1_a_patch_without_a_trailing_newline_gains_one(tmp_path: Path) -> None:
    # Declared residual: appending a YAML entry to a file that does not end with
    # a newline requires adding one, and uninstall cannot know it was not there.
    # The representative profile (above) ends with a newline and restores exactly.
    home = tmp_path / "dsh"
    profile = home / "profiles" / "desktop"
    profile.mkdir(parents=True)
    (profile / "package.json").write_text("{}", encoding="utf-8")
    before = b"- id: example\n  config:\n    x: 1"
    (profile / "cordis.patch.yml").write_bytes(before)

    install_dsh(profile="desktop", dsh_home=home, adapter_dir=adapter(tmp_path), register=False)
    uninstall_dsh(profile="desktop", dsh_home=home, unregister=False)
    assert (profile / "cordis.patch.yml").read_bytes() == before + b"\n"


def test_w_gui_1_an_empty_patch_restores_the_canonical_empty_sequence(
    tmp_path: Path,
) -> None:
    home = tmp_path / "dsh"
    profile = home / "profiles" / "desktop"
    profile.mkdir(parents=True)
    (profile / "package.json").write_text("{}\n", encoding="utf-8")
    (profile / "cordis.patch.yml").write_text("[]\n", encoding="utf-8")

    install_dsh(profile="desktop", dsh_home=home, adapter_dir=adapter(tmp_path), register=False)
    uninstall_dsh(profile="desktop", dsh_home=home, unregister=False)
    assert (profile / "cordis.patch.yml").read_text() == "[]\n"


def test_a_desktop_profile_is_never_created_from_a_template(tmp_path: Path) -> None:
    # G-19: the app owns the profile's shape and its boot. An install that
    # materialises a CLI template would contest that ownership, so it refuses a
    # profile that does not exist yet instead of fabricating one.
    calls, runner = recorder()
    with pytest.raises(InstallError, match="belongs to the DeepSeek Harness app"):
        install_dsh(
            profile="desktop",
            dsh_home=tmp_path / "fresh-dsh",
            adapter_dir=adapter(tmp_path),
            cli="/usr/local/bin/dsh",
            runner=runner,
            register=True,
        )
    assert calls == []


def test_an_existing_desktop_profile_is_never_template_materialised(tmp_path: Path) -> None:
    home = gui_profile(tmp_path)
    calls, runner = recorder()
    install_dsh(
        profile="desktop",
        dsh_home=home,
        adapter_dir=adapter(tmp_path),
        cli="/usr/local/bin/dsh",
        runner=runner,
        register=True,
        base_profile="headless",
    )
    assert len(calls) == 1
    assert calls[0][1] == "plugin"
    assert "--from-default-profile" not in calls[0]


def test_a_failed_cli_registration_for_the_desktop_profile_is_a_note(tmp_path: Path) -> None:
    home = gui_profile(tmp_path)
    _calls, runner = recorder(returncode=1)
    result = install_dsh(
        profile="desktop",
        dsh_home=home,
        adapter_dir=adapter(tmp_path),
        cli="/usr/local/bin/dsh",
        runner=runner,
        register=True,
    )
    assert any("plugin manager" in note for note in result.notes)
    assert (home / "profiles" / "desktop" / "cordis.patch.yml").read_text().count(MANAGED_BEGIN) == 1


def test_a_desktop_profile_installs_without_a_cli(tmp_path: Path, monkeypatch) -> None:
    home = gui_profile(tmp_path)
    monkeypatch.setattr("pact_harness.install.dsh.resolve_dsh_cli", lambda env=None: None)
    result = install_dsh(
        profile="desktop",
        dsh_home=home,
        adapter_dir=adapter(tmp_path),
        register=True,
    )
    assert any("plugin manager" in note for note in result.notes)
    assert result.commands == ()
    assert (home / "profiles" / "desktop" / "cordis.patch.yml").read_text().count(MANAGED_BEGIN) == 1


def test_w_gui_2_desktop_install_notes_restart_and_never_a_playbook_warning(
    tmp_path: Path,
) -> None:
    # W-GUI-2 (G-19 + G-15): the app-managed profile says "restart the app", and
    # a declared-prose platform installs without a warning note.
    home = gui_profile(tmp_path)
    result = install_dsh(
        profile="desktop",
        dsh_home=home,
        adapter_dir=adapter(tmp_path),
        register=False,
    )
    assert any("restart" in note.lower() for note in result.notes)
    assert not any("playbook warning:" in note for note in result.notes)


def test_uninstall_of_a_desktop_profile_without_a_cli_points_at_the_app(
    tmp_path: Path, monkeypatch
) -> None:
    home = gui_profile(tmp_path)
    install_dsh(profile="desktop", dsh_home=home, adapter_dir=adapter(tmp_path), register=False)
    monkeypatch.setattr("pact_harness.install.dsh.resolve_dsh_cli", lambda env=None: None)
    result = uninstall_dsh(profile="desktop", dsh_home=home, unregister=True)
    assert any("plugin manager" in note for note in result.notes)
    assert any("restart" in note.lower() for note in result.notes)


def test_w_prose_2_the_install_path_emits_no_playbook_warning(tmp_path: Path) -> None:
    # W-PROSE-2 (G-15): the declared prose installs silently; the exclusion is
    # informational and travels on the note channel.
    result = install_dsh(
        profile="pact",
        dsh_home=tmp_path / "dsh",
        adapter_dir=adapter(tmp_path),
        register=False,
    )
    if any("playbook not built" in note for note in result.notes):
        pytest.skip("the playbook could not be compiled in this environment")
    assert not any("playbook warning:" in note for note in result.notes)
    assert any(
        "playbook note: excluded commands/telegram-setup.md" in note for note in result.notes
    )

