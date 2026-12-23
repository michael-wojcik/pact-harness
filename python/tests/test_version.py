"""Version identity: one number, stated in every place that must agree."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

import pytest

from pact_harness import CONTRACT_VERSION, __version__


STABLE_SEMVER = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")


def harness_root() -> Path:
    from pact_harness import paths

    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    return root


def test_the_package_version_is_the_single_source() -> None:
    root = harness_root()
    project = tomllib.loads((root / "python" / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["project"]["version"] == __version__
    assert STABLE_SEMVER.fullmatch(__version__), (
        "the candidate must be one canonical stable X.Y.Z version; "
        f"__version__ is {__version__!r}"
    )


def test_the_bridge_package_tracks_the_harness_version() -> None:
    root = harness_root()
    project = tomllib.loads((root / "python" / "pyproject.toml").read_text(encoding="utf-8"))
    adapter = json.loads((root / "adapters" / "dsh" / "package.json").read_text(encoding="utf-8"))
    # The candidate is data, not a test literal: a future release bump advances
    # pyproject.toml, the Python package and the bridge manifest together.
    # Whatever the next stable version is, all three must agree and none may
    # carry a prerelease suffix, build metadata or a leading v.
    candidate = project["project"]["version"]
    assert STABLE_SEMVER.fullmatch(candidate), (
        f"pyproject candidate is not canonical stable X.Y.Z: {candidate!r}"
    )
    assert __version__ == candidate, (
        f"Python package {__version__!r} disagrees with pyproject {candidate!r}"
    )
    assert adapter["version"] == candidate, (
        f"@pact-harness/dsh {adapter['version']!r} disagrees with pyproject {candidate!r}"
    )


VERSIONED_NOTES = re.compile(r"^## v(\d+\.\d+\.\d+)(?=:|\s|$)[^\n]*\n", re.MULTILINE)


def candidate_release_note_problems(changelog: str, candidate: str) -> list[str]:
    """Check the candidate's notes without pinning a particular release number."""
    headings = list(VERSIONED_NOTES.finditer(changelog))
    own = [heading for heading in headings if heading.group(1) == candidate]
    problems: list[str] = []
    if not headings or headings[0].group(1) != candidate:
        newest = headings[0].group(1) if headings else None
        problems.append(f"the newest versioned notes are {newest!r}, not candidate {candidate!r}")
    if len(own) != 1:
        problems.append(f"expected exactly one ## v{candidate} section, found {len(own)}")
        return problems
    body_start = own[0].end()
    next_heading = re.search(r"^#{1,2}\s+\S", changelog[body_start:], re.MULTILINE)
    body_end = body_start + next_heading.start() if next_heading is not None else len(changelog)
    if not changelog[body_start:body_end].strip():
        problems.append(f"## v{candidate} has no release notes")
    return problems


def test_the_changelog_carries_nonempty_notes_for_the_candidate_version() -> None:
    root = harness_root()
    project = tomllib.loads((root / "python" / "pyproject.toml").read_text(encoding="utf-8"))
    candidate = project["project"]["version"]
    changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    assert candidate_release_note_problems(changelog, candidate) == []
    # The next auto-bump patch is data too: a future heading and body pass the
    # same rule with no test edit, while blank/duplicate/older-only notes do not.
    future = "99.98.97"
    assert candidate_release_note_problems(
        f"# Changelog\n\n## v{future}: next patch\n\n### Fixes\n\n- A real note.\n\n"
        + changelog,
        future,
    ) == []
    assert candidate_release_note_problems(f"# Changelog\n\n## v{future}\n\n", future)
    assert candidate_release_note_problems(f"# Changelog\n\n## v{future}\n\n- Note.\n\n## v{future}\n\n- Again.\n", future)
    assert candidate_release_note_problems(changelog, future)


def test_the_contract_version_matches_the_published_schemas() -> None:
    root = harness_root()
    schemas = root / "python" / "src" / "pact_harness" / "contract" / "schema"
    for name in ("event.v1.json", "directive.v1.json"):
        document = json.loads((schemas / name).read_text(encoding="utf-8"))
        assert document["properties"]["v"]["const"] == CONTRACT_VERSION, name
