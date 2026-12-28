"""Contract tests for the automatic release lane control plane."""

from __future__ import annotations

import base64
import hashlib
import http.client
import http.server
import importlib.util
import io
import json
import os
import re
import shlex
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import release_lane as lane  # noqa: E402  # sys.path insert above locates tools/

VERSION = lane.resolve_manifest_version(ROOT)
_MAJOR, _MINOR, _PATCH = (int(part) for part in VERSION.split("."))
# Synthetic tags used only by tests; they move with the repository manifests so
# a routine auto-bump patch (which updates manifests and CHANGELOG together)
# does not invalidate the focused release-lane suite.
NEXT_VERSION = f"{_MAJOR}.{_MINOR}.{_PATCH + 1}"
SHA_A = "a" * 40
SHA_B = "b" * 40
SHA_C = "c" * 40
TAG_OBJECT = "1" * 40
TAG_OBJECT_2 = "2" * 40


def _write_manifests(
    root: Path,
    *,
    pyproject: str = VERSION,
    adapter: str = VERSION,
    package: str = VERSION,
) -> None:
    (root / "python" / "src" / "pact_harness").mkdir(parents=True, exist_ok=True)
    (root / "adapters" / "dsh").mkdir(parents=True, exist_ok=True)
    (root / "python" / "pyproject.toml").write_text(
        "[project]\nname = \"pact-harness\"\nversion = \"" + pyproject + "\"\n",
        encoding="utf-8",
    )
    (root / "adapters" / "dsh" / "package.json").write_text(
        json.dumps({"name": lane.NPM_PACKAGE, "version": adapter}) + "\n",
        encoding="utf-8",
    )
    (root / "python" / "src" / "pact_harness" / "__init__.py").write_text(
        "__version__ = \"" + package + "\"\n",
        encoding="utf-8",
    )


def _tag_lines(
    name: str,
    *,
    object_sha: str = SHA_A,
    peeled: str | None = None,
) -> str:
    lines = [object_sha + "\trefs/tags/" + name]
    if peeled is not None:
        lines.append(peeled + "\trefs/tags/" + name + "^{}")
    return "\n".join(lines) + "\n"


def _decide(
    root: Path,
    tags: str,
    *,
    event_sha: str = SHA_A,
) -> lane.Decision:
    return lane.decide_release(root, tags, event_sha=event_sha)


def _artifact(tmp_path: Path, name: str, data: bytes) -> lane.Artifact:
    path = tmp_path / name
    path.write_bytes(data)
    return lane.Artifact(
        name=name,
        size=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        path=path,
    )


class _Getter:
    def __init__(self, response: Any) -> None:
        self.response = response
        self.calls: list[tuple[str, dict[str, str]]] = []

    def __call__(self, url: str, headers: Any = None) -> Any:
        self.calls.append((url, dict(headers or {})))
        if isinstance(self.response, BaseException):
            raise self.response
        return self.response


def _json_response(payload: Any, status: int = 200) -> lane.HttpResponse:
    return lane.HttpResponse(status, json.dumps(payload).encode("utf-8"))


# ---------------------------------------------------------------------------
# Versions and manifests
# ---------------------------------------------------------------------------


def test_repository_manifests_agree_on_the_resolved_version() -> None:
    assert lane.read_manifest_versions(ROOT) == {
        "harness": VERSION,
        "adapter": VERSION,
        "package": VERSION,
    }
    assert lane.resolve_manifest_version(ROOT) == VERSION
    assert lane.read_package_version(ROOT / "python/src/pact_harness/__init__.py") == VERSION


def test_resolve_manifest_version_accepts_equal_tree(tmp_path: Path) -> None:
    _write_manifests(tmp_path, pyproject="1.2.3", adapter="1.2.3", package="1.2.3")
    assert lane.resolve_manifest_version(tmp_path) == "1.2.3"


@pytest.mark.parametrize(
    "field,value",
    [("pyproject", NEXT_VERSION), ("adapter", NEXT_VERSION), ("package", NEXT_VERSION)],
)
def test_resolve_manifest_version_rejects_any_disagreement(
    tmp_path: Path, field: str, value: str
) -> None:
    _write_manifests(tmp_path, **{field: value})
    with pytest.raises(lane.ReleaseError, match="manifest versions disagree"):
        lane.resolve_manifest_version(tmp_path)


@pytest.mark.parametrize(
    "value,expected",
    [
        ("0.0.0", (0, 0, 0)),
        ("0.12.0", (0, 12, 0)),
        ("1.2.3", (1, 2, 3)),
        ("10.20.30", (10, 20, 30)),
        ("999.0.1", (999, 0, 1)),
        ("0.100.20000", (0, 100, 20000)),
    ],
)
def test_parse_stable_semver_valid(value: str, expected: tuple[int, int, int]) -> None:
    assert lane.parse_stable_semver(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "",
        "0.12",
        "0.12.0.1",
        "v0.12.0",
        "V0.12.0",
        "01.2.3",
        "0.012.0",
        "1.2.03",
        "1.2.3-rc.1",
        "1.2.3+build.5",
        "1.2.3 ",
        " 1.2.3",
        "1.2.3\n",
        "1.2.x",
        "-1.2.3",
        "1..2",
        "1.2.3,4",
        "\u0661.2.3",
        "１２.3.4",
        None,
        12,
        0.12,
        True,
        ["0.12.0"],
    ],
)
def test_parse_stable_semver_rejects_non_strict(value: object) -> None:
    with pytest.raises(lane.ReleaseError):
        lane.parse_stable_semver(value)


def test_stable_version_from_tag_is_strict() -> None:
    assert lane.stable_version_from_tag("v0.12.0") == "0.12.0"
    assert lane.stable_version_from_tag("v10.0.7") == "10.0.7"
    for tag in [
        "V0.12.0",
        "0.12.0",
        "v0.12",
        "v0.12.0-rc.1",
        "v01.2.3",
        "release-v0.12.0",
        "v0.12.0\n",
        "",
        None,
        12,
    ]:
        assert lane.stable_version_from_tag(tag) is None
    assert lane.validate_tag("v0.12.0") == "0.12.0"
    for tag in ["V0.12.0", "v0.12", "v0.12.0-rc.1", "0.12.0", "v01.2.3", "", None]:
        with pytest.raises(lane.ReleaseError):
            lane.validate_tag(tag)


def test_validate_sha_accepts_40_and_64_lower_hex_only() -> None:
    assert lane.validate_sha(SHA_A) == SHA_A
    sha256 = "0123456789abcdef" * 4
    assert lane.validate_sha(sha256) == sha256
    for value in [SHA_A.upper(), "a" * 39, "a" * 41, "g" * 40, "HEAD", "", None, 1]:
        with pytest.raises(lane.ReleaseError):
            lane.validate_sha(value)


def test_read_pyproject_version_valid_and_invalid(tmp_path: Path) -> None:
    good = tmp_path / "good.toml"
    good.write_text("[project]\nname = \"pact-harness\"\nversion = \"0.12.0\"\n", encoding="utf-8")
    assert lane.read_pyproject_version(good) == "0.12.0"
    bad_cases = [
        "[project]\nname = \"x\"\n",
        "[tool]\nversion = \"0.12.0\"\n",
        "[project]\nversion = \"v0.12.0\"\n",
        "[project]\nversion = \"01.2.3\"\n",
        "[project]\nversion = \"0.12.0-rc1\"\n",
        "not = [valid",
    ]
    for index, text in enumerate(bad_cases):
        path = tmp_path / ("bad" + str(index) + ".toml")
        path.write_text(text, encoding="utf-8")
        with pytest.raises(lane.ReleaseError):
            lane.read_pyproject_version(path)
    with pytest.raises(lane.ReleaseError):
        lane.read_pyproject_version(tmp_path / "missing.toml")


def _deeply_nested_json() -> str:
    """Return a JSON array deep enough to trigger CPython's json.loads RecursionError."""
    depth = 200_000
    while depth <= 2_000_000:
        candidate = "[" * depth + "]" * depth
        try:
            json.loads(candidate)
        except RecursionError:
            return candidate
        depth *= 2
    raise AssertionError("json.loads did not raise RecursionError up to depth 2_000_000")


def test_read_json_version_valid_and_invalid(tmp_path: Path) -> None:
    good = tmp_path / "good.json"
    good.write_text(json.dumps({"version": "0.12.0", "other": 1}), encoding="utf-8")
    assert lane.read_json_version(good) == "0.12.0"
    assert lane.read_json_version(good, "version") == "0.12.0"
    for payload in [
        {},
        {"version": 12},
        {"version": None},
        {"version": True},
        {"version": "v0.12.0"},
        {"version": "0.12.0-rc.1"},
        {"version": "1.02.3"},
        {"other": "0.12.0"},
        ["0.12.0"],
    ]:
        path = tmp_path / "bad.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(lane.ReleaseError):
            lane.read_json_version(path)
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    with pytest.raises(lane.ReleaseError):
        lane.read_json_version(broken)
    with pytest.raises(lane.ReleaseError):
        lane.read_json_version(tmp_path / "missing.json")
    # R113-SEC-N4: deeply nested JSON raises ReleaseError (not uncaught RecursionError).
    nested = tmp_path / "nested.json"
    nested.write_text(_deeply_nested_json(), encoding="utf-8")
    with pytest.raises(lane.ReleaseError, match="cannot read JSON manifest") as caught_ver:
        lane.read_json_version(nested)
    assert isinstance(caught_ver.value.__cause__, RecursionError)
    with pytest.raises(lane.ReleaseError, match="is not valid JSON") as caught_file:
        lane._read_json_file(nested, "release decision")
    assert isinstance(caught_file.value.__cause__, RecursionError)


@pytest.mark.parametrize(
    "source,expected",
    [
        ("__version__ = \"0.12.0\"\n", "0.12.0"),
        ("__version__ = '1.2.3'\n", "1.2.3"),
        ("__version__: str = \"0.12.0\"\n", "0.12.0"),
        ("other = 1\n__version__ = \"0.12.0\"\n", "0.12.0"),
        ("__version__ = \"0.12.0\"\n__version__ = \"0.12.0\"\n", "0.12.0"),
    ],
)
def test_read_package_version_literal_assignments(
    tmp_path: Path, source: str, expected: str
) -> None:
    path = tmp_path / "__init__.py"
    path.write_text(source, encoding="utf-8")
    assert lane.read_package_version(path) == expected


@pytest.mark.parametrize(
    "expression",
    [
        '"0." + "12.0"',
        'f"0.12.0"',
        'str("0.12.0")',
        '["0.12.0"]',
        '("0.12.0",)',
        '12',
        'None',
        'f"{VERSION}"',
    ],
)
def test_read_package_version_rejects_computed_or_nonstring(
    tmp_path: Path, expression: str
) -> None:
    path = tmp_path / "__init__.py"
    path.write_text("__version__ = " + expression + "\n", encoding="utf-8")
    with pytest.raises(lane.ReleaseError):
        lane.read_package_version(path)


@pytest.mark.parametrize(
    "source",
    [
        "",
        'VERSION = "0.12.0"\n',
        'if True:\n    __version__ = "0.12.0"\n',
        '__version__ = "0.12.0"\n__version__ = "0.12.1"\n',
        '__version__ = "v0.12.0"\n',
        '__version__ = "1.02.3"\n',
        '__version__ = "0.12.0-rc.1"\n',
        '__version__: str\n',
        '__version__ = "unterminated\n',
    ],
)
def test_read_package_version_rejects_missing_conflicting_or_invalid(
    tmp_path: Path, source: str
) -> None:
    path = tmp_path / "__init__.py"
    path.write_text(source, encoding="utf-8")
    with pytest.raises(lane.ReleaseError):
        lane.read_package_version(path)


# ---------------------------------------------------------------------------
# Tag parsing and release decisions
# ---------------------------------------------------------------------------


def test_parse_tag_listing_distinguishes_annotated_and_lightweight() -> None:
    text = (
        _tag_lines("v0.12.0", object_sha=TAG_OBJECT, peeled=SHA_A)
        + _tag_lines("v0.11.1", object_sha=SHA_B)
    )
    tags = lane.parse_tag_listing(text)
    assert [tag.name for tag in tags] == ["v0.11.1", "v0.12.0"]
    annotated = tags[1]
    assert annotated.object_sha == TAG_OBJECT
    assert annotated.peeled_sha == SHA_A
    assert annotated.commit_sha == SHA_A
    lightweight = tags[0]
    assert lightweight.object_sha == SHA_B
    assert lightweight.peeled_sha is None
    assert lightweight.commit_sha == SHA_B
    assert lane.parse_tag_listing("") == []
    assert lane.parse_tag_listing("\n  \n") == []


@pytest.mark.parametrize(
    "text",
    [
        "garbage line\n",
        SHA_A + " refs/tags/v1.2.3\n",
        SHA_A.upper() + "\trefs/tags/v1.2.3\n",
        "abc\trefs/tags/v1.2.3\n",
        SHA_A + "\trefs/heads/main\n",
        SHA_A + "\trefs/tags/\n",
        SHA_A + "\trefs/tags/v1.2.3\textra\n",
        SHA_A + "\trefs/tags/v1.2.3 name\n",
        SHA_A + "\trefs/tags/v1.2.3\n" + SHA_B + "\trefs/tags/v1.2.3\n",
        SHA_B + "\trefs/tags/v1.2.3^{}\n",
        SHA_A + "\trefs/tags/v1.2.3\n" + SHA_B + "\trefs/tags/v1.2.3^{}\n" + SHA_C + "\trefs/tags/v1.2.3^{}\n",
        SHA_A + "\trefs/tags/v1.2.3\n" + SHA_A + "\trefs/tags/v1.2.3^{}\n" + SHA_A + "\trefs/tags/v1.2.3^{}\n",
    ],
)
def test_parse_tag_listing_rejects_malformed_or_conflicting_lines(text: str) -> None:
    with pytest.raises(lane.ReleaseError):
        lane.parse_tag_listing(text)


def test_parse_tag_listing_rejects_non_text() -> None:
    with pytest.raises(lane.ReleaseError):
        lane.parse_tag_listing(None)


def test_classify_tags_keeps_only_strict_stable_release_tags_and_orders_numerically() -> None:
    tags = [
        lane.RemoteTag("v0.9.9", SHA_A),
        lane.RemoteTag("v0.10.0", object_sha=TAG_OBJECT, peeled_sha=SHA_B),
        lane.RemoteTag("v0.12.0", SHA_C),
        lane.RemoteTag("upstream-v9.9.9", SHA_A),
        lane.RemoteTag("vtest", SHA_A),
        lane.RemoteTag("nightly", SHA_A),
    ]
    state = lane.classify_tags(tags)
    assert set(state.stable) == {"0.9.9", "0.10.0", "0.12.0"}
    assert state.max_version() == "0.12.0"
    assert state.max_tag() == "v0.12.0"
    assert state.malformed == ()
    assert state.stable["0.10.0"].commit_sha == SHA_B
    empty = lane.classify_tags([])
    assert empty.max_version() is None
    assert empty.max_tag() is None
    with pytest.raises(lane.ReleaseError):
        lane.classify_tags(["v0.12.0"])


@pytest.mark.parametrize(
    "name",
    [
        "v0.13.0-rc.1",
        "v0.12",
        "v01.2.3",
        "V0.12.0",
        "0.12.0",
        "v1",
        "v0.12.0.1",
        "v1.0.0+build.4",
    ],
)
def test_classify_tags_fails_closed_on_malformed_version_like_refs(name: str) -> None:
    tags = [lane.RemoteTag("v0.11.1", SHA_A), lane.RemoteTag(name, SHA_B)]
    with pytest.raises(lane.ReleaseError, match="malformed version-like release tag refs"):
        lane.classify_tags(tags)


@pytest.mark.parametrize(
    "candidate,tag_names,max_tag",
    [
        (VERSION, [], None),
        (VERSION, ["v0.9.9", "v0.10.0", "v0.11.1"], "v0.11.1"),
        ("0.10.0", ["v0.9.0", "v0.2.0"], "v0.9.0"),
        ("2.0.0", ["v0.99.99"], "v0.99.99"),
        ("1.0.0", ["v0.12.0"], "v0.12.0"),
    ],
)
def test_decide_main_creates_new_release_above_every_stable_tag(
    tmp_path: Path, candidate: str, tag_names: list[str], max_tag: str | None
) -> None:
    _write_manifests(tmp_path, pyproject=candidate, adapter=candidate, package=candidate)
    tags = "".join(
        _tag_lines(name, object_sha=TAG_OBJECT, peeled=SHA_B) for name in tag_names
    )
    decision = _decide(tmp_path, tags)
    assert decision.mode == "main"
    assert decision.decision == "create"
    assert decision.action == "create-tag"
    assert decision.version == candidate
    assert decision.tag == "v" + candidate
    assert decision.event_sha == SHA_A
    assert decision.max_tag == max_tag
    assert decision.tag_commit is None
    assert decision.reason
    assert lane.decision_outputs(decision) == {
        "decision": "create",
        "action": "create-tag",
        "version": candidate,
        "tag": "v" + candidate,
        "event_sha": SHA_A,
        "max_tag": max_tag or "",
    }


@pytest.mark.parametrize("annotated", [True, False])
def test_decide_main_recovers_highest_tag_pointing_at_event_commit(
    tmp_path: Path, annotated: bool
) -> None:
    _write_manifests(tmp_path)
    if annotated:
        current = _tag_lines(f"v{VERSION}", object_sha=TAG_OBJECT, peeled=SHA_A)
    else:
        current = _tag_lines(f"v{VERSION}", object_sha=SHA_A)
    tags = _tag_lines("v0.11.1", object_sha=SHA_C) + current
    decision = _decide(tmp_path, tags)
    assert decision.mode == "main"
    assert decision.decision == "recovery"
    assert decision.action == "reuse-tag"
    assert decision.version == VERSION
    assert decision.tag == f"v{VERSION}"
    assert decision.event_sha == SHA_A
    assert decision.max_tag == f"v{VERSION}"
    assert decision.tag_commit == SHA_A


@pytest.mark.parametrize("annotated", [True, False])
@pytest.mark.parametrize("higher_stable_tag_exists", [False, True])
def test_decide_main_recovers_existing_candidate_at_event_commit(
    tmp_path: Path, annotated: bool, higher_stable_tag_exists: bool
) -> None:
    """A rerun may reuse only the candidate tag that already resolves to this event commit.

    A later higher stable tag may exist: the first run could have failed while
    publishing GitHub assets before the next PR released. That rerun is recovery
    of existing immutable tags and assets only; registry publish jobs have their
    own publish-order guard. It must never move, recreate, or create the tag.
    """
    _write_manifests(tmp_path)
    target = (
        _tag_lines(f"v{VERSION}", object_sha=TAG_OBJECT, peeled=SHA_A)
        if annotated
        else _tag_lines(f"v{VERSION}", object_sha=SHA_A)
    )
    tags = _tag_lines("v0.11.1", object_sha=SHA_C) + target
    if higher_stable_tag_exists:
        tags += _tag_lines(f"v{NEXT_VERSION}", object_sha=SHA_C)
    decision = _decide(tmp_path, tags)
    assert decision.mode == "main"
    assert decision.decision == "recovery"
    assert decision.action == "reuse-tag"
    assert decision.version == VERSION
    assert decision.tag == f"v{VERSION}"
    assert decision.event_sha == SHA_A
    assert decision.tag_commit == SHA_A
    assert decision.max_tag == (f"v{NEXT_VERSION}" if higher_stable_tag_exists else f"v{VERSION}")
    if higher_stable_tag_exists:
        assert "release asset recovery" in decision.reason
        assert "registry publishing remains guarded separately" in decision.reason
    else:
        assert decision.reason == "highest stable tag already points at the event commit; recover without moving it"


@pytest.mark.parametrize(
    "tag_text",
    [
        _tag_lines(f"v{VERSION}", object_sha=TAG_OBJECT, peeled=SHA_B),
        _tag_lines(f"v{VERSION}", object_sha=SHA_B),
    ],
)
@pytest.mark.parametrize("higher_stable_tag_exists", [False, True])
def test_decide_main_rejects_candidate_tag_at_another_commit(
    tmp_path: Path, tag_text: str, higher_stable_tag_exists: bool
) -> None:
    _write_manifests(tmp_path)
    tags = tag_text
    if higher_stable_tag_exists:
        tags += _tag_lines(f"v{NEXT_VERSION}", object_sha=SHA_C)
    with pytest.raises(lane.ReleaseError, match="not the event commit"):
        _decide(tmp_path, tags)


def test_decide_main_still_rejects_first_release_below_a_higher_stable_tag(
    tmp_path: Path,
) -> None:
    """A lower version is never first-released, even when an older tag sits at HEAD.

    Only the manifest's own existing candidate tag can authorize recovery. A
    different, lower tag pointing at the event commit is irrelevant.
    """
    _write_manifests(tmp_path)
    higher = _tag_lines(f"v{NEXT_VERSION}", object_sha=SHA_C)
    older_event = _tag_lines("v0.11.1", object_sha=TAG_OBJECT_2, peeled=SHA_A)
    with pytest.raises(lane.ReleaseError, match="no existing v" + VERSION + " tag"):
        _decide(tmp_path, higher + older_event)
    _write_manifests(tmp_path, pyproject="0.11.1", adapter="0.11.1", package="0.11.1")
    # Without its own tag at the event commit, an older manifest is stale even
    # though an even older tag happens to point at the same commit.
    with pytest.raises(lane.ReleaseError, match="stale version"):
        _decide(tmp_path, higher)
    # With its own tag at the event commit, asset recovery is authorized. The
    # registry publish jobs separately refuse to move an older version forward.
    assert _decide(tmp_path, higher + older_event).decision == "recovery"


def test_decide_main_rejects_malformed_version_tag(tmp_path: Path) -> None:
    _write_manifests(tmp_path)
    tags = _tag_lines("v0.13.0-rc.1", object_sha=SHA_B)
    with pytest.raises(lane.ReleaseError, match="malformed version-like"):
        _decide(tmp_path, tags)


def test_decide_rejects_invalid_event_sha_and_manifest_mismatch(tmp_path: Path) -> None:
    _write_manifests(tmp_path)
    for bad_sha in [SHA_A.upper(), "a" * 39, "HEAD", "", None]:
        with pytest.raises(lane.ReleaseError):
            _decide(tmp_path, "", event_sha=bad_sha)  # type: ignore[arg-type]
    _write_manifests(tmp_path, adapter=NEXT_VERSION)
    with pytest.raises(lane.ReleaseError, match="manifest versions disagree"):
        _decide(tmp_path, "")


def test_decide_rejects_malformed_tag_listing_even_when_candidate_can_be_recovered(
    tmp_path: Path,
) -> None:
    _write_manifests(tmp_path)
    tags = _tag_lines(f"v{VERSION}", object_sha=SHA_A) + _tag_lines("v0.13.0-rc.1", object_sha=SHA_B)
    with pytest.raises(lane.ReleaseError, match="malformed version-like"):
        _decide(tmp_path, tags)


def test_release_lane_has_no_tag_trigger_mode() -> None:
    parser = lane.build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["decide", "--root", ".", "--event-sha", SHA_A, "--tags-file", "x", "--mode", "tag"])
    with pytest.raises(SystemExit):
        parser.parse_args(["decide", "--root", ".", "--event-tag", f"v{VERSION}", "--event-sha", SHA_A, "--tags-file", "x"])


def test_check_pr_requires_strictly_greater_version(tmp_path: Path) -> None:
    _write_manifests(tmp_path)
    (tmp_path / "CHANGELOG.md").write_text(
        f"# Changelog\n\n## v{VERSION}: release\n\n- release notes here\n\n## v0.11.1: old\n\n- old\n",
        encoding="utf-8",
    )
    readiness = lane.check_pr(tmp_path, "")
    assert readiness.ready is True
    assert readiness.version == VERSION
    assert readiness.max_tag is None
    assert readiness.to_dict() == {"ready": True, "version": VERSION, "max_tag": None}
    older = _tag_lines("v0.9.9", object_sha=SHA_B) + _tag_lines("v0.11.1", object_sha=SHA_C)
    readiness = lane.check_pr(tmp_path, older)
    assert readiness.ready is True
    assert readiness.max_tag == "v0.11.1"
    equal_at_event = older + _tag_lines(f"v{VERSION}", object_sha=TAG_OBJECT, peeled=SHA_A)
    with pytest.raises(lane.ReleaseError, match="strictly greater"):
        lane.check_pr(tmp_path, equal_at_event)
    with pytest.raises(lane.ReleaseError, match="strictly greater"):
        lane.check_pr(tmp_path, _tag_lines(f"v{NEXT_VERSION}", object_sha=SHA_C))
    with pytest.raises(lane.ReleaseError, match="malformed version-like"):
        lane.check_pr(tmp_path, _tag_lines(f"v{_MAJOR}.{_MINOR}-rc.1", object_sha=SHA_C))
    _write_manifests(tmp_path, package=NEXT_VERSION)
    with pytest.raises(lane.ReleaseError, match="manifest versions disagree"):
        lane.check_pr(tmp_path, "")


def test_check_pr_requires_a_nonempty_release_notes_section(tmp_path: Path) -> None:
    _write_manifests(tmp_path)
    changelog = tmp_path / "CHANGELOG.md"
    with pytest.raises(lane.ReleaseError, match="cannot read CHANGELOG"):
        lane.check_pr(tmp_path, "")
    heading = f"## v{VERSION}"
    bad_documents = [
        ("", f"has no '{heading}' section"),
        (f"# Changelog\n\n## v{NEXT_VERSION}: next\n\n- future only\n", f"has no '{heading}' section"),
        (f"# Changelog\n\n{heading}:release\n\n- bad heading separator\n", f"has no '{heading}' section"),
        (f"# Changelog\n\n{heading}: release\n\n   \n\n## v0.11.1: old\n\n- old\n", "is empty"),
        (f"# Changelog\n\n{heading}: release\n## v0.11.1: old\n\n- old\n", "is empty"),
        (f"# Changelog\n\n{heading}: release\n\n# Appendix\nnot release notes\n", "is empty"),
        (f"# Changelog\n\n{heading}: release\n\n- one\n\n{heading}: duplicate\n\n- two\n", "more than one"),
    ]
    for document, message in bad_documents:
        changelog.write_text(document, encoding="utf-8")
        with pytest.raises(lane.ReleaseError, match=message):
            lane.check_pr(tmp_path, "")
        with pytest.raises(lane.ReleaseError):
            lane.check_pr(tmp_path, _tag_lines("v0.11.1", object_sha=SHA_A))
    changelog.write_text(f"# Changelog\n\n{heading}: release\n\n- actual release note\n", encoding="utf-8")
    assert lane.check_pr(tmp_path, _tag_lines("v0.11.1", object_sha=SHA_A)).ready is True
    assert lane.check_pr(ROOT, _tag_lines("v0.11.1", object_sha=SHA_A)).ready is True


