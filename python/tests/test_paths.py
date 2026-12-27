"""Path and interpreter resolution."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pact_harness import paths


def test_pact_home_wins(tmp_path: Path) -> None:
    state = paths.resolve_state_root(
        adapter="dsh", env={"PACT_HOME": str(tmp_path / "custom")}, home=tmp_path
    )
    assert state.path == tmp_path / "custom"
    assert state.source == "PACT_HOME"

    # COLD-R93-B2: trailing ASCII spaces are preserved verbatim; blank/ASCII spaces fall back;
    # leading whitespace and non-ASCII whitespace (including pure NBSP) fail closed with ValueError.
    trailing_state = tmp_path / "custom "
    resolved_trailing = paths.resolve_state_root(
        adapter="antigravity", env={"PACT_HOME": str(trailing_state)}, home=tmp_path
    )
    assert resolved_trailing.path == trailing_state
    assert resolved_trailing.source == "PACT_HOME"
    assert (
        paths.dev_link_file(env={"PACT_HOME": str(trailing_state)})
        == trailing_state / ".pact" / "pact-harness" / "dev-link.json"
    )
    for blank_val in ("", "   "):
        fallback = paths.resolve_state_root(
            adapter="antigravity", env={"PACT_HOME": blank_val}, home=tmp_path
        )
        assert fallback.path == tmp_path / ".pact"
        assert fallback.source == "adapter default"
    for bad_val in (
        f" {tmp_path / 'custom'}",
        f"{tmp_path / 'custom'}\u00a0",
        f"{tmp_path / 'custom'}\t",
        "\u00a0",
    ):
        with pytest.raises(ValueError):
            paths.resolve_state_root(adapter="antigravity", env={"PACT_HOME": bad_val}, home=tmp_path)
        with pytest.raises(ValueError):
            paths.dev_link_file(env={"PACT_HOME": bad_val})
        assert paths.read_dev_link(env={"PACT_HOME": bad_val}) is None

    # COLD-R98-S2 / R99-TST-M2 / R101-SEC-S2: reject C0/DEL/C1 and bidi control chars
    # (\x00, \x07, \x7f, \x9b, \x9d, \u061c, \u200e, \u200f, \u202e, \u2066) on PACT_HOME,
    # PACT_PLUGIN_ROOT, and expand_tilde_path_strict with anchored variable-name prefixes
    # while keeping U+FEFF (not Python str.isspace) accepted.
    for ctrl_ch, expected_msg in (
        ("\x00", "must not contain NUL byte"),
        ("\x07", "must not contain control characters"),
        ("\x7f", "must not contain control characters"),
        ("\x9b", "must not contain control characters"),
        ("\x9d", "must not contain control characters"),
        ("\u061c", "must not contain control characters"),
        ("\u200e", "must not contain control characters"),
        ("\u200f", "must not contain control characters"),
        ("\u202e", "must not contain control characters"),
        ("\u2066", "must not contain control characters"),
    ):
        bad_ctrl = f"{tmp_path / 'custom'}{ctrl_ch}"
        with pytest.raises(ValueError, match=f"PACT_HOME {expected_msg}"):
            paths.resolve_state_root(adapter="antigravity", env={"PACT_HOME": bad_ctrl}, home=tmp_path)
        with pytest.raises(ValueError, match=f"PACT_HOME {expected_msg}"):
            paths.dev_link_file(env={"PACT_HOME": bad_ctrl})
        assert paths.read_dev_link(env={"PACT_HOME": bad_ctrl}) is None
        with pytest.raises(ValueError, match=f"PACT_PLUGIN_ROOT {expected_msg}"):
            paths.plugin_source(env={"PACT_PLUGIN_ROOT": bad_ctrl})
        with pytest.raises(ValueError, match=f"path {expected_msg}"):
            paths.expand_tilde_path_strict(bad_ctrl, home=tmp_path)
        with pytest.raises(ValueError, match=f"path {expected_msg}"):
            paths.expand_tilde_path_strict(f"~/state{ctrl_ch}", home=tmp_path)

    # R101-SEC-S2: _has_unsafe_control_char matches the exact 79-codepoint C0/DEL/C1/bidi/LS/PS set.
    expected_unsafe_cps = (
        set(range(0x00, 0x20))
        | set(range(0x7F, 0xA0))
        | {0x061C, 0x200E, 0x200F, 0x2028, 0x2029}
        | set(range(0x202A, 0x202F))
        | set(range(0x2066, 0x206A))
    )
    assert len(expected_unsafe_cps) == 79
    for cp in expected_unsafe_cps:
        assert paths._has_unsafe_control_char(f"/tmp/p{chr(cp)}") is True, hex(cp)
    assert paths._has_unsafe_control_char("/tmp/clean path\ufeff") is False

    # COLD-R99-S2 / R99-COD-N2 / R101-SEC-S2: expand_tilde_path_strict rejects non-ASCII-space
    # whitespace (including C0/C1/line-separator whitespace \n, \t, \x1f, \x85, \u2028, \u2029
    # and Unicode whitespace \u00a0) on literal and ~/... paths even when HOME is clean.
    for ws_ch in ("\n", "\t", "\x1f", "\x85", "\u00a0", "\u2028", "\u2029"):
        with pytest.raises(ValueError, match="path must not contain non-ASCII-space whitespace"):
            paths.expand_tilde_path_strict(f"/tmp/p{ws_ch}")
        with pytest.raises(ValueError, match="path must not contain non-ASCII-space whitespace"):
            paths.expand_tilde_path_strict(f"{tmp_path / 'p'}{ws_ch}", home=tmp_path)
        with pytest.raises(ValueError, match="path must not contain non-ASCII-space whitespace"):
            paths.expand_tilde_path_strict(f"~/p{ws_ch}", env={"HOME": str(tmp_path)})
    bom_state = tmp_path / "custom\ufeff"
    assert (
        paths.resolve_state_root(
            adapter="dsh", env={"PACT_HOME": str(bom_state)}, home=tmp_path
        ).path
        == bom_state
    )

    # Cold r94 OQ #2: PACT_DEV_LINK shares _resolve_raw_env_override() semantics.
    trailing_dev_link = tmp_path / "dev-link.json "
    assert paths.dev_link_file(env={"PACT_DEV_LINK": str(trailing_dev_link)}) == trailing_dev_link
    assert (
        paths.dev_link_file(env={"PACT_DEV_LINK": "   ", "HOME": str(tmp_path)})
        == tmp_path / ".pact" / "pact-harness" / "dev-link.json"
    )
    for bad_dl in (f" {tmp_path / 'dl.json'}", f"{tmp_path / 'dl.json'}\u00a0", "\u00a0"):
        with pytest.raises(ValueError):
            paths.dev_link_file(env={"PACT_DEV_LINK": bad_dl})
        assert paths.read_dev_link(env={"PACT_DEV_LINK": bad_dl}) is None


def test_pact_home_expands_tilde(tmp_path: Path) -> None:
    state = paths.resolve_state_root(adapter="dsh", env={"PACT_HOME": "~/state"}, home=tmp_path)
    assert state.path == tmp_path / "state"


def test_claude_adapter_honours_config_dir(tmp_path: Path) -> None:
    state = paths.resolve_state_root(
        adapter="claude-code",
        env={"CLAUDE_CONFIG_DIR": str(tmp_path / "claude")},
        home=tmp_path,
    )
    assert state.path == tmp_path / "claude"
    assert state.source == "CLAUDE_CONFIG_DIR"

    # COLD-R93-B2: CLAUDE_CONFIG_DIR preserves trailing ASCII spaces and rejects leading/non-ASCII whitespace.
    trailing_claude = tmp_path / "claude "
    assert (
        paths.resolve_state_root(
            adapter="claude-code",
            env={"CLAUDE_CONFIG_DIR": str(trailing_claude)},
            home=tmp_path,
        ).path
        == trailing_claude
    )
    assert (
        paths.resolve_state_root(
            adapter="claude-code", env={"CLAUDE_CONFIG_DIR": "   "}, home=tmp_path
        ).path
        == tmp_path / ".claude"
    )
    for bad_cfg in (f" {tmp_path / 'claude'}", f"{tmp_path / 'claude'}\u00a0", "\u00a0"):
        with pytest.raises(ValueError):
            paths.resolve_state_root(
                adapter="claude-code", env={"CLAUDE_CONFIG_DIR": bad_cfg}, home=tmp_path
            )


def test_claude_adapter_default_is_dot_claude(tmp_path: Path) -> None:
    state = paths.resolve_state_root(adapter="claude-code", env={}, home=tmp_path)
    assert state.path == tmp_path / ".claude"


def test_other_adapters_default_to_dot_pact(tmp_path: Path) -> None:
    for adapter in ("dsh", "generic", None):
        state = paths.resolve_state_root(adapter=adapter, env={}, home=tmp_path)
        assert state.path == tmp_path / ".pact", adapter


def test_kimi_state_uses_a_custom_kimi_home_sibling(tmp_path: Path) -> None:
    kimi = tmp_path / "sandbox" / "kimi"
    state = paths.resolve_state_root(
        adapter="kimi-code",
        env={"KIMI_CODE_HOME": str(kimi), "CLAUDE_CONFIG_DIR": str(tmp_path / "stale")},
        home=tmp_path,
    )
    assert state.path == tmp_path / "sandbox" / ".pact"
    assert state.source == "KIMI_CODE_HOME sibling"
    assert state.path != kimi


def test_kimi_pact_home_wins_and_claude_config_is_ignored(tmp_path: Path) -> None:
    state = paths.resolve_state_root(
        adapter="kimi-code",
        env={
            "PACT_HOME": str(tmp_path / "explicit"),
            "KIMI_CODE_HOME": str(tmp_path / "kimi"),
            "CLAUDE_CONFIG_DIR": str(tmp_path / "stale"),
        },
        home=tmp_path,
    )
    assert state.path == tmp_path / "explicit"
    assert state.source == "PACT_HOME"


def test_kimi_code_home_expands_tilde_and_defaults_independently(tmp_path: Path) -> None:
    assert paths.resolve_kimi_code_home(env={"KIMI_CODE_HOME": "~/kimi"}, home=tmp_path) == tmp_path / "kimi"
    assert paths.resolve_kimi_code_home(env={}, home=tmp_path) == tmp_path / ".kimi-code"
    assert paths.resolve_state_root(adapter="kimi-code", env={}, home=tmp_path).path == tmp_path / ".pact"
    # Cold r94 OQ #2: KIMI_CODE_HOME preserves trailing ASCII space, treats ASCII-space-only
    # as unset, and rejects leading/non-ASCII whitespace (including pure NBSP).
    trailing_kimi = tmp_path / "kimi "
    assert paths.resolve_kimi_code_home(env={"KIMI_CODE_HOME": str(trailing_kimi)}, home=tmp_path) == trailing_kimi
    assert paths.resolve_kimi_code_home(env={"KIMI_CODE_HOME": "   "}, home=tmp_path) == tmp_path / ".kimi-code"
    for bad_kimi in (f" {tmp_path / 'kimi'}", f"{tmp_path / 'kimi'}\u00a0", "\u00a0"):
        with pytest.raises(ValueError):
            paths.resolve_kimi_code_home(env={"KIMI_CODE_HOME": bad_kimi}, home=tmp_path)
        with pytest.raises(ValueError):
            paths.resolve_state_root(adapter="kimi-code", env={"KIMI_CODE_HOME": bad_kimi}, home=tmp_path)


def test_memory_dir_is_pinned_to_home_not_state_root(tmp_path: Path) -> None:
    # Upstream pins the database deliberately; the harness must not move it.
    state = paths.resolve_state_root(
        adapter="dsh", env={"PACT_HOME": str(tmp_path / "state")}, home=tmp_path
    )
    assert state.path == tmp_path / "state"
    assert paths.resolve_memory_dir(home=tmp_path) == tmp_path / ".claude" / "pact-memory"


def test_backlog_dir_is_pinned_to_home(tmp_path: Path) -> None:
    assert paths.resolve_backlog_dir(home=tmp_path) == tmp_path / ".claude" / "pact-backlog"


def test_python_prefers_pact_python() -> None:
    seen: list[str] = []

    def probe(executable: str) -> tuple[int, int, int] | None:
        seen.append(executable)
        return (3, 12, 14)

    resolution = paths.resolve_python(env={"PACT_PYTHON": "custom-python"}, probe=probe)
    assert resolution.runtime is not None
    assert resolution.runtime.source == "PACT_PYTHON"
    assert resolution.runtime.executable == "custom-python"
    assert seen == ["custom-python"]


def test_python_skips_a_too_old_pact_python() -> None:
    def probe(executable: str) -> tuple[int, int, int] | None:
        return (3, 11, 9) if executable == "old-python" else (3, 12, 0)

    resolution = paths.resolve_python(env={"PACT_PYTHON": "old-python"}, probe=probe)
    assert resolution.runtime is not None
    assert resolution.runtime.source == "python3"
    assert [entry[0] for entry in resolution.considered] == ["PACT_PYTHON", "python3"]


def test_python_falls_back_to_dsh_bundled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bundled = tmp_path / "python3"
    bundled.write_text("")
    monkeypatch.setattr(paths, "DSH_BUNDLED_PYTHON", bundled)

    def probe(executable: str) -> tuple[int, int, int] | None:
        return None if executable == "python3" else (3, 12, 14)

    resolution = paths.resolve_python(env={}, probe=probe)
    assert resolution.runtime is not None
    assert resolution.runtime.source == "dsh-bundled"


def test_python_returns_nothing_when_none_qualify() -> None:
    seen: list[str] = []

    def probe(executable: str) -> tuple[int, int, int]:
        seen.append(executable)
        return (3, 9, 0)

    resolution = paths.resolve_python(env={}, probe=probe)
    assert resolution.runtime is None
    # The candidate list is PATH-dependent by design: the test asserts that the
    # first candidate was probed and rejected, not how many alternatives a given
    # machine happens to have.
    assert seen and seen[0] == "python3"
    assert resolution.considered


def test_python_probe_uses_a_scrubbed_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    monkeypatch.setenv("KIMI_CODE_SESSION_ID", "stale")
    monkeypatch.setenv("SECRET_TOKEN", "do-not-inherit")
    seen = {}

    def run(*args, **kwargs):
        seen.update(kwargs)
        return SimpleNamespace(returncode=0, stdout="3.12.7\n")

    monkeypatch.setattr(paths.subprocess, "run", run)
    assert paths._probe("python3") == (3, 12, 7)
    assert "KIMI_CODE_SESSION_ID" not in seen["env"]
    assert "SECRET_TOKEN" not in seen["env"]
    assert seen["env"]["PYTHONNOUSERSITE"] == "1"


def test_runtime_flags_certification() -> None:
    certified = paths.PythonRuntime(executable="p", version=(3, 12, 14), source="test")
    newer = paths.PythonRuntime(executable="p", version=(3, 14, 6), source="test")
    assert certified.certified and certified.meets_floor
    assert not newer.certified and newer.meets_floor


def test_find_harness_root_from_package() -> None:
    root = paths.find_harness_root()
    assert root is not None
    assert (root / "harness" / "pact-pin.json").is_file()


def test_plugin_root_override_wins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert paths.resolve_plugin_root(env={"PACT_PLUGIN_ROOT": str(tmp_path)}) == tmp_path

    # R53-S1: dev_link_file, read_dev_link, and resolve_plugin_root route through
    # resolve_safe_home / expand_tilde_path_strict (rejecting invalid HOME, honoring
    # explicit env["HOME"], containing ~//<abs> inside $HOME, and degrading read_dev_link).
    explicit_home = tmp_path / "explicit-home"
    explicit_home.mkdir()
    assert paths.dev_link_file(
        env={"HOME": str(explicit_home), "PACT_DEV_LINK": "~//tmp/dev-link.json"}
    ) == (explicit_home / "tmp" / "dev-link.json")
    assert paths.dev_link_file(
        env={"HOME": str(explicit_home), "PACT_HOME": "~//tmp/state"}
    ) == (explicit_home / "tmp" / "state" / ".pact" / "pact-harness" / "dev-link.json")
    assert paths.dev_link_file(env={"HOME": str(explicit_home)}) == (
        explicit_home / ".pact" / "pact-harness" / "dev-link.json"
    )
    assert paths.resolve_plugin_root(
        env={"HOME": str(explicit_home), "PACT_PLUGIN_ROOT": "~//tmp/plugin"}
    ) == (explicit_home / "tmp" / "plugin")

    for bad_home in ("", "   ", " /tmp/evil", "relative-home"):
        with pytest.raises(ValueError):
            paths.dev_link_file(env={"HOME": bad_home})
        with pytest.raises(ValueError):
            paths.dev_link_file(env={"HOME": bad_home, "PACT_DEV_LINK": "~/link.json"})
        with pytest.raises(ValueError):
            paths.dev_link_file(env={"HOME": bad_home, "PACT_HOME": "~/state"})
        with pytest.raises(ValueError):
            paths.resolve_plugin_root(env={"HOME": bad_home, "PACT_PLUGIN_ROOT": "~/plugin"})
        assert paths.read_dev_link(env={"HOME": bad_home}) is None
        assert paths.plugin_source(env={"HOME": bad_home}) == "vendored"

    # Empty ambient HOME fails closed even when env omits "HOME", while read_dev_link degrades cleanly.
    with monkeypatch.context() as mp:
        mp.setenv("HOME", "")
        with pytest.raises(ValueError):
            paths.dev_link_file(env={})
        with pytest.raises(ValueError):
            paths.resolve_plugin_root(env={"PACT_PLUGIN_ROOT": "~/plugin"})
        assert paths.read_dev_link(env={}) is None

    # Corrupt/NUL/C1/bidi pluginRoot recorded inside dev-link.json degrades cleanly to None.
    # Use REAL existing POSIX directories for C1/bidi so candidate.is_dir() would return True
    # if paths.py:311 (_has_unsafe_control_char) regressed (R102-TST-B1 / C18-11b).
    bad_link = tmp_path / "bad-dev-link.json"
    bad_c1 = tmp_path / "bad\x9broot"
    bad_c1.mkdir()
    bad_bidi = tmp_path / "bad\u202eroot"
    bad_bidi.mkdir()
    assert bad_c1.is_dir() and bad_bidi.is_dir()
    for bad_root_json in (
        '{"pluginRoot": "/tmp/bad\\u0000root"}\n',
        json.dumps({"pluginRoot": str(bad_c1)}) + "\n",
        json.dumps({"pluginRoot": str(bad_bidi)}) + "\n",
    ):
        bad_link.write_text(bad_root_json, encoding="utf-8")
        assert paths.read_dev_link(env={"PACT_DEV_LINK": str(bad_link)}) is None

    # R54-C-S3: resolve_state_root, resolve_kimi_code_home, resolve_memory_dir, and
    # resolve_backlog_dir enforce strict HOME validation lazily (explicit absolute
    # overrides succeed under HOME="" while default/tilde lookups fail closed).
    valid_abs = tmp_path / "valid-abs-state"
    assert paths.resolve_state_root(
        adapter="antigravity", env={"HOME": "", "PACT_HOME": str(valid_abs)}
    ).path == valid_abs
    assert paths.resolve_kimi_code_home(
        env={"HOME": "", "KIMI_CODE_HOME": str(valid_abs)}
    ) == valid_abs
    assert paths.resolve_state_root(
        adapter="claude-code", env={"HOME": "", "CLAUDE_CONFIG_DIR": str(valid_abs)}
    ).path == valid_abs
    assert paths.resolve_state_root(
        adapter="antigravity", env={"HOME": str(explicit_home)}
    ).path == explicit_home / ".pact"
    assert paths.resolve_state_root(
        adapter="claude-code", env={"HOME": str(explicit_home)}
    ).path == explicit_home / ".claude"
    assert paths.resolve_kimi_code_home(
        env={"HOME": str(explicit_home)}
    ) == explicit_home / ".kimi-code"
    assert paths.resolve_state_root(
        adapter="antigravity", env={"HOME": str(explicit_home), "PACT_HOME": "~//tmp/x"}
    ).path == explicit_home / "tmp" / "x"
    with pytest.raises((ValueError, RuntimeError)):
        paths.resolve_state_root(
            adapter="antigravity",
            env={"HOME": str(explicit_home), "PACT_HOME": "~nonexistent_user_xyz/pact"},
        )
    for bad_home in ("", "   ", " /tmp/evil", "relative-home"):
        with pytest.raises(ValueError):
            paths.resolve_state_root(adapter="antigravity", env={"HOME": bad_home})
        with pytest.raises(ValueError):
            paths.resolve_state_root(adapter="claude-code", env={"HOME": bad_home})
        with pytest.raises(ValueError):
            paths.resolve_kimi_code_home(env={"HOME": bad_home})
        with monkeypatch.context() as mp_bad:
            mp_bad.setenv("HOME", bad_home)
            with pytest.raises(ValueError):
                paths.resolve_memory_dir()
            with pytest.raises(ValueError):
                paths.resolve_backlog_dir()

    # R55-W-N1 + R94-WARM-S4: explicit relative/leading-space/NUL/NBSP home= and env/ambient/Path.home
    # non-ASCII whitespace are symmetrically rejected across all path resolvers and ~user expansion.
    for bad_explicit_home in (
        Path("relative-home"),
        Path(" /tmp/evil"),
        Path("/tmp/bad\x00home"),
        Path("\u00a0"),
        Path(f"{tmp_path}\u00a0"),
    ):
        with pytest.raises(ValueError):
            paths.resolve_kimi_code_home(env={}, home=bad_explicit_home)
        with pytest.raises(ValueError):
            paths.resolve_state_root(adapter="antigravity", env={}, home=bad_explicit_home)
        with pytest.raises(ValueError):
            paths.resolve_state_root(adapter="claude-code", env={}, home=bad_explicit_home)
        with pytest.raises(ValueError):
            paths.resolve_memory_dir(home=bad_explicit_home)
        with pytest.raises(ValueError):
            paths.resolve_backlog_dir(home=bad_explicit_home)

    for nbsp_home in ("\u00a0", f"{tmp_path}\u00a0", f"{tmp_path}\t"):
        with pytest.raises(ValueError, match="non-ASCII-space whitespace"):
            paths.resolve_safe_home(env={"HOME": nbsp_home})
        with pytest.raises(ValueError, match="non-ASCII-space whitespace"):
            paths.expand_tilde_path_strict("~/state", env={"HOME": nbsp_home})
        with monkeypatch.context() as mp_nbsp:
            mp_nbsp.setenv("HOME", nbsp_home)
            with pytest.raises(ValueError, match="non-ASCII-space whitespace"):
                paths.resolve_safe_home(env={})
        with monkeypatch.context() as mp_phome:
            mp_phome.delenv("HOME", raising=False)
            mp_phome.setattr(Path, "home", classmethod(lambda cls, _h=nbsp_home: cls(_h)))
            with pytest.raises(ValueError, match="non-ASCII-space whitespace"):
                paths.resolve_safe_home(env={})

    with monkeypatch.context() as mp_user:
        mp_user.setattr(paths.os.path, "expanduser", lambda _raw: f"{tmp_path}\u00a0/state")
        with pytest.raises(ValueError, match="non-ASCII-space whitespace"):
            paths.expand_tilde_path_strict("~alice/state", env={"HOME": str(explicit_home)})

    # COLD-R98-S2 / R101-SEC-S2: reject C0/DEL/C1 and bidi controls across all 4
    # resolve_safe_home branches, resolve_state_root, and expand_tilde_path_strict.
    for ctrl_ch, expected_msg in (
        ("\x00", "must not contain NUL byte"),
        ("\x07", "must not contain control characters"),
        ("\x7f", "must not contain control characters"),
        ("\x9b", "must not contain control characters"),
        ("\x9d", "must not contain control characters"),
        ("\u061c", "must not contain control characters"),
        ("\u200e", "must not contain control characters"),
        ("\u200f", "must not contain control characters"),
        ("\u202e", "must not contain control characters"),
        ("\u2066", "must not contain control characters"),
    ):
        ctrl_home = f"{tmp_path}{ctrl_ch}"
        with pytest.raises(ValueError, match=expected_msg):
            paths.resolve_safe_home(home=ctrl_home)
        with pytest.raises(ValueError, match=expected_msg):
            paths.resolve_safe_home(env={"HOME": ctrl_home})
        with pytest.raises(ValueError, match=expected_msg):
            paths.resolve_state_root(adapter="antigravity", env={"HOME": ctrl_home})
        with pytest.raises(ValueError, match=expected_msg):
            paths.expand_tilde_path_strict("~/state", env={"HOME": ctrl_home})
        with monkeypatch.context() as mp_env_ctrl:
            mp_env_ctrl.setattr(
                paths.os, "environ", {**paths.os.environ, "HOME": ctrl_home}
            )
            with pytest.raises(ValueError, match=expected_msg):
                paths.resolve_safe_home(env={})
        # R99-TST-N1: isolate ambient os.environ["HOME"] pre-check from Path.home() fallback
        # by returning a clean Path.home() while ambient HOME carries a control byte.
        with monkeypatch.context() as mp_env_ctrl_isolated:
            if ctrl_ch == "\x00":
                mp_env_ctrl_isolated.setattr(
                    paths.os, "environ", {**paths.os.environ, "HOME": ctrl_home}
                )
            else:
                mp_env_ctrl_isolated.setenv("HOME", ctrl_home)
            mp_env_ctrl_isolated.setattr(
                Path, "home", classmethod(lambda cls: Path("/tmp/clean-fallback-home"))
            )
            with pytest.raises(ValueError, match=f"HOME {expected_msg}"):
                paths.resolve_safe_home(env={})
        with monkeypatch.context() as mp_phome_ctrl:
            mp_phome_ctrl.delenv("HOME", raising=False)
            mp_phome_ctrl.setattr(
                Path, "home", classmethod(lambda cls, _h=ctrl_home: cls(_h))
            )
            with pytest.raises(ValueError, match=expected_msg):
                paths.resolve_safe_home(env={})
        with monkeypatch.context() as mp_user_ctrl:
            mp_user_ctrl.setattr(
                paths.os.path, "expanduser", lambda _raw, _c=ctrl_ch: f"{tmp_path}{_c}/state"
            )
            post_msg = "unexpandable home prefix" if ctrl_ch == "\x00" else expected_msg
            with pytest.raises(ValueError, match=post_msg):
                paths.expand_tilde_path_strict("~alice/state", env={"HOME": str(explicit_home)})
    bom_home = tmp_path / "home\ufeff"
    assert paths.resolve_safe_home(home=bom_home) == bom_home

    # COLD-R108-S4: pure-stdlib paths.py rejects lone UTF-16 surrogates (U+D800..U+DFFF)
    # across _has_unsafe_control_char, resolve_safe_home, expand_tilde_path_strict,
    # _resolve_raw_env_override (and all env resolvers), and read_dev_link, scrubbing
    # surrogates to U+FFFD in every ValueError diagnostic and keeping CLI paths JSON clean.
    import contextlib
    import io
    import os
    from pact_harness import cli

    assert paths._has_unsafe_control_char("/tmp/caf\u00e9-\U0001f680") is False
    for sur_ch in ("\ud800", "\udcff", "\udfff"):
        sur_path = f"{tmp_path}/bad_{sur_ch}_dir"
        assert paths._has_unsafe_control_char(sur_path) is True
        for fn_call in (
            lambda _p=sur_path: paths.resolve_safe_home(home=_p),
            lambda _p=sur_path: paths.resolve_safe_home(env={"HOME": _p}),
            lambda _p=sur_path: paths.expand_tilde_path_strict(_p),
            lambda _p=sur_path: paths.expand_tilde_path_strict("~/sub", env={"HOME": _p}),
            lambda _p=sur_path: paths.resolve_state_root(adapter="antigravity", env={"PACT_HOME": _p}),
            lambda _p=sur_path: paths.resolve_plugin_root(env={"PACT_PLUGIN_ROOT": _p}),
            lambda _p=sur_path: paths.dev_link_file(env={"PACT_DEV_LINK": _p}),
            lambda _p=sur_path: paths.resolve_kimi_code_home(env={"KIMI_CODE_HOME": _p}),
        ):
            with pytest.raises(ValueError, match="lone UTF-16 surrogate") as sur_exc:
                fn_call()
            assert "\ufffd" in str(sur_exc.value)
            assert not any(0xD800 <= ord(c) <= 0xDFFF for c in str(sur_exc.value))

        with monkeypatch.context() as mp_amb_sur:
            mp_amb_sur.setattr(paths.os, "environ", {**paths.os.environ, "HOME": sur_path})
            mp_amb_sur.setattr(
                Path, "home", classmethod(lambda cls: Path("/tmp/clean-fallback-home"))
            )
            with pytest.raises(ValueError, match="lone UTF-16 surrogate") as amb_sur_exc:
                paths.resolve_safe_home(env={})
            assert "\ufffd" in str(amb_sur_exc.value)
            assert not any(0xD800 <= ord(c) <= 0xDFFF for c in str(amb_sur_exc.value))

        with monkeypatch.context() as mp_phome_sur:
            mp_phome_sur.delenv("HOME", raising=False)
            mp_phome_sur.setattr(Path, "home", classmethod(lambda cls, _p=sur_path: cls(_p)))
            with pytest.raises(ValueError, match="lone UTF-16 surrogate") as phome_sur_exc:
                paths.resolve_safe_home(env={})
            assert "\ufffd" in str(phome_sur_exc.value)
            assert not any(0xD800 <= ord(c) <= 0xDFFF for c in str(phome_sur_exc.value))

        with monkeypatch.context() as mp_user_sur:
            mp_user_sur.setattr(
                paths.os.path, "expanduser", lambda _raw, _p=sur_path: f"{_p}/state"
            )
            with pytest.raises(ValueError, match="lone UTF-16 surrogate") as user_sur_exc:
                paths.expand_tilde_path_strict("~alice/state", env={"HOME": str(explicit_home)})
            assert "\ufffd" in str(user_sur_exc.value)
            assert not any(0xD800 <= ord(c) <= 0xDFFF for c in str(user_sur_exc.value))

    # Combined surrogate + NBSP / C0 / leading-space must also scrub surrogates in ValueError.
    for combo_bad in (f"{tmp_path}\udcff\u00a0", f"{tmp_path}\udcff\x07", f" {tmp_path}\udcff"):
        for combo_fn in (
            lambda _p=combo_bad: paths.resolve_safe_home(home=_p),
            lambda _p=combo_bad: paths.expand_tilde_path_strict(_p),
            lambda _p=combo_bad: paths._resolve_raw_env_override(_p, "PACT_HOME"),
        ):
            with pytest.raises(ValueError) as combo_exc:
                combo_fn()
            assert "\ufffd" in str(combo_exc.value)
            assert not any(0xD800 <= ord(c) <= 0xDFFF for c in str(combo_exc.value))

    # read_dev_link rejects surrogate pluginRoot cleanly.
    sur_dev_link = tmp_path / "sur-dev-link.json"
    sur_dev_link.write_text('{"pluginRoot": "/tmp/bad_\\udcff_root"}\n', encoding="utf-8")
    assert paths.read_dev_link(env={"PACT_DEV_LINK": str(sur_dev_link)}) is None

    # End-to-end CLI `pact paths --adapter antigravity --json` under PACT_HOME=$'/tmp/bad_\xff_dir'.
    fs_sur_pact_home = os.fsdecode(b"/tmp/bad_\xff_dir")
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    with monkeypatch.context() as mp_cli_sur:
        mp_cli_sur.setenv("HOME", str(explicit_home))
        mp_cli_sur.setattr(os, "environ", {**os.environ, "PACT_HOME": fs_sur_pact_home})
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            rc_cli_sur = cli.main(["paths", "--adapter", "antigravity", "--json"])
    assert rc_cli_sur == cli.EXIT_PROBLEM, (rc_cli_sur, out_buf.getvalue(), err_buf.getvalue())
    assert out_buf.getvalue() == ""
    assert err_buf.getvalue().startswith("pact: ")
    assert "surrogate" in err_buf.getvalue().lower()
    assert "\ufffd" in err_buf.getvalue()
    assert not any(0xD800 <= ord(c) <= 0xDFFF for c in err_buf.getvalue())

    # Cold r94 OQ #2: PACT_PLUGIN_ROOT preserves trailing ASCII space, treats ASCII-space-only
    # as unset, and rejects leading/non-ASCII whitespace in resolve_plugin_root & plugin_source.
    trailing_plugin = tmp_path / "plugin-root "
    assert paths.resolve_plugin_root(env={"PACT_PLUGIN_ROOT": str(trailing_plugin)}) == trailing_plugin
    assert paths.plugin_source(env={"PACT_PLUGIN_ROOT": str(trailing_plugin)}) == "env"
    assert paths.plugin_source(env={"PACT_PLUGIN_ROOT": "   ", "HOME": str(explicit_home)}) == "vendored"
    for bad_pr in (f" {tmp_path}", f"{tmp_path}\u00a0", "\u00a0"):
        with pytest.raises(ValueError):
            paths.resolve_plugin_root(env={"PACT_PLUGIN_ROOT": bad_pr})
        with pytest.raises(ValueError):
            paths.plugin_source(env={"PACT_PLUGIN_ROOT": bad_pr})

    # R57-C-N1: unified pure-stdlib is_cwd_or_home guards filesystem root, CWD,
    # valid HOME, and rejects relative HOME via resolve_safe_home().
    cwd_dir = tmp_path / "r57-cwd"
    rel_sub = cwd_dir / "rel-sub"
    valid_home_dir = tmp_path / "r57-home"
    other_dir = tmp_path / "r57-other"
    rel_sub.mkdir(parents=True)
    valid_home_dir.mkdir()
    other_dir.mkdir()
    assert paths.is_cwd_or_home(Path("/")) is True
    with monkeypatch.context() as mp_cwd:
        mp_cwd.chdir(cwd_dir)
        mp_cwd.setenv("HOME", str(valid_home_dir))
        assert paths.is_cwd_or_home(Path("/")) is True
        assert paths.is_cwd_or_home(cwd_dir) is True
        assert paths.is_cwd_or_home(valid_home_dir) is True
        assert paths.is_cwd_or_home(other_dir) is False
        # COLD-R110-N4: explicit env= and home= kwargs override ambient HOME cleanly.
        assert paths.is_cwd_or_home(other_dir, env={"HOME": str(other_dir)}) is True
        assert paths.is_cwd_or_home(valid_home_dir, env={"HOME": str(other_dir)}) is False
        assert paths.is_cwd_or_home(other_dir, home=other_dir) is True
        assert (
            paths.is_cwd_or_home(
                other_dir, env={"HOME": str(valid_home_dir)}, home=other_dir
            )
            is True
        )
        sym_home_alias = tmp_path / "r110-sym-home"
        sym_home_alias.symlink_to(other_dir, target_is_directory=True)
        assert paths.is_cwd_or_home(other_dir, home=sym_home_alias) is True
        # R111-SEC-N1: invalid/relative HOME, unreadable CWD, or symlink-looped HOME fail closed.
        assert paths.is_cwd_or_home(rel_sub, home=Path("rel-sub")) is True
        mp_cwd.setenv("HOME", "rel-sub")
        assert paths.is_cwd_or_home(rel_sub) is True
        assert paths.is_cwd_or_home(other_dir, env={"HOME": ""}) is True
        with monkeypatch.context() as mp_bad_cwd:
            mp_bad_cwd.setenv("HOME", str(valid_home_dir))
            mp_bad_cwd.setattr(
                Path,
                "cwd",
                classmethod(lambda cls: (_ for _ in ()).throw(FileNotFoundError("deleted cwd"))),
            )
            assert paths.is_cwd_or_home(other_dir) is True

    # R109-COD-N1 / R109-TEST-N1: Path.home() NUL path exercises _validate_home_text(nul_label="home directory").
    with monkeypatch.context() as mp_phome_nul:
        mp_phome_nul.delenv("HOME", raising=False)
        mp_phome_nul.setattr(Path, "home", classmethod(lambda cls: cls("/tmp/bad\x00home")))
        with pytest.raises(ValueError, match=r"^home directory must not contain NUL byte$"):
            paths.resolve_safe_home(env={})

    # R109-COD-B1 / R109-TEST-B1: Python 3.12 + 3.14 ELOOP parity across paths.is_cwd_or_home,
    # paths.is_temp_root, and state_contract (_inside / contract_problems) for both direct
    # symlink loops and missing/../loop spellings.
    from pact_harness import state_contract as sc_mod

    eloop_dir = tmp_path / "r109-eloop"
    eloop_dir.mkdir()
    eloop_a = eloop_dir / "loop_a"
    eloop_b = eloop_dir / "loop_b"
    eloop_a.symlink_to(eloop_b)
    eloop_b.symlink_to(eloop_a)
    eloop_okdir = eloop_dir / "okdir"
    eloop_okdir.mkdir()
    eloop_regfile = eloop_dir / "regfile"
    eloop_regfile.write_text("x", encoding="utf-8")
    sym_bypass = eloop_dir / "sym_bypass"
    sym_bypass.symlink_to("missing/../loop_a/../okdir")
    abs_loop_sym = eloop_dir / "abs_loop_sym"
    abs_loop_sym.symlink_to(str(eloop_a))
    dangling_rel = eloop_dir / "dangling_rel"
    dangling_rel.symlink_to("does_not_exist")
    dangling_abs = eloop_dir / "dangling_abs"
    dangling_abs.symlink_to(str(eloop_dir / "abs_does_not_exist"))
    sym_dot = eloop_dir / "sym_dot"
    sym_dot.symlink_to("./missing_dot")
    dir_link = eloop_dir / "dir_link"
    dir_link.symlink_to(eloop_okdir, target_is_directory=True)
    missing_dotdot_loop = eloop_dir / "missing" / ".." / "loop_a"
    missing_dotdot_loop_up = eloop_dir / "missing" / ".." / "loop_a" / ".."
    missing_dotdot_loop_ok = eloop_dir / "missing" / ".." / "loop_a" / ".." / "okdir"
    missing_regfile_up = eloop_dir / "missing" / ".." / "regfile" / ".." / "okdir"
    missing_regfile_child = eloop_dir / "missing" / ".." / "regfile" / "child"

    # C26-PTH-05: embedded NUL returns False cleanly instead of raising ValueError.
    assert paths.is_temp_root(Path("/tmp/bad\x00x")) is False

    # R110-COD-B1 / R110-SEC-M1 / R110-TEST-B1 / R111-SEC-L1 / R111-SEC-N1 / R111-ARCH-N2:
    # resolve_reject_eloop is unified across Python 3.12-3.14+ (no _NATIVE_ALLOW_MISSING split),
    # enforces _MAX_SYMLINK_HOPS=40, fails closed on missing/../locked_0000/.., and exports
    # is_symlink_strict propagating ELOOP/EACCES even when Path.is_symlink returns False.
    import errno as _errno_r111

    assert not hasattr(paths, "_NATIVE_ALLOW_MISSING")
    assert paths.is_temp_root(eloop_dir) is True
    assert paths.is_cwd_or_home(other_dir, env={"HOME": str(eloop_a)}) is True
    assert paths.is_cwd_or_home(other_dir, home=eloop_a) is True

    for bad_loop in (
        eloop_a,
        eloop_a / "child",
        missing_dotdot_loop,
        missing_dotdot_loop_up,
        missing_dotdot_loop_ok,
        sym_bypass,
        abs_loop_sym,
    ):
        with pytest.raises((OSError, RuntimeError)):
            paths.resolve_reject_eloop(bad_loop)
        assert paths.is_cwd_or_home(bad_loop) is True, bad_loop
        assert paths.is_temp_root(bad_loop) is False, bad_loop
        assert sc_mod._inside(bad_loop, eloop_dir) is False, bad_loop
        assert sc_mod._inside(eloop_dir / "sub", bad_loop) is False, bad_loop
    for bad_enotdir in (missing_regfile_up, missing_regfile_child):
        with pytest.raises(NotADirectoryError):
            paths.resolve_reject_eloop(bad_enotdir)
    resolved_eloop_dir = eloop_dir.resolve(strict=True)
    resolved_okdir = eloop_okdir.resolve(strict=True)
    assert paths.resolve_reject_eloop(eloop_okdir) == resolved_okdir
    assert (
        paths.resolve_reject_eloop(eloop_dir / "plain_missing")
        == resolved_eloop_dir / "plain_missing"
    )
    assert (
        paths.resolve_reject_eloop(eloop_dir / "plain_missing" / ".." / "okdir")
        == resolved_okdir
    )
    assert (
        paths.resolve_reject_eloop(dangling_rel)
        == resolved_eloop_dir / "does_not_exist"
    )
    assert (
        paths.resolve_reject_eloop(dangling_abs)
        == resolved_eloop_dir / "abs_does_not_exist"
    )
    assert (
        paths.resolve_reject_eloop(sym_dot)
        == resolved_eloop_dir / "missing_dot"
    )
    # Re-visiting a cached non-loop symlink succeeds instead of false-flagging ELOOP.
    assert (
        paths.resolve_reject_eloop(
            dir_link / "missing" / ".." / ".." / "dir_link" / "missing2"
        )
        == resolved_okdir / "missing2"
    )
    with monkeypatch.context() as mp_rel:
        mp_rel.chdir(eloop_dir)
        assert (
            paths.resolve_reject_eloop(Path("rel_missing_c109/sub"))
            == resolved_eloop_dir / "rel_missing_c109" / "sub"
        )

    # R111-SEC-L1: >40-hop non-cyclic symlink chain to missing leaf raises ELOOP (40 hops succeeds).
    hop_dir = eloop_dir / "r111-hops"
    hop_dir.mkdir()
    hop_target = hop_dir / "missing_leaf"
    for hop_i in range(41):
        hop_link = hop_dir / f"h{hop_i}"
        hop_link.symlink_to(hop_target)
        hop_target = hop_link
    assert (
        paths.resolve_reject_eloop(hop_dir / "h39")
        == resolved_eloop_dir / "r111-hops" / "missing_leaf"
    )
    with pytest.raises(OSError) as hop_exc:
        paths.resolve_reject_eloop(hop_dir / "h40")
    assert hop_exc.value.errno == _errno_r111.ELOOP

    # R111-SEC-L1 + R111-ARCH-N2: missing/../locked_0000/.. raises PermissionError, and
    # paths.is_symlink_strict propagates ELOOP/EACCES even when Path.is_symlink returns False.
    locked_0000 = eloop_dir / "locked_0000"
    locked_0000.mkdir(mode=0o700)
    (locked_0000 / "inner").mkdir(mode=0o700)
    os.chmod(locked_0000, 0o000)
    try:
        assert paths.is_symlink_strict(dir_link) is True
        assert paths.is_symlink_strict(eloop_dir / "plain_missing") is False
        assert paths.is_symlink_strict(eloop_regfile / "child") is False
        with monkeypatch.context() as mp_py314_sym:
            mp_py314_sym.setattr(Path, "is_symlink", lambda self: False)
            assert paths.is_symlink_strict(dir_link) is True
            assert paths.is_symlink_strict(eloop_dir / "plain_missing") is False
            assert paths.is_symlink_strict(eloop_regfile / "child") is False
            with pytest.raises(OSError) as eloop_sym_exc:
                paths.is_symlink_strict(eloop_a / "child")
            assert eloop_sym_exc.value.errno == _errno_r111.ELOOP
            if os.geteuid() != 0:
                with pytest.raises(PermissionError):
                    paths.is_symlink_strict(locked_0000 / "inner")
        if os.geteuid() != 0:
            with pytest.raises(PermissionError):
                paths.resolve_reject_eloop(
                    eloop_dir / "missing" / ".." / "locked_0000" / ".."
                )
    finally:
        os.chmod(locked_0000, 0o700)

    sc_home = tmp_path / "r109-sc-home"
    sc_state = tmp_path / "r109-sc-state"
    (sc_home / ".claude" / "pact-memory").mkdir(parents=True)
    sc_state.mkdir()
    sc_loop_a = sc_state / "loop_a"
    sc_loop_b = sc_state / "loop_b"
    sc_loop_a.symlink_to(sc_loop_b)
    sc_loop_b.symlink_to(sc_loop_a)
    sc_pinned = sc_home / ".claude" / "pact-memory" / "memory.db"
    sc_pinned.symlink_to(sc_loop_a)
    sc_problems = sc_mod.contract_problems(state_root=sc_state, env={}, home=sc_home)
    # COLD-R114-S2: ELOOP resolution failure on the pinned compat symlink emits
    # memory_compat_unreadable (matching docs/state-contract.md), never memory_compat_target_missing.
    assert any(
        p.startswith("memory_compat_unreadable:") and "cannot resolve pinned compat symlink" in p
        for p in sc_problems
    ), sc_problems
    assert not any(
        p.startswith("memory_compat_target_missing:") for p in sc_problems
    ), sc_problems
    # Non-loop dangling symlink targeting a missing file under PACT_HOME still emits memory_compat_target_missing.
    sc_dangling_home = tmp_path / "r114-dangling-home"
    (sc_dangling_home / ".claude" / "pact-memory").mkdir(parents=True)
    (sc_dangling_home / ".claude" / "pact-memory" / "memory.db").symlink_to(
        sc_state / "memory" / "memory.db"
    )
    sc_dangling_probs = sc_mod.contract_problems(
        state_root=sc_state, env={}, home=sc_dangling_home
    )
    assert any(
        p.startswith("memory_compat_target_missing:") for p in sc_dangling_probs
    ), sc_dangling_probs
    assert not any(
        p.startswith("memory_compat_unreadable:") for p in sc_dangling_probs
    ), sc_dangling_probs

    # COLD-R112-N2 & R112-COD-N1: paths._expanded delegates to expand_tilde_path_strict
    # (preserving trailing POSIX ASCII spaces and rejecting NUL/control chars) and
    # is_cwd_or_home docstring documents fail-closed behavior.
    assert paths._expanded("~/trail ", sc_home) == sc_home / "trail "
    with pytest.raises(ValueError):
        paths._expanded("/tmp/bad\x00path", sc_home)
    assert "failing closed" in (paths.is_cwd_or_home.__doc__ or "")

    # R113-ARCH-N1: public resolve_raw_env_override export (with legacy alias intact).
    assert paths._resolve_raw_env_override is paths.resolve_raw_env_override
    assert paths.resolve_raw_env_override("/tmp/dir ", "TEST_VAR") == "/tmp/dir "
    assert paths.resolve_raw_env_override("   ", "TEST_VAR") is None
    for bad_raw in (" /tmp/lead", "/tmp/bad\u00a0sp", "/tmp/bad\x00nul"):
        with pytest.raises(ValueError):
            paths.resolve_raw_env_override(bad_raw, "TEST_VAR")


def test_plugin_dir_accepts_either_shape(tmp_path: Path) -> None:
    repo_root = tmp_path / "repo"
    nested = repo_root / "pact-plugin"
    (nested / "hooks").mkdir(parents=True)
    (nested / "hooks" / "hooks.json").write_text("{}")
    assert paths.plugin_dir(repo_root) == nested
    assert paths.plugin_dir(nested) == nested


def test_plugin_root_falls_back_to_vendor() -> None:
    root = paths.find_harness_root()
    assert root is not None
    plugin = paths.resolve_plugin_root(env={}, harness_root=root)
    assert plugin is not None
    assert (plugin / "hooks" / "hooks.json").is_file()


def test_compat_root_sits_inside_the_state_root(tmp_path: Path) -> None:
    state = tmp_path / "state"
    assert paths.resolve_compat_root(state) == state / "claude-compat"


def test_is_temp_root_accepts_tmp_and_the_system_temp_dir() -> None:
    import tempfile

    # D2 (P3 design 4.3): the memory lane workdirs under /tmp while macOS
    # tempfile.gettempdir() names /var/folders; both must count as throwaway.
    assert paths.is_temp_root(Path("/tmp/pact-paths-probe"))
    assert paths.is_temp_root(Path(tempfile.gettempdir()) / "pact-paths-probe")
    # The realpath of /tmp is /private/tmp on macOS and /tmp on Linux; build it
    # instead of hard-coding the macOS alias (the CI runner is Linux).
    assert paths.is_temp_root(Path("/tmp").resolve() / "pact-paths-probe")
    assert not paths.is_temp_root(Path("/pact-harness-durable-state"))


def test_kimi_dual_projects_with_the_same_name_have_distinct_roots(tmp_path: Path) -> None:
    first_project = tmp_path / "one" / "same-name"
    second_project = tmp_path / "two" / "same-name"
    first_kimi = first_project / ".kimi-code"
    second_kimi = second_project / ".kimi-code"
    stale_claude = tmp_path / "stale-claude"
    first = paths.resolve_state_root(
        adapter="kimi-code",
        env={"KIMI_CODE_HOME": str(first_kimi), "CLAUDE_CONFIG_DIR": str(stale_claude)},
        home=tmp_path / "host-home",
    )
    second = paths.resolve_state_root(
        adapter="kimi-code",
        env={"KIMI_CODE_HOME": str(second_kimi), "CLAUDE_CONFIG_DIR": str(stale_claude)},
        home=tmp_path / "host-home",
    )
    assert first.path == first_project / ".pact"
    assert second.path == second_project / ".pact"
    assert first.path != second.path
    assert first_kimi != second_kimi
    assert first.path != first_kimi and second.path != second_kimi


def test_kimi_state_does_not_follow_a_symlinked_host_home(tmp_path: Path) -> None:
    sandbox = tmp_path / "sandbox"
    outside = tmp_path / "outside"
    host_home = tmp_path / "host-home"
    sandbox.mkdir()
    outside.mkdir()
    host_home.mkdir()
    kimi = sandbox / "kimi"
    kimi.symlink_to(outside, target_is_directory=True)
    state = paths.resolve_state_root(
        adapter="kimi-code",
        env={"KIMI_CODE_HOME": str(kimi)},
        home=host_home,
    )
    assert state.path == sandbox / ".pact"
    assert state.path.resolve() == sandbox.resolve() / ".pact"
    assert list(outside.iterdir()) == []
    assert list(host_home.iterdir()) == []
