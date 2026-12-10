"""G-68 review S1: the audit's enforcement seam is itself witnessed end to end.

The unit tests prove the comparison; these tests prove the enforcement is
committed and load-bearing:

* a converted site in a spawned pytest run exits 1 and the audit names the
  nodeid (deleting the exit-status line would red this witness);
* the matching clean tree exits 0 (no false positive);
* a broken registry import reports 'skip audit: unavailable: <exc>' and exits 1
  instead of silently disabling the audit.

The spawned tree is a tmp copy of the tests root's audit files, so the real
test tree is never mutated.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

AUDIT_FILES = ("conftest.py", "skip_audit.py", "test_docs_evidence_ledger.py")
HARNESS = Path(__file__).resolve().parents[2]


def _audit_tree(
    tmp_path: Path,
    *,
    converted: bool,
    broken_registry: bool = False,
    module_skip: bool = False,
    reason: str = "converted site",
) -> Path:
    """A tmp harness root whose tests dir carries the audit files and one test."""
    root = tmp_path / "repo"
    tests = root / "python" / "tests"
    tests.mkdir(parents=True)
    (root / "pyproject.toml").write_text("[tool.pytest.ini_options]" + chr(10), encoding="utf-8")
    pin = root / "harness" / "pact-pin.json"
    pin.parent.mkdir()
    pin.write_text('{"schemaVersion": 1}' + chr(10), encoding="utf-8")
    for name in AUDIT_FILES:
        shutil.copy(HARNESS / "python" / "tests" / name, tests / name)
    if broken_registry:
        (tests / "test_docs_evidence_ledger.py").write_text(
            "raise RuntimeError('broken registry import')" + chr(10), encoding="utf-8"
        )
    body = ["import pytest", "", "", "def test_one() -> None:"]
    if converted:
        body.extend(["    if True:", "        pytest.skip(" + json.dumps(reason) + ")"])
    else:
        body.append("    assert True")
    (tests / "test_converted.py").write_text(chr(10).join(body) + chr(10), encoding="utf-8")
    if module_skip:
        skip_body = [
            "import pytest",
            "",
            'pytest.skip("module level", allow_module_level=True)',
            "",
            "",
            "def test_never() -> None:",
            "    pass",
        ]
        (tests / "test_module_skip.py").write_text(
            chr(10).join(skip_body) + chr(10), encoding="utf-8"
        )
    return root


def _run(
    root: Path, target: str | tuple[str, ...] = "python/tests/test_converted.py"
) -> subprocess.CompletedProcess[str]:
    targets = (target,) if isinstance(target, str) else tuple(target)
    env = dict(os.environ)
    source = str(HARNESS / "python" / "src")
    inherited = env.get("PYTHONPATH")
    env["PYTHONPATH"] = source + (os.pathsep + inherited if inherited else "")
    env.pop("PYTEST_ADDOPTS", None)
    return subprocess.run(
        [sys.executable, "-m", "pytest", *targets, "-q"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_a_converted_site_exits_nonzero_and_names_the_nodeid(tmp_path: Path) -> None:
    """S1: removing the exit-status line would leave this witness green at exit 0."""
    converted = _run(_audit_tree(tmp_path, converted=True))
    assert converted.returncode == 1, converted.stdout + converted.stderr
    assert (
        "skip audit: unexpected_skip: python/tests/test_converted.py::test_one"
        in converted.stdout
    ), converted.stdout
    clean = _run(_audit_tree(tmp_path / "clean", converted=False))
    assert clean.returncode == 0, clean.stdout + clean.stderr


def test_a_broken_registry_import_is_loud_and_nonzero(tmp_path: Path) -> None:
    """S1: a silent 'return' on the load failure would leave this witness green."""
    broken = _run(_audit_tree(tmp_path, converted=False, broken_registry=True))
    assert broken.returncode == 1, broken.stdout + broken.stderr
    assert "skip audit: unavailable:" in broken.stdout, broken.stdout


def test_a_long_skip_reason_is_truncated_with_an_ellipsis(tmp_path: Path) -> None:
    """Review follow-up: the wired 300-char reason must show a visible ellipsis."""
    long_reason = "y" * 300
    run = _run(_audit_tree(tmp_path, converted=True, reason=long_reason))
    assert run.returncode == 1, run.stdout + run.stderr
    assert (
        "skip audit: unexpected_skip: python/tests/test_converted.py::test_one"
        in run.stdout
    ), run.stdout
    assert "y" * 200 + "...)" in run.stdout, run.stdout
    assert "y" * 201 not in run.stdout, "the reason was printed uncut"


def test_a_module_level_skip_is_seen_by_the_run_audit(tmp_path: Path) -> None:
    """S2: a collection-level skip is a fired skip even though no test ran."""
    run = _run(
        _audit_tree(tmp_path, converted=False, module_skip=True),
        target=("python/tests/test_converted.py", "python/tests/test_module_skip.py"),
    )
    assert run.returncode == 1, run.stdout + run.stderr
    assert (
        "skip audit: unexpected_skip: python/tests/test_module_skip.py" in run.stdout
    ), run.stdout