def test_cli_check_pr_accepts_only_version_ahead_and_valid_notes(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _write_manifests(root)
    tags = tmp_path / "tags.remote"
    tags.write_text(_tag_lines("v0.11.1", object_sha=TAG_OBJECT, peeled=SHA_A), encoding="utf-8")
    changelog = root / "CHANGELOG.md"
    changelog.write_text(f"# Changelog\n\n## v{VERSION}: release\n\n- a real note\n", encoding="utf-8")
    out = tmp_path / "readiness.json"
    gh = tmp_path / "readiness-gh.txt"
    result = _run_lane_cli(tmp_path, "check-pr", "--root", root, "--tags-file", tags, "--output", out, "--github-output", gh)
    assert result.returncode == 0, result.stderr
    assert json.loads(out.read_text(encoding="utf-8")) == {"ready": True, "version": VERSION, "max_tag": "v0.11.1"}
    assert _github_outputs(gh) == {"ready": "true", "version": VERSION, "max_tag": "v0.11.1"}
    for index, document in enumerate((f"# Changelog\n\n## v{VERSION}: release\n\n   \n", "")):
        changelog.write_text(document, encoding="utf-8")
        bad_out = tmp_path / ("bad-readiness-" + str(index) + ".json")
        bad_gh = tmp_path / ("bad-readiness-gh-" + str(index) + ".txt")
        result = _run_lane_cli(tmp_path, "check-pr", "--root", root, "--tags-file", tags, "--output", bad_out, "--github-output", bad_gh)
        assert result.returncode == 2, result.stdout
        assert result.stderr.startswith("release_lane: error: ")
        assert not bad_out.exists() and not bad_gh.exists()


# ---------------------------------------------------------------------------
# CHANGELOG notes and GitHub outputs
# ---------------------------------------------------------------------------


def test_changelog_notes_extracts_real_section_without_swallowing_subsections() -> None:
    text = (
        "# Changelog\n\n"
        f"## v{NEXT_VERSION}: next\n\n- future\n\n"
        f"## v{VERSION}: release\n\n- one\n- two\n### Subsection\n- three\n\n"
        "# Appendix\nnot release notes\n"
    )
    notes = lane.changelog_notes(text, VERSION)
    assert notes == "- one\n- two\n### Subsection\n- three"
    assert "future" not in notes
    assert "Appendix" not in notes


@pytest.mark.parametrize(
    "heading",
    [
        f"## v{VERSION}",
        f"## v{VERSION}: title",
        f"## v{VERSION} title",
        f"## v{VERSION}:\tcolon-space title",
        f"## v{VERSION}   ",
    ],
)
def test_changelog_notes_accepts_documented_heading_suffixes(heading: str) -> None:
    assert lane.changelog_notes("# Changelog\n\n" + heading + "\n\nBody here.\n", VERSION) == "Body here."


def test_changelog_section_at_eof_runs_to_end() -> None:
    assert lane.changelog_notes(f"## v{VERSION}\nline one\nline two\n", VERSION) == "line one\nline two"


@pytest.mark.parametrize(
    "text,message",
    [
        ("# Changelog\n\n## v0.11.1\nold\n", "has no"),
        (f"## v{VERSION}\n\n\n", "empty"),
        (f"## v{VERSION}: title", "empty"),
        (f"## v{VERSION}\n## v{NEXT_VERSION}\nnext\n", "empty"),
        (f"## v{VERSION}\nbody\n## v{VERSION}\nagain\n", "more than one"),
        (f"## v{VERSION}:empty-no-space\nbody\n", "has no|empty"),
        (f"## v{VERSION}.0\nbody\n", "has no"),
        (f"## v{_MAJOR}.{_MINOR}\nbody\n", "has no"),
        (f"##v{VERSION}\nbody\n", "has no"),
        (f" ### v{VERSION}\nbody\n", "has no"),
    ],
)
def test_changelog_notes_rejects_missing_empty_or_ambiguous_sections(
    text: str, message: str
) -> None:
    with pytest.raises(lane.ReleaseError, match=message):
        lane.changelog_notes(text, VERSION)


def test_changelog_notes_rejects_non_text_and_invalid_version() -> None:
    with pytest.raises(lane.ReleaseError):
        lane.changelog_notes(None, VERSION)  # type: ignore[arg-type]
    with pytest.raises(lane.ReleaseError):
        lane.changelog_notes("## v0.12.0\nbody\n", "v0.12.0")


def test_changelog_notes_from_root_reads_file_and_reports_missing(tmp_path: Path) -> None:
    (tmp_path / "CHANGELOG.md").write_text(f"# Changelog\n\n## v{VERSION}: x\n- note\n", encoding="utf-8")
    assert lane.changelog_notes_from_root(tmp_path, VERSION) == "- note"
    (tmp_path / "CHANGELOG.md").unlink()
    with pytest.raises(lane.ReleaseError, match="cannot read CHANGELOG"):
        lane.changelog_notes_from_root(tmp_path, VERSION)


def test_real_changelog_has_neutral_v0_12_0_notes() -> None:
    notes = lane.changelog_notes_from_root(ROOT, "0.12.0")
    assert "Release lane" in notes
    assert "merging a pull request" in notes.lower()
    assert "triggers the release workflow" in notes.lower()
    assert re.search(r"\bpublished\b", notes.lower()) is None


def test_write_github_output_appends_valid_single_line_values(tmp_path: Path) -> None:
    path = tmp_path / "github-output"
    path.write_text("existing=1\n", encoding="utf-8")
    lane.write_github_output(path, {"version": "0.12.0", "decision": "create", "max_tag": ""})
    assert path.read_text(encoding="utf-8") == (
        "existing=1\nversion=0.12.0\ndecision=create\nmax_tag=\n"
    )


@pytest.mark.parametrize("key", ["Version", "bad-key", "", "123", "a=b", "a\nb", "a b", None, 1])
def test_write_github_output_rejects_invalid_keys(tmp_path: Path, key: Any) -> None:
    with pytest.raises(lane.ReleaseError):
        lane.write_github_output(tmp_path / "out", {key: "value"})


@pytest.mark.parametrize(
    "value",
    ["line1\ninjected=yes", "carriage\rreturn", "nul\x00byte", 12, None, True, ["x"]],
)
def test_write_github_output_rejects_multiline_or_nonstring_values_atomically(
    tmp_path: Path, value: Any
) -> None:
    path = tmp_path / "out"
    path.write_text("keep=1\n", encoding="utf-8")
    with pytest.raises(lane.ReleaseError):
        lane.write_github_output(path, {"good": "first", "bad": value})
    assert path.read_text(encoding="utf-8") == "keep=1\n"


def test_write_github_output_requires_mapping(tmp_path: Path) -> None:
    with pytest.raises(lane.ReleaseError):
        lane.write_github_output(tmp_path / "out", [("version", "0.12.0")])  # type: ignore[arg-type]


def test_cli_decide_failure_writes_no_github_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "root"
    _write_manifests(root)
    tags = tmp_path / "tags.txt"
    tags.write_text("not a valid listing\n", encoding="utf-8")
    out = tmp_path / "github-output"
    out.write_text("keep=1\n", encoding="utf-8")
    rc = lane.main([
        "decide",
        "--root", str(root),
        "--event-sha", SHA_A,
        "--tags-file", str(tags),
        "--github-output", str(out),
    ])
    assert rc == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("release_lane: error:")
    assert out.read_text(encoding="utf-8") == "keep=1\n"


# ---------------------------------------------------------------------------
# Decision files and verification
# ---------------------------------------------------------------------------


def _create_decision(root: Path) -> lane.Decision:
    return _decide(root, _tag_lines("v0.11.1", object_sha=SHA_B))


def _recovery_decision(root: Path) -> lane.Decision:
    return _decide(root, _tag_lines(f"v{VERSION}", object_sha=TAG_OBJECT, peeled=SHA_A))


def _write_json(path: Path, payload: Any) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_compare_decisions_accepts_identical_and_reason_only_changes(tmp_path: Path) -> None:
    _write_manifests(tmp_path)
    first = _create_decision(tmp_path).to_dict()
    a = _write_json(tmp_path / "a.json", first)
    b = _write_json(tmp_path / "b.json", dict(first))
    lane.compare_decisions(a, b)
    different_reason = dict(first)
    different_reason["reason"] = "a different explanatory sentence"
    c = _write_json(tmp_path / "c.json", different_reason)
    lane.compare_decisions(a, c)


def test_compare_decisions_rejects_a_changed_decision(tmp_path: Path) -> None:
    _write_manifests(tmp_path)
    first = _write_json(tmp_path / "create.json", _create_decision(tmp_path).to_dict())
    second = _write_json(tmp_path / "recovery.json", _recovery_decision(tmp_path).to_dict())
    with pytest.raises(lane.ReleaseError, match="release decision changed"):
        lane.compare_decisions(first, second)


@pytest.mark.parametrize(
    "changes",
    [
        {"mode": "tag"},
        {"mode": "branch"},
        {"decision": "publish"},
        {"action": "publish"},
        {"decision": "recovery", "action": "create-tag", "tag_commit": SHA_A},
        {"version": NEXT_VERSION},
        {"tag": f"v{NEXT_VERSION}"},
        {"tag": f"{VERSION}"},
        {"event_sha": SHA_A.upper()},
        {"max_tag": "0.11.1"},
        {"max_tag": "v1.2"},
        {"tag_commit": SHA_A},
        {"decision": "recovery", "action": "reuse-tag"},
        {"decision": "recovery", "action": "reuse-tag", "tag_commit": SHA_B},
        {"reason": "   "},
        {"reason": 12},
    ],
)
def test_load_decision_rejects_invalid_schema(tmp_path: Path, changes: dict[str, Any]) -> None:
    _write_manifests(tmp_path)
    payload = _create_decision(tmp_path).to_dict()
    payload.update(changes)
    path = _write_json(tmp_path / "decision.json", payload)
    with pytest.raises(lane.ReleaseError):
        lane._load_decision(path)


@pytest.mark.parametrize(
    "key",
    ["mode", "decision", "action", "version", "tag", "event_sha", "max_tag", "tag_commit", "reason"],
)
def test_load_decision_requires_every_schema_key(tmp_path: Path, key: str) -> None:
    _write_manifests(tmp_path)
    payload = _create_decision(tmp_path).to_dict()
    del payload[key]
    path = _write_json(tmp_path / "decision.json", payload)
    with pytest.raises(lane.ReleaseError, match="missing"):
        lane._load_decision(path)


def test_verify_decision_cli_checks_expected_fields(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write_manifests(tmp_path)
    path = _write_json(tmp_path / "decision.json", _recovery_decision(tmp_path).to_dict())
    args = [
        "verify-decision",
        "--file", str(path),
        "--expect-decision", "recovery",
        "--expect-version", VERSION,
        "--expect-tag", f"v{VERSION}",
        "--expect-event-sha", SHA_A,
    ]
    assert lane.main(args) == 0
    assert json.loads(capsys.readouterr().out)["verified"] is True
    bad = list(args)
    bad[bad.index("--expect-version") + 1] = NEXT_VERSION
    assert lane.main(bad) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "release decision version" in captured.err


# ---------------------------------------------------------------------------
# Distribution inventory and PyPI planning
# ---------------------------------------------------------------------------


def _make_dist(tmp_path: Path) -> tuple[Path, dict[str, bytes]]:
    dist = tmp_path / "dist"
    dist.mkdir()
    files = {
        f"pact_harness-{VERSION}-py3-none-any.whl": b"wheel-bytes",
        f"pact_harness-{VERSION}.tar.gz": b"sdist-bytes",
    }
    for name, data in files.items():
        (dist / name).write_bytes(data)
    return dist, files


def _pypi_artifacts(tmp_path: Path) -> dict[str, lane.Artifact]:
    wheel = _artifact(tmp_path, f"pact_harness-{VERSION}-py3-none-any.whl", b"wheel-bytes")
    sdist = _artifact(tmp_path, f"pact_harness-{VERSION}.tar.gz", b"sdist-bytes")
    return {wheel.name: wheel, sdist.name: sdist}


def _pypi_payload(
    version: str,
    artifacts: dict[str, lane.Artifact],
    *,
    project: str = lane.PYPI_PROJECT,
    historical: bool = True,
) -> dict[str, Any]:
    """A PEP 691 JSON project-detail response with both historical and target files."""
    files = [
        {"filename": artifact.name, "hashes": {"sha256": artifact.sha256}}
        for artifact in artifacts.values()
    ]
    if historical:
        files = [
            {
                "filename": "pact_harness-0.11.1-py3-none-any.whl",
                "hashes": {"sha256": "e" * 64},
            },
            {
                "filename": "pact_harness-0.11.1.tar.gz",
                "hashes": {"sha256": "f" * 64},
            },
            {
                "filename": "pact_harness-0.9.0-py3-none-any.whl",
                "hashes": {"sha256": "d" * 64},
            },
        ] + files
    return {
        "meta": {"api-version": "1.1"},
        "name": project,
        "versions": ["0.9.0", "0.11.1", version],
        "files": files,
    }


def test_local_artifacts_inventories_sizes_and_hashes_and_ignores_dotfiles(tmp_path: Path) -> None:
    dist, files = _make_dist(tmp_path)
    (dist / ".DS_Store").write_bytes(b"hidden")
    artifacts = lane.local_artifacts(dist)
    assert list(artifacts) == sorted(files)
    for name, data in files.items():
        artifact = artifacts[name]
        assert artifact.name == name
        assert artifact.path == dist / name
        assert artifact.size == len(data)
        assert artifact.sha256 == hashlib.sha256(data).hexdigest()
        assert artifact.digest() == "sha256:" + hashlib.sha256(data).hexdigest()


def test_local_artifacts_fails_on_missing_empty_or_unexpected_entries(tmp_path: Path) -> None:
    with pytest.raises(lane.ReleaseError, match="does not exist"):
        lane.local_artifacts(tmp_path / "missing")
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(lane.ReleaseError, match="no distribution artifacts"):
        lane.local_artifacts(empty)
    (empty / ".hidden").write_text("x", encoding="utf-8")
    with pytest.raises(lane.ReleaseError, match="no distribution artifacts"):
        lane.local_artifacts(empty)
    with_dir = tmp_path / "with-dir"
    with_dir.mkdir()
    (with_dir / "sub").mkdir()
    with pytest.raises(lane.ReleaseError, match="unexpected directory"):
        lane.local_artifacts(with_dir)
    unsafe = tmp_path / "unsafe"
    unsafe.mkdir()
    (unsafe / "bad name.whl").write_bytes(b"x")
    with pytest.raises(lane.ReleaseError, match="unsafe distribution artifact name"):
        lane.local_artifacts(unsafe)


def test_plan_pypi_404_is_absent_and_queries_upload_purged_simple_index(tmp_path: Path) -> None:
    artifacts = _pypi_artifacts(tmp_path)
    getter = _Getter(lane.HttpResponse(404, b""))
    plan = lane.plan_pypi(VERSION, artifacts, http_get_fn=getter)
    assert plan.registry == "pypi"
    assert plan.version == VERSION
    assert plan.state == "absent"
    assert plan.action == "publish"
    assert plan.url == "https://pypi.org/simple/pact-harness/"
    assert plan.reason
    assert getter.calls == [
        ("https://pypi.org/simple/pact-harness/", {"Accept": "application/vnd.pypi.simple.v1+json"})
    ]
    assert getter.calls[0][1]["Accept"] == lane.PYPI_SIMPLE_MEDIA_TYPE
    assert plan.to_dict()["state"] == "absent"


def test_plan_pypi_custom_base_and_project_are_normalized(tmp_path: Path) -> None:
    wheel = _artifact(tmp_path, f"other_project_name-{VERSION}-py3-none-any.whl", b"wheel")
    sdist = _artifact(tmp_path, f"other_project_name-{VERSION}.tar.gz", b"sdist")
    artifacts = {wheel.name: wheel, sdist.name: sdist}
    payload = _pypi_payload(VERSION, artifacts, project="Other-Project.Name", historical=False)
    getter = _Getter(_json_response(payload))
    plan = lane.plan_pypi(
        VERSION,
        artifacts,
        project="Other_Project.Name",
        api_base="https://packages.example.test/api/",
        http_get_fn=getter,
    )
    expected_url = "https://packages.example.test/api/simple/other-project-name/"
    assert plan.url == expected_url
    assert plan.state == "verified"
    assert getter.calls == [(expected_url, {"Accept": lane.PYPI_SIMPLE_MEDIA_TYPE})]


def test_plan_pypi_verifies_exact_remote_file_set_and_sha256(tmp_path: Path) -> None:
    artifacts = _pypi_artifacts(tmp_path)
    payload = _pypi_payload(VERSION, artifacts)
    # The simple index also lists historical releases. Neither those files nor
    # optional metadata lists may substitute for comparing this version's files.
    payload["versions"] = ["0.9.0", "0.11.1"]
    getter = _Getter(_json_response(payload))
    plan = lane.plan_pypi(VERSION, artifacts, http_get_fn=getter)
    assert plan.state == "verified"
    assert plan.action == "skip"
    assert plan.registry == "pypi"
    assert plan.version == VERSION
    assert plan.url == "https://pypi.org/simple/pact-harness/"
    assert plan.url == getter.calls[0][0]
    assert "SHA-256" in plan.reason


def test_plan_pypi_absent_when_only_historical_or_other_version_files_exist(tmp_path: Path) -> None:
    artifacts = _pypi_artifacts(tmp_path)
    next_wheel = _artifact(tmp_path, f"pact_harness-{NEXT_VERSION}-py3-none-any.whl", b"next wheel")
    next_sdist = _artifact(tmp_path, f"pact_harness-{NEXT_VERSION}.tar.gz", b"next sdist")
    other_version_only = _pypi_payload(NEXT_VERSION, {next_wheel.name: next_wheel, next_sdist.name: next_sdist}, historical=False)
    for payload in (
        _pypi_payload(VERSION, {}),
        other_version_only,
    ):
        plan = lane.plan_pypi(VERSION, artifacts, http_get_fn=_Getter(_json_response(payload)))
        assert (plan.state, plan.action) == ("absent", "publish")
        assert "no files for version" in plan.reason
    assert [entry["filename"] for entry in other_version_only["files"]] == [next_wheel.name, next_sdist.name]


def test_plan_pypi_fails_closed_on_any_partial_mismatch_or_malformed_entry(tmp_path: Path) -> None:
    artifacts = _pypi_artifacts(tmp_path)
    good = _pypi_payload(VERSION, artifacts)
    target_start = len(good["files"]) - len(artifacts)

    def clone() -> dict[str, Any]:
        return json.loads(json.dumps(good))

    cases: list[dict[str, Any]] = []
    for mutation in (
        lambda p: p.pop("meta"),
        lambda p: p.update(meta="v1"),
        lambda p: p["meta"].update({"api-version": ""}),
        lambda p: p["meta"].pop("api-version"),
        lambda p: p.pop("name"),
        lambda p: p.update(name="other-project"),
        lambda p: p.pop("files"),
        lambda p: p.update(files="not-a-list"),
        lambda p: p["files"].append("string-entry"),
        lambda p: p["files"].append({"hashes": {"sha256": "a" * 64}}),
        lambda p: p["files"][target_start].update(filename="../escape.whl"),
        lambda p: p["files"][target_start].update(filename=f"surprise-{VERSION}-py3-none-any.whl"),
        lambda p: p["files"][target_start].update(filename="README.txt"),
        lambda p: p["files"].append(dict(p["files"][target_start])),
        lambda p: p["files"].pop(target_start),
        lambda p: p["files"].append({"filename": f"pact_harness-{VERSION}-py2.py3-none-any.whl", "hashes": {"sha256": "c" * 64}}),
        lambda p: p["files"][target_start]["hashes"].update(sha256="0" * 64),
        lambda p: p["files"][target_start]["hashes"].update(sha256="A" * 64),
        lambda p: p["files"][target_start]["hashes"].update(sha256="abc"),
        lambda p: p["files"][target_start]["hashes"].pop("sha256"),
        lambda p: p["files"][target_start].pop("hashes"),
        lambda p: p["files"][target_start].update(hashes="abc"),
    ):
        payload = clone()
        mutation(payload)
        cases.append(payload)
    for index, payload in enumerate(cases):
        getter = _Getter(_json_response(payload))
        with pytest.raises(lane.ReleaseError) as caught:
            lane.plan_pypi(VERSION, artifacts, http_get_fn=getter)
        assert not isinstance(caught.value, lane.TransientRegistryError), f"case {index}: {caught.value}"
    getter = _Getter(_json_response(["not", "an", "object"]))
    with pytest.raises(lane.ReleaseError, match="not a JSON object"):
        lane.plan_pypi(VERSION, artifacts, http_get_fn=getter)


def test_plan_pypi_partial_and_extra_target_files_are_rejected_as_artifact_diffs(tmp_path: Path) -> None:
    artifacts = _pypi_artifacts(tmp_path)
    good = _pypi_payload(VERSION, artifacts, historical=False)
    partial = json.loads(json.dumps(good))
    partial["files"].pop(0)
    with pytest.raises(lane.ReleaseError, match="missing="):
        lane.plan_pypi(VERSION, artifacts, http_get_fn=_Getter(_json_response(partial)))
    extra = json.loads(json.dumps(good))
    extra["files"].append({"filename": f"pact_harness-{VERSION}-py2.py3-none-any.whl", "hashes": {"sha256": "c" * 64}})
    with pytest.raises(lane.ReleaseError, match="unexpected="):
        lane.plan_pypi(VERSION, artifacts, http_get_fn=_Getter(_json_response(extra)))


@pytest.mark.parametrize(
    "status,transient",
    [(201, False), (302, False), (403, False), (408, True), (425, True), (429, True), (500, True), (503, True)],
)
def test_plan_pypi_non_200_non_404_status_classification(tmp_path: Path, status: int, transient: bool) -> None:
    artifacts = _pypi_artifacts(tmp_path)
    getter = _Getter(lane.HttpResponse(status, b"{}"))
    expected = lane.TransientRegistryError if transient else lane.ReleaseError
    with pytest.raises(expected, match="HTTP " + str(status)) as caught:
        lane.plan_pypi(VERSION, artifacts, http_get_fn=getter)
    assert isinstance(caught.value, lane.TransientRegistryError) is transient


def test_plan_pypi_rejects_invalid_json_and_non_bytes_body(tmp_path: Path) -> None:
    artifacts = _pypi_artifacts(tmp_path)
    for response in [lane.HttpResponse(200, b"{not-json"), lane.HttpResponse(200, "{}")]:  # type: ignore[arg-type]
        with pytest.raises(lane.ReleaseError):
            lane.plan_pypi(VERSION, artifacts, http_get_fn=_Getter(response))
    with pytest.raises(lane.ReleaseError, match="invalid response"):
        lane.plan_pypi(VERSION, artifacts, http_get_fn=_Getter(None))
    # R113-SEC-N4: deeply nested JSON in _decode_json raises ReleaseError (not uncaught RecursionError).
    deeply_nested = _deeply_nested_json().encode("ascii")
    with pytest.raises(lane.ReleaseError, match="is not valid JSON") as caught_decode:
        lane._decode_json(deeply_nested, "PyPI simple index response")
    assert isinstance(caught_decode.value.__cause__, RecursionError)
    with pytest.raises(lane.ReleaseError, match="is not valid JSON") as caught_pypi:
        lane.plan_pypi(VERSION, artifacts, http_get_fn=_Getter(lane.HttpResponse(200, deeply_nested)))
    assert isinstance(caught_pypi.value.__cause__, RecursionError)


def test_plan_pypi_rejects_invalid_artifacts_version_and_project(tmp_path: Path) -> None:
    artifacts = _pypi_artifacts(tmp_path)
    wheel = next(iter(artifacts.values()))
    with pytest.raises(lane.ReleaseError, match="no distribution artifacts"):
        lane.plan_pypi(VERSION, {}, http_get_fn=_Getter(lane.HttpResponse(404, b"")))
    with pytest.raises(lane.ReleaseError, match="non-Artifact"):
        lane.plan_pypi(VERSION, {"x.whl": "not-an-artifact"}, http_get_fn=_Getter(lane.HttpResponse(404, b"")))  # type: ignore[dict-item]
    with pytest.raises(lane.ReleaseError):
        lane.plan_pypi(VERSION, {wheel.name: _artifact(tmp_path, "x.zip", b"zip")}, http_get_fn=_Getter(lane.HttpResponse(404, b"")))
    with pytest.raises(lane.ReleaseError, match="does not match artifact name"):
        lane.plan_pypi(VERSION, {wheel.name: _artifact(tmp_path, "other.whl", b"other")}, http_get_fn=_Getter(lane.HttpResponse(404, b"")))
    bad_digest = lane.Artifact(wheel.name, wheel.size, "NOTHEX", wheel.path)
    with pytest.raises(lane.ReleaseError, match="invalid sha256"):
        lane.plan_pypi(VERSION, {wheel.name: bad_digest}, http_get_fn=_Getter(lane.HttpResponse(404, b"")))
    with pytest.raises(lane.ReleaseError):
        lane.plan_pypi("v" + VERSION, artifacts, http_get_fn=_Getter(lane.HttpResponse(404, b"")))
    for project in ["", "bad/name", "bad\nname", None]:
        getter = _Getter(lane.HttpResponse(404, b""))
        with pytest.raises(lane.ReleaseError, match="invalid PyPI project"):
            lane.plan_pypi(VERSION, artifacts, project=project, http_get_fn=getter)  # type: ignore[arg-type]
        assert getter.calls == []

# ---------------------------------------------------------------------------
# npm planning, packing and integrity
# ---------------------------------------------------------------------------

NPM_DATA = b"fake npm tarball bytes"
NPM_FILENAME = f"pact-harness-dsh-{VERSION}.tgz"
NPM_PACK = lane.NpmPack(
    filename=NPM_FILENAME,
    integrity=lane.sri_sha512(NPM_DATA),
    size=len(NPM_DATA),
)


@pytest.fixture
def npm_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "npm-pkg"
    directory.mkdir()
    (directory / "package.json").write_text(
        json.dumps({"name": lane.NPM_PACKAGE, "version": VERSION}) + "\n", encoding="utf-8"
    )
    return directory


def _npm_entry(integrity: Any = None, version: str = VERSION) -> dict[str, Any]:
    if integrity is None:
        integrity = NPM_PACK.integrity
    return {"name": lane.NPM_PACKAGE, "version": version, "dist": {"integrity": integrity}}


def test_sri_sha512_is_canonical_base64_sha512() -> None:
    digest = hashlib.sha512(NPM_DATA).digest()
    assert lane.sri_sha512(NPM_DATA) == "sha512-" + base64.b64encode(digest).decode("ascii")
    assert lane.sri_sha512(b"") == (
        "sha512-z4PhNX7vuL3xVChQ1m2AB9Yg5AULVxXcg/SpIdNs6c5H0NE8XYXysP+DGNKHfuwvY7kxvUdBeoGlODJ6+SfaPg=="
    )
    assert lane.validate_sha512_integrity(NPM_PACK.integrity) == NPM_PACK.integrity


def test_validate_sha512_integrity_rejects_wrong_algorithm_length_or_encoding() -> None:
    good = NPM_PACK.integrity
    encoded = good.split("-", 1)[1]
    bad_values = [
        None,
        12,
        "",
        good.replace("sha512-", "sha256-", 1),
        "sha512-",
        "sha512-%%%%",
        "sha512-" + base64.b64encode(b"x" * 63).decode("ascii"),
        "sha512-" + base64.b64encode(b"x" * 65).decode("ascii"),
        "sha512-" + encoded.rstrip("="),
        " " + good,
        good + " ",
        good + "\n",
        "SHA512-" + encoded,
    ]
    for value in bad_values:
        with pytest.raises(lane.ReleaseError):
            lane.validate_sha512_integrity(value)


def test_plan_npm_404_is_absent_and_queries_scoped_package_endpoint(npm_dir: Path) -> None:
    getter = _Getter(lane.HttpResponse(404, b""))
    plan = lane.plan_npm(VERSION, npm_dir, http_get_fn=getter, packed=NPM_PACK)
    assert plan.registry == "npm"
    assert plan.version == VERSION
    assert plan.state == "absent"
    assert plan.action == "publish"
    expected_url = f"https://registry.npmjs.org/@pact-harness%2Fdsh/{VERSION}"
    assert plan.url == expected_url
    assert plan.reason
    assert getter.calls == [(expected_url, {"Accept": "application/json"})]


def test_plan_npm_404_honors_custom_registry_base(npm_dir: Path) -> None:
    getter = _Getter(lane.HttpResponse(404, b""))
    plan = lane.plan_npm(
        VERSION, npm_dir, registry="https://registry.example.test/npm/", http_get_fn=getter, packed=NPM_PACK
    )
    assert plan.url == f"https://registry.example.test/npm/@pact-harness%2Fdsh/{VERSION}"


def test_plan_npm_verifies_version_manifest_or_packument_by_integrity(npm_dir: Path) -> None:
    manifest_getter = _Getter(_json_response(_npm_entry()))
    plan = lane.plan_npm(VERSION, npm_dir, http_get_fn=manifest_getter, packed=NPM_PACK)
    assert plan.state == "verified"
    assert plan.action == "skip"
    assert plan.registry == "npm"
    assert plan.version == VERSION
    other_integrity = lane.sri_sha512(b"other-version")
    packument = {
        "name": lane.NPM_PACKAGE,
        "dist-tags": {"latest": VERSION},
        "versions": {
            "0.11.1": {"name": lane.NPM_PACKAGE, "version": "0.11.1", "dist": {"integrity": other_integrity}},
            VERSION: _npm_entry(),
        },
    }
    packument_getter = _Getter(_json_response(packument))
    plan = lane.plan_npm(VERSION, npm_dir, http_get_fn=packument_getter, packed=NPM_PACK)
    assert plan.state == "verified"
    assert plan.action == "skip"


def test_plan_npm_invokes_packer_only_when_no_record_supplied(npm_dir: Path) -> None:
    calls: list[Path] = []

    def packer(path: Path) -> lane.NpmPack:
        calls.append(path)
        return NPM_PACK

    getter = _Getter(lane.HttpResponse(404, b""))
    plan = lane.plan_npm(VERSION, npm_dir, http_get_fn=getter, packer=packer)
    assert plan.state == "absent"
    assert calls == [npm_dir]

    def unexpected(path: Path) -> lane.NpmPack:
        raise AssertionError("packer must not run when a pack record was supplied")

    plan = lane.plan_npm(
        VERSION, npm_dir, http_get_fn=_Getter(lane.HttpResponse(404, b"")), packer=unexpected, packed=NPM_PACK
    )
    assert plan.state == "absent"


def test_plan_npm_rejects_registry_integrity_mismatch(npm_dir: Path) -> None:
    other = lane.sri_sha512(b"not-the-packed-bytes")
    assert other != NPM_PACK.integrity
    getter = _Getter(_json_response(_npm_entry(other)))
    with pytest.raises(lane.ReleaseError, match="does not match the locally packed tarball"):
        lane.plan_npm(VERSION, npm_dir, http_get_fn=getter, packed=NPM_PACK)


def test_plan_npm_fails_closed_on_malformed_or_ambiguous_payload(npm_dir: Path) -> None:
    good = _npm_entry()
    cases: list[Any] = [
        {},
        {"version": "0.11.1", "dist": {"integrity": NPM_PACK.integrity}},
        {"version": VERSION},
        {"version": VERSION, "dist": []},
        {"version": VERSION, "dist": {"integrity": "sha256-" + NPM_PACK.integrity.split("-", 1)[1]}},
        {"version": VERSION, "dist": {"integrity": None}},
        {"version": VERSION, "dist": {"integrity": "sha512-not-base64"}},
        {"versions": []},
        {"versions": {}},
        {"versions": {VERSION: "not-an-object"}},
        {"versions": {VERSION: {"version": "0.11.1", "dist": good["dist"]}}},
        ["not", "an", "object"],
    ]
    for payload in cases:
        getter = _Getter(_json_response(payload))
        with pytest.raises(lane.ReleaseError):
            lane.plan_npm(VERSION, npm_dir, http_get_fn=getter, packed=NPM_PACK)
    for response in [lane.HttpResponse(200, b"{broken"), lane.HttpResponse(200, "{}")]:  # type: ignore[arg-type]
        with pytest.raises(lane.ReleaseError):
            lane.plan_npm(VERSION, npm_dir, http_get_fn=_Getter(response), packed=NPM_PACK)
    with pytest.raises(lane.ReleaseError, match="invalid response"):
        lane.plan_npm(VERSION, npm_dir, http_get_fn=_Getter(None), packed=NPM_PACK)


@pytest.mark.parametrize(
    "status,transient",
    [(201, False), (302, False), (401, False), (403, False), (408, True), (425, True), (429, True), (500, True), (503, True)],
)
def test_plan_npm_non_200_non_404_status_classification(npm_dir: Path, status: int, transient: bool) -> None:
    getter = _Getter(lane.HttpResponse(status, b"{}"))
    expected = lane.TransientRegistryError if transient else lane.ReleaseError
    with pytest.raises(expected, match="HTTP " + str(status)) as caught:
        lane.plan_npm(VERSION, npm_dir, http_get_fn=getter, packed=NPM_PACK)
    assert isinstance(caught.value, lane.TransientRegistryError) is transient


def test_plan_npm_rejects_manifest_name_version_or_record_mismatch(
    npm_dir: Path, tmp_path: Path
) -> None:
    getter = _Getter(lane.HttpResponse(404, b""))
    original = json.loads((npm_dir / "package.json").read_text(encoding="utf-8"))
    (npm_dir / "package.json").write_text(json.dumps({"name": "@other/pkg", "version": VERSION}), encoding="utf-8")
    with pytest.raises(lane.ReleaseError, match="does not match"):
        lane.plan_npm(VERSION, npm_dir, http_get_fn=getter, packed=NPM_PACK)
    (npm_dir / "package.json").write_text(json.dumps({"name": lane.NPM_PACKAGE, "version": NEXT_VERSION}), encoding="utf-8")
    with pytest.raises(lane.ReleaseError, match="does not match"):
        lane.plan_npm(VERSION, npm_dir, http_get_fn=getter, packed=NPM_PACK)
    (npm_dir / "package.json").write_text(json.dumps(original), encoding="utf-8")
    with pytest.raises(lane.ReleaseError):
        lane.plan_npm("v" + VERSION, npm_dir, http_get_fn=getter, packed=NPM_PACK)
    with pytest.raises(lane.ReleaseError, match="invalid npm package name"):
        lane.plan_npm(VERSION, npm_dir, package="Bad Name", http_get_fn=getter, packed=NPM_PACK)
    with pytest.raises(lane.ReleaseError, match="invalid pack record"):
        lane.plan_npm(VERSION, npm_dir, http_get_fn=getter, packed="not-a-pack")  # type: ignore[arg-type]
    bad_pack = lane.NpmPack(filename=NPM_PACK.filename, integrity="bad", size=1)
    with pytest.raises(lane.ReleaseError):
        lane.plan_npm(VERSION, npm_dir, http_get_fn=getter, packed=bad_pack)
    missing = tmp_path / "empty-pkg"
    missing.mkdir()
    with pytest.raises(lane.ReleaseError):
        lane.plan_npm(VERSION, missing, http_get_fn=getter, packed=NPM_PACK)


def _pack_runner(
    data: bytes = NPM_DATA,
    filename: str = NPM_FILENAME,
    *,
    write: bool = True,
    reported: Any = "auto",
    returncode: int = 0,
    stdout: str | None = None,
    stderr: str = "",
) -> tuple[Any, dict[str, Any]]:
    captured: dict[str, Any] = {}

    def runner(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        captured["args"] = args
        captured["kwargs"] = kwargs
        if write and returncode == 0:
            destination = Path(args[args.index("--pack-destination") + 1])
            (destination / filename).write_bytes(data)
        if stdout is not None:
            output = stdout
        elif returncode != 0:
            output = ""
        else:
            entry: dict[str, Any] = {"filename": filename}
            if reported == "auto":
                entry["integrity"] = lane.sri_sha512(data)
            elif reported is not None:
                entry["integrity"] = reported
            output = json.dumps([entry])
        return subprocess.CompletedProcess(args, returncode, stdout=output, stderr=stderr)

    return runner, captured


def test_pack_npm_invokes_npm_pack_into_tempdir_and_hashes_bytes(npm_dir: Path) -> None:
    runner, captured = _pack_runner()
    packed = lane.pack_npm(npm_dir, npm="fake-npm", runner=runner)
    assert packed == NPM_PACK
    args = captured["args"]
    assert args[0] == "fake-npm"
    assert args[1:4] == ["pack", "--json", "--pack-destination"]
    assert Path(args[4]).name.startswith("pact-release-npm-")
    assert not Path(args[4]).exists()
    assert captured["kwargs"] == {"cwd": str(npm_dir), "capture_output": True, "text": True}
    runner_without_reported, _ = _pack_runner(reported=None)
    assert lane.pack_npm(npm_dir, runner=runner_without_reported) == NPM_PACK


def test_pack_npm_rejects_reported_integrity_mismatch(npm_dir: Path) -> None:
    wrong = lane.sri_sha512(b"different bytes")
    runner, _ = _pack_runner(reported=wrong)
    with pytest.raises(lane.ReleaseError, match="reported integrity does not match"):
        lane.pack_npm(npm_dir, runner=runner)


def test_pack_npm_reports_clean_failures(npm_dir: Path, tmp_path: Path) -> None:
    def missing_runner(args: list[str], **kwargs: Any) -> Any:
        raise FileNotFoundError("npm executable missing")

    with pytest.raises(lane.ReleaseError, match="cannot run npm pack"):
        lane.pack_npm(npm_dir, runner=missing_runner)
    failed, _ = _pack_runner(returncode=1, write=False, stderr="npm ERR!\ndetail last line\n")
    with pytest.raises(lane.ReleaseError, match="detail last line"):
        lane.pack_npm(npm_dir, runner=failed)
    with pytest.raises(lane.ReleaseError, match="no package.json"):
        lane.pack_npm(tmp_path, runner=failed)
    nested_runner, _ = _pack_runner(write=False, stdout=_deeply_nested_json())
    with pytest.raises(lane.ReleaseError, match="npm pack output is not valid JSON") as caught_pack:
        lane.pack_npm(npm_dir, runner=nested_runner)
    assert isinstance(caught_pack.value.__cause__, RecursionError)


@pytest.mark.parametrize("stdout", ["{not-json", "{}", "[]", "[1]", "[{}, {}]"])
def test_pack_npm_rejects_non_one_element_json_output(npm_dir: Path, stdout: str) -> None:
    runner, _ = _pack_runner(write=False, stdout=stdout)
    with pytest.raises(lane.ReleaseError):
        lane.pack_npm(npm_dir, runner=runner)


@pytest.mark.parametrize(
    "filename",
    ["../escape.tgz", "/tmp/escape.tgz", "not-a-tarball.zip", "bad name.tgz", ".hidden.tgz", "sub/dir.tgz"],
)
def test_pack_npm_rejects_unsafe_filenames(npm_dir: Path, filename: str) -> None:
    runner, _ = _pack_runner(write=False, filename=filename)
    with pytest.raises(lane.ReleaseError, match="unsafe filename"):
        lane.pack_npm(npm_dir, runner=runner)


def test_pack_npm_rejects_missing_created_tarball(npm_dir: Path) -> None:
    runner, _ = _pack_runner(write=False)
    with pytest.raises(lane.ReleaseError, match="did not create"):
        lane.pack_npm(npm_dir, runner=runner)


# ---------------------------------------------------------------------------
# HTTP helper and CLI preflight retry behavior
# ---------------------------------------------------------------------------


@contextmanager
def _http_server(responder):
    """Run an ephemeral loopback HTTP/1.1 server for real transport tests."""
    requests: list[dict[str, Any]] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            requests.append({"path": self.path, "headers": {key.lower(): value for key, value in self.headers.items()}})
            responder(self, requests)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _respond(handler, status: int, body: bytes = b"", headers: dict[str, str] | None = None) -> None:
    handler.send_response(status)
    handler.send_header("Content-Length", str(len(body)))
    for key, value in (headers or {}).items():
        handler.send_header(key, value)
    handler.end_headers()
    handler.wfile.write(body)
    handler.wfile.flush()


def test_http_get_sends_user_agent_and_returns_status_body() -> None:
    with _http_server(lambda handler, _: _respond(handler, 200, b'{"ok": true}')) as (base, requests):
        response = lane.http_get(base + "/path?q=1", {"Accept": "application/json"}, timeout=4.5)
    assert response == lane.HttpResponse(200, b'{"ok": true}')
    assert [request["path"] for request in requests] == ["/path?q=1"]
    assert requests[0]["headers"]["user-agent"] == lane.GITHUB_USER_AGENT
    assert requests[0]["headers"]["accept"] == "application/json"

    # R112-SEC-L1: reject plaintext http:// with Authorization (case-insensitive) on non-loopback hosts,
    # while allowing https:// everywhere and http:// on loopback hosts (localhost, 127.0.0.1, ::1).
    secret = "ghp_plaintext_secret_sentinel_99"
    for bad_url in (
        "http://example.com/repos/owner/repo",
        "http://api.github.com/repos/owner/repo",
        "http://localhost.evil.com/api",
        "http://127.0.0.2/api",
        "http://[::ffff:127.0.0.1]/api",
    ):
        for header_name in ("Authorization", "authorization", "aUtHoRiZaTiOn"):
            with pytest.raises(lane.ReleaseError, match="Authorization.*plaintext HTTP") as caught_auth:
                lane._build_http_request(bad_url, {header_name: f"Bearer {secret}"})
            assert not isinstance(caught_auth.value, lane.TransientRegistryError)
            assert secret not in str(caught_auth.value)
    with pytest.raises(lane.ReleaseError, match="Authorization.*plaintext HTTP") as caught_get:
        lane.http_get("http://example.com/api", {"authorization": f"Bearer {secret}"}, timeout=1.0)
    assert not isinstance(caught_get.value, lane.TransientRegistryError)
    assert secret not in str(caught_get.value)

    host_tls, _port_tls, use_tls, _req_tls = lane._build_http_request(
        "https://example.com/api", {"Authorization": f"Bearer {secret}"}
    )
    assert host_tls == "example.com" and use_tls is True
    for loopback_url in (
        "http://127.0.0.1:8080/api",
        "http://localhost:8080/api",
        "http://LOCALHOST:8080/api",
        "http://[::1]:8080/api",
        "http://[0:0:0:0:0:0:0:1]:8080/api",
    ):
        _lb_host, _lb_port, lb_tls, _lb_req = lane._build_http_request(
            loopback_url, {"Authorization": f"Bearer {secret}"}
        )
        assert lb_tls is False
    # Unauthenticated plaintext http:// to non-loopback remains permitted for _build_http_request.
    _unauth_host, _unauth_port, unauth_tls, _unauth_req = lane._build_http_request(
        "http://example.com/public", {"Accept": "application/json"}
    )
    assert unauth_tls is False
    # Live loopback HTTP server accepts Authorization header cleanly.
    with _http_server(lambda handler, _: _respond(handler, 200, b'{"auth": true}')) as (auth_base, auth_reqs):
        auth_resp = lane.http_get(auth_base + "/auth", {"Authorization": f"Bearer {secret}"}, timeout=2.0)
    assert auth_resp == lane.HttpResponse(200, b'{"auth": true}')
    assert auth_reqs[0]["headers"]["authorization"] == f"Bearer {secret}"

    # R113-ARCH-N4: shared _parse_http_url enforces identical URL validation in _validate_auth_url and _build_http_request.
    parsed_parts, parsed_scheme, parsed_host, parsed_port = lane._parse_http_url("HTTPS://Example.COM:8443/path?a=1")
    assert parsed_parts.path == "/path" and parsed_parts.query == "a=1"
    assert (parsed_scheme, parsed_host, parsed_port) == ("https", "example.com", 8443)
    lane._validate_auth_url("HTTPS://Example.COM:8443/path?a=1")
    for invalid_url, expected_match in (
        ("", "invalid non-ASCII or control characters in HTTP URL"),
        (123, "invalid non-ASCII or control characters in HTTP URL"),
        ("https://example.com/a\r\nb", "invalid non-ASCII or control characters in HTTP URL"),
        ("https://example.com/\x7f", "invalid non-ASCII or control characters in HTTP URL"),
        ("https://example.com/é", "invalid non-ASCII or control characters in HTTP URL"),
        ("http://[invalid", "cannot construct request for"),
        ("https://example.com:99999/api", "cannot construct request for"),
        ("ftp://example.com/api", "unsupported or invalid HTTP URL"),
        ("https:///no-host", "unsupported or invalid HTTP URL"),
        ("https://user@example.com/api", "credentials in an HTTP URL are not supported"),
        ("https://:pass@example.com/api", "credentials in an HTTP URL are not supported"),
        ("https://user:pass@example.com/api", "credentials in an HTTP URL are not supported"),
    ):
        with pytest.raises(lane.ReleaseError, match=expected_match):
            lane._validate_auth_url(invalid_url)  # type: ignore[arg-type]
        with pytest.raises(lane.ReleaseError, match=expected_match):
            lane._build_http_request(invalid_url, None)  # type: ignore[arg-type]


@pytest.mark.parametrize("code", [404, 500])
def test_http_get_returns_http_error_status_without_raising(code: int) -> None:
    with _http_server(lambda handler, _: _respond(handler, code, b"failure body")) as (base, requests):
        assert lane.http_get(base + "/path") == lane.HttpResponse(code, b"")
    assert len(requests) == 1


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
def test_http_get_rejects_every_redirect_status_without_following(code: int) -> None:
    with _http_server(lambda handler, _: _respond(handler, code, headers={"Location": "/elsewhere"})) as (base, requests):
        with pytest.raises(lane.ReleaseError, match=f"redirect refused.*HTTP {code}") as caught:
            lane.http_get(base + "/start", {"Authorization": "Bearer must-not-forward"})
    assert not isinstance(caught.value, lane.TransientRegistryError)
    assert [request["path"] for request in requests] == ["/start"]


@pytest.mark.parametrize(
    "error",
    [socket.gaierror(-2, "Name or service not known"), UnicodeError("invalid hostname")],
)
def test_http_get_classifies_dns_failures_as_transient_without_retrying(
    monkeypatch: pytest.MonkeyPatch, error: BaseException
) -> None:
    def fail_resolution(*_args: Any, **_kwargs: Any) -> Any:
        raise error
    monkeypatch.setattr(lane.socket, "getaddrinfo", fail_resolution)
    with pytest.raises(lane.TransientRegistryError, match="request failed") as caught:
        lane.http_get("http://origin.invalid/path", timeout=7.5)
    assert isinstance(caught.value, lane.ReleaseError)
    assert str(error) in str(caught.value)


def test_http_get_classifies_real_connection_refusal_as_transient() -> None:
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()  # free a loopback port with no listener
    with pytest.raises(lane.TransientRegistryError, match=f"request failed for http://127\\.0\\.0\\.1:{port}/unreachable") as caught:
        lane.http_get(f"http://127.0.0.1:{port}/unreachable", timeout=2.0)
    assert isinstance(caught.value, lane.ReleaseError)


def test_http_get_classifies_real_truncated_body_as_transient() -> None:
    def truncate(handler, _requests) -> None:
        handler.send_response(200)
        handler.send_header("Content-Length", "10")
        handler.end_headers()
        handler.wfile.write(b"short")
        handler.wfile.flush()
        handler.close_connection = True
    with _http_server(truncate) as (base, requests):
        with pytest.raises(lane.TransientRegistryError, match="request failed") as caught:
            lane.http_get(base + "/truncated", timeout=2.0)
    assert isinstance(caught.value, lane.ReleaseError)
    assert [request["path"] for request in requests] == ["/truncated"]

    # R86-TST-S1(a): immediate EOF before status line raises RemoteDisconnected,
    # which must be re-raised as TransientRegistryError (not swallowed into TypeError).
    with _http_server(_raw_http_response(b"")) as (base, eof_requests):
        with pytest.raises(lane.TransientRegistryError, match="request failed") as eof_caught:
            lane.http_get(base + "/eof-before-status", timeout=2.0)
    assert isinstance(eof_caught.value.__cause__, http.client.RemoteDisconnected)
    assert [request["path"] for request in eof_requests] == ["/eof-before-status"]

    # R86-TST-S1(b): malformed status line containing literal "conflicting Content-Length"
    # raises BadStatusLine with response.headers/status == None and must stay TransientRegistryError.
    with _http_server(_raw_http_response(b"NOTHTTP conflicting Content-Length\r\n\r\n")) as (base, bad_requests):
        with pytest.raises(lane.TransientRegistryError, match="request failed") as bad_caught:
            lane.http_get(base + "/bad-status-cl", timeout=2.0)
    assert isinstance(bad_caught.value.__cause__, http.client.BadStatusLine)
    assert "conflicting Content-Length" in str(bad_caught.value.__cause__)
    assert [request["path"] for request in bad_requests] == ["/bad-status-cl"]


def test_retry_policy_defaults_cover_ten_minute_propagation_window() -> None:
    policy = lane.RetryPolicy()
    assert policy == lane.RetryPolicy(timeout=600.0, initial_delay=5.0, max_delay=60.0, max_attempts=32)
    assert policy.timeout == lane.RETRY_TIMEOUT_SECONDS == 600.0
    assert policy.initial_delay == lane.RETRY_INITIAL_DELAY_SECONDS == 5.0
    assert policy.max_delay == lane.RETRY_MAX_DELAY_SECONDS == 60.0
    assert policy.max_attempts == lane.RETRY_MAX_ATTEMPTS == 32
    parsed = lane.build_parser().parse_args(["preflight-pypi", "--version", VERSION, "--dist", "dist", "--require-present"])
    assert lane.RetryPolicy.from_args(parsed) == policy
    assert parsed.wait_timeout == "600.0" or parsed.wait_timeout == 600.0
    parsed = lane.build_parser().parse_args([
        "preflight-npm", "--version", VERSION, "--package-dir", "adapters/dsh",
        "--wait-timeout", "42.5", "--initial-delay", "0.25", "--max-delay", "3.5", "--max-attempts", "7",
    ])
    assert lane.RetryPolicy.from_args(parsed) == lane.RetryPolicy(timeout=42.5, initial_delay=0.25, max_delay=3.5, max_attempts=7)
    for flag in ("--attempts", "--delay"):
        with pytest.raises(SystemExit):
            lane.build_parser().parse_args(["preflight-pypi", "--version", VERSION, "--dist", "dist", flag, "2"])


@pytest.mark.parametrize("field", ["timeout", "initial_delay", "max_delay"])
@pytest.mark.parametrize("bad", [0, -1, -0.5, True, False, float("nan"), float("inf"), float("-inf"), "5", None])
def test_retry_policy_rejects_non_positive_or_non_finite_intervals(field: str, bad: Any) -> None:
    with pytest.raises(lane.ReleaseError, match=field):
        lane.RetryPolicy(**{field: bad})


@pytest.mark.parametrize("bad", [0, -1, True, False, 1.5, "3", None])
def test_retry_policy_rejects_non_integer_or_non_positive_attempt_cap(bad: Any) -> None:
    with pytest.raises(lane.ReleaseError, match="max_attempts"):
        lane.RetryPolicy(max_attempts=bad)


def _absent_plan() -> lane.RegistryPlan:
    return lane.RegistryPlan("npm", VERSION, "absent", "publish", "not published yet", "https://registry.example.test/pkg")


def _verified_plan(registry: str = "npm") -> lane.RegistryPlan:
    return lane.RegistryPlan(registry, VERSION, "verified", "skip", "exact artifact verified", "https://registry.example.test/pkg")


class _VirtualClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, delay: float) -> None:
        assert delay > 0
        self.sleeps.append(delay)
        self.now += delay


def test_registry_wait_uses_bounded_exponential_backoff_over_ten_minutes_by_default() -> None:
    virtual = _VirtualClock()
    logs: list[str] = []
    calls = 0

    def always_absent() -> lane.RegistryPlan:
        nonlocal calls
        calls += 1
        return _absent_plan()

    with pytest.raises(lane.ReleaseError, match=r"not present and verified after 13 attempt\(s\) and 600\.0s elapsed \(last state=absent\)") as caught:
        lane.run_registry_preflight(
            "npm", lane.NPM_PACKAGE, always_absent, require_present=True,
            clock=virtual.clock, sleeper=virtual.sleep, logger=logs.append,
        )
    assert not isinstance(caught.value, lane.TransientRegistryError)
    expected_sleeps = [5.0, 10.0, 20.0, 40.0] + [60.0] * 8 + [45.0]
    assert virtual.sleeps == expected_sleeps
    assert sum(virtual.sleeps) == 600.0 == virtual.now
    assert calls == 13
    assert max(virtual.sleeps) == 60.0
    assert len(logs) == 14  # one line per retry plus the terminal failure
    assert logs[0].startswith("npm @pact-harness/dsh: attempt 1/32 not verified at 0.0s elapsed (state=absent); retrying in 5.0s")
    assert "attempt 4/32 not verified at 35.0s elapsed (state=absent); retrying in 40.0s" in logs[3]
    assert "attempt 13/32 not verified at 555.0s elapsed (state=absent); retrying in 45.0s" in logs[12]
    assert logs[-1].startswith("npm @pact-harness/dsh is not present and verified after 13 attempt(s) and 600.0s elapsed")


def test_registry_wait_attempt_cap_and_short_backoff_are_honored() -> None:
    virtual = _VirtualClock()
    logs: list[str] = []
    calls = 0

    def absent() -> lane.RegistryPlan:
        nonlocal calls
        calls += 1
        return _absent_plan()

    with pytest.raises(lane.ReleaseError, match=r"after 3 attempt\(s\) and 0\.5s elapsed"):
        lane.run_registry_preflight(
            "npm", "target", absent, require_present=True,
            policy=lane.RetryPolicy(timeout=600.0, initial_delay=0.2, max_delay=0.3, max_attempts=3),
            clock=virtual.clock, sleeper=virtual.sleep, logger=logs.append,
        )
    assert calls == 3
    assert virtual.sleeps == [0.2, 0.3]
    assert virtual.now == pytest.approx(0.5)
    assert all("attempt" in line for line in logs)


def test_registry_wait_verified_or_absent_preflight_returns_without_sleeping() -> None:
    virtual = _VirtualClock()
    logs: list[str] = []

    def verified() -> lane.RegistryPlan:
        return _verified_plan()

    plan = lane.run_registry_preflight("npm", "target", verified, require_present=True, clock=virtual.clock, sleeper=virtual.sleep, logger=logs.append)
    assert plan.state == "verified" and plan.action == "skip"
    assert virtual.sleeps == [] and logs == []

    calls = 0

    def absent() -> lane.RegistryPlan:
        nonlocal calls
        calls += 1
        return _absent_plan()

    plan = lane.run_registry_preflight("npm", "target", absent, require_present=False, clock=virtual.clock, sleeper=virtual.sleep, logger=logs.append)
    assert plan.state == "absent" and plan.action == "publish"
    assert calls == 1 and virtual.sleeps == [] and logs == []


def test_registry_wait_retries_transient_failures_with_elapsed_logging_until_verified() -> None:
    virtual = _VirtualClock()
    logs: list[str] = []

    def flaky() -> lane.RegistryPlan:
        if not logs and virtual.now == 0.0:
            raise lane.TransientRegistryError("registry returned HTTP 503")
        if virtual.now == 5.0:
            raise lane.TransientRegistryError("request timed out")
        return _verified_plan("PyPI")

    plan = lane.run_registry_preflight("PyPI", "pact-harness", flaky, require_present=True, clock=virtual.clock, sleeper=virtual.sleep, logger=logs.append)
    assert plan.state == "verified" and plan.action == "skip"
    assert virtual.sleeps == [5.0, 10.0]
    assert virtual.now == 15.0
    assert len(logs) == 2
    assert logs[0].startswith("PyPI pact-harness: attempt 1/32 not verified at 0.0s elapsed (last error: registry returned HTTP 503); retrying in 5.0s")
    assert logs[1].startswith("PyPI pact-harness: attempt 2/32 not verified at 5.0s elapsed (last error: request timed out); retrying in 10.0s")


def test_registry_wait_transient_exhaustion_is_bounded_by_deadline_and_keeps_cause() -> None:
    virtual = _VirtualClock()
    logs: list[str] = []
    calls = 0

    def unavailable() -> lane.RegistryPlan:
        nonlocal calls
        calls += 1
        raise lane.TransientRegistryError(f"timeout #{calls}")

    with pytest.raises(lane.TransientRegistryError, match=r"not verified after 2 attempt\(s\) and 10\.0s elapsed: timeout #2") as caught:
        lane.run_registry_preflight(
            "PyPI", "pact-harness", unavailable, require_present=True,
            policy=lane.RetryPolicy(timeout=10.0, initial_delay=6.0, max_delay=6.0, max_attempts=10),
            clock=virtual.clock, sleeper=virtual.sleep, logger=logs.append,
        )
    assert isinstance(caught.value.__cause__, lane.TransientRegistryError)
    assert str(caught.value.__cause__) == "timeout #2"
    assert calls == 2
    assert virtual.sleeps == [6.0, 4.0]  # second wait is clipped to the remaining deadline
    assert virtual.now == 10.0
    assert logs[0].startswith("PyPI pact-harness: attempt 1/10 not verified at 0.0s elapsed (last error: timeout #1); retrying in 6.0s")
    assert logs[1].startswith("PyPI pact-harness: attempt 2/10 not verified at 6.0s elapsed (last error: timeout #2); retrying in 4.0s")
    assert logs[-1].startswith("PyPI pact-harness not verified after 2 attempt(s) and 10.0s elapsed: timeout #2")


def test_registry_wait_does_not_retry_permanent_mismatch() -> None:
    virtual = _VirtualClock()
    logs: list[str] = []
    calls = 0

    def corrupt() -> lane.RegistryPlan:
        nonlocal calls
        calls += 1
        raise lane.ReleaseError("registry artifact digest does not match the packed tarball")

    with pytest.raises(lane.ReleaseError, match="does not match the packed tarball") as caught:
        lane.run_registry_preflight("npm", "target", corrupt, require_present=True, clock=virtual.clock, sleeper=virtual.sleep, logger=logs.append)
    assert not isinstance(caught.value, lane.TransientRegistryError)
    assert calls == 1 and virtual.sleeps == [] and logs == []


def test_registry_wait_rejects_invalid_policy_and_invalid_check_results() -> None:
    virtual = _VirtualClock()
    with pytest.raises(lane.ReleaseError, match="policy must be a RetryPolicy"):
        lane.run_registry_preflight("npm", "target", _verified_plan, require_present=True, policy={}, clock=virtual.clock, sleeper=virtual.sleep, logger=lambda _: None)  # type: ignore[arg-type]
    for bad in [None, {}, lane.RegistryPlan("npm", VERSION, "partial", "publish", "bad", "url")]:
        with pytest.raises(lane.ReleaseError, match="invalid"):
            lane.run_registry_preflight("npm", "target", lambda bad=bad: bad, require_present=True, clock=virtual.clock, sleeper=virtual.sleep, logger=lambda _: None)  # type: ignore[return-value]


def test_cli_preflight_pypi_retries_absent_then_verifies_without_real_sleep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    dist, _ = _make_dist(tmp_path)
    payload = _pypi_payload(VERSION, lane.local_artifacts(dist))
    responses = [lane.HttpResponse(404, b""), _json_response(payload)]
    calls: list[str] = []

    def fake_http(url: str, headers: Any = None, **kwargs: Any) -> lane.HttpResponse:
        calls.append(url)
        return responses.pop(0)

    sleeps: list[float] = []
    monkeypatch.setattr(lane, "http_get", fake_http)
    monkeypatch.setattr(lane.time, "sleep", lambda delay: sleeps.append(delay))
    out = tmp_path / "github-output"
    rc = lane.main([
        "preflight-pypi",
        "--version", VERSION,
        "--dist", str(dist),
        "--require-present",
        "--wait-timeout", "600",
        "--max-attempts", "3",
        "--initial-delay", "0.25",
        "--max-delay", "0.5",
        "--github-output", str(out),
    ])
    assert rc == 0
    assert len(calls) == 2
    assert calls[0].endswith("/simple/pact-harness/")
    assert sleeps == [0.25]
    captured = capsys.readouterr()
    assert out.read_text(encoding="utf-8") == "state=verified\naction=skip\n"
    assert json.loads(captured.out)["state"] == "verified"
    assert "attempt 1/3 not verified at" in captured.err and "retrying in 0.2s" in captured.err


def test_cli_preflight_pypi_absent_without_require_present_publishes_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    dist, _ = _make_dist(tmp_path)
    calls: list[str] = []

    def fake_http(url: str, headers: Any = None, **kwargs: Any) -> lane.HttpResponse:
        calls.append(url)
        return lane.HttpResponse(404, b"")

    monkeypatch.setattr(lane, "http_get", fake_http)
    out = tmp_path / "github-output"
    rc = lane.main([
        "preflight-pypi", "--version", VERSION, "--dist", str(dist),
        "--wait-timeout", "60", "--max-attempts", "4", "--initial-delay", "9", "--max-delay", "9", "--github-output", str(out),
    ])
    assert rc == 0
    assert len(calls) == 1
    assert calls[0].endswith("/simple/pact-harness/")
    assert out.read_text(encoding="utf-8") == "state=absent\naction=publish\n"
    capsys.readouterr()


def test_cli_preflight_pypi_require_present_exhaustion_fails_and_writes_no_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    dist, _ = _make_dist(tmp_path)
    calls: list[int] = []
    sleeps: list[float] = []

    def fake_http(url: str, headers: Any = None, **kwargs: Any) -> lane.HttpResponse:
        calls.append(1)
        return lane.HttpResponse(404, b"")

    monkeypatch.setattr(lane, "http_get", fake_http)
    monkeypatch.setattr(lane.time, "sleep", lambda delay: sleeps.append(delay))
    out = tmp_path / "github-output"
    rc = lane.main([
        "preflight-pypi", "--version", VERSION, "--dist", str(dist), "--require-present",
        "--wait-timeout", "60", "--max-attempts", "2", "--initial-delay", "0.1", "--max-delay", "0.2", "--github-output", str(out),
    ])
    assert rc == 2
    assert len(calls) == 2
    assert sleeps == [0.1]
    assert not out.exists()
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "not present and verified after 2 attempt(s) and" in captured.err
    assert "(last state=absent)" in captured.err
    assert "retrying in 0.1s" in captured.err


def test_cli_preflight_pypi_permanent_http_error_fails_closed_without_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    dist, _ = _make_dist(tmp_path)
    calls: list[int] = []

    def fake_http(url: str, headers: Any = None, **kwargs: Any) -> lane.HttpResponse:
        calls.append(1)
        return lane.HttpResponse(403, b"")

    monkeypatch.setattr(lane, "http_get", fake_http)
    monkeypatch.setattr(lane.time, "sleep", lambda delay: (_ for _ in ()).throw(AssertionError("must not sleep")))
    out = tmp_path / "github-output"
    rc = lane.main([
        "preflight-pypi", "--version", VERSION, "--dist", str(dist),
        "--max-attempts", "3", "--initial-delay", "0.01", "--github-output", str(out),
    ])
    assert rc == 2
    assert len(calls) == 1
    assert not out.exists()
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "HTTP 403" in captured.err and "retrying" not in captured.err


def test_cli_preflight_pypi_retries_transient_http_failure_then_verifies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    dist, _ = _make_dist(tmp_path)
    payload = _pypi_payload(VERSION, lane.local_artifacts(dist))
    arrivals = [lane.HttpResponse(503, b"warming up"), _json_response(payload)]
    calls: list[str] = []
    sleeps: list[float] = []

    def fake_http(url: str, headers: Any = None, **kwargs: Any) -> lane.HttpResponse:
        calls.append(url)
        return arrivals.pop(0)

    monkeypatch.setattr(lane, "http_get", fake_http)
    monkeypatch.setattr(lane.time, "sleep", lambda delay: sleeps.append(delay))
    out = tmp_path / "github-output"
    rc = lane.main([
        "preflight-pypi", "--version", VERSION, "--dist", str(dist), "--require-present",
        "--wait-timeout", "5", "--max-attempts", "3", "--initial-delay", "0.01", "--max-delay", "0.02", "--github-output", str(out),
    ])
    assert rc == 0
    assert len(calls) == 2
    assert sleeps == [0.01]
    captured = capsys.readouterr()
    assert out.read_text(encoding="utf-8") == "state=verified\naction=skip\n"
    assert json.loads(captured.out)["state"] == "verified"
    assert "last error: PyPI simple index lookup for pact-harness returned HTTP 503" in captured.err
    assert "attempt 1/3" in captured.err


def test_cli_preflight_pypi_partial_publish_fails_without_retrying_other_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    dist, files = _make_dist(tmp_path)
    artifacts = lane.local_artifacts(dist)
    wheel_name = next(name for name in files if name.endswith(".whl"))
    payload = _pypi_payload(VERSION, {wheel_name: artifacts[wheel_name]}, historical=True)
    calls: list[int] = []

    def fake_http(url: str, headers: Any = None, **kwargs: Any) -> lane.HttpResponse:
        calls.append(1)
        return _json_response(payload)

    monkeypatch.setattr(lane, "http_get", fake_http)
    monkeypatch.setattr(lane.time, "sleep", lambda delay: (_ for _ in ()).throw(AssertionError("must not sleep")))
    out = tmp_path / "github-output"
    rc = lane.main([
        "preflight-pypi", "--version", VERSION, "--dist", str(dist), "--require-present",
        "--max-attempts", "4", "--initial-delay", "0.01", "--github-output", str(out),
    ])
    assert rc == 2
    assert len(calls) == 1
    assert not out.exists()
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "missing=" in captured.err and "retrying" not in captured.err


def test_cli_preflight_npm_retries_absent_and_packs_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    package_dir = tmp_path / "pkg"
    package_dir.mkdir()
    (package_dir / "package.json").write_text(json.dumps({"name": lane.NPM_PACKAGE, "version": VERSION}), encoding="utf-8")
    arrivals: list[Any] = [
        lane.HttpResponse(404, b""),
        _json_response({"version": VERSION, "dist": {"integrity": NPM_PACK.integrity}}),
    ]
    calls: list[str] = []
    pack_calls: list[Path] = []

    def fake_http(url: str, headers: Any = None, **kwargs: Any) -> lane.HttpResponse:
        calls.append(url)
        return arrivals.pop(0)

    def fake_pack(path: Path) -> lane.NpmPack:
        pack_calls.append(path)
        return NPM_PACK

    sleeps: list[float] = []
    monkeypatch.setattr(lane, "http_get", fake_http)
    monkeypatch.setattr(lane, "pack_npm", fake_pack)
    monkeypatch.setattr(lane.time, "sleep", lambda delay: sleeps.append(delay))
    out = tmp_path / "github-output"
    rc = lane.main([
        "preflight-npm", "--version", VERSION, "--package-dir", str(package_dir),
        "--require-present", "--wait-timeout", "60", "--max-attempts", "3",
        "--initial-delay", "0.5", "--max-delay", "1", "--github-output", str(out),
    ])
    assert rc == 0
    assert pack_calls == [package_dir]
    assert len(calls) == 2
    assert sleeps == [0.5]
    assert out.read_text(encoding="utf-8") == "state=verified\naction=skip\n"
    captured = capsys.readouterr()
    assert json.loads(captured.out)["state"] == "verified"
    assert "npm @pact-harness/dsh@" + VERSION + ": attempt 1/3 not verified at" in captured.err
    assert "retrying in 0.5s" in captured.err


def test_cli_preflight_npm_exhaustion_fails_and_writes_no_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    package_dir = tmp_path / "pkg"
    package_dir.mkdir()
    (package_dir / "package.json").write_text(json.dumps({"name": lane.NPM_PACKAGE, "version": VERSION}), encoding="utf-8")
    calls: list[int] = []

    def fake_http(url: str, headers: Any = None, **kwargs: Any) -> lane.HttpResponse:
        calls.append(1)
        return lane.HttpResponse(404, b"")

    sleeps: list[float] = []
    monkeypatch.setattr(lane, "http_get", fake_http)
    monkeypatch.setattr(lane, "pack_npm", lambda path: NPM_PACK)
    monkeypatch.setattr(lane.time, "sleep", lambda delay: sleeps.append(delay))
    out = tmp_path / "github-output"
    rc = lane.main([
        "preflight-npm", "--version", VERSION, "--package-dir", str(package_dir),
        "--require-present", "--wait-timeout", "60", "--max-attempts", "3",
        "--initial-delay", "0.2", "--max-delay", "0.3", "--github-output", str(out),
    ])
    assert rc == 2
    assert len(calls) == 3
    assert sleeps == [0.2, 0.3]
    assert not out.exists()
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "not present and verified after 3 attempt(s) and" in captured.err
    assert "(last state=absent)" in captured.err
    assert "retrying in 0.2s" in captured.err and "retrying in 0.3s" in captured.err


def test_cli_preflight_npm_present_integrity_mismatch_fails_immediately(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    package_dir = tmp_path / "pkg"
    package_dir.mkdir()
    (package_dir / "package.json").write_text(json.dumps({"name": lane.NPM_PACKAGE, "version": VERSION}), encoding="utf-8")
    calls = 0

    def fake_http(url: str, headers: Any = None, **kwargs: Any) -> lane.HttpResponse:
        nonlocal calls
        calls += 1
        return _json_response({"version": VERSION, "dist": {"integrity": "sha512-" + base64.b64encode(b"x" * 64).decode()}})

    monkeypatch.setattr(lane, "http_get", fake_http)
    monkeypatch.setattr(lane, "pack_npm", lambda path: NPM_PACK)
    monkeypatch.setattr(lane.time, "sleep", lambda delay: (_ for _ in ()).throw(AssertionError("must not sleep")))
    out = tmp_path / "github-output"
    rc = lane.main([
        "preflight-npm", "--version", VERSION, "--package-dir", str(package_dir), "--require-present",
        "--max-attempts", "5", "--initial-delay", "0.01", "--github-output", str(out),
    ])
    assert rc == 2
    assert calls == 1
    assert not out.exists()
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "integrity" in captured.err and "retrying" not in captured.err


def test_cli_preflight_npm_retries_transient_transport_exhaustion_and_logs_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    package_dir = tmp_path / "pkg"
    package_dir.mkdir()
    (package_dir / "package.json").write_text(json.dumps({"name": lane.NPM_PACKAGE, "version": VERSION}), encoding="utf-8")
    virtual = _VirtualClock()
    calls = 0

    def fake_http(url: str, headers: Any = None, **kwargs: Any) -> lane.HttpResponse:
        nonlocal calls
        calls += 1
        raise lane.TransientRegistryError(f"request failed: timeout #{calls}")

    monkeypatch.setattr(lane, "http_get", fake_http)
    monkeypatch.setattr(lane, "pack_npm", lambda path: NPM_PACK)
    monkeypatch.setattr(lane.time, "monotonic", virtual.clock)
    monkeypatch.setattr(lane.time, "sleep", virtual.sleep)
    out = tmp_path / "github-output"
    rc = lane.main([
        "preflight-npm", "--version", VERSION, "--package-dir", str(package_dir), "--require-present",
        "--wait-timeout", "9", "--max-attempts", "10", "--initial-delay", "6", "--max-delay", "6", "--github-output", str(out),
    ])
    assert rc == 2
    assert calls == 2
    assert virtual.sleeps == [6.0, 3.0]
    assert virtual.now == 9.0
    assert not out.exists()
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "attempt 1/10 not verified at 0.0s elapsed (last error: request failed: timeout #1); retrying in 6.0s" in captured.err
    assert "attempt 2/10 not verified at 6.0s elapsed (last error: request failed: timeout #2); retrying in 3.0s" in captured.err
    assert "not verified after 2 attempt(s) and 9.0s elapsed: request failed: timeout #2" in captured.err


# ---------------------------------------------------------------------------
# GitHub release read-back planning
# ---------------------------------------------------------------------------

REPOSITORY = "owner/repo"
FAKE_TOKEN = "test-token-not-a-credential"


def _release_payload(tag, artifacts, *, assets=None, **overrides):
    if assets is None:
        assets = [
            {"name": item.name, "size": item.size, "digest": item.digest()}
            for item in artifacts.values()
        ]
    payload = {"tag_name": tag, "draft": False, "prerelease": False, "assets": assets}
    payload.update(overrides)
    return payload


def test_fetch_github_release_maps_404_to_absent_and_sends_auth_headers():
    getter = _Getter(lane.HttpResponse(404, b"{\"message\": \"Not Found\"}"))
    result = lane.fetch_github_release(
        "v0.12.0",
        token=FAKE_TOKEN,
        repository=REPOSITORY,
        api_base="https://ghe.example.test/api/v3/",
        http_get_fn=getter,
    )
    assert result is None
    assert getter.calls == [
        (
            "https://ghe.example.test/api/v3/repos/owner/repo/releases/tags/v0.12.0",
            {
                "Accept": "application/vnd.github+json",
                "Authorization": "Bearer " + FAKE_TOKEN,
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
    ]

    # R112-SEC-L1: fetch_github_release rejects non-loopback plaintext http:// api_base before calling getter,
    # while permitting loopback http:// (localhost, 127.0.0.1, ::1) and https://.
    before_calls = len(getter.calls)
    with pytest.raises(lane.ReleaseError, match="Authorization.*plaintext HTTP") as caught_gh:
        lane.fetch_github_release(
            "v0.12.0",
            token=FAKE_TOKEN,
            repository=REPOSITORY,
            api_base="http://example.com/api/v3/",
            http_get_fn=getter,
        )
    assert not isinstance(caught_gh.value, lane.TransientRegistryError)
    assert len(getter.calls) == before_calls
    assert FAKE_TOKEN not in str(caught_gh.value)
    for loopback_base in (
        "http://127.0.0.1:8080/api",
        "http://localhost:8080/api",
        "http://[::1]:8080/api",
    ):
        lb_getter = _Getter(lane.HttpResponse(404, b'{"message": "Not Found"}'))
        assert (
            lane.fetch_github_release(
                "v0.12.0",
                token=FAKE_TOKEN,
                repository=REPOSITORY,
                api_base=loopback_base,
                http_get_fn=lb_getter,
            )
            is None
        )
        assert len(lb_getter.calls) == 1

    # R113-TEST-S3 (M12f): reject non-str or blank api_base before calling getter.
    for bad_api_base in (123, None, "", "   "):
        with pytest.raises(lane.ReleaseError, match="invalid GitHub API base URL") as caught_base:
            lane.fetch_github_release(
                "v0.12.0",
                token=FAKE_TOKEN,
                repository=REPOSITORY,
                api_base=bad_api_base,  # type: ignore[arg-type]
                http_get_fn=getter,
            )
        assert not isinstance(caught_base.value, lane.TransientRegistryError)
        assert len(getter.calls) == before_calls


def test_fetch_github_release_returns_existing_release_json():
    payload = {"tag_name": "v0.12.0", "draft": False, "prerelease": False, "assets": []}
    getter = _Getter(_json_response(payload))
    result = lane.fetch_github_release("v0.12.0", token=FAKE_TOKEN, repository=REPOSITORY, http_get_fn=getter)
    assert result == payload
    assert getter.calls[0][0] == "https://api.github.com/repos/owner/repo/releases/tags/v0.12.0"


@pytest.mark.parametrize("status", [201, 301, 403, 429, 500, 503])
def test_fetch_github_release_rejects_non_200_answers(status):
    getter = _Getter(lane.HttpResponse(status, b"{}"))
    with pytest.raises(lane.ReleaseError, match=str(status)):
        lane.fetch_github_release("v0.12.0", token=FAKE_TOKEN, repository=REPOSITORY, http_get_fn=getter)


@pytest.mark.parametrize("body", [b"", b"not-json", b"[]", b"\"text\"", b"null", b"[1, 2]", b"\xff"])
def test_fetch_github_release_rejects_non_object_or_invalid_json(body):
    getter = _Getter(lane.HttpResponse(200, body))
    with pytest.raises(lane.ReleaseError):
        lane.fetch_github_release("v0.12.0", token=FAKE_TOKEN, repository=REPOSITORY, http_get_fn=getter)


@pytest.mark.parametrize("token", ["", "   ", "two words", "line\nbreak", "carriage\rreturn", "nul\x00byte", None, 42])
def test_fetch_github_release_rejects_missing_or_unsafe_token_without_network(token):
    getter = _Getter(lane.HttpResponse(200, b"{}"))
    with pytest.raises(lane.ReleaseError, match="token"):
        lane.fetch_github_release("v0.12.0", token=token, repository=REPOSITORY, http_get_fn=getter)
    assert getter.calls == []


@pytest.mark.parametrize("repository", ["", "owner", "owner/repo/extra", "owner/repo?x=1", "owner/../repo", "owner/re po", None, 7])
def test_fetch_github_release_rejects_malformed_repository(repository):
    getter = _Getter(lane.HttpResponse(200, b"{}"))
    with pytest.raises(lane.ReleaseError, match="repository"):
        lane.fetch_github_release("v0.12.0", token=FAKE_TOKEN, repository=repository, http_get_fn=getter)
    assert getter.calls == []


@pytest.mark.parametrize("tag", ["0.12.0", "v0.12.0-rc.1", "v01.2.0", "v1.2", "", None])
def test_fetch_github_release_rejects_non_stable_tag(tag):
    getter = _Getter(lane.HttpResponse(200, b"{}"))
    with pytest.raises(lane.ReleaseError):
        lane.fetch_github_release(tag, token=FAKE_TOKEN, repository=REPOSITORY, http_get_fn=getter)
    assert getter.calls == []


def test_plan_release_assets_absent_release_lists_every_artifact_as_missing(tmp_path):
    artifacts = _pypi_artifacts(tmp_path)
    plan = lane.plan_release_assets("v0.12.0", artifacts, None, make_latest=True)
    assert plan.state == "absent"
    assert plan.missing == tuple(sorted(artifacts))
    assert plan.verified == ()
    assert plan.complete is False
    assert plan.to_dict()["missing"] == sorted(artifacts)
    with pytest.raises(lane.ReleaseError, match="does not exist"):
        lane.plan_release_assets("v0.12.0", artifacts, None, make_latest=True, require_complete=True)


def test_plan_release_assets_existing_empty_and_partial_are_incomplete(tmp_path):
    artifacts = _pypi_artifacts(tmp_path)
    names = sorted(artifacts)
    empty = lane.plan_release_assets("v0.12.0", artifacts, _release_payload("v0.12.0", artifacts, assets=[]), make_latest=True)
    assert empty.state == "exists" and empty.complete is False
    assert empty.missing == tuple(names) and empty.verified == ()
    partial_payload = _release_payload("v0.12.0", artifacts, assets=[
        {"name": names[0], "size": artifacts[names[0]].size, "digest": artifacts[names[0]].digest()}
    ])
    partial = lane.plan_release_assets("v0.12.0", artifacts, partial_payload, make_latest=True)
    assert partial.state == "exists" and partial.complete is False
    assert partial.missing == (names[1],)
    assert partial.verified == (names[0],)
    with pytest.raises(lane.ReleaseError, match=re.escape(names[1])):
        lane.plan_release_assets("v0.12.0", artifacts, partial_payload, make_latest=True, require_complete=True)


def test_plan_release_assets_complete_ignores_asset_order_and_requires_exact_bytes(tmp_path):
    artifacts = _pypi_artifacts(tmp_path)
    names = sorted(artifacts)
    payload = _release_payload("v0.12.0", artifacts, assets=[
        {"name": name, "size": artifacts[name].size, "digest": artifacts[name].digest(), "state": "uploaded"}
        for name in reversed(names)
    ])
    plan = lane.plan_release_assets("v0.12.0", artifacts, payload, make_latest=True, require_complete=True)
    assert plan.state == "exists"
    assert plan.complete is True
    assert plan.missing == ()
    assert plan.verified == tuple(names)
    assert plan.to_dict() == {"state": "exists", "missing": [], "verified": names, "complete": True, "make_latest": True}


def test_plan_release_assets_rejects_wrong_tag_draft_and_prerelease(tmp_path):
    artifacts = _pypi_artifacts(tmp_path)
    good = _release_payload("v0.12.0", artifacts)
    for bad in (
        dict(good, tag_name="v0.12.1"),
        dict(good, draft=True),
        dict(good, prerelease=True),
        {k: v for k, v in good.items() if k != "draft"},
        {k: v for k, v in good.items() if k != "prerelease"},
    ):
        with pytest.raises(lane.ReleaseError):
            lane.plan_release_assets("v0.12.0", artifacts, bad, make_latest=True)


@pytest.mark.parametrize("assets", [None, "not-a-list", {"name": "a"}, 7])
def test_plan_release_assets_rejects_malformed_asset_list(tmp_path, assets):
    artifacts = _pypi_artifacts(tmp_path)
    payload = _release_payload("v0.12.0", artifacts)
    payload["assets"] = assets
    with pytest.raises(lane.ReleaseError):
        lane.plan_release_assets("v0.12.0", artifacts, payload, make_latest=True)


def test_plan_release_assets_rejects_malformed_unexpected_and_duplicate_assets(tmp_path):
    artifacts = _pypi_artifacts(tmp_path)
    names = sorted(artifacts)
    first = names[0]
    exact = {"name": first, "size": artifacts[first].size, "digest": artifacts[first].digest()}
    for assets in (
        ["not-an-object"],
        [dict(exact, name=7)],
        [dict(exact, name="../escape.whl")],
        [exact, dict(exact)],
        [exact, {"name": "unexpected.txt", "size": 1, "digest": "sha256:" + "0" * 64}],
    ):
        with pytest.raises(lane.ReleaseError):
            lane.plan_release_assets("v0.12.0", artifacts, _release_payload("v0.12.0", artifacts, assets=assets), make_latest=True)


def test_plan_release_assets_rejects_digest_or_size_mismatch(tmp_path):
    artifacts = _pypi_artifacts(tmp_path)
    names = sorted(artifacts)
    first = names[0]
    item = artifacts[first]
    good = {"name": first, "size": item.size, "digest": item.digest()}
    other_digest = "sha256:" + ("0" if item.sha256[0] != "0" else "1") + item.sha256[1:]
    bad_assets = [
        dict(good, size=item.size + 1),
        dict(good, size=str(item.size)),
        dict(good, size=True),
        dict(good, size=False),
        {k: v for k, v in good.items() if k != "size"},
        {k: v for k, v in good.items() if k != "digest"},
        dict(good, digest=None),
        dict(good, digest=item.sha256),
        dict(good, digest="SHA256:" + item.sha256),
        dict(good, digest=other_digest),
        dict(good, digest=item.digest().upper()),
        dict(good, digest="sha256:abc"),
        dict(good, digest="md5:" + item.sha256),
    ]
    for asset in bad_assets:
        with pytest.raises(lane.ReleaseError):
            lane.plan_release_assets("v0.12.0", artifacts, _release_payload("v0.12.0", artifacts, assets=[asset]), make_latest=True)


def test_plan_release_assets_rejects_invalid_expected_artifacts_and_tag(tmp_path):
    artifacts = _pypi_artifacts(tmp_path)
    with pytest.raises(lane.ReleaseError):
        lane.plan_release_assets("0.12.0", artifacts, None, make_latest=True)
    with pytest.raises(lane.ReleaseError):
        lane.plan_release_assets("v0.12.0", {}, None, make_latest=True)
    bad = dict(artifacts, **{"../evil.whl": next(iter(artifacts.values()))})
    with pytest.raises(lane.ReleaseError):
        lane.plan_release_assets("v0.12.0", bad, None, make_latest=True)
    with pytest.raises(lane.ReleaseError):
        lane.plan_release_assets("v0.12.0", {"mismatch.whl": next(iter(artifacts.values()))}, None, make_latest=True)
    with pytest.raises(lane.ReleaseError):
        lane.plan_release_assets("v0.12.0", {"a.whl": "not-an-artifact"}, None, make_latest=True)


# ---------------------------------------------------------------------------
# Git tag creation, push recovery and remote verification (real repositories)
# ---------------------------------------------------------------------------


def _git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )


def _git_repo(tmp_path):
    origin = tmp_path / "origin.git"
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "--bare", str(origin)], check=True, capture_output=True, text=True)
    subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True, text=True)
    _git(repo, "config", "user.name", "release-test")
    _git(repo, "config", "user.email", "release-test@example.invalid")
    _git(repo, "remote", "add", "origin", str(origin))
    _write_manifests(repo)
    (repo / "README.md").write_text("base\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "base")
    _git(repo, "push", "-u", "origin", "main")
    return repo, origin


def _tag_entry(listing, name):
    return next(tag for tag in lane.parse_tag_listing(listing) if tag.name == name)


def _clone(tmp_path, origin, name="other"):
    other = tmp_path / name
    subprocess.run(["git", "clone", "--quiet", str(origin), str(other)], check=True, capture_output=True, text=True)
    _git(other, "config", "user.name", "release-test")
    _git(other, "config", "user.email", "release-test@example.invalid")
    return other


def test_verify_head_accepts_only_the_checked_out_commit(tmp_path):
    repo, _origin = _git_repo(tmp_path)
    head = lane.head_commit(repo)
    assert lane.validate_sha(head) == head
    assert lane.verify_head(repo, head) == head
    wrong = "0" * 40 if head != "0" * 40 else "1" * 40
    with pytest.raises(lane.ReleaseError):
        lane.verify_head(repo, wrong)
    with pytest.raises(lane.ReleaseError):
        lane.verify_head(repo, head.upper())


def test_ensure_tag_creates_annotated_tag_then_reuses_exact_remote_target(tmp_path):
    repo, origin = _git_repo(tmp_path)
    head = lane.head_commit(repo)
    listing = lane.remote_tag_listing(repo)
    assert lane.parse_tag_listing(listing) == []
    tag = f"v{VERSION}"
    decision = lane.decide_release(repo, listing, event_sha=head)
    assert (decision.decision, decision.action, decision.tag, decision.tag_commit) == (
        "create", "create-tag", tag, None,
    )
    outcome = lane.ensure_tag(repo, tag, head)
    assert (outcome.action, outcome.created, outcome.pushed, outcome.tag, outcome.commit) == (
        "created", True, True, tag, head,
    )
    assert outcome.recovered_ambiguous_push is False
    assert _git(repo, "cat-file", "-t", f"refs/tags/{tag}").stdout.strip() == "tag"
    assert _git(repo, "rev-parse", tag + "^{commit}").stdout.strip() == head
    subject = _git(repo, "for-each-ref", "--format=%(subject)", f"refs/tags/{tag}").stdout.strip()
    assert tag in subject
    tag_object = _git(repo, "rev-parse", f"refs/tags/{tag}").stdout.strip()
    remote = _tag_entry(lane.remote_tag_listing(repo), tag)
    assert remote.object_sha == tag_object
    assert remote.peeled_sha == head
    assert remote.commit_sha == head
    again = lane.ensure_tag(repo, tag, head)
    assert (again.action, again.created, again.pushed, again.commit) == ("existing", False, False, head)
    assert _git(repo, "rev-parse", f"refs/tags/{tag}").stdout.strip() == tag_object
    decision = lane.decide_release(repo, lane.remote_tag_listing(repo), event_sha=head)
    assert (decision.decision, decision.action, decision.tag_commit, decision.max_tag) == (
        "recovery", "reuse-tag", head, tag,
    )


def test_ensure_tag_refuses_wrong_event_sha_and_invalid_or_existing_tags(tmp_path):
    repo, _origin = _git_repo(tmp_path)
    head = lane.head_commit(repo)
    wrong = "0" * 40 if head != "0" * 40 else "1" * 40
    for args in (("v0.12.0", wrong), ("v0.12.0-rc.1", head), ("0.12.0", head), ("v0.12.0", "ABC")):
        with pytest.raises(lane.ReleaseError):
            lane.ensure_tag(repo, *args)
    missing = subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "refs/tags/v0.12.0"], capture_output=True, text=True)
    assert missing.returncode != 0
    assert not lane.remote_tag_listing(repo).strip()
    lane.ensure_tag(repo, "v0.12.0", head)
    (repo / "next.txt").write_text("next\n", encoding="utf-8")
    _git(repo, "add", "next.txt")
    _git(repo, "commit", "-m", "next")
    next_head = lane.head_commit(repo)
    assert next_head != head
    with pytest.raises(lane.ReleaseError):
        lane.ensure_tag(repo, "v0.12.0", next_head)
    with pytest.raises(lane.ReleaseError):
        lane.create_annotated_tag(repo, "v0.12.0", next_head)
    assert _tag_entry(lane.remote_tag_listing(repo), "v0.12.0").commit_sha == head


