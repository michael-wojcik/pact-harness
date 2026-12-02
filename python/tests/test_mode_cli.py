"""`pact mode`: read, edit and validate the per-gate enforcement table.

G-20's witness. The table lives in the profile's managed block; the matrix is the
declared baseline and the activation record is the bridge's runtime truth. These
tests exercise the CLI surface end to end against a throwaway DSH home.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pact_harness import cli, paths
from pact_harness.install.dsh import (
    MANAGED_BEGIN,
    MANAGED_END,
    install_dsh,
    managed_block,
    uninstall_dsh,
)
from pact_harness.install.modes import (
    ModeTableError,
    ProfileTarget,
    edit_profile_table,
    find_profile_targets,
    parse_profile_table,
    read_profile_table,
    render_gates_section,
    resolve_target,
)


def adapter_dir() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    return root / "adapters" / "dsh"


def install_profile(tmp_path: Path, *, profile: str = "pact") -> tuple[Path, Path]:
    home = tmp_path / "dsh"
    install_dsh(
        profile=profile,
        dsh_home=home,
        adapter_dir=adapter_dir(),
        register=False,
    )
    return home, home / "profiles" / profile / "cordis.patch.yml"


def run_cli(capsys, argv: list[str], monkeypatch: pytest.MonkeyPatch, state: Path | None = None):
    if state is not None:
        monkeypatch.setenv("PACT_HOME", str(state))
    code = cli.main(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_install_seeds_an_empty_gates_table() -> None:
    text = managed_block("shadow", ("merge_guard_pre",))
    assert "    gates: {}" in text
    parsed = parse_profile_table(text)
    assert parsed is not None
    assert parsed.gates == {}


def test_managed_block_renders_an_explicit_table() -> None:
    text = managed_block(
        "shadow",
        ("merge_guard_pre",),
        gates={"worktree_guard": "enforce", "bootstrap_gate": "off"},
    )
    parsed = parse_profile_table(text)
    assert parsed is not None
    assert dict(parsed.gates) == {"bootstrap_gate": "off", "worktree_guard": "enforce"}
    assert render_gates_section({}) == ["    gates: {}"]


def test_read_prints_the_effective_table(tmp_path: Path, capsys, monkeypatch) -> None:
    home, patch = install_profile(tmp_path)
    code, out, err = run_cli(
        capsys, ["mode", "--dsh-home", str(home), "--profile", "pact"], monkeypatch, tmp_path / "state"
    )
    assert code == 0, err
    assert "merge_guard_pre" in out
    assert "enforceGates" in out
    assert "gate matrix" not in out
    assert MANAGED_BEGIN in patch.read_text()
    # 14 matrix rows plus the two header lines.
    assert out.count("PreToolUse") >= 10


def test_read_json_is_the_documented_shape(tmp_path: Path, capsys, monkeypatch) -> None:
    home, _patch = install_profile(tmp_path)
    code, out, err = run_cli(
        capsys,
        ["mode", "--dsh-home", str(home), "--profile", "pact", "--json"],
        monkeypatch,
        tmp_path / "state",
    )
    assert code == 0, err
    payload = json.loads(out)
    assert payload["adapter"] == "dsh"
    assert payload["profile"] == "pact"
    assert payload["source"] == "default"
    assert {row["gate"] for row in payload["gates"]} >= {
        "merge_guard_pre",
        "git_commit_check",
        "worktree_guard",
        "run_code_capability",
    }
    rows = {row["gate"]: row for row in payload["gates"]}
    assert rows["merge_guard_pre"]["mode"] == "enforce"
    assert rows["merge_guard_pre"]["source"] == "enforceGates"
    assert rows["worktree_guard"]["source"] == "global"


def test_an_edit_updates_the_profile_and_reads_back(tmp_path: Path, capsys, monkeypatch) -> None:
    home, patch = install_profile(tmp_path)
    code, out, err = run_cli(
        capsys,
        ["mode", "--dsh-home", str(home), "--profile", "pact", "--gate", "worktree_guard=enforce"],
        monkeypatch,
        tmp_path / "state",
    )
    assert code == 0, err
    assert "+      worktree_guard: enforce" in out
    table = read_profile_table(resolve_target(home, "pact"))
    assert table is not None
    assert table.gates["worktree_guard"] == "enforce"

    code, out, err = run_cli(
        capsys,
        ["mode", "--dsh-home", str(home), "--profile", "pact", "--json"],
        monkeypatch,
        tmp_path / "state",
    )
    payload = json.loads(out)
    rows = {row["gate"]: row for row in payload["gates"]}
    assert rows["worktree_guard"]["mode"] == "enforce"
    assert rows["worktree_guard"]["source"] == "profile"


def test_an_edit_is_idempotent(tmp_path: Path, capsys, monkeypatch) -> None:
    home, patch = install_profile(tmp_path)
    argv = ["mode", "--dsh-home", str(home), "--profile", "pact", "--gate", "worktree_guard=shadow"]
    code, out, err = run_cli(capsys, argv, monkeypatch, tmp_path / "state")
    assert code == 0, err
    once = patch.read_text()
    code, out, err = run_cli(capsys, argv, monkeypatch, tmp_path / "state")
    assert code == 0, err
    assert "(no change)" in out
    assert patch.read_text() == once


def test_unknown_gate_and_bad_mode_are_usage_errors(tmp_path: Path, capsys, monkeypatch) -> None:
    home, _patch = install_profile(tmp_path)
    code, out, err = run_cli(
        capsys,
        ["mode", "--dsh-home", str(home), "--profile", "pact", "--gate", "not_a_gate=shadow"],
        monkeypatch,
        tmp_path / "state",
    )
    assert code == 2
    assert 'unknown gate "not_a_gate"' in err
    assert "known:" in err

    code, out, err = run_cli(
        capsys,
        ["mode", "--dsh-home", str(home), "--profile", "pact", "--gate", "worktree_guard=sometimes"],
        monkeypatch,
        tmp_path / "state",
    )
    assert code == 2
    assert "mode must be one of" in err


def test_gate_and_all_are_mutually_exclusive(tmp_path: Path, capsys, monkeypatch) -> None:
    home, _patch = install_profile(tmp_path)
    code, out, err = run_cli(
        capsys,
        [
            "mode",
            "--dsh-home",
            str(home),
            "--profile",
            "pact",
            "--gate",
            "worktree_guard=shadow",
            "--all",
            "shadow",
        ],
        monkeypatch,
        tmp_path / "state",
    )
    assert code == 2
    assert "--all cannot be combined with --gate" in err


def test_all_sets_every_matrix_gate(tmp_path: Path, capsys, monkeypatch) -> None:
    home, _patch = install_profile(tmp_path)
    code, out, err = run_cli(
        capsys,
        ["mode", "--dsh-home", str(home), "--profile", "pact", "--all", "shadow"],
        monkeypatch,
        tmp_path / "state",
    )
    assert code == 0, err
    table = read_profile_table(resolve_target(home, "pact"))
    assert table is not None
    assert len(table.gates) == 14
    assert set(table.gates.values()) == {"shadow"}


def test_a_missing_block_is_a_usage_error(tmp_path: Path, capsys, monkeypatch) -> None:
    home = tmp_path / "dsh"
    profile = home / "profiles" / "pact"
    profile.mkdir(parents=True)
    (profile / "cordis.patch.yml").write_text("[]" + chr(10), encoding="utf-8")
    code, out, err = run_cli(
        capsys,
        ["mode", "--dsh-home", str(home), "--profile", "pact", "--gate", "worktree_guard=shadow"],
        monkeypatch,
        tmp_path / "state",
    )
    assert code == 2
    assert "no pact-harness block in" in err
    assert "run pact install dsh --profile pact" in err


def test_multiple_profiles_need_an_explicit_profile(tmp_path: Path, capsys, monkeypatch) -> None:
    home, _patch = install_profile(tmp_path, profile="pact")
    install_dsh(
        profile="other",
        dsh_home=home,
        adapter_dir=adapter_dir(),
        register=False,
    )
    code, out, err = run_cli(
        capsys, ["mode", "--dsh-home", str(home)], monkeypatch, tmp_path / "state"
    )
    assert code == 2
    assert "multiple pact-harness profiles found" in err
    assert "--profile" in err

    code, out, err = run_cli(
        capsys, ["mode", "--dsh-home", str(home), "--profile", "other"], monkeypatch, tmp_path / "state"
    )
    assert code == 0, err
    assert "other" in out


def test_dry_run_writes_nothing(tmp_path: Path, capsys, monkeypatch) -> None:
    home, patch = install_profile(tmp_path)
    before = patch.read_text()
    code, out, err = run_cli(
        capsys,
        [
            "mode",
            "--dsh-home",
            str(home),
            "--profile",
            "pact",
            "--gate",
            "worktree_guard=off",
            "--dry-run",
        ],
        monkeypatch,
        tmp_path / "state",
    )
    assert code == 0, err
    assert "dry run" in out
    assert patch.read_text() == before


def test_activation_drift_and_enforced_without_parity_are_surfaced(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    home, _patch = install_profile(tmp_path)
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
            }
        ),
        encoding="utf-8",
    )
    code, out, err = run_cli(
        capsys,
        ["mode", "--dsh-home", str(home), "--profile", "pact", "--json"],
        monkeypatch,
        state,
    )
    # B1: runtime enforcement of an unproven gate is a warning, not a failure.
    assert code == 0, err
    payload = json.loads(out)
    assert payload["failures"] == []
    assert (
        "gate_enforced_without_parity_runtime: worktree_guard (source: activation)"
        in payload["warnings"]
    )


def test_find_and_resolve_helpers(tmp_path: Path) -> None:
    home, patch = install_profile(tmp_path)
    targets = find_profile_targets(home)
    assert [target.profile for target in targets] == ["pact"]
    assert resolve_target(home, None).patch_path == patch
    with pytest.raises(ModeTableError, match="no DSH profile"):
        resolve_target(tmp_path / "empty", None)


def test_a_blockless_profile_is_refused_at_resolution(tmp_path: Path) -> None:
    patch = tmp_path / "profiles" / "pact" / "cordis.patch.yml"
    patch.parent.mkdir(parents=True)
    patch.write_text("[]" + chr(10), encoding="utf-8")
    with pytest.raises(ModeTableError, match="no pact-harness block"):
        resolve_target(tmp_path, "pact")

    target = ProfileTarget(
        profile="pact", profile_dir=patch.parent, patch_path=patch
    )
    with pytest.raises(ModeTableError, match="no pact-harness block"):
        edit_profile_table(target, {"worktree_guard": "shadow"})


def test_uninstall_removes_the_block_and_the_seeded_table(tmp_path: Path) -> None:
    home, patch = install_profile(tmp_path)
    assert "gates: {}" in patch.read_text()
    uninstall_dsh(profile="pact", dsh_home=home, unregister=False)
    assert MANAGED_BEGIN not in patch.read_text()


def test_a_profile_traversal_argument_is_refused(tmp_path: Path, capsys, monkeypatch) -> None:
    home, _patch = install_profile(tmp_path)
    code, out, err = run_cli(
        capsys,
        ["mode", "--dsh-home", str(home), "--profile", "../evil", "--json"],
        monkeypatch,
        tmp_path / "state",
    )
    assert code == 2
    assert "single path component" in err


def test_a_wheel_without_a_matrix_degrades_visibly(tmp_path: Path, capsys, monkeypatch) -> None:
    # S7: an installed wheel has no docs/conformance matrix. The read still
    # works from the profile, the loss is visible, and ids are format-validated
    # but never membership-validated against a fabricated list.
    home, _patch = install_profile(tmp_path)
    monkeypatch.setattr("pact_harness.cli.find_harness_root", lambda: None)
    code, out, err = run_cli(
        capsys,
        ["mode", "--dsh-home", str(home), "--profile", "pact"],
        monkeypatch,
        tmp_path / "state",
    )
    assert code == 0, err
    assert "matrix     : unavailable" in out

    code, out, err = run_cli(
        capsys,
        ["mode", "--dsh-home", str(home), "--profile", "pact", "--gate", "Bad-ID=shadow"],
        monkeypatch,
        tmp_path / "state",
    )
    assert code == 2
    assert "invalid gate id" in err

    code, out, err = run_cli(
        capsys,
        [
            "mode",
            "--dsh-home",
            str(home),
            "--profile",
            "pact",
            "--gate",
            "unknown_but_valid=shadow",
        ],
        monkeypatch,
        tmp_path / "state",
    )
    assert code == 0, err
    assert "gate ids are not validated against the matrix" in err


def test_a_proven_gate_cannot_be_switched_off_without_force(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    home, patch = install_profile(tmp_path)
    before = patch.read_text()
    code, out, err = run_cli(
        capsys,
        ["mode", "--dsh-home", str(home), "--profile", "pact", "--gate", "merge_guard_pre=off"],
        monkeypatch,
        tmp_path / "state",
    )
    assert code == 2
    assert "refusing to disable proven gate" in err
    assert "--force" in err
    assert patch.read_text() == before

    code, out, err = run_cli(
        capsys,
        [
            "mode",
            "--dsh-home",
            str(home),
            "--profile",
            "pact",
            "--gate",
            "merge_guard_pre=off",
            "--force",
        ],
        monkeypatch,
        tmp_path / "state",
    )
    assert code == 0, err
    table = read_profile_table(resolve_target(home, "pact"))
    assert table is not None
    assert table.gates["merge_guard_pre"] == "off"


def test_all_off_is_guarded_too(tmp_path: Path, capsys, monkeypatch) -> None:
    home, _patch = install_profile(tmp_path)
    code, out, err = run_cli(
        capsys,
        ["mode", "--dsh-home", str(home), "--profile", "pact", "--all", "off"],
        monkeypatch,
        tmp_path / "state",
    )
    assert code == 2
    assert "refusing to disable proven gate" in err


def test_a_failed_write_is_a_pact_error_not_a_traceback(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    home, patch = install_profile(tmp_path)
    directory = patch.parent
    original_mode = directory.stat().st_mode
    directory.chmod(0o555)
    try:
        code, out, err = run_cli(
            capsys,
            ["mode", "--dsh-home", str(home), "--profile", "pact", "--gate", "worktree_guard=shadow"],
            monkeypatch,
            tmp_path / "state",
        )
    finally:
        directory.chmod(original_mode)
    assert code == 2
    assert "pact:" in err
    assert "cannot write" in err
    assert "Traceback" not in err


def test_a_crafted_yaml_value_is_quoted_and_round_trips() -> None:
    from pact_harness.install.modes import render_managed_block

    crafted = 'Candy: " path'
    text = render_managed_block("shadow", ("merge_guard_pre",), gates={}, playbook=crafted)
    assert f"    playbook: {json.dumps(crafted)}" in text
    assert text.count("    playbook:") == 1
    parsed = parse_profile_table(text)
    assert parsed is not None
    assert parsed.playbook == crafted


def test_a_read_only_profile_is_refused_before_any_write(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    # New-3: os.replace is a rename needing directory permission, so a 0444
    # target must be refused explicitly -- even with --force.
    home, patch = install_profile(tmp_path)
    before = patch.read_bytes()
    patch.chmod(0o444)
    try:
        code, out, err = run_cli(
            capsys,
            [
                "mode",
                "--dsh-home",
                str(home),
                "--profile",
                "pact",
                "--gate",
                "worktree_guard=shadow",
                "--force",
            ],
            monkeypatch,
            tmp_path / "state",
        )
    finally:
        patch.chmod(0o644)
    assert code != 0
    assert "pact:" in err
    assert "read-only" in err
    assert "0444" in err
    assert patch.read_bytes() == before


def test_an_edit_preserves_the_target_mode(tmp_path: Path, capsys, monkeypatch) -> None:
    # New-3: the tempfile is 0600, so the target's 0664 must be copied onto it
    # before the replace or the profile silently narrows.
    home, patch = install_profile(tmp_path)
    patch.chmod(0o664)
    before = patch.stat()
    code, out, err = run_cli(
        capsys,
        ["mode", "--dsh-home", str(home), "--profile", "pact", "--gate", "worktree_guard=shadow"],
        monkeypatch,
        tmp_path / "state",
    )
    assert code == 0, err
    after = patch.stat()
    assert (after.st_mode & 0o777) == 0o664
    assert after.st_ino != before.st_ino


def test_enforcing_an_unproven_gate_is_allowed(tmp_path: Path, capsys, monkeypatch) -> None:
    # B1c: pact mode may set enforce for any known matrix id; no --force needed.
    home, _patch = install_profile(tmp_path)
    code, out, err = run_cli(
        capsys,
        [
            "mode",
            "--dsh-home",
            str(home),
            "--profile",
            "pact",
            "--gate",
            "worktree_guard=enforce",
        ],
        monkeypatch,
        tmp_path / "state",
    )
    assert code == 0, err
    table = read_profile_table(resolve_target(home, "pact"))
    assert table is not None
    assert table.gates["worktree_guard"] == "enforce"


def test_a_reserved_block_key_cannot_be_a_gate_id(tmp_path: Path, capsys, monkeypatch) -> None:
    # S1: a gate id equal to a managed-block key would be re-read as that key
    # and corrupt the profile; refuse it and prove the block key did not move.
    home, patch = install_profile(tmp_path)
    before = patch.read_text()
    for reserved in ("mode", "gates", "playbook", "python", "config"):
        code, out, err = run_cli(
            capsys,
            [
                "mode",
                "--dsh-home",
                str(home),
                "--profile",
                "pact",
                "--gate",
                reserved + "=off",
            ],
            monkeypatch,
            tmp_path / "state",
        )
        assert code == 2, reserved
        assert "reserved managed-block key" in err, reserved
    assert patch.read_text() == before
    table = read_profile_table(resolve_target(home, "pact"))
    assert table is not None
    assert table.mode == "shadow"


def test_the_parser_does_not_treat_a_gate_entry_as_a_block_key() -> None:
    # S1 defence in depth: even a hand-written colliding entry stays inside the
    # gates mapping; the global mode is read from the indented block key only.
    crafted = chr(10).join(
        [
            MANAGED_BEGIN,
            "- id: pact-dsh",
            "  config:",
            "    mode: shadow",
            "    enforceGates:",
            "      - merge_guard_pre",
            "    gates:",
            "      mode: off",
            "    playbook: \"/tmp/p.json\"",
            MANAGED_END,
        ]
    )
    parsed = parse_profile_table(crafted + chr(10))
    assert parsed is not None
    assert parsed.mode == "shadow"
    assert dict(parsed.gates) == {"mode": "off"}


def test_an_edit_follows_a_symlinked_profile(tmp_path: Path, capsys, monkeypatch) -> None:
    # New-B: a dotfiles-managed profile is a symlink; the link must survive and
    # the real target must be updated with its mode preserved.
    home, patch = install_profile(tmp_path)
    real = tmp_path / "dotfiles" / "cordis.patch.yml"
    real.parent.mkdir()
    patch.rename(real)
    patch.symlink_to(real)
    real.chmod(0o664)
    before = real.stat()
    code, out, err = run_cli(
        capsys,
        ["mode", "--dsh-home", str(home), "--profile", "pact", "--gate", "worktree_guard=shadow"],
        monkeypatch,
        tmp_path / "state",
    )
    assert code == 0, err
    assert patch.is_symlink()
    assert patch.resolve() == real.resolve()
    assert "worktree_guard: shadow" in real.read_text()
    after = real.stat()
    assert (after.st_mode & 0o777) == 0o664
    assert after.st_ino != before.st_ino


def test_a_read_only_target_is_refused_through_a_symlink(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    from pact_harness.install.dsh import MANAGED_BEGIN  # noqa: F401 -- same block owner

    home, patch = install_profile(tmp_path)
    real = tmp_path / "dotfiles" / "cordis.patch.yml"
    real.parent.mkdir()
    patch.rename(real)
    patch.symlink_to(real)
    real.chmod(0o444)
    before = real.read_bytes()
    try:
        code, out, err = run_cli(
            capsys,
            ["mode", "--dsh-home", str(home), "--profile", "pact", "--gate", "worktree_guard=shadow"],
            monkeypatch,
            tmp_path / "state",
        )
    finally:
        real.chmod(0o644)
    assert code == 2
    assert "pact:" in err
    assert "read-only" in err
    assert real.read_bytes() == before


def test_a_symlink_cycle_is_refused_cleanly(tmp_path: Path, capsys, monkeypatch) -> None:
    home = tmp_path / "dsh"
    profile = home / "profiles" / "pact"
    profile.mkdir(parents=True)
    a = tmp_path / "a"
    b = tmp_path / "b"
    a.symlink_to(b)
    b.symlink_to(a)
    (profile / "cordis.patch.yml").symlink_to(a)
    code, out, err = run_cli(
        capsys,
        ["mode", "--dsh-home", str(home), "--profile", "pact", "--gate", "worktree_guard=shadow"],
        monkeypatch,
        tmp_path / "state",
    )
    assert code == 2
    assert "pact:" in err
    assert "symlink cycle" in err
    assert "Traceback" not in err


def test_a_dangling_symlink_is_refused_cleanly(tmp_path: Path, capsys, monkeypatch) -> None:
    home = tmp_path / "dsh"
    profile = home / "profiles" / "pact"
    profile.mkdir(parents=True)
    (profile / "cordis.patch.yml").symlink_to(tmp_path / "missing.yml")
    code, out, err = run_cli(
        capsys,
        ["mode", "--dsh-home", str(home), "--profile", "pact", "--gate", "worktree_guard=shadow"],
        monkeypatch,
        tmp_path / "state",
    )
    assert code == 2
    assert "pact:" in err
    assert "symlink target does not exist" in err
    assert "Traceback" not in err


def test_the_parser_records_shape_problems() -> None:
    # N3: valid YAML of the wrong shape becomes a recorded problem, not an
    # empty container the doctor cannot see.
    base = managed_block("shadow", ("merge_guard_pre",), gates={})
    broken_enforce = base.replace(
        "    enforceGates:" + chr(10) + "      - merge_guard_pre",
        "    enforceGates: merge_guard_pre",
    )
    parsed = parse_profile_table(broken_enforce)
    assert parsed is not None
    assert parsed.problems == ("enforceGates must be a list",)

    broken_sequence = base.replace("    gates: {}", "    gates:" + chr(10) + "      - nope")
    parsed = parse_profile_table(broken_sequence)
    assert parsed is not None
    assert "gates entries must be a mapping item" in parsed.problems

    inline = base.replace(
        "    enforceGates:" + chr(10) + "      - merge_guard_pre",
        "    enforceGates: [merge_guard_pre]",
    )
    parsed = parse_profile_table(inline)
    assert parsed is not None
    assert parsed.problems == ()
    assert parsed.enforce_gates == ("merge_guard_pre",)
