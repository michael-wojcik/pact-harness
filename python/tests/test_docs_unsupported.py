"""The unsupported-surfaces table is bound to its declarations.

`docs/platforms/unsupported.md` is the canonical statement of what PACT does not
claim on a host. This test parses the table and checks each row against the
declaration it names, so the table cannot drift into fiction:

- a `capability` row must name an existing `Capability` member, and its
  availability claims must match what the adapters actually claim;
- an `event-coverage` row must name an existing capability, be absent from
  DSH's claims, and appear in the bridge's declared-unsupported file;
- a `product-scope` row must cite a real file that contains the literal text
  the row depends on. No code binding is fabricated for product scope.

The enumeration basis is deliberately not asserted as exhaustive: the file's
prose states it, and a future surface must be added to both the table and its
declaration (this test fails if a capability row names a member that does not
exist, or a product-scope row loses its citation).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from pact_harness.adapters.registry import available_adapters, get_adapter
from pact_harness.capabilities import Capability
from pact_harness.paths import find_harness_root

COLUMNS = ("Surface", "Kind", "Declared where", "Availability", "Consequence")
KINDS = {"capability", "event-coverage", "product-scope"}

#: The rows the P5 scope names. Removal is a docs decision, not an accident.
REQUIRED_SURFACES = (
    "Statusline",
    "Notifications via Claude channels",
    "Telegram",
    "Plan-tool integration",
    "PreCompact",
    "custom_instructions rendering",
    "GUI compact on DSH",
    "SubagentStop validation on DSH",
)


def _repo_root() -> Path:
    root = find_harness_root()
    if root is not None:
        return root
    return Path(__file__).resolve().parents[2]


def _table_rows() -> list[dict[str, str]]:
    path = _repo_root() / "docs" / "platforms" / "unsupported.md"
    assert path.is_file(), f"missing {path}"
    rows: list[dict[str, str]] = []
    header: list[str] | None = None
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line.startswith("|"):
            continue
        cells = [cell.strip().strip("`") for cell in line.strip("|").split("|")]
        if header is None:
            header = cells
            assert tuple(header) == COLUMNS, f"unexpected header: {header}"
            continue
        if all(set(cell) <= {"-", ":", " "} and cell for cell in cells):
            continue
        if len(cells) != len(COLUMNS):
            raise AssertionError(f"row has {len(cells)} cells: {cells}")
        rows.append(dict(zip(COLUMNS, cells)))
    assert rows, "no rows parsed from the unsupported-surfaces table"
    return rows


def _capability(declared: str) -> Capability:
    marker = "Capability."
    start = declared.find(marker)
    assert start != -1, f"capability row does not name a Capability member: {declared!r}"
    tail = declared[start + len(marker):]
    name = ""
    for char in tail:
        if char.isalnum() or char == "_":
            name += char
        else:
            break
    assert name, f"empty capability member in {declared!r}"
    member = getattr(Capability, name, None)
    assert member is not None, f"unknown Capability member {name!r}"
    return member


def _claims(adapter_id: str) -> set[Capability]:
    return set(get_adapter(adapter_id).capabilities.capabilities)


#: The availability directions a capability row may state (P6 §3). The leading
#: family decides; a qualifier after the first ';' is prose. An unknown leading
#: family is a test failure, never a silent pass.
AVAILABILITY_DIRECTIONS = {
    "No adapter claims it": "absent",
    "Claude Code only": "claude-only",
    "Claude Code and Kimi Code only": "claude-and-kimi-only",
    "Claude Code and DSH only": "claude-and-dsh-only",
    "Claude Code, DSH, and Kimi Code only": "claude-dsh-and-kimi-only",
    "DSH only": "dsh-only",
    # Product-scope rows carry their own availability phrases. They are
    # classified so an unrecognised leading phrase on ANY row fails the test;
    # only the six claim directions are passed to _assert_availability.
    "Not shipped on any host": "not-shipped",
    "Native plan mode where hosts ship it": "native-plan-mode",
    "Human step on DSH": "human-step",
    # D8: product-scope-only label for the DSH SubagentStop boundary. Only a
    # product-scope row may carry it; a capability/event-coverage row with it
    # is rejected rather than validated as a claim direction.
    "No SubagentStop control channel on DSH": "no-subagentstop-control",
}
PRODUCT_SCOPE_ONLY_DIRECTIONS = frozenset({"no-subagentstop-control"})

_ADAPTER_LABELS: dict[str, str] = {
    "claude-code": "Claude",
    "dsh": "DSH",
    "kimi-code": "Kimi Code",
}

_CLAIM_DIRECTIONS: dict[str, tuple[str, tuple[str, ...]]] = {
    "absent": ("unclaimed", ()),
    "claude-only": ("Claude-only", ("claude-code",)),
    "claude-and-kimi-only": ("Claude-and-Kimi-only", ("claude-code", "kimi-code")),
    "claude-and-dsh-only": ("Claude-and-DSH-only", ("claude-code", "dsh")),
    "claude-dsh-and-kimi-only": (
        "Claude-DSH-and-Kimi-only",
        ("claude-code", "dsh", "kimi-code"),
    ),
    "dsh-only": ("DSH-only", ("dsh",)),
}


def _availability_direction(availability: str) -> str:
    """Map an availability phrase to the direction it enforces."""
    leading = availability.split(";", 1)[0].strip()
    direction = AVAILABILITY_DIRECTIONS.get(leading)
    if direction is None:
        raise AssertionError(
            f"unknown availability phrase {availability!r} (leading {leading!r}); "
            f"known: {sorted(AVAILABILITY_DIRECTIONS)}"
        )
    return direction


def _assert_availability(capability: Capability, availability: str) -> None:
    direction = _availability_direction(availability)
    spec = _CLAIM_DIRECTIONS.get(direction)
    if spec is None:
        # S2: product-scope labels are not claim directions. Falling through to the
        # DSH-only branch would validate a product-scope phrase as a capability claim.
        raise AssertionError(
            f"{capability.value}: availability {availability!r} is a product-scope phrase "
            "and cannot be validated as a claim direction"
        )
    label, expected_claimers = spec
    for adapter_id in expected_claimers:
        assert capability in _claims(adapter_id), (
            f"{capability.value} is declared {label} but the "
            f"{_ADAPTER_LABELS[adapter_id]} adapter does not claim it"
        )
    for adapter_id in available_adapters():
        if adapter_id in expected_claimers:
            continue
        if direction == "absent":
            assert capability not in _claims(adapter_id), (
                f"{capability.value} is declared unclaimed but {adapter_id} claims it"
            )
        else:
            assert capability not in _claims(adapter_id), (
                f"{capability.value} is declared {label} (absent on {adapter_id}) "
                f"but the {adapter_id} adapter claims it"
            )


def test_a_product_scope_phrase_cannot_validate_as_a_claim_direction() -> None:
    for phrase in (
        "Not shipped on any host",
        "Native plan mode where hosts ship it; no PACT integration on any",
        "Human step on DSH",
    ):
        with pytest.raises(AssertionError, match="product-scope phrase"):
            _assert_availability(Capability.NATIVE_TRANSCRIPT, phrase)


def test_every_row_has_a_known_kind() -> None:
    for row in _table_rows():
        assert row["Kind"] in KINDS, f"unknown kind for {row['Surface']!r}: {row['Kind']!r}"
        _assert_kind_availability(row)


def test_required_surfaces_are_declared() -> None:
    surfaces = [row["Surface"] for row in _table_rows()]
    for required in REQUIRED_SURFACES:
        assert any(required in surface for surface in surfaces), (
            f"required unsupported surface {required!r} is missing from the table"
        )
    kimi_doc = (_repo_root() / "docs" / "platforms" / "kimi-code.md").read_text(
        encoding="utf-8"
    )
    for phrase in (
        "exactly one PACT specialist",
        "print runs omitted main Stop",
        "Skill(skill=\"pact-harness:<name>\")",
        "M10 KIMIBOARD",
        "fail open",
        "OS-buffer",
    ):
        assert phrase in kimi_doc, phrase


def test_capability_rows_bind_to_the_enum_and_to_adapter_claims() -> None:
    for row in _table_rows():
        if row["Kind"] != "capability":
            continue
        capability = _capability(row["Declared where"])
        _assert_availability(capability, row["Availability"])

    root = _repo_root()
    matrix = json.loads(
        (root / "docs" / "conformance" / "kimi-code-claim-matrix.json").read_text(
            encoding="utf-8"
        )
    )
    doc = (root / "docs" / "platforms" / "kimi-code.md").read_text(encoding="utf-8")
    unsupported = matrix["capabilities"].items()
    declared = _claims("kimi-code")
    unsupported_count = 0
    for name, row in unsupported:
        capability = Capability(name)
        if row["status"] == "claimed":
            assert capability in declared
            continue
        assert row["status"] == "declared-unsupported"
        assert capability not in declared
        assert f"Capability.{capability.name}" in doc
        assert row["honestLimit"].strip()
        unsupported_count += 1
    assert unsupported_count == 11


def test_event_coverage_rows_bind_to_the_bridge_declaration() -> None:
    for row in _table_rows():
        if row["Kind"] != "event-coverage":
            continue
        capability = _capability(row["Declared where"])
        # N3: the availability directions are enforced for event-coverage rows
        # too, not only capability rows (the docs sentence says both directions).
        _assert_availability(capability, row["Availability"])
        for part in row["Declared where"].split(" + "):
            if "::" not in part:
                continue
            source, _, literal = part.strip().strip("`").partition("::")
            source = source.strip().strip("`")
            literal = literal.strip().strip("`")
            target = _repo_root() / source
            assert target.is_file(), f"missing bridge declaration file {source!r}"
            assert literal in target.read_text(encoding="utf-8"), (
                f"{source!r} does not contain {literal!r}"
            )


def test_antigravity_unsupported_declarations_are_bound_in_table() -> None:
    """BLK-15: every capability declared unsupported by Antigravity binds to an event-coverage row."""
    from pact_harness.adapters.antigravity import UNSUPPORTED_EVENTS, UNSUPPORTED_TOOLS

    declared_caps = {
        Capability(item["capability"]) for item in UNSUPPORTED_EVENTS
    } | {Capability(item["capability"]) for item in UNSUPPORTED_TOOLS}
    # 7 unsupported events (including PreCompact) + 1 native task board capability = 8 total.
    assert len(declared_caps) == 8

    antigravity_claims = _claims("antigravity")
    for cap in declared_caps:
        assert cap not in antigravity_claims, (
            f"{cap.value} is declared unsupported in adapters/antigravity.py but claimed by Antigravity"
        )

    table_event_caps = {
        _capability(row["Declared where"]): row
        for row in _table_rows()
        if row["Kind"] == "event-coverage"
        and "python/src/pact_harness/adapters/antigravity.py::" in row["Declared where"]
    }
    assert set(table_event_caps) == declared_caps, (
        f"unsupported.md Antigravity bindings drifted: "
        f"missing={sorted(c.value for c in declared_caps - set(table_event_caps))} "
        f"extra={sorted(c.value for c in set(table_event_caps) - declared_caps)}"
    )
    # Across the 5 shipped adapters, Antigravity's 8 unsupported declarations fall
    # into 3 exact claim directions: PreCompact (Claude+Kimi), TeammateIdle +
    # Native task board (Claude+DSH), and the 5 remaining events (Claude+DSH+Kimi).
    expected_directions = {
        Capability.EVENT_COMPACT_PRE: "claude-and-kimi-only",
        Capability.EVENT_AGENT_IDLE: "claude-and-dsh-only",
        Capability.NATIVE_TASK_BOARD: "claude-and-dsh-only",
        Capability.EVENT_SESSION_END: "claude-dsh-and-kimi-only",
        Capability.EVENT_AGENT_START: "claude-dsh-and-kimi-only",
        Capability.EVENT_AGENT_STOP: "claude-dsh-and-kimi-only",
        Capability.EVENT_TASK_COMPLETED: "claude-dsh-and-kimi-only",
        Capability.EVENT_COMPACT_POST: "claude-dsh-and-kimi-only",
    }
    assert set(expected_directions) == declared_caps
    for cap, expected_direction in expected_directions.items():
        assert _availability_direction(table_event_caps[cap]["Availability"]) == expected_direction


def test_product_scope_rows_cite_a_file_that_states_them() -> None:
    for row in _table_rows():
        if row["Kind"] != "product-scope":
            continue
        citations = [part.strip() for part in row["Declared where"].split(" + ")]
        assert citations, f"product-scope row {row['Surface']!r} has no citation"
        for citation in citations:
            source, separator, literal = citation.partition("::")
            assert separator, f"citation {citation!r} must be 'path::literal'"
            source = source.strip().strip("`")
            literal = literal.strip().strip("`")
            target = _repo_root() / source
            assert target.is_file(), f"citation file does not exist: {source!r}"
            assert literal in target.read_text(encoding="utf-8"), (
                f"{source!r} does not contain {literal!r}"
            )


def test_availability_directions_are_exhaustive() -> None:
    # Every row (capability, event-coverage and product-scope) classifies into a
    # recognised availability label: one of the six claim directions or a
    # product-scope phrase. The qualifier after ';' is prose; the leading
    # family decides.
    for row in _table_rows():
        assert _availability_direction(row["Availability"]) in {
            "absent",
            "claude-only",
            "claude-and-kimi-only",
            "claude-and-dsh-only",
            "claude-dsh-and-kimi-only",
            "dsh-only",
            "not-shipped",
            "native-plan-mode",
            "human-step",
            "no-subagentstop-control",
        }
    assert _availability_direction("Claude Code only; DSH declared unsupported") == "claude-only"
    assert (
        _availability_direction(
            "Claude Code and Kimi Code only; DSH and Antigravity declared unsupported"
        )
        == "claude-and-kimi-only"
    )
    assert (
        _availability_direction("Claude Code and DSH only; Antigravity declared unsupported")
        == "claude-and-dsh-only"
    )
    assert (
        _availability_direction(
            "Claude Code, DSH, and Kimi Code only; Antigravity declared unsupported"
        )
        == "claude-dsh-and-kimi-only"
    )
    # Mutation control: an unknown leading family is an error naming the phrase.
    with pytest.raises(AssertionError, match="Windows only"):
        _availability_direction("Windows only")


def test_dsh_only_rows_are_bound_both_ways_if_present() -> None:
    # The DSH-only state is infrastructure with an empty row set in P6 (plan Q1:
    # no new capability claim). The direction predicate itself is proven
    # non-vacuously by test_the_dsh_only_direction_is_enforced; when the first
    # DSH-only row lands, this binds it rather than leaving a dead loop.
    rows = [
        row
        for row in _table_rows()
        if row["Kind"] == "capability"
        and _availability_direction(row["Availability"]) == "dsh-only"
    ]
    for row in rows:
        _assert_availability(_capability(row["Declared where"]), row["Availability"])


def test_the_dsh_only_direction_is_enforced(monkeypatch) -> None:
    module = sys.modules[__name__]
    fake: dict[str, set[Capability]] = {
        "dsh": {Capability.NATIVE_TRANSCRIPT},
        "claude-code": set(),
        "kimi-code": set(),
        "antigravity": set(),
    }
    monkeypatch.setattr(module, "_claims", lambda adapter_id: fake.get(adapter_id, set()))

    # Positive branch: claimed on DSH and not on any other adapter.
    _assert_availability(Capability.NATIVE_TRANSCRIPT, "DSH only")

    # Negative branch: Claude Code also claims it, so the row lies.
    fake["claude-code"] = {Capability.NATIVE_TRANSCRIPT}
    with pytest.raises(AssertionError, match="absent on claude-code"):
        _assert_availability(Capability.NATIVE_TRANSCRIPT, "DSH only")

    # Negative branch: Kimi Code also claims it, so the row lies.
    fake["claude-code"] = set()
    fake["kimi-code"] = {Capability.NATIVE_TRANSCRIPT}
    with pytest.raises(AssertionError, match="absent on kimi-code"):
        _assert_availability(Capability.NATIVE_TRANSCRIPT, "DSH only")

    # Negative branch: Antigravity also claims it, so the row lies.
    fake["kimi-code"] = set()
    fake["antigravity"] = {Capability.NATIVE_TRANSCRIPT}
    with pytest.raises(AssertionError, match="absent on antigravity"):
        _assert_availability(Capability.NATIVE_TRANSCRIPT, "DSH only")

    # Negative branch: DSH does not claim it, so the row lies the other way.
    fake["antigravity"] = set()
    fake["dsh"] = set()
    with pytest.raises(AssertionError, match="DSH adapter does not claim it"):
        _assert_availability(Capability.NATIVE_TRANSCRIPT, "DSH only")


def test_the_claude_and_dsh_only_direction_is_enforced(monkeypatch) -> None:
    module = sys.modules[__name__]
    fake: dict[str, set[Capability]] = {
        "claude-code": {Capability.EVENT_AGENT_IDLE},
        "dsh": {Capability.EVENT_AGENT_IDLE},
        "kimi-code": set(),
        "antigravity": set(),
    }
    monkeypatch.setattr(module, "_claims", lambda adapter_id: fake.get(adapter_id, set()))

    # Positive branch: claimed on Claude Code and DSH, absent on Kimi Code and Antigravity.
    _assert_availability(Capability.EVENT_AGENT_IDLE, "Claude Code and DSH only")

    # Negative branch: Kimi Code also claims it.
    fake["kimi-code"] = {Capability.EVENT_AGENT_IDLE}
    with pytest.raises(AssertionError, match="absent on kimi-code"):
        _assert_availability(Capability.EVENT_AGENT_IDLE, "Claude Code and DSH only")

    # Negative branch: Antigravity also claims it.
    fake["kimi-code"] = set()
    fake["antigravity"] = {Capability.EVENT_AGENT_IDLE}
    with pytest.raises(AssertionError, match="absent on antigravity"):
        _assert_availability(Capability.EVENT_AGENT_IDLE, "Claude Code and DSH only")

    # Negative branch: DSH does not claim it.
    fake["antigravity"] = set()
    fake["dsh"] = set()
    with pytest.raises(AssertionError, match="DSH adapter does not claim it"):
        _assert_availability(Capability.EVENT_AGENT_IDLE, "Claude Code and DSH only")

    # Negative branch: Claude Code does not claim it.
    fake["dsh"] = {Capability.EVENT_AGENT_IDLE}
    fake["claude-code"] = set()
    with pytest.raises(AssertionError, match="Claude adapter does not claim it"):
        _assert_availability(Capability.EVENT_AGENT_IDLE, "Claude Code and DSH only")


def test_the_claude_and_kimi_only_direction_is_enforced(monkeypatch) -> None:
    module = sys.modules[__name__]
    fake: dict[str, set[Capability]] = {
        "claude-code": {Capability.EVENT_COMPACT_PRE},
        "kimi-code": {Capability.EVENT_COMPACT_PRE},
        "dsh": set(),
        "antigravity": set(),
    }
    monkeypatch.setattr(module, "_claims", lambda adapter_id: fake.get(adapter_id, set()))

    _assert_availability(Capability.EVENT_COMPACT_PRE, "Claude Code and Kimi Code only")

    fake["dsh"] = {Capability.EVENT_COMPACT_PRE}
    with pytest.raises(AssertionError, match="absent on dsh"):
        _assert_availability(Capability.EVENT_COMPACT_PRE, "Claude Code and Kimi Code only")

    fake["dsh"] = set()
    fake["antigravity"] = {Capability.EVENT_COMPACT_PRE}
    with pytest.raises(AssertionError, match="absent on antigravity"):
        _assert_availability(Capability.EVENT_COMPACT_PRE, "Claude Code and Kimi Code only")

    fake["antigravity"] = set()
    fake["kimi-code"] = set()
    with pytest.raises(AssertionError, match="Kimi Code adapter does not claim it"):
        _assert_availability(Capability.EVENT_COMPACT_PRE, "Claude Code and Kimi Code only")


def test_the_claude_dsh_and_kimi_only_direction_is_enforced(monkeypatch) -> None:
    module = sys.modules[__name__]
    fake: dict[str, set[Capability]] = {
        "claude-code": {Capability.EVENT_SESSION_END},
        "dsh": {Capability.EVENT_SESSION_END},
        "kimi-code": {Capability.EVENT_SESSION_END},
        "antigravity": set(),
    }
    monkeypatch.setattr(module, "_claims", lambda adapter_id: fake.get(adapter_id, set()))

    _assert_availability(
        Capability.EVENT_SESSION_END, "Claude Code, DSH, and Kimi Code only"
    )

    fake["antigravity"] = {Capability.EVENT_SESSION_END}
    with pytest.raises(AssertionError, match="absent on antigravity"):
        _assert_availability(
            Capability.EVENT_SESSION_END, "Claude Code, DSH, and Kimi Code only"
        )

    fake["antigravity"] = set()
    fake["kimi-code"] = set()
    with pytest.raises(AssertionError, match="Kimi Code adapter does not claim it"):
        _assert_availability(
            Capability.EVENT_SESSION_END, "Claude Code, DSH, and Kimi Code only"
        )


def test_a_claude_only_row_cannot_be_claimed_on_dsh(monkeypatch) -> None:
    module = sys.modules[__name__]
    fake = {
        "dsh": {Capability.NATIVE_TRANSCRIPT},
        "claude-code": {Capability.NATIVE_TRANSCRIPT},
    }
    monkeypatch.setattr(module, "_claims", lambda adapter_id: fake.get(adapter_id, set()))
    with pytest.raises(AssertionError, match="absent on dsh"):
        _assert_availability(Capability.NATIVE_TRANSCRIPT, "Claude Code only")


def test_a_claude_only_row_cannot_be_claimed_on_antigravity(monkeypatch) -> None:
    module = sys.modules[__name__]
    fake = {
        "claude-code": {Capability.NATIVE_INSTRUCTION_FILE},
        "antigravity": {Capability.NATIVE_INSTRUCTION_FILE},
    }
    monkeypatch.setattr(module, "_claims", lambda adapter_id: fake.get(adapter_id, set()))
    with pytest.raises(AssertionError, match="absent on antigravity"):
        _assert_availability(Capability.NATIVE_INSTRUCTION_FILE, "Claude Code only")

def _assert_kind_availability(row: dict[str, str]) -> str:
    """Validate one table row's availability label against its declaration kind."""
    direction = _availability_direction(row["Availability"])
    if direction in PRODUCT_SCOPE_ONLY_DIRECTIONS and row["Kind"] != "product-scope":
        raise AssertionError(
            f"{row['Surface']!r}: availability {row['Availability']!r} is a "
            f"product-scope-only phrase and cannot label a {row['Kind']!r} row"
        )
    return direction