def test_ensure_tag_refuses_remote_tag_pointing_at_a_different_commit(tmp_path):
    repo, origin = _git_repo(tmp_path)
    lane.ensure_tag(repo, "v0.12.0", lane.head_commit(repo))
    other = _clone(tmp_path, origin)
    (other / "other.txt").write_text("other\n", encoding="utf-8")
    _git(other, "add", "other.txt")
    _git(other, "commit", "-m", "other")
    other_head = lane.head_commit(other)
    with pytest.raises(lane.ReleaseError):
        lane.ensure_tag(other, "v0.12.0", other_head)
    assert _tag_entry(lane.remote_tag_listing(other), "v0.12.0").commit_sha != other_head


def test_push_tag_treats_remote_acceptance_of_same_commit_as_recovered(tmp_path):
    repo, origin = _git_repo(tmp_path)
    head = lane.head_commit(repo)
    lane.create_annotated_tag(repo, "v0.12.0", head)
    other = _clone(tmp_path, origin)
    _git(other, "tag", "v0.12.0", head)
    _git(other, "push", "origin", "refs/tags/v0.12.0:refs/tags/v0.12.0")
    assert _tag_entry(lane.remote_tag_listing(repo), "v0.12.0").commit_sha == head
    assert lane.push_tag(repo, "v0.12.0", event_sha=head) is True


