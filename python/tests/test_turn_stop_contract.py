"""A01: strict envelope v1 bytes, v2 turn_stop carrier, and field validation."""

from __future__ import annotations

import json

import pytest

from pact_harness.capabilities import Tier
from pact_harness.contract import (
    DIRECTIVE_CAPABILITIES,
    ENVELOPE_VERSIONS,
    TURN_STOP_CAPABILITY,
    TURN_STOP_REASON_MAX_CHARS,
    Directive,
    EnvelopeMeta,
    EnvelopeV1,
    EnvelopeV2,
    dumps_envelope,
    envelope_for,
    envelope_from_dict,
    envelope_to_dict,
    loads_envelope,
)
from pact_harness.errors import ContractError


def meta() -> EnvelopeMeta:
    return EnvelopeMeta(
        hook="dispatch_gate",
        event="tool.pre",
        adapter="pact-harness",
        tier=Tier.T1,
        exit=0,
        elapsed_ms=12,
    )


LEGACY_WIRE = {
    "v": 1,
    "meta": {
        "hook": "dispatch_gate",
        "event": "tool.pre",
        "adapter": "pact-harness",
        "tier": "T1",
        "exit": 0,
        "elapsed_ms": 12,
    },
    "directives": [{"kind": "deny", "reason": "blocked", "rule": "dispatch_gate"}],
}


