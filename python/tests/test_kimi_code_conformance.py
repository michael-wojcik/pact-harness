"""Production Kimi conformance evidence and real CLI doctor regressions."""

from __future__ import annotations

import copy
import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from pact_harness import cli, paths
from pact_harness.adapters.registry import get_adapter
from pact_harness.conformance import catalog, claims, coverage, gates
from pact_harness.install import kimi_code as kimi_install
from pact_harness.runtime.registry import HookRegistry


def harness_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    return root


def plugin_root() -> Path:
    plugin = paths.resolve_plugin_root(env={}, harness_root=harness_root())
    if plugin is None or not plugin.is_dir():
        pytest.skip("vendored submodule not checked out")
    return plugin


@pytest.fixture(scope="module")
def inventory() -> coverage.BridgeInventory:
    return coverage.read_kimi_bridge_inventory(harness_root())


@pytest.fixture(scope="module")
def matrix() -> gates.GateMatrix:
    return gates.load_matrix(gates.harness_matrix_path(harness_root(), "kimi-code"))


def live_mcp_names(payload: dict) -> list[str]:
    return [
        row["native"]
        for row in payload["tools"]
        if row["channel"] == "bridge"
        and row["availability"] == "bridge"
        and not row.get("declaredOnly", False)
    ]


def evaluate_claims(*, unsupported_doc: str | None = None) -> claims.ClaimReport:
    root = harness_root()
    document = (
        unsupported_doc
        if unsupported_doc is not None
        else claims.unsupported_declaration_path(root, "kimi-code").read_text(
            encoding="utf-8"
        )
    )
    return claims.evaluate_claim_matrix(
        claims.read_claim_matrix(
            root / "docs" / "conformance" / "kimi-code-claim-matrix.json"
        ),
        declared=[
            item.value for item in get_adapter("kimi-code").capabilities.capabilities
        ],
        repo_root=root,
        unsupported_doc=document,
        adapter_id="kimi-code",
        witness_bindings_relative=Path(
            "docs/conformance/kimi-code-witness-bindings.json"
        ),
    )


def test_python_host_inventory_is_bound_to_real_captured_hooks(
    inventory: coverage.BridgeInventory, monkeypatch: pytest.MonkeyPatch
) -> None:
    emitted = {item.kind for item in inventory.emitted}
    assert len(emitted) == 13
    assert "agent.idle" not in emitted
    assert {item.capability for item in inventory.unsupported} == {"event.agent.idle"}
    assert {item.dsh_hook for item in inventory.emitted if item.kind == "agent.spawn.pre"} == {
        "PreToolUse"
    }
    assert {item.dsh_hook for item in inventory.emitted if item.kind == "task.completed"} == {
        "TurnStarted"
    }
    assert {"Agent", "Bash", "FetchURL", "TodoList", "select_tools"} <= inventory.native_tools
    assert len(inventory.evidence) == 8
    monkeypatch.setattr(
        coverage.shutil,
        "which",
        lambda *args, **kwargs: pytest.fail("Kimi inventory must not look up Node"),
    )
    again = coverage.read_kimi_bridge_inventory(harness_root())
    assert {item.kind for item in again.emitted} == emitted