def test_push_tag_rejects_remote_target_on_another_commit(tmp_path):
    repo, origin = _git_repo(tmp_path)
    head = lane.head_commit(repo)
    lane.create_annotated_tag(repo, "v0.12.1", head)
    other = _clone(tmp_path, origin)
    (other / "other.txt").write_text("other\n", encoding="utf-8")
    _git(other, "add", "other.txt")
    _git(other, "commit", "-m", "other")
    other_head = lane.head_commit(other)
    _git(other, "tag", "v0.12.1", other_head)
    _git(other, "push", "origin", "refs/tags/v0.12.1:refs/tags/v0.12.1")
    with pytest.raises(lane.ReleaseError):
        lane.push_tag(repo, "v0.12.1", event_sha=head)
    assert _tag_entry(lane.remote_tag_listing(repo), "v0.12.1").commit_sha == other_head

# ---------------------------------------------------------------------------
# CLI entry points (real subprocesses) and release-plan orchestration
# ---------------------------------------------------------------------------


def _run_lane_cli(cwd, *args):
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, str(TOOLS / "release_lane.py"), *map(str, args)],
        cwd=cwd, env=env, capture_output=True, text=True, check=False,
    )


def _github_outputs(path):
    text = Path(path).read_text(encoding="utf-8")
    outputs = {}
    for line in text.splitlines():
        key, separator, value = line.partition("=")
        assert separator == "=" and key and key not in outputs, line
        outputs[key] = value
    assert text.endswith("\n") and text.count("\n") == len(outputs), text
    return outputs