def test_d8_product_scope_row_cites_literals() -> None:
    """D8: the SubagentStop boundary is product scope, cited in docs AND matrix."""
    rows = [
        row for row in _table_rows()
        if row["Surface"].startswith("SubagentStop validation on DSH")
    ]
    assert len(rows) == 1, rows
    row = rows[0]
    assert row["Kind"] == "product-scope"
    assert "Capability." not in row["Declared where"], "no capability enum is fabricated"
    assert _availability_direction(row["Availability"]) == "no-subagentstop-control"
    citations = [part.strip() for part in row["Declared where"].split(" + ")]
    sources: set[str] = set()
    for citation in citations:
        source, separator, literal = citation.partition("::")
        assert separator, f"citation {citation!r} must be 'path::literal'"
        source = source.strip().strip("`")
        literal = literal.strip().strip("`")
        sources.add(source)
        target = _repo_root() / source
        assert target.is_file(), f"citation file does not exist: {source!r}"
        text = target.read_text(encoding="utf-8")
        assert literal in text, f"{source!r} does not contain {literal!r}"
        for token in (
            "SubagentStop control channel",
            "transcript",
            "last_assistant_message",
            "background_tasks",
            "stop_hook_active",
            "validate_handoff",
        ):
            assert token in literal, f"D8 disclosure lost {token!r}: {literal!r}"
    assert sources == {"docs/platforms/dsh.md", "docs/conformance/claim-matrix.json"}
    dsh_doc = (_repo_root() / "docs/platforms/dsh.md").read_text(encoding="utf-8")
    for phrase in (
        "documentation declaration only: the adapter deliberately emits no runtime warning",
        "installed optional camelCase `lastAssistantMessage`",
        "is not forwarded either",
        "absence is not overclaimed as meaningful",
    ):
        assert phrase in dsh_doc, phrase
    assert "documentation-level only" in row["Consequence"]
    assert "emits no runtime warning" in row["Consequence"]


def test_d8_product_scope_label_is_rejected_on_the_wrong_kind() -> None:
    """The precise D8 availability phrase only validates a product-scope row."""
    for row in _table_rows():
        assert _assert_kind_availability(row) == _availability_direction(row["Availability"])
    fake = {
        "Surface": "fake capability",
        "Kind": "capability",
        "Availability": "No SubagentStop control channel on DSH",
    }
    with pytest.raises(AssertionError, match="product-scope-only phrase"):
        _assert_kind_availability(fake)
    # An unsupported phrase with the wrong wording is an unknown label, never
    # a silent pass or a downgraded claim direction.
    with pytest.raises(AssertionError, match="unknown availability phrase"):
        _assert_kind_availability({**fake, "Kind": "product-scope", "Availability": "No SubagentStop channel"})
    with pytest.raises(AssertionError, match="product-scope phrase"):
        _assert_availability(Capability.NATIVE_TRANSCRIPT, "No SubagentStop control channel on DSH")
