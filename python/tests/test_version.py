"""Version identity: one number, stated in every place that must agree."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest

from pact_harness import CONTRACT_VERSION, __version__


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


def test_the_bridge_package_tracks_the_harness_version() -> None:
    root = harness_root()
    adapter = json.loads((root / "adapters" / "dsh" / "package.json").read_text(encoding="utf-8"))
    # A04: @pact-harness/dsh ships the negotiated worker capability protocol
    # as a minor bump, 0.11.1 -> 0.12.0, metadata only. Release preparation for
    # the automatic release lane advances the Python harness to the same
    # 0.12.0, so all three manifests agree on the candidate version. Pin both
    # numbers explicitly; a silent drift in either number fails here.
    assert __version__ == "0.12.0"
    assert adapter["version"] == "0.12.0"


def test_the_contract_version_matches_the_published_schemas() -> None:
    root = harness_root()
    schemas = root / "python" / "src" / "pact_harness" / "contract" / "schema"
    for name in ("event.v1.json", "directive.v1.json"):
        document = json.loads((schemas / name).read_text(encoding="utf-8"))
        assert document["properties"]["v"]["const"] == CONTRACT_VERSION, name