def test_cli_decide_main_create_recovery_and_failure_leave_no_partial_outputs(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _write_manifests(root)
    lower = _tag_lines("v0.11.1", object_sha=TAG_OBJECT, peeled=SHA_A)
    higher = _tag_lines(f"v{NEXT_VERSION}", object_sha=SHA_C)
    tags = tmp_path / "tags.remote"
    tags.write_text(lower, encoding="utf-8")
    decision_file = tmp_path / "decision.json"
    github_output = tmp_path / "github-output.txt"
    result = _run_lane_cli(
        tmp_path, "decide", "--root", root, "--event-sha", SHA_B,
        "--tags-file", tags, "--output", decision_file, "--github-output", github_output,
    )
    assert result.returncode == 0, result.stderr
    decision = json.loads(decision_file.read_text(encoding="utf-8"))
    assert decision == {
        "mode": "main", "decision": "create", "action": "create-tag", "version": VERSION,
        "tag": f"v{VERSION}", "event_sha": SHA_B, "max_tag": "v0.11.1", "tag_commit": None,
        "reason": decision["reason"],
    }
    assert _github_outputs(github_output) == {
        "decision": "create", "action": "create-tag", "version": VERSION,
        "tag": f"v{VERSION}", "event_sha": SHA_B, "max_tag": "v0.11.1",
    }
    # A pushed tag never selects an alternate workflow mode: only a main event
    # can create or recover. Existing candidate tags authorize asset recovery
    # even when a later stable tag already exists, but never registry publish.
    tags.write_text(
        lower
        + _tag_lines(f"v{VERSION}", object_sha=TAG_OBJECT_2, peeled=SHA_B)
        + higher,
        encoding="utf-8",
    )
    recovery_file = tmp_path / "decision-recovery.json"
    recovery_output = tmp_path / "github-output-recovery.txt"
    result = _run_lane_cli(
        tmp_path, "decide", "--root", root, "--event-sha", SHA_B,
        "--tags-file", tags, "--output", recovery_file, "--github-output", recovery_output,
    )
    assert result.returncode == 0, result.stderr
    recovery = json.loads(recovery_file.read_text(encoding="utf-8"))
    assert recovery == {
        "mode": "main", "decision": "recovery", "action": "reuse-tag", "version": VERSION,
        "tag": f"v{VERSION}", "event_sha": SHA_B, "max_tag": f"v{NEXT_VERSION}", "tag_commit": SHA_B,
        "reason": recovery["reason"],
    }
    assert "release asset recovery" in recovery["reason"]
    assert _github_outputs(recovery_output) == {
        "decision": "recovery", "action": "reuse-tag", "version": VERSION,
        "tag": f"v{VERSION}", "event_sha": SHA_B, "max_tag": f"v{NEXT_VERSION}",
    }
    failures = [
        ("stale-without-candidate", SHA_A, lower + higher, "stale version"),
        ("wrong-commit-lightweight", SHA_B, lower + _tag_lines(f"v{VERSION}", object_sha=SHA_A) + higher, "not the event commit"),
        ("wrong-commit-annotated", SHA_B, lower + _tag_lines(f"v{VERSION}", object_sha=TAG_OBJECT_2, peeled=SHA_A) + higher, "not the event commit"),
    ]
    for label, event_sha, listing, expected_error in failures:
        case_tags = tmp_path / f"tags-{label}.remote"
        case_tags.write_text(listing, encoding="utf-8")
        out = tmp_path / f"{label}.json"
        gh = tmp_path / f"{label}.outputs"
        result = _run_lane_cli(
            tmp_path, "decide", "--root", root, "--event-sha", event_sha,
            "--tags-file", case_tags, "--output", out, "--github-output", gh,
        )
        assert result.returncode == 2, (label, result.stdout)
        assert result.stderr.startswith("release_lane: error: "), (label, result.stderr)
        assert expected_error in result.stderr, (label, result.stderr)
        assert not out.exists() and not gh.exists(), label
    for label, extra in (
        ("mode-tag", ["--mode", "tag"]),
        ("event-tag", ["--event-tag", f"v{VERSION}"]),
    ):
        out = tmp_path / f"{label}.json"
        gh = tmp_path / f"{label}.outputs"
        result = _run_lane_cli(
            tmp_path, "decide", "--root", root, "--event-sha", SHA_B,
            "--tags-file", tags, "--output", out, "--github-output", gh, *extra,
        )
        assert result.returncode == 2
        assert result.stderr.startswith("usage: release_lane.py")
        assert "release_lane.py: error: unrecognized arguments:" in result.stderr
        assert " ".join(extra) in result.stderr
        assert not out.exists() and not gh.exists(), label
    assert not (tmp_path / "fail-gh-0.txt").exists()


def test_cli_notes_extracts_one_version_and_fails_without_writing(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _write_manifests(root)
    (root / "CHANGELOG.md").write_text(
        "# Changelog\n\n## v0.12.0: heading\n\nFirst paragraph.\n\n- bullet one\n- bullet two\n\n## v0.11.1: old\n\nold notes\n",
        encoding="utf-8",
    )
    out = tmp_path / "notes.md"
    result = _run_lane_cli(tmp_path, "notes", "--root", root, "--version", "0.12.0", "--out", out)
    assert result.returncode == 0, result.stderr
    assert out.read_text(encoding="utf-8") == "First paragraph.\n\n- bullet one\n- bullet two\n"
    missing = tmp_path / "missing-notes.md"
    result = _run_lane_cli(tmp_path, "notes", "--root", root, "--version", "0.11.1", "--out", missing)
    assert result.returncode == 0, result.stderr
    assert missing.read_text(encoding="utf-8") == "old notes\n"
    absent = tmp_path / "absent-notes.md"
    result = _run_lane_cli(tmp_path, "notes", "--root", root, "--version", "9.9.9", "--out", absent)
    assert result.returncode == 2 and "release_lane: error: " in result.stderr
    assert not absent.exists()
    (root / "CHANGELOG.md").write_text("# Changelog\n\n## v0.12.0: heading\n\n## v0.12.0: heading\n", encoding="utf-8")
    duplicate = tmp_path / "duplicate-notes.md"
    result = _run_lane_cli(tmp_path, "notes", "--root", root, "--version", "0.12.0", "--out", duplicate)
    assert result.returncode == 2 and "release_lane: error: " in result.stderr
    assert not duplicate.exists()


def test_cli_verify_head_and_ensure_tag_against_a_real_remote(tmp_path):
    repo, origin = _git_repo(tmp_path)
    head = lane.head_commit(repo)
    ok = _run_lane_cli(tmp_path, "verify-head", "--root", repo, "--event-sha", head)
    assert ok.returncode == 0 and head in ok.stdout, ok.stderr
    bad = _run_lane_cli(tmp_path, "verify-head", "--root", repo, "--event-sha", SHA_B)
    assert bad.returncode == 2 and "release_lane: error: " in bad.stderr
    refused = _run_lane_cli(tmp_path, "ensure-tag", "--root", repo, "--tag", "v0.12.0", "--event-sha", SHA_B, "--remote", "origin")
    assert refused.returncode == 2 and "release_lane: error: " in refused.stderr
    assert not lane.remote_tag_listing(repo).strip()
    created = _run_lane_cli(tmp_path, "ensure-tag", "--root", repo, "--tag", "v0.12.0", "--event-sha", head, "--remote", "origin")
    assert created.returncode == 0, created.stderr
    remote = _tag_entry(lane.remote_tag_listing(repo), "v0.12.0")
    assert remote.commit_sha == head and remote.peeled_sha == head
    assert _git(origin, "cat-file", "-t", "refs/tags/v0.12.0").stdout.strip() == "tag"
    reused = _run_lane_cli(tmp_path, "ensure-tag", "--root", repo, "--tag", "v0.12.0", "--event-sha", head, "--remote", "origin")
    assert reused.returncode == 0, reused.stderr
    assert _git(repo, "rev-parse", "refs/tags/v0.12.0").stdout.strip() == remote.object_sha


def _fresh_release_tags(tmp_path: Path, *, older_recovery: bool = False) -> Path:
    tags = tmp_path / ("tags.older.remote" if older_recovery else "tags.latest.remote")
    listing = _tag_lines(f"v{VERSION}", object_sha=TAG_OBJECT, peeled=SHA_A)
    if older_recovery:
        listing += _tag_lines(f"v{NEXT_VERSION}", object_sha=TAG_OBJECT_2, peeled=SHA_B)
    tags.write_text(listing, encoding="utf-8")
    return tags


def test_cli_release_plan_requires_a_github_token_before_network(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    tag = f"v{VERSION}"
    def forbidden(*_args, **_kwargs):
        raise AssertionError("network must not be reached without a token")
    monkeypatch.setattr(lane, "fetch_github_release", forbidden)
    dist = tmp_path / "dist"
    dist.mkdir()
    _pypi_artifacts(dist)
    out = tmp_path / "plan"
    tags = _fresh_release_tags(tmp_path)
    assert lane.main(["release-plan", "--tag", tag, "--dist", str(dist), "--tags-file", str(tags), "--repository", REPOSITORY, "--out-dir", str(out)]) == 2
    assert "GH_TOKEN" in capsys.readouterr().err
    assert not out.exists()


def test_cli_release_plan_absent_and_partial_fail_closed(tmp_path, monkeypatch, capsys):
    dist = tmp_path / "dist"
    dist.mkdir()
    artifacts = _pypi_artifacts(dist)
    names = sorted(artifacts)
    calls = []
    tag = f"v{VERSION}"
    tags = _fresh_release_tags(tmp_path)
    def absent(tag, *, token, repository, api_base):
        calls.append((tag, token, repository, api_base))
        return None
    monkeypatch.setenv("GH_TOKEN", FAKE_TOKEN)
    monkeypatch.setenv("GITHUB_TOKEN", "ignored-fallback-token")
    monkeypatch.setattr(lane, "fetch_github_release", absent)
    out = tmp_path / "plan"
    gh = tmp_path / "gh-out.txt"
    assert lane.main(["release-plan", "--tag", tag, "--dist", str(dist), "--tags-file", str(tags), "--repository", REPOSITORY, "--out-dir", str(out), "--github-output", str(gh)]) == 0
    assert calls == [(tag, FAKE_TOKEN, REPOSITORY, lane.GITHUB_API_BASE)]
    assert (out / "missing.txt").read_text(encoding="utf-8") == "".join(name + "\n" for name in names)
    assert _github_outputs(gh) == {"state": "absent", "complete": "false", "missing_count": "2", "make_latest": "true"}
    capsys.readouterr()
    first = names[0]
    partial_payload = _release_payload(
        tag, artifacts,
        assets=[{"name": first, "size": artifacts[first].size, "digest": artifacts[first].digest()}],
    )
    monkeypatch.setattr(lane, "fetch_github_release", lambda *a, **k: partial_payload)
    partial_out = tmp_path / "plan-partial"
    partial_gh = tmp_path / "gh-partial.txt"
    assert lane.main(["release-plan", "--tag", tag, "--dist", str(dist), "--tags-file", str(tags), "--repository", REPOSITORY, "--out-dir", str(partial_out), "--github-output", str(partial_gh)]) == 0
    assert (partial_out / "missing.txt").read_text(encoding="utf-8") == names[1] + "\n"
    assert _github_outputs(partial_gh) == {"state": "exists", "complete": "false", "missing_count": "1", "make_latest": "true"}
    capsys.readouterr()
    required_out = tmp_path / "plan-required"
    required_gh = tmp_path / "gh-required.txt"
    assert lane.main(["release-plan", "--tag", tag, "--dist", str(dist), "--tags-file", str(tags), "--repository", REPOSITORY, "--out-dir", str(required_out), "--require-complete", "--github-output", str(required_gh)]) == 2
    assert "release_lane: error: " in capsys.readouterr().err
    assert not (required_out / "missing.txt").exists() and not required_gh.exists()


def test_cli_release_plan_complete_has_empty_missing_list_and_fallback_env(tmp_path, monkeypatch, capsys):
    dist = tmp_path / "dist"
    dist.mkdir()
    artifacts = _pypi_artifacts(dist)
    seen_tokens = []
    tag = f"v{VERSION}"
    tags = _fresh_release_tags(tmp_path)
    def complete(tag, *, token, repository, api_base):
        seen_tokens.append(token)
        return _release_payload(tag, artifacts)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.setenv("GITHUB_TOKEN", "fallback-test-token")
    monkeypatch.setattr(lane, "fetch_github_release", complete)
    out = tmp_path / "plan-final"
    gh = tmp_path / "gh-final.txt"
    assert lane.main(["release-plan", "--tag", tag, "--dist", str(dist), "--tags-file", str(tags), "--repository", REPOSITORY, "--out-dir", str(out), "--require-complete", "--github-output", str(gh)]) == 0
    assert seen_tokens == ["fallback-test-token"]
    assert (out / "missing.txt").read_text(encoding="utf-8") == ""
    assert _github_outputs(gh) == {"state": "exists", "complete": "true", "missing_count": "0", "make_latest": "true"}
    capsys.readouterr()


# ---------------------------------------------------------------------------
# Auto-bump version helper and documentation contract
# ---------------------------------------------------------------------------


def _load_auto_bump():
    spec = importlib.util.spec_from_file_location("auto_bump_under_test", TOOLS / "auto-bump.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("current,expected", [("0.0.0", "0.0.1"), ("0.11.1", "0.11.2"), ("1.2.9", "1.2.10"), ("9.99.99", "9.99.100")])
def test_auto_bump_next_patch_version(current, expected):
    assert _load_auto_bump().next_patch_version(current) == expected


@pytest.mark.parametrize("current", ["", "1", "1.2", "1.2.x", "1.2.3.4", "v1.2.3", " 1.2.3"])
def test_auto_bump_next_patch_version_rejects_non_stable_shape(current):
    with pytest.raises(ValueError):
        _load_auto_bump().next_patch_version(current)


def test_auto_bump_no_longer_claims_to_tag_and_points_to_automatic_release():
    text = (TOOLS / "auto-bump.py").read_text(encoding="utf-8")
    assert "This script never merges the PR and never creates a tag." in text
    assert "triggers the automatic release lane" in text
    assert "the merge triggers the automatic release lane" in text
    assert "then tag v" not in text.lower()
# ---------------------------------------------------------------------------
# Workflow contract tests using a small stdlib-only YAML subset reader
# ---------------------------------------------------------------------------


def _parse_yaml_scalar(value):
    value = value.strip()
    if value.startswith("\""):
        if len(value) < 2 or not value.endswith("\""):
            raise ValueError("unterminated double-quoted scalar: " + value)
        return json.loads(value)
    if value.startswith("'"):
        if len(value) < 2 or not value.endswith("'"):
            raise ValueError("unterminated single-quoted scalar: " + value)
        return value[1:-1].replace("''", "'")
    if value in ("true", "false"):
        return value == "true"
    if value in ("null", "~"):
        return None
    if value.startswith("["):
        if not value.endswith("]"):
            raise ValueError("unterminated flow sequence: " + value)
        inner = value[1:-1].strip()
        if not inner:
            return []
        items, buf, quote = [], "", None
        for char in inner:
            if quote is not None:
                buf += char
                if char == quote:
                    quote = None
            elif char in "\"'":
                quote = char
                buf += char
            elif char == ",":
                items.append(buf.strip())
                buf = ""
            else:
                buf += char
        if quote is not None:
            raise ValueError("unterminated quote in flow sequence: " + value)
        items.append(buf.strip())
        return [_parse_yaml_scalar(item) for item in items]
    if re.fullmatch(r"[+-]?[0-9]+", value):
        return int(value)
    return value


class _MiniYaml:
    """Read the mappings, block sequences and literal blocks used by workflows."""

    def __init__(self, text: str):
        self.lines = text.splitlines()
        self.pos = 0

    def _peek(self):
        while self.pos < len(self.lines):
            raw = self.lines[self.pos]
            stripped = raw.strip()
            if stripped and not raw.lstrip().startswith("#"):
                indent = len(raw) - len(raw.lstrip(" "))
                if raw[indent:].startswith("\t"):
                    raise ValueError("tab indentation at line " + str(self.pos + 1))
                return indent, stripped, raw
            self.pos += 1
        return None

    def parse(self):
        first = self._peek()
        if first is None:
            return None
        value = self._block(first[0])
        if self._peek() is not None:
            raise ValueError("unexpected trailing YAML at line " + str(self.pos + 1))
        return value

    def _block(self, indent):
        first = self._peek()
        if first is None or first[0] != indent:
            raise ValueError("invalid YAML block at line " + str(self.pos + 1))
        if first[1].startswith("- ") or first[1] == "-":
            return self._sequence(indent)
        return self._mapping(indent)

    def _mapping(self, indent):
        result = {}
        while True:
            current = self._peek()
            if current is None or current[0] < indent:
                break
            if current[0] > indent:
                raise ValueError("unexpected indentation at line " + str(self.pos + 1))
            stripped = current[1]
            if stripped.startswith("- ") or stripped == "-":
                break
            if ":" not in stripped:
                raise ValueError("expected mapping at line " + str(self.pos + 1) + ": " + stripped)
            key, _separator, rest = stripped.partition(":")
            key, rest = key.strip(), rest.strip()
            if not key or any(char.isspace() for char in key):
                raise ValueError("invalid mapping key at line " + str(self.pos + 1))
            if key in result:
                raise ValueError("duplicate mapping key: " + key)
            self.pos += 1
            if rest in ("|", "|-", ">", ">-"):
                result[key] = self._block_scalar(indent, rest)
            elif rest == "":
                following = self._peek()
                if following is None or following[0] <= indent:
                    result[key] = None
                else:
                    result[key] = self._block(following[0])
            else:
                result[key] = _parse_yaml_scalar(rest)
        return result

    def _sequence(self, indent):
        result = []
        while True:
            current = self._peek()
            if current is None or current[0] < indent:
                break
            if current[0] > indent:
                raise ValueError("unexpected sequence indentation at line " + str(self.pos + 1))
            stripped = current[1]
            if not (stripped.startswith("- ") or stripped == "-"):
                break
            rest = stripped[1:].strip()
            self.pos += 1
            if not rest:
                following = self._peek()
                if following is None or following[0] <= indent:
                    result.append(None)
                else:
                    result.append(self._block(following[0]))
                continue
            inline = re.match(r"^([A-Za-z0-9_.-]+):(?:\s+(.*))?$", rest)
            if inline is None:
                result.append(_parse_yaml_scalar(rest))
                continue
            key, value = inline.group(1), (inline.group(2) or "").strip()
            if not value:
                raise ValueError("unsupported empty inline mapping value at line " + str(self.pos))
            if value in ("|", "|-", ">", ">-"):
                raise ValueError("unsupported inline block scalar at line " + str(self.pos))
            item = {key: _parse_yaml_scalar(value)}
            following = self._peek()
            if following is not None and following[0] > indent:
                more = self._mapping(following[0])
                if set(item) & set(more):
                    raise ValueError("duplicate inline mapping key at line " + str(self.pos))
                item.update(more)
            result.append(item)
        return result

    def _block_scalar(self, parent_indent, style):
        raw_lines = []
        while self.pos < len(self.lines):
            raw = self.lines[self.pos]
            if not raw.strip():
                raw_lines.append(raw)
                self.pos += 1
                continue
            indent = len(raw) - len(raw.lstrip(" "))
            if indent <= parent_indent:
                break
            raw_lines.append(raw)
            self.pos += 1
        nonblank = [raw for raw in raw_lines if raw.strip()]
        if not nonblank:
            return ""
        common = min(len(raw) - len(raw.lstrip(" ")) for raw in nonblank)
        rendered = [raw[common:] if raw.strip() else "" for raw in raw_lines]
        while rendered and not rendered[-1].strip():
            rendered.pop()
        if style in (">", ">-"):
            text = " ".join(part.strip() for part in rendered if part.strip())
            return text if style == ">-" else (text + "\n" if text else "")
        text = "\n".join(rendered)
        return text if style == "|-" else text + "\n"


def _load_workflow(filename):
    path = ROOT / ".github" / "workflows" / filename
    data = _MiniYaml(path.read_text(encoding="utf-8")).parse()
    assert isinstance(data, dict), filename
    return data


def _named_steps(job):
    steps = job["steps"]
    assert all(isinstance(step, dict) for step in steps)
    names = [step.get("name") for step in steps]
    assert all(isinstance(name, str) and name for name in names), names
    assert len(names) == len(set(names)), names
    return steps, {step["name"]: step for step in steps}, names


def test_release_workflow_triggers_every_main_merge_and_remains_serial():
    workflow = _load_workflow("release.yml")
    assert workflow["name"] == "release"
    # Only merged main commits trigger this write/OIDC lane. A v* tag push can
    # name an unmerged commit, so it must not be a trigger or select a mode.
    assert workflow["on"] == {"push": {"branches": ["main"]}}
    assert "tags" not in workflow["on"]["push"]
    raw = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    for non_trigger in ("tags: [", "tags:\n", "--mode", "--event-tag", "REF_TYPE", "REF_NAME", "github.ref_type", "github.ref_name"):
        assert non_trigger not in raw, non_trigger
    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["concurrency"] == {"group": "release-lane", "cancel-in-progress": False, "queue": "max"}
    assert set(workflow["jobs"]) == {"release", "publish-pypi", "publish-npm"}
    # Queue truth: 100 pending maximum; excess is canceled, and pending order
    # is FIFO by when a run started waiting, not dispatch order or a promise.
    assert "allows up to 100 pending runs in this concurrency group" in raw
    assert "additional runs are canceled" in raw
    assert "processed FIFO by when they started waiting, not by dispatch order" in raw
    assert "ordering of pending runs is not guaranteed" in raw
    for inaccurate in (
        "shared across all refs and commits",
        "drops older",
        "retains up to 100 pending runs in FIFO order",
        "FIFO by dispatch order",
    ):
        assert inaccurate not in raw, inaccurate
    assert "publishes the tag it creates in the same run" in raw
    assert "not atomic with the registry" in raw and "Tags never move" in raw


def test_release_job_verifies_builds_and_binds_outputs_before_tagging():
    workflow = _load_workflow("release.yml")
    job = workflow["jobs"]["release"]
    assert job["runs-on"] == "ubuntu-latest"
    assert job["permissions"] == {"contents": "write"}
    assert job["outputs"] == {
        key: "${{ steps.decide.outputs." + key + " }}"
        for key in ("version", "tag", "event_sha", "decision")
    }
    steps, by_name, names = _named_steps(job)
    assert by_name["Check out with the vendored tree"]["uses"] == "actions/checkout@v4"
    assert by_name["Check out with the vendored tree"]["with"] == {"submodules": "recursive", "fetch-depth": 0}
    assert by_name["Use Python 3.12"]["with"] == {"python-version": "3.12"}
    assert by_name["Use Node 24"]["with"] == {"node-version": "24"}
    decide = by_name["Decide the release from manifests and remote tags"]
    assert decide["id"] == "decide"
    assert "env" not in decide
    assert "git ls-remote --tags origin > \"$RUNNER_TEMP/tags.remote\"" in decide["run"]
    assert "EVENT_SHA=\"$(git rev-parse --verify 'HEAD^{commit}')\"" in decide["run"]
    assert (
        "python tools/release_lane.py decide --root . --event-sha \"$EVENT_SHA\" "
        "--tags-file \"$RUNNER_TEMP/tags.remote\" --output \"$RUNNER_TEMP/release-decision.json\" "
        "--github-output \"$GITHUB_OUTPUT\""
    ) in decide["run"]
    assert "GITHUB_SHA" not in decide["run"]
    notes = by_name["Extract and validate the CHANGELOG release notes"]
    assert notes["env"] == {"VERSION": "${{ steps.decide.outputs.version }}"}
    assert "notes --root . --version \"$VERSION\" --out \"$RUNNER_TEMP/release-notes.md\"" in notes["run"]


def test_release_job_runs_checks_and_registry_preflights_before_creating_a_tag():
    workflow = _load_workflow("release.yml")
    job = workflow["jobs"]["release"]
    steps, by_name, names = _named_steps(job)
    index = {name: position for position, name in enumerate(names)}
    assert "PYTHONPATH=python/src python -m pytest python/tests -q" in by_name["Contract tests"]["run"]
    assert "node --test adapters/dsh/test/*.test.js" in by_name["Bridge tests"]["run"]
    assert "tools/check-vendor-pin.sh" in by_name["Vendor pin invariant"]["run"]
    assert "python -m build python --outdir dist" in by_name["Build the distribution"]["run"]
    recheck = by_name["Revalidate checkout and tag state after the build"]
    assert recheck["env"] == {"EVENT_SHA": "${{ steps.decide.outputs.event_sha }}"}
    for fragment in (
        "verify-head --root . --event-sha \"$EVENT_SHA\"",
        "git ls-remote --tags origin > \"$RUNNER_TEMP/tags.recheck\"",
        "decide --root . --event-sha \"$EVENT_SHA\" --tags-file \"$RUNNER_TEMP/tags.recheck\" --output \"$RUNNER_TEMP/release-decision.recheck.json\"",
        "compare-decisions \"$RUNNER_TEMP/release-decision.json\" \"$RUNNER_TEMP/release-decision.recheck.json\"",
    ):
        assert fragment in recheck["run"], fragment
    assert "--mode" not in recheck["run"] and "--event-tag" not in recheck["run"]
    pypi = by_name["Check PyPI availability before tagging"]
    assert pypi["env"] == {"VERSION": "${{ steps.decide.outputs.version }}"}
    assert "preflight-pypi --root . --version \"$VERSION\" --dist dist" in pypi["run"]
    npm = by_name["Check npm availability before tagging"]
    assert npm["env"] == {"VERSION": "${{ steps.decide.outputs.version }}"}
    assert "preflight-npm --version \"$VERSION\" --package-dir adapters/dsh" in npm["run"]
    tag = by_name["Create or verify the annotated release tag"]
    assert tag["env"] == {
        "TAG": "${{ steps.decide.outputs.tag }}",
        "EVENT_SHA": "${{ steps.decide.outputs.event_sha }}",
    }
    assert "ensure-tag --root . --tag \"$TAG\" --event-sha \"$EVENT_SHA\" --remote origin" in tag["run"]
    final = by_name["Confirm the final tag decision before release creation"]
    assert final["env"] == {
        "EVENT_SHA": "${{ steps.decide.outputs.event_sha }}",
        "VERSION": "${{ steps.decide.outputs.version }}",
        "TAG": "${{ steps.decide.outputs.tag }}",
    }
    assert "git ls-remote --tags origin > \"$RUNNER_TEMP/tags.final\"" in final["run"]
    assert "decide --root . --event-sha \"$EVENT_SHA\" --tags-file \"$RUNNER_TEMP/tags.final\" --output \"$RUNNER_TEMP/release-decision.final.json\"" in final["run"]
    assert "--mode" not in final["run"] and "--event-tag" not in final["run"]
    assert "verify-decision --file \"$RUNNER_TEMP/release-decision.final.json\" --expect-decision recovery --expect-version \"$VERSION\" --expect-tag \"$TAG\" --expect-event-sha \"$EVENT_SHA\"" in final["run"]
    ordered = [
        "Contract tests", "Bridge tests", "Vendor pin invariant", "Build the distribution",
        "Revalidate checkout and tag state after the build",
        "Check PyPI availability before tagging", "Check npm availability before tagging",
        "Create or verify the annotated release tag", "Confirm the final tag decision before release creation",
    ]
    assert [index[name] for name in ordered] == sorted(index[name] for name in ordered)
    assert "GitHub release" not in names[-1]
    for script in (step.get("run", "") for step in steps):
        assert not re.search(r"\bgit\s+tag\b", script), script
        assert not re.search(r"git\s+push", script), script


def test_release_job_publishes_only_missing_github_assets_without_clobbering():
    workflow = _load_workflow("release.yml")
    job = workflow["jobs"]["release"]
    _steps, by_name, _names = _named_steps(job)
    plan = by_name["Plan the GitHub release assets"]
    assert plan["id"] == "release-plan"
    assert plan["env"] == {"GH_TOKEN": "${{ github.token }}", "TAG": "${{ steps.decide.outputs.tag }}"}
    assert "git ls-remote --tags origin > \"$RUNNER_TEMP/tags.plan\"" in plan["run"]
    assert "release-plan --tag \"$TAG\" --dist dist --tags-file \"$RUNNER_TEMP/tags.plan\" --repository \"$GITHUB_REPOSITORY\" --out-dir \"$RUNNER_TEMP/release-plan\" --github-output \"$GITHUB_OUTPUT\"" in plan["run"]
    assert "--require-complete" not in plan["run"]
    publish = by_name["Publish the GitHub release"]
    assert publish["env"] == {
        "GH_TOKEN": "${{ github.token }}",
        "TAG": "${{ steps.decide.outputs.tag }}",
        "RELEASE_STATE": "${{ steps.release-plan.outputs.state }}",
        "RELEASE_MAKE_LATEST": "${{ steps.release-plan.outputs.make_latest }}",
    }
    for fragment in (
        "case \"$RELEASE_MAKE_LATEST\" in",
        "true|false) ;;",
        "echo \"unexpected make_latest boolean: $RELEASE_MAKE_LATEST\" >&2; exit 1",
        "if [ \"$RELEASE_STATE\" = \"absent\" ]; then",
        "gh release create \"$TAG\" --verify-tag --latest=\"$RELEASE_MAKE_LATEST\" --title \"$TAG\" --notes-file \"$RUNNER_TEMP/release-notes.md\"",
        "elif [ \"$RELEASE_STATE\" != \"exists\" ]; then",
        "echo \"unexpected release state: $RELEASE_STATE\" >&2",
        "gh release upload \"$TAG\" \"dist/$name\"",
        "done < \"$RUNNER_TEMP/release-plan/missing.txt\"",
    ):
        assert fragment in publish["run"], fragment
    assert "--clobber" not in publish["run"]
    assert publish["run"].count("--latest=\"$RELEASE_MAKE_LATEST\"") == 1
    final = by_name["Verify the GitHub release is complete"]
    assert final["env"] == {"GH_TOKEN": "${{ github.token }}", "TAG": "${{ steps.decide.outputs.tag }}"}
    assert "git ls-remote --tags origin > \"$RUNNER_TEMP/tags.verify\"" in final["run"]
    assert "release-plan --tag \"$TAG\" --dist dist --tags-file \"$RUNNER_TEMP/tags.verify\" --repository \"$GITHUB_REPOSITORY\" --out-dir \"$RUNNER_TEMP/release-plan-final\" --require-complete" in final["run"]
    artifact = by_name["Keep the distribution for the publish jobs"]
    assert artifact["uses"] == "actions/upload-artifact@v4"
    # A rerun of an already-published commit replaces its own artifact instead
    # of failing on upload-artifact's immutable default when re-emitting dist.
    assert artifact["with"] == {"name": "dist", "path": "dist/", "if-no-files-found": "error", "overwrite": True}
    raw = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    for forbidden in ("--clobber", "--target", "--force", "secrets.", "stub notes"):
        assert forbidden not in raw, forbidden


def test_release_workflow_publishes_pypi_with_oidc_and_exact_artifact_reconciliation():
    workflow = _load_workflow("release.yml")
    job = workflow["jobs"]["publish-pypi"]
    assert job["needs"] == "release"
    assert job["if"] == "vars.PYPI_PUBLISH == 'true'"
    assert job["environment"] == "pypi"
    assert job["permissions"] == {"contents": "read", "id-token": "write"}
    _steps, by_name, names = _named_steps(job)
    checkout = by_name["Check out the release tooling at the released commit"]
    assert checkout["uses"] == "actions/checkout@v4"
    assert checkout["with"] == {"ref": "${{ needs.release.outputs.event_sha }}"}
    download = by_name["Download the distribution"]
    assert download["uses"] == "actions/download-artifact@v4"
    assert download["with"] == {"name": "dist", "path": "dist"}
    preflight = by_name["Check whether PyPI already has this exact version"]
    assert preflight["id"] == "pypi-preflight"
    assert preflight["env"] == {"VERSION": "${{ needs.release.outputs.version }}"}
    assert "preflight-pypi --version \"$VERSION\" --dist dist --github-output \"$GITHUB_OUTPUT\"" in preflight["run"]
    stage = by_name["Stage a disposable copy of the distribution for PyPI"]
    assert stage["run"] == (
        "set -euo pipefail\n"
        "# The PyPI publisher writes attestation sidecars beside its upload files.\n"
        "# Upload from a fresh copy so post-publish verification still scans pristine dist.\n"
        "test ! -e pypi-upload\n"
        "mkdir pypi-upload\n"
        "cp -R -- dist/. pypi-upload/\n"
    )
    publish = by_name["Publish to PyPI"]
    assert publish == {
        "name": "Publish to PyPI",
        "if": "steps.pypi-preflight.outputs.state == 'absent'",
        "uses": "pypa/gh-action-pypi-publish@release/v1",
        "with": {"packages-dir": "pypi-upload/"},
    }
    guard = by_name["Refuse an old PyPI publish after a newer stable release"]
    assert guard["env"] == {
        "VERSION": "${{ needs.release.outputs.version }}",
        "EVENT_SHA": "${{ needs.release.outputs.event_sha }}",
    }
    for fragment in (
        "verify-head --root . --event-sha \"$EVENT_SHA\"",
        "git ls-remote --tags origin > \"$RUNNER_TEMP/publish-tags.remote\"",
        "check-publish-order --root . --version \"$VERSION\" --event-sha \"$EVENT_SHA\" --tags-file \"$RUNNER_TEMP/publish-tags.remote\"",
    ):
        assert fragment in guard["run"], fragment
    verify = by_name["Verify PyPI now serves the built artifacts"]
    assert verify["env"] == {"VERSION": "${{ needs.release.outputs.version }}"}
    # Post-publish readback uses the bounded 10-minute exponential defaults.
    assert verify["run"].endswith("preflight-pypi --version \"$VERSION\" --dist dist --require-present\n")
    assert "pypi-upload" not in verify["run"]
    for obsolete in ("--attempts", "--delay", "--wait-timeout", "--initial-delay", "--max-delay", "--max-attempts"):
        assert obsolete not in verify["run"]
    assert names.index(guard["name"]) < names.index(preflight["name"]) < names.index(stage["name"]) < names.index(publish["name"]) < names.index(verify["name"])
    assert "password" not in json.dumps(job) and "secrets." not in json.dumps(job)


def test_release_workflow_stages_pypi_upload_and_keeps_pristine_dist_verifiable(tmp_path: Path) -> None:
    """Run the exact staging shell block and simulate the publisher's sidecar.

    This executes the workflow's staging command locally with fixture artifacts;
    it does not run the GitHub Action or upload anything."""
    workflow = _load_workflow("release.yml")
    _steps, by_name, names = _named_steps(workflow["jobs"]["publish-pypi"])
    download = by_name["Download the distribution"]
    preflight = by_name["Check whether PyPI already has this exact version"]
    stage = by_name["Stage a disposable copy of the distribution for PyPI"]
    publish = by_name["Publish to PyPI"]
    verify = by_name["Verify PyPI now serves the built artifacts"]
    assert (
        names.index(download["name"])
        < names.index(preflight["name"])
        < names.index(stage["name"])
        < names.index(publish["name"])
        < names.index(verify["name"])
    )
    assert publish["with"] == {"packages-dir": "pypi-upload/"}
    assert "--dist dist --require-present" in verify["run"]
    bash = shutil.which("bash")
    assert bash is not None, "the release workflow's staging shell requires bash"

    fresh = tmp_path / "fresh"
    fresh.mkdir()
    dist, files = _make_dist(fresh)
    staged = subprocess.run([bash, "-c", stage["run"]], cwd=fresh, capture_output=True, text=True)
    assert staged.returncode == 0, staged.stderr
    upload = fresh / "pypi-upload"
    assert {path.name: path.read_bytes() for path in upload.iterdir()} == files

    # Simulate the publisher writing its local attestation beside the staged files.
    sidecar = upload / (next(iter(files)) + ".publish.attestation")
    sidecar.write_text("attestation", encoding="utf-8")
    assert {path.name: path.read_bytes() for path in dist.iterdir()} == files
    pristine = lane.local_artifacts(dist)
    assert {name: artifact.sha256 for name, artifact in pristine.items()} == {
        name: hashlib.sha256(data).hexdigest() for name, data in files.items()
    }
    staged_artifacts = lane.local_artifacts(upload)
    assert sidecar.name in staged_artifacts

    def unexpected_http(*_args: Any) -> lane.HttpResponse:
        pytest.fail("PyPI preflight must reject the sidecar before making an HTTP request")

    with pytest.raises(lane.ReleaseError, match="unexpected distribution artifact for PyPI"):
        lane.plan_pypi(VERSION, staged_artifacts, http_get_fn=unexpected_http)

    stale = tmp_path / "stale"
    stale.mkdir()
    _make_dist(stale)
    stale_upload = stale / "pypi-upload"
    stale_upload.mkdir()
    (stale_upload / "stale-copy.whl").write_bytes(b"stale")
    reused = subprocess.run([bash, "-c", stage["run"]], cwd=stale, capture_output=True, text=True)
    assert reused.returncode != 0
    assert {path.name: path.read_bytes() for path in stale_upload.iterdir()} == {
        "stale-copy.whl": b"stale"
    }


def test_release_workflow_publishes_npm_with_trusted_provenance_and_integrity_readback():
    workflow = _load_workflow("release.yml")
    job = workflow["jobs"]["publish-npm"]
    assert job["needs"] == "release"
    assert job["if"] == "vars.NPM_PUBLISH == 'true'"
    assert job["environment"] == "npm"
    assert job["permissions"] == {"contents": "read", "id-token": "write"}
    _steps, by_name, names = _named_steps(job)
    checkout = by_name["Check out the bridge at the released commit"]
    assert checkout["uses"] == "actions/checkout@v4"
    assert checkout["with"] == {"ref": "${{ needs.release.outputs.event_sha }}"}
    node = by_name["Use Node 24 (npm 11 supports trusted publishing)"]
    assert node["uses"] == "actions/setup-node@v4"
    assert node["with"] == {"node-version": "24", "registry-url": "https://registry.npmjs.org"}
    preflight = by_name["Check whether npm already has this exact version"]
    assert preflight["id"] == "npm-preflight"
    assert preflight["env"] == {"VERSION": "${{ needs.release.outputs.version }}"}
    assert "preflight-npm --version \"$VERSION\" --package-dir adapters/dsh --github-output \"$GITHUB_OUTPUT\"" in preflight["run"]
    publish = by_name["Publish the bridge"]
    assert publish["if"] == "steps.npm-preflight.outputs.state == 'absent'"
    assert "cd adapters/dsh" in publish["run"]
    assert "npm publish --access public --provenance" in publish["run"]
    guard = by_name["Refuse an old npm publish after a newer stable release"]
    assert guard["env"] == {
        "VERSION": "${{ needs.release.outputs.version }}",
        "EVENT_SHA": "${{ needs.release.outputs.event_sha }}",
    }
    for fragment in (
        "verify-head --root . --event-sha \"$EVENT_SHA\"",
        "git ls-remote --tags origin > \"$RUNNER_TEMP/publish-tags.remote\"",
        "check-publish-order --root . --version \"$VERSION\" --event-sha \"$EVENT_SHA\" --tags-file \"$RUNNER_TEMP/publish-tags.remote\"",
    ):
        assert fragment in guard["run"], fragment
    verify = by_name["Verify npm now serves the packed tarball integrity"]
    assert verify["env"] == {"VERSION": "${{ needs.release.outputs.version }}"}
    # Post-publish readback retries the same exact tarball integrity for up to
    # ten minutes by default; no short fixed attempt window may be configured.
    assert verify["run"].endswith("preflight-npm --version \"$VERSION\" --package-dir adapters/dsh --require-present\n")
    for obsolete in ("--attempts", "--delay", "--wait-timeout", "--initial-delay", "--max-delay", "--max-attempts"):
        assert obsolete not in verify["run"]
    assert names.index(guard["name"]) < names.index(preflight["name"]) < names.index(publish["name"]) < names.index(verify["name"])
    dumped = json.dumps(job)
    for forbidden in ("NODE_AUTH_TOKEN", "NPM_TOKEN", "_authToken", "password", "secrets."):
        assert forbidden not in dumped, forbidden


def test_contract_workflow_keeps_pull_request_release_guard_early_and_complete():
    workflow = _load_workflow("contract.yml")
    assert workflow["name"] == "contract"
    assert workflow["on"]["push"]["branches"] == ["main"]
    assert "pull_request" in workflow["on"] and "workflow_dispatch" in workflow["on"]
    assert workflow["permissions"] == {"contents": "read"}
    job = workflow["jobs"]["contract"]
    assert job["name"] == "contract-and-pin"
    _steps, by_name, names = _named_steps(job)
    expected_baseline = {
        "Check out with the vendored tree", "Use Python 3.12", "Install upstream's pinned environment",
        "Use Node.js 24", "Contract tests", "Bridge tests", "Vendor pin invariant",
        "Replay the committed upstream corpus", "Pin the embedding model cache to the job's scratch space",
        "Warm and verify the embedding model", "Upstream suite, unmodified", "Doctor at the lowest tier",
    }
    assert expected_baseline <= set(names)
    guard = by_name["Release version and notes must be ready for the next stable tag"]
    assert guard["if"] == (
        "github.event_name == 'pull_request' || (github.event_name == 'workflow_dispatch' "
        "&& github.ref_type == 'branch' && github.ref != 'refs/heads/main')"
    )
    for fragment in (
        "set -euo pipefail",
        "git fetch --tags origin",
        "git ls-remote --tags origin > \"$RUNNER_TEMP/tags.remote\"",
        "python tools/release_lane.py check-pr --root . --tags-file \"$RUNNER_TEMP/tags.remote\"",
    ):
        assert fragment in guard["run"], fragment
    assert "github.event_name == 'push'" not in guard["if"]
    assert names.index(guard["name"]) < names.index("Install upstream's pinned environment")
    assert names.index(guard["name"]) < names.index("Contract tests")


# ---------------------------------------------------------------------------
# Registry publish-order guard and native npm install allowlist regressions
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("annotated", [True, False])
def test_publish_order_accepts_only_current_highest_tag_at_workflow_commit(tmp_path, annotated):
    _write_manifests(tmp_path)
    current = (
        _tag_lines(f"v{VERSION}", object_sha=TAG_OBJECT, peeled=SHA_A)
        if annotated
        else _tag_lines(f"v{VERSION}", object_sha=SHA_A)
    )
    tags = _tag_lines("v0.11.1", object_sha=SHA_C) + current
    order = lane.check_publish_order(tmp_path, tags, version=VERSION, event_sha=SHA_A)
    assert order.to_dict() == {
        "version": VERSION,
        "tag": f"v{VERSION}",
        "max_tag": f"v{VERSION}",
        "event_sha": SHA_A,
    }


def test_publish_order_refuses_an_old_run_after_a_higher_stable_tag_exists(tmp_path):
    _write_manifests(tmp_path)
    tags = (
        _tag_lines("v0.11.1", object_sha=SHA_C)
        + _tag_lines(f"v{VERSION}", object_sha=TAG_OBJECT, peeled=SHA_A)
        + _tag_lines(f"v{NEXT_VERSION}", object_sha=TAG_OBJECT_2, peeled=SHA_B)
    )
    with pytest.raises(lane.ReleaseError) as caught:
        lane.check_publish_order(tmp_path, tags, version=VERSION, event_sha=SHA_A)
    message = str(caught.value)
    assert f"refusing to publish v{VERSION} from an older workflow run" in message
    assert f"higher stable tag v{NEXT_VERSION} already exists" in message


def test_publish_order_refuses_wrong_commit_missing_tag_wrong_version_and_bad_sha(tmp_path):
    _write_manifests(tmp_path)
    current = _tag_lines(f"v{VERSION}", object_sha=TAG_OBJECT, peeled=SHA_A)
    with pytest.raises(lane.ReleaseError, match="not the workflow commit"):
        lane.check_publish_order(tmp_path, current, version=VERSION, event_sha=SHA_B)
    with pytest.raises(lane.ReleaseError, match="does not exist"):
        lane.check_publish_order(
            tmp_path, _tag_lines("v0.11.1", object_sha=SHA_C), version=VERSION, event_sha=SHA_A
        )
    with pytest.raises(lane.ReleaseError, match="does not match checked-out manifest version"):
        lane.check_publish_order(tmp_path, current, version=NEXT_VERSION, event_sha=SHA_A)
    with pytest.raises(lane.ReleaseError, match="full lowercase git object id"):
        lane.check_publish_order(tmp_path, current, version=VERSION, event_sha="main")
    with pytest.raises(lane.ReleaseError, match="strict stable"):
        lane.check_publish_order(tmp_path, current, version="v" + VERSION, event_sha=SHA_A)
    with pytest.raises(lane.ReleaseError, match="malformed version-like"):
        lane.check_publish_order(
            tmp_path, current + _tag_lines("v0.12.0-rc.1", object_sha=SHA_C), version=VERSION, event_sha=SHA_A
        )


def test_cli_publish_order_accepts_current_and_refuses_older_run(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _write_manifests(root)
    tags = tmp_path / "tags.remote"
    current = (
        _tag_lines("v0.11.1", object_sha=SHA_C)
        + _tag_lines(f"v{VERSION}", object_sha=TAG_OBJECT, peeled=SHA_A)
    )
    tags.write_text(current, encoding="utf-8")
    result = _run_lane_cli(
        tmp_path, "check-publish-order", "--root", root, "--version", VERSION,
        "--event-sha", SHA_A, "--tags-file", tags,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "version": VERSION, "tag": f"v{VERSION}", "max_tag": f"v{VERSION}", "event_sha": SHA_A,
    }
    tags.write_text(current + _tag_lines(f"v{NEXT_VERSION}", object_sha=SHA_B), encoding="utf-8")
    result = _run_lane_cli(
        tmp_path, "check-publish-order", "--root", root, "--version", VERSION,
        "--event-sha", SHA_A, "--tags-file", tags,
    )
    assert result.returncode == 2
    assert result.stdout == ""
    assert result.stderr.startswith("release_lane: error: refusing to publish")
    assert f"higher stable tag v{NEXT_VERSION} already exists" in result.stderr


def test_auto_bump_patch_uses_actual_manifest_version_and_strict_canonical_form():
    bump = _load_auto_bump()
    assert bump.VERSION_FILES == (
        "python/pyproject.toml",
        "python/src/pact_harness/__init__.py",
        "adapters/dsh/package.json",
    )
    assert bump.next_patch_version(VERSION) == NEXT_VERSION
    for manifest in bump.VERSION_FILES:
        text = (ROOT / manifest).read_text(encoding="utf-8")
        declared = (f'version = "{VERSION}"', f'__version__ = "{VERSION}"', f'"version": "{VERSION}"')
        assert any(line in text for line in declared), manifest
    assert f"## v{VERSION}:" in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    for malformed in ("01.2.3", "1.02.3", "1.2.03", "1.2.3\n", "+1.2.3", "-1.2.3", None, 123):
        with pytest.raises(ValueError, match="canonical X.Y.Z"):
            bump.next_patch_version(malformed)


def _workflow_run_commands():
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        document = _MiniYaml(path.read_text(encoding="utf-8")).parse()
        assert isinstance(document, dict) and isinstance(document.get("jobs"), dict), path.name
        for job_id, job in document["jobs"].items():
            if not isinstance(job, dict):
                continue
            for step in job.get("steps", []) or []:
                if isinstance(step, dict) and isinstance(step.get("run"), str):
                    yield path.name, job_id, step.get("name"), step["run"]


def test_every_workflow_dsh_global_install_uses_the_exact_native_allowlist():
    allowlist = "@deepseek-ai/dsh-subprocess-local,koffi,node-pty,protobufjs"
    dsh_installs = []
    pnpm_installs = []
    for filename, job_id, step_name, run in _workflow_run_commands():
        for line in run.splitlines():
            command = " ".join(line.split())
            if "npm install --global" in command and "@deepseek-ai/dsh@" in command:
                dsh_installs.append((filename, job_id, step_name))
                # The current-release lane is a matrix; every pinned lane must
                # keep installing the old baseline unchanged.
                expected = "@deepseek-ai/dsh@${{ matrix.dsh }}" if filename == "dsh-host-lane.yml" else "@deepseek-ai/dsh@0.2.2-rc.5"
                assert command == (
                    "npm install --global --allow-scripts=" + allowlist + " " + expected
                ), (filename, job_id, step_name, command)
            if command == "npm install --global pnpm@10":
                pnpm_installs.append((filename, job_id, step_name))
    assert [name for name, _job, _step in dsh_installs].count("model-nightly.yml") == 3
    assert len(dsh_installs) == 9
    assert {name for name, _job, _step in dsh_installs} == {
        "durability.yml", "dsh-host-lane.yml", "lifecycle-lane.yml", "memory-lane.yml",
        "model-nightly.yml", "p6-host-lane.yml", "state-contract.yml",
    }
    assert [name for name, _job, _step in pnpm_installs].count("model-nightly.yml") == 3
    assert len(pnpm_installs) == 9
    raw = (ROOT / ".github" / "workflows" / "model-nightly.yml").read_text(encoding="utf-8")
    assert raw.count("--allow-scripts=" + allowlist) == 3
    assert raw.count("run: npm install --global pnpm@10") == 3
    current = (ROOT / ".github" / "workflows" / "dsh-host-lane.yml").read_text(encoding="utf-8")
    assert current.count("--allow-scripts=" + allowlist) == 1
    assert current.count("run: npm install --global pnpm@10") == 1
    for version in ("0.3.0-rc.4", "0.3.0-rc.5", "0.4.0-alpha.1"):
        assert f'- "{version}"' in current, version
    manifest = json.loads((ROOT / "adapters" / "dsh" / "package.json").read_text(encoding="utf-8"))
    assert manifest["engines"]["dsh"] == ">=0.2.0"
    # Develop against the latest DSH RC: an upper cap or exact-prerelease
    # allowlist would reject newer hosts under includePrerelease.
    assert "<" not in manifest["engines"]["dsh"]
    assert "||" not in manifest["engines"]["dsh"]
    # The doctor step runs the vendor-pin check, which needs the pinned tag in
    # vendor/pact-plugin (git describe --tags --exact-match). Materialize that
    # history in the checkout itself rather than relying on a shallow submodule
    # clone to follow tags implicitly; keep the rest of the job's shape pinned.
    workflow = _load_workflow("dsh-host-lane.yml")
    job = workflow["jobs"]["dsh-host-lane"]
    steps, by_name, names = _named_steps(job)
    assert names == [
        "Check out with the vendored tree",
        "Use Node 24",
        "Use Python 3.12",
        "Install DSH",
        "Install pnpm",
        "Install the harness",
        "Drive the bootstrap ritual on ${{ matrix.dsh }}",
        "Doctor must report the agent's task tools ready",
        "Keep the run record",
    ]
    checkout = by_name["Check out with the vendored tree"]
    assert checkout["uses"] == "actions/checkout@v4"
    assert checkout["with"] == {"submodules": "recursive", "fetch-depth": 0}, checkout["with"]


# ---------------------------------------------------------------------------
# PR #65 remediation: total deadlines, redirect confinement and truthful flags
# ---------------------------------------------------------------------------


def test_retry_passes_only_remaining_monotonic_budget_into_each_check() -> None:
    virtual = _VirtualClock()
    seen: list[float] = []

    def recovering(remaining: float) -> lane.RegistryPlan:
        seen.append(remaining)
        if len(seen) == 1:
            virtual.now += 3.0
            raise lane.TransientRegistryError("first lookup had no files yet")
        virtual.now += 1.5
        return _verified_plan("PyPI")

    result = lane.run_registry_preflight(
        "PyPI", "pact-harness", recovering, require_present=True,
        policy=lane.RetryPolicy(timeout=10.0, initial_delay=2.0, max_delay=60.0, max_attempts=5),
        clock=virtual.clock, sleeper=virtual.sleep, logger=lambda _: None,
    )
    assert result.state == "verified"
    assert seen == [10.0, 5.0]  # after 3 seconds of work and a 2 second sleep
    assert virtual.sleeps == [2.0]
    assert virtual.now == 6.5


@pytest.mark.parametrize("returned_plan", [_verified_plan, _absent_plan])
def test_retry_fails_closed_when_a_started_check_returns_after_the_deadline(returned_plan) -> None:
    virtual = _VirtualClock()
    seen: list[float] = []
    logs: list[str] = []
    is_absent = returned_plan is _absent_plan

    def slow_check(remaining: float) -> lane.RegistryPlan:
        seen.append(remaining)
        virtual.now += 10.0
        return returned_plan()

    with pytest.raises(lane.TransientRegistryError, match=r"timed out after 1 attempt\(s\): the 10s total deadline was exceeded at 10\.0s elapsed \(check returned state=") as caught:
        lane.run_registry_preflight(
            "PyPI", "pact-harness", slow_check, require_present=not is_absent,
            policy=lane.RetryPolicy(timeout=10.0, initial_delay=2.0, max_delay=5.0, max_attempts=5),
            clock=virtual.clock, sleeper=virtual.sleep, logger=logs.append,
        )
    assert isinstance(caught.value, lane.ReleaseError)
    assert seen == [10.0]  # the first request receives the whole remaining budget
    assert virtual.sleeps == []  # no success, no sleep and no second attempt at the boundary
    assert logs == [f"PyPI pact-harness timed out after 1 attempt(s): the 10s total deadline was exceeded at 10.0s elapsed (check returned state={'absent' if is_absent else 'verified'})"]


def test_retry_clips_backoff_to_remaining_deadline_and_starts_no_attempt_at_the_boundary() -> None:
    virtual = _VirtualClock()
    seen: list[float] = []
    logs: list[str] = []

    def timeout_after_four_seconds(remaining: float) -> lane.RegistryPlan:
        seen.append(remaining)
        virtual.now += 4.0
        raise lane.TransientRegistryError("request timed out")

    with pytest.raises(lane.TransientRegistryError, match=r"not verified after 1 attempt\(s\) and 10\.0s elapsed: request timed out"):
        lane.run_registry_preflight(
            "npm", lane.NPM_PACKAGE, timeout_after_four_seconds, require_present=True,
            policy=lane.RetryPolicy(timeout=10.0, initial_delay=8.0, max_delay=60.0, max_attempts=5),
            clock=virtual.clock, sleeper=virtual.sleep, logger=logs.append,
        )
    assert seen == [10.0]
    assert virtual.sleeps == [6.0]  # 8 second backoff clipped to the six seconds left
    assert virtual.now == 10.0
    assert len(logs) == 2 and "retrying in 6.0s" in logs[0]


@pytest.mark.parametrize("chunked", [False, True])
def test_http_get_enforces_one_deadline_while_a_real_server_drips_the_body(chunked: bool) -> None:
    def slow_drip(handler, _requests) -> None:
        handler.send_response(200)
        if chunked:
            handler.send_header("Transfer-Encoding", "chunked")
        else:
            handler.send_header("Content-Length", str(40 * 8))
        handler.end_headers()
        try:
            for _ in range(40):
                payload = b"x" * 8
                if chunked:
                    handler.wfile.write(b"8\r\n" + payload + b"\r\n")
                else:
                    handler.wfile.write(payload)
                handler.wfile.flush()
                time.sleep(0.04)  # a full body would take about 1.6 seconds
            if chunked:
                handler.wfile.write(b"0\r\n\r\n")
                handler.wfile.flush()
        except OSError:
            pass  # the client correctly abandoned the slow body

    with _http_server(slow_drip) as (base, requests):
        started = time.monotonic()
        with pytest.raises(lane.TransientRegistryError) as caught:
            lane.http_get(base + "/slow-body", timeout=0.30)
        elapsed = time.monotonic() - started
    assert isinstance(caught.value, lane.ReleaseError)
    assert [request["path"] for request in requests] == ["/slow-body"]
    assert 0.20 <= elapsed < 1.05, elapsed  # bounded by the total budget, not by the whole body
    assert "slow-body" in str(caught.value)


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
def test_github_credentials_never_reach_a_redirect_target_on_another_origin(code: int) -> None:
    with _http_server(lambda handler, _: _respond(handler, 200, b"{}")) as (destination, destination_requests):
        def redirect(handler, _requests) -> None:
            _respond(handler, code, headers={"Location": destination + "/collect-credentials"})
        with _http_server(redirect) as (source, source_requests):
            with pytest.raises(lane.ReleaseError, match=f"redirect refused.*HTTP {code}") as caught:
                lane.fetch_github_release(
                    f"v{VERSION}", token=FAKE_TOKEN, repository=REPOSITORY, api_base=source,
                )
    assert not isinstance(caught.value, lane.TransientRegistryError)
    assert [request["path"] for request in source_requests] == [f"/repos/{REPOSITORY}/releases/tags/v{VERSION}"]
    assert source_requests[0]["headers"]["authorization"] == "Bearer " + FAKE_TOKEN
    assert destination_requests == []  # the other origin never received even a request
    assert FAKE_TOKEN not in str(caught.value)


def test_github_rejects_even_a_same_origin_redirect_without_requesting_its_target() -> None:
    def responder(handler, _requests) -> None:
        if handler.path.startswith("/repos/"):
            _respond(handler, 302, headers={"Location": "/steal-token"})
        else:
            _respond(handler, 200, b"{}")
    with _http_server(responder) as (base, requests):
        with pytest.raises(lane.ReleaseError, match="redirect refused.*HTTP 302") as caught:
            lane.fetch_github_release(f"v{VERSION}", token=FAKE_TOKEN, repository=REPOSITORY, api_base=base)
    assert not isinstance(caught.value, lane.TransientRegistryError)
    assert [request["path"] for request in requests] == [f"/repos/{REPOSITORY}/releases/tags/v{VERSION}"]
    assert FAKE_TOKEN not in str(caught.value)


@pytest.mark.parametrize("location", ["http://[invalid", "http://127.0.0.1:99999/overflow", "file:///etc/passwd", "//[bad"])
def test_http_get_rejects_malformed_redirect_locations_without_following(location: str) -> None:
    with _http_server(lambda handler, _: _respond(handler, 302, headers={"Location": location})) as (base, requests):
        with pytest.raises(lane.ReleaseError, match="redirect refused.*HTTP 302") as caught:
            lane.http_get(base + "/start")
    assert not isinstance(caught.value, lane.TransientRegistryError)
    assert [request["path"] for request in requests] == ["/start"]


def test_unauthenticated_registry_redirect_is_a_permanent_failure_and_is_not_retried(tmp_path: Path) -> None:
    artifacts = _pypi_artifacts(tmp_path)
    virtual = _VirtualClock()
    logs: list[str] = []
    with _http_server(lambda handler, _: _respond(handler, 302, headers={"Location": "https://elsewhere.invalid/simple/"})) as (base, requests):
        with pytest.raises(lane.ReleaseError, match="redirect refused.*HTTP 302") as caught:
            lane.run_registry_preflight(
                "PyPI", "pact-harness",
                lambda: lane.plan_pypi(VERSION, artifacts, api_base=base),
                require_present=True, clock=virtual.clock, sleeper=virtual.sleep, logger=logs.append,
            )
    assert not isinstance(caught.value, lane.TransientRegistryError)
    assert [request["path"] for request in requests] == ["/simple/pact-harness/"]
    assert virtual.sleeps == [] and virtual.now == 0.0 and logs == []


# ---------------------------------------------------------------------------
# PR #65 remediation: truthful workflow comments, dispatch and real CLI invocations
# ---------------------------------------------------------------------------


def test_model_nightly_npm_allowlist_comments_do_not_overclaim_enforcement() -> None:
    raw = (ROOT / ".github" / "workflows" / "model-nightly.yml").read_text(encoding="utf-8")
    assert raw.count("Forward-compatible allowlist: npm 12 gates dependency install scripts") == 3
    assert raw.count("Node 24's bundled npm 11 only warns for uncovered") == 3
    assert raw.count("On npm 11 this is advisory, not an enforced security boundary.") == 3
    for overclaim in (
        "npm v12 gates dependency install scripts by default.",
        "Allow only the native packages DSH requires",
    ):
        assert overclaim not in raw


def test_auto_bump_contract_dispatch_success_reports_opened_with_exact_arguments(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bump = _load_auto_bump()
    branch = "auto-release-test-branch"
    gh = tmp_path / "github-output"
    calls: list[list[str]] = []

    class DispatchOk:
        returncode = 0
        stdout = ""
        stderr = ""

    def runner(argv: list[str]) -> DispatchOk:
        calls.append(list(argv))
        return DispatchOk()

    rc = bump.dispatch_contract(branch, str(gh), runner=runner)
    assert rc == 0
    assert calls == [["gh", "workflow", "run", "contract.yml", "--ref", branch]]
    assert gh.read_text(encoding="utf-8") == "opened=true\n"
    assert _github_outputs(gh) == {"opened": "true"}
    stdout = capsys.readouterr().out
    assert '"opened": true' in stdout and "dispatched contract.yml" in stdout
    # The publish path returns this helper's status instead of discarding it.
    source = (TOOLS / "auto-bump.py").read_text(encoding="utf-8")
    assert "    return dispatch_contract(branch, args.github_output)\n" in source


@pytest.mark.parametrize(
    "returncode,stdout,stderr,detail",
    [
        (1, "", "HTTP 503: no runner available\n", "HTTP 503: no runner available"),
        (1, "first line\nlast queued error\n", "", "last queued error"),
        (1, "", "", "unknown"),
        (128, "ignored stdout", "first\nboom\n", "boom"),
    ],
)
def test_auto_bump_contract_dispatch_failure_is_nonzero_and_never_reports_opened(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
    returncode: int, stdout: str, stderr: str, detail: str,
) -> None:
    bump = _load_auto_bump()
    branch = "auto-release-test-branch"
    gh = tmp_path / "github-output"
    calls: list[list[str]] = []

    class DispatchFailed:
        def __init__(self) -> None:
            self.returncode = returncode
            self.stdout = stdout
            self.stderr = stderr

    def runner(argv: list[str]) -> DispatchFailed:
        calls.append(list(argv))
        return DispatchFailed()

    rc = bump.dispatch_contract(branch, str(gh), runner=runner)
    assert rc == 1
    assert calls == [["gh", "workflow", "run", "contract.yml", "--ref", branch]]
    assert gh.read_text(encoding="utf-8") == "opened=false\n"
    assert _github_outputs(gh) == {"opened": "false"}
    stdout_captured = capsys.readouterr().out
    reason = "opened pull request for " + branch + " but could not dispatch contract.yml: " + detail
    assert '"opened": false' in stdout_captured and reason in stdout_captured
    assert '"opened": true' not in stdout_captured and "opened=true" not in gh.read_text(encoding="utf-8")


def test_auto_bump_contract_dispatch_oserror_is_visible_and_nonzero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bump = _load_auto_bump()
    branch = "auto-release-test-branch"
    gh = tmp_path / "github-output"
    calls: list[list[str]] = []
    failure = FileNotFoundError(2, "No such file or directory", "gh")

    def runner(argv: list[str]) -> None:
        calls.append(list(argv))
        raise failure

    rc = bump.dispatch_contract(branch, str(gh), runner=runner)
    assert rc == 1
    assert calls == [["gh", "workflow", "run", "contract.yml", "--ref", branch]]
    assert gh.read_text(encoding="utf-8") == "opened=false\n"
    reason = "opened pull request for " + branch + " but could not dispatch contract.yml: " + str(failure)
    stdout = capsys.readouterr().out
    assert '"opened": false' in stdout and reason in stdout and '"opened": true' not in stdout


def _workflow_release_lane_invocations():
    """Extract every actual python tools/release_lane.py command from workflow run steps."""
    for filename, _job_id, _step_name, run in _workflow_run_commands():
        for raw_line in run.replace("\\\n", " ").splitlines():
            line = raw_line.strip()
            if line == "python tools/release_lane.py" or line.startswith("python tools/release_lane.py "):
                yield filename, shlex.split(line)


def test_every_workflow_release_lane_invocation_parses_and_dispatches_with_its_explicit_shell_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(ROOT)  # GitHub Actions runs the steps from the checkout root.
    invocations = list(_workflow_release_lane_invocations())
    raw_counts = {}
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        count = path.read_text(encoding="utf-8").count("python tools/release_lane.py")
        if count:
            raw_counts[path.name] = count
    assert raw_counts == {"contract.yml": 1, "release.yml": 20}
    assert len(invocations) == 21

    calls: list[tuple[str, Any]] = []
    for handler_name in (
        "_cmd_decide", "_cmd_check_pr", "_cmd_check_publish_order", "_cmd_verify_head", "_cmd_notes",
        "_cmd_ensure_tag", "_cmd_compare_decisions", "_cmd_verify_decision",
        "_cmd_preflight_pypi", "_cmd_preflight_npm", "_cmd_release_plan",
    ):
        def record(args: Any, handler_name: str = handler_name) -> None:
            calls.append((handler_name, args))
        monkeypatch.setattr(lane, handler_name, record)

    runner_temp = tmp_path / "runner-temp"
    runner_temp.mkdir()
    github_output = tmp_path / "github-output"
    shell = {
        "RUNNER_TEMP": str(runner_temp),
        "GITHUB_OUTPUT": str(github_output),
        "GITHUB_REPOSITORY": REPOSITORY,
        "VERSION": VERSION,
        "TAG": f"v{VERSION}",
        "EVENT_SHA": SHA_A,
        "GH_TOKEN": FAKE_TOKEN,
    }
    placeholder = re.compile(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?")

    def expand(token: str) -> str:
        names = placeholder.findall(token)
        assert all(name in shell for name in names), (token, names)
        expanded = placeholder.sub(lambda match: shell[match.group(1)], token)
        assert "$" not in expanded, (token, expanded)  # literals such as --root stay as written
        return expanded

    for filename, tokens in invocations:
        assert tokens[:2] == ["python", "tools/release_lane.py"], (filename, tokens)
        command = tokens[2]
        argv = [command] + [expand(token) for token in tokens[3:]]
        before = len(calls)
        assert lane.main(argv) == 0, (filename, command)
        assert len(calls) == before + 1, (filename, command)
        handler_name, args = calls[-1]
        assert handler_name == "_cmd_" + command.replace("-", "_"), (filename, command)
        assert args.command == command
        # The previously broken --root . option now reaches the real PyPI dist resolver.
        if hasattr(args, "root"):
            assert Path(args.root).resolve() == ROOT, (filename, command, args.root)
        if command == "decide":
            assert args.event_sha == SHA_A and Path(args.tags_file).parent == runner_temp
        elif command == "check-pr":
            assert Path(args.tags_file).parent == runner_temp
        elif command == "check-publish-order":
            assert args.version == VERSION and args.event_sha == SHA_A
            assert Path(args.tags_file) == runner_temp / "publish-tags.remote"
        elif command == "verify-head":
            assert args.event_sha == SHA_A
        elif command == "notes":
            assert args.version == VERSION and Path(args.out) == runner_temp / "release-notes.md"
        elif command == "ensure-tag":
            assert args.tag == f"v{VERSION}" and args.event_sha == SHA_A and args.remote == "origin"
        elif command == "compare-decisions":
            assert (args.first, args.second) == (str(runner_temp / "release-decision.json"), str(runner_temp / "release-decision.recheck.json"))
        elif command == "verify-decision":
            assert args.expect_decision == "recovery" and args.expect_version == VERSION
            assert args.expect_tag == f"v{VERSION}" and args.expect_event_sha == SHA_A
        elif command == "preflight-pypi":
            assert args.version == VERSION and args.dist == "dist"
            assert (args.wait_timeout, args.initial_delay, args.max_delay, args.max_attempts) == (600.0, 5.0, 60.0, 32)
            assert args.project == "pact-harness"
        elif command == "preflight-npm":
            assert args.version == VERSION and args.package_dir == "adapters/dsh"
            assert (args.wait_timeout, args.initial_delay, args.max_delay, args.max_attempts) == (600.0, 5.0, 60.0, 32)
            assert args.package == "@pact-harness/dsh"
        elif command == "release-plan":
            assert args.tag == f"v{VERSION}" and args.dist == "dist" and args.repository == REPOSITORY
            assert Path(args.dist).resolve() == ROOT / "dist"
            assert Path(args.tags_file).parent == runner_temp
            assert args.require_complete is False or args.require_complete is True
        else:
            raise AssertionError(command)

    counts: dict[str, int] = {}
    for _handler_name, args in calls:
        counts[args.command] = counts.get(args.command, 0) + 1
    assert counts == {
        "decide": 3, "notes": 1, "verify-head": 3, "compare-decisions": 1,
        "preflight-pypi": 3, "preflight-npm": 3, "ensure-tag": 1, "verify-decision": 1,
        "release-plan": 2, "check-publish-order": 2, "check-pr": 1,
    }
    assert [args.require_present for _name, args in calls if args.command == "preflight-pypi"] == [False, False, True]
    assert [args.require_present for _name, args in calls if args.command == "preflight-npm"] == [False, False, True]
    assert [args.require_complete for _name, args in calls if args.command == "release-plan"] == [False, True]


def test_cli_preflight_pypi_explicit_root_resolves_relative_dist_and_receives_remaining_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    dist = repo / "dist"
    dist.mkdir(parents=True)
    artifacts = _pypi_artifacts(dist)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)  # only --root points at the repository holding dist/
    virtual = _VirtualClock()
    seen_timeouts: list[float] = []

    def fake_http(url: str, headers: Any = None, *, timeout: float = 30.0, clock: Any = None) -> lane.HttpResponse:
        assert clock is None
        seen_timeouts.append(timeout)
        virtual.now += 7.0
        return _json_response(_pypi_payload(VERSION, artifacts))

    monkeypatch.setattr(lane, "http_get", fake_http)
    monkeypatch.setattr(lane.time, "monotonic", virtual.clock)
    monkeypatch.setattr(lane.time, "sleep", virtual.sleep)
    out = tmp_path / "github-output"
    rc = lane.main([
        "preflight-pypi", "--root", str(repo), "--version", VERSION, "--dist", "dist",
        "--require-present", "--wait-timeout", "10", "--max-attempts", "3",
        "--initial-delay", "2", "--max-delay", "5", "--github-output", str(out),
    ])
    assert rc == 0
    assert seen_timeouts == [10.0]  # the transport gets the remaining budget, not a fresh 30 seconds
    assert virtual.sleeps == []
    assert out.read_text(encoding="utf-8") == "state=verified\naction=skip\n"
    captured = capsys.readouterr()
    assert json.loads(captured.out)["state"] == "verified"
    assert captured.err == ""


def test_cli_preflight_pypi_fails_closed_when_http_returns_verified_at_the_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    artifacts = _pypi_artifacts(dist)
    virtual = _VirtualClock()
    seen_timeouts: list[float] = []

    def late_http(url: str, headers: Any = None, *, timeout: float = 30.0, clock: Any = None) -> lane.HttpResponse:
        seen_timeouts.append(timeout)
        virtual.now += 10.0
        return _json_response(_pypi_payload(VERSION, artifacts))

    monkeypatch.setattr(lane, "http_get", late_http)
    monkeypatch.setattr(lane.time, "monotonic", virtual.clock)
    monkeypatch.setattr(lane.time, "sleep", virtual.sleep)
    out = tmp_path / "github-output"
    rc = lane.main([
        "preflight-pypi", "--version", VERSION, "--dist", str(dist), "--require-present",
        "--wait-timeout", "10", "--max-attempts", "3", "--initial-delay", "2", "--max-delay", "5",
        "--github-output", str(out),
    ])
    assert rc == 2
    assert seen_timeouts == [10.0]
    assert virtual.sleeps == []
    assert not out.exists()
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "timed out after 1 attempt(s): the 10s total deadline was exceeded at 10.0s elapsed (check returned state=verified)" in captured.err
    assert "retrying" not in captured.err


@pytest.mark.parametrize(
    "listing,expected",
    [
        (_tag_lines(f"v{VERSION}"), True),
        (_tag_lines(f"v{VERSION}", object_sha=TAG_OBJECT, peeled=SHA_A), True),
        (_tag_lines("v0.0.0", object_sha=TAG_OBJECT, peeled=SHA_A) + _tag_lines(f"v{VERSION}", object_sha=TAG_OBJECT, peeled=SHA_A), True),
        (_tag_lines(f"v{VERSION}", object_sha=TAG_OBJECT, peeled=SHA_A) + _tag_lines("v0.0.0", object_sha=TAG_OBJECT, peeled=SHA_B), True),
        (_tag_lines(f"v{VERSION}", object_sha=TAG_OBJECT, peeled=SHA_A) + _tag_lines(f"v{NEXT_VERSION}", object_sha=TAG_OBJECT_2, peeled=SHA_B), False),
        (_tag_lines(f"v{NEXT_VERSION}", object_sha=TAG_OBJECT_2, peeled=SHA_B) + _tag_lines(f"v{VERSION}"), False),
    ],
)
def test_make_latest_is_true_only_for_the_highest_stable_remote_tag(listing: str, expected: bool) -> None:
    result = lane.decide_make_latest(listing, f"v{VERSION}")
    assert result is expected


def test_make_latest_rejects_missing_target_empty_tags_and_malformed_state() -> None:
    with pytest.raises(lane.ReleaseError, match="no stable release tags found when planning " + f"v{VERSION}"):
        lane.decide_make_latest("", f"v{VERSION}")
    higher_only = _tag_lines(f"v{NEXT_VERSION}", object_sha=TAG_OBJECT_2, peeled=SHA_B)
    with pytest.raises(lane.ReleaseError, match=f"release tag v{VERSION} is missing from the fresh remote tag state"):
        lane.decide_make_latest(higher_only, f"v{VERSION}")
    malformed = _tag_lines(f"v{VERSION}") + _tag_lines(f"v{NEXT_VERSION}-rc.1")
    with pytest.raises(lane.ReleaseError, match="malformed version-like release tag refs"):
        lane.decide_make_latest(malformed, f"v{VERSION}")
    for bad_tag in (VERSION, f"v{VERSION}-rc.1", "v01.0.0", "", None):
        with pytest.raises(lane.ReleaseError):
            lane.decide_make_latest(_tag_lines(f"v{VERSION}"), bad_tag)


@pytest.mark.parametrize("bad", [None, 0, 1, "true", "false", [], {}])
def test_plan_release_assets_requires_an_explicit_boolean_make_latest(tmp_path: Path, bad: Any) -> None:
    artifacts = _pypi_artifacts(tmp_path)
    release = _release_payload(f"v{VERSION}", artifacts)
    for observed in (None, release):
        with pytest.raises(lane.ReleaseError, match="make_latest must be a boolean"):
            lane.plan_release_assets(f"v{VERSION}", artifacts, observed, make_latest=bad)


def test_plan_release_assets_preserves_explicit_false_for_absent_and_complete_releases(tmp_path: Path) -> None:
    artifacts = _pypi_artifacts(tmp_path)
    tag = f"v{VERSION}"
    absent = lane.plan_release_assets(tag, artifacts, None, make_latest=False)
    assert absent.make_latest is False and absent.complete is False and absent.state == "absent"
    assert absent.to_dict()["make_latest"] is False
    complete = lane.plan_release_assets(tag, artifacts, _release_payload(tag, artifacts), make_latest=False, require_complete=True)
    assert complete.make_latest is False and complete.complete is True and complete.missing == ()
    assert complete.to_dict()["make_latest"] is False


def test_cli_release_plan_marks_an_older_recovery_not_latest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    artifacts = _pypi_artifacts(dist)
    tags = _fresh_release_tags(tmp_path, older_recovery=True)  # vVERSION plus a newer stable vNEXT
    out = tmp_path / "release-plan"
    gh = tmp_path / "github-output"
    seen: list[str] = []
    monkeypatch.setenv("GH_TOKEN", FAKE_TOKEN)

    def fetch(tag: str, *, token: str, repository: str, api_base: str) -> None:
        seen.append(tag)
        return None

    monkeypatch.setattr(lane, "fetch_github_release", fetch)
    rc = lane.main([
        "release-plan", "--tag", f"v{VERSION}", "--dist", str(dist), "--tags-file", str(tags),
        "--repository", REPOSITORY, "--out-dir", str(out), "--github-output", str(gh),
    ])
    assert rc == 0
    assert seen == [f"v{VERSION}"]
    payload = json.loads(capsys.readouterr().out)
    assert payload["make_latest"] is False and payload["state"] == "absent"
    assert _github_outputs(gh) == {"state": "absent", "complete": "false", "missing_count": "2", "make_latest": "false"}
    assert (out / "missing.txt").read_text(encoding="utf-8").splitlines() == sorted(artifacts)


@pytest.mark.parametrize(
    "listing,error",
    [
        ("", "no stable release tags found when planning " + f"v{VERSION}"),
        (_tag_lines(f"v{NEXT_VERSION}", object_sha=TAG_OBJECT_2, peeled=SHA_B), f"release tag v{VERSION} is missing from the fresh remote tag state"),
        (_tag_lines(f"v{VERSION}") + _tag_lines(f"v{NEXT_VERSION}-rc.1"), "malformed version-like release tag refs"),
    ],
)
def test_cli_release_plan_refuses_unusable_fresh_tags_before_network_or_outputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], listing: str, error: str
) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    _pypi_artifacts(dist)
    tags = tmp_path / "tags.remote"
    tags.write_text(listing, encoding="utf-8")
    out = tmp_path / "release-plan"
    gh = tmp_path / "github-output"
    monkeypatch.setenv("GH_TOKEN", FAKE_TOKEN)
    monkeypatch.setattr(lane, "fetch_github_release", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network must not be reached")))
    rc = lane.main([
        "release-plan", "--tag", f"v{VERSION}", "--dist", str(dist), "--tags-file", str(tags),
        "--repository", REPOSITORY, "--out-dir", str(out), "--github-output", str(gh),
    ])
    assert rc == 2
    captured = capsys.readouterr()
    assert captured.out == "" and error in captured.err
    assert "token" not in captured.err.lower() and "retrying" not in captured.err
    assert not out.exists() and not gh.exists()


# ---------------------------------------------------------------------------
# PR #65 round two: the total deadline also governs status line and every header byte
# ---------------------------------------------------------------------------


def _dripping_header_response(payload: bytes, delay: float):
    """Send a raw HTTP response one byte at a time on a real loopback socket."""
    def responder(handler, _requests) -> None:
        try:
            for index in range(len(payload)):
                handler.connection.sendall(payload[index:index + 1])
                time.sleep(delay)
        except OSError:
            pass  # the client correctly abandoned a response past its deadline
        finally:
            handler.close_connection = True
    return responder


@pytest.mark.parametrize("status,reason,expected", [(200, "OK", lane.HttpResponse(200, b"")), (404, "Not Found", lane.HttpResponse(404, b""))])
def test_http_get_slow_header_drip_completes_before_the_deadline(status: int, reason: str, expected: lane.HttpResponse) -> None:
    payload = f"HTTP/1.1 {status} {reason}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode("ascii")
    with _http_server(_dripping_header_response(payload, 0.002)) as (base, requests):
        started = time.monotonic()
        response = lane.http_get(base + "/header-drip", timeout=3.0)
        elapsed = time.monotonic() - started
    assert response == expected and response.body == b""
    assert [request["path"] for request in requests] == ["/header-drip"]
    assert elapsed < 1.5, elapsed


def test_http_get_completed_slow_302_before_the_deadline_stays_permanent() -> None:
    payload = (
        b"HTTP/1.1 302 Found\r\nLocation: /must-not-be-requested\r\n"
        b"Content-Length: 0\r\nConnection: close\r\n\r\n"
    )
    with _http_server(_dripping_header_response(payload, 0.002)) as (base, requests):
        started = time.monotonic()
        with pytest.raises(lane.ReleaseError, match="redirect refused.*HTTP 302") as caught:
            lane.http_get(base + "/slow-redirect", {"Authorization": "Bearer must-not-forward"}, timeout=3.0)
        elapsed = time.monotonic() - started
    assert not isinstance(caught.value, lane.TransientRegistryError)
    assert [request["path"] for request in requests] == ["/slow-redirect"]
    assert elapsed < 1.5, elapsed


@pytest.mark.parametrize(
    "status,reason,extra",
    [
        (200, "OK", b""),
        (404, "Not Found", b""),
        (302, "Found", b"Location: /must-not-be-requested\r\n"),
    ],
)
def test_http_get_slow_header_drip_past_the_deadline_is_a_transient_timeout(status: int, reason: str, extra: bytes) -> None:
    delay = 0.02
    payload = (
        f"HTTP/1.1 {status} {reason}\r\n".encode("ascii") + extra
        + b"Content-Length: 0\r\nConnection: close\r\n\r\n"
    )
    full_response_seconds = len(payload) * delay
    with _http_server(_dripping_header_response(payload, delay)) as (base, requests):
        started = time.monotonic()
        with pytest.raises(lane.TransientRegistryError) as caught:
            lane.http_get(base + "/headers", {"Authorization": "Bearer must-not-forward"}, timeout=0.2)
        elapsed = time.monotonic() - started
    assert isinstance(caught.value, lane.ReleaseError)
    assert "timed out" in str(caught.value) and "total deadline" in str(caught.value)
    assert "redirect refused" not in str(caught.value)
    assert [request["path"] for request in requests] == ["/headers"]
    assert 0.10 <= elapsed < min(1.0, full_response_seconds * 0.85), (elapsed, full_response_seconds)


def test_http_get_unterminated_real_headers_are_bounded_by_the_total_deadline() -> None:
    def hold_unfinished_headers(handler, _requests) -> None:
        try:
            # No blank line completes the headers; holding the socket open used
            # to let an idle per-read timeout allow an unbounded header phase.
            handler.connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n")
            time.sleep(0.8)
        except OSError:
            pass
        finally:
            handler.close_connection = True
    with _http_server(hold_unfinished_headers) as (base, requests):
        started = time.monotonic()
        with pytest.raises(lane.TransientRegistryError, match="response receipt.*total deadline") as caught:
            lane.http_get(base + "/unfinished-headers", timeout=0.18)
        elapsed = time.monotonic() - started
    assert isinstance(caught.value, lane.ReleaseError)
    assert [request["path"] for request in requests] == ["/unfinished-headers"]
    assert 0.10 <= elapsed < 0.65, elapsed


class _OneRecvSocket:
    def __init__(self, payload: bytes, advance_clock) -> None:
        self.payload = payload
        self.advance_clock = advance_clock
        self.timeouts: list[float] = []

    def settimeout(self, timeout: float) -> None:
        self.timeouts.append(timeout)

    def recv_into(self, view: Any) -> int:
        payload = self.payload
        view[:len(payload)] = payload
        self.advance_clock()
        return len(payload)


def test_raw_reader_rejects_a_complete_redirect_that_arrives_on_the_deadline() -> None:
    now = [100.0]
    budget = lane._HttpBudget(1.0, lambda: now[0], "http://origin.test/complete-redirect")
    payload = b"HTTP/1.1 302 Found\r\nLocation: /next\r\nContent-Length: 0\r\n\r\n"
    sock = _OneRecvSocket(payload, lambda: now.__setitem__(0, now[0] + 1.0))
    reader = lane._DeadlineSocketReader(sock, budget)
    with pytest.raises(lane.TransientRegistryError, match="response receipt.*total deadline") as caught:
        reader.readinto(bytearray(8192))
    assert isinstance(caught.value, lane.ReleaseError) and "redirect refused" not in str(caught.value)
    assert sock.timeouts == [1.0]


def test_http_budget_never_restores_time_after_a_backwards_clock_jump() -> None:
    readings = iter([100.0, 95.0, 99.0, 110.0])
    budget = lane._HttpBudget(10.0, lambda: next(readings), "http://origin.test/backwards")
    assert budget.remaining("first receive") == 10.0
    assert budget.remaining("after backwards jump") == 10.0
    with pytest.raises(lane.TransientRegistryError, match="total deadline") as caught:
        budget.remaining("after reaching the high-water deadline")
    assert isinstance(caught.value, lane.ReleaseError)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), None, True, "100"])
def test_http_get_rejects_non_finite_or_non_numeric_clock_before_network(monkeypatch: pytest.MonkeyPatch, bad: Any) -> None:
    def unexpected_resolution(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("network must not be touched before clock validation")
    monkeypatch.setattr(lane.socket, "getaddrinfo", unexpected_resolution)
    with pytest.raises(lane.ReleaseError, match="monotonic clock must return a finite number") as caught:
        lane.http_get("http://origin.invalid/", timeout=1.0, clock=lambda: bad)
    assert not isinstance(caught.value, lane.TransientRegistryError)


def test_monotonic_observation_rejects_a_non_finite_reading_mid_request() -> None:
    readings = iter([100.0, 100.0, float("nan")])
    observation = lane._MonotonicObservation(lambda: next(readings))
    assert observation.elapsed() == 0.0
    with pytest.raises(lane.ReleaseError, match="monotonic clock must return a finite number"):
        observation.elapsed()


def test_retry_backwards_clock_jump_cannot_restore_budget_or_extend_the_deadline() -> None:
    now = [100.0]
    seen: list[float] = []
    sleeps: list[float] = []
    logs: list[str] = []
    def clock() -> float:
        return now[0]
    def sleeper(delay: float) -> None:
        sleeps.append(delay)
        now[0] = 90.0  # backwards, even below the original start
    def check(remaining: float) -> lane.RegistryPlan:
        seen.append(remaining)
        if len(seen) == 1:
            now[0] = 102.0  # two seconds of real work before a transient answer
            raise lane.TransientRegistryError("not propagated yet")
        now[0] = 91.0  # still behind the high-water observation
        return _verified_plan("PyPI")
    result = lane.run_registry_preflight(
        "PyPI", "pact-harness", check, require_present=True,
        policy=lane.RetryPolicy(timeout=10.0, initial_delay=2.0, max_delay=8.0, max_attempts=5),
        clock=clock, sleeper=sleeper, logger=logs.append,
    )
    assert result.state == "verified"
    assert seen == [10.0, 8.0]  # the backwards jump must not hand back the two elapsed seconds
    assert sleeps == [2.0] and now[0] == 91.0
    assert len(logs) == 1 and "at 2.0s elapsed" in logs[0] and "retrying in 2.0s" in logs[0]


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), None, True, "100"])
def test_retry_refuses_non_finite_clock_reading_after_a_check_returns_verified(bad: Any) -> None:
    readings = iter([100.0, 100.0, bad])
    seen: list[float] = []
    def check(remaining: float) -> lane.RegistryPlan:
        seen.append(remaining)
        return _verified_plan("PyPI")
    with pytest.raises(lane.ReleaseError, match="monotonic clock must return a finite number") as caught:
        lane.run_registry_preflight(
            "PyPI", "pact-harness", check, require_present=True,
            policy=lane.RetryPolicy(timeout=10.0, initial_delay=2.0, max_delay=8.0, max_attempts=5),
            clock=lambda: next(readings), sleeper=lambda _delay: None, logger=lambda _message: None,
        )
    assert not isinstance(caught.value, lane.TransientRegistryError)  # fail closed, never a verified result
    assert seen == [10.0]

