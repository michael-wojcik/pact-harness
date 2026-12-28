#!/usr/bin/env python3
"""Fail-closed release control plane for pact-harness (stdlib only).

The release lane runs automatically only for pushes to `main`.  This module
owns the decisions that must be testable without a live GitHub, PyPI or npm
account:

* manifest versions must agree and be a strict stable semver;
* the merged commit must be a valid next release, or an exact same-commit
  recovery of an already-existing `vX.Y.Z` tag (even when a newer stable tag
  exists, so release assets can be repaired; registry publishing is guarded
  separately because an old package must never move a dist-tag backwards);
* a PR/branch must carry a version strictly ahead of every published stable tag;
* CHANGELOG sections are validated and extracted without a fallback;
* registry and GitHub release state are compared byte-for-byte before any
  irreversible mutation.

All network and git mutations happen through the CLI subcommands used by the
workflows.  Tests inject fakes for HTTP and packers, and use temporary git
repositories for tag creation/push.
"""

from __future__ import annotations

import argparse
import ast
import base64
import binascii
import hashlib
import http.client
import inspect
import io
import ipaddress
import json
import math
import os
import re
import selectors
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.parse as urlparse
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

STABLE_SEMVER_PATTERN = r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
STABLE_SEMVER_RE = re.compile(r"^" + STABLE_SEMVER_PATTERN + r"$")
SHA_RE = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")
HEX_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
ARTIFACT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")
NPM_PACKAGE_RE = re.compile(r"^(@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
REMOTE_RE = re.compile(r"^(?!-)[A-Za-z0-9._-]+$")
OUTPUT_KEY_RE = re.compile(r"^[a-z][a-z0-9_]*$")
VERSION_LIKE_TAG_RE = re.compile(r"^[vV]?[0-9]")
PYPI_PROJECT = "pact-harness"
NPM_PACKAGE = "@pact-harness/dsh"
NPM_REGISTRY = "https://registry.npmjs.org"
PYPI_API_BASE = "https://pypi.org"
GITHUB_API_BASE = "https://api.github.com"
GITHUB_USER_AGENT = "pact-harness-release-lane"
RETRY_TIMEOUT_SECONDS = 600.0
RETRY_INITIAL_DELAY_SECONDS = 5.0
RETRY_MAX_DELAY_SECONDS = 60.0
RETRY_MAX_ATTEMPTS = 32
PYPI_SIMPLE_MEDIA_TYPE = "application/vnd.pypi.simple.v1+json"


class ReleaseError(RuntimeError):
    """A release invariant did not hold; the lane must fail closed."""


class TransientRegistryError(ReleaseError):
    """A transport, timeout or retryable HTTP failure while reading a registry."""


def _is_transient_status(status: int) -> bool:
    return status in (408, 425, 429) or 500 <= status <= 599


@dataclass(frozen=True)
class RetryPolicy:
    """A bounded wait for registry propagation after a publish.

    The defaults allow ten minutes: 5, 10, 20, 40, then capped 60 second
    intervals (the last interval is clipped to the remaining deadline).  Both
    the deadline and the attempt cap are hard bounds.
    """

    timeout: float = RETRY_TIMEOUT_SECONDS
    initial_delay: float = RETRY_INITIAL_DELAY_SECONDS
    max_delay: float = RETRY_MAX_DELAY_SECONDS
    max_attempts: int = RETRY_MAX_ATTEMPTS

    def __post_init__(self) -> None:
        for name in ("timeout", "initial_delay", "max_delay"):
            value = getattr(self, name)
            if (
                not isinstance(value, (int, float))
                or isinstance(value, bool)
                or not math.isfinite(value)
                or value <= 0
            ):
                raise ReleaseError(f"{name} must be a finite positive number")
        if (
            not isinstance(self.max_attempts, int)
            or isinstance(self.max_attempts, bool)
            or self.max_attempts < 1
        ):
            raise ReleaseError("max_attempts must be a positive integer")

    @classmethod
    def from_args(cls, args: argparse.Namespace) -> "RetryPolicy":
        return cls(
            timeout=args.wait_timeout,
            initial_delay=args.initial_delay,
            max_delay=args.max_delay,
            max_attempts=args.max_attempts,
        )


# ---------------------------------------------------------------------------
# Versions and manifests
# ---------------------------------------------------------------------------


def parse_stable_semver(value: object) -> tuple[int, int, int]:
    """Parse strict stable semver (no v prefix, prerelease or leading zero)."""
    if not isinstance(value, str):
        raise ReleaseError(f"version is not a string: {value!r}")
    if STABLE_SEMVER_RE.fullmatch(value) is None:
        raise ReleaseError(f"not a strict stable semver: {value!r}")
    try:
        major, minor, patch = (int(part) for part in value.split("."))
    except (TypeError, ValueError) as exc:
        raise ReleaseError(f"not a strict stable semver: {value!r}") from exc
    return (major, minor, patch)


def stable_version_from_tag(tag: object) -> str | None:
    """Return the version for a strict `vN.N.N` tag, else None."""
    if not isinstance(tag, str) or not tag.startswith("v"):
        return None
    version = tag[1:]
    if STABLE_SEMVER_RE.fullmatch(version) is None:
        return None
    return version


def validate_tag(tag: object) -> str:
    version = stable_version_from_tag(tag)
    if version is None:
        raise ReleaseError(f"not a strict stable release tag: {tag!r}")
    parse_stable_semver(version)
    return version


def validate_sha(value: object) -> str:
    if not isinstance(value, str) or SHA_RE.fullmatch(value) is None:
        raise ReleaseError(f"not a full lowercase git object id: {value!r}")
    return value


def read_pyproject_version(path: Path) -> str:
    try:
        data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError, ValueError) as exc:
        raise ReleaseError(f"cannot read pyproject.toml at {path}: {exc}") from exc
    project = data.get("project")
    if not isinstance(project, dict) or "version" not in project:
        raise ReleaseError(f"{path} has no project.version")
    version = project["version"]
    parse_stable_semver(version)
    return version


def read_json_version(path: Path, key: str = "version") -> str:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        raise ReleaseError(f"cannot read JSON manifest at {path}: {exc}") from exc
    if not isinstance(data, dict) or key not in data:
        raise ReleaseError(f"{path} has no {key!r} field")
    version = data[key]
    parse_stable_semver(version)
    return version


def read_package_version(path: Path) -> str:
    """Read __version__ from a Python literal assignment, never computed code."""
    path = Path(path)
    try:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
    except (OSError, SyntaxError, ValueError) as exc:
        raise ReleaseError(f"cannot parse package module at {path}: {exc}") from exc
    found: list[str] = []
    for node in tree.body:
        targets: list[str] = []
        value: ast.expr | None = None
        if isinstance(node, ast.Assign):
            targets = [target.id for target in node.targets if isinstance(target, ast.Name)]
            value = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            targets = [node.target.id]
            value = node.value
        else:
            continue
        if "__version__" not in targets:
            continue
        if value is None:
            raise ReleaseError(f"{path}: __version__ is not assigned a literal string")
        try:
            literal = ast.literal_eval(value)
        except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError) as exc:
            raise ReleaseError(f"{path}: __version__ is not a literal string: {exc}") from exc
        if not isinstance(literal, str):
            raise ReleaseError(f"{path}: __version__ must be a string literal, got {type(literal).__name__}")
        parse_stable_semver(literal)
        found.append(literal)
    if not found:
        raise ReleaseError(f"{path}: no top-level __version__ assignment")
    if len(set(found)) != 1:
        raise ReleaseError(f"{path}: conflicting __version__ assignments: {sorted(set(found))}")
    return found[0]


def read_manifest_versions(root: Path) -> dict[str, str]:
    root = Path(root)
    return {
        "harness": read_pyproject_version(root / "python" / "pyproject.toml"),
        "adapter": read_json_version(root / "adapters" / "dsh" / "package.json"),
        "package": read_package_version(root / "python" / "src" / "pact_harness" / "__init__.py"),
    }


def resolve_manifest_version(root: Path) -> str:
    """Return the single agreed manifest version, or fail closed."""
    versions = read_manifest_versions(root)
    if len(set(versions.values())) != 1:
        detail = ", ".join(f"{name}={value}" for name, value in versions.items())
        raise ReleaseError(f"manifest versions disagree: {detail}")
    version = next(iter(versions.values()))
    parse_stable_semver(version)
    return version


# ---------------------------------------------------------------------------
# Remote tag parsing and release decisions
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RemoteTag:
    name: str
    object_sha: str
    peeled_sha: str | None = None

    @property
    def commit_sha(self) -> str:
        # An annotated tag advertises a peeled commit; a lightweight tag points
        # straight at the commit.  Only the peeled object proves the commit.
        return self.peeled_sha if self.peeled_sha is not None else self.object_sha


@dataclass(frozen=True)
class TagState:
    stable: Mapping[str, RemoteTag]
    malformed: tuple[str, ...] = ()

    def max_version(self) -> str | None:
        if not self.stable:
            return None
        return max(self.stable, key=lambda version: parse_stable_semver(version))

    def max_tag(self) -> str | None:
        version = self.max_version()
        return None if version is None else "v" + version


def parse_tag_listing(text: str) -> list[RemoteTag]:
    """Parse `git ls-remote --tags` output, including ^{} peeled entries."""
    if not isinstance(text, str):
        raise ReleaseError("tag listing is not text")
    entries: dict[str, dict[str, str | None]] = {}
    for line_number, raw in enumerate(text.splitlines(), 1):
        if not raw.strip():
            continue
        if "\t" not in raw:
            raise ReleaseError(f"malformed tag listing line {line_number}: missing tab")
        sha, separator, ref = raw.partition("\t")
        if not separator:
            raise ReleaseError(f"malformed tag listing line {line_number}: missing tab")
        if SHA_RE.fullmatch(sha) is None:
            raise ReleaseError(f"malformed tag listing line {line_number}: invalid object id")
        if any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in ref):
            raise ReleaseError(f"malformed tag listing line {line_number}: invalid ref characters")
        if not ref.startswith("refs/tags/"):
            raise ReleaseError(f"malformed tag listing line {line_number}: not a tag ref")
        name = ref[len("refs/tags/") :]
        peeled = name.endswith("^{}")
        if peeled:
            name = name[:-3]
        if not name:
            raise ReleaseError(f"malformed tag listing line {line_number}: empty tag name")
        entry = entries.setdefault(name, {"object": None, "peeled": None})
        field = "peeled" if peeled else "object"
        if entry[field] is not None and entry[field] != sha:
            raise ReleaseError(f"conflicting tag listing entry for {name!r}")
        if entry[field] is not None:
            raise ReleaseError(f"duplicate tag listing entry for {name!r}")
        entry[field] = sha
    tags: list[RemoteTag] = []
    for name in sorted(entries):
        entry = entries[name]
        if entry["object"] is None:
            raise ReleaseError(f"peeled entry without tag object for {name!r}")
        tags.append(RemoteTag(name=name, object_sha=str(entry["object"]), peeled_sha=entry["peeled"]))
    return tags


