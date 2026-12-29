"""The playbook compiler: parsing, rewrites, counts, and determinism."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from pact_harness import paths
from pact_harness.playbook.compile import (
    EXCLUDED_COMMANDS,
    PlaybookError,
    compile_playbook,
    rewrite_text,
    split_frontmatter,
)


def plugin_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    candidate = paths.resolve_plugin_root(env={}, harness_root=root)
    if candidate is None or not candidate.is_dir():
        pytest.skip("vendored submodule not checked out")
    return candidate


@pytest.fixture(scope="module")
def playbook(pin):
    return compile_playbook(plugin_root(), pact_version=pin.pact_version, commit=pin.commit)


def test_frontmatter_scalars_and_quotes() -> None:
    front, body = split_frontmatter('---\nname: x\ncolor: "#FFD700"\n---\nthe body\n')
    assert front == {"name": "x", "color": "#FFD700"}
    assert body == "the body\n"


def test_frontmatter_block_scalar() -> None:
    front, _ = split_frontmatter("---\ndescription: |\n  one\n  two\n---\nbody")
    assert front["description"] == "one\ntwo"


def test_frontmatter_list_and_map() -> None:
    front, _ = split_frontmatter("---\nskills:\n  - a\n  - b\nmeta:\n  k: v\n---\nx")
    assert front["skills"] == ["a", "b"]
    assert front["meta"] == {"k": "v"}


def test_no_frontmatter_is_returned_whole() -> None:
    front, body = split_frontmatter("# just a heading\n")
    assert front == {}
    assert body == "# just a heading\n"


def test_rewrites_arguments_and_paths(tmp_path: Path) -> None:
    text = 'Run $ARGUMENTS. Read(file_path="../protocols/pact-variety.md").${CLAUDE_PLUGIN_ROOT}/x'
    rewritten, stats = rewrite_text(text, tmp_path)
    assert "{arguments}" in rewritten
    assert "$ARGUMENTS" not in rewritten
    assert f"{tmp_path}/protocols/pact-variety.md" in rewritten
    assert "../protocols" not in rewritten
    assert f"{tmp_path}/x" in rewritten
    assert stats["arguments"] == 1
    assert stats["relative_refs"] == 1
    assert stats["plugin_root_tokens"] == 1


def test_rewrite_counts_toolsearch(tmp_path: Path) -> None:
    _, stats = rewrite_text("run ToolSearch twice: ToolSearch", tmp_path)
    assert stats["toolsearch"] == 2


def test_the_compiled_counts(playbook) -> None:
    assert len(playbook.personas) == 13
    assert len(playbook.commands) == 13
    assert len(playbook.skills) == 21
    assert len(playbook.protocols) == 22
    assert len(playbook.references) == 3


def test_telegram_is_excluded(playbook) -> None:
    # G-15: the exclusion is displayed information, not a degradation, so it
    # travels on the notes channel and never inflates the warning count.
    sources = {command.source for command in playbook.commands}
    assert not any("telegram-setup" in source for source in sources)
    assert any("telegram" in note for note in playbook.notes)
    assert not any("telegram" in warning for warning in playbook.warnings)
    assert EXCLUDED_COMMANDS == {"telegram-setup.md"}


def test_command_names_are_platform_safe(playbook) -> None:
    import re

    names = [command.name for command in playbook.commands]
    assert "pact-orchestrate" in names
    assert "pact-compact" in names
    assert "pact-repact" in names
    assert "pact-impact" in names
    for name in names:
        assert re.match(r"^[a-z][a-z0-9_-]*$", name), name


def test_persona_references_are_absolute(playbook) -> None:
    orchestrator = next(p for p in playbook.personas if p.name == "pact-orchestrator")
    assert "../protocols" not in orchestrator.body
    assert f"{playbook.plugin_root}/protocols/" in orchestrator.body


def test_command_bodies_use_the_platform_placeholder(playbook) -> None:
    orchestrate = next(c for c in playbook.commands if c.name == "pact-orchestrate")
    assert "{arguments}" in orchestrate.body
    assert "$ARGUMENTS" not in orchestrate.body


def test_compilation_is_deterministic(pin) -> None:
    first = compile_playbook(plugin_root(), pact_version=pin.pact_version, commit=pin.commit)
    second = compile_playbook(plugin_root(), pact_version=pin.pact_version, commit=pin.commit)
    assert first.to_dict() == second.to_dict()


def test_platform_notes_explain_the_substitutions(playbook) -> None:
    assert "ToolSearch does not exist" in playbook.platform_notes
    assert "{arguments}" in playbook.platform_notes
    assert "{team_config_path}" in playbook.platform_notes


def test_antigravity_platform_notes_publish_v495_guidance(pin) -> None:
    antigravity = compile_playbook(
        plugin_root(),
        platform="antigravity",
        pact_version=pin.pact_version,
        commit=pin.commit,
    )
    agy_alias = compile_playbook(
        plugin_root(),
        platform="agy",
        pact_version=pin.pact_version,
        commit=pin.commit,
    )
    assert agy_alias.platform == "antigravity"
    assert agy_alias.warnings == ()
    assert agy_alias.platform_notes == antigravity.platform_notes
    assert agy_alias.platform_notes.strip()
    notes = antigravity.platform_notes
    assert antigravity.warnings == ()
    assert "`{config_dir}` on Antigravity (PACT v4.9.9)" in notes
    assert "`{config_dir}` is the bridge's active PACT state root" in notes
    assert "never derive it from `{config_dir}`" in notes
    assert (
        'Never run the upstream `echo "${CLAUDE_CONFIG_DIR:-$HOME/.claude}"` shell recipe to '
        "resolve `{config_dir}`"
    ) in notes
    assert "overrides upstream's shell recipe" in notes
    assert "`{config_dir}/plugins/…`" not in notes
    assert notes.index("`{config_dir}` on Antigravity (PACT v4.9.9)") < notes.index(
        "Team contract (PACT v4.9.5)"
    )
    assert "Team contract (PACT v4.9.5)" in notes
    assert "{team_config_path}" in notes
    assert "Boundary drain (PACT v4.9.5)" in notes
    assert '(`{"name": "<member>", "team": "<team>", "messages": []}`)' in notes
    assert '(`{"messages": []}`)' not in notes
    assert (
        "boundary-drain: unavailable — mirrored inbox is an existence witness only, "
        "not populated from native Antigravity messages"
    ) in notes
    assert "Peer-wait alarms & roster delivery (PACT v4.9.5)" in notes
    assert "missed_wake_scan" in notes
    # R7-N2: TaskStop maps solely to granted manage_task (never ungranted swarm)
    assert 'TaskStop -> manage_task with Action="kill",' in notes
    assert "swarm" not in notes
    # C5 / D-09 (PACT v4.9.12): invoke_subagent omits run_in_background
    expected_spawn_flag_note = (
        "Antigravity's `invoke_subagent` schema has no `run_in_background` parameter; per "
        "upstream PACT v4.9.12's spawn-flag schema rule, omit `run_in_background` on Antigravity."
    )
    assert expected_spawn_flag_note in notes

    # R69-Cold-N1: antigravity_platform_notes(include_mcp=True) matches _PLATFORM_NOTES["antigravity"]
    # byte-for-byte, while include_mcp=False omits all call_mcp_tool / pact_pact / MCP PACT Board guidance.
    from pact_harness.playbook.compile import _PLATFORM_NOTES, antigravity_platform_notes

    assert antigravity_platform_notes(include_mcp=True) == _PLATFORM_NOTES["antigravity"]
    assert antigravity_platform_notes(include_mcp=True) == notes
    assert "call_mcp_tool" in notes
    assert "pact_pact" in notes
    # COLD-R87-N2: compiled Antigravity platform notes mention references/full-skill.md fallback
    assert notes.count("references/full-skill.md") == 2

    no_mcp_notes = antigravity_platform_notes(include_mcp=False)
    assert "--no-mcp" in no_mcp_notes
    assert expected_spawn_flag_note in no_mcp_notes
    assert "all agents set `inheritMcp: false`" in no_mcp_notes
    assert "send_message` and session journals" in no_mcp_notes
    for forbidden in (
        "call_mcp_tool",
        "pact_pact",
        "MCP PACT Board",
        "pact_task_",
        "pact_team_",
        "pact_message_",
    ):
        assert forbidden not in no_mcp_notes, f"leaked {forbidden!r} into --no-mcp platform notes"

    # R70-Cold-N1: antigravity_platform_notes(include_mcp=..., include_skills=False) omits
    # skills/<skill-name>/SKILL.md and /pact-<name> instructions across both MCP modes while
    # keeping (include_mcp=True, include_skills=True) byte-identical to _PLATFORM_NOTES["antigravity"].
    assert antigravity_platform_notes(include_mcp=True, include_skills=True) == notes
    for inc_mcp in (True, False):
        no_skills_notes = antigravity_platform_notes(include_mcp=inc_mcp, include_skills=False)
        assert "--no-skills" in no_skills_notes
        assert expected_spawn_flag_note in no_skills_notes
        assert "read bundled `protocols/` directly" in no_skills_notes
        assert "protocol/agent" in no_skills_notes
        assert "protocol/skill/agent" not in no_skills_notes
        for forbidden_sk in (
            "skills/<skill-name>/SKILL.md",
            "references/full-skill.md",
            "/<skill-name> slash command",
            "`/pact-<name>`",
            "into the plugin's skills/ directory",
        ):
            assert forbidden_sk not in no_skills_notes, (inc_mcp, forbidden_sk)
        if inc_mcp:
            assert "call_mcp_tool" in no_skills_notes
            assert "pact_pact" in no_skills_notes
        else:
            assert "--no-mcp" in no_skills_notes
            assert "call_mcp_tool" not in no_skills_notes
            assert "pact_pact" not in no_skills_notes


    # R82-Cold-N1 & R82-Cold-N2: live agy 1.6.1 label and absent protocols/ / reference/ omission
    stale_agy_ver = "agy 1.6." + "0"
    assert "agy 1.6.1" in notes
    assert stale_agy_ver not in notes
    assert (
        antigravity_platform_notes(
            include_mcp=True,
            include_skills=True,
            has_bundled_protocols=True,
            has_bundled_references=True,
        )
        == _PLATFORM_NOTES["antigravity"]
    )
    minimal_no_skills = antigravity_platform_notes(
        include_mcp=False,
        include_skills=False,
        has_bundled_protocols=False,
        has_bundled_references=False,
    )
    assert (
        "agent links resolve to the bundled plugin directory (`agents/`; `skills/` omitted via `--no-skills`);"
        in minimal_no_skills
    )
    assert "`protocols/`" not in minimal_no_skills
    assert "`reference/`" not in minimal_no_skills
    assert "read bundled `protocols/` directly" not in minimal_no_skills
    assert "re-run without `--no-skills` to install bundled skills and commands." in minimal_no_skills
    minimal_with_skills = antigravity_platform_notes(
        include_mcp=True,
        include_skills=True,
        has_bundled_protocols=False,
        has_bundled_references=False,
    )
    assert (
        "skill/agent links resolve to the bundled plugin directories (`skills/`, `agents/`);"
        in minimal_with_skills
    )
    assert "`protocols/`" not in minimal_with_skills
    assert "`reference/`" not in minimal_with_skills

    # COLD-R92-S1: antigravity_platform_notes(state_root=...) propagates pinned stateRoot
    # with shell quoting and CommonMark-safe backtick fencing, preserving exact default on None/"".
    assert antigravity_platform_notes(state_root=None) == notes
    assert antigravity_platform_notes(state_root="") == notes

    plain_pinned = antigravity_platform_notes(state_root="/opt/pact-state")
    assert "pins `stateRoot` to `/opt/pact-state` in `pact-config.json`" in plain_pinned
    assert "`CLAUDE_CONFIG_DIR=/opt/pact-state`" in plain_pinned
    assert 'CLAUDE_CONFIG_DIR="${PACT_HOME:-$HOME/.pact}"' not in plain_pinned

    spaced_pinned = antigravity_platform_notes(state_root=Path("/tmp/my state/pact"))
    assert "pins `stateRoot` to `/tmp/my state/pact` in `pact-config.json`" in spaced_pinned
    assert "`CLAUDE_CONFIG_DIR='/tmp/my state/pact'`" in spaced_pinned
    assert 'CLAUDE_CONFIG_DIR="${PACT_HOME:-$HOME/.pact}"' not in spaced_pinned

    tick_pinned = antigravity_platform_notes(state_root="/tmp/dir`tick/state")
    assert "pins `stateRoot` to ``/tmp/dir`tick/state`` in `pact-config.json`" in tick_pinned
    assert "``CLAUDE_CONFIG_DIR='/tmp/dir`tick/state'``" in tick_pinned
    assert 'CLAUDE_CONFIG_DIR="${PACT_HOME:-$HOME/.pact}"' not in tick_pinned


def test_the_document_serialises(playbook, pin) -> None:
    payload = playbook.to_dict()
    assert payload["v"] == 1
    assert payload["platform"] == "dsh"
    assert payload["pact"] == {"version": pin.pact_version, "commit": pin.commit}
    assert payload["counts"]["skills"] == 21
    json.dumps(payload)


def test_r43_c_b2_compile_playbook_rejects_escaping_agent_and_command_symlinks(
    tmp_path: Path,
) -> None:
    """R43-C-B2 / MIN-R44-01: compile_playbook() enforces symlink containment on agents/, commands/, skills/, protocols/, and reference/."""
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    outside_agent = outside_dir / "secret-agent.md"
    outside_agent.write_text(
        "---\nname: secret-agent\ndescription: secret\n---\nHOST_SECRET\n", encoding="utf-8"
    )
    outside_cmd = outside_dir / "secret-cmd.md"
    outside_cmd.write_text(
        "---\ndescription: secret\n---\nHOST_CMD_SECRET\n", encoding="utf-8"
    )
    outside_skill_dir = outside_dir / "secret-skill"
    outside_skill_dir.mkdir()
    outside_skill_md = outside_skill_dir / "SKILL.md"
    outside_skill_md.write_text(
        "---\nname: secret-skill\ndescription: secret\n---\nHOST_SKILL_SECRET\n",
        encoding="utf-8",
    )
    (outside_dir / "secret-proto.md").write_text("# Secret protocol\n", encoding="utf-8")
    (outside_dir / "secret-ref.md").write_text("# Secret reference\n", encoding="utf-8")

    def _make_minimal_plugin(name: str) -> Path:
        root = tmp_path / name
        (root / "agents").mkdir(parents=True)
        (root / "commands").mkdir(parents=True)
        (root / "agents" / "pact-backend-coder.md").write_text(
            "---\nname: pact-backend-coder\ndescription: backend\n---\nSafe body.\n",
            encoding="utf-8",
        )
        (root / "commands" / "next.md").write_text(
            "---\ndescription: next\n---\nSafe command.\n",
            encoding="utf-8",
        )
        return root

    # Control: clean plugin compiles
    clean = _make_minimal_plugin("clean-plugin")
    compiled = compile_playbook(clean, platform="antigravity")
    assert len(compiled.personas) == 1
    assert len(compiled.commands) == 1

    # 1) Escaping agent file symlink
    esc_agent_file = _make_minimal_plugin("esc-agent-file")
    (esc_agent_file / "agents" / "pact-backend-coder.md").unlink()
    (esc_agent_file / "agents" / "pact-backend-coder.md").symlink_to(outside_agent)
    with pytest.raises(PlaybookError, match="resolves outside"):
        compile_playbook(esc_agent_file, platform="antigravity")

    # 2) Escaping agents/ directory symlink
    esc_agents_dir = _make_minimal_plugin("esc-agents-dir")
    (esc_agents_dir / "agents" / "pact-backend-coder.md").unlink()
    (esc_agents_dir / "agents").rmdir()
    (esc_agents_dir / "agents").symlink_to(outside_dir, target_is_directory=True)
    with pytest.raises(PlaybookError, match="resolves outside"):
        compile_playbook(esc_agents_dir, platform="antigravity")

    # 3) Escaping command file symlink
    esc_cmd_file = _make_minimal_plugin("esc-cmd-file")
    (esc_cmd_file / "commands" / "next.md").unlink()
    (esc_cmd_file / "commands" / "next.md").symlink_to(outside_cmd)
    with pytest.raises(PlaybookError, match="resolves outside"):
        compile_playbook(esc_cmd_file, platform="antigravity")

    # 4) Escaping commands/ directory symlink
    esc_cmds_dir = _make_minimal_plugin("esc-cmds-dir")
    (esc_cmds_dir / "commands" / "next.md").unlink()
    (esc_cmds_dir / "commands").rmdir()
    (esc_cmds_dir / "commands").symlink_to(outside_dir, target_is_directory=True)
    with pytest.raises(PlaybookError, match="resolves outside"):
        compile_playbook(esc_cmds_dir, platform="antigravity")

    # 5) MIN-R44-01: Escaping skills/ directory symlink
    esc_skills_dir = _make_minimal_plugin("esc-skills-dir")
    (esc_skills_dir / "skills").symlink_to(outside_dir, target_is_directory=True)
    with pytest.raises(PlaybookError, match="resolves outside"):
        compile_playbook(esc_skills_dir, platform="antigravity")

    # 6) MIN-R44-01: Escaping skills/<name> directory symlink (outside_skill_dir has SKILL.md so glob matches)
    esc_skill_subdir = _make_minimal_plugin("esc-skill-subdir")
    (esc_skill_subdir / "skills").mkdir()
    (esc_skill_subdir / "skills" / "evil-skill").symlink_to(
        outside_skill_dir, target_is_directory=True
    )
    with pytest.raises(PlaybookError, match="resolves outside"):
        compile_playbook(esc_skill_subdir, platform="antigravity")

    # 7) MIN-R44-01: Escaping skills/<name>/SKILL.md file symlink
    esc_skill_md = _make_minimal_plugin("esc-skill-md")
    (esc_skill_md / "skills" / "ok-skill").mkdir(parents=True)
    (esc_skill_md / "skills" / "ok-skill" / "SKILL.md").symlink_to(outside_skill_md)
    with pytest.raises(PlaybookError, match="resolves outside"):
        compile_playbook(esc_skill_md, platform="antigravity")

    # 8) MIN-R44-01: Escaping protocols/ directory symlink
    esc_protocols_dir = _make_minimal_plugin("esc-protocols-dir")
    (esc_protocols_dir / "protocols").symlink_to(outside_dir, target_is_directory=True)
    with pytest.raises(PlaybookError, match="resolves outside"):
        compile_playbook(esc_protocols_dir, platform="antigravity")

    # 9) MIN-R44-01: Escaping reference/ directory symlink
    esc_reference_dir = _make_minimal_plugin("esc-reference-dir")
    (esc_reference_dir / "reference").symlink_to(outside_dir, target_is_directory=True)
    with pytest.raises(PlaybookError, match="resolves outside"):
        compile_playbook(esc_reference_dir, platform="antigravity")

    # 10) R63-C-S2: File-level symlink containment on protocols/*.md and reference/*.md
    #     (escaping file symlinks, dangling symlinks, and directory *.md entries).
    esc_proto_file = _make_minimal_plugin("esc-proto-file")
    (esc_proto_file / "protocols").mkdir()
    (esc_proto_file / "protocols" / "escape-proto.md").symlink_to(outside_dir / "secret-proto.md")
    with pytest.raises(PlaybookError, match="resolves outside"):
        compile_playbook(esc_proto_file, platform="antigravity")

    esc_ref_file = _make_minimal_plugin("esc-ref-file")
    (esc_ref_file / "reference").mkdir()
    (esc_ref_file / "reference" / "escape-ref.md").symlink_to(outside_dir / "secret-ref.md")
    with pytest.raises(PlaybookError, match="resolves outside"):
        compile_playbook(esc_ref_file, platform="antigravity")

    dangling_proto = _make_minimal_plugin("dangling-proto-file")
    (dangling_proto / "protocols").mkdir()
    (dangling_proto / "protocols" / "dangling.md").symlink_to(
        dangling_proto / "protocols" / "missing-target.md"
    )
    with pytest.raises(PlaybookError, match="cannot resolve"):
        compile_playbook(dangling_proto, platform="antigravity")

    dangling_ref = _make_minimal_plugin("dangling-ref-file")
    (dangling_ref / "reference").mkdir()
    (dangling_ref / "reference" / "dangling.md").symlink_to(
        dangling_ref / "reference" / "missing-target.md"
    )
    with pytest.raises(PlaybookError, match="cannot resolve"):
        compile_playbook(dangling_ref, platform="antigravity")

    dir_proto = _make_minimal_plugin("dir-proto-md")
    (dir_proto / "protocols" / "subdir.md").mkdir(parents=True)
    with pytest.raises(PlaybookError, match="protocol source is not a file"):
        compile_playbook(dir_proto, platform="antigravity")

    dir_ref = _make_minimal_plugin("dir-ref-md")
    (dir_ref / "reference" / "subdir.md").mkdir(parents=True)
    with pytest.raises(PlaybookError, match="reference source is not a file"):
        compile_playbook(dir_ref, platform="antigravity")

    # 11) R64-C-S1: Self-referential symlink loops (Python 3.12 RuntimeError) raise
    #     PlaybookError cleanly instead of leaking an uncaught RuntimeError.
    loop_proto = _make_minimal_plugin("loop-proto-file")
    (loop_proto / "protocols").mkdir()
    (loop_proto / "protocols" / "loop.md").symlink_to("loop.md")
    with pytest.raises(PlaybookError, match="cannot resolve"):
        compile_playbook(loop_proto, platform="antigravity")

    loop_ref = _make_minimal_plugin("loop-ref-file")
    (loop_ref / "reference").mkdir()
    (loop_ref / "reference" / "loop.md").symlink_to("loop.md")
    with pytest.raises(PlaybookError, match="cannot resolve"):
        compile_playbook(loop_ref, platform="antigravity")

    loop_root = tmp_path / "loop-plugin-root"
    loop_root.symlink_to("loop-plugin-root")
    with pytest.raises(PlaybookError, match="cannot resolve"):
        compile_playbook(loop_root, platform="antigravity")

    # 12) COLD-R107-N1: compile_playbook() validates resolved plugin root against lone UTF-16
    #     surrogates, C0/DEL/bidi controls, non-ASCII-space whitespace, missing root, and ValueError
    #     on resolve(), while allowing ordinary ASCII spaces via clean ASCII symlink.
    with pytest.raises(PlaybookError, match="cannot resolve plugin root"):
        compile_playbook(tmp_path / "nonexistent-plugin-root", platform="antigravity")

    with pytest.raises(PlaybookError, match="cannot resolve plugin root") as nul_exc:
        compile_playbook(Path(f"{tmp_path}/bad\udc80\x00root"), platform="antigravity")
    nul_msg = str(nul_exc.value)
    assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in nul_msg), repr(nul_msg)
    assert "\x00" not in nul_msg, repr(nul_msg)
    assert "\ufffd" in nul_msg, repr(nul_msg)

    surr_created = False
    surr_parent_bytes = os.fsencode(tmp_path) + b"/bad_\x80_dir"
    surr_link = tmp_path / "clean-surr-link"
    try:
        os.makedirs(surr_parent_bytes + b"/pact-plugin/agents", exist_ok=True)
        os.makedirs(surr_parent_bytes + b"/pact-plugin/commands", exist_ok=True)
        with open(surr_parent_bytes + b"/pact-plugin/agents/pact-backend-coder.md", "wb") as fh:
            fh.write(b"---\nname: pact-backend-coder\ndescription: backend\n---\nSafe body.\n")
        with open(surr_parent_bytes + b"/pact-plugin/commands/next.md", "wb") as fh:
            fh.write(b"---\ndescription: next\n---\nSafe command.\n")
        os.symlink(surr_parent_bytes + b"/pact-plugin", os.fsencode(surr_link))
        surr_created = True
    except OSError:
        if sys.platform.startswith("linux"):
            raise
    if surr_created:
        with pytest.raises(PlaybookError, match="lone UTF-16 surrogate") as surr_exc:
            compile_playbook(surr_link, platform="antigravity")
        surr_msg = str(surr_exc.value)
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in surr_msg), repr(surr_msg)
        assert "\ufffd" in surr_msg, repr(surr_msg)

    for label, bad_dir_name, expected_pat, forbidden_ch in (
        ("nbsp", "bad\u00a0dir", "non-ASCII-space whitespace", None),
        ("bidi_rlo", "bad\u202edir", "control or bidi", "\u202e"),
        ("bidi_lri", "bad\u2066dir", "control or bidi", "\u2066"),
        ("bidi_lrm", "bad\u200edir", "control or bidi", "\u200e"),
        ("bidi_rlm", "bad\u200fdir", "control or bidi", "\u200f"),
        ("bidi_alm", "bad\u061cdir", "control or bidi", "\u061c"),
        ("newline", "bad\ndir", "control or bidi", "\n"),
        ("del", "bad\x7fdir", "control or bidi", "\x7f"),
        # R108-ARCH-S1 / R108-SEC-L1 / R108-COD-S1: C1 controls (\x80-\x9f) and \u2028/\u2029
        ("c1_csi", "bad\x9b31mdir", "control or bidi", "\x9b"),
        ("c1_start", "bad\x80dir", "control or bidi", "\x80"),
        ("c1_nel", "bad\x85dir", "control or bidi", "\x85"),
        ("c1_end", "bad\x9fdir", "control or bidi", "\x9f"),
        ("line_sep", "bad\u2028dir", "control or bidi", "\u2028"),
        ("para_sep", "bad\u2029dir", "control or bidi", "\u2029"),
    ):
        bad_target = _make_minimal_plugin(f"{bad_dir_name}/pact-plugin")
        bad_link = tmp_path / f"clean-link-{label}"
        bad_link.symlink_to(bad_target, target_is_directory=True)
        with pytest.raises(PlaybookError, match=expected_pat) as bad_exc:
            compile_playbook(bad_link, platform="antigravity")
        if forbidden_ch is not None:
            assert forbidden_ch not in str(bad_exc.value), (label, repr(str(bad_exc.value)))

    # Unresolvable root with C1 CSI and \u2028 must strip both via _sanitize_playbook_text
    with pytest.raises(PlaybookError, match="cannot resolve plugin root") as missing_c1_exc:
        compile_playbook(Path(f"{tmp_path}/missing\x9b31m\u2028\u2029root"), platform="antigravity")
    missing_c1_msg = str(missing_c1_exc.value)
    assert "\x9b" not in missing_c1_msg, repr(missing_c1_msg)
    assert "\u2028" not in missing_c1_msg, repr(missing_c1_msg)
    assert "\u2029" not in missing_c1_msg, repr(missing_c1_msg)

    # 13) COLD-R108-N1: child source filenames under agents/, commands/, skills/, protocols/,
    #     reference/ must reject lone UTF-16 surrogates, C1/C0/bidi/\u2028/\u2029 controls, and
    #     non-ASCII-space whitespace (both raw entry path and resolved internal symlink target),
    #     with sanitized PlaybookError output.
    child_surr_root = _make_minimal_plugin("child-surr-agent")
    child_surr_bytes = os.fsencode(child_surr_root) + b"/agents/bad_\x80.md"
    child_surr_created = False
    try:
        with open(child_surr_bytes, "wb") as fh:
            fh.write(b"---\nname: bad-agent\ndescription: bad\n---\nBody.\n")
        child_surr_created = True
    except OSError:
        if sys.platform.startswith("linux"):
            raise
    if child_surr_created:
        with pytest.raises(PlaybookError, match="lone UTF-16 surrogate") as child_surr_exc:
            compile_playbook(child_surr_root, platform="antigravity")
        child_surr_msg = str(child_surr_exc.value)
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in child_surr_msg), repr(child_surr_msg)
        assert "\ufffd" in child_surr_msg, repr(child_surr_msg)

        # Internal symlink with raw surrogate name pointing to a clean file -> rejected on raw path
        raw_sym_root = _make_minimal_plugin("child-surr-raw-sym")
        os.symlink(
            b"pact-backend-coder.md",
            os.fsencode(raw_sym_root) + b"/agents/bad_raw_\x80.md",
        )
        with pytest.raises(PlaybookError, match="lone UTF-16 surrogate") as raw_sym_exc:
            compile_playbook(raw_sym_root, platform="antigravity")
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(raw_sym_exc.value))
        assert "\ufffd" in str(raw_sym_exc.value)

        # Clean symlink pointing to an internal file with a surrogate target name -> rejected on resolved path
        res_sym_root = _make_minimal_plugin("child-surr-res-sym")
        os.makedirs(os.fsencode(res_sym_root) + b"/internal", exist_ok=True)
        res_target = os.fsencode(res_sym_root) + b"/internal/target_\x80.md"
        with open(res_target, "wb") as fh:
            fh.write(b"---\nname: target-agent\ndescription: t\n---\nBody.\n")
        os.symlink(res_target, os.fsencode(res_sym_root) + b"/agents/clean-link.md")
        with pytest.raises(PlaybookError, match="lone UTF-16 surrogate") as res_sym_exc:
            compile_playbook(res_sym_root, platform="antigravity")
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(res_sym_exc.value))
        assert "\ufffd" in str(res_sym_exc.value)

        # Broken surrogate child symlink -> sanitized cannot-resolve error with zero raw surrogates
        dangling_surr_root = _make_minimal_plugin("child-surr-dangling")
        os.symlink(b"missing_\x80.md", os.fsencode(dangling_surr_root) + b"/agents/dangling_\x80.md")
        with pytest.raises(PlaybookError, match="cannot resolve") as dang_surr_exc:
            compile_playbook(dangling_surr_root, platform="antigravity")
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(dang_surr_exc.value))
        assert "\ufffd" in str(dang_surr_exc.value)

        # Escaping surrogate child symlink -> sanitized resolves-outside error with zero raw surrogates
        esc_surr_root = _make_minimal_plugin("child-surr-escaping")
        os.symlink(
            os.fsencode(outside_agent),
            os.fsencode(esc_surr_root) + b"/agents/escaping_\x80.md",
        )
        with pytest.raises(PlaybookError, match="resolves outside") as esc_surr_exc:
            compile_playbook(esc_surr_root, platform="antigravity")
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(esc_surr_exc.value))
        assert "\ufffd" in str(esc_surr_exc.value)

    # Direct _resolve_contained ValueError (embedded NUL) and _read OSError sanitization
    from pact_harness.playbook.compile import _read, _resolve_contained

    with pytest.raises(PlaybookError, match="cannot resolve") as rc_nul_exc:
        _resolve_contained(Path(f"{clean}/agents/bad\udc80\x00\x9b.md"), clean.resolve())
    rc_nul_msg = str(rc_nul_exc.value)
    assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in rc_nul_msg)
    assert "\x00" not in rc_nul_msg and "\x9b" not in rc_nul_msg and "\ufffd" in rc_nul_msg

    with pytest.raises(PlaybookError, match="cannot read") as read_err_exc:
        _read(Path(f"{clean}/agents/missing_\udc80\x9b31m.md"))
    read_err_msg = str(read_err_exc.value)
    assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in read_err_msg)
    assert "\x9b" not in read_err_msg and "\ufffd" in read_err_msg

    for idx, (subdir, filename, content, expected_pat, forbidden_ch) in enumerate(
        (
            ("agents", "bad\x9b31m.md", "---\nname: a\ndescription: a\n---\nBody.\n", "control or bidi", "\x9b"),
            ("agents", "bad\u2028.md", "---\nname: a\ndescription: a\n---\nBody.\n", "control or bidi", "\u2028"),
            ("agents", "bad\u00a0.md", "---\nname: a\ndescription: a\n---\nBody.\n", "non-ASCII-space whitespace", None),
            ("commands", "bad\x9b31m.md", "---\ndescription: c\n---\nBody.\n", "control or bidi", "\x9b"),
            ("commands", "bad\u2029.md", "---\ndescription: c\n---\nBody.\n", "control or bidi", "\u2029"),
            ("commands", "bad\u00a0.md", "---\ndescription: c\n---\nBody.\n", "non-ASCII-space whitespace", None),
            ("skills/bad\x9b31m", "SKILL.md", "---\nname: s\ndescription: s\n---\nBody.\n", "control or bidi", "\x9b"),
            ("skills/bad\u2028", "SKILL.md", "---\nname: s\ndescription: s\n---\nBody.\n", "control or bidi", "\u2028"),
            ("skills/bad\u00a0", "SKILL.md", "---\nname: s\ndescription: s\n---\nBody.\n", "non-ASCII-space whitespace", None),
            ("protocols", "bad\x9b31m.md", "# Proto\n", "control or bidi", "\x9b"),
            ("protocols", "bad\u2028.md", "# Proto\n", "control or bidi", "\u2028"),
            ("protocols", "bad\u00a0.md", "# Proto\n", "non-ASCII-space whitespace", None),
            ("reference", "bad\x9b31m.md", "# Ref\n", "control or bidi", "\x9b"),
            ("reference", "bad\u2029.md", "# Ref\n", "control or bidi", "\u2029"),
            ("reference", "bad\u00a0.md", "# Ref\n", "non-ASCII-space whitespace", None),
        )
    ):
        child_root = _make_minimal_plugin(f"child-{subdir.replace('/', '-')}-{idx}")
        target_file = child_root / subdir / filename
        target_file.parent.mkdir(parents=True, exist_ok=True)
        target_file.write_text(content, encoding="utf-8")
        with pytest.raises(PlaybookError, match=expected_pat) as child_exc:
            compile_playbook(child_root, platform="antigravity")
        if forbidden_ch is not None:
            assert forbidden_ch not in str(child_exc.value), (subdir, filename, repr(str(child_exc.value)))

    # Positive contrast: clean ASCII symlink to valid plugin containing ordinary ASCII spaces succeeds
    spaced_target = _make_minimal_plugin("clean ascii space/pact-plugin")
    (spaced_target / "protocols").mkdir()
    (spaced_target / "protocols" / "my proto.md").write_text("# My Proto\n", encoding="utf-8")
    clean_link = tmp_path / "clean-ascii-link"
    clean_link.symlink_to(spaced_target, target_is_directory=True)
    compiled_via_link = compile_playbook(clean_link, platform="antigravity")
    assert len(compiled_via_link.personas) == 1
    assert len(compiled_via_link.commands) == 1
    assert compiled_via_link.protocols == ("my proto",)
    assert compiled_via_link.plugin_root == str(spaced_target.resolve())