# ---------------------------------------------------------------------------
# PR #65 minor nits: truthful workflow comments, scoped dispatch guard,
# permanent certificate distrust, and strict HTTP response framing
# ---------------------------------------------------------------------------


def test_upstream_auto_bump_comment_separates_human_merge_from_automatic_release():
    text = (ROOT / ".github" / "workflows" / "upstream.yml").read_text(encoding="utf-8")
    assert (
        "It never merges or\n"
        "      # tags. A human reviews and merges; after merge, the release workflow\n"
        "      # automatically tags the release and publishes it. Off unless AUTO_BUMP=true."
    ) in text
    assert "never merges and" not in text
    assert "a human does both" not in text


def test_contract_version_guard_runs_for_pr_and_non_main_branch_dispatch_only():
    workflow = _load_workflow("contract.yml")
    _steps, by_name, _names = _named_steps(workflow["jobs"]["contract"])
    guard = by_name["Release version and notes must be ready for the next stable tag"]
    assert guard["if"] == (
        "github.event_name == 'pull_request' || (github.event_name == 'workflow_dispatch' "
        "&& github.ref_type == 'branch' && github.ref != 'refs/heads/main')"
    )
    # The first disjunct is the unconditional pull_request arm. The second is
    # manual dispatch limited to branch refs other than refs/heads/main.
    assert "github.event_name == 'pull_request' ||" in guard["if"]
    assert (
        "(github.event_name == 'workflow_dispatch' && github.ref_type == 'branch' "
        "&& github.ref != 'refs/heads/main')"
    ) in guard["if"]
    assert "github.event_name == 'push'" not in guard["if"]
    text = (ROOT / ".github" / "workflows" / "contract.yml").read_text(encoding="utf-8")
    assert (
        "Pushes to main and manual\n"
        "      # dispatches on main are not checked here"
    ) in text
    assert "Manual main dispatch is for re-running main\n      # validation after the tag already exists." in text
    assert "not only release.yml after merges to main." in text
    assert "release.yml on tag pushes" not in text

    # Pushes to main are validated after merge by the automatic release lane,
    # where the candidate may equal the just-created highest stable tag.
    release = _load_workflow("release.yml")
    assert release["on"]["push"] == {"branches": ["main"]}
    commands = [run for filename, _job, _name, run in _workflow_run_commands() if filename == "release.yml"]
    assert any("release_lane.py decide --root . --event-sha" in run for run in commands)
    assert any("release_lane.py verify-decision" in run for run in commands)
    assert all("--mode tag" not in run for run in commands)