def classify_tags(tags: list[RemoteTag]) -> TagState:
    """Keep strict stable vN.N.N tags; fail closed on malformed version tags."""
    stable: dict[str, RemoteTag] = {}
    malformed: list[str] = []
    for tag in tags:
        if not isinstance(tag, RemoteTag):
            raise ReleaseError("tag collection contains a non-RemoteTag entry")
        version = stable_version_from_tag(tag.name)
        if version is not None:
            stable[version] = tag
        elif VERSION_LIKE_TAG_RE.match(tag.name) is not None:
            malformed.append(tag.name)
    if malformed:
        raise ReleaseError("malformed version-like release tag refs: " + ", ".join(sorted(malformed)))
    return TagState(stable=stable, malformed=tuple(sorted(malformed)))


@dataclass(frozen=True)
class Decision:
    mode: str
    decision: str
    action: str
    version: str
    tag: str
    event_sha: str
    max_tag: str | None
    tag_commit: str | None
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PrReadiness:
    ready: bool
    version: str
    max_tag: str | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _tag_state_from_text(tags_text: str) -> TagState:
    return classify_tags(parse_tag_listing(tags_text))


def decide_release(
    root: Path,
    tags_text: str,
    *,
    event_sha: str,
) -> Decision:
    """Decide create/recovery for a merged push to main (never a tag event)."""
    event_sha = validate_sha(event_sha)
    candidate = resolve_manifest_version(root)
    candidate_parts = parse_stable_semver(candidate)
    state = _tag_state_from_text(tags_text)
    max_version = state.max_version()
    max_tag = state.max_tag()
    target_tag = "v" + candidate
    target = state.stable.get(candidate)

    if target is not None:
        commit = target.commit_sha
        if commit != event_sha:
            raise ReleaseError(
                f"tag {target_tag} resolves to {commit}, not the event commit {event_sha}"
            )
        if max_version is not None and candidate_parts < parse_stable_semver(max_version):
            reason = (
                f"existing stable tag {target_tag} already points at the event commit; "
                f"newer stable tag {max_tag} exists, so only release asset recovery is allowed "
                "and registry publishing remains guarded separately"
            )
        else:
            reason = "highest stable tag already points at the event commit; recover without moving it"
        return Decision(
            mode="main",
            decision="recovery",
            action="reuse-tag",
            version=candidate,
            tag=target_tag,
            event_sha=event_sha,
            max_tag=max_tag,
            tag_commit=commit,
            reason=reason,
        )

    if max_version is None or candidate_parts > parse_stable_semver(max_version):
        return Decision(
            mode="main",
            decision="create",
            action="create-tag",
            version=candidate,
            tag=target_tag,
            event_sha=event_sha,
            max_tag=max_tag,
            tag_commit=None,
            reason=(
                f"manifest version {candidate} is ahead of every stable release tag"
                if max_tag is None
                else f"manifest version {candidate} is ahead of {max_tag}"
            ),
        )
    raise ReleaseError(
        f"stale version {candidate}: highest stable release tag is {max_tag} and no "
        f"existing {target_tag} tag points at the event commit; a lower version is never "
        "first released or republished"
    )


def check_pr(root: Path, tags_text: str) -> PrReadiness:
    """PR readiness: version ahead of every stable tag and nonempty release notes."""
    candidate = resolve_manifest_version(root)
    state = _tag_state_from_text(tags_text)
    max_version = state.max_version()
    max_tag = state.max_tag()
    if max_version is not None and parse_stable_semver(candidate) <= parse_stable_semver(max_version):
        raise ReleaseError(
            f"version {candidate} must be strictly greater than highest stable release tag {max_tag}"
        )
    # Catch a missing, duplicate, or empty section on the PR before merge. The
    # release lane still extracts and validates the same notes at publish time.
    changelog_notes_from_root(root, candidate)
    return PrReadiness(ready=True, version=candidate, max_tag=max_tag)


@dataclass(frozen=True)
class PublishOrder:
    version: str
    tag: str
    max_tag: str
    event_sha: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


def check_publish_order(
    root: Path,
    tags_text: str,
    *,
    version: str,
    event_sha: str,
) -> PublishOrder:
    """Refuse registry publishing from an old workflow run after a newer release.

    The remote check is not atomic with the registry publish that follows it.
    It prevents an already-observable newer stable tag from letting an old
    job move npm's default ``latest`` dist-tag backwards; it is not a lock.
    """
    parse_stable_semver(version)
    event_sha = validate_sha(event_sha)
    manifest_version = resolve_manifest_version(root)
    if manifest_version != version:
        raise ReleaseError(
            f"publish job version {version} does not match checked-out manifest version {manifest_version}"
        )
    state = _tag_state_from_text(tags_text)
    tag = "v" + version
    target = state.stable.get(version)
    if target is None:
        raise ReleaseError(f"refusing to publish {version}: remote tag {tag} does not exist")
    max_version = state.max_version()
    max_tag = state.max_tag()
    if max_version is None or max_tag is None:
        raise ReleaseError(f"remote tag state has no highest stable tag for {tag}")
    if parse_stable_semver(version) < parse_stable_semver(max_version):
        raise ReleaseError(
            f"refusing to publish {tag} from an older workflow run: higher stable tag {max_tag} already exists"
        )
    if target.commit_sha != event_sha:
        raise ReleaseError(
            f"refusing to publish {tag}: tag resolves to {target.commit_sha}, not the workflow commit {event_sha}"
        )
    return PublishOrder(version=version, tag=tag, max_tag=max_tag, event_sha=event_sha)


def decision_outputs(decision: Decision) -> dict[str, str]:
    return {
        "decision": decision.decision,
        "action": decision.action,
        "version": decision.version,
        "tag": decision.tag,
        "event_sha": decision.event_sha,
        "max_tag": decision.max_tag or "",
    }


# ---------------------------------------------------------------------------
# CHANGELOG notes
# ---------------------------------------------------------------------------

_CHANGELOG_END_RE = re.compile(r"^#{1,2}(?:[ \t]|$)", re.MULTILINE)


def changelog_notes(text: str, version: str) -> str:
    """Extract the nonempty ## vVERSION section up to the next #/## heading."""
    parse_stable_semver(version)
    if not isinstance(text, str):
        raise ReleaseError("CHANGELOG is not text")
    heading = re.compile(r"^## v" + re.escape(version) + r"(?=$|\s|:(?:\s|$))", re.MULTILINE)
    matches = list(heading.finditer(text))
    if not matches:
        raise ReleaseError(f"CHANGELOG has no '## v{version}' section")
    if len(matches) > 1:
        raise ReleaseError(f"CHANGELOG has more than one '## v{version}' section")
    match = matches[0]
    line_end = text.find("\n", match.end())
    body_start = len(text) if line_end == -1 else line_end + 1
    following = _CHANGELOG_END_RE.search(text, body_start)
    end = following.start() if following is not None else len(text)
    notes = text[body_start:end].strip()
    if not notes:
        raise ReleaseError(f"CHANGELOG section '## v{version}' is empty")
    return notes


def changelog_notes_from_root(root: Path, version: str) -> str:
    parse_stable_semver(version)
    path = Path(root) / "CHANGELOG.md"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ReleaseError(f"cannot read CHANGELOG at {path}: {exc}") from exc
    return changelog_notes(text, version)


# ---------------------------------------------------------------------------
# GitHub Actions output and JSON files
# ---------------------------------------------------------------------------


def write_github_output(path: str | Path, values: Mapping[str, str]) -> None:
    """Append validated single-line key=value pairs to a GITHUB_OUTPUT file."""
    if not isinstance(values, Mapping):
        raise ReleaseError("GitHub output values must be a mapping")
    rendered: list[str] = []
    for key, value in values.items():
        if not isinstance(key, str) or OUTPUT_KEY_RE.fullmatch(key) is None:
            raise ReleaseError(f"invalid GitHub output key: {key!r}")
        if not isinstance(value, str) or any(char in value for char in ("\n", "\r", "\0")):
            raise ReleaseError(f"invalid GitHub output value for {key}")
        rendered.append(f"{key}={value}\n")
    try:
        with Path(path).open("a", encoding="utf-8", newline="") as handle:
            handle.write("".join(rendered))
    except OSError as exc:
        raise ReleaseError(f"cannot write GitHub output at {path}: {exc}") from exc


def _write_text(path: Path, content: str) -> None:
    try:
        Path(path).write_text(content, encoding="utf-8")
    except OSError as exc:
        raise ReleaseError(f"cannot write {path}: {exc}") from exc


def _read_json_file(path: str | Path, what: str) -> Any:
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise ReleaseError(f"cannot read {what} at {path}: {exc}") from exc
    try:
        return json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise ReleaseError(f"{what} at {path} is not valid JSON: {exc}") from exc


