"""Shared fixtures for the harness suite."""

from __future__ import annotations

from pathlib import Path

import pytest

from pact_harness import paths
from pact_harness.vendor import load_pin


@pytest.fixture(scope="session")
def pin():
    """The pin of record, so tests follow an upstream bump instead of pinning it."""
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    return load_pin(root)


_FAKE_GH_READY = """#!/bin/sh
# Validate the exact probe argv as well as the shape: an endpoint or flag drift
# must fail the row the test asserts, not pass silently.
case "$1" in
  auth)
    [ "$2" = "status" ] && exit 0
    echo "unexpected auth argv: $*" >&2
    exit 1
    ;;
  api)
    if [ "$2" = "--method" ] && [ "$3" = "GET" ] && [ "$4" = "/rate_limit" ] && [ "$5" = "--jq" ] && [ "$6" = ".rate.limit" ]; then
      echo 5000
      exit 0
    fi
    echo "unexpected api argv: $*" >&2
    exit 1
    ;;
esac
echo "unexpected probe: $*" >&2
exit 1
"""


@pytest.fixture(scope="session")
def fake_gh_ready(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A fake gh that reports ready, so no test touches the network."""
    script = tmp_path_factory.mktemp("fake-gh") / "gh"
    script.write_text(_FAKE_GH_READY, encoding="utf-8")
    script.chmod(0o755)
    return script


@pytest.fixture(autouse=True)
def _pin_github_readiness_to_a_fake_gh(
    fake_gh_ready: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep the suite off the network and off the host's gh.

    pact doctor runs the GitHub readiness probe as a gh subprocess. No test may
    depend on the host having gh installed, on its auth state, or on GitHub
    being reachable, so PACT_GH defaults to a fake that reports ready. Tests of
    the other states point PACT_GH at their own fake script.
    """
    monkeypatch.setenv("PACT_GH", str(fake_gh_ready))
