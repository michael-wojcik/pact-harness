"""C3: the vendored secretary keeps the host session-retrieval guidance.

The prose is host-agnostic upstream (PACT-Plugin#1749); this binds the harness
to it so a submodule bump that loses the section fails here instead of showing
up as a secretary that reports evidence as lost without searching prior sessions.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from pact_harness import paths

PERSONA = "agents/pact-secretary.md"
HEADING = "### Host Session-Retrieval (When Available)"


def plugin_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    candidate = paths.resolve_plugin_root(env={}, harness_root=root)
    if candidate is None or not candidate.is_dir():
        pytest.skip("vendored submodule not checked out")
    return candidate


def retrieval_section(text: str) -> str:
    start = text.index(HEADING) + len(HEADING)
    end = text.find("\n#", start)
    return text[start:] if end == -1 else text[start:end]


def test_the_secretary_keeps_the_host_session_retrieval_guidance() -> None:
    text = (plugin_root() / PERSONA).read_text(encoding="utf-8")
    assert HEADING in text
    section = retrieval_section(text)
    assert "host-provided tool" in section
    assert "session_search" in section
    assert "no session-retrieval tool" in section


def test_the_secretary_does_not_reclaim_the_pre_upstream_limitation() -> None:
    text = (plugin_root() / PERSONA).read_text(encoding="utf-8")
    assert "Claude Code has none" not in text


def test_the_manifest_pins_the_secretary_prose_on_disk() -> None:
    root = paths.find_harness_root()
    assert root is not None
    manifest = json.loads((root / "harness" / "upstream-surface.v1.json").read_text())
    entries = [item for item in manifest["artifacts"] if item["path"] == PERSONA]
    assert len(entries) == 1
    persona = plugin_root() / PERSONA
    assert entries[0]["sha256"] == hashlib.sha256(persona.read_bytes()).hexdigest()
    assert entries[0]["bytes"] == persona.stat().st_size