def _decode_json(body: bytes, what: str) -> Any:
    """Decode UTF-8 JSON bytes into Python objects, raising permanent ReleaseError.

    UnicodeDecodeError, JSON ValueError, and deeply nested RecursionError all fail closed.
    """
    if not isinstance(body, (bytes, bytearray)):
        raise ReleaseError(f"{what} response body is not bytes")
    try:
        return json.loads(bytes(body).decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise ReleaseError(f"{what} is not valid JSON: {exc}") from exc


def _load_decision(path: str | Path) -> dict[str, Any]:
    data = _read_json_file(path, "release decision")
    if not isinstance(data, dict):
        raise ReleaseError(f"release decision at {path} is not an object")
    required = ("mode", "decision", "action", "version", "tag", "event_sha", "max_tag", "tag_commit", "reason")
    for key in required:
        if key not in data:
            raise ReleaseError(f"release decision at {path} is missing {key!r}")
    if data["mode"] != "main":
        raise ReleaseError("release decision has an invalid mode")
    if data["decision"] not in ("create", "recovery"):
        raise ReleaseError("release decision has an invalid decision")
    if data["action"] not in ("create-tag", "reuse-tag"):
        raise ReleaseError("release decision has an invalid action")
    if (data["decision"], data["action"]) not in (("create", "create-tag"), ("recovery", "reuse-tag")):
        raise ReleaseError("release decision action does not match its decision")
    version = data["version"]
    parse_stable_semver(version)
    if data["tag"] != "v" + version:
        raise ReleaseError("release decision tag does not match version")
    validate_sha(data["event_sha"])
    if data["max_tag"] is not None:
        validate_tag(data["max_tag"])
    if data["tag_commit"] is not None:
        validate_sha(data["tag_commit"])
    if data["decision"] == "create" and data["tag_commit"] is not None:
        raise ReleaseError("a create decision cannot carry a tag commit")
    if data["decision"] == "recovery" and data["tag_commit"] is None:
        raise ReleaseError("a recovery decision must carry the resolved tag commit")
    if data["decision"] == "recovery" and data["tag_commit"] != data["event_sha"]:
        raise ReleaseError("a recovery decision must reuse a tag at the event commit")
    if not isinstance(data["reason"], str) or not data["reason"].strip():
        raise ReleaseError("release decision has no reason")
    return data


_DECISION_COMPARE_KEYS = ("mode", "decision", "action", "version", "tag", "event_sha", "max_tag", "tag_commit")


def compare_decisions(first: str | Path, second: str | Path) -> None:
    left = _load_decision(first)
    right = _load_decision(second)
    differing = [key for key in _DECISION_COMPARE_KEYS if left.get(key) != right.get(key)]
    if differing:
        detail = ", ".join(f"{key}: {left.get(key)!r} != {right.get(key)!r}" for key in differing)
        raise ReleaseError(f"release decision changed between checks: {detail}")


# ---------------------------------------------------------------------------
# Artifacts and registry planning
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Artifact:
    name: str
    size: int
    sha256: str
    path: Path

    def digest(self) -> str:
        return "sha256:" + self.sha256


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: bytes


# A synchronous blocking recv can consume at most the socket timeout configured
# for that call. The raw reader below recomputes and installs the remaining
# total budget before EVERY low-level receive, including status-line and header
# parsing inside http.client. A slow drip therefore cannot reset a fresh idle
# allowance and outlive the request deadline.
_REQUEST_HEADER_NAME_RE = re.compile("^[!#$%&'*+\\-.^_`|~0-9A-Za-z]+$")
_RESERVED_REQUEST_HEADERS = frozenset({"host", "connection", "content-length", "transfer-encoding"})
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
MAX_HTTP_RESPONSE_BYTES = 16 * 1024 * 1024
_MAX_HTTP_CHUNK_TRAILERS = 100


def _clock_reading(clock_fn: Callable[[], float]) -> float:
    value = clock_fn()
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
        raise ReleaseError("monotonic clock must return a finite number")
    return float(value)


class _MonotonicObservation:
    """High-water elapsed time; a backwards clock jump cannot grant new budget."""

    def __init__(self, clock_fn: Callable[[], float]) -> None:
        self._clock_fn = clock_fn
        started = _clock_reading(clock_fn)
        self._started = started
        self._high = started

    def elapsed(self) -> float:
        current = _clock_reading(self._clock_fn)
        if current > self._high:
            self._high = current
        return max(0.0, self._high - self._started)


class _HttpBudget:
    """One absolute monotonic budget shared by connect, TLS, headers and body."""

    def __init__(self, timeout: float, clock_fn: Callable[[], float], url: str) -> None:
        self.timeout = float(timeout)
        self.url = url
        self.observation = _MonotonicObservation(clock_fn)

    def remaining(self, phase: str) -> float:
        remaining = self.timeout - self.observation.elapsed()
        if remaining <= 0:
            raise TransientRegistryError(
                f"registry/API request timed out for {self.url}: {phase} exceeded the {self.timeout:g}s total deadline"
            )
        return remaining


class _DeadlineSocketReader(io.RawIOBase):
    """Raw socket reader that charges every recv to the one request budget."""

    def __init__(self, sock: Any, budget: _HttpBudget) -> None:
        super().__init__()
        self._sock = sock
        self._budget = budget
        self._phase = "response receipt (status line, headers or body)"

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        view = memoryview(buffer).cast("B")
        if not len(view):
            return 0
        remaining = self._budget.remaining(self._phase)
        try:
            self._sock.settimeout(remaining)
            count = self._sock.recv_into(view)
        except TimeoutError as exc:
            raise TransientRegistryError(
                f"registry/API request timed out for {self._budget.url}: {self._phase} exceeded the {self._budget.timeout:g}s total deadline"
            ) from exc
        # Data that arrives after the deadline is a timeout, even if the peer
        # closed the response or sent its last status/header/body byte.
        self._budget.remaining(self._phase)
        return count


class _BufferedResponseSocket:
    """Adapter supplying http.client an already deadline-aware buffered reader."""

    def __init__(self, reader: io.BufferedReader) -> None:
        self._reader = reader

    def makefile(self, mode: str) -> io.BufferedReader:
        return self._reader


def _open_deadline_socket(host: str, port: int, budget: _HttpBudget) -> Any:
    """Resolve and connect, charging DNS completion and each address attempt."""
    budget.remaining("connection")
    try:
        addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as exc:
        raise TransientRegistryError(f"registry/API request failed for {budget.url}: {exc}") from exc
    budget.remaining("connection")
    if not addresses:
        raise TransientRegistryError(f"registry/API request failed for {budget.url}: no addresses for host")
    last_error: OSError | None = None
    for family, socktype, protocol, _, address in addresses:
        remaining = budget.remaining("connection")
        candidate: Any = None
        try:
            candidate = socket.socket(family, socktype, protocol)
            candidate.settimeout(remaining)
            candidate.connect(address)
        except OSError as exc:
            last_error = exc
            if candidate is not None:
                candidate.close()
            # A timeout or later address failure is charged against the same
            # budget before deciding whether another address may be tried.
            budget.remaining("connection")
            continue
        try:
            budget.remaining("connection")
            try:
                candidate.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
        except BaseException:
            candidate.close()
            raise
        return candidate
    raise TransientRegistryError(f"registry/API request failed for {budget.url}: {last_error}") from last_error


def _wrap_deadline_tls(sock: Any, host: str, budget: _HttpBudget) -> Any:
    """Authenticate TLS with nonblocking handshake steps inside the budget."""
    context = ssl.create_default_context()
    tls: Any = None
    try:
        tls = context.wrap_socket(sock, server_hostname=host, do_handshake_on_connect=False)
        tls.setblocking(False)
        selector = selectors.DefaultSelector()
        try:
            while True:
                remaining = budget.remaining("TLS handshake")
                try:
                    tls.do_handshake()
                    budget.remaining("TLS handshake")
                    tls.setblocking(True)
                    return tls
                except ssl.SSLWantReadError:
                    event = selectors.EVENT_READ
                except ssl.SSLWantWriteError:
                    event = selectors.EVENT_WRITE
                selector.register(tls, event)
                try:
                    ready = selector.select(remaining)
                finally:
                    selector.unregister(tls)
                if not ready:
                    # selector may wake a hair early on some platforms.
                    budget.remaining("TLS handshake")
        finally:
            selector.close()
    except BaseException:
        if tls is not None:
            tls.close()
        elif sock is not None:
            sock.close()
        raise


def _is_loopback_host(host: str) -> bool:
    """Return True only for loopback hosts (localhost, 127.0.0.1, or canonical ::1)."""
    normalized = host.strip().lower()
    if normalized.startswith("[") and normalized.endswith("]"):
        normalized = normalized[1:-1]
    if normalized in _LOOPBACK_HOSTS:
        return True
    try:
        address = ipaddress.ip_address(normalized)
    except ValueError:
        return False
    return address == ipaddress.IPv4Address("127.0.0.1") or address == ipaddress.IPv6Address("::1")


def _require_secure_auth_transport(scheme: str, host: str) -> None:
    """Reject sending Authorization credentials over plaintext HTTP to non-loopback hosts."""
    if scheme != "https" and not _is_loopback_host(host):
        raise ReleaseError(
            f"refusing to send Authorization header over plaintext HTTP to non-loopback host {host!r}"
        )


def _parse_http_url(url: str) -> tuple[urlparse.SplitResult, str, str, int | None]:
    """Validate basic HTTP/HTTPS URL syntax, scheme, host, port, and absence of credentials."""
    if not isinstance(url, str) or not url or any(ord(char) <= 32 or ord(char) >= 127 for char in url):
        raise ReleaseError(f"invalid non-ASCII or control characters in HTTP URL: {url!r}")
    try:
        parts = urlparse.urlsplit(url)
        scheme = parts.scheme.lower()
        host = parts.hostname
        port = parts.port
    except ValueError as exc:
        raise ReleaseError(f"cannot construct request for {url}: {exc}") from exc
    if scheme not in ("http", "https") or not host:
        raise ReleaseError(f"unsupported or invalid HTTP URL: {url!r}")
    if parts.username is not None or parts.password is not None:
        raise ReleaseError("credentials in an HTTP URL are not supported")
    return parts, scheme, host, port


def _validate_auth_url(url: str) -> None:
    """Validate that a URL receiving Authorization credentials uses HTTPS or loopback HTTP."""
    _, scheme, host, _ = _parse_http_url(url)
    _require_secure_auth_transport(scheme, host)


def _build_http_request(url: str, headers: Mapping[str, str] | None) -> tuple[str, int, bool, bytes]:
    """Validate one direct-origin GET request; never trust header line breaks."""
    parts, scheme, host, port = _parse_http_url(url)
    default_port = 443 if scheme == "https" else 80
    if port is None:
        port = default_port
    if not 1 <= port <= 65535:
        raise ReleaseError(f"invalid HTTP port in URL: {url!r}")
    if ":" in host:
        host_for_header = "[" + host + "]"
    else:
        try:
            host = host.encode("idna").decode("ascii")
        except UnicodeError as exc:
            raise ReleaseError(f"invalid HTTP hostname in URL: {url!r}") from exc
        host_for_header = host
    if port != default_port:
        host_for_header += f":{port}"
    target = parts.path or "/"
    if parts.query:
        target += "?" + parts.query
    if any(ord(char) <= 32 or ord(char) >= 127 for char in target):
        raise ReleaseError(f"invalid HTTP request target in URL: {url!r}")
    merged: dict[str, tuple[str, str]] = {"user-agent": ("User-Agent", GITHUB_USER_AGENT), "accept-encoding": ("Accept-Encoding", "identity")}
    if headers is not None:
        if not isinstance(headers, Mapping):
            raise ReleaseError("HTTP request headers must be a mapping")
        for raw_name, raw_value in headers.items():
            if not isinstance(raw_name, str) or not isinstance(raw_value, str):
                raise ReleaseError("HTTP header names and values must be strings")
            if _REQUEST_HEADER_NAME_RE.fullmatch(raw_name) is None:
                raise ReleaseError(f"invalid HTTP request header name: {raw_name!r}")
            if any(ord(char) < 32 or ord(char) == 127 for char in raw_value):
                raise ReleaseError(f"invalid control character in HTTP request header {raw_name!r}")
            try:
                raw_value.encode("latin-1")
            except UnicodeEncodeError as exc:
                raise ReleaseError(f"non-Latin-1 HTTP request header value for {raw_name!r}") from exc
            key = raw_name.lower()
            if key in _RESERVED_REQUEST_HEADERS:
                raise ReleaseError(f"caller cannot override HTTP transport header {raw_name!r}")
            merged[key] = (raw_name, raw_value)
    if "authorization" in merged:
        _require_secure_auth_transport(scheme, host)
    lines = [f"GET {target} HTTP/1.1", f"Host: {host_for_header}", "Connection: close"]
    lines.extend(f"{name}: {value}" for name, value in merged.values())
    return host, port, scheme == "https", ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")


def _validate_response_framing(response: Any, url: str, status: int) -> int | None:
    """Reject malformed or ambiguous HTTP framing before using the response.

    Return the validated Content-Length in bytes when that framing is used, or
    None for exact chunked or connection-close framing. Multiple Content-Length
    fields or list members are accepted only when every value is ASCII decimal
    digits representing the same number. Transfer-Encoding is accepted only as
    one exact case-insensitive chunked token with no Content-Length, and is
    never allowed on an HTTP 204 response (RFC 9110 forbids content there).
    """
    headers = getattr(response, "msg", None)
    if headers is None or not callable(getattr(headers, "get_all", None)):
        raise ReleaseError(f"HTTP response for {url} has no parsed headers")
    defects = getattr(headers, "defects", None)
    if defects is None:
        raise ReleaseError(f"HTTP response for {url} has no header defect list")
    if defects:
        detail = "; ".join(str(defect) for defect in defects)
        raise ReleaseError(f"malformed HTTP response headers from {url}: {detail}")

    transfer_encodings = headers.get_all("Transfer-Encoding")
    content_lengths = headers.get_all("Content-Length")
    if transfer_encodings is not None:
        if status == 204:
            raise ReleaseError(
                f"invalid Transfer-Encoding for HTTP 204 from {url}: 204 responses cannot use a transfer coding"
            )
        if content_lengths is not None:
            raise ReleaseError(
                f"ambiguous HTTP response framing from {url}: both Transfer-Encoding and Content-Length"
            )
        if (
            not isinstance(transfer_encodings, list)
            or len(transfer_encodings) != 1
            or not isinstance(transfer_encodings[0], str)
            or transfer_encodings[0].strip(" \t").lower() != "chunked"
        ):
            raise ReleaseError(f"unsupported HTTP Transfer-Encoding from {url}: {transfer_encodings!r}")
        if getattr(response, "chunked", None) is not True or getattr(response, "length", None) is not None:
            raise ReleaseError(f"inconsistent chunked HTTP framing from {url}")
        return None

    if content_lengths is not None:
        canonical_values: list[str] = []
        for raw_value in content_lengths:
            if not isinstance(raw_value, str):
                raise ReleaseError(f"invalid Content-Length header from {url}: {raw_value!r}")
            for item in raw_value.split(","):
                digits = item.strip(" \t")
                if not digits or re.fullmatch(r"[0-9]+", digits) is None:
                    raise ReleaseError(f"invalid Content-Length header from {url}: {raw_value!r}")
                canonical_values.append(digits.lstrip("0") or "0")
        if not canonical_values:
            raise ReleaseError(f"invalid Content-Length header from {url}: {content_lengths!r}")
        if any(value != canonical_values[0] for value in canonical_values):
            raise ReleaseError(f"conflicting Content-Length headers from {url}: {content_lengths!r}")
        try:
            length = int(canonical_values[0])
        except ValueError as exc:
            raise ReleaseError(f"invalid Content-Length header from {url}: {content_lengths!r}") from exc
        if getattr(response, "chunked", None) is not False:
            raise ReleaseError(f"inconsistent Content-Length HTTP framing from {url}")
        if length > MAX_HTTP_RESPONSE_BYTES:
            raise ReleaseError(
                f"HTTP response Content-Length from {url} exceeds the {MAX_HTTP_RESPONSE_BYTES} byte limit"
            )
        return length

    if getattr(response, "chunked", False) is not False:
        raise ReleaseError(f"inconsistent HTTP framing from {url}")
    return None


def _read_bounded_body(
    response: Any,
    budget: _HttpBudget,
    url: str,
    timeout: float,
    *,
    max_bytes: int | None = None,
) -> bytes:
    """Read status-framed body chunks, checking both deadline and byte cap around each read."""
    limit = MAX_HTTP_RESPONSE_BYTES if max_bytes is None else max_bytes
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 0:
        raise ReleaseError("HTTP response byte limit must be a non-negative integer")
    fp = getattr(response, "fp", None)
    if fp is None:
        raise ReleaseError(f"HTTP response for {url} has no body stream")

    def read_at_most(read_limit: int) -> bytes:
        budget.remaining("response read")
        chunk = fp.read1(read_limit)
        budget.remaining("response read")
        return chunk

    def read_line() -> bytes:
        line = bytearray()
        while True:
            part = read_at_most(1)
            if not part:
                raise http.client.IncompleteRead(bytes(line), 1)
            line.extend(part)
            if part.endswith(b"\n"):
                return bytes(line)
            if len(line) > 8192:
                raise ReleaseError(f"HTTP chunk framing line from {url} is too long")

    chunks: list[bytes] = []
    total_bytes = 0
    if getattr(response, "chunked", False):
        while True:
            line = read_line()
            size_text = line.split(b";", 1)[0].strip()
            if not size_text or any(byte not in b"0123456789abcdefABCDEF" for byte in size_text):
                raise ReleaseError(f"invalid HTTP chunk size from {url}: {size_text!r}")
            size = int(size_text, 16)
            if size == 0:
                trailer_lines = 0
                while read_line() not in (b"\r\n", b"\n"):
                    trailer_lines += 1
                    if trailer_lines > _MAX_HTTP_CHUNK_TRAILERS:
                        raise ReleaseError(f"too many HTTP chunk trailers from {url}")
                break
            if size > limit - total_bytes:
                raise ReleaseError(f"HTTP response body from {url} exceeds the {limit} byte limit")
            remaining_in_chunk = size
            while remaining_in_chunk:
                part = read_at_most(min(65536, remaining_in_chunk))
                if not part:
                    raise http.client.IncompleteRead(b"".join(chunks), remaining_in_chunk)
                total_bytes += len(part)
                if total_bytes > limit:
                    raise ReleaseError(f"HTTP response body from {url} exceeds the {limit} byte limit")
                chunks.append(part)
                remaining_in_chunk -= len(part)
            terminator = b""
            while len(terminator) < 2:
                more = read_at_most(2 - len(terminator))
                if not more:
                    raise http.client.IncompleteRead(terminator, 2 - len(terminator))
                terminator += more
            if terminator != b"\r\n":
                raise ReleaseError(f"invalid HTTP chunk terminator from {url}: {terminator!r}")
        return b"".join(chunks)
    length = getattr(response, "length", None)
    if isinstance(length, int) and not isinstance(length, bool):
        if length > limit:
            raise ReleaseError(f"HTTP response body from {url} exceeds the {limit} byte limit")
        remaining_in_body = max(0, length)
        while remaining_in_body:
            part = read_at_most(min(65536, remaining_in_body))
            if not part:
                raise http.client.IncompleteRead(b"".join(chunks), remaining_in_body)
            total_bytes += len(part)
            if total_bytes > limit:
                raise ReleaseError(f"HTTP response body from {url} exceeds the {limit} byte limit")
            chunks.append(part)
            remaining_in_body -= len(part)
        return b"".join(chunks)
    while True:
        budget_left = limit - total_bytes
        part = read_at_most(min(65536, budget_left + 1))
        if not part:
            return b"".join(chunks)
        total_bytes += len(part)
        if total_bytes > limit:
            raise ReleaseError(f"HTTP response body from {url} exceeds the {limit} byte limit")
        chunks.append(part)


def http_get(
    url: str,
    headers: Mapping[str, str] | None = None,
    *,
    timeout: float = 30.0,
    clock: Callable[[], float] | None = None,
) -> HttpResponse:
    """Fail-closed direct HTTP(S) GET with one total monotonic deadline.

    The deadline covers address attempts, TLS handshake, request write, status
    line, every header byte, body bytes and classification before any return.
    Each blocking receive is given only the budget still remaining, so status
    or header drips cannot reset a per-read idle allowance. Redirects are never
    followed: a complete 3xx received before the deadline is a permanent error.
    A response that reaches the deadline while arriving (including a final 200,
    non-2xx or 3xx byte), or completes parsing at/after it, is a transient
    timeout instead. A backwards or non-finite monotonic clock never extends
    the budget: high-water observations are retained and non-finite readings
    fail closed. Certificate verification failures are permanent errors, not
    retryable transport failures. Sending an Authorization header over plaintext
    http:// to a non-loopback host is permanently rejected with ReleaseError
    (loopback hosts localhost, 127.0.0.1, and ::1 remain allowed for local
    tests). Malformed headers and ambiguous or unsupported response framing are
    rejected before status classification so the bounded reader always uses a
    validated framing. Transfer-Encoding on an HTTP 204 response is permanently
    rejected before any body read. Response sizes are capped at 16 MiB
    (16,777,216 bytes, MAX_HTTP_RESPONSE_BYTES): Content-Length values above the
    cap are rejected permanently with ReleaseError during framing validation
    (including on non-2xx responses prior to status classification), and 2xx
    Content-Length, chunked, and close-delimited body reads fail permanently
    with ReleaseError when the cap or the 100 chunk-trailer limit
    (_MAX_HTTP_CHUNK_TRAILERS) is exceeded; non-2xx responses with valid framing
    return an empty body without reading body bytes. Residual: DNS resolution
    and an OS call that ignores its socket timeout cannot be preempted by
    synchronous Python. Connections are direct origin connections (environment
    HTTP proxy variables are not used).
    """
    if (
        not isinstance(timeout, (int, float))
        or isinstance(timeout, bool)
        or not math.isfinite(timeout)
        or timeout <= 0
    ):
        raise ReleaseError("HTTP timeout must be a finite positive number")
    clock_fn = time.monotonic if clock is None else clock
    host, port, use_tls, request_bytes = _build_http_request(url, headers)
    budget = _HttpBudget(float(timeout), clock_fn, url)
    sock: Any = None
    response: Any = None
    try:
        sock = _open_deadline_socket(host, port, budget)
        if use_tls:
            raw = sock
            try:
                sock = _wrap_deadline_tls(raw, host, budget)
            except BaseException:
                raw.close()
                sock = None
                raise
        remaining = budget.remaining("request write")
        try:
            sock.settimeout(remaining)
            sock.sendall(request_bytes)
        except TimeoutError as exc:
            raise TransientRegistryError(
                f"registry/API request timed out for {url}: request write exceeded the {float(timeout):g}s total deadline"
            ) from exc
        budget.remaining("request write")
        reader = io.BufferedReader(_DeadlineSocketReader(sock, budget), buffer_size=8192)
        response = http.client.HTTPResponse(_BufferedResponseSocket(reader), method="GET")
        budget.remaining("response status and headers")
        try:
            response.begin()
        except http.client.HTTPException as exc:
            # Patched CPython 3.12 (RFC 9112 §6.3 backport) raises HTTPException
            # inside response.begin() after status/headers are already populated
            # whenever duplicate/comma Content-Length tokens differ lexically
            # (e.g. "5" vs "0005") or genuinely conflict. Defer to our own
            # fail-closed _validate_response_framing() so leading-zero numeric
            # equals normalize and true conflicts become permanent ReleaseError.
            if (
                "conflicting Content-Length" not in str(exc)
                or getattr(response, "headers", None) is None
                or getattr(response, "status", None) is None
            ):
                raise
        # Check even for an immediately complete empty/error/redirect response:
        # receipt at or after the deadline is never a final classification.
        budget.remaining("response status and headers")
        status = int(response.status)
        framing_length = _validate_response_framing(response, url, status)
        if 300 <= status < 400:
            raise ReleaseError(f"redirect refused for {url}: HTTP {status}")
        if not 200 <= status < 300:
            return HttpResponse(status, b"")
        if status == 204:
            if framing_length not in (None, 0):
                raise ReleaseError(f"invalid Content-Length for HTTP 204 from {url}")
            response.length = 0
        elif framing_length is not None:
            # http.client does not combine a comma-list Content-Length itself.
            # Install the already validated exact byte count before reading.
            response.length = framing_length
        body = _read_bounded_body(response, budget, url, timeout)
        budget.remaining("response read")
        return HttpResponse(status, body)
    except ReleaseError:
        raise
    except ssl.SSLCertVerificationError as exc:
        raise ReleaseError(f"TLS certificate verification failed for {url}: {exc}") from exc
    except (TimeoutError, OSError, http.client.HTTPException) as exc:
        budget.remaining("response receipt or transport")
        raise TransientRegistryError(f"registry/API request failed for {url}: {exc}") from exc
    finally:
        if response is not None:
            try:
                response.close()
            except Exception:
                pass
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass



def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with Path(path).open("rb") as handle:
            while True:
                chunk = handle.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
    except OSError as exc:
        raise ReleaseError(f"cannot hash {path}: {exc}") from exc
    return digest.hexdigest()


def local_artifacts(dist_dir: Path) -> dict[str, Artifact]:
    """Inventory dist/ files with exact sizes and SHA-256 digests."""
    dist_dir = Path(dist_dir)
    if not dist_dir.is_dir():
        raise ReleaseError(f"distribution directory does not exist: {dist_dir}")
    artifacts: dict[str, Artifact] = {}
    try:
        children = sorted(dist_dir.iterdir(), key=lambda path: path.name)
    except OSError as exc:
        raise ReleaseError(f"cannot list {dist_dir}: {exc}") from exc
    for path in children:
        if path.name.startswith("."):
            continue
        if path.is_dir():
            raise ReleaseError(f"unexpected directory inside {dist_dir}: {path.name}")
        if not path.is_file():
            raise ReleaseError(f"unexpected non-file inside {dist_dir}: {path.name}")
        if ARTIFACT_NAME_RE.fullmatch(path.name) is None:
            raise ReleaseError(f"unsafe distribution artifact name: {path.name!r}")
        try:
            size = path.stat().st_size
        except OSError as exc:
            raise ReleaseError(f"cannot stat {path}: {exc}") from exc
        artifacts[path.name] = Artifact(
            name=path.name,
            size=size,
            sha256=sha256_file(path),
            path=path,
        )
    if not artifacts:
        raise ReleaseError(f"no distribution artifacts in {dist_dir}")
    return artifacts


@dataclass(frozen=True)
class RegistryPlan:
    registry: str
    version: str
    state: str  # absent | verified
    action: str  # publish | skip
    reason: str
    url: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _artifact_diff(registry: str, version: str, expected: Mapping[str, str], remote: Mapping[str, str]) -> str:
    missing = sorted(set(expected) - set(remote))
    unexpected = sorted(set(remote) - set(expected))
    mismatched = sorted(name for name in set(expected) & set(remote) if expected[name] != remote[name])
    parts: list[str] = []
    if missing:
        parts.append("missing=" + ",".join(missing))
    if unexpected:
        parts.append("unexpected=" + ",".join(unexpected))
    if mismatched:
        parts.append("digest-mismatch=" + ",".join(mismatched))
    return f"{registry} {version} does not match the built artifacts ({'; '.join(parts)})"

def _normalize_pypi_project(project: object) -> str:
    if (
        not isinstance(project, str)
        or not project
        or any(char in project for char in "/\r\n")
        or re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?", project) is None
    ):
        raise ReleaseError("invalid PyPI project name")
    return re.sub(r"[-_.]+", "-", project).lower()


def _normalized_pypi_distribution(project: str) -> str:
    return re.sub(r"[-_.]+", "_", project).lower()


def _parse_pypi_filename(filename: object) -> tuple[str, str]:
    """Return the distribution and version encoded in a wheel/sdist filename."""
    if not isinstance(filename, str) or ARTIFACT_NAME_RE.fullmatch(filename) is None:
        raise ReleaseError(f"invalid PyPI distribution filename: {filename!r}")
    if filename.endswith(".whl"):
        parts = filename[:-4].split("-")
        if len(parts) == 6:
            if re.fullmatch(r"[0-9][0-9A-Za-z_.]*", parts[2]) is None:
                raise ReleaseError(f"invalid wheel build tag in PyPI filename: {filename!r}")
            tags = parts[3:]
        elif len(parts) == 5:
            tags = parts[2:]
        else:
            raise ReleaseError(f"invalid wheel filename on PyPI: {filename!r}")
        if not parts[0] or not parts[1] or any(
            re.fullmatch(r"[A-Za-z0-9_.]+", tag) is None for tag in tags
        ):
            raise ReleaseError(f"invalid wheel filename on PyPI: {filename!r}")
        return parts[0], parts[1]
    if filename.endswith(".tar.gz"):
        parts = filename[: -len(".tar.gz")].split("-")
        if len(parts) != 2 or not parts[0] or not parts[1]:
            raise ReleaseError(f"invalid sdist filename on PyPI: {filename!r}")
        return parts[0], parts[1]
    raise ReleaseError(f"unsupported PyPI distribution filename: {filename!r}")


def plan_pypi(
    version: str,
    artifacts: Mapping[str, Artifact],
    *,
    project: str = PYPI_PROJECT,
    api_base: str = PYPI_API_BASE,
    http_get_fn: Callable[[str, Mapping[str, str] | None], HttpResponse] | None = None,
) -> RegistryPlan:
    """Compare a version's files on the upload-purged PEP 691 simple index.

    PyPI's per-version JSON API can cache a pre-upload 404, so it is never used
    here.  The project simple index lists historical files too: only filenames
    whose parsed distribution and version identify this project at exactly the
    requested version are compared with the built artifacts.
    """
    parse_stable_semver(version)
    if not artifacts:
        raise ReleaseError("no distribution artifacts supplied for the PyPI preflight")
    normalized_project = _normalize_pypi_project(project)
    normalized_distribution = _normalized_pypi_distribution(normalized_project)
    expected: dict[str, str] = {}
    for name, artifact in artifacts.items():
        if not isinstance(artifact, Artifact):
            raise ReleaseError("artifact collection contains a non-Artifact entry")
        if name != artifact.name:
            raise ReleaseError(f"artifact key {name!r} does not match artifact name {artifact.name!r}")
        if not (name.endswith(".whl") or name.endswith(".tar.gz")):
            raise ReleaseError(f"unexpected distribution artifact for PyPI: {name!r}")
        if not isinstance(artifact.sha256, str) or HEX_SHA256_RE.fullmatch(artifact.sha256) is None:
            raise ReleaseError(f"artifact {name!r} has an invalid sha256 digest")
        file_distribution, file_version = _parse_pypi_filename(name)
        if file_distribution != normalized_distribution or file_version != version:
            raise ReleaseError(
                f"artifact {name!r} is not a {normalized_distribution} distribution for version {version}"
            )
        expected[name] = artifact.sha256
    getter = http_get_fn or http_get
    url = f"{api_base.rstrip('/')}/simple/{normalized_project}/"
    response = getter(url, {"Accept": PYPI_SIMPLE_MEDIA_TYPE})
    if not isinstance(response, HttpResponse):
        raise ReleaseError("PyPI HTTP getter returned an invalid response")
    if response.status == 404:
        return RegistryPlan(
            registry="pypi",
            version=version,
            state="absent",
            action="publish",
            reason="the project simple index is absent from PyPI",
            url=url,
        )
    if response.status != 200:
        message = f"PyPI simple index lookup for {normalized_project} returned HTTP {response.status}"
        if _is_transient_status(response.status):
            raise TransientRegistryError(message)
        raise ReleaseError(message)
    data = _decode_json(response.body, "PyPI simple index response")
    if not isinstance(data, dict):
        raise ReleaseError("PyPI simple index response is not a JSON object")
    meta = data.get("meta")
    if not isinstance(meta, dict) or not isinstance(meta.get("api-version"), str) or not meta["api-version"]:
        raise ReleaseError("PyPI simple index response has no meta.api-version")
    try:
        listed_project = _normalize_pypi_project(data.get("name"))
    except ReleaseError as exc:
        raise ReleaseError("PyPI simple index response has an invalid project name") from exc
    if listed_project != normalized_project:
        raise ReleaseError(
            f"PyPI simple index names project {listed_project!r}, expected {normalized_project!r}"
        )
    files = data.get("files")
    if not isinstance(files, list):
        raise ReleaseError("PyPI simple index response files is not a list")
    seen: set[str] = set()
    remote: dict[str, str] = {}
    for entry in files:
        if not isinstance(entry, dict):
            raise ReleaseError("PyPI simple index contains a non-object file entry")
        filename = entry.get("filename")
        file_distribution, file_version = _parse_pypi_filename(filename)
        if file_distribution != normalized_distribution:
            raise ReleaseError(
                f"PyPI simple index for {normalized_project} lists unexpected distribution {file_distribution!r}"
            )
        if filename in seen:
            raise ReleaseError(f"PyPI simple index lists {filename} more than once")
        seen.add(filename)
        if file_version != version:
            continue
        hashes = entry.get("hashes")
        if not isinstance(hashes, dict):
            raise ReleaseError(f"PyPI simple index has no hashes for target file {filename}")
        digest = hashes.get("sha256")
        if not isinstance(digest, str) or HEX_SHA256_RE.fullmatch(digest) is None:
            raise ReleaseError(f"PyPI simple index has an invalid sha256 for target file {filename}")
        remote[filename] = digest
    if not remote:
        return RegistryPlan(
            registry="pypi",
            version=version,
            state="absent",
            action="publish",
            reason=f"no files for version {version} are listed on the PyPI simple index",
            url=url,
        )
    if remote != expected:
        raise ReleaseError(_artifact_diff("PyPI", version, expected, remote))
    return RegistryPlan(
        registry="pypi",
        version=version,
        state="verified",
        action="skip",
        reason="every expected PyPI file exists on the simple index with the exact built SHA-256",
        url=url,
    )



@dataclass(frozen=True)
class NpmPack:
    filename: str
    integrity: str
    size: int


def sri_sha512(data: bytes) -> str:
    return "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode("ascii")


def validate_sha512_integrity(value: object) -> str:
    if not isinstance(value, str) or not value.startswith("sha512-"):
        raise ReleaseError(f"not a sha512 SRI integrity value: {value!r}")
    encoded = value[len("sha512-") :]
    if not encoded or any(char.isspace() for char in encoded):
        raise ReleaseError("sha512 SRI integrity value is malformed")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ReleaseError("sha512 SRI integrity value is not valid base64") from exc
    if len(raw) != 64 or base64.b64encode(raw).decode("ascii") != encoded:
        raise ReleaseError("sha512 SRI integrity value is not a canonical 64-byte digest")
    return value


def read_npm_manifest(package_dir: Path) -> dict[str, Any]:
    path = Path(package_dir) / "package.json"
    data = _read_json_file(path, "npm package manifest")
    if not isinstance(data, dict) or not isinstance(data.get("name"), str) or not isinstance(data.get("version"), str):
        raise ReleaseError(f"{path} must declare string name and version")
    parse_stable_semver(data["version"])
    return data


def pack_npm(
    package_dir: Path,
    *,
    npm: str = "npm",
    runner: Callable[..., Any] = subprocess.run,
) -> NpmPack:
    """Pack the adapter into a temporary directory and hash the tarball."""
    package_dir = Path(package_dir)
    if not (package_dir / "package.json").is_file():
        raise ReleaseError(f"no package.json in {package_dir}")
    with tempfile.TemporaryDirectory(prefix="pact-release-npm-") as temporary:
        destination = Path(temporary)
        try:
            proc = runner(
                [npm, "pack", "--json", "--pack-destination", str(destination)],
                cwd=str(package_dir),
                capture_output=True,
                text=True,
            )
        except OSError as exc:
            raise ReleaseError(f"cannot run npm pack: {exc}") from exc
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip().splitlines()
            raise ReleaseError("npm pack failed: " + (detail[-1] if detail else f"exit {proc.returncode}"))
        try:
            data = json.loads(proc.stdout)
        except (ValueError, RecursionError) as exc:
            raise ReleaseError(f"npm pack output is not valid JSON: {exc}") from exc
        if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict):
            raise ReleaseError("npm pack output must be a one-element JSON array")
        entry = data[0]
        filename = entry.get("filename")
        if (
            not isinstance(filename, str)
            or Path(filename).name != filename
            or not filename.endswith(".tgz")
            or ARTIFACT_NAME_RE.fullmatch(filename) is None
        ):
            raise ReleaseError(f"npm pack returned an unsafe filename: {filename!r}")
        tarball = destination / filename
        if not tarball.is_file():
            raise ReleaseError(f"npm pack did not create {filename}")
        raw = tarball.read_bytes()
        integrity = sri_sha512(raw)
        reported = entry.get("integrity")
        if reported is not None and reported != integrity:
            raise ReleaseError("npm pack reported integrity does not match the packed tarball bytes")
        return NpmPack(filename=filename, integrity=integrity, size=len(raw))


