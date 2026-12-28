"""W-TIER-1 (G-17): the tier an adapter derives is the tier the docs declare.

Two failure modes this binds:

* an adapter that ships but cannot be reached by detection (the `generic`/`mcp`
  id drift) would let `pact doctor` call the platform unimplemented on exactly
  the host where the shipped portable adapter is the answer;
* a doc that claims a higher tier than the capability set earns would sell
  enforcement that does not exist (the plan's old T1 claim for MCP).

The tier is never configured: it is derived from the adapter's CapabilitySet.
These tests compare it with the doctor's report and with the docs' prose.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from pact_harness import cli, paths
from pact_harness.adapters.registry import (
    ADAPTER_ALIASES,
    available_adapters,
    detect_adapter,
    get_adapter,
    normalize_adapter_id,
)
from pact_harness.capabilities import Capability, Tier


def harness_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    return root


#: Capabilities that would let PACT observe, veto or ask about a tool call. The
#: portable adapter must declare none of them: MCP is a client the model calls,
#: so the platform never sees the tool loop.
CONTROL_CLAIMS = frozenset(
    {
        Capability.CONTROL_TOOL_VETO,
        Capability.CONTROL_TOOL_ASK,
        Capability.CONTROL_TURN_BLOCK,
    }
)

#: adapter id -> the docs statements that declare its tier. Each pattern must
#: keep matching the prose and must keep naming the derived tier.
DOC_TIER_CLAIMS: dict[str, tuple[tuple[str, str], ...]] = {
    "mcp": (
        ("docs/platforms/mcp.md", r"reports tier `(T\d)`"),
        ("docs/platforms/generic.md", r"\(tier (T\d)\)"),
    ),
    "dsh": (("docs/platforms/dsh.md", r"declares \*\*(T\d)\*\*"),),
    "antigravity": (("docs/platforms/antigravity.md", r"declares \*\*(T\d)\*\*"),),
    "claude-code": (("docs/platforms/claude-code.md", r"# (T\d), the reference tier"),),
    "kimi-code": (("docs/platforms/kimi-code.md", r"declares \*\*(T\d)\*\*"),),
}


def _hermetic(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PACT_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh"))
    monkeypatch.setenv("ANTIGRAVITY_CONFIG_DIR", str(tmp_path / "agy-config"))
    for marker in (
        "PACT_ADAPTER",
        "DSH_SESSION_ID",
        "DSH_PROFILE",
        "ANTIGRAVITY_APP_DATA_DIR",
        "ANTIGRAVITY_SESSION_ID",
        "ANTIGRAVITY_CONVERSATION_ID",
        "ANTIGRAVITY_AGENT",
        "ANTIGRAVITY_PLUGIN_ROOT",
        "AGY_SESSION_ID",
        "CLAUDE_PLUGIN_ROOT",
        "CLAUDE_CONFIG_DIR",
        "KIMI_PLUGIN_ROOT",
        "KIMI_CODE_HOME",
        "KIMI_CODE_SESSION_ID",
        "KIMI_CODE_WORKSPACE_ID",
    ):
        monkeypatch.delenv(marker, raising=False)


def doctor_payload(
    capsys: pytest.CaptureFixture[str], adapter: str, *extra: str
) -> tuple[int, dict]:
    code = cli.main(["doctor", "--adapter", adapter, "--json", *extra])
    return code, json.loads(capsys.readouterr().out)


def test_the_portable_adapter_claims_nothing_that_could_observe_or_veto() -> None:
    declared = get_adapter("mcp").capabilities
    assert declared.capabilities == frozenset()
    assert not (declared.capabilities & CONTROL_CLAIMS)
    assert declared.tier is Tier.T0


def test_each_shipped_adapter_derives_the_documented_tier() -> None:
    assert get_adapter("mcp").capabilities.tier is Tier.T0
    assert get_adapter("dsh").capabilities.tier is Tier.T2
    assert get_adapter("antigravity").capabilities.tier is Tier.T2
    assert get_adapter("claude-code").capabilities.tier is Tier.T3
    assert get_adapter("kimi-code").capabilities.tier is Tier.T2
    assert not get_adapter("kimi-code").capabilities.has(Capability.NATIVE_TASK_BOARD)


def test_doctor_reports_the_derived_tier(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _hermetic(monkeypatch, tmp_path)
    for adapter_id in ("mcp", "dsh", "antigravity", "claude-code", "kimi-code"):
        _code, payload = doctor_payload(capsys, adapter_id)
        assert payload["tier"] == get_adapter(adapter_id).capabilities.tier.value
        assert payload["adapter_implemented"] is True


def test_mcp_cannot_pass_a_tier_above_t0(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _hermetic(monkeypatch, tmp_path)
    # T0 is met; T1 is not implementable, so the doctor must refuse the claim.
    _code, at_t0 = doctor_payload(capsys, "mcp", "--require-tier", "T0")
    assert not any("below the required" in error for error in at_t0["errors"])
    code, above = doctor_payload(capsys, "mcp", "--require-tier", "T1")
    assert code == 1
    assert any("below the required T1" in error for error in above["errors"])


def test_the_generic_alias_resolves_to_the_shipped_adapter() -> None:
    assert ADAPTER_ALIASES == {"agy": "antigravity", "generic": "mcp"}
    assert normalize_adapter_id("generic") == "mcp"
    assert normalize_adapter_id(" mcp ") == "mcp"
    assert get_adapter("generic").id == "mcp"
    assert normalize_adapter_id("agy") == "antigravity"
    assert normalize_adapter_id(" agy ") == "antigravity"
    assert get_adapter("agy").id == "antigravity"


def test_detection_returns_shipped_ids_except_an_explicit_typo() -> None:
    shipped = (
        ({}, "mcp"),
        ({"PACT_ADAPTER": "generic"}, "mcp"),
        ({"PACT_ADAPTER": "agy"}, "antigravity"),
        ({"PACT_ADAPTER": " dsh "}, "dsh"),
        ({"DSH_SESSION_ID": "s"}, "dsh"),
        ({"ANTIGRAVITY_APP_DATA_DIR": "/tmp/agy"}, "antigravity"),
        ({"ANTIGRAVITY_SESSION_ID": "s"}, "antigravity"),
        ({"CLAUDE_PLUGIN_ROOT": "/tmp/plugin"}, "claude-code"),
        ({"KIMI_PLUGIN_ROOT": "/tmp/plugin"}, "kimi-code"),
        ({"KIMI_CODE_HOME": "/tmp/kimi"}, "mcp"),
    )
    for environ, expected in shipped:
        detected = detect_adapter(environ)
        assert detected == expected
        assert detected in available_adapters()

    # An explicit typo is passed through on purpose: the resolver names it
    # instead of detection silently guessing a different adapter.
    typo = detect_adapter({"PACT_ADAPTER": "genric"})
    assert typo == "genric"
    assert typo not in available_adapters()


def test_cli_doctor_accepts_the_legacy_alias(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _hermetic(monkeypatch, tmp_path)
    code, payload = doctor_payload(capsys, "generic")
    assert code == (1 if payload["errors"] else 0)
    assert payload["adapter"] == "mcp"
    assert payload["adapter_implemented"] is True
    assert payload["tier"] == "T0"
    assert not any("not implemented" in note for note in payload["notes"])

    code_agy, payload_agy = doctor_payload(capsys, "agy")
    assert code_agy == (1 if payload_agy["errors"] else 0)
    assert payload_agy["adapter"] == "antigravity"
    assert payload_agy["adapter_implemented"] is True
    assert payload_agy["tier"] == "T2"
    assert not any("not implemented" in note for note in payload_agy["notes"])


def test_the_docs_declare_the_derived_tier() -> None:
    root = harness_root()
    for adapter_id, claims in DOC_TIER_CLAIMS.items():
        derived = get_adapter(adapter_id).capabilities.tier.value
        for relative, pattern in claims:
            path = root / relative
            text = path.read_text(encoding="utf-8")
            match = re.search(pattern, text)
            assert match is not None, f"{relative} no longer states {adapter_id}'s tier"
            assert match.group(1) == derived, (
                f"{relative} declares {match.group(1)} but {adapter_id} derives {derived}"
            )


def test_the_plan_declares_generic_mcp_at_t0() -> None:
    # G-17's docs half: the old "Declared tier: T1" claim is gone and M4's exit
    # criterion is T0. These are the statements the design says must change.
    text = (harness_root() / "docs/plan.md").read_text(encoding="utf-8")
    assert "Declared tier: T0 (amended in P5, G-17)" in text
    assert "Declared tier: T1" not in text
    assert "doctor reports T0 and refuses enforce" in text