# Disposable self-signed certificate and private key generated only for the
# loopback regression below. They are not credentials, are trusted nowhere,
# and cannot authenticate anything outside the ephemeral test server.
_TEST_SELF_SIGNED_KEY_PEM = "-----BEGIN " + """PRIVATE KEY-----
MIIEvAIBADANBgkqhkiG9w0BAQEFAASCBKYwggSiAgEAAoIBAQCi/05nFov06Yrc
SfCVLBUQ1bNmco0kv59OONXvKapJx61+hut9YEMpL31g5nOEvi2yvl65PTSq35gQ
+9J3YTrSQ6XES0mNdmMsm0pipDVj1LnP8i506ZcYe8bezCb+GNLj68ZQNjYtXqKe
GWjGkmB5oV120vyo1U8YKfHH/BRSZzmtfb2w/+PLSs3WgjejI21VAoXhzmBRN3Xj
VY/04mgun4yiP+etUishJEbmyfg99gGK2Qvo4lqcrDFisXowULnxZpnauAqhxprp
QD3cajWbtbjPkUbhFXPPQy68QPihP8eJny2BPj8jHMFZO/sIkYLfzOTiijDAcPz9
kuDrbfjDAgMBAAECggEAPXcMEDjC30DAQfDJ/d6pNPd5Fs1kpzJxdvRczDrIgdj/
9iIXpGhL+zhyzbspXam/ntNF8hGADl2RwPnNNIJgRZEH7h0759H4dQY8RzVIAtTh
muZnGWRKu4tVg4e1voUK5bLvziibRoGUzgyj45moMsWkcp3+dAY4NNMAX1sSKL41
PJLX12HTPWVJXlsWpcahv7eV2x3V0dHTU4UV38U0/aA1QdD1fCSB4dHMdmlQdSML
GJHRti+G4/THPo1si7G+ZtIjyPisRsxCZvuG2aoMu2A+6ChLV7e7oN07toMwyWQS
JHE156TS8IwAUDUvmDFH8CNSFyQ3ptesFnzoPbZ3SQKBgQDQbFC80wNbcHANjMcN
36Y37tCe5AlyYtp/fNep6sVKxitmZ5FUnQFu/sTOr5quGlFcf+vVjo082RTrkLtx
mweZhEV12xwOR6yfzp7qyaL6k1QYo4JB6HdcDwXJpjMePwYGO6B1Fy3CRRceuCNM
hyYUkVO+T/+DSzkzq7s8uKVUmwKBgQDING23ExQLr37IpA3oko6Mfy6OQaiEIXyv
PifoJ3gvmtYfjC/s/eh0GK40BvT2CD054XIvJfjPGvcC07MYMpsG3ZFRtdcXCUr1
wFGIeHSIbGZt3wd6cFZq0lUuzyOuUnNlUwk5xoDPw6JBV+GMqjaq3Uk+lEIQrZzQ
zV1mq+vq+QKBgDjhts8xz7K+5vXru8+fgB+3v5v9pE5hiDxO+BTZi+qyVtnl3hX3
m5KNWW0HI/HsINRb3SM1enpmzHzVzTJeGx7cqJBXsjp7eTNMErcFPMOiPctTpJMU
PK8VMoEsKLtSe/RrhYkvQD/K11p86rVSFSR73R0NfDB68SuW7MzPn9+NAoGARL1r
pl5QlaqOF4nslJwtgaPxcjqtB6EP1IO85AMZSw8Y0gAqPG75r1MCDS8OUKOHkiYM
NJAPG90gTsItTfOiMvtEeA+9aFVyfWqpE/h32peNm8/mG24S3d6WDNpmX+ZDZNjb
5BB6DdwYC+OGt+uBla0hBvGUtXFG1JKOrT/+YtECgYAunhsHVKdjTVN+yQzzb0TY
tpkZuu4ky9N+GnD03WrkOPRTqCQpnvLwGKrpbHNuiV5K3DL52TiZleH9cmayROmz
cibpE+RtRKLky5oMentP4UMf2KBFJbEFG1JQAWph1HLr3wR1XXT2Tzn66+FP7bSG
ugue5FC7BfuqiXi3oaf9AA==
-----END PRIVATE KEY-----"""