def plan_npm(
    version: str,
    package_dir: Path,
    *,
    package: str = NPM_PACKAGE,
    registry: str = NPM_REGISTRY,
    http_get_fn: Callable[[str, Mapping[str, str] | None], HttpResponse] | None = None,
    packer: Callable[[Path], NpmPack] = pack_npm,
    packed: NpmPack | None = None,
) -> RegistryPlan:
    """Compare npm's dist.integrity with a locally packed tarball."""
    parse_stable_semver(version)
    if not isinstance(package, str) or NPM_PACKAGE_RE.fullmatch(package) is None:
        raise ReleaseError(f"invalid npm package name: {package!r}")
    manifest = read_npm_manifest(package_dir)
    if manifest["name"] != package:
        raise ReleaseError(f"package manifest name {manifest['name']!r} does not match {package!r}")
    if manifest["version"] != version:
        raise ReleaseError(f"package manifest version {manifest['version']!r} does not match {version!r}")
    if packed is None:
        packed = packer(Path(package_dir))
    if not isinstance(packed, NpmPack):
        raise ReleaseError("npm packer returned an invalid pack record")
    validate_sha512_integrity(packed.integrity)
    getter = http_get_fn or http_get
    encoded = package.replace("/", "%2F")
    url = f"{registry.rstrip('/')}/{encoded}/{version}"
    response = getter(url, {"Accept": "application/json"})
    if not isinstance(response, HttpResponse):
        raise ReleaseError("npm HTTP getter returned an invalid response")
    if response.status == 404:
        return RegistryPlan(
            registry="npm",
            version=version,
            state="absent",
            action="publish",
            reason="version is not present on npm",
            url=url,
        )
    if response.status != 200:
        message = f"npm registry lookup for {package}@{version} returned HTTP {response.status}"
        if _is_transient_status(response.status):
            raise TransientRegistryError(message)
        raise ReleaseError(message)
    data = _decode_json(response.body, "npm registry response")
    if not isinstance(data, dict):
        raise ReleaseError("npm registry response is not a JSON object")
    if "versions" in data:
        versions = data["versions"]
        if not isinstance(versions, dict):
            raise ReleaseError("npm packument versions is not an object")
        if version not in versions:
            raise ReleaseError(f"npm registry response has no version entry for {version}")
        entry = versions[version]
    else:
        entry = data
    if not isinstance(entry, dict):
        raise ReleaseError("npm version entry is not an object")
    if entry.get("version") != version:
        raise ReleaseError(f"npm registry entry version does not match requested {version}")
    dist = entry.get("dist")
    if not isinstance(dist, dict):
        raise ReleaseError("npm registry entry has no dist object")
    integrity = dist.get("integrity")
    validate_sha512_integrity(integrity)
    if integrity != packed.integrity:
        raise ReleaseError(
            f"npm registry integrity for {package}@{version} does not match the locally packed tarball"
        )
    return RegistryPlan(
        registry="npm",
        version=version,
        state="verified",
        action="skip",
        reason="npm dist.integrity matches the locally packed tarball from this commit",
        url=url,
    )