@pytest.mark.parametrize("mode", ["shadow", "enforce"])
def test_real_matrices_are_clean_in_both_managed_modes(
    mode: str, inventory: coverage.BridgeInventory, matrix: gates.GateMatrix
) -> None:
    coverage_report = coverage.evaluate_coverage(plugin_root(), "kimi-code", inventory)
    gate_report = gates.evaluate_matrix(
        matrix,
        registry=HookRegistry.from_plugin_root(plugin_root()),
        emitted_kinds=[item.kind for item in inventory.emitted],
        emitted_hooks={item.kind: item.dsh_hook for item in inventory.emitted},
        profile={"mode": mode},
        activation={"mode": mode},
        adapter_id="kimi-code",
    )
    payload = catalog.read_catalog(catalog.catalog_path(harness_root(), "kimi-code"))
    catalog_report = catalog.evaluate_catalog(
        payload,
        matrix=matrix,
        adapter_id="kimi-code",
        observed_tools=inventory.native_tools,
        live_tools=live_mcp_names(payload),
        live_channel="bridge",
        live_drift_is_error=True,
    )
    claim_report = evaluate_claims()
    assert coverage_report.failures == ()
    assert coverage_report.registrations == 35
    assert coverage.summarize(coverage_report)["reachable"] == 34
    assert gate_report.failures == ()
    assert len(gate_report.rows) == 14
    assert catalog_report.failures == ()
    assert catalog_report.warnings == ()
    assert catalog_report.declared == 48
    assert len(live_mcp_names(payload)) == 19
    assert claim_report.failures == ()
    assert claim_report.summary["claimed"] == 19
    assert claim_report.summary["declared_unsupported"] == 11


def test_missing_native_emitter_fails_coverage_and_gate_witnesses(
    inventory: coverage.BridgeInventory, matrix: gates.GateMatrix
) -> None:
    drifted = replace(
        inventory,
        emitted=tuple(
            item
            for item in inventory.emitted
            if item.kind not in {"tool.pre", "agent.spawn.pre"}
        ),
    )
    coverage_report = coverage.evaluate_coverage(plugin_root(), "kimi-code", drifted)
    gate_report = gates.evaluate_matrix(
        matrix,
        emitted_kinds=[item.kind for item in drifted.emitted],
        emitted_hooks={item.kind: item.dsh_hook for item in drifted.emitted},
        adapter_id="kimi-code",
    )
    assert "capability_without_witness: event.tool.pre (would run as kind tool.pre)" in (
        coverage_report.failures
    )
    assert any("never_emitted: PreToolUse" in item for item in coverage_report.failures)
    assert any(
        "gate_emitter_unwitnessed: merge_guard_pre kind tool.pre" in item
        for item in gate_report.failures
    )


def test_corrupt_declared_hook_capture_is_an_error(tmp_path: Path) -> None:
    import shutil

    root = harness_root()
    host = tmp_path / "adapters" / "kimi-code"
    shutil.copytree(root / "adapters" / "kimi-code", host)
    (tmp_path / "docs" / "conformance").mkdir(parents=True)
    shutil.copy2(
        root / "docs" / "conformance" / "kimi-code-claim-matrix.json",
        tmp_path / "docs" / "conformance" / "kimi-code-claim-matrix.json",
    )
    fixture = host / "fixtures" / "basic.jsonl"
    records = [json.loads(line) for line in fixture.read_text().splitlines()]
    pre = next(record for record in records if record["payload"]["hook_event_name"] == "PreToolUse")
    del pre["payload"]["tool_call_id"]
    fixture.write_text("".join(json.dumps(record) + "\n" for record in records))
    with pytest.raises(coverage.CoverageError, match="tool_call_id"):
        coverage.read_kimi_bridge_inventory(tmp_path)


def test_missing_unsupported_event_matrix_is_an_error(tmp_path: Path) -> None:
    import shutil

    (tmp_path / "adapters").mkdir()
    shutil.copytree(
        harness_root() / "adapters" / "kimi-code", tmp_path / "adapters" / "kimi-code"
    )
    with pytest.raises(coverage.CoverageError, match="unsupported-event declarations"):
        coverage.read_kimi_bridge_inventory(tmp_path)