def test_v1_bytes_unchanged() -> None:
    assert ENVELOPE_VERSIONS == (1, 2)
    assert TURN_STOP_CAPABILITY == "turn_stop"
    assert DIRECTIVE_CAPABILITIES == {1: frozenset(), 2: frozenset({"turn_stop"})}
    assert TURN_STOP_REASON_MAX_CHARS == 2000
    legacy_bytes = json.dumps(LEGACY_WIRE, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    envelope = envelope_for(meta(), (Directive.deny("blocked", rule="dispatch_gate"),))
    assert type(envelope) is EnvelopeV1
    assert dumps_envelope(envelope) == legacy_bytes
    assert envelope_to_dict(envelope) == LEGACY_WIRE
    decoded = loads_envelope(legacy_bytes)
    assert type(decoded) is EnvelopeV1
    assert dumps_envelope(decoded) == legacy_bytes
    assert EnvelopeV1.from_dict(LEGACY_WIRE) == envelope
    assert "turn_stop" not in dumps_envelope(envelope)


def test_v1_bytes_unchanged_for_empty_directives() -> None:
    wire = {"v": 1, "meta": {"hook": "h", "event": "tool.pre", "adapter": "a", "tier": "T0"}, "directives": []}
    expected = json.dumps(wire, separators=(",", ":"), sort_keys=True)
    envelope = envelope_for(EnvelopeMeta(hook="h", event="tool.pre", adapter="a"), ())
    assert type(envelope) is EnvelopeV1
    assert dumps_envelope(envelope) == expected


def test_v1_rejects_v2_and_turn_stop() -> None:
    stop = Directive.turn_stop("operator stopped the turn")
    with pytest.raises(ContractError, match="does not provide"):
        EnvelopeV1(meta=meta(), directives=(stop,))
    with pytest.raises(ContractError, match="does not provide"):
        EnvelopeV1(meta=meta(), directives=(Directive.deny("no"), stop))
    v2_wire = EnvelopeV2(meta=meta(), directives=(stop,)).to_dict()
    with pytest.raises(ContractError, match="expected 1"):
        EnvelopeV1.from_dict(v2_wire)
    with pytest.raises(ContractError, match="does not provide"):
        EnvelopeV1.from_dict({**LEGACY_WIRE, "directives": [{"kind": "turn_stop", "continue": False, "stop_reason": "x"}]})
    # A v2 wire cannot masquerade as v1; only the integer 2 selects v2.
    with pytest.raises(ContractError, match="expected 1"):
        EnvelopeV1(meta=meta(), v=2)


def test_v2_round_trip() -> None:
    stop = Directive.turn_stop("acceptance stall reached", continue_=False)
    deny = Directive.deny("blocked by hook", rule="acceptance_stall_launcher")
    envelope = EnvelopeV2(meta=meta(), directives=(deny, stop))
    assert envelope.v == 2
    wire = envelope.to_dict()
    assert wire["v"] == 2
    assert wire["directives"] == [
        {"kind": "deny", "reason": "blocked by hook", "rule": "acceptance_stall_launcher"},
        {"kind": "turn_stop", "continue": False, "stop_reason": "acceptance stall reached"},
    ]
    assert envelope_to_dict(envelope) == wire
    text = dumps_envelope(envelope)
    decoded = loads_envelope(text)
    assert type(decoded) is EnvelopeV2
    assert decoded == envelope
    assert dumps_envelope(decoded) == text
    assert envelope_from_dict(wire) == envelope
    assert EnvelopeV2.from_dict(wire) == envelope
    assert json.loads(text) == wire
    assert DIRECTIVE_CAPABILITIES[2] == frozenset({"turn_stop"})
    assert DIRECTIVE_CAPABILITIES[1] == frozenset()
    # envelope_for upgrades only when a turn_stop is actually present.
    assert type(envelope_for(meta(), (deny,))) is EnvelopeV1
    assert type(envelope_for(meta(), (deny, stop))) is EnvelopeV2
    assert envelope_for(meta(), (stop,)).directives == (stop,)


def test_turn_stop_field_validation() -> None:
    good = Directive.turn_stop("x" * TURN_STOP_REASON_MAX_CHARS)
    assert good.to_dict()["stop_reason"] == "x" * 2000
    assert Directive.from_dict(good.to_dict()) == good
    assert Directive.from_dict({"kind": "turn_stop", "continue": False, "stop_reason": "plain"}) == Directive.turn_stop("plain")

    malformed = [
        {"kind": "turn_stop"},
        {"kind": "turn_stop", "continue": False},
        {"kind": "turn_stop", "stop_reason": "missing continue"},
        {"kind": "turn_stop", "continue": True, "stop_reason": "x"},
        {"kind": "turn_stop", "continue": "false", "stop_reason": "x"},
        {"kind": "turn_stop", "continue": 0, "stop_reason": "x"},
        {"kind": "turn_stop", "continue": 1, "stop_reason": "x"},
        {"kind": "turn_stop", "continue": None, "stop_reason": "x"},
        {"kind": "turn_stop", "continue": False, "stop_reason": ""},
        {"kind": "turn_stop", "continue": False, "stop_reason": 7},
        {"kind": "turn_stop", "continue": False, "stop_reason": None},
        {"kind": "turn_stop", "continue": False, "stop_reason": ["x"]},
        {"kind": "turn_stop", "continue": False, "stop_reason": "x" * 2001},
        {"kind": "turn_stop", "continue": False, "stop_reason": "x", "extra": 1},
        {"kind": "turn_stop", "continue": False, "stop_reason": "x", "reason": "not allowed"},
        {"kind": "turn_stop", "continue": False, "stop_reason": "x", "gate": "dispatch_gate"},
    ]
    for raw in malformed:
        with pytest.raises(ContractError):
            Directive.from_dict(raw)
        if set(raw) <= {"kind", "continue", "stop_reason"}:
            with pytest.raises(ContractError):
                Directive(**{("continue_" if k == "continue" else k): v for k, v in raw.items() if k != "kind"}, kind="turn_stop")
    # Unknown dataclass keyword is a TypeError; known non-turn_stop fields fail cleanly.
    with pytest.raises(TypeError):
        Directive(kind="turn_stop", continue_=False, stop_reason="x", extra=1)
    for field_name in ("reason", "gate"):
        with pytest.raises(ContractError, match="do not belong to kind"):
            Directive(kind="turn_stop", continue_=False, stop_reason="x", **{field_name: "x"})
    # Constructor-only constraints.
    with pytest.raises(ContractError, match="continue"):
        Directive.turn_stop("x", continue_=True)
    with pytest.raises(ContractError, match="non-empty"):
        Directive.turn_stop("")
    with pytest.raises(ContractError, match="exceeds"):
        Directive.turn_stop("x" * 2001)
    with pytest.raises(ContractError, match="do not belong to kind"):
        Directive(kind="allow", continue_=False, stop_reason="x")
    # v2 rejects an unknown directive kind explicitly.
    with pytest.raises(ContractError, match="is not one of"):
        Directive.from_dict({"kind": "future_kind"})
    with pytest.raises(ContractError, match="is not one of"):
        EnvelopeV2.from_dict({**LEGACY_WIRE, "v": 2, "directives": [{"kind": "future_kind"}]})


@pytest.mark.parametrize("bad_version", [3, 0, -1, 99, None, 2.0, "2", True, False, [2]])
def test_codec_rejects_bad_envelope_versions(bad_version: object) -> None:
    assert type(bad_version) is not int or bad_version not in (1, 2)
    for wire in (
        {**LEGACY_WIRE, "v": bad_version},
        {k: v for k, v in LEGACY_WIRE.items() if k != "v"},
    ):
        if bad_version in (1, 2) and type(bad_version) is int:
            continue
        with pytest.raises(ContractError):
            envelope_from_dict(wire)
        with pytest.raises(ContractError):
            loads_envelope(json.dumps(wire))


def test_v2_rejects_malformed_turn_stop_on_wire() -> None:
    base = {"v": 2, "meta": LEGACY_WIRE["meta"], "directives": [{"kind": "turn_stop", "continue": False, "stop_reason": "ok"}]}
    assert type(envelope_from_dict(base)) is EnvelopeV2
    for directive in (
        {"kind": "turn_stop", "continue": True, "stop_reason": "ok"},
        {"kind": "turn_stop", "continue": "false", "stop_reason": "ok"},
        {"kind": "turn_stop", "continue": False, "stop_reason": ""},
        {"kind": "turn_stop", "continue": False, "stop_reason": 12},
        {"kind": "turn_stop", "continue": False, "stop_reason": "x" * 2001},
        {"kind": "turn_stop", "continue": False, "stop_reason": "ok", "extra": True},
        {"kind": "turn_stop", "continue": False},
    ):
        with pytest.raises(ContractError):
            envelope_from_dict({**base, "directives": [directive]})
    # Unknown top-level fields are still rejected in v2.
    with pytest.raises(ContractError, match="unknown field"):
        envelope_from_dict({**base, "extra": 1})
