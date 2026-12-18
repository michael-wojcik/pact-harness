"""A01: strict envelope v1 bytes, v2 turn_stop carrier, and field validation."""

from __future__ import annotations

import json

import pytest

from pact_harness.capabilities import Tier
from pact_harness.contract import (
    DIRECTIVE_CAPABILITIES,
    ENVELOPE_VERSIONS,
    TURN_STOP_CAPABILITY,
    TURN_STOP_GATE_MAX_CHARS,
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
from pact_harness.contract.directives import (
    TURN_STOP_GATE_WHITESPACE_CODE_POINTS,
    isBlankTurnStopGate,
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
    assert TURN_STOP_GATE_MAX_CHARS == 200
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
        {"kind": "turn_stop", "continue": False, "stop_reason": "x", "gate": ""},
        {"kind": "turn_stop", "continue": False, "stop_reason": "x", "gate": "   \t\n"},
        {"kind": "turn_stop", "continue": False, "stop_reason": "x", "gate": 7},
        {"kind": "turn_stop", "continue": False, "stop_reason": "x", "gate": ["dispatch_gate"]},
        {"kind": "turn_stop", "continue": False, "stop_reason": "x", "gate": {"name": "dispatch_gate"}},
        {"kind": "turn_stop", "continue": False, "stop_reason": "x", "gate": True},
        {"kind": "turn_stop", "continue": False, "stop_reason": "x", "gate": "g" * 201},
        {"kind": "turn_stop", "continue": False, "stop_reason": "x", "gate": "\U0001f600" * 201},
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
    for field_name in ("reason",):
        with pytest.raises(ContractError, match="do not belong to kind"):
            Directive(kind="turn_stop", continue_=False, stop_reason="x", **{field_name: "x"})
    # An absent/null attribution is schema-valid legacy output; a present gate
    # is an optional additive non-blank code-point-bounded hook name.
    plain = Directive.turn_stop("x")
    assert plain.gate is None
    assert "gate" not in plain.to_dict()
    assert Directive.from_dict({"kind": "turn_stop", "continue": False, "stop_reason": "x", "gate": None}) == plain
    attributed = Directive.turn_stop("x", gate="acceptance_stall_launcher")
    assert attributed.gate == "acceptance_stall_launcher"
    assert attributed.to_dict() == {
        "kind": "turn_stop", "continue": False, "stop_reason": "x", "gate": "acceptance_stall_launcher"
    }
    assert Directive.from_dict(attributed.to_dict()) == attributed
    for bound_gate in ("g" * TURN_STOP_GATE_MAX_CHARS, "\U0001f600" * TURN_STOP_GATE_MAX_CHARS):
        bounded = Directive.turn_stop("x", gate=bound_gate)
        assert bounded.gate == bound_gate
        assert len(bounded.gate) == TURN_STOP_GATE_MAX_CHARS
        wire = EnvelopeV2(meta=meta(), directives=(bounded,)).to_dict()
        assert wire["directives"][0]["gate"] == bound_gate
        assert loads_envelope(json.dumps(wire, ensure_ascii=False)) == EnvelopeV2(meta=meta(), directives=(bounded,))
    for bad_gate in ("", "  \t\n", "g" * 201, "\U0001f600" * 201, 7, True, ["g"], {"gate": "g"}):
        with pytest.raises(ContractError):
            Directive.turn_stop("x", gate=bad_gate)
    # Constructor-only constraints.
    with pytest.raises(ContractError, match="continue"):
        Directive.turn_stop("x", continue_=True)
    with pytest.raises(ContractError, match="non-empty"):
        Directive.turn_stop("")
    with pytest.raises(ContractError, match="exceeds"):
        Directive.turn_stop("x" * 2001)
    with pytest.raises(ContractError, match="do not belong to kind"):
        Directive(kind="allow", continue_=False, stop_reason="x")
    # The optional attribution is exclusive to turn_stop, not a general deny
    # or legacy-carrier field.
    with pytest.raises(ContractError, match="do not belong to kind"):
        Directive.from_dict({"kind": "deny", "reason": "no" , "gate": "dispatch_gate"})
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
        {"kind": "turn_stop", "continue": False, "stop_reason": "ok", "gate": ""},
        {"kind": "turn_stop", "continue": False, "stop_reason": "ok", "gate": "   "},
        {"kind": "turn_stop", "continue": False, "stop_reason": "ok", "gate": 12},
        {"kind": "turn_stop", "continue": False, "stop_reason": "ok", "gate": ["hook"]},
        {"kind": "turn_stop", "continue": False, "stop_reason": "ok", "gate": "g" * 201},
        {"kind": "turn_stop", "continue": False, "stop_reason": "ok", "gate": "\U0001f600" * 201},
    ):
        with pytest.raises(ContractError):
            envelope_from_dict({**base, "directives": [directive]})
    # A wire stop carrying valid attribution is accepted and survives codec.
    attributed_wire = {**base, "directives": [{**base["directives"][0], "gate": "acceptance_stall_launcher"}]}
    decoded = envelope_from_dict(attributed_wire)
    assert decoded.directives[0].gate == "acceptance_stall_launcher"
    assert loads_envelope(json.dumps(attributed_wire)) == decoded
    assert decoded.to_dict() == attributed_wire
    # Unknown top-level fields are still rejected in v2.
    with pytest.raises(ContractError, match="unknown field"):
        envelope_from_dict({**base, "extra": 1})


def test_envelope_rejects_multiple_turn_stops() -> None:
    first = Directive.turn_stop("first stop")
    second = Directive.turn_stop("second stop")
    # Construction rejects duplicates, including when other directives sit
    # between them; v1 still rejects the first for its missing capability.
    with pytest.raises(ContractError, match=r"directives\[1\].*multiple turn_stop"):
        EnvelopeV2(meta=meta(), directives=(first, second))
    with pytest.raises(ContractError, match=r"directives\[2\].*multiple turn_stop"):
        EnvelopeV2(meta=meta(), directives=(Directive.deny("blocked", rule="g"), first, second))
    with pytest.raises(ContractError, match=r"directives\[1\]|does not provide"):
        EnvelopeV1(meta=meta(), directives=(first, second))
    # envelope_for and both wire decode paths use the same contract validator.
    with pytest.raises(ContractError, match="multiple turn_stop"):
        envelope_for(meta(), (first, second))
    wire = {
        "v": 2,
        "meta": meta().to_dict(),
        "directives": [
            {"kind": "block", "reason": "turn refused", "gate": "stop_gate"},
            first.to_dict(),
            second.to_dict(),
        ],
    }
    with pytest.raises(ContractError, match=r"directives\[2\].*multiple turn_stop"):
        EnvelopeV2.from_dict(wire)
    with pytest.raises(ContractError, match=r"directives\[2\].*multiple turn_stop"):
        envelope_from_dict(wire)
    with pytest.raises(ContractError, match=r"directives\[2\].*multiple turn_stop"):
        loads_envelope(json.dumps(wire))
    # Exactly one stop still passes construction, round-trip and wire decode.
    single = EnvelopeV2(meta=meta(), directives=(Directive.block("turn refused", gate="stop_gate"), first))
    assert loads_envelope(dumps_envelope(single)) == single


def test_turn_stop_reason_bound_counts_unicode_code_points() -> None:
    """The 2000-character bound counts code points, not UTF-16 code units."""
    astral = "\U0001f600"  # one code point, two UTF-16 code units
    at_bound = astral * TURN_STOP_REASON_MAX_CHARS
    assert len(at_bound) == 2000
    accepted = Directive.turn_stop(at_bound)
    assert accepted.stop_reason == at_bound
    assert len(accepted.stop_reason) == TURN_STOP_REASON_MAX_CHARS
    envelope = EnvelopeV2(meta=meta(), directives=(accepted,))
    wire = json.dumps(envelope.to_dict(), ensure_ascii=False)
    assert loads_envelope(wire) == envelope
    assert loads_envelope(dumps_envelope(envelope)).directives[0].stop_reason == at_bound
    # Also exercise the boundary where a UTF-16 based counter would still
    # accept the value en route to rejecting the genuinely oversize one.
    below_a_utf16_count = astral * (TURN_STOP_REASON_MAX_CHARS // 2 + 1)
    assert len(below_a_utf16_count) == 1001
    assert Directive.turn_stop(below_a_utf16_count).stop_reason == below_a_utf16_count
    over = astral * (TURN_STOP_REASON_MAX_CHARS + 1)
    with pytest.raises(ContractError, match="exceeds 2000 characters"):
        Directive.turn_stop(over)
    with pytest.raises(ContractError, match="exceeds 2000 characters"):
        Directive.from_dict({"kind": "turn_stop", "continue": False, "stop_reason": over})
    bad_wire = {"v": 2, "meta": meta().to_dict(), "directives": [{"kind": "turn_stop", "continue": False, "stop_reason": over}]}
    with pytest.raises(ContractError, match="exceeds 2000 characters"):
        envelope_from_dict(bad_wire)
    with pytest.raises(ContractError, match="exceeds 2000 characters"):
        loads_envelope(json.dumps(bad_wire, ensure_ascii=False))


def test_turn_stop_gate_blank_set_is_explicit_shared_and_preserves_raw_nonblank() -> None:
    """R17c F-R17-SEC-02: the shared 30-code-point set, not host strip rules."""
    expected = [
        0x0009, 0x000A, 0x000B, 0x000C, 0x000D,
        0x001C, 0x001D, 0x001E, 0x001F, 0x0020,
        0x0085, 0x00A0, 0x1680,
        0x2000, 0x2001, 0x2002, 0x2003, 0x2004, 0x2005,
        0x2006, 0x2007, 0x2008, 0x2009, 0x200A,
        0x2028, 0x2029, 0x202F, 0x205F, 0x3000, 0xFEFF,
    ]
    assert len(expected) == 30
    assert isinstance(TURN_STOP_GATE_WHITESPACE_CODE_POINTS, frozenset)
    assert sorted(TURN_STOP_GATE_WHITESPACE_CODE_POINTS) == expected
    assert isBlankTurnStopGate("") is True
    for point in expected:
        gate = chr(point)
        assert isBlankTurnStopGate(gate) is True, f"blank U+{point:04X}"
        with pytest.raises(ContractError, match="must not be blank"):
            Directive.turn_stop("x", gate=gate)
        wire = {
            "kind": "turn_stop", "continue": False, "stop_reason": "x", "gate": gate,
        }
        with pytest.raises(ContractError, match="must not be blank"):
            Directive.from_dict(wire)
        with pytest.raises(ContractError, match="must not be blank"):
            envelope_from_dict({
                "v": 2, "meta": LEGACY_WIRE["meta"], "directives": [wire],
            })
    all_blank = "".join(chr(point) for point in expected)
    assert isBlankTurnStopGate(all_blank) is True
    with pytest.raises(ContractError, match="must not be blank"):
        Directive.turn_stop("x", gate=all_blank + "\n\t")
    assert isBlankTurnStopGate("\u200b") is False  # zero-width space is not blank
    assert isBlankTurnStopGate(" \u200b ") is False
    assert isBlankTurnStopGate("\x01") is False  # non-whitespace controls are nonblank

    mixed = " \ufeffacceptance_stall_launcher\u200b\U0001f600\x1c "
    for raw in ("\u200b", "\x01", mixed, " g" * 100, "\U0001f600" * 200):
        directive = Directive.turn_stop("nonblank", gate=raw)
        assert directive.gate == raw, "validated attribution is preserved exactly"
        assert directive.to_dict()["gate"] == raw
        wire = {
            "v": 2,
            "meta": LEGACY_WIRE["meta"],
            "directives": [{"kind": "turn_stop", "continue": False, "stop_reason": "nonblank", "gate": raw}],
        }
        decoded = envelope_from_dict(wire)
        assert decoded.directives[0].gate == raw
        assert decoded.to_dict() == wire
        assert loads_envelope(dumps_envelope(decoded)) == decoded
        assert json.loads(dumps_envelope(decoded))["directives"][0]["gate"] == raw