def test_mcp_drift_is_an_error_and_declared_only_rows_are_not_live(
    matrix: gates.GateMatrix,
) -> None:
    payload = catalog.read_catalog(catalog.catalog_path(harness_root(), "kimi-code"))
    live = live_mcp_names(payload)
    missing = live[1:]
    missing_report = catalog.evaluate_catalog(
        payload,
        matrix=matrix,
        adapter_id="kimi-code",
        live_tools=missing,
        live_channel="bridge",
        live_drift_is_error=True,
    )
    assert f"catalog_tool_not_live: {live[0]}" in missing_report.failures
    unexpected = [*live, "mcp__other__pact_task_create"]
    extra_report = catalog.evaluate_catalog(
        payload,
        matrix=matrix,
        adapter_id="kimi-code",
        live_tools=unexpected,
        live_channel="bridge",
        live_drift_is_error=True,
    )
    assert "live_tool_not_in_catalog: mcp__other__pact_task_create" in extra_report.failures
    assert not any("ReadMediaFile" in item or "WebSearch" in item for item in extra_report.failures)


def test_unsupported_claim_must_bind_kimi_document_and_sidecar() -> None:
    document = claims.unsupported_declaration_path(harness_root(), "kimi-code").read_text(
        encoding="utf-8"
    )
    report = evaluate_claims(
        unsupported_doc=document.replace("Capability.EVENT_AGENT_IDLE", "")
    )
    assert "claim_matrix_declared_unsupported_unbound: event.agent.idle" in report.failures

    root = harness_root()
    payload = copy.deepcopy(
        claims.read_claim_matrix(
            root / "docs" / "conformance" / "kimi-code-claim-matrix.json"
        )
    )
    payload["capabilities"]["event.agent.idle"]["witnesses"] = []
    drifted = claims.evaluate_claim_matrix(
        payload,
        declared=[item.value for item in get_adapter("kimi-code").capabilities.capabilities],
        repo_root=root,
        unsupported_doc=document,
        adapter_id="kimi-code",
        witness_bindings_relative=Path(
            "docs/conformance/kimi-code-witness-bindings.json"
        ),
    )
    assert any(
        "claim_matrix_bound_witness_missing: event.agent.idle" in item
        for item in drifted.failures
    )


@pytest.fixture
def doctor_root():
    import shutil
    import tempfile

    root = Path(tempfile.mkdtemp(prefix="pact-m12-", dir="/tmp"))
    try:
        yield root
    finally:
        shutil.rmtree(root)


def install_managed(
    doctor_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mode: str,
) -> None:
    root = harness_root()
    home = doctor_root / "home"
    kimi = doctor_root / "kimi"
    state = doctor_root / "state"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("KIMI_CODE_HOME", str(kimi))
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setenv("PACT_PYTHON", sys.executable)
    monkeypatch.setenv("PACT_PLUGIN_ROOT", str(plugin_root()))
    monkeypatch.setenv("PACT_GH", str(doctor_root / "missing-gh"))
    monkeypatch.delenv("PACT_DEV_LINK", raising=False)
    monkeypatch.setattr(
        kimi_install,
        "_probe_cli",
        lambda *args: {"version": "2.10.0", "config_ok": True},
    )
    monkeypatch.setattr(
        kimi_install,
        "_desktop_payload",
        lambda: {"version": "1.7.0", "supported": True},
    )
    assert cli.main(
        [
            "install",
            "kimi-code",
            "--mode",
            mode,
            "--main-agent",
            "pact-orchestrator",
        ]
    ) == 0
    capsys.readouterr()
    assert root is not None


def run_doctor(capsys: pytest.CaptureFixture[str]) -> tuple[int, dict]:
    code = cli.main(["doctor", "--adapter", "kimi-code", "--json"])
    return code, json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("mode", ["shadow", "enforce"])
def test_real_cli_doctor_is_green_with_fresh_roots_and_real_mcp_health(
    doctor_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mode: str,
) -> None:
    install_managed(doctor_root, monkeypatch, capsys, mode)
    code, payload = run_doctor(capsys)
    assert code == 0, payload["errors"]
    assert payload["errors"] == []
    assert payload["event_coverage"]["reachable"] == 34
    assert len(payload["event_coverage"]["emitted"]) == 13
    assert len(payload["gates"]["rows"]) == 14
    assert payload["gates"]["source"] == "profile"
    assert len(payload["gates"]["enforced"]) == (14 if mode == "enforce" else 0)
    assert payload["tool_catalog"]["summary"]["observed"] == 19
    assert payload["claim_matrix"]["summary"]["rows"] == 30
    assert payload["kimi_code"]["tool_claims"]["ok"] is True
    assert payload["kimi_code"]["warm"]["ok"] is True
    assert len(payload["kimi_code"]["tool_claims"]["tools"]) == 19


