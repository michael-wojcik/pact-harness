"""G-53: the sync script keeps the manifest/pin pair consistent and harvests baselines.

The regression is structural plus invariant-based: the defect was the script's
order (manifest regenerated before the pin rewrite, corpus only replayed), so the
test reads the script and asserts the post-sync sequence, then checks the
committed pair the script must produce. A stale-pact fixture proves the pair
checker bites against the pre-fix shape.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from pact_harness import paths
from pact_harness.upstream.diff import Level, diff_surfaces
from pact_harness.upstream.inspect import inspect_surface
from pact_harness.vendor import load_pin


def harness_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    return root


def plugin_root() -> Path:
    root = paths.resolve_plugin_root(env={}, harness_root=harness_root())
    if root is None or not root.is_dir():
        pytest.skip("vendored submodule not checked out")
    return root


def sync_script(root: Path) -> Path:
    return root / "tools" / "sync-upstream.sh"


def script_text(root: Path) -> str:
    return sync_script(root).read_text(encoding="utf-8")


def committed_manifest(root: Path) -> dict:
    return json.loads((root / "harness" / "upstream-surface.v1.json").read_text(encoding="utf-8"))


def pair_problems(version: str, commit: str, tag: str, manifest: dict, baseline: Path) -> list[str]:
    """The post-sync invariant: manifest pact block equals the pin, baseline exists."""
    expected = {"version": version, "commit": commit, "tag": tag}
    problems: list[str] = []
    if manifest.get("pact") != expected:
        problems.append(f"manifest pact block {manifest.get('pact')!r} != pin {expected!r}")
    if not isinstance(manifest.get("schemaVersion"), int):
        problems.append("manifest schemaVersion is not an integer")
    if not baseline.is_file():
        problems.append(f"missing verdict baseline {baseline}")
    return problems


def test_the_script_regenerates_the_manifest_after_the_pin_rewrite() -> None:
    text = script_text(harness_root())
    pin_write = text.index("sync-upstream: pin updated")
    first_inspect = text.index("upstream inspect --portable")
    second_inspect = text.index("upstream inspect --portable", first_inspect + 1)
    assert pin_write < second_inspect, "the manifest must be regenerated after the pin rewrite"
    after = text[second_inspect:]
    assert "upstream diff --json" in after, "the post-pin manifest must be diffed against the tree"
    assert "POST_LEVEL" in after and "L0" in after, "the post-pin diff must be asserted at L0"
    harvest = re.search(r"corpus harvest[\s\\]+--plugin-root", text)
    assert harvest is not None, "the script must harvest the verdict corpus"
    assert pin_write < harvest.start(), "the verdict baseline must be harvested after the pin rewrite"
    assert "harness/corpus/pact-${VERSION}.json" in text
    assert "corpus harvest-upstream" in text and "PACT_UPSTREAM_REPO" in text
    assert "NOT harvested (optional" in text


def test_a_fresh_inspect_built_from_the_pin_equals_the_committed_manifest() -> None:
    root = harness_root()
    loaded = load_pin(root)
    committed = committed_manifest(root)
    fresh = inspect_surface(
        plugin_root(),
        pact_version=loaded.pact_version,
        commit=loaded.commit,
        tag=loaded.tag or "",
    ).to_dict()
    assert committed["pact"] == fresh["pact"] == {
        "version": loaded.pact_version,
        "commit": loaded.commit,
        "tag": loaded.tag or "",
    }
    assert committed["schemaVersion"] == fresh["schemaVersion"]
    report = diff_surfaces(committed, fresh)
    assert report.level is Level.L0, report.differences
    baseline = root / "harness" / "corpus" / f"pact-{loaded.pact_version}.json"
    assert pair_problems(
        loaded.pact_version, loaded.commit, loaded.tag or "", committed, baseline
    ) == []


def test_a_stale_manifest_pair_is_red(tmp_path: Path) -> None:
    root = harness_root()
    loaded = load_pin(root)
    committed = committed_manifest(root)
    baseline = root / "harness" / "corpus" / f"pact-{loaded.pact_version}.json"
    stale = json.loads(json.dumps(committed))
    stale["pact"] = {"version": "4.8.40", "commit": "0" * 40, "tag": "v4.8.40"}
    problems = pair_problems(loaded.pact_version, loaded.commit, loaded.tag or "", stale, baseline)
    assert problems and "pact block" in problems[0]
    assert pair_problems(
        loaded.pact_version, loaded.commit, loaded.tag or "", committed, tmp_path / "absent.json"
    )


def test_the_script_is_help_safe() -> None:
    result = subprocess.run(
        ["bash", str(sync_script(harness_root())), "--help"],
        capture_output=True,
        text=True,
        env={**os.environ, "PACT_PYTHON": sys.executable},
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert "sync-upstream.sh [REF]" in result.stdout
