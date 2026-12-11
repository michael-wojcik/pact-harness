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


# G-68: the run-measured half of the skip census. The AST census proves which
# skip sites exist; this audit proves which of them FIRED. A converted guard
# keeps its inventory identity, so only the run itself can show that a test
# that should run was skipped. Any skipped nodeid outside the counted registry,
# any xfail report, or a counted entry that ran instead of skipping is a
# problem named by nodeid. Focused runs stay green: an expected entry is
# checked only when its test was actually reported in this run. A fixture
# conversion is reported through the dependent test nodeids it skips; naming
# the fixture site itself is out of scope (lead ruling).
_SKIP_AUDIT_STATE: dict[str, object] | None = None


def pytest_configure(config: pytest.Config) -> None:
    global _SKIP_AUDIT_STATE
    if config.option.collectonly:
        _SKIP_AUDIT_STATE = None
        return
    _SKIP_AUDIT_STATE = {"reported": set(), "skipped": {}, "xfailed": set()}


def _skip_reason(report: pytest.TestReport) -> str:
    # Raw value: skip_audit.normalize_skip_reason is the ONE truncation point
    # (whitespace, pytest's "Skipped: " prefix, and the visible ellipsis cap).
    longrepr = getattr(report, "longrepr", None)
    if isinstance(longrepr, tuple) and len(longrepr) >= 3:
        return str(longrepr[2])
    return ""


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    state = _SKIP_AUDIT_STATE
    if state is None:
        return
    state["reported"].add(report.nodeid)
    if getattr(report, "wasxfail", None) is not None:
        state["xfailed"].add(report.nodeid)
    elif report.skipped:
        state["skipped"][report.nodeid] = _skip_reason(report)


def pytest_collectreport(report: pytest.CollectReport) -> None:
    # A module-level pytest.skip(allow_module_level=True) or importorskip is a
    # fired skip that never produces a runtest report: collection is its channel.
    state = _SKIP_AUDIT_STATE
    if state is None or not report.skipped:
        return
    state["skipped"][report.nodeid] = _skip_reason(report)


def _repo_relative(nodeid: str, harness_root: Path, rootpath: Path) -> str:
    """Map a pytest nodeid to the repo-relative form the registry uses.

    pytest reports nodeids relative to its rootdir (for this suite, python/),
    while the counted registry stores repo-relative paths (python/tests/...).
    Comparing the two without normalising produced a false positive on the
    counted entry itself (caught by the focused-run negative control).
    """
    path_text, separator, rest = nodeid.partition("::")
    try:
        resolved = (rootpath / path_text).resolve()
        relative = resolved.relative_to(harness_root.resolve()).as_posix()
    except ValueError:
        return nodeid
    return relative + separator + rest


def _audit_line(session: pytest.Session, line: str) -> None:
    terminal = session.config.pluginmanager.getplugin("terminalreporter")
    if terminal is not None:
        terminal.write_line(line)
    else:
        print(line)


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    state = _SKIP_AUDIT_STATE
    if state is None:
        return
    root = paths.find_harness_root()
    if root is None:
        return
    try:
        from skip_audit import audit_run_skips
        from test_docs_evidence_ledger import (
            _expected_skip_entries,
            skip_allowance_map,
        )
    except Exception as exc:
        # A silent disable would be a false green: the audit is load-bearing
        # enforcement now, so an unreadable model fails the run loudly.
        _audit_line(session, "skip audit: unavailable: " + repr(exc))
        session.exitstatus = 1
        return
    expected = {entry.nodeid: entry.env_var for entry in _expected_skip_entries()}
    allowed = skip_allowance_map()
    rootpath = session.config.rootpath
    problems = audit_run_skips(
        reported={_repo_relative(item, root, rootpath) for item in state["reported"]},
        skipped={
            _repo_relative(item, root, rootpath): reason
            for item, reason in state["skipped"].items()
        },
        xfailed={_repo_relative(item, root, rootpath) for item in state["xfailed"]},
        expected=expected,
        allowed_skips=allowed,
    )
    if not problems:
        return
    for problem in problems:
        _audit_line(session, "skip audit: " + problem)
    session.exitstatus = 1