_TEST_SELF_SIGNED_CERT_PEM = """-----BEGIN CERTIFICATE-----
MIIDBjCCAe6gAwIBAgIUBzwg5Th850NB33dSJHm38YvaTF8wDQYJKoZIhvcNAQEL
BQAwFDESMBAGA1UEAwwJbG9jYWxob3N0MCAXDTI2MTIyMzE0MTA1MVoYDzIxMjYx
MTI5MTQxMDUxWjAUMRIwEAYDVQQDDAlsb2NhbGhvc3QwggEiMA0GCSqGSIb3DQEB
AQUAA4IBDwAwggEKAoIBAQCi/05nFov06YrcSfCVLBUQ1bNmco0kv59OONXvKapJ
x61+hut9YEMpL31g5nOEvi2yvl65PTSq35gQ+9J3YTrSQ6XES0mNdmMsm0pipDVj
1LnP8i506ZcYe8bezCb+GNLj68ZQNjYtXqKeGWjGkmB5oV120vyo1U8YKfHH/BRS
Zzmtfb2w/+PLSs3WgjejI21VAoXhzmBRN3XjVY/04mgun4yiP+etUishJEbmyfg9
9gGK2Qvo4lqcrDFisXowULnxZpnauAqhxprpQD3cajWbtbjPkUbhFXPPQy68QPih
P8eJny2BPj8jHMFZO/sIkYLfzOTiijDAcPz9kuDrbfjDAgMBAAGjTjBMMB0GA1Ud
DgQWBBQMp1d+PL/1IdAO3hYdQFS47AdepjAPBgNVHRMBAf8EBTADAQH/MBoGA1Ud
EQQTMBGCCWxvY2FsaG9zdIcEfwAAATANBgkqhkiG9w0BAQsFAAOCAQEAKczsLXQD
jGD1zPamODxssXysrJLFtODOtPPXbGb5Z8ORV3VDCM5FnCFsVWktEl87BTCmf+hW
BLCketP9p+GkRXoaiuOSR7/aZ9xglvx4yJWEKlyWkRAhuAbLd5nL3M+UysuquSZ8
0w2Bruo5c5CXnFUP4wGdw7jcTlC3HEGoGMMabuy5VesTFGP0f4i49oH9p5d+3fXx
BFRiz5mLBaB7s4LxVpFFlIQsANM2GC5wf6w5KvRvpFCip0Q4S9cgUpKRmx5s13uw
eaRzxHbT/C+Ug0p1tZ3hGcGMVvPuIHWotz6EtSk60AGe0Z25IUMi+0je040FFOYx
tfwapD+ge+M/BQ==
-----END CERTIFICATE-----"""


@contextmanager
def _self_signed_tls_server(tmp_path: Path):
    key_path = tmp_path / "self-signed-test-key.pem"
    cert_path = tmp_path / "self-signed-test-cert.pem"
    key_path.write_text(_TEST_SELF_SIGNED_KEY_PEM + "\n", encoding="ascii")
    cert_path.write_text(_TEST_SELF_SIGNED_CERT_PEM + "\n", encoding="ascii")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.settimeout(0.1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(4)
    handshakes: list[bool] = []
    stopping = threading.Event()

    def serve() -> None:
        while not stopping.is_set():
            try:
                connection, _peer = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            handshakes.append(True)
            try:
                with context.wrap_socket(connection, server_side=True) as tls:
                    tls.settimeout(1.0)
                    try:
                        if tls.recv(4096):
                            tls.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")
                    except OSError:
                        pass
            except (ssl.SSLError, OSError):
                try:
                    connection.close()
                except OSError:
                    pass

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield f"https://127.0.0.1:{listener.getsockname()[1]}", handshakes
    finally:
        stopping.set()
        listener.close()
        thread.join(timeout=5)


def test_http_get_real_self_signed_certificate_is_permanent_and_never_retried(tmp_path: Path) -> None:
    sleeps: list[float] = []
    logs: list[str] = []
    with _self_signed_tls_server(tmp_path) as (base, handshakes):
        def check(remaining: float) -> lane.RegistryPlan:
            lane.http_get(base + "/certificate", timeout=remaining)
            raise AssertionError("the untrusted certificate must never produce a registry plan")

        with pytest.raises(lane.ReleaseError, match="TLS certificate verification failed") as caught:
            lane.run_registry_preflight(
                "PyPI", "self-signed certificate", check, require_present=True,
                policy=lane.RetryPolicy(timeout=5.0, initial_delay=2.0, max_delay=4.0, max_attempts=4),
                sleeper=sleeps.append, logger=logs.append,
            )
    assert not isinstance(caught.value, lane.TransientRegistryError)
    assert isinstance(caught.value.__cause__, ssl.SSLCertVerificationError)
    assert sleeps == [] and logs == []
    assert handshakes == [True]


def _raw_http_response(payload: bytes, *, linger: float = 0.0):
    """Write one chosen raw HTTP response on a real loopback socket."""
    def responder(handler, _requests) -> None:
        try:
            handler.connection.sendall(payload)
            if linger:
                time.sleep(linger)
        except OSError:
            pass
        finally:
            handler.close_connection = True
    return responder


@pytest.mark.parametrize(
    "framing,body",
    [
        (b"Content-Length: 5\r\n", b"hello"),
        (b"Content-Length: 5\r\nContent-Length: 0005\r\n", b"hello"),
        (b"Content-Length: 5, 005\r\n", b"hello"),
        (b"Transfer-Encoding: Chunked\r\n", b"5\r\nhello\r\n0\r\n\r\n"),
    ],
    ids=["one-content-length", "consistent-duplicate-lengths", "consistent-comma-lengths", "chunked-case-insensitive"],
)
def test_http_get_accepts_validated_framing_and_uses_the_normalized_length(framing: bytes, body: bytes) -> None:
    payload = b"HTTP/1.1 200 OK\r\n" + framing + b"Connection: keep-alive\r\n\r\n" + body
    with _http_server(_raw_http_response(payload, linger=1.6)) as (base, requests):
        started = time.monotonic()
        response = lane.http_get(base + "/valid-framing", timeout=0.8)
        elapsed = time.monotonic() - started
    assert response == lane.HttpResponse(200, b"hello")
    assert [request["path"] for request in requests] == ["/valid-framing"]
    # EOF arrives only after 1.6 seconds. Returning before that proves the
    # comma-list length was normalized for the bounded reader rather than
    # falling back to read-until-close with http.client's length=None.
    assert elapsed < 0.6, elapsed


def test_http_get_accepts_close_delimited_body_without_content_length_or_transfer_encoding() -> None:
    payload = b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\nhello"
    with _http_server(_raw_http_response(payload)) as (base, requests):
        response = lane.http_get(base + "/until-close", timeout=2.0)
    assert response == lane.HttpResponse(200, b"hello")
    assert [request["path"] for request in requests] == ["/until-close"]

    # R112-SEC-L1: bounded response body cap (MAX_HTTP_RESPONSE_BYTES = 16 MiB) enforced on
    # Content-Length headers, streaming Transfer-Encoding: chunked, and close-delimited reads.
    assert lane.MAX_HTTP_RESPONSE_BYTES == 16 * 1024 * 1024
    over_limit = lane.MAX_HTTP_RESPONSE_BYTES + 1

    # 1) Oversized Content-Length rejected immediately before reading any body bytes.
    oversized_cl = (
        f"HTTP/1.1 200 OK\r\nContent-Length: {over_limit}\r\nConnection: keep-alive\r\n\r\n"
    ).encode("ascii")
    with _http_server(_raw_http_response(oversized_cl, linger=1.2)) as (base, cl_reqs):
        started = time.monotonic()
        with pytest.raises(lane.ReleaseError, match=f"exceeds the {lane.MAX_HTTP_RESPONSE_BYTES} byte limit") as caught_cl:
            lane.http_get(base + "/oversized-cl", timeout=0.7)
        elapsed = time.monotonic() - started
    assert not isinstance(caught_cl.value, lane.TransientRegistryError)
    assert elapsed < 0.45, elapsed
    assert [request["path"] for request in cl_reqs] == ["/oversized-cl"]

    # Oversized Content-Length on non-2xx (404) is also rejected during framing validation before early return.
    oversized_cl_404 = (
        f"HTTP/1.1 404 Not Found\r\nContent-Length: {over_limit}\r\nConnection: close\r\n\r\n"
    ).encode("ascii")
    with _http_server(_raw_http_response(oversized_cl_404)) as (base, cl404_reqs):
        with pytest.raises(lane.ReleaseError, match=f"exceeds the {lane.MAX_HTTP_RESPONSE_BYTES} byte limit") as caught_cl404:
            lane.http_get(base + "/oversized-cl-404", timeout=2.0)
    assert not isinstance(caught_cl404.value, lane.TransientRegistryError)
    assert [request["path"] for request in cl404_reqs] == ["/oversized-cl-404"]

    # Direct _read_bounded_body Content-Length guard (defense-in-depth).
    direct_budget = lane._HttpBudget(5.0, time.monotonic, "http://127.0.0.1/direct-cl")
    with pytest.raises(lane.ReleaseError, match=f"exceeds the {lane.MAX_HTTP_RESPONSE_BYTES} byte limit"):
        lane._read_bounded_body(
            SimpleNamespace(chunked=False, length=over_limit, fp=io.BytesIO(b"")),
            direct_budget,
            "http://127.0.0.1/direct-cl",
            5.0,
        )

    # 2) Oversized chunked single chunk header rejected immediately without reading chunk body.
    oversized_chunk_hdr = (
        f"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nConnection: keep-alive\r\n\r\n{over_limit:x}\r\n"
    ).encode("ascii")
    with _http_server(_raw_http_response(oversized_chunk_hdr, linger=1.2)) as (base, ch_reqs):
        started = time.monotonic()
        with pytest.raises(lane.ReleaseError, match=f"exceeds the {lane.MAX_HTTP_RESPONSE_BYTES} byte limit") as caught_ch:
            lane.http_get(base + "/oversized-chunk-hdr", timeout=0.7)
        elapsed = time.monotonic() - started
    assert not isinstance(caught_ch.value, lane.TransientRegistryError)
    assert elapsed < 0.45, elapsed
    assert [request["path"] for request in ch_reqs] == ["/oversized-chunk-hdr"]

    # 3) Multi-chunk streaming response exceeding 16 MiB rejected with permanent ReleaseError.
    def stream_oversized_chunked(handler, _requests) -> None:
        handler.send_response(200)
        handler.send_header("Transfer-Encoding", "chunked")
        handler.end_headers()
        block = b"a" * 65536
        frame = f"{len(block):x}\r\n".encode("ascii") + block + b"\r\n"
        try:
            for _ in range(258):  # 258 * 64 KiB = 16 MiB + 128 KiB
                handler.wfile.write(frame)
            handler.wfile.write(b"0\r\n\r\n")
            handler.wfile.flush()
        except OSError:
            pass

    with _http_server(stream_oversized_chunked) as (base, mch_reqs):
        with pytest.raises(lane.ReleaseError, match=f"exceeds the {lane.MAX_HTTP_RESPONSE_BYTES} byte limit") as caught_mch:
            lane.http_get(base + "/oversized-multi-chunk", timeout=5.0)
    assert not isinstance(caught_mch.value, lane.TransientRegistryError)
    assert [request["path"] for request in mch_reqs] == ["/oversized-multi-chunk"]

    # 4) Close-delimited streaming response exceeding 16 MiB rejected with permanent ReleaseError.
    def stream_oversized_close(handler, _requests) -> None:
        handler.close_connection = True
        raw_hdr = b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n"
        block = b"b" * 65536
        try:
            handler.connection.sendall(raw_hdr)
            for _ in range(258):  # 258 * 64 KiB = 16 MiB + 128 KiB
                handler.connection.sendall(block)
        except OSError:
            pass

    with _http_server(stream_oversized_close) as (base, close_reqs):
        with pytest.raises(lane.ReleaseError, match=f"exceeds the {lane.MAX_HTTP_RESPONSE_BYTES} byte limit") as caught_close:
            lane.http_get(base + "/oversized-close", timeout=5.0)
    assert not isinstance(caught_close.value, lane.TransientRegistryError)
    assert [request["path"] for request in close_reqs] == ["/oversized-close"]

    # 5) Exact boundary checks via _read_bounded_body(..., max_bytes=16): 16 bytes succeeds, 17 bytes fails.
    exact_chunked = lane._read_bounded_body(
        SimpleNamespace(chunked=True, length=None, fp=io.BytesIO(b"10\r\n" + (b"x" * 16) + b"\r\n0\r\n\r\n")),
        direct_budget,
        "http://127.0.0.1/exact-chunked",
        5.0,
        max_bytes=16,
    )
    assert exact_chunked == b"x" * 16
    exact_close = lane._read_bounded_body(
        SimpleNamespace(chunked=False, length=None, fp=io.BytesIO(b"y" * 16)),
        direct_budget,
        "http://127.0.0.1/exact-close",
        5.0,
        max_bytes=16,
    )
    assert exact_close == b"y" * 16
    over_stream = io.BytesIO(b"z" * 1024)
    with pytest.raises(lane.ReleaseError, match="exceeds the 16 byte limit"):
        lane._read_bounded_body(
            SimpleNamespace(chunked=False, length=None, fp=over_stream),
            direct_budget,
            "http://127.0.0.1/over-close",
            5.0,
            max_bytes=16,
        )
    assert over_stream.tell() <= 17

    # 6) R113-TEST-S1 (M12b): HTTP chunk trailer boundary — 100 trailers succeed, 101 fail.
    assert lane._MAX_HTTP_CHUNK_TRAILERS == 100
    trailers_100 = b"X-Trailer: 1\r\n" * lane._MAX_HTTP_CHUNK_TRAILERS
    trailers_101 = b"X-Trailer: 1\r\n" * (lane._MAX_HTTP_CHUNK_TRAILERS + 1)
    chunked_100 = (
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n"
        b"5\r\nhello\r\n0\r\n" + trailers_100 + b"\r\n"
    )
    with _http_server(_raw_http_response(chunked_100)) as (base, tr100_reqs):
        assert lane.http_get(base + "/trailers-100", timeout=2.0) == lane.HttpResponse(200, b"hello")
    assert [request["path"] for request in tr100_reqs] == ["/trailers-100"]
    chunked_101 = (
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n"
        b"5\r\nhello\r\n0\r\n" + trailers_101 + b"\r\n"
    )
    with _http_server(_raw_http_response(chunked_101)) as (base, tr101_reqs):
        with pytest.raises(lane.ReleaseError, match="too many HTTP chunk trailers") as caught_tr:
            lane.http_get(base + "/trailers-101", timeout=2.0)
    assert not isinstance(caught_tr.value, lane.TransientRegistryError)
    assert [request["path"] for request in tr101_reqs] == ["/trailers-101"]

    # 7) R113-TEST-S3 (M12e): _read_bounded_body rejects negative, bool, and non-int max_bytes; 0 allows empty body.
    for bad_max_bytes in (-1, True, False, "16"):
        with pytest.raises(lane.ReleaseError, match="HTTP response byte limit must be a non-negative integer"):
            lane._read_bounded_body(
                SimpleNamespace(chunked=False, length=0, fp=io.BytesIO(b"")),
                direct_budget,
                "http://127.0.0.1/bad-max-bytes",
                5.0,
                max_bytes=bad_max_bytes,  # type: ignore[arg-type]
            )
    assert (
        lane._read_bounded_body(
            SimpleNamespace(chunked=False, length=0, fp=io.BytesIO(b"")),
            direct_budget,
            "http://127.0.0.1/zero-max-bytes",
            5.0,
            max_bytes=0,
        )
        == b""
    )


def test_http_get_validates_empty_204_framing() -> None:
    valid = b"HTTP/1.1 204 No Content\r\nConnection: close\r\n\r\n"
    with _http_server(_raw_http_response(valid)) as (base, requests):
        assert lane.http_get(base + "/empty", timeout=2.0) == lane.HttpResponse(204, b"")
    assert [request["path"] for request in requests] == ["/empty"]
    zero_length = b"HTTP/1.1 204 No Content\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
    with _http_server(_raw_http_response(zero_length)) as (base, requests):
        assert lane.http_get(base + "/zero-length", timeout=2.0) == lane.HttpResponse(204, b"")
    assert [request["path"] for request in requests] == ["/zero-length"]
    invalid = b"HTTP/1.1 204 No Content\r\nContent-Length: 5\r\nConnection: close\r\n\r\nhello"
    with _http_server(_raw_http_response(invalid)) as (base, requests):
        with pytest.raises(lane.ReleaseError, match="invalid Content-Length for HTTP 204") as caught:
            lane.http_get(base + "/illegal-body", timeout=2.0)
    assert not isinstance(caught.value, lane.TransientRegistryError)
    assert [request["path"] for request in requests] == ["/illegal-body"]


_FRAMING_ERROR_CASES = [
    ("header-without-separator", b"BrokenHeader\r\nContent-Length: 5\r\nConnection: close\r\n\r\nhello", "malformed HTTP response headers"),
    ("space-before-content-length-colon", b"Content-Length : 5\r\nConnection: close\r\n\r\nhello", "malformed HTTP response headers"),
    ("empty-content-length", b"Content-Length: \r\nConnection: close\r\n\r\nhello", "invalid Content-Length header"),
    ("non-digit-content-length", b"Content-Length: nope\r\nConnection: close\r\n\r\nhello", "invalid Content-Length header"),
    ("signed-positive-content-length", b"Content-Length: +5\r\nConnection: close\r\n\r\nhello", "invalid Content-Length header"),
    ("negative-content-length", b"Content-Length: -1\r\nConnection: close\r\n\r\nhello", "invalid Content-Length header"),
    ("internal-space-content-length", b"Content-Length: 5 5\r\nConnection: close\r\n\r\nhello", "invalid Content-Length header"),
    ("conflicting-duplicate-lengths", b"Content-Length: 5\r\nContent-Length: 6\r\nConnection: close\r\n\r\nhello", "conflicting Content-Length headers"),
    ("conflicting-comma-lengths", b"Content-Length: 5, 6\r\nConnection: close\r\n\r\nhello", "conflicting Content-Length headers"),
    ("conflicting-mixed-lengths", b"Content-Length: 5, 5\r\nContent-Length: 6\r\nConnection: close\r\n\r\nhello", "conflicting Content-Length headers"),
    ("transfer-encoding-plus-length", b"Transfer-Encoding: chunked\r\nContent-Length: 5\r\nConnection: close\r\n\r\nhello", "ambiguous HTTP response framing"),
    ("gzip-transfer-coding", b"Transfer-Encoding: gzip\r\nConnection: close\r\n\r\nhello", "unsupported HTTP Transfer-Encoding"),
    ("stacked-transfer-codings", b"Transfer-Encoding: gzip, chunked\r\nConnection: close\r\n\r\nhello", "unsupported HTTP Transfer-Encoding"),
    ("repeated-chunked-header", b"Transfer-Encoding: chunked\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n0\r\n\r\n", "unsupported HTTP Transfer-Encoding"),
    ("comma-repeated-chunked", b"Transfer-Encoding: chunked, chunked\r\nConnection: close\r\n\r\n0\r\n\r\n", "unsupported HTTP Transfer-Encoding"),
    ("empty-transfer-encoding", b"Transfer-Encoding: \r\nConnection: close\r\n\r\nhello", "unsupported HTTP Transfer-Encoding"),
]


@pytest.mark.parametrize(
    "headers,error",
    [(headers, error) for _name, headers, error in _FRAMING_ERROR_CASES],
    ids=[name for name, _headers, _error in _FRAMING_ERROR_CASES],
)
def test_http_get_rejects_raw_malformed_or_ambiguous_framing(headers: bytes, error: str) -> None:
    payload = b"HTTP/1.1 200 OK\r\n" + headers
    with _http_server(_raw_http_response(payload)) as (base, requests):
        with pytest.raises(lane.ReleaseError, match=error) as caught:
            lane.http_get(base + "/malformed", timeout=2.0)
    assert not isinstance(caught.value, lane.TransientRegistryError)
    assert [request["path"] for request in requests] == ["/malformed"]


@pytest.mark.parametrize(
    "status,reason,headers,error",
    [
        ("302", "Found", b"Location: /must-not-be-requested\r\nTransfer-Encoding: chunked\r\nContent-Length: 5\r\nConnection: close\r\n", "ambiguous HTTP response framing"),
        ("404", "Not Found", b"Content-Length: 5\r\nContent-Length: 6\r\nConnection: close\r\n", "conflicting Content-Length headers"),
        ("500", "Server Error", b"Content-Length: +7\r\nConnection: close\r\n", "invalid Content-Length header"),
    ],
    ids=["redirect-te-plus-cl", "not-found-conflicting-cl", "server-error-signed-cl"],
)
def test_http_get_validates_framing_before_non_success_status_classification(
    status: str, reason: str, headers: bytes, error: str
) -> None:
    payload = f"HTTP/1.1 {status} {reason}\r\n".encode("ascii") + headers + b"\r\n"
    with _http_server(_raw_http_response(payload)) as (base, requests):
        with pytest.raises(lane.ReleaseError, match=error) as caught:
            lane.http_get(base + "/non-success-malformed", timeout=2.0)
    assert not isinstance(caught.value, lane.TransientRegistryError)
    assert "redirect refused" not in str(caught.value)
    assert [request["path"] for request in requests] == ["/non-success-malformed"]


def test_http_framing_error_is_permanent_and_registry_preflight_never_retries_it() -> None:
    sleeping: list[float] = []
    logs: list[str] = []
    payload = (
        b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\nContent-Length: 6\r\n"
        b"Connection: close\r\n\r\nhello"
    )
    with _http_server(_raw_http_response(payload)) as (base, requests):
        def check(remaining: float) -> lane.RegistryPlan:
            lane.http_get(base + "/permanent-error", timeout=remaining)
            raise AssertionError("malformed framing must never produce a registry plan")

        with pytest.raises(lane.ReleaseError, match="conflicting Content-Length headers") as caught:
            lane.run_registry_preflight(
                "PyPI", "malformed framing", check, require_present=True,
                policy=lane.RetryPolicy(timeout=10.0, initial_delay=2.0, max_delay=4.0, max_attempts=4),
                sleeper=sleeping.append, logger=logs.append,
            )
    assert not isinstance(caught.value, lane.TransientRegistryError)
    assert sleeping == [] and logs == []
    assert [request["path"] for request in requests] == ["/permanent-error"]

@pytest.mark.parametrize(
    "transfer_encoding",
    [
        b"Transfer-Encoding: chunked\r\n",
        b"Transfer-Encoding: Chunked\r\n",
        b"Transfer-Encoding: gzip\r\n",
        b"Transfer-Encoding: gzip, chunked\r\n",
        b"Transfer-Encoding: chunked\r\nTransfer-Encoding: chunked\r\n",
        b"Transfer-Encoding: chunked, chunked\r\n",
        b"Transfer-Encoding: chunked\r\nContent-Length: 0\r\n",
        b"Transfer-Encoding: \r\n",
    ],
    ids=[
        "chunked", "chunked-mixed-case", "gzip", "stacked-codings", "repeated-header",
        "comma-repeated", "chunked-plus-zero-length", "empty-transfer-encoding",
    ],
)
def test_http_get_rejects_any_transfer_encoding_on_204_promptly_and_permanently(
    transfer_encoding: bytes,
) -> None:
    # Keep the socket open after the header block. The old path left
    # response.chunked=True and tried to read a nonexistent chunked body,
    # blocking until timeout. A permanent framing rejection must happen before
    # any body read and must not depend on the peer closing the connection.
    payload = (
        b"HTTP/1.1 204 No Content\r\n" + transfer_encoding
        + b"Connection: keep-alive\r\n\r\n"
    )
    with _http_server(_raw_http_response(payload, linger=1.2)) as (base, requests):
        started = time.monotonic()
        with pytest.raises(lane.ReleaseError, match="invalid Transfer-Encoding for HTTP 204") as caught:
            lane.http_get(base + "/forbidden-transfer-coding", timeout=0.7)
        elapsed = time.monotonic() - started
    assert not isinstance(caught.value, lane.TransientRegistryError)
    assert elapsed < 0.45, elapsed
    assert [request["path"] for request in requests] == ["/forbidden-transfer-coding"]


def test_http_get_rejects_204_transfer_encoding_without_registry_preflight_retry() -> None:
    sleeping: list[float] = []
    logs: list[str] = []
    payload = (
        b"HTTP/1.1 204 No Content\r\nTransfer-Encoding: chunked\r\n"
        b"Connection: keep-alive\r\n\r\n"
    )
    with _http_server(_raw_http_response(payload, linger=1.2)) as (base, requests):
        def check(remaining: float) -> lane.RegistryPlan:
            lane.http_get(base + "/forbidden-transfer-coding", timeout=remaining)
            raise AssertionError("HTTP 204 with Transfer-Encoding must never produce a registry plan")

        started = time.monotonic()
        with pytest.raises(lane.ReleaseError, match="invalid Transfer-Encoding for HTTP 204") as caught:
            lane.run_registry_preflight(
                "npm", "HTTP 204 transfer coding", check, require_present=True,
                policy=lane.RetryPolicy(timeout=5.0, initial_delay=1.0, max_delay=2.0, max_attempts=4),
                sleeper=sleeping.append, logger=logs.append,
            )
        elapsed = time.monotonic() - started
    assert not isinstance(caught.value, lane.TransientRegistryError)
    assert sleeping == [] and logs == []
    assert elapsed < 0.45, elapsed
    assert [request["path"] for request in requests] == ["/forbidden-transfer-coding"]
