"""Worker capability negotiation (A04): opt-in, fail-explicit, versioned."""

from __future__ import annotations

from pathlib import Path

import pytest

from pact_harness import engine as engine_module
from pact_harness.contract import (
    Directive,
    EnvelopeMeta,
    EventV1,
    SessionRef,
    ToolRef,
    envelope_for,
)
from pact_harness.runtime import warm


def event_payload() -> dict:
    return EventV1(
        id="evt_cap_1",
        kind="tool.pre",
        at="2026-12-17T00:00:00Z",
        adapter="dsh",
        session=SessionRef(id="sess-cap", cwd="/tmp"),
        tool=ToolRef(canonical="Edit", native="edit", input={}),
    ).to_dict()


def make_envelope(kind: str):
    meta = EnvelopeMeta(hook="sample_hook", event="tool.pre", adapter="dsh")
    if kind == "turn_stop":
        return envelope_for(meta, (Directive.turn_stop("budget exhausted"),))
    return envelope_for(meta, (Directive.inject("ordinary advice"),))


def request(**capabilities) -> dict:
    return {
        "type": "evaluate",
        "adapter": "dsh",
        "event": event_payload(),
        "state_root": "/tmp",
        **capabilities,
    }


@pytest.fixture
def evaluated(monkeypatch):
    state = {"kind": "ordinary"}
    monkeypatch.setattr(
        engine_module,
        "evaluate",
        lambda event, config, adapter=None: make_envelope(state["kind"]),
    )
    return state


def evaluate_now(req: dict, **kwargs) -> dict:
    return warm._evaluate_now(req, Path("/tmp/pact-plugin"), **kwargs)


def test_worker_protocol_banner() -> None:
    assert warm.worker_protocol() == {
        "envelopeVersions": [1, 2],
        "directives": ["turn_stop"],
    }


def test_new_pair_negotiates_v2(evaluated) -> None:
    evaluated["kind"] = "turn_stop"
    response = evaluate_now(
        request(), supported_envelope_versions=(1, 2), required_capabilities=("turn_stop",)
    )
    assert response["status"] == "ok"
    assert response["protocol"] == warm.worker_protocol()
    assert response["envelope"]["v"] == 2
    assert [d["kind"] for d in response["envelope"]["directives"]] == ["turn_stop"]
    assert response["envelope"]["directives"][0]["continue"] is False
    assert response["envelope"]["directives"][0]["stop_reason"] == "budget exhausted"


def test_new_pair_ordinary_stays_v1_with_banner(evaluated) -> None:
    response = evaluate_now(
        request(), supported_envelope_versions=(1, 2), required_capabilities=("turn_stop",)
    )
    assert response["status"] == "ok"
    assert response["protocol"] == warm.worker_protocol()
    assert response["envelope"]["v"] == 1
    assert [d["kind"] for d in response["envelope"]["directives"]] == ["inject"]


@pytest.mark.parametrize(
    "capabilities",
    [ {}, {"supported_envelope_versions": [1]}, {"supported_envelope_versions": [1], "required_capabilities": []} ],
)
def test_legacy_client_gets_error_not_v2(evaluated, capabilities) -> None:
    evaluated["kind"] = "turn_stop"
    response = evaluate_now(request(**capabilities))
    assert response["type"] == "evaluate"
    assert response["status"] == "error"
    assert response["code"] == "envelope_capability_required"
    assert "envelope" not in response
    assert "v2" in response["error"] or "turn_stop" in response["error"]


def test_client_advertising_only_v1_never_receives_turn_stop(evaluated) -> None:
    evaluated["kind"] = "turn_stop"
    response = evaluate_now(request(), supported_envelope_versions=(1,), required_capabilities=())
    assert response["status"] == "error"
    assert response["code"] == "envelope_capability_required"
    assert "envelope" not in response


def test_legacy_request_ordinary_returns_v1_and_banner(evaluated) -> None:
    response = evaluate_now(request())
    assert response["status"] == "ok"
    assert response["protocol"] == warm.worker_protocol()
    assert response["envelope"]["v"] == 1
    assert response["envelope"]["directives"][0]["kind"] == "inject"


def test_unsatisfiable_required_capability_fails_before_evaluation(evaluated) -> None:
    def should_not_run(*args, **kwargs):
        raise AssertionError("engine must not run when capabilities cannot be negotiated")

    engine_module.evaluate = should_not_run
    response = evaluate_now(
        request(), supported_envelope_versions=(1, 2), required_capabilities=("teleport",)
    )
    assert response["status"] == "error"
    assert response["code"] == "envelope_capability_required"
    assert "teleport" in response["error"]
    assert "envelope" not in response

    response = evaluate_now(
        request(), supported_envelope_versions=(1,), required_capabilities=("turn_stop",)
    )
    assert response["status"] == "error"
    assert response["code"] == "envelope_capability_required"
    assert "turn_stop" in response["error"]
    assert "envelope" not in response


def test_evaluate_request_rejects_wrong_capability_types(monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(warm, "_fork_call", lambda func, timeout_s, **kw: func())
    for bad in (
        {"supported_envelope_versions": "1"},
        {"supported_envelope_versions": [1, True]},
        {"supported_envelope_versions": [1, 2.0]},
        {"supported_envelope_versions": None},
        {"required_capabilities": "turn_stop"},
        {"required_capabilities": ["turn_stop", 3]},
        {"required_capabilities": [True]},
        {"required_capabilities": None},
    ):
        calls.append(warm._evaluate(request(**bad), Path("/tmp/pact-plugin")))
    assert all(r["status"] == "error" for r in calls)
    assert all(r["code"] == "invalid_worker_capabilities" for r in calls)
    assert all("envelope" not in r for r in calls)
    assert all("WorkerCapabilityRequestError" in r["error"] for r in calls)


def test_evaluate_request_forwards_advertised_capabilities(monkeypatch, evaluated) -> None:
    seen = {}

    def immediate(func, timeout_s, **kw):
        return func()

    original = warm._evaluate_now

    def capture(req, plugin_root, **kw):
        seen.update(kw)
        return original(req, plugin_root, **kw)

    monkeypatch.setattr(warm, "_fork_call", immediate)
    monkeypatch.setattr(warm, "_evaluate_now", capture)
    evaluated["kind"] = "turn_stop"
    response = warm._evaluate(
        request(supported_envelope_versions=[1, 2], required_capabilities=["turn_stop"]),
        Path("/tmp/pact-plugin"),
    )
    assert seen == {
        "supported_envelope_versions": (1, 2),
        "required_capabilities": ("turn_stop",),
    }
    assert response["status"] == "ok"
    assert response["envelope"]["v"] == 2
    assert response["protocol"] == warm.worker_protocol()
    evaluated["kind"] = "ordinary"
    legacy = warm._evaluate(request(), Path("/tmp/pact-plugin"))
    assert seen == {
        "supported_envelope_versions": (1,),
        "required_capabilities": (),
    }
    assert legacy["status"] == "ok"
