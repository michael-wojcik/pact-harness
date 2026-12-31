"""G-15: declared prose with pinned counts -- and witnesses that bite.

W-PROSE-1: `compile_playbook("dsh")` returns zero warnings, and each declared
count equals an INDEPENDENT measurement of the emitted bodies. The measurement
here walks the vendored tree itself (frontmatter split + the compiler's own
exclusion set) instead of trusting the compiler's finding, so the pin cannot be
satisfied by the registry agreeing with itself.

W-PROSE-2 (the install path prints no playbook warning) lives in
test_install_dsh.py, next to the install notes it asserts on.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from pact_harness import paths
from pact_harness.playbook.compile import (
    EXCLUDED_COMMANDS,
    compile_playbook,
    split_frontmatter,
)
from pact_harness.playbook.prose_declarations import (
    DECLARATIONS,
    DISPOSITIONS,
    NATIVE_PLATFORMS,
    PROSE_PATTERNS,
    ProseDeclaration,
    check_prose,
    declaration_for,
    declarations_for,
    measure_prose,
    validate_declarations,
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


def _body(path: Path) -> str:
    return split_frontmatter(path.read_text(encoding="utf-8"))[1]


def emitted_bodies(root: Path) -> list[str]:
    """The bodies the kit emits, reproduced without the compiler's counters."""
    bodies = [_body(path) for path in sorted((root / "agents").glob("*.md"))]
    bodies += [
        _body(path)
        for path in sorted((root / "commands").glob("*.md"))
        if path.name not in EXCLUDED_COMMANDS
    ]
    return bodies


def test_w_prose_1_the_compiled_dsh_playbook_has_no_warnings(playbook) -> None:
    assert playbook.warnings == ()


def test_w_prose_1_declared_counts_match_an_independent_measurement() -> None:
    bodies = emitted_bodies(plugin_root())
    for platform in ("dsh", "antigravity"):
        decls = declarations_for(platform)
        assert decls, f"expected prose declarations for {platform}"
        for declaration in decls:
            assert measure_prose(bodies, declaration.pattern) == declaration.expected_count, (
                f"{platform} {declaration.pattern} pin drifted; re-declare it with the prose change"
            )
    assert declarations_for("agy") == declarations_for("antigravity")
    assert declaration_for("agy", "ToolSearch") == declaration_for("antigravity", "ToolSearch")
    assert check_prose("agy", bodies) == ()


def test_w_prose_1_every_measured_token_has_a_dsh_declaration() -> None:
    for platform in ("dsh", "antigravity"):
        declared = {declaration.pattern for declaration in declarations_for(platform)}
        assert declared == set(PROSE_PATTERNS), platform


def test_the_pin_covers_personas_not_only_commands() -> None:
    # The design's 129 was the old counter's scope: commands only, and the
    # excluded command skipped. The pin covers every emitted body, which is the
    # scope that can drift; the rationale records the legacy figure.
    root = plugin_root()
    personas = [_body(path) for path in sorted((root / "agents").glob("*.md"))]
    assert measure_prose(personas, "python3") == 2
    declaration = declaration_for("dsh", "python3")
    assert declaration is not None
    assert declaration.expected_count == 135
    assert "129" in declaration.rationale


def test_every_declaration_is_classified_and_justified() -> None:
    validate_declarations()
    for declaration in DECLARATIONS:
        assert declaration.disposition in DISPOSITIONS
        assert declaration.rationale.strip()
        assert declaration.expected_count >= 0
        assert declaration.pattern in PROSE_PATTERNS
        assert declaration.platform not in NATIVE_PLATFORMS


def test_a_native_platform_has_nothing_to_declare() -> None:
    assert declarations_for("claude-code") == ()
    assert check_prose("claude-code", ["ToolSearch", "python3"]) == ()


def test_a_drifted_count_is_a_finding() -> None:
    # One occurrence more than the ToolSearch pin, and no python3 at all: both
    # are drift, and the message names the declared and measured values.
    findings = check_prose("dsh", ["ToolSearch " * 17])
    by_pattern = {finding.pattern: finding for finding in findings}
    assert by_pattern["ToolSearch"].kind == "drift"
    assert "declared 16" in by_pattern["ToolSearch"].message
    assert "measured 17" in by_pattern["ToolSearch"].message
    assert by_pattern["python3"].kind == "drift"


def test_an_undeclared_token_still_warns() -> None:
    # Dropping a declaration must not make its prose disappear: the tokens are
    # measured independently of the declarations.
    findings = check_prose("dsh", ["python3 session_journal.py"], declarations=())
    assert [finding.kind for finding in findings] == ["undeclared"]
    assert "no dsh declaration" in findings[0].message


def test_a_drifted_declaration_fails_the_compiled_build(monkeypatch, pin) -> None:
    # W-PROSE-1's second half: a stale pin is not a comment, it breaks the
    # build's zero-warning contract until the declaration is updated.
    from pact_harness.playbook import prose_declarations

    drifted = tuple(
        ProseDeclaration(
            platform=declaration.platform,
            pattern=declaration.pattern,
            expected_count=declaration.expected_count + 1,
            disposition=declaration.disposition,
            rationale=declaration.rationale,
        )
        for declaration in prose_declarations.DECLARATIONS
    )
    monkeypatch.setattr(prose_declarations, "DECLARATIONS", drifted)
    playbook = compile_playbook(plugin_root(), pact_version=pin.pact_version, commit=pin.commit)
    assert any("ToolSearch" in warning and "drifted" in warning for warning in playbook.warnings)


def test_validate_refuses_a_duplicate_declaration() -> None:
    with pytest.raises(ValueError, match="duplicate prose declaration"):
        validate_declarations(DECLARATIONS + (DECLARATIONS[0],))

    aliased = ProseDeclaration(
        platform="agy",
        pattern="ToolSearch",
        expected_count=15,
        disposition="declare",
        rationale="non-canonical alias must be rejected",
    )
    with pytest.raises(ValueError, match="must use canonical id 'antigravity'"):
        validate_declarations((aliased,))
    assert declaration_for("antigravity", "ToolSearch", (aliased,)) == aliased
    assert declarations_for("antigravity", (aliased,)) == (aliased,)

    with pytest.raises(ValueError, match="declaration needs a platform"):
        ProseDeclaration(
            platform="   ",
            pattern="ToolSearch",
            expected_count=15,
            disposition="declare",
            rationale="blank platform must be rejected",
        )


def test_validate_refuses_a_declaration_on_a_native_platform() -> None:
    pointless = ProseDeclaration(
        platform="claude-code",
        pattern="ToolSearch",
        expected_count=1,
        disposition="declare",
        rationale="the native platform does not need this",
    )
    with pytest.raises(ValueError, match="native platform"):
        validate_declarations((pointless,))


def test_a_declaration_must_name_a_measured_token() -> None:
    with pytest.raises(ValueError, match="not a measured prose token"):
        ProseDeclaration(
            platform="dsh",
            pattern="Bash(",
            expected_count=1,
            disposition="declare",
            rationale="not a token the compiler measures",
        )


def test_a_declaration_must_carry_a_rationale() -> None:
    with pytest.raises(ValueError, match="rationale"):
        ProseDeclaration(
            platform="dsh",
            pattern="ToolSearch",
            expected_count=15,
            disposition="declare",
            rationale="   ",
        )
