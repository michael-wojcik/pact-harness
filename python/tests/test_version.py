"""Version identity: one number, stated in every place that must agree."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
import tomllib
from pathlib import Path

import pytest

from pact_harness import CONTRACT_VERSION, __version__


def _load_release_lane():
    """Reuse the release lane's canonical strict stable-semver parser."""
    path = Path(__file__).resolve().parents[2] / "tools" / "release_lane.py"
    spec = importlib.util.spec_from_file_location("release_lane_version_contract", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Dataclass annotations under `from __future__ import annotations` resolve
    # through sys.modules; register the loaded helper before executing it.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


RELEASE_LANE = _load_release_lane()


def is_canonical_stable_semver(value: object) -> bool:
    try:
        RELEASE_LANE.parse_stable_semver(value)
    except RELEASE_LANE.ReleaseError:
        return False
    return True


@pytest.mark.parametrize("value", ["0.0.0", "0.12.0", "1.2.3", "10.20.30"])
def test_canonical_stable_semver_parses_three_ascii_numbers(value: str) -> None:
    major, minor, patch = (int(part) for part in value.split("."))
    assert is_canonical_stable_semver(value) is True
    assert tuple(map(int, value.split("."))) == (major, minor, patch)


@pytest.mark.parametrize(
    "value",
    [
        None, True, 123, 1.23, [], {}, "", "v1.2.3", "1.2", "1.2.3.4", "01.2.3", "1.02.3", "1.2.03",
        "1.2.3-rc.1", "1.2.3+build", "1.2.3 ", " 1.2.3", "1.2.3\n", "1.2.3\t", "１.２.３",
    ],
)
def test_canonical_stable_semver_rejects_noncanonical_or_prerelease_versions(value: object) -> None:
    assert is_canonical_stable_semver(value) is False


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
    assert is_canonical_stable_semver(__version__), (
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
    assert is_canonical_stable_semver(candidate), (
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