def test_real_cli_doctor_surfaces_live_mcp_drift(
    doctor_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    install_managed(doctor_root, monkeypatch, capsys, "shadow")
    real_probe = kimi_install._mcp_probe

    def missing_one(*args, **kwargs):
        result = real_probe(*args, **kwargs)
        result["tools"] = [name for name in result["tools"] if name != "pact_status"]
        return result

    monkeypatch.setattr(kimi_install, "_mcp_probe", missing_one)
    code, payload = run_doctor(capsys)
    assert code == 1
    assert "catalog_tool_not_live: mcp__pact__pact_status" in payload["errors"]
    assert payload["kimi_code"]["tool_claims"]["initialized"] is True
    assert payload["kimi_code"]["warm"]["ok"] is True


def test_real_cli_doctor_fails_for_missing_gate_matrix(
    doctor_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    install_managed(doctor_root, monkeypatch, capsys, "shadow")
    monkeypatch.setattr(
        gates,
        "harness_matrix_path",
        lambda root, adapter_id="dsh": doctor_root / "missing-gate-matrix.json",
    )
    code, payload = run_doctor(capsys)
    assert code == 1
    assert any("gate_matrix_load_failed" in item for item in payload["errors"])
    assert payload["gate_matrix_error"] is not None


def test_real_cli_doctor_fails_for_corrupt_claim_matrix(
    doctor_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    install_managed(doctor_root, monkeypatch, capsys, "shadow")
    corrupt = doctor_root / "corrupt-claims.json"
    corrupt.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(type(get_adapter("kimi-code")), "claim_matrix", str(corrupt))
    code, payload = run_doctor(capsys)
    assert code == 1
    assert any("claim_matrix_load_failed" in item for item in payload["errors"])


@pytest.mark.parametrize(
    ("scenario", "expected"),
    [
        ("corrupt-catalog", "tool_catalog_load_failed"),
        ("unwitnessed-events", "capability_without_witness: event.tool.pre"),
        ("unsupported-claim", "claim_matrix_declared_unsupported_unbound: event.agent.idle"),
    ],
)
def test_real_cli_doctor_rejects_broken_required_evidence(
    doctor_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    scenario: str,
    expected: str,
) -> None:
    install_managed(doctor_root, monkeypatch, capsys, "shadow")
    if scenario == "corrupt-catalog":
        corrupt = doctor_root / "corrupt-catalog.json"
        corrupt.write_text("{not json", encoding="utf-8")
        monkeypatch.setattr(type(get_adapter("kimi-code")), "tool_catalog", str(corrupt))
    elif scenario == "unwitnessed-events":
        real_inventory = coverage.read_kimi_bridge_inventory

        def without_pre(root: Path, **kwargs):
            inventory = real_inventory(root, **kwargs)
            return replace(
                inventory,
                emitted=tuple(
                    item
                    for item in inventory.emitted
                    if item.kind not in {"tool.pre", "agent.spawn.pre"}
                ),
            )

        monkeypatch.setattr(coverage, "read_kimi_bridge_inventory", without_pre)
    else:
        source = claims.unsupported_declaration_path(harness_root(), "kimi-code").read_text(
            encoding="utf-8"
        )
        unbound = doctor_root / "kimi-code.md"
        unbound.write_text(source.replace("Capability.EVENT_AGENT_IDLE", ""), encoding="utf-8")
        monkeypatch.setattr(
            claims,
            "unsupported_declaration_path",
            lambda root, adapter_id="dsh": unbound,
        )
    code, payload = run_doctor(capsys)
    assert code == 1
    assert any(expected in item for item in payload["errors"])
