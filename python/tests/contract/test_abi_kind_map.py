"""NIT: the host's native map covers every kind, and abi.md is the assertion source.

The review found spec_only_host.NATIVE_EVENT_KINDS missing compact.pre and asked
for a test that binds abi.md section 2.1's kind list to the map. The document is
parsed here, so a doc/map drift fails the suite.
"""

from __future__ import annotations

import re
from pathlib import Path

from pact_harness.adapters.kimi_code import (
    NATIVE_EVENT_KINDS as KIMI_NATIVE_EVENT_KINDS,
)
from pact_harness.adapters.kimi_code import SUPPORTED_KINDS as KIMI_SUPPORTED_KINDS
from pact_harness.contract import EVENT_KINDS
from pact_harness.runtime.manifest import MANIFEST_BY_KIND
from spec_only_host import NATIVE_EVENT_KINDS, SpecOnlyAdapter

from abi_fixtures import KIMI_NATIVE_HOOKS, build_frame

ABI_DOCUMENT = Path(__file__).resolve().parents[3] / "docs" / "architecture" / "abi.md"
BACKTICK = chr(96)


def documented_kinds() -> list[str]:
    """The kind list abi.md section 2.1 states, in document order."""
    text = ABI_DOCUMENT.read_text(encoding="utf-8")
    marker = "The 14 kinds are"
    assert marker in text, "abi.md section 2.1 no longer states the kind list"
    start = text.index(marker) + len(marker)
    paragraph = text[start:].split("\n\n", 1)[0]
    pattern = BACKTICK + r"([a-z][a-z.]*)" + BACKTICK
    return re.findall(pattern, paragraph)


def test_abi_document_lists_the_contract_kinds() -> None:
    documented = documented_kinds()
    assert set(documented) == set(EVENT_KINDS)
    assert len(documented) == len(EVENT_KINDS)
    assert len(set(documented)) == len(documented), "duplicate kind in the doc list"


def test_spec_host_map_covers_every_abi_kind() -> None:
    assert set(NATIVE_EVENT_KINDS.values()) == set(EVENT_KINDS)
    assert len(set(NATIVE_EVENT_KINDS)) == len(NATIVE_EVENT_KINDS)
    assert set(NATIVE_EVENT_KINDS.values()) == set(documented_kinds())


def test_compact_pre_has_a_native_mapping() -> None:
    assert NATIVE_EVENT_KINDS["context.compacting"] == "compact.pre"
    event = SpecOnlyAdapter().normalize(
        build_frame("context.compacting", payload={"compact_summary": "summary"})
    )
    assert event.kind == "compact.pre"


def test_kimi_kind_map_covers_exactly_the_empirically_supported_kinds() -> None:
    assert KIMI_SUPPORTED_KINDS == EVENT_KINDS - {"agent.idle"}
    assert set(KIMI_NATIVE_EVENT_KINDS.values()) | {"agent.spawn.pre"} == KIMI_SUPPORTED_KINDS
    assert len(KIMI_NATIVE_EVENT_KINDS) == len(set(KIMI_NATIVE_EVENT_KINDS))


def test_kimi_fixture_hook_names_match_the_native_and_manifest_maps() -> None:
    for kind, native_hook in KIMI_NATIVE_HOOKS.items():
        if kind == "agent.spawn.pre":
            assert native_hook == MANIFEST_BY_KIND[kind] == "PreToolUse"
        elif kind == "task.completed":
            assert native_hook == "TurnStarted"
            assert MANIFEST_BY_KIND[kind] == "TaskCompleted"
        else:
            assert KIMI_NATIVE_EVENT_KINDS[native_hook] == kind
            assert MANIFEST_BY_KIND[kind] == native_hook