# ---------------------------------------------------------------------------
# GitHub release planning
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReleasePlan:
    state: str  # absent | exists
    missing: tuple[str, ...]
    verified: tuple[str, ...]
    complete: bool
    make_latest: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "missing": list(self.missing),
            "verified": list(self.verified),
            "complete": self.complete,
            "make_latest": self.make_latest,
        }


def decide_make_latest(tags_text: str, tag: str) -> bool:
    """Return whether this existing release tag is still the highest stable tag.

    The CLI derives this from freshly fetched remote tags at release-plan time.
    An older recovery must not claim GitHub's Latest marker; only the highest
    stable tag may set it.
    """
    version = validate_tag(tag)
    state = _tag_state_from_text(tags_text)
    highest = state.max_version()
    if highest is None:
        raise ReleaseError(f"no stable release tags found when planning {tag}")
    if version not in state.stable:
        raise ReleaseError(f"release tag {tag} is missing from the fresh remote tag state")
    return parse_stable_semver(version) == parse_stable_semver(highest)


def fetch_github_release(
    tag: str,
    *,
    token: str,
    repository: str,
    api_base: str = GITHUB_API_BASE,
    http_get_fn: Callable[[str, Mapping[str, str] | None], HttpResponse] | None = None,
) -> dict[str, Any] | None:
    """Read a release by tag; 404 is the only absent signal."""
    validate_tag(tag)
    if not isinstance(repository, str) or REPO_RE.fullmatch(repository) is None:
        raise ReleaseError(f"invalid GitHub repository: {repository!r}")
    if (
        not isinstance(token, str)
        or not token.strip()
        or any(ord(char) < 0x21 or ord(char) > 0x7E for char in token)
    ):
        raise ReleaseError("GitHub token is missing or malformed")
    if not isinstance(api_base, str) or not api_base.strip():
        raise ReleaseError(f"invalid GitHub API base URL: {api_base!r}")
    getter = http_get_fn or http_get
    url = f"{api_base.rstrip('/')}/repos/{repository}/releases/tags/{tag}"
    _validate_auth_url(url)
    response = getter(
        url,
        {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    if not isinstance(response, HttpResponse):
        raise ReleaseError("GitHub HTTP getter returned an invalid response")
    if response.status == 404:
        return None
    if response.status != 200:
        raise ReleaseError(f"GitHub release lookup for {tag} returned HTTP {response.status}")
    data = _decode_json(response.body, "GitHub release response")
    if not isinstance(data, dict):
        raise ReleaseError("GitHub release response is not a JSON object")
    return data


def plan_release_assets(
    tag: str,
    artifacts: Mapping[str, Artifact],
    release: Mapping[str, Any] | None,
    *,
    make_latest: bool,
    require_complete: bool = False,
) -> ReleasePlan:
    """Validate an existing release and return the missing asset names."""
    validate_tag(tag)
    if not isinstance(make_latest, bool):
        raise ReleaseError("make_latest must be a boolean")
    if not artifacts:
        raise ReleaseError("no distribution artifacts supplied for the release plan")
    expected: dict[str, Artifact] = {}
    for name, artifact in artifacts.items():
        if not isinstance(artifact, Artifact):
            raise ReleaseError("artifact collection contains a non-Artifact entry")
        if name != artifact.name or ARTIFACT_NAME_RE.fullmatch(name) is None:
            raise ReleaseError(f"unsafe artifact name in release plan: {name!r}")
        expected[name] = artifact
    if release is None:
        if require_complete:
            raise ReleaseError(f"GitHub release {tag} does not exist")
        return ReleasePlan(
            state="absent",
            missing=tuple(sorted(expected)),
            verified=(),
            complete=False,
            make_latest=make_latest,
        )
    if not isinstance(release, Mapping):
        raise ReleaseError("GitHub release payload is not an object")
    if release.get("tag_name") != tag:
        raise ReleaseError(f"GitHub release tag_name does not match {tag}")
    if release.get("draft") is not False:
        raise ReleaseError(f"GitHub release {tag} is a draft or its draft flag is missing")
    if release.get("prerelease") is not False:
        raise ReleaseError(f"GitHub release {tag} is a prerelease or its prerelease flag is missing")
    assets = release.get("assets")
    if not isinstance(assets, list):
        raise ReleaseError(f"GitHub release {tag} has no asset list")
    seen: set[str] = set()
    for item in assets:
        if not isinstance(item, Mapping):
            raise ReleaseError("GitHub release contains a non-object asset entry")
        name = item.get("name")
        if not isinstance(name, str) or name in seen:
            raise ReleaseError(f"GitHub release has an invalid or duplicate asset name: {name!r}")
        if name not in expected:
            raise ReleaseError(f"GitHub release {tag} has an unexpected asset: {name}")
        artifact = expected[name]
        size = item.get("size")
        if isinstance(size, bool) or not isinstance(size, int) or size != artifact.size:
            raise ReleaseError(f"GitHub release asset {name} size does not match the built artifact")
        digest = item.get("digest")
        if not isinstance(digest, str) or digest != artifact.digest():
            raise ReleaseError(f"GitHub release asset {name} sha256 does not match the built artifact")
        seen.add(name)
    missing = tuple(sorted(set(expected) - seen))
    plan = ReleasePlan(
        state="exists",
        missing=missing,
        verified=tuple(sorted(seen)),
        complete=not missing,
        make_latest=make_latest,
    )
    if require_complete and missing:
        raise ReleaseError(f"GitHub release {tag} is missing assets: {', '.join(missing)}")
    return plan


# ---------------------------------------------------------------------------
# Git tag creation and push (non-force)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TagOutcome:
    action: str  # existing | created
    created: bool
    pushed: bool
    tag: str
    commit: str
    recovered_ambiguous_push: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _validate_remote(remote: object) -> str:
    if not isinstance(remote, str) or REMOTE_RE.fullmatch(remote) is None:
        raise ReleaseError(f"invalid git remote name: {remote!r}")
    return remote


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
        )
    except OSError as exc:
        raise ReleaseError(f"cannot run git: {exc}") from exc
    if check and proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        raise ReleaseError(f"git {args[0]} failed: " + (detail[-1] if detail else f"exit {proc.returncode}"))
    return proc


def remote_tag_listing(repo: Path, remote: str = "origin") -> str:
    _validate_remote(remote)
    return _git(repo, "ls-remote", "--tags", remote).stdout


def head_commit(repo: Path) -> str:
    output = _git(repo, "rev-parse", "--verify", "HEAD^{commit}").stdout.strip()
    return validate_sha(output)


def verify_head(repo: Path, event_sha: str) -> str:
    event_sha = validate_sha(event_sha)
    current = head_commit(repo)
    if current != event_sha:
        raise ReleaseError(f"checked out HEAD {current} is not the event commit {event_sha}")
    return current


def create_annotated_tag(
    repo: Path,
    tag: str,
    event_sha: str,
    *,
    message: str | None = None,
) -> None:
    validate_tag(tag)
    event_sha = validate_sha(event_sha)
    verify_head(repo, event_sha)
    if message is None:
        message = f"pact-harness {tag}"
    if not isinstance(message, str) or not message.strip() or "\0" in message:
        raise ReleaseError("annotated tag message is invalid")
    existing = _git(repo, "rev-parse", "--verify", "--quiet", f"refs/tags/{tag}", check=False)
    if existing.returncode == 0:
        raise ReleaseError(f"local tag {tag} already exists; refusing to move it")
    _git(
        repo,
        "-c",
        "user.name=pact-harness-bot",
        "-c",
        "user.email=pact-harness-bot@users.noreply.github.com",
        "tag",
        "-a",
        tag,
        event_sha,
        "-m",
        message,
    )


def push_tag(repo: Path, tag: str, *, event_sha: str, remote: str = "origin") -> bool:
    """Push an existing local tag without force; return True if recovered ambiguously."""
    validate_tag(tag)
    event_sha = validate_sha(event_sha)
    _validate_remote(remote)
    push = _git(repo, "push", remote, f"refs/tags/{tag}:refs/tags/{tag}", check=False)
    if push.returncode == 0:
        return False
    detail_lines = (push.stderr or push.stdout or "").strip().splitlines()
    detail = detail_lines[-1] if detail_lines else f"exit {push.returncode}"
    try:
        state = classify_tags(parse_tag_listing(remote_tag_listing(repo, remote)))
    except ReleaseError as exc:
        raise ReleaseError(f"git push of {tag} failed ({detail}) and remote tags could not be re-fetched: {exc}") from exc
    observed = state.stable.get(tag[1:])
    if observed is not None and observed.commit_sha == event_sha:
        return True
    if observed is None:
        raise ReleaseError(f"git push of {tag} failed ({detail}); remote tag is absent")
    raise ReleaseError(
        f"git push of {tag} failed ({detail}); remote tag points at {observed.commit_sha}, not {event_sha}"
    )


def ensure_tag(repo: Path, tag: str, event_sha: str, *, remote: str = "origin") -> TagOutcome:
    """Create/push annotated tag at event_sha, or accept an exact same-SHA tag."""
    validate_tag(tag)
    event_sha = validate_sha(event_sha)
    _validate_remote(remote)
    verify_head(repo, event_sha)
    state = classify_tags(parse_tag_listing(remote_tag_listing(repo, remote)))
    existing = state.stable.get(tag[1:])
    if existing is not None:
        if existing.commit_sha != event_sha:
            raise ReleaseError(
                f"tag {tag} already exists at {existing.commit_sha}, not the event commit {event_sha}"
            )
        return TagOutcome(action="existing", created=False, pushed=False, tag=tag, commit=existing.commit_sha)
    create_annotated_tag(repo, tag, event_sha)
    recovered = push_tag(repo, tag, event_sha=event_sha, remote=remote)
    # Re-fetch and prove the remote tag peels to the event commit after the
    # push, including when the push command failed ambiguously.
    confirmed = classify_tags(parse_tag_listing(remote_tag_listing(repo, remote)))
    observed = confirmed.stable.get(tag[1:])
    if observed is None or observed.commit_sha != event_sha:
        raise ReleaseError(f"tag {tag} could not be confirmed at {event_sha} on {remote}")
    return TagOutcome(
        action="created",
        created=True,
        pushed=True,
        tag=tag,
        commit=observed.commit_sha,
        recovered_ambiguous_push=recovered,
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _read_tags_file(path: str | Path) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise ReleaseError(f"cannot read tags file {path}: {exc}") from exc


def _cmd_decide(args: argparse.Namespace) -> None:
    decision = decide_release(
        Path(args.root),
        _read_tags_file(args.tags_file),
        event_sha=args.event_sha,
    )
    rendered = decision.to_dict()
    if args.output:
        _write_text(Path(args.output), json.dumps(rendered, indent=2) + "\n")
    if args.github_output:
        write_github_output(args.github_output, decision_outputs(decision))
    print(json.dumps(rendered, indent=2))


def _cmd_check_pr(args: argparse.Namespace) -> None:
    readiness = check_pr(Path(args.root), _read_tags_file(args.tags_file))
    rendered = readiness.to_dict()
    if args.output:
        _write_text(Path(args.output), json.dumps(rendered, indent=2) + "\n")
    if args.github_output:
        write_github_output(
            args.github_output,
            {
                "ready": "true",
                "version": readiness.version,
                "max_tag": readiness.max_tag or "",
            },
        )
    print(json.dumps(rendered, indent=2))


def _cmd_check_publish_order(args: argparse.Namespace) -> None:
    order = check_publish_order(
        Path(args.root),
        _read_tags_file(args.tags_file),
        version=args.version,
        event_sha=args.event_sha,
    )
    print(json.dumps(order.to_dict(), indent=2))


def _cmd_verify_head(args: argparse.Namespace) -> None:
    head = verify_head(Path(args.root), args.event_sha)
    print(json.dumps({"head": head, "event_sha": args.event_sha}, indent=2))


def _cmd_notes(args: argparse.Namespace) -> None:
    notes = changelog_notes_from_root(Path(args.root), args.version)
    _write_text(Path(args.out), notes + "\n")
    print(json.dumps({"version": args.version, "chars": len(notes)}, indent=2))


def _cmd_ensure_tag(args: argparse.Namespace) -> None:
    outcome = ensure_tag(Path(args.root), args.tag, args.event_sha, remote=args.remote)
    print(json.dumps(outcome.to_dict(), indent=2))


def _cmd_compare_decisions(args: argparse.Namespace) -> None:
    compare_decisions(args.first, args.second)
    print(json.dumps({"same": True}, indent=2))


def _cmd_verify_decision(args: argparse.Namespace) -> None:
    data = _load_decision(args.file)
    checks = (
        ("expect_decision", "decision"),
        ("expect_version", "version"),
        ("expect_tag", "tag"),
        ("expect_event_sha", "event_sha"),
    )
    for argument, key in checks:
        expected = getattr(args, argument)
        if expected is not None and data[key] != expected:
            raise ReleaseError(f"release decision {key} is {data[key]!r}, expected {expected!r}")
    print(json.dumps({"verified": True, **data}, indent=2))


def _log_progress(message: str) -> None:
    print(f"release_lane: {message}", file=sys.stderr, flush=True)


def _check_accepts_remaining(check: Callable[..., RegistryPlan]) -> bool:
    """Whether a check callback opts into the remaining monotonic budget."""
    try:
        signature = inspect.signature(check)
    except (TypeError, ValueError):
        return False
    return any(
        parameter.kind
        in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.VAR_POSITIONAL)
        for parameter in signature.parameters.values()
    )


def run_registry_preflight(
    registry: str,
    target: str,
    check: Callable[..., RegistryPlan],
    *,
    require_present: bool,
    policy: RetryPolicy | None = None,
    clock: Callable[[], float] | None = None,
    sleeper: Callable[[float], None] | None = None,
    logger: Callable[[str], None] | None = None,
) -> RegistryPlan:
    """Run one registry check within one total monotonic deadline.

    An absent answer is retried only when require_present is true (the
    post-publish verification). Permanent mismatches and malformed answers are
    ReleaseError, not TransientRegistryError, and escape immediately. Check
    callbacks may accept one positional argument to receive the remaining
    budget before that attempt starts.

    No attempt starts at or after the deadline, no sleep extends past it, and
    a check that returns verified/absent after consuming the deadline is a
    fail-closed timeout, never a success or a reason for another attempt.
    Elapsed time uses the same high-water monotonic observation as HTTP
    requests: a backwards clock jump cannot restore budget, and a non-finite
    clock reading fails closed with ReleaseError.
    """
    policy = RetryPolicy() if policy is None else policy
    if not isinstance(policy, RetryPolicy):
        raise ReleaseError("policy must be a RetryPolicy")
    if not callable(check):
        raise ReleaseError("check must be callable")
    clock_fn = time.monotonic if clock is None else clock
    sleep_fn = time.sleep if sleeper is None else sleeper
    log = _log_progress if logger is None else logger
    accepts_remaining = _check_accepts_remaining(check)
    observation = _MonotonicObservation(clock_fn)
    next_backoff = min(policy.initial_delay, policy.max_delay)
    last_error: TransientRegistryError | None = None
    last_plan: RegistryPlan | None = None
    attempt = 0
    while True:
        elapsed = observation.elapsed()
        if elapsed >= policy.timeout or attempt >= policy.max_attempts:
            break
        attempt += 1
        remaining = float(policy.timeout) - elapsed
        last_error = None
        last_plan = None
        plan: RegistryPlan | None = None
        try:
            plan = check(remaining) if accepts_remaining else check()
        except TransientRegistryError as exc:
            last_error = exc
        after_elapsed = observation.elapsed()
        if after_elapsed >= policy.timeout:
            if last_error is not None:
                detail = f"last error: {last_error}"
            elif isinstance(plan, RegistryPlan):
                detail = f"check returned state={plan.state}"
            else:
                detail = "check returned no valid plan"
            message = (
                f"{registry} {target} timed out after {attempt} attempt(s): the "
                f"{policy.timeout:g}s total deadline was exceeded at {after_elapsed:.1f}s elapsed ({detail})"
            )
            log(message)
            raise TransientRegistryError(message) from last_error
        if last_error is None:
            if not isinstance(plan, RegistryPlan):
                raise ReleaseError("registry check returned an invalid plan")
            if plan.state not in ("absent", "verified"):
                raise ReleaseError(f"registry check returned an invalid state: {plan.state!r}")
            last_plan = plan
            if plan.state == "verified":
                return plan
            if not require_present:
                return plan
        if attempt >= policy.max_attempts:
            break
        remaining = float(policy.timeout) - after_elapsed
        if remaining <= 0:
            break
        delay = min(next_backoff, remaining)
        detail = f"last error: {last_error}" if last_error is not None else "state=absent"
        log(
            f"{registry} {target}: attempt {attempt}/{policy.max_attempts} not verified "
            f"at {after_elapsed:.1f}s elapsed ({detail}); retrying in {delay:.1f}s"
        )
        sleep_fn(delay)
        next_backoff = min(policy.max_delay, next_backoff * 2)
    elapsed = observation.elapsed()
    if last_error is not None:
        message = (
            f"{registry} {target} not verified after {attempt} attempt(s) and "
            f"{elapsed:.1f}s elapsed: {last_error}"
        )
        log(message)
        raise TransientRegistryError(message) from last_error
    state = last_plan.state if last_plan is not None else "unknown"
    message = (
        f"{registry} {target} is not present and verified after {attempt} attempt(s) and "
        f"{elapsed:.1f}s elapsed (last state={state})"
    )
    log(message)
    raise ReleaseError(message)


def _resolve_dist_dir(root: str, dist: str) -> Path:
    root_path = Path(root)
    dist_path = Path(dist)
    return dist_path if dist_path.is_absolute() else root_path / dist_path


def _cmd_preflight_pypi(args: argparse.Namespace) -> None:
    parse_stable_semver(args.version)
    policy = RetryPolicy.from_args(args)
    artifacts = local_artifacts(_resolve_dist_dir(args.root, args.dist))

    def check_pypi(remaining: float) -> RegistryPlan:
        def bounded_get(url: str, headers: Mapping[str, str] | None = None) -> HttpResponse:
            return http_get(url, headers, timeout=remaining)

        return plan_pypi(
            args.version,
            artifacts,
            project=args.project,
            api_base=args.api_base,
            http_get_fn=bounded_get,
        )

    plan = run_registry_preflight(
        "PyPI",
        f"{args.project} {args.version}",
        check_pypi,
        require_present=args.require_present,
        policy=policy,
    )
    if args.github_output:
        write_github_output(args.github_output, {"state": plan.state, "action": plan.action})
    print(json.dumps(plan.to_dict(), indent=2))


def _cmd_preflight_npm(args: argparse.Namespace) -> None:
    parse_stable_semver(args.version)
    policy = RetryPolicy.from_args(args)
    packed = pack_npm(Path(args.package_dir))

    def check_npm(remaining: float) -> RegistryPlan:
        def bounded_get(url: str, headers: Mapping[str, str] | None = None) -> HttpResponse:
            return http_get(url, headers, timeout=remaining)

        return plan_npm(
            args.version,
            Path(args.package_dir),
            package=args.package,
            registry=args.registry,
            packed=packed,
            http_get_fn=bounded_get,
        )

    plan = run_registry_preflight(
        "npm",
        f"{args.package}@{args.version}",
        check_npm,
        require_present=args.require_present,
        policy=policy,
    )
    if args.github_output:
        write_github_output(args.github_output, {"state": plan.state, "action": plan.action})
    print(json.dumps(plan.to_dict(), indent=2))



def _cmd_release_plan(args: argparse.Namespace) -> None:
    validate_tag(args.tag)
    make_latest = decide_make_latest(_read_tags_file(args.tags_file), args.tag)
    artifacts = local_artifacts(Path(args.dist))
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        raise ReleaseError("GH_TOKEN or GITHUB_TOKEN is required to read GitHub release state")
    release = fetch_github_release(
        args.tag,
        token=token,
        repository=args.repository,
        api_base=args.api_base,
    )
    plan = plan_release_assets(
        args.tag,
        artifacts,
        release,
        make_latest=make_latest,
        require_complete=args.require_complete,
    )
    out_dir = Path(args.out_dir)
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ReleaseError(f"cannot create release plan directory {out_dir}: {exc}") from exc
    _write_text(out_dir / "missing.txt", "".join(name + "\n" for name in plan.missing))
    if args.github_output:
        write_github_output(
            args.github_output,
            {
                "state": plan.state,
                "complete": "true" if plan.complete else "false",
                "missing_count": str(len(plan.missing)),
                "make_latest": "true" if plan.make_latest else "false",
            },
        )
    print(json.dumps(plan.to_dict(), indent=2))


def _add_retry_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--wait-timeout",
        type=float,
        default=RETRY_TIMEOUT_SECONDS,
        help="total seconds to wait for registry propagation (default: 600)",
    )
    parser.add_argument(
        "--initial-delay",
        type=float,
        default=RETRY_INITIAL_DELAY_SECONDS,
        help="first exponential backoff interval in seconds (default: 5)",
    )
    parser.add_argument(
        "--max-delay",
        type=float,
        default=RETRY_MAX_DELAY_SECONDS,
        help="cap on each backoff interval in seconds (default: 60)",
    )
    parser.add_argument(
        "--max-attempts",
        type=int,
        default=RETRY_MAX_ATTEMPTS,
        help="hard cap on registry checks (default: 32)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="release_lane.py",
        description="Fail-closed release decisions, registry preflights, assets and tags.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    decide = subparsers.add_parser("decide", help="decide create/recovery for a push to main")
    decide.add_argument("--root", default=".")
    decide.add_argument("--event-sha", required=True)
    decide.add_argument("--tags-file", required=True)
    decide.add_argument("--github-output")
    decide.add_argument("--output")
    decide.set_defaults(handler=_cmd_decide)

    check_pr_parser = subparsers.add_parser("check-pr", help="require version ahead of stable tags and nonempty release notes")
    check_pr_parser.add_argument("--root", default=".")
    check_pr_parser.add_argument("--tags-file", required=True)
    check_pr_parser.add_argument("--github-output")
    check_pr_parser.add_argument("--output")
    check_pr_parser.set_defaults(handler=_cmd_check_pr)

    publish_order = subparsers.add_parser(
        "check-publish-order",
        help="refuse an old publish job after a higher stable tag exists",
    )
    publish_order.add_argument("--root", default=".")
    publish_order.add_argument("--version", required=True)
    publish_order.add_argument("--event-sha", required=True)
    publish_order.add_argument("--tags-file", required=True)
    publish_order.set_defaults(handler=_cmd_check_publish_order)

    verify_head_parser = subparsers.add_parser("verify-head", help="require HEAD to be the decision commit")
    verify_head_parser.add_argument("--root", default=".")
    verify_head_parser.add_argument("--event-sha", required=True)
    verify_head_parser.set_defaults(handler=_cmd_verify_head)

    notes = subparsers.add_parser("notes", help="validate and extract CHANGELOG release notes")
    notes.add_argument("--root", default=".")
    notes.add_argument("--version", required=True)
    notes.add_argument("--out", required=True)
    notes.set_defaults(handler=_cmd_notes)

    ensure_tag_parser = subparsers.add_parser("ensure-tag", help="create/push annotated tag or accept same-SHA tag")
    ensure_tag_parser.add_argument("--root", default=".")
    ensure_tag_parser.add_argument("--tag", required=True)
    ensure_tag_parser.add_argument("--event-sha", required=True)
    ensure_tag_parser.add_argument("--remote", default="origin")
    ensure_tag_parser.set_defaults(handler=_cmd_ensure_tag)

    compare = subparsers.add_parser("compare-decisions", help="require two decision files to be identical")
    compare.add_argument("first")
    compare.add_argument("second")
    compare.set_defaults(handler=_cmd_compare_decisions)

    verify_decision = subparsers.add_parser("verify-decision", help="assert a decision file's fields")
    verify_decision.add_argument("--file", required=True)
    verify_decision.add_argument("--expect-decision", choices=("create", "recovery"))
    verify_decision.add_argument("--expect-version")
    verify_decision.add_argument("--expect-tag")
    verify_decision.add_argument("--expect-event-sha")
    verify_decision.set_defaults(handler=_cmd_verify_decision)

    pypi = subparsers.add_parser("preflight-pypi", help="compare PyPI release files with dist/")
    pypi.add_argument("--root", default=".", help="repository root for a relative --dist (default: .)")
    pypi.add_argument("--version", required=True)
    pypi.add_argument("--dist", default="dist")
    pypi.add_argument("--project", default=PYPI_PROJECT)
    pypi.add_argument("--api-base", default=PYPI_API_BASE)
    pypi.add_argument("--require-present", action="store_true")
    _add_retry_options(pypi)
    pypi.add_argument("--github-output")
    pypi.set_defaults(handler=_cmd_preflight_pypi)

    npm = subparsers.add_parser("preflight-npm", help="compare npm dist.integrity with npm pack tarball")
    npm.add_argument("--version", required=True)
    npm.add_argument("--package-dir", default="adapters/dsh")
    npm.add_argument("--package", default=NPM_PACKAGE)
    npm.add_argument("--registry", default=NPM_REGISTRY)
    npm.add_argument("--require-present", action="store_true")
    _add_retry_options(npm)
    npm.add_argument("--github-output")
    npm.set_defaults(handler=_cmd_preflight_npm)

    release_plan = subparsers.add_parser("release-plan", help="validate GitHub release assets and list missing ones")
    release_plan.add_argument("--tag", required=True)
    release_plan.add_argument("--dist", default="dist")
    release_plan.add_argument("--tags-file", required=True, help="fresh git ls-remote --tags listing for make_latest")
    release_plan.add_argument("--repository", required=True)
    release_plan.add_argument("--api-base", default=GITHUB_API_BASE)
    release_plan.add_argument("--out-dir", required=True)
    release_plan.add_argument("--require-complete", action="store_true")
    release_plan.add_argument("--github-output")
    release_plan.set_defaults(handler=_cmd_release_plan)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.handler(args)
    except ReleaseError as exc:
        print(f"release_lane: error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
