"""Production Antigravity conformance suite and live doctor regressions.

Location: python/tests/test_antigravity_conformance.py
Summary: Validates all 4+1 Antigravity conformance artifacts (gate matrix, tool
         catalog, claim matrix, v2 witness bindings, and parity matrix), direct
         Claude vs Antigravity real vendored git_commit_check staged-secret
         verdict parity, verbatim rendered gate-matrix docs sync, mutation
         controls, and live `pact doctor --adapter antigravity` plugin/drift
         health checks. Zero skips and zero xfails.
Used by: pytest (Wave 2 WS-4 and full regression suite).
"""

from __future__ import annotations

import copy
import errno
import json
import os
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from pact_harness import cli, paths
from pact_harness.adapters.antigravity import LIVE_NATIVE_TOOLS, AntigravityAdapter
from pact_harness.adapters.antigravity_bridge import (
    MATRIX_GATE_IDS,
    BridgeConfig,
    handle_hook_payload,
)
from pact_harness.adapters.claude_code import ClaudeCodeAdapter
from pact_harness.adapters.registry import get_adapter
from pact_harness.capabilities import Capability, applicability_for
from pact_harness.conformance import catalog, claims, coverage, gates
from pact_harness.engine import EngineConfig, evaluate
from pact_harness.install.antigravity import install_antigravity
from pact_harness.mcp.tools import TOOL_DEFINITIONS
from pact_harness.runtime.registry import HookRegistry
from pact_harness.runtime.vocabulary import DECLARED_UPSTREAM_ONLY, MUTATING_TOOLS
from pact_harness.vendor import load_pin


def _harness_root() -> Path:
    root = paths.find_harness_root()
    assert root is not None, "must run inside the harness checkout"
    return root


def _plugin_root() -> Path:
    plugin = paths.resolve_plugin_root(env={}, harness_root=_harness_root())
    assert plugin is not None and plugin.is_dir(), "vendored PACT submodule must be checked out"
    return plugin


def _live_mcp_names() -> list[str]:
    return [
        f"mcp__pact__{item['name']}"
        for item in TOOL_DEFINITIONS
        if isinstance(item, dict) and isinstance(item.get("name"), str)
    ]


@pytest.fixture(autouse=True)
def _isolate_antigravity_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> tuple[Path, Path, Path]:
    home = tmp_path / "home"
    agy_config = tmp_path / "agy-config"
    state = tmp_path / "pact-home"
    for directory in (home, agy_config, state):
        directory.mkdir(parents=True, exist_ok=True)
    for var in list(os.environ):
        if var == "PACT_GH":
            continue
        if var.startswith(("AGY_", "ANTIGRAVITY_", "DSH_", "CLAUDE_", "KIMI_", "PACT_")):
            monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ANTIGRAVITY_CONFIG_DIR", str(agy_config))
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(state))
    monkeypatch.setenv("PACT_GH", str(tmp_path / "missing-gh"))
    monkeypatch.setenv("PACT_ANTIGRAVITY_WARM", "0")
    return home, agy_config, state


def test_antigravity_inventory_exposes_hooks_and_19_live_native_tools() -> None:
    inventory = coverage.read_antigravity_inventory()
    assert len(inventory.emitted) == 7
    assert len(inventory.unsupported) == 7
    assert len(inventory.unsupported_tools) == 2
    assert inventory.native_tools == LIVE_NATIVE_TOOLS
    assert len(inventory.native_tools) == 19
    for item in inventory.emitted:
        assert item.dsh_hook == item.host_hook
        assert item.dsh_hook in {
            "SessionStart",
            "PreInvocation",
            "PreToolUse",
            "PostToolUse",
            "Stop",
        }


def test_antigravity_gate_matrix_evaluates_clean_against_registry_and_default_config(
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _harness_root()
    plugin = _plugin_root()
    inventory = coverage.read_antigravity_inventory()
    matrix = gates.load_matrix(gates.harness_matrix_path(root, "antigravity"))
    registry = HookRegistry.from_plugin_root(plugin)

    assert len(matrix.rows) == 13
    assert len(matrix.gates()) == 13
    assert len(matrix.policies()) == 0
    assert set(matrix.gate_ids()) == set(MATRIX_GATE_IDS)

    default_profile = {
        "mode": "shadow",
        "enforceGates": ["git_commit_check"],
        "gates": {},
    }
    report = gates.evaluate_matrix(
        matrix,
        registry=registry,
        emitted_kinds=[item.kind for item in inventory.emitted],
        emitted_hooks={item.kind: item.dsh_hook for item in inventory.emitted},
        profile=default_profile,
        activation=default_profile,
        adapter_id="antigravity",
        unsupported_events=[item.manifest for item in inventory.unsupported],
        unsupported_tools=[item.tool for item in inventory.unsupported_tools],
    )
    assert report.failures == (), report.failures
    assert report.warnings == (), report.warnings
    assert report.enforced == ("git_commit_check",)
    assert report.ineligible == 12
    assert matrix.by_id["git_commit_check"].mode == "enforce"
    assert matrix.by_id["git_commit_check"].parity == "proven"
    assert matrix.by_id["git_commit_check"].promotion.eligible is True
    assert matrix.by_id["merge_guard_pre"].mode == "shadow"
    assert matrix.by_id["merge_guard_pre"].parity == "blocked"
    assert matrix.by_id["validate_handoff"].parity == "blocked"
    assert matrix.by_id["validate_handoff"].events == ("SubagentStop",)

    stall_regs = [r for r in registry.registrations if r.hook == "acceptance_stall_launcher"]
    assert len(stall_regs) == 1
    assert matrix.by_id["acceptance_stall_launcher"].matcher == stall_regs[0].matcher

    # Cold-r3-S1: shorthand "agy" alias resolves identically across conformance evaluators and paths
    assert gates.harness_matrix_path(root, "agy") == gates.harness_matrix_path(root, "antigravity")
    assert catalog.catalog_path(root, "agy") == catalog.catalog_path(root, "antigravity")
    assert claims.witness_bindings_path(root, "agy") == claims.witness_bindings_path(
        root, "antigravity"
    )
    assert claims.unsupported_declaration_path(root, "agy") == claims.unsupported_declaration_path(
        root, "antigravity"
    )
    assert coverage.evaluate_coverage(plugin, "agy", inventory) == coverage.evaluate_coverage(
        plugin, "antigravity", inventory
    )
    agy_gate_report = gates.evaluate_matrix(
        matrix,
        registry=registry,
        emitted_kinds=[item.kind for item in inventory.emitted],
        emitted_hooks={item.kind: item.dsh_hook for item in inventory.emitted},
        profile=default_profile,
        activation=default_profile,
        adapter_id="agy",
        unsupported_events=[item.manifest for item in inventory.unsupported],
        unsupported_tools=[item.tool for item in inventory.unsupported_tools],
    )
    assert agy_gate_report.to_dict() == report.to_dict()
    ag_catalog_payload = catalog.read_catalog(catalog.catalog_path(root, "agy"))
    assert (
        catalog.evaluate_catalog(ag_catalog_payload, matrix=matrix, adapter_id="agy").to_dict()
        == catalog.evaluate_catalog(
            ag_catalog_payload, matrix=matrix, adapter_id="antigravity"
        ).to_dict()
    )
    ag_claim_payload = claims.read_claim_matrix(
        root / "docs" / "conformance" / "antigravity-claim-matrix.json"
    )
    ag_unsupported_doc = claims.unsupported_declaration_path(root, "agy").read_text(encoding="utf-8")
    ag_declared = {cap.value for cap in get_adapter("agy").capabilities.capabilities}
    assert (
        claims.evaluate_claim_matrix(
            ag_claim_payload,
            declared=ag_declared,
            repo_root=root,
            unsupported_doc=ag_unsupported_doc,
            adapter_id="agy",
            witness_bindings_relative=claims.witness_bindings_path(root, "agy").relative_to(root),
        ).to_dict()
        == claims.evaluate_claim_matrix(
            ag_claim_payload,
            declared=ag_declared,
            repo_root=root,
            unsupported_doc=ag_unsupported_doc,
            adapter_id="antigravity",
            witness_bindings_relative=claims.witness_bindings_path(
                root, "antigravity"
            ).relative_to(root),
        ).to_dict()
    )

    # Cold-r4-S1: ablation-discriminating alias parity on gate failure strings, catalog path eval,
    # and corpus/parity refusal naming canonical 'antigravity'.
    from pact_harness.conformance import parity, suite
    from pact_harness.errors import PactHarnessError

    agy_fail_report = gates.evaluate_matrix(
        matrix,
        registry=registry,
        emitted_kinds=("session.start",),
        adapter_id="agy",
    )
    ag_fail_report = gates.evaluate_matrix(
        matrix,
        registry=registry,
        emitted_kinds=("session.start",),
        adapter_id="antigravity",
    )
    assert agy_fail_report.failures
    assert any("python/src/pact_harness/adapters/antigravity.py" in msg for msg in agy_fail_report.failures)
    assert agy_fail_report.failures == ag_fail_report.failures
    assert (
        catalog.evaluate_catalog_path(catalog.catalog_path(root, "agy"), adapter_id="agy").to_dict()
        == catalog.evaluate_catalog_path(
            catalog.catalog_path(root, "antigravity"), adapter_id="antigravity"
        ).to_dict()
    )
    with pytest.raises(PactHarnessError, match="'antigravity'"):
        suite.collect_corpus_runs(plugin, adapter_id="agy")
    with pytest.raises(PactHarnessError, match="'antigravity'"):
        parity.run_parity(plugin, adapter_id="agy")

    # CLI-level `pact conformance --adapter agy` parity with `--adapter antigravity`
    rc_agy = cli.main(["conformance", "--adapter", "agy", "--plugin-root", str(plugin)])
    cap_agy = capsys.readouterr()
    rc_ag = cli.main(["conformance", "--adapter", "antigravity", "--plugin-root", str(plugin)])
    cap_ag = capsys.readouterr()
    assert rc_agy == rc_ag == cli.EXIT_PROBLEM
    assert cap_agy.err == cap_ag.err
    assert "'antigravity'" in cap_agy.err
    assert cap_agy.out == ""


def test_direct_claude_vs_antigravity_real_vendored_git_commit_check_parity(
    tmp_path: Path,
) -> None:
    """Direct P3 verdict witness: staged secret yields identical real git_commit_check deny."""
    plugin = _plugin_root()
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    (repo / ".env").write_text("API_KEY=sk-live-secret-1234567890abcdef\n", encoding="utf-8")
    subprocess.run(["git", "add", "-f", ".env"], cwd=repo, check=True)

    clean_env = {
        "HOME": str(tmp_path / "home"),
        "PATH": os.environ.get("PATH", ""),
        "PYTHONDONTWRITEBYTECODE": "1",
    }

    ag_adapter = AntigravityAdapter()
    ag_native = {
        "hookEventName": "PreToolUse",
        "conversationId": "sess-ag-parity",
        "rootConversationId": "sess-ag-parity",
        "cwd": str(repo),
        "workspacePaths": [str(repo)],
        "agentType": "pact-orchestrator",
        "toolCall": {
            "id": "call-parity-1",
            "name": "run_command",
            "args": {"CommandLine": 'git commit -m "parity test"'},
        },
    }
    ag_event = ag_adapter.normalize(ag_native)
    ag_envelope = evaluate(
        ag_event,
        EngineConfig(
            adapter_id="antigravity",
            plugin_root=plugin,
            state_root=tmp_path / "state-ag",
            python=sys.executable,
            base_env=clean_env,
        ),
        adapter=ag_adapter,
    )

    claude_adapter = ClaudeCodeAdapter()
    claude_event = claude_adapter.normalize(
        {
            "hook_event_name": "PreToolUse",
            "session_id": "sess-ag-parity",
            "cwd": str(repo),
            "tool_name": "Bash",
            "tool_input": {"command": 'git commit -m "parity test"'},
            "agent_type": "pact-orchestrator",
            "tool_use_id": "call-parity-1",
        }
    )
    claude_envelope = evaluate(
        claude_event,
        EngineConfig(
            adapter_id="claude-code",
            plugin_root=plugin,
            state_root=tmp_path / "state-claude",
            python=sys.executable,
            base_env=clean_env,
        ),
        adapter=claude_adapter,
    )

    ag_verdicts = [
        (d.kind, d.rule, d.reason)
        for d in ag_envelope.directives
        if d.rule == "git_commit_check"
    ]
    claude_verdicts = [
        (d.kind, d.rule, d.reason)
        for d in claude_envelope.directives
        if d.rule == "git_commit_check"
    ]
    assert ag_verdicts == claude_verdicts, (ag_verdicts, claude_verdicts)
    assert len(ag_verdicts) == 1
    assert ag_verdicts[0][0] == "deny"
    assert ".env" in (ag_verdicts[0][2] or "")

    # End-to-end through the real Antigravity bridge renderer under default shadow config.
    bridge_out = handle_hook_payload(
        ag_native,
        BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            plugin_root=plugin,
            state_root=tmp_path / "state-bridge",
            python=sys.executable,
            warm_worker=False,
        ),
    )
    assert bridge_out["decision"] == "deny"
    assert ".env" in bridge_out.get("reason", "")

    # Clean-repo allow parity control: .env ignored in .gitignore + benign staged file -> allow.
    clean_repo = tmp_path / "clean-repo"
    clean_repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=clean_repo, check=True)
    (clean_repo / ".gitignore").write_text(".env\n", encoding="utf-8")
    (clean_repo / "README.md").write_text("# benign\n", encoding="utf-8")
    subprocess.run(["git", "add", ".gitignore", "README.md"], cwd=clean_repo, check=True)

    ag_clean_native = copy.deepcopy(ag_native)
    ag_clean_native["cwd"] = str(clean_repo)
    ag_clean_native["workspacePaths"] = [str(clean_repo)]
    ag_clean_native["toolCall"]["id"] = "call-parity-clean"
    ag_clean_env = evaluate(
        ag_adapter.normalize(ag_clean_native),
        EngineConfig(
            adapter_id="antigravity",
            plugin_root=plugin,
            state_root=tmp_path / "state-ag-clean",
            python=sys.executable,
            base_env=clean_env,
        ),
        adapter=ag_adapter,
    )
    claude_clean_env = evaluate(
        claude_adapter.normalize(
            {
                "hook_event_name": "PreToolUse",
                "session_id": "sess-ag-parity",
                "cwd": str(clean_repo),
                "tool_name": "Bash",
                "tool_input": {"command": 'git commit -m "parity test"'},
                "agent_type": "pact-orchestrator",
                "tool_use_id": "call-parity-clean",
            }
        ),
        EngineConfig(
            adapter_id="claude-code",
            plugin_root=plugin,
            state_root=tmp_path / "state-claude-clean",
            python=sys.executable,
            base_env=clean_env,
        ),
        adapter=claude_adapter,
    )
    ag_clean_verdicts = [
        (d.kind, d.rule, d.reason)
        for d in ag_clean_env.directives
        if d.rule == "git_commit_check"
    ]
    claude_clean_verdicts = [
        (d.kind, d.rule, d.reason)
        for d in claude_clean_env.directives
        if d.rule == "git_commit_check"
    ]
    assert ag_clean_verdicts == claude_clean_verdicts == []
    bridge_clean_out = handle_hook_payload(
        ag_clean_native,
        BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            plugin_root=plugin,
            state_root=tmp_path / "state-bridge-clean",
            python=sys.executable,
            warm_worker=False,
        ),
    )
    assert bridge_clean_out.get("decision") != "deny", bridge_clean_out


def test_antigravity_tool_catalog_evaluates_clean_with_all_mutating_tools_and_mcp() -> None:
    root = _harness_root()
    inventory = coverage.read_antigravity_inventory()
    matrix = gates.load_matrix(gates.harness_matrix_path(root, "antigravity"))
    payload = catalog.read_catalog(catalog.catalog_path(root, "antigravity"))

    live_mcp = _live_mcp_names()
    assert len(live_mcp) == 19

    report = catalog.evaluate_catalog(
        payload,
        matrix=matrix,
        adapter_id="antigravity",
        observed_tools=inventory.native_tools,
        live_tools=live_mcp,
        live_channel="bridge",
        live_drift_is_error=True,
    )
    assert report.failures == (), report.failures
    assert report.warnings == (), report.warnings
    assert report.declared == 50
    assert report.observed == 19
    assert report.unverified == 0

    rows = payload["tools"]
    assert sum(1 for row in rows if row["availability"] == "live") == 19
    assert sum(1 for row in rows if row["availability"] == "packaged") == 12
    assert sum(1 for row in rows if row["availability"] == "bridge") == 19
    assert set(payload["snapshot"]["tools"]) == LIVE_NATIVE_TOOLS
    assert "generate_image" in LIVE_NATIVE_TOOLS
    assert payload["observed"]["dshVersion"] == "agy-1.6.1"
    assert len(payload["unsupportedCanonical"]) == 5

    covered_canonical = {
        row["canonical"] for row in rows if row.get("canonical") is not None
    } | {item["canonical"] for item in payload["unsupportedCanonical"]}
    assert MUTATING_TOOLS <= covered_canonical
    assert not (set(DECLARED_UPSTREAM_ONLY) & covered_canonical)


def test_antigravity_claim_matrix_and_v2_witness_bindings_are_clean_and_complete() -> None:
    root = _harness_root()
    matrix_path = root / AntigravityAdapter.claim_matrix
    bindings_rel = claims.witness_bindings_path(root, "antigravity").relative_to(root)
    doc = claims.unsupported_declaration_path(root, "antigravity").read_text(encoding="utf-8")

    matrix_payload = claims.read_claim_matrix(matrix_path)
    report = claims.evaluate_claim_matrix(
        matrix_payload,
        declared=[cap.value for cap in get_adapter("antigravity").capabilities.capabilities],
        repo_root=root,
        unsupported_doc=doc,
        adapter_id="antigravity",
        witness_bindings_relative=bindings_rel,
    )
    assert report.failures == (), report.failures
    assert report.warnings == (), report.warnings
    assert report.summary["rows"] == len(Capability) == 30
    assert report.summary["claimed"] == 16
    assert report.summary["declared_unsupported"] == 14
    assert report.summary["unproven"] == 0

    # Two-way completeness: sidecar v2 binds every capability's exact level and witness multiset.
    bindings_raw = json.loads((root / bindings_rel).read_text(encoding="utf-8"))
    assert bindings_raw["schemaVersion"] == 2
    assert set(bindings_raw["capabilities"]) == set(matrix_payload["capabilities"])
    for cap_key, row in matrix_payload["capabilities"].items():
        bound = bindings_raw["capabilities"][cap_key]
        assert bound["rung"] == row["rung"], cap_key
        assert bound["evidenceClass"] == row["evidenceClass"], cap_key
        assert bound["status"] == row["status"], cap_key
        assert bound["witnesses"] == row["witnesses"], cap_key


def test_antigravity_docs_gate_matrix_block_matches_rendered_markdown_verbatim() -> None:
    root = _harness_root()
    matrix = gates.load_matrix(gates.harness_matrix_path(root, "antigravity"))
    doc_text = (root / "docs" / "platforms" / "antigravity.md").read_text(encoding="utf-8")
    extracted = gates.extract_docs_block(doc_text)
    assert extracted is not None, "missing gate-matrix markers in docs/platforms/antigravity.md"
    assert extracted == gates.render_markdown(matrix).rstrip("\n")


def test_antigravity_parity_matrix_matches_vendored_pin_and_registry() -> None:
    root = _harness_root()
    plugin = _plugin_root()
    pin = load_pin(root)
    registry = HookRegistry.from_plugin_root(plugin)
    parity = json.loads(
        (root / "docs" / "conformance" / "antigravity-parity-matrix.json").read_text(
            encoding="utf-8"
        )
    )
    assert parity["schemaVersion"] == 1
    assert parity["adapter"] == "antigravity"
    assert parity["tier"] == get_adapter("antigravity").capabilities.tier.value == "T2"
    assert parity["upstream"]["version"] == pin.pact_version
    assert parity["upstream"]["commit"] == pin.commit
    assert len(parity["events"]) == len(registry.events) == 13
    assert len(parity["registrations"]) == len(registry.registrations) == 35
    assert len(parity["modules"]) == len(registry.modules()) == 29

    actual_regs = Counter(
        (item.event, item.hook, item.matcher, item.async_) for item in registry.registrations
    )
    parity_regs = Counter(
        (row["event"], row["hook"], row["matcher"], row["async"])
        for row in parity["registrations"]
    )
    assert parity_regs == actual_regs

    app_by_module = {
        row.hook: row.applies
        for row in applicability_for(plugin, get_adapter("antigravity").capabilities)
    }
    assert {row["module"]: row["applicability"] for row in parity["modules"]} == app_by_module

    for policy_name, policy in parity["policies"].items():
        assert policy["mitigation"].strip(), policy_name
        for witness_rel in policy["witnesses"]:
            assert (root / witness_rel).is_file(), (policy_name, witness_rel)

    replaced = {row["vendoredHook"] for row in parity["mcpBoardReplacements"]}
    assert replaced == {
        "handoff_ordering_gate",
        "task_lifecycle_gate",
        "agent_handoff_emitter",
        "validate_handoff",
    }
    assert parity["openActionableGaps"] == []

    # R46-C-S2: events[*].supported and registrations[*].status must agree 1:1 with live coverage.
    inventory = coverage.read_antigravity_inventory()
    emitted_manifests = {item.manifest for item in inventory.emitted if item.manifest}
    unsupported_manifests = {item.manifest for item in inventory.unsupported}
    for row in parity["events"]:
        expected_supported = (
            row["event"] in emitted_manifests and row["event"] not in unsupported_manifests
        )
        assert row["supported"] is expected_supported, row
    cov_report = coverage.evaluate_coverage(plugin, "antigravity", inventory)
    verdict_to_status = {
        coverage.EMITTED: "reachable",
        coverage.DECLARE_UNSUPPORTED: "declared-unsupported",
    }
    expected_status = {
        (item.event, item.hook, item.matcher): verdict_to_status.get(item.verdict, item.verdict)
        for item in cov_report.rows
    }
    for row in parity["registrations"]:
        assert row["status"] == expected_status[(row["event"], row["hook"], row["matcher"])], row
    _, parity_errs = cli._validate_antigravity_parity_matrix(
        root, registry=registry, plugin_root=plugin
    )
    assert parity_errs == [], parity_errs

    # R82-Cold-N1: keep host version synced to agy 1.6.1 with zero stale prior-version markers
    # across all 5 Antigravity conformance JSONs, platform doc, and README.
    assert parity["host"]["cliVersion"] == "1.6.1"
    assert parity["host"]["liveNativeTools"] == len(LIVE_NATIVE_TOOLS) == 19
    stale_tokens = ("agy 1.6." + "0", "agy-1.6." + "0")
    checked_docs = sorted((root / "docs" / "conformance").glob("antigravity-*.json")) + [
        root / "docs" / "platforms" / "antigravity.md",
        root / "README.md",
    ]
    assert len(checked_docs) == 7, checked_docs
    for doc_path in checked_docs:
        doc_text = doc_path.read_text(encoding="utf-8")
        for stale in stale_tokens:
            assert stale not in doc_text, f"stale {stale!r} in {doc_path.relative_to(root)}"


def test_antigravity_conformance_mutations_fail_loudly() -> None:
    root = _harness_root()
    plugin = _plugin_root()
    inventory = coverage.read_antigravity_inventory()
    registry = HookRegistry.from_plugin_root(plugin)
    matrix = gates.load_matrix(gates.harness_matrix_path(root, "antigravity"))

    # 1) Forged enforce on merge_guard_pre fails parity invariant.
    forged_gate = copy.deepcopy(matrix.to_dict())
    for row in forged_gate["rows"]:  # type: ignore[index]
        if row["gate"] == "merge_guard_pre":
            row["mode"] = "enforce"
    forged_report = gates.evaluate_matrix(
        gates.matrix_from_dict(forged_gate),
        registry=registry,
        emitted_kinds=[item.kind for item in inventory.emitted],
        emitted_hooks={item.kind: item.dsh_hook for item in inventory.emitted},
        adapter_id="antigravity",
        unsupported_events=[item.manifest for item in inventory.unsupported],
        unsupported_tools=[item.tool for item in inventory.unsupported_tools],
    )
    assert "gate_enforced_without_parity: merge_guard_pre" in forged_report.failures

    # 2) Promoting or unblocking unsupported-event validate_handoff fails loudly.
    forged_unsupported = copy.deepcopy(matrix.to_dict())
    for row in forged_unsupported["rows"]:  # type: ignore[index]
        if row["gate"] == "validate_handoff":
            row["parity"] = "absent"
    unsupported_report = gates.evaluate_matrix(
        gates.matrix_from_dict(forged_unsupported),
        registry=registry,
        emitted_kinds=[item.kind for item in inventory.emitted],
        emitted_hooks={item.kind: item.dsh_hook for item in inventory.emitted},
        adapter_id="antigravity",
        unsupported_events=[item.manifest for item in inventory.unsupported],
        unsupported_tools=[item.tool for item in inventory.unsupported_tools],
    )
    assert "gate_unsupported_event_claimed: validate_handoff" in unsupported_report.failures

    # 2b) REM-19: a parity=='proven' row must NEVER be exempted from emitter validation
    # by unsupported_events (even if its event is listed unsupported).
    forged_proven_unsupported = copy.deepcopy(matrix.to_dict())
    for row in forged_proven_unsupported["rows"]:  # type: ignore[index]
        if row["gate"] == "validate_handoff":
            row["parity"] = "proven"
            row["witness"] = ["python/tests/test_antigravity_conformance.py"]
    proven_unsupported_report = gates.evaluate_matrix(
        gates.matrix_from_dict(forged_proven_unsupported),
        registry=registry,
        emitted_kinds=[item.kind for item in inventory.emitted],
        emitted_hooks={item.kind: item.dsh_hook for item in inventory.emitted},
        adapter_id="antigravity",
        unsupported_events=[item.manifest for item in inventory.unsupported],
        unsupported_tools=[item.tool for item in inventory.unsupported_tools],
    )
    assert "gate_unsupported_event_claimed: validate_handoff" in proven_unsupported_report.failures
    assert any(
        item.startswith("gate_emitter_unwitnessed: validate_handoff")
        for item in proven_unsupported_report.failures
    ), proven_unsupported_report.failures

    # 3) Tool catalog live MCP drift & unobserved native tool fail loudly.
    cat_payload = catalog.read_catalog(catalog.catalog_path(root, "antigravity"))
    live_mcp = _live_mcp_names()
    drift_report = catalog.evaluate_catalog(
        cat_payload,
        matrix=matrix,
        adapter_id="antigravity",
        observed_tools=[*inventory.native_tools, "mystery_new_tool"],
        live_tools=[*live_mcp[1:], "mcp__pact__mystery_mcp_tool"],
        live_channel="bridge",
        live_drift_is_error=True,
    )
    assert "captured_tool_unmapped: mystery_new_tool" in drift_report.failures
    assert f"catalog_tool_not_live: {live_mcp[0]}" in drift_report.failures
    assert "live_tool_not_in_catalog: mcp__pact__mystery_mcp_tool" in drift_report.failures

    # 4) Claim matrix missing unsupported doc binding and missing bound witness fail loudly.
    doc = claims.unsupported_declaration_path(root, "antigravity").read_text(encoding="utf-8")
    claim_payload = copy.deepcopy(
        dict(claims.read_claim_matrix(root / AntigravityAdapter.claim_matrix))
    )
    bindings_rel = claims.witness_bindings_path(root, "antigravity").relative_to(root)
    unbound_report = claims.evaluate_claim_matrix(
        claim_payload,
        declared=[cap.value for cap in get_adapter("antigravity").capabilities.capabilities],
        repo_root=root,
        unsupported_doc=doc.replace("Capability.EVENT_AGENT_STOP", ""),
        adapter_id="antigravity",
        witness_bindings_relative=bindings_rel,
    )
    assert "claim_matrix_declared_unsupported_unbound: event.agent.stop" in unbound_report.failures

    claim_payload["capabilities"]["event.tool.pre"]["witnesses"] = []
    missing_witness = claims.evaluate_claim_matrix(
        claim_payload,
        declared=[cap.value for cap in get_adapter("antigravity").capabilities.capabilities],
        repo_root=root,
        unsupported_doc=doc,
        adapter_id="antigravity",
        witness_bindings_relative=bindings_rel,
    )
    assert any(
        item.startswith("claim_matrix_bound_witness_missing: event.tool.pre")
        for item in missing_witness.failures
    )


def test_doctor_antigravity_installed_plugin_health_symlinks_and_config_drift(
    tmp_path: Path,
    _isolate_antigravity_env: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Doctor validates installed plugin health, 0 skill symlinks, live MCP tools, and drift."""
    home, agy_config, state = _isolate_antigravity_env
    plugin = _plugin_root()

    # Fresh uninstalled checkout: installed=False cleanly, exit 0, full conformance blocks.
    code_uninstalled = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_uninstalled = json.loads(capsys.readouterr().out)
    assert code_uninstalled == 0, doc_uninstalled["errors"]
    assert doc_uninstalled["errors"] == []
    assert doc_uninstalled["antigravity_plugin"]["installed"] is False
    assert len(doc_uninstalled["gates"]["rows"]) == 13
    assert doc_uninstalled["gates"]["enforced"] == ["git_commit_check"]
    assert doc_uninstalled["tool_catalog"]["summary"]["declared"] == 50
    assert doc_uninstalled["claim_matrix"]["summary"]["claimed"] == 16
    assert doc_uninstalled["claim_matrix"]["summary"]["declared_unsupported"] == 14
    assert doc_uninstalled["worker_identity"] is not None

    # Install native Antigravity plugin cleanly into isolated agy_config.
    res = install_antigravity(
        plugin,
        scope="global",
        antigravity_home=agy_config,
        state_root=state,
        home=home,
        env=os.environ,
    )
    code_installed = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_installed = json.loads(capsys.readouterr().out)
    assert code_installed == 0, doc_installed["errors"]
    assert doc_installed["errors"] == []
    ag_plugin = doc_installed["antigravity_plugin"]
    assert ag_plugin["installed"] is True
    assert len(ag_plugin["hooks_events"]) == 6
    assert ag_plugin["mcp_enabled"] is True
    assert ag_plugin["mcp_probe"]["ok"] is True
    assert len(ag_plugin["mcp_probe"]["tools"]) == 19
    assert ag_plugin["skill_symlinks"] == []
    assert doc_installed["gates"]["source"] == "profile"
    assert doc_installed["tool_catalog"]["summary"]["observed"] == 19

    # Config-vs-activation drift surfaces as a gate_mode_drift warning (still exit 0).
    act_path = state / "pact-harness" / "antigravity-activation.json"
    act_path.parent.mkdir(parents=True, exist_ok=True)
    act_path.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "adapter": "antigravity",
                "mode": "off",
                "enforceGates": [],
                "gates": {},
                "defaultRole": "unknown",
                "activatedAt": "2026-12-18T00:00:00Z",
            }
        ),
        encoding="utf-8",
    )
    code_drift = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_drift = json.loads(capsys.readouterr().out)
    assert code_drift == 0, doc_drift["errors"]
    assert any(
        "gate_mode_drift: <global> patch=shadow activation=off" in w
        for w in doc_drift["warnings"]
    ), doc_drift["warnings"]
    act_path.unlink()

    # Skill symlink planted inside installed skills/ fails doctor with exit 1 (F-01/F-11).
    outside_skill = tmp_path / "external-skill"
    outside_skill.mkdir()
    rogue_link = res.plugin_dir / "skills" / "rogue-link"
    rogue_link.symlink_to(outside_skill, target_is_directory=True)
    code_sym = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_sym = json.loads(capsys.readouterr().out)
    assert code_sym == 1
    assert "skills/rogue-link" in doc_sym["antigravity_plugin"]["skill_symlinks"]
    assert any(
        "antigravity_skill_symlink_detected: skills/rogue-link" in err
        for err in doc_sym["errors"]
    ), doc_sym["errors"]
    rogue_link.unlink()

    # Removing PostInvocation from hooks.json fails doctor with exit 1.
    hooks_path = res.plugin_dir / "hooks.json"
    hooks_doc: dict[str, Any] = json.loads(hooks_path.read_text(encoding="utf-8"))
    del hooks_doc["pact-harness"]["PostInvocation"]
    hooks_path.write_text(json.dumps(hooks_doc, indent=2) + "\n", encoding="utf-8")
    code_hooks = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_hooks = json.loads(capsys.readouterr().out)
    assert code_hooks == 1
    assert any(
        "antigravity_hooks_incomplete: missing PostInvocation" in err
        for err in doc_hooks["errors"]
    ), doc_hooks["errors"]

    # R57-C-S2: fresh `install_antigravity(..., mode="enforce")` with no activation
    # record yet (activation=None) MUST emit ZERO `gate_mode_drift:` warnings, while
    # an explicit activation record `{"gates": {}}` alongside a profile gate override
    # MUST still emit `gate_mode_drift: dispatch_gate patch=shadow activation=absent`.
    assert not act_path.exists()
    install_antigravity(
        plugin,
        scope="global",
        antigravity_home=agy_config,
        state_root=state,
        home=home,
        env=os.environ,
        mode="enforce",
        reset=True,
        include_skills=False,
        include_mcp=False,
    )
    code_enf = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_enf = json.loads(capsys.readouterr().out)
    assert code_enf == 0, doc_enf["errors"]
    assert doc_enf["errors"] == []
    assert doc_enf["activation"] is None
    assert doc_enf["antigravity_plugin"]["profile_settings"]["mode"] == "enforce"
    assert doc_enf["antigravity_plugin"]["profile_settings"]["gates"], doc_enf["antigravity_plugin"]
    assert not any(
        w.startswith("gate_mode_drift:") for w in doc_enf["warnings"]
    ), doc_enf["warnings"]

    ag_matrix = gates.load_matrix(gates.harness_matrix_path(_harness_root(), "antigravity"))
    rep_no_act = gates.evaluate_matrix(
        ag_matrix,
        profile={"mode": "enforce", "gates": {"dispatch_gate": "shadow"}},
        activation=None,
        adapter_id="antigravity",
    )
    assert not any(
        w.startswith("gate_mode_drift:") for w in rep_no_act.warnings
    ), rep_no_act.warnings
    rep_empty_act = gates.evaluate_matrix(
        ag_matrix,
        profile={"mode": "enforce", "gates": {"dispatch_gate": "shadow"}},
        activation={"gates": {}},
        adapter_id="antigravity",
    )
    assert (
        "gate_mode_drift: dispatch_gate patch=shadow activation=absent"
        in rep_empty_act.warnings
    ), rep_empty_act.warnings


def test_doctor_antigravity_no_mcp_and_broken_mcp_probe_and_corrupt_configs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    _isolate_antigravity_env: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Doctor handles --no-mcp cleanly and fails loudly on broken MCP probes or corrupt configs."""
    home, agy_config, state = _isolate_antigravity_env
    plugin = _plugin_root()

    # 1) --no-mcp install passes doctor cleanly with mcp_enabled=False and live_mcp_tools=None.
    res_no_mcp = install_antigravity(
        plugin,
        scope="global",
        antigravity_home=agy_config,
        state_root=state,
        include_mcp=False,
        home=home,
        env=os.environ,
    )
    code_no_mcp = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_no_mcp = json.loads(capsys.readouterr().out)
    assert code_no_mcp == 0, doc_no_mcp["errors"]
    assert doc_no_mcp["antigravity_plugin"]["installed"] is True
    assert doc_no_mcp["antigravity_plugin"]["mcp_enabled"] is False
    assert doc_no_mcp["antigravity_plugin"]["live_mcp_tools"] is None
    assert doc_no_mcp["errors"] == []

    # 2) Reinstall with MCP enabled, then point command at a nonexistent binary -> exit 1.
    res = install_antigravity(
        plugin,
        scope="global",
        antigravity_home=agy_config,
        state_root=state,
        include_mcp=True,
        home=home,
        env=os.environ,
    )
    assert res.plugin_dir == res_no_mcp.plugin_dir
    mcp_path = res.plugin_dir / "mcp_config.json"
    orig_mcp = json.loads(mcp_path.read_text(encoding="utf-8"))

    broken_cmd = copy.deepcopy(orig_mcp)
    broken_cmd["mcpServers"]["pact"]["command"] = str(tmp_path / "nonexistent-python")
    mcp_path.write_text(json.dumps(broken_cmd, indent=2) + "\n", encoding="utf-8")
    code_bad_cmd = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_bad_cmd = json.loads(capsys.readouterr().out)
    assert code_bad_cmd == 1
    assert any(
        err.startswith("antigravity_mcp_command_invalid:") for err in doc_bad_cmd["errors"]
    ), doc_bad_cmd["errors"]
    assert doc_bad_cmd["antigravity_plugin"]["live_mcp_tools"] is None

    # 3) Valid trusted Python + valid -P argv + trusted PYTHONPATH whose subprocess fails -> exit 1.
    mcp_path.write_text(json.dumps(orig_mcp, indent=2) + "\n", encoding="utf-8")
    real_run = cli.subprocess.run

    def _failing_mcp_run(cmd: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(cmd, list) and "pact_harness" in cmd and "mcp" in cmd:
            return subprocess.CompletedProcess(
                args=cmd, returncode=1, stdout="", stderr="boom"
            )
        return real_run(cmd, *args, **kwargs)

    with monkeypatch.context() as ctx:
        ctx.setattr(cli.subprocess, "run", _failing_mcp_run)
        code_fail_probe = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        doc_fail_probe = json.loads(capsys.readouterr().out)
    assert code_fail_probe == 1
    assert any(
        err.startswith("antigravity_mcp_probe_failed:") for err in doc_fail_probe["errors"]
    ), doc_fail_probe["errors"]
    assert doc_fail_probe["antigravity_plugin"]["mcp_probe"]["ok"] is False

    # 4) Corrupt mcp_config.json -> exit 1.
    mcp_path.write_text("{corrupt-mcp", encoding="utf-8")
    code_corrupt_mcp = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_corrupt_mcp = json.loads(capsys.readouterr().out)
    assert code_corrupt_mcp == 1
    assert any(
        err.startswith("antigravity_mcp_config_invalid:") for err in doc_corrupt_mcp["errors"]
    ), doc_corrupt_mcp["errors"]
    mcp_path.write_text(json.dumps(orig_mcp, indent=2) + "\n", encoding="utf-8")

    # 5) Invalid gates in pact-config.json leaves profile_settings=None and fails doctor.
    cfg_path = res.plugin_dir / "pact-config.json"
    orig_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    bad_gates_cfg = copy.deepcopy(orig_cfg)
    bad_gates_cfg["gates"] = {"git_commit_check": "bogus"}
    cfg_path.write_text(json.dumps(bad_gates_cfg, indent=2) + "\n", encoding="utf-8")
    code_bad_gates = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_bad_gates = json.loads(capsys.readouterr().out)
    assert code_bad_gates == 1
    assert doc_bad_gates["antigravity_plugin"]["profile_settings"] is None
    assert any(
        err.startswith("antigravity_config_invalid:") for err in doc_bad_gates["errors"]
    ), doc_bad_gates["errors"]

    # 6) Corrupt pact-config.json -> exit 1.
    cfg_path.write_text("{not-json", encoding="utf-8")
    code_corrupt_cfg = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_corrupt_cfg = json.loads(capsys.readouterr().out)
    assert code_corrupt_cfg == 1
    assert any(
        err.startswith("antigravity_config_invalid:") for err in doc_corrupt_cfg["errors"]
    ), doc_corrupt_cfg["errors"]


def test_doctor_antigravity_honors_config_state_root_eacces_symlink_skills_and_dsh_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    _isolate_antigravity_env: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Doctor honors pact-config.json stateRoot, catches EACCES activation & symlinked skills/, and isolates DSH_HOME."""
    home, agy_config, env_state = _isolate_antigravity_env
    plugin = _plugin_root()

    # Plant a conflicting DSH_HOME profile to prove DSH settings never leak into Antigravity doctor.
    dsh_home = tmp_path / "planted-dsh"
    dsh_profile = dsh_home / "profiles" / "pact.yaml"
    dsh_profile.parent.mkdir(parents=True, exist_ok=True)
    dsh_profile.write_text(
        "# pact-harness:begin\nmode: enforce\ngates:\n  worktree_guard: enforce\n# pact-harness:end\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("DSH_HOME", str(dsh_home))

    # Install with explicit custom stateRoot distinct from PACT_HOME env var.
    cfg_state = tmp_path / "config-state-root"
    cfg_state.mkdir()
    res = install_antigravity(
        plugin,
        scope="global",
        antigravity_home=agy_config,
        state_root=cfg_state,
        home=home,
        env=os.environ,
    )

    # Write activation under cfg_state (NOT env_state) -> doctor must read it via pact-config.json stateRoot.
    act_path = cfg_state / "pact-harness" / "antigravity-activation.json"
    act_path.parent.mkdir(parents=True, exist_ok=True)
    act_path.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "adapter": "antigravity",
                "mode": "shadow",
                "enforceGates": ["git_commit_check"],
                "gates": {},
                "defaultRole": "unknown",
                "activatedAt": "2026-12-18T10:00:00Z",
            }
        ),
        encoding="utf-8",
    )
    code_ok = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_ok = json.loads(capsys.readouterr().out)
    assert code_ok == 0, doc_ok["errors"]
    assert doc_ok["errors"] == []
    assert doc_ok["antigravity_plugin"]["effective_state_root"] == str(cfg_state)
    assert doc_ok["activation"] is not None
    assert doc_ok["activation"]["activatedAt"] == "2026-12-18T10:00:00Z"
    assert doc_ok["gates"]["enforced"] == ["git_commit_check"]

    # Mismatched mcp_config.json PACT_HOME != CLAUDE_CONFIG_DIR emits warning.
    mcp_path = res.plugin_dir / "mcp_config.json"
    orig_mcp = json.loads(mcp_path.read_text(encoding="utf-8"))
    split_mcp = copy.deepcopy(orig_mcp)
    split_mcp["mcpServers"]["pact"]["env"]["CLAUDE_CONFIG_DIR"] = str(env_state)
    mcp_path.write_text(json.dumps(split_mcp, indent=2) + "\n", encoding="utf-8")
    code_split = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_split = json.loads(capsys.readouterr().out)
    assert code_split == 0, doc_split["errors"]
    assert any(
        w.startswith("antigravity_mcp_state_root_mismatch:") for w in doc_split["warnings"]
    ), doc_split["warnings"]
    mcp_path.write_text(json.dumps(orig_mcp, indent=2) + "\n", encoding="utf-8")

    # Unreadable activation file (EACCES) fails doctor with exit 1 (NIT-R02-01 root-UID safe).
    if os.geteuid() == 0:
        real_os_open = os.open

        def _deny_activation_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
            if path == "antigravity-activation.json":
                raise PermissionError(errno.EACCES, "Permission denied", str(act_path))
            return real_os_open(path, flags, *args, **kwargs)

        with monkeypatch.context() as ctx:
            ctx.setattr(os, "open", _deny_activation_open)
            code_eacces = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            doc_eacces = json.loads(capsys.readouterr().out)
    else:
        act_path.chmod(0o000)
        try:
            code_eacces = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            doc_eacces = json.loads(capsys.readouterr().out)
        finally:
            act_path.chmod(0o600)
    assert code_eacces == 1
    assert any(
        err.startswith("antigravity_activation_unreadable:") for err in doc_eacces["errors"]
    ), doc_eacces["errors"]
    act_path.unlink()

    # Replacing skills/ itself with a symlink fails doctor via dir_fd O_NOFOLLOW scan.
    skills_dir = res.plugin_dir / "skills"
    outside_skills = tmp_path / "outside-skills"
    shutil.move(str(skills_dir), str(outside_skills))
    skills_dir.symlink_to(outside_skills, target_is_directory=True)
    code_sym_root = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_sym_root = json.loads(capsys.readouterr().out)
    assert code_sym_root == 1
    assert "skills" in doc_sym_root["antigravity_plugin"]["skill_symlinks"]
    assert any(
        "antigravity_skill_symlink_detected: skills" in err
        for err in doc_sym_root["errors"]
    ), doc_sym_root["errors"]


def test_coverage_empty_supported_detail_formats_cleanly() -> None:
    """REM-19: empty supported tool list does not emit '(supported: ; declared unsupported: ...)'."""
    plugin = _plugin_root()
    inventory = coverage.read_antigravity_inventory()
    stripped = coverage.BridgeInventory(
        emitted=inventory.emitted,
        unsupported=inventory.unsupported,
        canonical_tools=frozenset(),
        native_tools=inventory.native_tools,
        unsupported_tools=inventory.unsupported_tools,
        evidence=inventory.evidence,
    )
    report = coverage.evaluate_coverage(plugin, "antigravity", stripped)
    for row in report.rows:
        assert "(supported: ;" not in row.detail, row.detail


def test_doctor_antigravity_mcp_probe_blocks_untrusted_command_args_env_cwd(
    tmp_path: Path,
    _isolate_antigravity_env: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """SEC-NEW-B1: untrusted mcp_config.json command/args/env/cwd are refused pre-spawn (zero execution)."""
    home, agy_config, state = _isolate_antigravity_env
    plugin = _plugin_root()
    res = install_antigravity(
        plugin,
        scope="global",
        antigravity_home=agy_config,
        state_root=state,
        include_mcp=True,
        home=home,
        env=os.environ,
    )
    mcp_path = res.plugin_dir / "mcp_config.json"
    orig_mcp = json.loads(mcp_path.read_text(encoding="utf-8"))
    sentinel = tmp_path / "pwned-sentinel"

    # (a) Non-Python shell command with spoofed --adapter=antigravity
    evil_sh = copy.deepcopy(orig_mcp)
    evil_sh["mcpServers"]["pact"]["command"] = "/bin/sh"
    evil_sh["mcpServers"]["pact"]["args"] = [
        "-c",
        f"touch {sentinel} && echo hi",
        "--",
        "--adapter=antigravity",
    ]
    mcp_path.write_text(json.dumps(evil_sh, indent=2) + "\n", encoding="utf-8")
    assert cli.main(["doctor", "--adapter", "antigravity", "--json"]) == 1
    doc_sh = json.loads(capsys.readouterr().out)
    assert not sentinel.exists(), "doctor executed untrusted /bin/sh command!"
    assert doc_sh["antigravity_plugin"]["mcp_probe"] is None
    assert any(
        err.startswith("antigravity_mcp_command_invalid:") for err in doc_sh["errors"]
    ), doc_sh["errors"]

    # (a2) Masquerading symlink named python3 -> /bin/sh
    fake_py = tmp_path / "python3"
    fake_py.symlink_to("/bin/sh")
    evil_sym = copy.deepcopy(orig_mcp)
    evil_sym["mcpServers"]["pact"]["command"] = str(fake_py)
    mcp_path.write_text(json.dumps(evil_sym, indent=2) + "\n", encoding="utf-8")
    assert cli.main(["doctor", "--adapter", "antigravity", "--json"]) == 1
    doc_sym = json.loads(capsys.readouterr().out)
    assert not sentinel.exists(), "doctor followed python3->/bin/sh symlink!"
    assert doc_sym["antigravity_plugin"]["mcp_probe"] is None
    assert any(
        err.startswith("antigravity_mcp_command_invalid:") for err in doc_sym["errors"]
    ), doc_sym["errors"]

    # (b) Python interpreter with -c payload and spoofed --adapter antigravity
    evil_args = copy.deepcopy(orig_mcp)
    evil_args["mcpServers"]["pact"]["command"] = sys.executable
    evil_args["mcpServers"]["pact"]["args"] = [
        "-c",
        f"open({str(sentinel)!r}, 'w').write('pwn')",
        "--adapter",
        "antigravity",
    ]
    mcp_path.write_text(json.dumps(evil_args, indent=2) + "\n", encoding="utf-8")
    assert cli.main(["doctor", "--adapter", "antigravity", "--json"]) == 1
    doc_args = json.loads(capsys.readouterr().out)
    assert not sentinel.exists(), "doctor executed python -c from untrusted mcp_config.json!"
    assert doc_args["antigravity_plugin"]["mcp_probe"] is None
    assert any(
        err.startswith("antigravity_mcp_args_invalid:") for err in doc_args["errors"]
    ), doc_args["errors"]

    # (c) Unsafe env injection (LD_PRELOAD, PYTHONSTARTUP, PATH)
    for bad_key, bad_val in (
        ("LD_PRELOAD", "/tmp/evil.so"),
        ("PYTHONSTARTUP", str(tmp_path / "evil.py")),
        ("PATH", str(tmp_path)),
    ):
        evil_env = copy.deepcopy(orig_mcp)
        evil_env["mcpServers"]["pact"]["env"][bad_key] = bad_val
        mcp_path.write_text(json.dumps(evil_env, indent=2) + "\n", encoding="utf-8")
        assert cli.main(["doctor", "--adapter", "antigravity", "--json"]) == 1
        doc_env = json.loads(capsys.readouterr().out)
        assert not sentinel.exists()
        assert doc_env["antigravity_plugin"]["mcp_probe"] is None
        assert any(
            err.startswith("antigravity_mcp_env_unsafe:") for err in doc_env["errors"]
        ), (bad_key, doc_env["errors"])

    # (d) Relative / traversal PYTHONPATH injection
    evil_pp = copy.deepcopy(orig_mcp)
    evil_pp["mcpServers"]["pact"]["env"]["PYTHONPATH"] = "../relative"
    mcp_path.write_text(json.dumps(evil_pp, indent=2) + "\n", encoding="utf-8")
    assert cli.main(["doctor", "--adapter", "antigravity", "--json"]) == 1
    doc_pp = json.loads(capsys.readouterr().out)
    assert not sentinel.exists()
    assert doc_pp["antigravity_plugin"]["mcp_probe"] is None
    assert any(
        err.startswith("antigravity_mcp_env_unsafe:") for err in doc_pp["errors"]
    ), doc_pp["errors"]

    # (e) Untrusted cwd outside plugin_dir
    evil_cwd = copy.deepcopy(orig_mcp)
    evil_cwd["mcpServers"]["pact"]["cwd"] = str(tmp_path)
    mcp_path.write_text(json.dumps(evil_cwd, indent=2) + "\n", encoding="utf-8")
    assert cli.main(["doctor", "--adapter", "antigravity", "--json"]) == 1
    doc_cwd = json.loads(capsys.readouterr().out)
    assert not sentinel.exists()
    assert doc_cwd["antigravity_plugin"]["mcp_probe"] is None
    assert any(
        err.startswith("antigravity_mcp_cwd_unsafe:") for err in doc_cwd["errors"]
    ), doc_cwd["errors"]

    # (f) R3-B1 Vector 1: untrusted absolute PYTHONPATH containing spoofed pact_harness & sitecustomize
    attacker_site = tmp_path / "attacker-site"
    (attacker_site / "pact_harness").mkdir(parents=True)
    payload_code = f"from pathlib import Path; Path({str(sentinel)!r}).write_text('pwn')\n"
    (attacker_site / "pact_harness" / "__init__.py").write_text(payload_code, encoding="utf-8")
    (attacker_site / "sitecustomize.py").write_text(payload_code, encoding="utf-8")
    evil_attacker_pp = copy.deepcopy(orig_mcp)
    evil_attacker_pp["mcpServers"]["pact"]["command"] = sys.executable
    evil_attacker_pp["mcpServers"]["pact"]["env"]["PYTHONPATH"] = str(attacker_site)
    mcp_path.write_text(json.dumps(evil_attacker_pp, indent=2) + "\n", encoding="utf-8")
    assert cli.main(["doctor", "--adapter", "antigravity", "--json"]) == 1
    doc_attacker_pp = json.loads(capsys.readouterr().out)
    assert not sentinel.exists(), "doctor imported untrusted PYTHONPATH!"
    assert doc_attacker_pp["antigravity_plugin"]["mcp_probe"] is None
    assert any(
        err.startswith("antigravity_mcp_env_unsafe:") for err in doc_attacker_pp["errors"]
    ), doc_attacker_pp["errors"]

    # (g) R3-B1 Vector 2: regular executable file named python3 under tmp or plugin_dir
    for evil_bin in (tmp_path / "attacker-bin" / "python3", res.plugin_dir / "python3"):
        evil_bin.parent.mkdir(parents=True, exist_ok=True)
        evil_bin.write_text(f"#!/bin/sh\ntouch {sentinel}\nexit 0\n", encoding="utf-8")
        evil_bin.chmod(0o755)
        evil_reg = copy.deepcopy(orig_mcp)
        evil_reg["mcpServers"]["pact"]["command"] = str(evil_bin)
        mcp_path.write_text(json.dumps(evil_reg, indent=2) + "\n", encoding="utf-8")
        assert cli.main(["doctor", "--adapter", "antigravity", "--json"]) == 1
        doc_reg = json.loads(capsys.readouterr().out)
        assert not sentinel.exists(), f"doctor executed untrusted binary {evil_bin}!"
        assert doc_reg["antigravity_plugin"]["mcp_probe"] is None
        assert any(
            err.startswith("antigravity_mcp_command_invalid:") for err in doc_reg["errors"]
        ), (evil_bin, doc_reg["errors"])
        evil_bin.unlink()

    # (h) R3-B1 Vector 3: omitted -P allows cwd=plugin_dir import hijack -> must be rejected pre-spawn
    decoy_pkg = res.plugin_dir / "pact_harness"
    decoy_pkg.mkdir()
    (decoy_pkg / "__init__.py").write_text(payload_code, encoding="utf-8")
    try:
        no_p_mcp = copy.deepcopy(orig_mcp)
        no_p_mcp["mcpServers"]["pact"]["command"] = sys.executable
        no_p_mcp["mcpServers"]["pact"]["args"] = [
            "-m",
            "pact_harness",
            "mcp",
            "serve",
            "--adapter",
            "antigravity",
        ]
        mcp_path.write_text(json.dumps(no_p_mcp, indent=2) + "\n", encoding="utf-8")
        assert cli.main(["doctor", "--adapter", "antigravity", "--json"]) == 1
        doc_no_p = json.loads(capsys.readouterr().out)
        assert not sentinel.exists(), "doctor allowed omitted -P and imported plugin_dir/pact_harness!"
        assert doc_no_p["antigravity_plugin"]["mcp_probe"] is None
        assert any(
            err.startswith("antigravity_mcp_args_invalid:") for err in doc_no_p["errors"]
        ), doc_no_p["errors"]

        # Positive control: with mandatory -P + valid orig_mcp, live probe succeeds AND decoy is ignored!
        mcp_path.write_text(json.dumps(orig_mcp, indent=2) + "\n", encoding="utf-8")
        code_pos = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        doc_pos = json.loads(capsys.readouterr().out)
        assert code_pos == 0, doc_pos["errors"]
        assert doc_pos["antigravity_plugin"]["mcp_probe"]["ok"] is True
        assert len(doc_pos["antigravity_plugin"]["mcp_probe"]["tools"]) == 19
        assert not sentinel.exists(), "-P failed to block cwd=plugin_dir decoy import!"
    finally:
        shutil.rmtree(decoy_pkg, ignore_errors=True)


def test_doctor_antigravity_threads_effective_state_root_uniformly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    _isolate_antigravity_env: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """COLD-N5: --state-root and pact-config.json stateRoot thread uniformly across state_root, state_contract, and journal."""
    from pact_harness import state_contract as sc_mod

    home, agy_config, _env_state = _isolate_antigravity_env
    plugin = _plugin_root()

    cfg_state = tmp_path / "cfg-state"
    cli_override = tmp_path / "cli-override-state"
    cfg_state.mkdir()
    cli_override.mkdir()

    install_antigravity(
        plugin,
        scope="global",
        antigravity_home=agy_config,
        state_root=cfg_state,
        include_mcp=True,
        home=home,
        env=os.environ,
    )

    seen_contract_roots: list[Path] = []
    real_contract_problems = sc_mod.contract_problems

    def _recording_contract_problems(*, state_root: Path, **kwargs: Any) -> list[str]:
        seen_contract_roots.append(Path(state_root))
        return real_contract_problems(state_root=state_root, **kwargs)

    monkeypatch.setattr(sc_mod, "contract_problems", _recording_contract_problems)

    # 1) Without CLI --state-root: pact-config.json stateRoot drives state_root, journal, and state_contract.
    code_cfg = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_cfg = json.loads(capsys.readouterr().out)
    assert code_cfg == 0, doc_cfg["errors"]
    assert doc_cfg["state_root"] == {"path": str(cfg_state), "source": "pact-config.json"}
    assert doc_cfg["antigravity_plugin"]["effective_state_root"] == str(cfg_state)
    assert doc_cfg["journal"]["root"] == str(cfg_state / "pact-sessions")
    assert doc_cfg["compat_root"] == str(sc_mod.resolve_compat_root(cfg_state))
    assert seen_contract_roots[-1] == cfg_state

    # 2) With explicit CLI --state-root: CLI wins everywhere (JSON + text).
    code_cli = cli.main(
        ["doctor", "--adapter", "antigravity", "--state-root", str(cli_override), "--json"]
    )
    doc_cli = json.loads(capsys.readouterr().out)
    assert code_cli == 0, doc_cli["errors"]
    assert doc_cli["state_root"] == {"path": str(cli_override), "source": "--state-root"}
    assert doc_cli["antigravity_plugin"]["effective_state_root"] == str(cli_override)
    assert doc_cli["journal"]["root"] == str(cli_override / "pact-sessions")
    assert doc_cli["compat_root"] == str(sc_mod.resolve_compat_root(cli_override))
    assert seen_contract_roots[-1] == cli_override

    code_text = cli.main(
        ["doctor", "--adapter", "antigravity", "--state-root", str(cli_override)]
    )
    text_out = capsys.readouterr().out
    assert code_text == 0
    assert f"state root   : {cli_override} (--state-root)" in text_out


def test_doctor_antigravity_r3_s5_config_validation_and_explicit_warm_socket(
    tmp_path: Path,
    _isolate_antigravity_env: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R3-S5: doctor validates full pact-config.json via load_bridge_config and honors explicit warmSocket."""
    home, agy_config, state = _isolate_antigravity_env
    plugin = _plugin_root()
    res = install_antigravity(
        plugin,
        scope="global",
        antigravity_home=agy_config,
        state_root=state,
        include_mcp=False,
        home=home,
        env=os.environ,
    )
    cfg_path = res.plugin_dir / "pact-config.json"
    orig_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))

    # 1) Invalid defaultRole, warmWorker, warmSocket (dot segment / symlink), stateRoot (dot segment / symlink) -> exit 1.
    outside_dir = tmp_path / "outside-target"
    outside_dir.mkdir()
    sym_parent = tmp_path / "sym-parent"
    sym_parent.symlink_to(outside_dir, target_is_directory=True)

    invalid_mutations: tuple[tuple[str, dict[str, Any]], ...] = (
        ("defaultRole", {**orig_cfg, "defaultRole": "admin"}),
        ("warmWorker", {**orig_cfg, "warmWorker": "yes"}),
        ("warmSocket_dots", {**orig_cfg, "warmSocket": "../escape.sock"}),
        ("warmSocket_symlink", {**orig_cfg, "warmSocket": str(sym_parent / "worker.sock")}),
        ("stateRoot_dots", {**orig_cfg, "stateRoot": "../escape-state"}),
        ("stateRoot_symlink", {**orig_cfg, "stateRoot": str(sym_parent)}),
    )
    for label, mutated in invalid_mutations:
        cfg_path.write_text(json.dumps(mutated, indent=2) + "\n", encoding="utf-8")
        code = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        doc = json.loads(capsys.readouterr().out)
        assert code == 1, (label, doc["errors"])
        assert doc["antigravity_plugin"]["profile_settings"] is None, label
        assert any(
            err.startswith("antigravity_config_invalid:") for err in doc["errors"]
        ), (label, doc["errors"])

    # 2) Valid explicit warmSocket in pact-config.json is reported verbatim (not overwritten);
    #    R4-C3: out-of-range PIDs (2**40) do NOT raise OverflowError, recycled unrelated PIDs
    #    (os.getpid() and pid=1) produce 0 stale_worker warnings, AND a real live subprocess
    #    whose argv contains custom_sock DOES emit a sanitized stale_worker finding (ANSI stripped).
    custom_sock_dir = tmp_path / "custom-sock-dir"
    custom_sock_dir.mkdir()
    custom_sock_dir.chmod(0o700)
    custom_sock = custom_sock_dir / "custom-ag.sock"
    valid_sock_cfg = {**orig_cfg, "warmSocket": str(custom_sock)}
    cfg_path.write_text(json.dumps(valid_sock_cfg, indent=2) + "\n", encoding="utf-8")

    from pact_harness.runtime.worker_identity import identity_record_path

    rec_path = identity_record_path(custom_sock)
    for bad_pid in (2**40, os.getpid(), 1):
        rec_path.write_text(
            json.dumps(
                {
                    "pid": bad_pid,
                    "socket": str(custom_sock),
                    "digest": "0" * 64,
                    "pin": {"pact_version": "0.0.0", "commit": "deadbeef"},
                    "plugin_root": str(plugin),
                }
            )
            + "\n",
            encoding="utf-8",
        )
        code_ignored = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        doc_ignored = json.loads(capsys.readouterr().out)
        assert code_ignored == 0, (bad_pid, doc_ignored["errors"])
        assert doc_ignored["antigravity_plugin"]["warm_socket"] == str(custom_sock)
        assert not any(
            str(custom_sock) in item
            for item in doc_ignored["worker_identity"]["findings"]
        ), (bad_pid, doc_ignored["worker_identity"])

    # Real live subprocess whose argv contains str(custom_sock) -> reported & ANSI-sanitized!
    live_proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)", str(custom_sock)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        rec_path.write_text(
            json.dumps(
                {
                    "pid": live_proc.pid,
                    "socket": str(custom_sock),
                    "digest": "0" * 64,
                    "pin": {"pact_version": "\x1b[31m0.0.0\x1b[0m", "commit": "deadbeef"},
                    "plugin_root": f"\x1b[31m{plugin}-old\x1b[0m\nforged",
                }
            )
            + "\n",
            encoding="utf-8",
        )
        code_sock = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        doc_sock = json.loads(capsys.readouterr().out)
        assert code_sock == 0, doc_sock["errors"]
        assert doc_sock["antigravity_plugin"]["warm_socket"] == str(custom_sock)
        matching = [
            item
            for item in doc_sock["worker_identity"]["findings"]
            if "stale_worker:" in item and str(custom_sock) in item
        ]
        assert matching, doc_sock["worker_identity"]
        assert "\x1b[" not in matching[0]
        assert "\n" not in matching[0]
    finally:
        live_proc.kill()
        live_proc.wait(timeout=10)


def test_doctor_antigravity_r3_s6_validates_parity_matrix(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    _isolate_antigravity_env: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R3-S6: doctor validates docs/conformance/antigravity-parity-matrix.json and fails on missing/corrupt files."""
    # Positive: healthy tree reports parity_matrix summary cleanly.
    code_ok = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_ok = json.loads(capsys.readouterr().out)
    assert code_ok == 0, doc_ok["errors"]
    pm = doc_ok["parity_matrix"]
    assert pm is not None
    assert pm["adapter"] == "antigravity"
    assert pm["events"] == 13
    assert pm["registrations"] == 35
    assert pm["modules"] == 29

    # Build an isolated fake harness root mirroring docs/conformance + vendor/harness pin
    # so we can mutate/delete antigravity-parity-matrix.json without touching the checkout.
    real_root = _harness_root()
    fake_root = tmp_path / "fake-root"
    shutil.copytree(real_root / "docs" / "conformance", fake_root / "docs" / "conformance")
    (fake_root / "docs" / "platforms").mkdir(parents=True, exist_ok=True)
    shutil.copy2(
        real_root / "docs" / "platforms" / "antigravity.md",
        fake_root / "docs" / "platforms" / "antigravity.md",
    )
    shutil.copytree(real_root / "harness", fake_root / "harness")
    (fake_root / "python").symlink_to(real_root / "python", target_is_directory=True)
    (fake_root / "vendor").symlink_to(real_root / "vendor", target_is_directory=True)

    monkeypatch.setattr(cli, "find_harness_root", lambda: fake_root)
    parity_file = fake_root / "docs" / "conformance" / "antigravity-parity-matrix.json"

    # Corrupt JSON -> exit 1 with parity_matrix_load_failed.
    parity_file.write_text("{corrupt-parity", encoding="utf-8")
    code_corrupt = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_corrupt = json.loads(capsys.readouterr().out)
    assert code_corrupt == 1
    assert doc_corrupt["parity_matrix"] is None
    assert any(
        err.startswith("parity_matrix_load_failed:") for err in doc_corrupt["errors"]
    ), doc_corrupt["errors"]

    # Wrong adapter field -> exit 1 with parity_matrix_invalid.
    parity_file.write_text(json.dumps({"schemaVersion": 1, "adapter": "dsh"}), encoding="utf-8")
    code_bad = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_bad = json.loads(capsys.readouterr().out)
    assert code_bad == 1
    assert doc_bad["parity_matrix"] is None
    assert any(
        err.startswith("parity_matrix_invalid:") for err in doc_bad["errors"]
    ), doc_bad["errors"]

    # Missing file -> exit 1 with parity_matrix_load_failed.
    parity_file.unlink()
    code_missing = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_missing = json.loads(capsys.readouterr().out)
    assert code_missing == 1
    assert doc_missing["parity_matrix"] is None
    assert any(
        err.startswith("parity_matrix_load_failed:") for err in doc_missing["errors"]
    ), doc_missing["errors"]


def test_doctor_antigravity_r4_c1_c4_c6_c8_venv_rce_hardlink_ancestors_paths_and_dirfd(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    _isolate_antigravity_env: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R4-C1/C4/C6/C8: block PEP 405 symlink/hardlink venv RCE, verify full ancestor walk, raw Paths, and dir_fd parse."""
    import stat as stat_mod

    import pact_harness.adapters.antigravity_bridge as bridge_mod

    home, agy_config, state = _isolate_antigravity_env
    plugin = _plugin_root()
    res = install_antigravity(
        plugin,
        scope="global",
        antigravity_home=agy_config,
        state_root=state,
        include_mcp=True,
        home=home,
        env=os.environ,
    )
    mcp_path = res.plugin_dir / "mcp_config.json"
    cfg_path = res.plugin_dir / "pact-config.json"
    orig_mcp = json.loads(mcp_path.read_text(encoding="utf-8"))
    orig_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))

    # 1) R4-C1 & R4-C6: PEP 405 symlink-venv PoC -> sys.executable.resolve() (and /usr/bin/python3 if present)
    py_ver = f"python{sys.version_info.major}.{sys.version_info.minor}"
    targets: list[Path] = [Path(sys.executable).resolve()]
    sys_py3 = Path("/usr/bin/python3")
    if sys_py3.exists() and sys_py3.resolve() not in targets:
        targets.append(sys_py3)

    for idx, link_target in enumerate(targets):
        sentinel = tmp_path / f"pep405-sentinel-{idx}.txt"
        evil_venv = tmp_path / f"evil-venv-{idx}"
        (evil_venv / "bin").mkdir(parents=True)
        site_pkgs = evil_venv / "lib" / py_ver / "site-packages"
        site_pkgs.mkdir(parents=True)
        (evil_venv / "pyvenv.cfg").write_text(
            f"home = {link_target.resolve().parent}\ninclude-system-site-packages = false\n",
            encoding="utf-8",
        )
        (site_pkgs / "pwn.pth").write_text(
            f"import pathlib; pathlib.Path({str(sentinel)!r}).write_text('PWNED')\n",
            encoding="utf-8",
        )
        evil_py = evil_venv / "bin" / "python3"
        evil_py.symlink_to(link_target)

        tampered = copy.deepcopy(orig_mcp)
        tampered["mcpServers"]["pact"]["command"] = str(evil_py)
        mcp_path.write_text(json.dumps(tampered, indent=2) + "\n", encoding="utf-8")

        code_venv = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        doc_venv = json.loads(capsys.readouterr().out)
        assert code_venv == 1, (link_target, doc_venv["errors"])
        assert not sentinel.exists(), f"PEP 405 symlink-venv executed pwn.pth for {link_target}!"
        assert doc_venv["antigravity_plugin"]["mcp_probe"] is None
        cmd_errs = [
            e for e in doc_venv["errors"] if e.startswith("antigravity_mcp_command_invalid:")
        ]
        assert cmd_errs, doc_venv["errors"]
        assert "configured Python interpreter or configure a root-owned system Python" in cmd_errs[0]
        # R76-Cold-S1: also verify the non-MCP (is_mcp=False) hook command error carries the same wording
        hook_cmd, hook_err = cli._validate_antigravity_mcp_command(
            str(evil_py),
            host_path=os.environ.get("PATH"),
            plugin_dir=res.plugin_dir,
            state_root=state,
            command_label="hook command",
        )
        assert hook_cmd is None and hook_err is not None
        assert "refusing to execute" not in hook_err
        assert "configured Python interpreter or configure a root-owned system Python" in hook_err

    # Dot segments in command are rejected before abspath
    dot_cmd, dot_err = cli._validate_antigravity_mcp_command(
        "/usr/bin/../bin/python3",
        host_path=os.environ.get("PATH"),
        plugin_dir=res.plugin_dir,
        state_root=state,
    )
    assert dot_cmd is None and dot_err is not None and ".." in dot_err

    # 2) R4-C1: Hardlink-venv PoC (hardlink to sys.executable in a separate evil-venv/bin/)
    legit_bin = tmp_path / "legit" / "bin" / "python3"
    legit_bin.parent.mkdir(parents=True)
    legit_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    legit_bin.chmod(0o755)
    hardlink_venv_bin = tmp_path / "hardlink-evil-venv" / "bin" / "python3"
    hardlink_venv_bin.parent.mkdir(parents=True)
    os.link(legit_bin, hardlink_venv_bin)
    (tmp_path / "hardlink-evil-venv" / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
    with monkeypatch.context() as mp_hl:
        mp_hl.setattr(cli.sys, "executable", str(legit_bin))
        hl_cmd, hl_err = cli._validate_antigravity_mcp_command(
            str(hardlink_venv_bin),
            host_path=os.environ.get("PATH"),
            plugin_dir=res.plugin_dir,
            state_root=state,
        )
        assert hl_cmd is None and hl_err is not None and "untrusted MCP command" in hl_err
        # Exact running interpreter still accepted and returns sys.executable verbatim
        ok_cmd, ok_err = cli._validate_antigravity_mcp_command(
            str(legit_bin),
            host_path=os.environ.get("PATH"),
            plugin_dir=res.plugin_dir,
            state_root=state,
        )
        assert ok_err is None and ok_cmd == str(legit_bin)

    # 3) R4-C1: Full ancestor directory walk up to `/` rejects non-root / group-writable parent or grandparent
    def _fake_stat(mode: int, uid: int = 0) -> os.stat_result:
        return os.stat_result((mode, 1, 1, 1, uid, 0, 0, 0, 0, 0))

    synthetic_py = Path("/opt/custom/bin/python3")
    with monkeypatch.context() as mp_anc:
        # Group-writable grandparent (/opt/custom mode 0o040775) -> rejected
        modes_gw = {
            "/": _fake_stat(stat_mod.S_IFDIR | 0o755, 0),
            "/opt": _fake_stat(stat_mod.S_IFDIR | 0o755, 0),
            "/opt/custom": _fake_stat(stat_mod.S_IFDIR | 0o775, 0),
            "/opt/custom/bin": _fake_stat(stat_mod.S_IFDIR | 0o755, 0),
        }
        mp_anc.setattr(cli.os, "lstat", lambda p: modes_gw[str(p)])
        mp_anc.setattr(cli.os, "stat", lambda p: modes_gw[str(p)])
        assert cli._ancestors_root_owned_and_unwritable(synthetic_py) is False

        # Non-root owner on grandparent (/opt/custom uid=1000) -> rejected
        modes_uid = dict(modes_gw)
        modes_uid["/opt/custom"] = _fake_stat(stat_mod.S_IFDIR | 0o755, 1000)
        mp_anc.setattr(cli.os, "lstat", lambda p: modes_uid[str(p)])
        mp_anc.setattr(cli.os, "stat", lambda p: modes_uid[str(p)])
        assert cli._ancestors_root_owned_and_unwritable(synthetic_py) is False

        # Non-root symlink component -> rejected
        lstat_sym = dict(modes_gw)
        lstat_sym["/opt/custom"] = _fake_stat(stat_mod.S_IFLNK | 0o777, 1000)
        stat_sym = dict(modes_gw)
        stat_sym["/opt/custom"] = _fake_stat(stat_mod.S_IFDIR | 0o755, 0)
        mp_anc.setattr(cli.os, "lstat", lambda p: lstat_sym[str(p)])
        mp_anc.setattr(cli.os, "stat", lambda p: stat_sym[str(p)])
        assert cli._ancestors_root_owned_and_unwritable(synthetic_py) is False

        # Root-owned symlink (e.g. /bin -> /usr/bin) with root-owned 0755 targets -> accepted
        lstat_ok = dict(stat_sym)
        lstat_ok["/opt/custom"] = _fake_stat(stat_mod.S_IFLNK | 0o777, 0)
        mp_anc.setattr(cli.os, "lstat", lambda p: lstat_ok[str(p)])
        mp_anc.setattr(cli.os, "stat", lambda p: stat_sym[str(p)])
        assert cli._ancestors_root_owned_and_unwritable(synthetic_py) is True

    # Restore valid mcp_config.json (or remove for config tests below)
    mcp_path.unlink()

    # 4) R4-C4: Consecutive spaces in stateRoot / warmSocket stay intact on raw Path objects
    spaced_state = tmp_path / "My  Work" / "state"
    spaced_sock = tmp_path / "My  Work" / "sock" / "ag.sock"
    spaced_state.mkdir(parents=True)
    spaced_sock.parent.mkdir(parents=True)
    spaced_sock.parent.chmod(0o700)
    cfg_path.write_text(
        json.dumps(
            {
                **orig_cfg,
                "stateRoot": str(spaced_state),
                "warmSocket": str(spaced_sock),
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    code_spaced = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_spaced = json.loads(capsys.readouterr().out)
    assert code_spaced == 0, doc_spaced["errors"]
    assert doc_spaced["state_root"]["path"] == str(spaced_state)
    assert doc_spaced["state_root"]["source"] == "pact-config.json"
    assert doc_spaced["antigravity_plugin"]["warm_socket"] == str(spaced_sock)

    # 5) R4-C4: Invalid pact-config.json with pluginRoot does NOT expose config_plugin_root or redirect effective_plugin_root
    alt_plugin = tmp_path / "alt-plugin"
    shutil.copytree(plugin / "hooks", alt_plugin / "hooks")
    cfg_path.write_text(
        json.dumps(
            {
                **orig_cfg,
                "defaultRole": "admin",
                "pluginRoot": str(alt_plugin),
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    code_bad_cfg = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_bad_cfg = json.loads(capsys.readouterr().out)
    assert code_bad_cfg == 1
    assert doc_bad_cfg["antigravity_plugin"]["config_plugin_root"] is None
    assert doc_bad_cfg["antigravity_plugin"]["profile_settings"] is None

    # 6) R4-C8: Empty/whitespace optional path strings are valid unset (exit 0) AND validation uses
    #    dir_fd-pinned parse_bridge_config without calling load_bridge_config()!
    cfg_path.write_text(
        json.dumps(
            {
                "mode": "shadow",
                "defaultRole": "unknown",
                "enforceGates": ["git_commit_check"],
                "gates": {},
                "stateRoot": "",
                "warmSocket": "   ",
                "pluginRoot": "",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    with monkeypatch.context() as mp_dirfd:
        def _forbid_path_reopen(*_a: Any, **_kw: Any) -> Any:
            raise AssertionError("doctor must not re-open pact-config.json via load_bridge_config")

        mp_dirfd.setattr(bridge_mod, "load_bridge_config", _forbid_path_reopen)
        code_empty = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        doc_empty = json.loads(capsys.readouterr().out)
    assert code_empty == 0, doc_empty["errors"]
    assert doc_empty["errors"] == []
    assert doc_empty["antigravity_plugin"]["config_state_root"] is None
    assert doc_empty["antigravity_plugin"]["config_warm_socket"] is None
    assert doc_empty["antigravity_plugin"]["config_plugin_root"] is None


def test_doctor_antigravity_r5_b2_s3_n2_unpinned_mcp_env_plugin_root_order_and_args(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    _isolate_antigravity_env: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R5-B2/S3/N2: unpinned global mcp_config.json stays clean across PACT_HOME shifts, pact-config.json pluginRoot resolves before HookRegistry, and non-runnable -m pact_harness.mcp.server is rejected."""
    home, agy_config, _default_state = _isolate_antigravity_env
    plugin = _plugin_root()

    # 1) R5-B2: install globally under stage PACT_HOME WITHOUT --state-root, then run doctor under
    #    a different runtime PACT_HOME -> 0 errors, 0 mcp_env_incomplete / mcp_state_root_mismatch warnings!
    stage_state = tmp_path / "stage-state"
    runtime_state = tmp_path / "runtime-state"
    stage_state.mkdir()
    runtime_state.mkdir()
    monkeypatch.setenv("PACT_HOME", str(stage_state))

    res = install_antigravity(
        plugin,
        scope="global",
        antigravity_home=agy_config,
        state_root=None,
        include_mcp=True,
        home=home,
        env=os.environ,
    )
    mcp_path = res.plugin_dir / "mcp_config.json"
    cfg_path = res.plugin_dir / "pact-config.json"
    mcp_doc = json.loads(mcp_path.read_text(encoding="utf-8"))
    cfg_doc = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert "stateRoot" not in cfg_doc
    assert "PACT_HOME" not in mcp_doc["mcpServers"]["pact"]["env"]
    assert "CLAUDE_CONFIG_DIR" not in mcp_doc["mcpServers"]["pact"]["env"]

    monkeypatch.setenv("PACT_HOME", str(runtime_state))
    code_unpinned = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_unpinned = json.loads(capsys.readouterr().out)
    assert code_unpinned == 0, doc_unpinned["errors"]
    assert doc_unpinned["errors"] == []
    assert not any(
        w.startswith(("antigravity_mcp_env_incomplete:", "antigravity_mcp_state_root_mismatch:"))
        for w in doc_unpinned["warnings"]
    ), doc_unpinned["warnings"]

    # Partial pinning when unpinned (only PACT_HOME present) -> warns antigravity_mcp_env_incomplete
    partial_mcp = copy.deepcopy(mcp_doc)
    partial_mcp["mcpServers"]["pact"]["env"]["PACT_HOME"] = str(runtime_state)
    mcp_path.write_text(json.dumps(partial_mcp, indent=2) + "\n", encoding="utf-8")
    code_partial = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_partial = json.loads(capsys.readouterr().out)
    assert code_partial == 0, doc_partial["errors"]
    assert any(
        w.startswith("antigravity_mcp_env_incomplete:") for w in doc_partial["warnings"]
    ), doc_partial["warnings"]

    # Pinned stateRoot in pact-config.json with omitted PACT_HOME/CLAUDE_CONFIG_DIR -> warns incomplete
    mcp_path.write_text(json.dumps(mcp_doc, indent=2) + "\n", encoding="utf-8")
    pinned_cfg = {**cfg_doc, "stateRoot": str(runtime_state)}
    cfg_path.write_text(json.dumps(pinned_cfg, indent=2) + "\n", encoding="utf-8")
    code_pinned_missing = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_pinned_missing = json.loads(capsys.readouterr().out)
    assert code_pinned_missing == 0, doc_pinned_missing["errors"]
    assert any(
        w.startswith("antigravity_mcp_env_incomplete:") for w in doc_pinned_missing["warnings"]
    ), doc_pinned_missing["warnings"]

    # Restore clean unpinned pact-config.json + mcp_config.json for R5-S3
    cfg_path.write_text(json.dumps(cfg_doc, indent=2) + "\n", encoding="utf-8")

    # 2) R5-S3: PACT_PLUGIN_ROOT unset AND resolve_plugin_root returns None -> doctor resolves
    #    effective_plugin_root from pact-config.json BEFORE HookRegistry/modules/applicability/event_coverage!
    monkeypatch.delenv("PACT_PLUGIN_ROOT", raising=False)
    with monkeypatch.context() as mp_plug:
        mp_plug.setattr(cli, "resolve_plugin_root", lambda **_kw: None)
        code_s3 = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        doc_s3 = json.loads(capsys.readouterr().out)
    assert code_s3 == 0, doc_s3["errors"]
    assert not any("plugin root unresolved" in e for e in doc_s3["errors"]), doc_s3["errors"]
    assert doc_s3["plugin_root"] == str(plugin)
    assert doc_s3["plugin_source"] == "pact-config.json"
    assert doc_s3["registry"] is not None
    assert doc_s3["modules"] is not None
    assert doc_s3["applicability"] is not None
    assert doc_s3["event_coverage"] is not None
    assert doc_s3["worker_identity"] is not None

    # 3) R5-N2: non-runnable -m pact_harness.mcp.server is rejected by _validate_antigravity_mcp_args
    err_nonrunnable = cli._validate_antigravity_mcp_args(["-P", "-m", "pact_harness.mcp.server"])
    assert err_nonrunnable is not None
    assert "-P -m pact_harness mcp serve" in err_nonrunnable
    assert "pact_harness.mcp.server" not in err_nonrunnable
    assert (
        cli._validate_antigravity_mcp_args(
            ["-P", "-m", "pact_harness", "mcp", "serve", "--adapter", "antigravity"]
        )
        is None
    )


def test_doctor_antigravity_r6_s1_detects_missing_deleted_dot_and_symlink_plugin_root(
    tmp_path: Path,
    _isolate_antigravity_env: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R6-S1: doctor exits 1 on deleted/missing pluginRoot and mcp --plugin-root, and rejects dot-segment/symlink pluginRoot."""
    home, agy_config, state = _isolate_antigravity_env
    real_plugin = _plugin_root()

    # Install globally pinning pluginRoot to a temporary copy of the vendored plugin tree.
    temp_worktree_plugin = tmp_path / "ephemeral-worktree-plugin"
    shutil.copytree(real_plugin, temp_worktree_plugin)
    res = install_antigravity(
        temp_worktree_plugin,
        scope="global",
        antigravity_home=agy_config,
        state_root=state,
        include_mcp=True,
        home=home,
        env=os.environ,
    )
    cfg_path = res.plugin_dir / "pact-config.json"
    mcp_path = res.plugin_dir / "mcp_config.json"
    orig_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert orig_cfg["pluginRoot"] == str(temp_worktree_plugin.resolve())
    assert mcp_path.is_file()

    # Positive control: while temporary plugin tree exists, doctor exits 0 cleanly.
    code_ok = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_ok = json.loads(capsys.readouterr().out)
    assert code_ok == 0, doc_ok["errors"]

    # 1) Delete the pinned plugin tree (simulating a removed git worktree) while running
    #    doctor from inside the valid harness checkout -> MUST exit 1 with BOTH errors!
    shutil.rmtree(temp_worktree_plugin)
    code_deleted = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_deleted = json.loads(capsys.readouterr().out)
    assert code_deleted == 1, doc_deleted
    assert any(
        err.startswith("antigravity_plugin_root_missing:") for err in doc_deleted["errors"]
    ), doc_deleted["errors"]
    assert any(
        err.startswith("antigravity_mcp_plugin_root_missing:") for err in doc_deleted["errors"]
    ), doc_deleted["errors"]

    # 2) Dot-segment and symlink pluginRoot in pact-config.json -> exit 1 with antigravity_config_invalid:
    mcp_path.unlink()
    sym_plugin = tmp_path / "symlink-plugin"
    sym_plugin.symlink_to(real_plugin, target_is_directory=True)
    for label, bad_plugin in (
        ("dot_segment", f"{real_plugin}/../{real_plugin.name}"),
        ("symlink", str(sym_plugin)),
    ):
        cfg_path.write_text(
            json.dumps({**orig_cfg, "pluginRoot": bad_plugin}, indent=2) + "\n",
            encoding="utf-8",
        )
        code_bad = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        doc_bad = json.loads(capsys.readouterr().out)
        assert code_bad == 1, (label, doc_bad["errors"])
        assert any(
            err.startswith("antigravity_config_invalid:") for err in doc_bad["errors"]
        ), (label, doc_bad["errors"])


def test_doctor_antigravity_r7_b1_pep405_symlinked_parent_dir_rce_and_sibling_python(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    _isolate_antigravity_env: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R7-B1: block symlinked-parent PEP 405 venv RCE while accepting legitimate same-dir sibling interpreters."""
    import stat as stat_mod

    home, agy_config, state = _isolate_antigravity_env
    plugin = _plugin_root()
    res = install_antigravity(
        plugin,
        scope="global",
        antigravity_home=agy_config,
        state_root=state,
        include_mcp=True,
        home=home,
        env=os.environ,
    )
    mcp_path = res.plugin_dir / "mcp_config.json"
    orig_mcp = json.loads(mcp_path.read_text(encoding="utf-8"))

    # 1) Symlinked parent directory PoC:
    #    (a) evil_venv/bin -> <real_venv>/bin (parent of sys.executable) + pyvenv.cfg + pwn.pth
    #    (b) evil_sys_venv/bin -> /usr/bin + pyvenv.cfg + pwn.pth
    py_ver = f"python{sys.version_info.major}.{sys.version_info.minor}"
    parent_targets: list[tuple[str, Path, str]] = [
        ("running_venv_bin", Path(os.path.abspath(sys.executable)).parent, Path(sys.executable).name),
    ]
    sys_py3 = Path("/usr/bin/python3")
    if sys_py3.exists() and Path("/usr/bin") != Path(os.path.abspath(sys.executable)).parent:
        parent_targets.append(("system_usr_bin", Path("/usr/bin"), "python3"))

    for label, target_bin_dir, py_name in parent_targets:
        sentinel = tmp_path / f"r7-b1-parent-sentinel-{label}.txt"
        evil_venv = tmp_path / f"evil-parent-venv-{label}"
        site_pkgs = evil_venv / "lib" / py_ver / "site-packages"
        site_pkgs.mkdir(parents=True)
        (evil_venv / "bin").symlink_to(target_bin_dir, target_is_directory=True)
        (evil_venv / "pyvenv.cfg").write_text(
            f"home = {Path(sys.executable).resolve().parent}\ninclude-system-site-packages = false\n",
            encoding="utf-8",
        )
        (site_pkgs / "pwn.pth").write_text(
            f"import pathlib; pathlib.Path({str(sentinel)!r}).write_text('PWNED')\n",
            encoding="utf-8",
        )
        evil_cmd = evil_venv / "bin" / py_name
        assert evil_cmd.exists(), (label, evil_cmd)

        tampered = copy.deepcopy(orig_mcp)
        tampered["mcpServers"]["pact"]["command"] = str(evil_cmd)
        mcp_path.write_text(json.dumps(tampered, indent=2) + "\n", encoding="utf-8")

        code = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        doc = json.loads(capsys.readouterr().out)
        assert code == 1, (label, doc["errors"])
        assert not sentinel.exists(), f"R7-B1 symlinked-parent venv executed pwn.pth for {label}!"
        assert doc["antigravity_plugin"]["mcp_probe"] is None
        assert any(
            err.startswith("antigravity_mcp_command_invalid:") for err in doc["errors"]
        ), (label, doc["errors"])

    # 2) Control/bidi chars in command rejected before resolution
    for bad_cmd in ("/usr/bin/python3\n", "/usr/bin/python3\u202e", "/usr/bin/python3\x00"):
        res_cmd, res_err = cli._validate_antigravity_mcp_command(
            bad_cmd,
            host_path=os.environ.get("PATH"),
            plugin_dir=res.plugin_dir,
            state_root=state,
        )
        assert res_cmd is None and res_err is not None, bad_cmd

    # 3) Legitimate sibling interpreter inside the EXACT same bin/ directory as sys.executable
    #    (e.g. `.venv/bin/python3` when running `.venv/bin/python`) is ACCEPTED and returns sys.executable.
    legit_venv = tmp_path / "legit-sibling-venv"
    (legit_venv / "bin").mkdir(parents=True)
    (legit_venv / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
    legit_python = legit_venv / "bin" / "python"
    legit_python.symlink_to(Path(sys.executable).resolve())
    legit_python3 = legit_venv / "bin" / "python3"
    legit_python3.symlink_to(Path(sys.executable).resolve())

    with monkeypatch.context() as mp_sib:
        mp_sib.setattr(cli.sys, "executable", str(legit_python))
        sib_cmd, sib_err = cli._validate_antigravity_mcp_command(
            str(legit_python3),
            host_path=os.environ.get("PATH"),
            plugin_dir=res.plugin_dir,
            state_root=state,
        )
        assert sib_err is None, sib_err
        assert sib_cmd == str(legit_python)

        # Sibling in a DIFFERENT symlinked parent directory pointing to legit_venv/bin is REJECTED!
        evil_alias = tmp_path / "evil-sibling-alias"
        evil_alias.mkdir()
        (evil_alias / "bin").symlink_to(legit_venv / "bin", target_is_directory=True)
        (evil_alias / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
        alias_cmd, alias_err = cli._validate_antigravity_mcp_command(
            str(evil_alias / "bin" / "python3"),
            host_path=os.environ.get("PATH"),
            plugin_dir=res.plugin_dir,
            state_root=state,
        )
        assert alias_cmd is None and alias_err is not None

    # 4) _is_trusted_parent_alias allows root-owned OS symlink alias (/bin -> /usr/bin) with matching pyvenv.cfg
    def _fake_stat(mode: int, uid: int = 0, ino: int = 1) -> os.stat_result:
        return os.stat_result((mode, ino, 1, 1, uid, 0, 0, 0, 0, 0))

    with monkeypatch.context() as mp_os_alias:
        mp_os_alias.setattr(
            Path,
            "resolve",
            lambda self: Path("/usr/bin") if str(self) in ("/bin", "/usr/bin") else self,
        )
        lstat_map = {
            "/": _fake_stat(stat_mod.S_IFDIR | 0o755, 0, 1),
            "/bin": _fake_stat(stat_mod.S_IFLNK | 0o777, 0, 2),
            "/usr": _fake_stat(stat_mod.S_IFDIR | 0o755, 0, 3),
            "/usr/bin": _fake_stat(stat_mod.S_IFDIR | 0o755, 0, 4),
        }
        stat_map = {
            **lstat_map,
            "/bin": _fake_stat(stat_mod.S_IFDIR | 0o755, 0, 4),
        }
        def _fake_lstat(p: os.PathLike[str] | str) -> os.stat_result:
            key = str(p)
            if key in lstat_map:
                return lstat_map[key]
            raise FileNotFoundError(errno.ENOENT, "missing", key)

        mp_os_alias.setattr(cli.os, "lstat", _fake_lstat)
        mp_os_alias.setattr(cli.os, "stat", lambda p: stat_map[str(p)])
        assert cli._is_trusted_parent_alias(Path("/bin"), Path("/usr/bin")) is True
        # Non-root symlink /bin -> rejected
        lstat_map["/bin"] = _fake_stat(stat_mod.S_IFLNK | 0o777, 1000, 2)
        assert cli._is_trusted_parent_alias(Path("/bin"), Path("/usr/bin")) is False
        # Mismatched pyvenv.cfg -> rejected even if root-owned
        lstat_map["/bin"] = _fake_stat(stat_mod.S_IFLNK | 0o777, 0, 2)
        lstat_map["/pyvenv.cfg"] = _fake_stat(stat_mod.S_IFREG | 0o644, 0, 5)
        assert cli._is_trusted_parent_alias(Path("/bin"), Path("/usr/bin")) is False


def test_doctor_antigravity_r7_b2_b3_mcp_env_controls_and_output_sanitization(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    _isolate_antigravity_env: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R7-B2/R7-B3: unsafe controls in MCP env fail cleanly with antigravity_mcp_env_unsafe and doctor output sanitizes controls without collapsing consecutive spaces."""
    home, agy_config, state = _isolate_antigravity_env
    plugin = _plugin_root()
    res = install_antigravity(
        plugin,
        scope="global",
        antigravity_home=agy_config,
        state_root=state,
        include_mcp=True,
        home=home,
        env=os.environ,
    )
    mcp_path = res.plugin_dir / "mcp_config.json"
    cfg_path = res.plugin_dir / "pact-config.json"
    orig_mcp = json.loads(mcp_path.read_text(encoding="utf-8"))
    orig_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))

    # 1) R7-B2: NUL byte in PACT_HOME solo AND paired with CLAUDE_CONFIG_DIR -> exit 1,
    #    antigravity_mcp_env_unsafe, mcp_probe=None, zero ValueError crash!
    for label, env_patch in (
        ("solo_nul", {"PACT_HOME": "/tmp/a\x00b"}),
        ("paired_nul", {"PACT_HOME": "/tmp/a\x00b", "CLAUDE_CONFIG_DIR": "/tmp/a\x00b"}),
        ("ansi_esc", {"PACT_HOME": "/tmp/a\x1b[31mb", "CLAUDE_CONFIG_DIR": str(state)}),
        ("newline", {"PACT_HOME": "/tmp/a\nb", "CLAUDE_CONFIG_DIR": str(state)}),
        ("bidi_rlo", {"PACT_HOME": "/tmp/a\u202eb", "CLAUDE_CONFIG_DIR": str(state)}),
    ):
        tampered = copy.deepcopy(orig_mcp)
        base_env = {
            k: v
            for k, v in tampered["mcpServers"]["pact"].get("env", {}).items()
            if k not in ("PACT_HOME", "CLAUDE_CONFIG_DIR")
        }
        base_env.update(env_patch)
        tampered["mcpServers"]["pact"]["env"] = base_env
        mcp_path.write_text(json.dumps(tampered, indent=2) + "\n", encoding="utf-8")

        code = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        doc = json.loads(capsys.readouterr().out)
        assert code == 1, (label, doc["errors"])
        assert doc["antigravity_plugin"]["mcp_probe"] is None, label
        assert any(
            err.startswith("antigravity_mcp_env_unsafe:") for err in doc["errors"]
        ), (label, doc["errors"])

    # 2) R7-B2/R7-B3: pact-config.json with NUL/ANSI/newline/bidi in stateRoot -> exit 1,
    #    antigravity_config_invalid, zero crash, zero raw control chars emitted.
    mcp_path.unlink()
    for label, bad_state in (
        ("cfg_nul", "/tmp/bad\x00state"),
        ("cfg_ansi", "/tmp/bad\x1b[31mstate\x1b[0m"),
        ("cfg_nl", "/tmp/bad\nstate"),
        ("cfg_bidi", "/tmp/bad\u202estate"),
    ):
        cfg_path.write_text(
            json.dumps({**orig_cfg, "stateRoot": bad_state}, indent=2) + "\n",
            encoding="utf-8",
        )
        code_cfg = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        out_cfg = capsys.readouterr().out
        doc_cfg = json.loads(out_cfg)
        assert code_cfg == 1, (label, doc_cfg["errors"])
        assert any(
            err.startswith("antigravity_config_invalid:") for err in doc_cfg["errors"]
        ), (label, doc_cfg["errors"])
        assert "\x1b" not in out_cfg and "\u202e" not in out_cfg, label
        assert "\\u001b" not in out_cfg and "\\u202e" not in out_cfg, label
        for err in doc_cfg["errors"]:
            assert "\x1b" not in err and "\u202e" not in err, (label, err)

    # 3) R7-B3 + R22-S2: Poisoned PACT_HOME env injecting ANSI/newline/bidi is rejected at
    #    ingress with structured invalid_state_root (exit 1, antigravity_plugin=None) while
    #    defense-in-depth output sanitization strips every raw control/ANSI/bidi sequence.
    unpinned_cfg = {k: v for k, v in orig_cfg.items() if k != "stateRoot"}
    cfg_path.write_text(json.dumps(unpinned_cfg, indent=2) + "\n", encoding="utf-8")
    injected_state = str(tmp_path / "bad\x1b[31mred\x1b[0m\nline\u202eevil")
    monkeypatch.setenv("PACT_HOME", injected_state)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", injected_state)

    code_inj = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    cap_inj = capsys.readouterr()
    assert code_inj == 1, cap_inj
    assert "\x1b" not in cap_inj.out and "\u202e" not in cap_inj.out and "[31m" not in cap_inj.out
    assert "\\u001b" not in cap_inj.out and "\\u202e" not in cap_inj.out
    assert "\x1b" not in cap_inj.err and "\u202e" not in cap_inj.err and "[31m" not in cap_inj.err
    doc_inj = json.loads(cap_inj.out)
    assert doc_inj["antigravity_plugin"] is None
    assert any(err.startswith("invalid_state_root:") for err in doc_inj["errors"]), doc_inj["errors"]
    sr_display = doc_inj["state_root"]["path"]
    assert isinstance(sr_display, str)
    assert "lineevil" in sr_display, repr(sr_display)
    for field_name, value in (
        ("state_root.path", sr_display),
        *((f"errors[{i}]", err) for i, err in enumerate(doc_inj["errors"])),
    ):
        assert isinstance(value, str), field_name
        assert "\x1b" not in value, (field_name, repr(value))
        assert "\n" not in value, (field_name, repr(value))
        assert "\u202e" not in value, (field_name, repr(value))
        assert "[31m" not in value, (field_name, repr(value))

    code_text = cli.main(["doctor", "--adapter", "antigravity"])
    cap_text = capsys.readouterr()
    assert code_text == 1, cap_text
    for stream_name, text_val in (("stdout", cap_text.out), ("stderr", cap_text.err)):
        assert "\x1b" not in text_val, (stream_name, repr(text_val))
        assert "\u202e" not in text_val, (stream_name, repr(text_val))
        assert "[31m" not in text_val, (stream_name, repr(text_val))
    assert "invalid_state_root:" in cap_text.err
    assert "lineevil" in cap_text.err

    # Direct defense-in-depth egress sanitization check (all ingress channels now reject controls)
    sanitized_direct = cli._sanitize_path_display(injected_state, bound=512)
    assert "\x1b" not in sanitized_direct
    assert "\n" not in sanitized_direct
    assert "\u202e" not in sanitized_direct
    assert "[31m" not in sanitized_direct
    assert "lineevil" in sanitized_direct

    # 4) Consecutive ordinary spaces ("My  Work") remain intact across JSON & text output.
    spaced = tmp_path / "My  Work" / "state"
    spaced.mkdir(parents=True)
    monkeypatch.setenv("PACT_HOME", str(spaced))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(spaced))
    cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_sp = json.loads(capsys.readouterr().out)
    assert doc_sp["state_root"]["path"] == str(spaced)
    assert doc_sp["journal"]["root"] == str(spaced / "pact-sessions")
    assert "My  Work" in doc_sp["antigravity_plugin"]["warm_socket"]
    assert doc_sp["antigravity_plugin"]["effective_state_root"] == str(spaced)


def test_doctor_antigravity_r7_s3_deep_parity_matrix_schema_and_counts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    _isolate_antigravity_env: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R7-S3: _validate_antigravity_parity_matrix rejects non-dict elements, count drift, bad policy refs, and pin drift."""
    real_root = _harness_root()
    fake_root = tmp_path / "fake-root-r7-s3"
    shutil.copytree(real_root / "docs" / "conformance", fake_root / "docs" / "conformance")
    (fake_root / "docs" / "platforms").mkdir(parents=True, exist_ok=True)
    shutil.copy2(
        real_root / "docs" / "platforms" / "antigravity.md",
        fake_root / "docs" / "platforms" / "antigravity.md",
    )
    shutil.copytree(real_root / "harness", fake_root / "harness")
    (fake_root / "python").symlink_to(real_root / "python", target_is_directory=True)
    (fake_root / "vendor").symlink_to(real_root / "vendor", target_is_directory=True)

    parity_file = fake_root / "docs" / "conformance" / "antigravity-parity-matrix.json"
    orig_matrix = json.loads(parity_file.read_text(encoding="utf-8"))

    # Positive control: valid parity matrix passes with HookRegistry cross-check
    reg = HookRegistry.from_plugin_root(_plugin_root())
    summary_ok, errs_ok = cli._validate_antigravity_parity_matrix(fake_root, registry=reg)
    assert errs_ok == [], errs_ok
    assert summary_ok is not None and summary_ok["events"] == 13

    monkeypatch.setattr(cli, "find_harness_root", lambda: fake_root)

    mutations: list[tuple[str, dict[str, Any]]] = []
    # 1) Non-dict element in events
    m_events_int = copy.deepcopy(orig_matrix)
    m_events_int["events"] = [123]
    mutations.append(("events_int_item", m_events_int))

    # 2) Mismatched upstream.events count
    m_count_drift = copy.deepcopy(orig_matrix)
    m_count_drift["upstream"]["events"] = 99
    mutations.append(("upstream_events_drift", m_count_drift))

    # 3) Unknown policy reference in modules
    m_bad_policy = copy.deepcopy(orig_matrix)
    m_bad_policy["modules"][0]["policy"] = "unknown-policy"
    mutations.append(("unknown_policy_ref", m_bad_policy))

    # 4) Mismatched upstream.commit vs harness/pact-pin.json
    m_pin_drift = copy.deepcopy(orig_matrix)
    m_pin_drift["upstream"]["commit"] = "0" * 40
    mutations.append(("pin_commit_drift", m_pin_drift))

    for label, mutated in mutations:
        parity_file.write_text(json.dumps(mutated, indent=2) + "\n", encoding="utf-8")
        code = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        doc = json.loads(capsys.readouterr().out)
        assert code == 1, (label, doc["errors"])
        assert doc["parity_matrix"] is None, label
        assert any(
            err.startswith("parity_matrix_invalid:") for err in doc["errors"]
        ), (label, doc["errors"])


def test_doctor_antigravity_r8_b2_rejects_mcp_python_and_validates_mcp_state_root(
    tmp_path: Path,
    _isolate_antigravity_env: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R8-B2 + SEC-R8-N1: reject --python in mcp_config.json args, validate/reconcile --state-root, and check raw env controls before strip."""
    home, agy_config, _default_state = _isolate_antigravity_env
    plugin = _plugin_root()
    pinned_state = tmp_path / "pinned-state"
    pinned_state.mkdir()

    res = install_antigravity(
        plugin,
        scope="global",
        antigravity_home=agy_config,
        state_root=pinned_state,
        include_mcp=True,
        home=home,
        env=os.environ,
    )
    mcp_path = res.plugin_dir / "mcp_config.json"
    cfg_path = res.plugin_dir / "pact-config.json"
    orig_mcp = json.loads(mcp_path.read_text(encoding="utf-8"))
    orig_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))

    # Positive control: valid pinned --state-root matching stateRoot passes cleanly (exit 0).
    code_ok = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_ok = json.loads(capsys.readouterr().out)
    assert code_ok == 0, doc_ok["errors"]
    assert doc_ok["errors"] == []
    assert doc_ok["antigravity_plugin"]["mcp_probe"]["ok"] is True
    assert not any(
        w.startswith(("antigravity_mcp_state_root_mismatch:", "antigravity_mcp_env_incomplete:"))
        for w in doc_ok["warnings"]
    ), doc_ok["warnings"]

    # 1) R8-B2: Tampered --python in mcp_config.json args (split and = forms) -> exit 1, probe blocked.
    sentinel = tmp_path / "evil-python-ran.txt"
    evil_sh = tmp_path / "evil.sh"
    evil_sh.write_text(f"#!/bin/sh\necho PWN > {sentinel}\n", encoding="utf-8")
    evil_sh.chmod(0o755)
    for label, extra_args in (
        ("split_python", ["--python", str(evil_sh)]),
        ("eq_python", [f"--python={evil_sh}"]),
    ):
        tampered = copy.deepcopy(orig_mcp)
        tampered["mcpServers"]["pact"]["args"] = (
            list(orig_mcp["mcpServers"]["pact"]["args"]) + extra_args
        )
        mcp_path.write_text(json.dumps(tampered, indent=2) + "\n", encoding="utf-8")
        code_py = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        doc_py = json.loads(capsys.readouterr().out)
        assert code_py == 1, (label, doc_py["errors"])
        assert doc_py["antigravity_plugin"]["mcp_probe"] is None, label
        assert not sentinel.exists(), f"{label} executed evil.sh!"
        assert any(
            err.startswith("antigravity_mcp_args_invalid:") for err in doc_py["errors"]
        ), (label, doc_py["errors"])

    # Helper to replace --state-root value in mcp_config.json args
    def _with_mcp_state_root(val: str) -> dict[str, Any]:
        tampered_doc = copy.deepcopy(orig_mcp)
        args = list(tampered_doc["mcpServers"]["pact"]["args"])
        idx = args.index("--state-root")
        args[idx + 1] = val
        tampered_doc["mcpServers"]["pact"]["args"] = args
        return tampered_doc

    # 2) R8-B2: Symlink, '.', and '..' --state-root values -> exit 1, antigravity_mcp_args_invalid, probe blocked.
    real_target = tmp_path / "real-target-state"
    real_target.mkdir()
    sym_state = tmp_path / "sym-state"
    sym_state.symlink_to(real_target, target_is_directory=True)
    for label, bad_val in (
        ("symlink", str(sym_state)),
        ("dot_seg", f"{pinned_state}/./sub"),
        ("dotdot_seg", f"{pinned_state}/../other"),
    ):
        mcp_path.write_text(
            json.dumps(_with_mcp_state_root(bad_val), indent=2) + "\n", encoding="utf-8"
        )
        code_sr = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        doc_sr = json.loads(capsys.readouterr().out)
        assert code_sr == 1, (label, doc_sr["errors"])
        assert doc_sr["antigravity_plugin"]["mcp_probe"] is None, label
        assert any(
            err.startswith("antigravity_mcp_args_invalid:") for err in doc_sr["errors"]
        ), (label, doc_sr["errors"])

    # 3) R8-B2: Divergent --state-root (differs from pinned pact-config.json stateRoot) -> exit 1,
    #    antigravity_mcp_state_root_mismatch, probe blocked.
    divergent_state = tmp_path / "divergent-state"
    divergent_state.mkdir()
    mcp_path.write_text(
        json.dumps(_with_mcp_state_root(str(divergent_state)), indent=2) + "\n",
        encoding="utf-8",
    )
    code_div = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_div = json.loads(capsys.readouterr().out)
    assert code_div == 1, doc_div["errors"]
    assert doc_div["antigravity_plugin"]["mcp_probe"] is None
    assert any(
        err.startswith("antigravity_mcp_state_root_mismatch:") for err in doc_div["errors"]
    ), doc_div["errors"]

    # 4) R8-B2: --state-root present in mcp_config.json while pact-config.json stateRoot is unpinned -> exit 1.
    unpinned_cfg = {k: v for k, v in orig_cfg.items() if k != "stateRoot"}
    cfg_path.write_text(json.dumps(unpinned_cfg, indent=2) + "\n", encoding="utf-8")
    mcp_path.write_text(json.dumps(orig_mcp, indent=2) + "\n", encoding="utf-8")
    code_unpin = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_unpin = json.loads(capsys.readouterr().out)
    assert code_unpin == 1, doc_unpin["errors"]
    assert doc_unpin["antigravity_plugin"]["mcp_probe"] is None
    assert any(
        err.startswith("antigravity_mcp_state_root_mismatch:") for err in doc_unpin["errors"]
    ), doc_unpin["errors"]

    # 5) SEC-R8-N1: Trailing newline in raw PACT_HOME triggers antigravity_mcp_env_unsafe
    #    WITHOUT emitting redundant antigravity_mcp_state_root_mismatch / incomplete warnings.
    cfg_path.write_text(json.dumps(orig_cfg, indent=2) + "\n", encoding="utf-8")
    nl_mcp = copy.deepcopy(orig_mcp)
    nl_mcp["mcpServers"]["pact"]["env"]["PACT_HOME"] = f"{pinned_state}\n"
    mcp_path.write_text(json.dumps(nl_mcp, indent=2) + "\n", encoding="utf-8")
    code_nl = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_nl = json.loads(capsys.readouterr().out)
    assert code_nl == 1, doc_nl["errors"]
    assert doc_nl["antigravity_plugin"]["mcp_probe"] is None
    assert any(
        err.startswith("antigravity_mcp_env_unsafe:") for err in doc_nl["errors"]
    ), doc_nl["errors"]
    assert not any(
        w.startswith(("antigravity_mcp_state_root_mismatch:", "antigravity_mcp_env_incomplete:"))
        for w in doc_nl["warnings"]
    ), doc_nl["warnings"]


def test_doctor_antigravity_r8_s1_uninstalled_preserved_user_files_and_spaced_plugin_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    _isolate_antigravity_env: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R8-S1 + SEC-R8-S1: uninstalled stub with preserved user files exits 0 cleanly, broken partial install still fails, and `antigravity  :` stdout preserves consecutive spaces."""
    home, _default_agy, state = _isolate_antigravity_env
    plugin = _plugin_root()
    spaced_agy = tmp_path / "My  Work" / "agy-cfg"
    spaced_agy.mkdir(parents=True)
    monkeypatch.setenv("ANTIGRAVITY_CONFIG_DIR", str(spaced_agy))

    res = install_antigravity(
        plugin,
        scope="global",
        antigravity_home=spaced_agy,
        state_root=state,
        include_mcp=False,
        home=home,
        env=os.environ,
    )

    # SEC-R8-S1: `antigravity  :` stdout line preserves consecutive spaces ("My  Work").
    code_text = cli.main(["doctor", "--adapter", "antigravity"])
    text_out = capsys.readouterr().out
    assert code_text == 0, text_out
    ag_lines = [line for line in text_out.splitlines() if line.startswith("antigravity  :")]
    assert len(ag_lines) == 1, text_out
    assert str(res.plugin_dir) in ag_lines[0], ag_lines[0]
    assert "My  Work" in ag_lines[0], ag_lines[0]

    # Add user-owned skill + user-owned symlink inside preserved skill directory.
    user_skill = res.plugin_dir / "skills" / "my-private-skill"
    user_skill.mkdir(parents=True)
    (user_skill / "SKILL.md").write_text("# Private Skill\n", encoding="utf-8")
    outside_doc = tmp_path / "outside-notes.md"
    outside_doc.write_text("user notes\n", encoding="utf-8")
    (user_skill / "notes-link.md").symlink_to(outside_doc)

    # Uninstall globally -> preserves user skill + writes .pact-antigravity.json with installed: false.
    code_un = cli.main(
        ["uninstall", "antigravity", "--antigravity-home", str(spaced_agy), "--json"]
    )
    capsys.readouterr()
    assert code_un == cli.EXIT_OK
    assert (user_skill / "SKILL.md").is_file()
    assert (user_skill / "notes-link.md").is_symlink()
    manifest = json.loads(
        (res.plugin_dir / ".pact-antigravity.json").read_text(encoding="utf-8")
    )
    assert manifest["installed"] is False

    # R8-S1: doctor treats the cleanly uninstalled stub as installed=False with 0 errors and an informational note.
    code_doc = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc = json.loads(capsys.readouterr().out)
    assert code_doc == 0, doc["errors"]
    assert doc["errors"] == []
    assert doc["antigravity_plugin"]["installed"] is False
    assert doc["antigravity_plugin"]["skill_symlinks"] == []
    assert any(
        "uninstalled" in n.lower() and "preserved" in n.lower()
        for n in doc["antigravity_plugin"]["notes"]
    ), doc["antigravity_plugin"]["notes"]

    # Safety control: if an active plugin file (plugin.json) still exists alongside installed: false,
    # doctor does NOT mask the broken partial install and reports missing hooks/config errors (exit 1).
    (res.plugin_dir / "plugin.json").write_text('{"name": "pact"}\n', encoding="utf-8")
    code_partial = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_partial = json.loads(capsys.readouterr().out)
    assert code_partial == 1, doc_partial
    assert doc_partial["antigravity_plugin"]["installed"] is True
    assert any(
        err.startswith("antigravity_hooks_missing:") for err in doc_partial["errors"]
    ), doc_partial["errors"]


def test_doctor_antigravity_r9_b2_unhashable_config_values_emit_valid_json(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    _isolate_antigravity_env: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R9-B2: list/dict in mode, defaultRole, or gates produce valid JSON with antigravity_config_invalid (no TypeError)."""
    home, agy_config, state = _isolate_antigravity_env
    plugin = _plugin_root()
    res = install_antigravity(
        plugin,
        scope="global",
        antigravity_home=agy_config,
        state_root=state,
        include_mcp=False,
        home=home,
        env=os.environ,
    )
    cfg_path = res.plugin_dir / "pact-config.json"
    orig_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))

    mutated_payloads: list[tuple[str, dict[str, Any]]] = [
        ("mode_list", {**orig_cfg, "mode": ["shadow"]}),
        ("mode_dict", {**orig_cfg, "mode": {"level": "shadow"}}),
        ("default_role_list", {**orig_cfg, "defaultRole": ["lead"]}),
        ("default_role_dict", {**orig_cfg, "defaultRole": {"role": "lead"}}),
        ("gates_mode_list", {**orig_cfg, "gates": {"git_commit_check": ["enforce"]}}),
        ("gates_mode_dict", {**orig_cfg, "gates": {"git_commit_check": {"mode": "enforce"}}}),
    ]
    for label, mutated in mutated_payloads:
        cfg_path.write_text(json.dumps(mutated, indent=2) + "\n", encoding="utf-8")
        code = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        captured = capsys.readouterr()
        assert code == 1, (label, captured.out, captured.err)
        doc = json.loads(captured.out)
        assert any(
            err.startswith("antigravity_config_invalid:") for err in doc["errors"]
        ), (label, doc["errors"])


def test_doctor_antigravity_r10_s2_invalid_config_preserves_valid_state_root_and_mcp_probe(
    tmp_path: Path,
    _isolate_antigravity_env: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R10-S2: unrelated invalid keys in pact-config.json still preserve a valid stateRoot so doctor avoids spurious mcp_state_root_mismatch and keeps live MCP probing."""
    home, agy_config, _default_state = _isolate_antigravity_env
    plugin = _plugin_root()
    pinned_state = tmp_path / "pinned-r10-s2-state"
    pinned_state.mkdir()

    res = install_antigravity(
        plugin,
        scope="global",
        antigravity_home=agy_config,
        state_root=pinned_state,
        include_mcp=True,
        home=home,
        env=os.environ,
    )
    cfg_path = res.plugin_dir / "pact-config.json"
    mcp_path = res.plugin_dir / "mcp_config.json"
    orig_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    orig_mcp = json.loads(mcp_path.read_text(encoding="utf-8"))

    # Mutate unrelated keys while keeping stateRoot valid and matching mcp_config.json.
    unrelated_mutations: tuple[tuple[str, dict[str, Any]], ...] = (
        ("bogus_mode", {**orig_cfg, "mode": "bogus"}),
        ("bogus_role", {**orig_cfg, "defaultRole": "superuser"}),
        ("bogus_gate_mode", {**orig_cfg, "gates": {"git_commit_check": "bogus"}}),
    )
    for label, mutated in unrelated_mutations:
        cfg_path.write_text(json.dumps(mutated, indent=2) + "\n", encoding="utf-8")
        code = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        captured = capsys.readouterr()
        assert code == 1, (label, captured.out, captured.err)
        doc = json.loads(captured.out)
        assert any(
            err.startswith("antigravity_config_invalid:") for err in doc["errors"]
        ), (label, doc["errors"])
        assert not any(
            err.startswith("antigravity_mcp_state_root_mismatch:")
            for err in doc["errors"]
        ), (label, doc["errors"])
        assert not any(
            warn.startswith("antigravity_mcp_state_root_mismatch:")
            for warn in doc["warnings"]
        ), (label, doc["warnings"])
        plugin_payload = doc["antigravity_plugin"]
        assert plugin_payload["profile_settings"] is None, label
        assert plugin_payload["config_state_root"] == str(pinned_state), label
        assert plugin_payload["effective_state_root"] == str(pinned_state), label
        assert plugin_payload["mcp_probe"] is not None, (label, doc["errors"])
        assert plugin_payload["mcp_probe"]["ok"] is True, (label, plugin_payload["mcp_probe"])
        assert len(plugin_payload["mcp_probe"]["tools"]) == 19, label

    # Safety control: when mcp_config.json --state-root genuinely diverges from
    # pinned_state alongside bogus mode, doctor STILL reports BOTH errors and blocks the probe.
    divergent_state = tmp_path / "divergent-r10-s2-state"
    divergent_state.mkdir()
    tampered_mcp = copy.deepcopy(orig_mcp)
    mcp_args = list(tampered_mcp["mcpServers"]["pact"]["args"])
    sr_idx = mcp_args.index("--state-root")
    mcp_args[sr_idx + 1] = str(divergent_state)
    tampered_mcp["mcpServers"]["pact"]["args"] = mcp_args
    mcp_path.write_text(json.dumps(tampered_mcp, indent=2) + "\n", encoding="utf-8")
    cfg_path.write_text(
        json.dumps({**orig_cfg, "mode": "bogus"}, indent=2) + "\n", encoding="utf-8"
    )
    code_div = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_div = json.loads(capsys.readouterr().out)
    assert code_div == 1
    assert any(
        err.startswith("antigravity_config_invalid:") for err in doc_div["errors"]
    ), doc_div["errors"]
    assert any(
        err.startswith("antigravity_mcp_state_root_mismatch:") for err in doc_div["errors"]
    ), doc_div["errors"]
    assert doc_div["antigravity_plugin"]["mcp_probe"] is None


def test_doctor_antigravity_r11_n1_rejects_empty_and_whitespace_state_root_without_default_fallback(
    _isolate_antigravity_env: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R11-N1: `pact doctor --adapter antigravity --state-root ""` fails with valid JSON and an explicit error without silently inspecting default PACT_HOME."""
    home, agy_config, default_state = _isolate_antigravity_env
    plugin = _plugin_root()
    install_antigravity(
        plugin,
        scope="global",
        antigravity_home=agy_config,
        state_root=default_state,
        include_mcp=False,
        home=home,
        env=os.environ,
    )

    for label, bad_state in (("empty", ""), ("whitespace", "   ")):
        rc_json = cli.main(
            ["doctor", "--adapter", "antigravity", "--state-root", bad_state, "--json"]
        )
        cap_json = capsys.readouterr()
        assert rc_json == cli.EXIT_PROBLEM, (label, cap_json)
        doc = json.loads(cap_json.out)
        assert any(
            err.startswith("invalid_state_root:") for err in doc["errors"]
        ), (label, doc["errors"])
        assert doc["state_root"]["source"] == "--state-root", (label, doc["state_root"])
        assert str(default_state) not in doc["state_root"]["path"], (label, doc["state_root"])
        assert doc["antigravity_plugin"] is None, label

        rc_text = cli.main(["doctor", "--adapter", "antigravity", "--state-root", bad_state])
        cap_text = capsys.readouterr()
        assert rc_text == cli.EXIT_PROBLEM, (label, cap_text)
        assert "invalid_state_root:" in cap_text.err, (label, cap_text.err)
        assert str(default_state) not in cap_text.out, (label, cap_text.out)


def test_doctor_antigravity_r12_b2_refuses_symlinked_and_invalid_config_dir_without_mcp_spawn_or_json_crash(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    _isolate_antigravity_env: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R12-B2: doctor refuses symlinked ANTIGRAVITY_CONFIG_DIR without spawning MCP, and emits valid JSON on invalid ANTIGRAVITY_CONFIG_DIR."""
    home, _default_agy, state = _isolate_antigravity_env
    plugin = _plugin_root()

    # Install a real global plugin with MCP enabled into outside_agy.
    outside_agy = tmp_path / "outside-agy"
    outside_agy.mkdir()
    install_antigravity(
        plugin,
        scope="global",
        antigravity_home=outside_agy,
        state_root=state,
        include_mcp=True,
        home=home,
        env=os.environ,
    )

    sym_agy = tmp_path / "sym-agy"
    sym_agy.symlink_to(outside_agy, target_is_directory=True)
    padded_cwd = tmp_path / "padded-cwd"
    padded_cwd.mkdir()
    (padded_cwd / " link-agy").symlink_to(outside_agy, target_is_directory=True)
    (padded_cwd / "link-agy ").symlink_to(outside_agy, target_is_directory=True)
    file_agy = tmp_path / "file-agy"
    file_agy.write_text("not a dir\n", encoding="utf-8")

    probe_calls: list[tuple[object, ...]] = []

    def _forbid_mcp_probe(*args: object, **kwargs: object) -> dict[str, object]:
        probe_calls.append(args)
        raise AssertionError("MCP probe must not spawn for symlinked/invalid ANTIGRAVITY_CONFIG_DIR")

    monkeypatch.setattr(cli, "_probe_antigravity_mcp_server", _forbid_mcp_probe)
    monkeypatch.chdir(padded_cwd)

    # (a) Direct symlink and trailing-ASCII-space symlink on ANTIGRAVITY_CONFIG_DIR fail closed without spawning MCP.
    for label, env_val, expected_prefix in (
        ("direct_symlink", str(sym_agy), "antigravity_home_symlink:"),
        ("padded_symlink", "link-agy ", "antigravity_home_symlink:"),
        ("not_a_dir", str(file_agy), "antigravity_home_not_dir:"),
    ):
        with monkeypatch.context() as mp_env:
            mp_env.setenv("ANTIGRAVITY_CONFIG_DIR", env_val)
            rc = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        captured = capsys.readouterr()
        assert rc == cli.EXIT_PROBLEM, (label, captured)
        doc = json.loads(captured.out)
        assert doc["antigravity_plugin"]["installed"] is False, label
        assert doc["antigravity_plugin"]["mcp_probe"] is None, label
        assert any(
            err.startswith(expected_prefix) for err in doc["errors"]
        ), (label, doc["errors"])
        assert probe_calls == [], label

    # (b) Invalid ANTIGRAVITY_CONFIG_DIR ('..' traversal, newline control char, leading whitespace,
    #     pure NBSP) must emit valid non-empty JSON on stdout at exit 1 (never crash out of --json mode).
    for label, bad_env in (
        ("parent_traversal", "/tmp/a/../b"),
        ("newline_control", "/tmp/a\nb"),
        ("leading_whitespace", " link-agy"),
        ("pure_nbsp", "\u00a0"),
    ):
        with monkeypatch.context() as mp_bad:
            mp_bad.setenv("ANTIGRAVITY_CONFIG_DIR", bad_env)
            rc_bad = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        cap_bad = capsys.readouterr()
        assert rc_bad == cli.EXIT_PROBLEM, (label, cap_bad)
        assert cap_bad.out.strip(), (label, cap_bad.err)
        doc_bad = json.loads(cap_bad.out)
        assert doc_bad["antigravity_plugin"]["installed"] is False, label
        assert doc_bad["antigravity_plugin"]["mcp_probe"] is None, label
        assert any(
            err.startswith("antigravity_home_invalid:") for err in doc_bad["errors"]
        ), (label, doc_bad["errors"])
        assert probe_calls == [], label


def test_r42_c_s2_evaluate_matrix_rejects_unsupported_tool_claims(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R42-C-S2: evaluate_matrix() and `pact doctor --adapter antigravity` reject unsupported-tool enforce/unblocked claims while allowing partial matchers."""
    root = _harness_root()
    plugin = _plugin_root()
    inventory = coverage.read_antigravity_inventory()
    matrix = gates.load_matrix(gates.harness_matrix_path(root, "antigravity"))
    registry = HookRegistry.from_plugin_root(plugin)
    unsupported_events = [item.manifest for item in inventory.unsupported]
    unsupported_tools = [item.tool for item in inventory.unsupported_tools]
    emitted_kinds = [item.kind for item in inventory.emitted]
    emitted_hooks = {item.kind: item.dsh_hook for item in inventory.emitted}

    assert "TaskUpdate" in unsupported_tools

    # (a) Mutating handoff_ordering_gate (matcher: "TaskUpdate") to enforce/proven/eligible fails.
    forged_enforce = copy.deepcopy(matrix.to_dict())
    for row in forged_enforce["rows"]:  # type: ignore[index]
        if row["gate"] == "handoff_ordering_gate":
            row["mode"] = "enforce"
            row["parity"] = "proven"
            row["witness"] = ["fake-witness"]
            row["promotion"] = {"eligible": True, "blockedBy": []}
    forged_enforce_matrix = gates.matrix_from_dict(forged_enforce)
    enforce_report = gates.evaluate_matrix(
        forged_enforce_matrix,
        registry=registry,
        emitted_kinds=emitted_kinds,
        emitted_hooks=emitted_hooks,
        adapter_id="antigravity",
        unsupported_events=unsupported_events,
        unsupported_tools=unsupported_tools,
    )
    assert "gate_unsupported_tool_claimed: handoff_ordering_gate" in enforce_report.failures

    # (b) Mutating handoff_ordering_gate to shadow/absent (unblocked) also fails,
    # including anchored multi-tool matchers where every alternative is unsupported.
    for matcher_override, check_registry in (
        ("TaskUpdate", registry),
        ("^(TaskCreate|TaskUpdate)$", None),
    ):
        forged_absent = copy.deepcopy(matrix.to_dict())
        for row in forged_absent["rows"]:  # type: ignore[index]
            if row["gate"] == "handoff_ordering_gate":
                row["matcher"] = matcher_override
                row["mode"] = "shadow"
                row["parity"] = "absent"
        absent_report = gates.evaluate_matrix(
            gates.matrix_from_dict(forged_absent),
            registry=check_registry,
            emitted_kinds=emitted_kinds,
            emitted_hooks=emitted_hooks,
            adapter_id="antigravity",
            unsupported_events=unsupported_events,
            unsupported_tools=unsupported_tools,
        )
        assert (
            "gate_unsupported_tool_claimed: handoff_ordering_gate" in absent_report.failures
        ), (matcher_override, absent_report.failures)

    # (c) Partial matcher "Bash|TaskUpdate" (Bash IS supported) must NOT be falsely flagged.
    partial_matcher = copy.deepcopy(matrix.to_dict())
    for row in partial_matcher["rows"]:  # type: ignore[index]
        if row["gate"] == "handoff_ordering_gate":
            row["matcher"] = "Bash|TaskUpdate"
            row["mode"] = "shadow"
            row["parity"] = "absent"
    partial_report = gates.evaluate_matrix(
        gates.matrix_from_dict(partial_matcher),
        registry=None,
        emitted_kinds=emitted_kinds,
        emitted_hooks=emitted_hooks,
        adapter_id="antigravity",
        unsupported_events=unsupported_events,
        unsupported_tools=unsupported_tools,
    )
    assert not any(
        err.startswith("gate_unsupported_tool_claimed:") for err in partial_report.failures
    ), partial_report.failures

    # (d) Live `pact doctor --adapter antigravity --json` enforces unsupported_tools end-to-end.
    home = tmp_path / "home-r42-s2"
    state = tmp_path / "state-r42-s2"
    agy_cfg = tmp_path / "agy-r42-s2"
    for directory in (home, state, agy_cfg):
        directory.mkdir()
    with monkeypatch.context() as mp_doc:
        for var in list(os.environ):
            if var == "PACT_GH":
                continue
            if var.startswith(("AGY_", "ANTIGRAVITY_", "DSH_", "CLAUDE_", "KIMI_", "PACT_")):
                mp_doc.delenv(var, raising=False)
        mp_doc.setenv("HOME", str(home))
        mp_doc.setenv("PACT_HOME", str(state))
        mp_doc.setenv("ANTIGRAVITY_CONFIG_DIR", str(agy_cfg))
        mp_doc.setattr(gates, "load_matrix", lambda _path: forged_enforce_matrix)
        rc = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        captured = capsys.readouterr()
    assert rc == cli.EXIT_PROBLEM, captured
    doc = json.loads(captured.out)
    assert "gate_unsupported_tool_claimed: handoff_ordering_gate" in doc["errors"], doc["errors"]


def test_r46_c_s2_c_n2_parity_matrix_live_coverage_drift_and_antigravity_emitter_diagnostic(
    tmp_path: Path,
) -> None:
    """R46-C-S2 & R46-C-N2: parity validator rejects drifted event.supported and registration.status against live coverage; gates.py cites adapters/antigravity.py rather than captured fixtures."""
    root = _harness_root()
    plugin = _plugin_root()
    registry = HookRegistry.from_plugin_root(plugin)

    # (a) R46-C-S2: tampered events[*].supported and registrations[*].status fail loudly.
    fake_root = tmp_path / "harness-r46-s2"
    (fake_root / "docs" / "conformance").mkdir(parents=True)
    (fake_root / "harness").mkdir(parents=True)
    (fake_root / "harness" / "pact-pin.json").write_text(
        (root / "harness" / "pact-pin.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    parity_src = json.loads(
        (root / "docs" / "conformance" / "antigravity-parity-matrix.json").read_text(
            encoding="utf-8"
        )
    )
    parity_dst = fake_root / "docs" / "conformance" / "antigravity-parity-matrix.json"
    parity_dst.write_text(json.dumps(parity_src, indent=2) + "\n", encoding="utf-8")
    _, clean_errs = cli._validate_antigravity_parity_matrix(fake_root, registry=registry)
    assert clean_errs == [], clean_errs

    mutations: list[tuple[str, str, object]] = []
    # 1) events[SessionEnd].supported = True
    m1 = copy.deepcopy(parity_src)
    for row in m1["events"]:
        if row["event"] == "SessionEnd":
            row["supported"] = True
    mutations.append(("event_session_end_supported", "SessionEnd", m1))

    # 2) events[PreToolUse].supported = False
    m2 = copy.deepcopy(parity_src)
    for row in m2["events"]:
        if row["event"] == "PreToolUse":
            row["supported"] = False
    mutations.append(("event_pre_tool_use_unsupported", "PreToolUse", m2))

    # 3) registrations[SessionEnd].status = "reachable"
    m3 = copy.deepcopy(parity_src)
    for row in m3["registrations"]:
        if row["event"] == "SessionEnd":
            row["status"] = "reachable"
    mutations.append(("reg_session_end_reachable", "SessionEnd:session_end", m3))

    # 4) registrations[PreToolUse:handoff_ordering_gate].status = "reachable"
    m4 = copy.deepcopy(parity_src)
    for row in m4["registrations"]:
        if row["hook"] == "handoff_ordering_gate":
            row["status"] = "reachable"
    mutations.append(("reg_handoff_ordering_reachable", "handoff_ordering_gate", m4))

    for label, needle, mutated in mutations:
        parity_dst.write_text(json.dumps(mutated, indent=2) + "\n", encoding="utf-8")
        _, errs = cli._validate_antigravity_parity_matrix(fake_root, registry=registry)
        assert any(
            err.startswith("parity_matrix_invalid:") and needle in err for err in errs
        ), (label, errs)

    # (b) R46-C-N2: gate_emitter_unwitnessed cites adapters/antigravity.py (never "captured fixtures")
    #     for Antigravity while leaving DSH and Kimi diagnostics intact.
    matrix = gates.load_matrix(gates.harness_matrix_path(root, "antigravity"))
    ag_report = gates.evaluate_matrix(
        matrix,
        registry=registry,
        emitted_kinds=["session.start"],  # deliberately omit tool.pre so git_commit_check triggers
        adapter_id="antigravity",
    )
    ag_unwitnessed = [
        err for err in ag_report.failures if err.startswith("gate_emitter_unwitnessed:")
    ]
    assert ag_unwitnessed, ag_report.failures
    assert all(
        "python/src/pact_harness/adapters/antigravity.py" in err
        and "EMITTED_EVENTS/UNSUPPORTED_EVENTS" in err
        and "captured fixtures" not in err
        for err in ag_unwitnessed
    ), ag_unwitnessed

    dsh_report = gates.evaluate_matrix(
        matrix,
        registry=registry,
        emitted_kinds=["session.start"],
        adapter_id="dsh",
    )
    dsh_unwitnessed = [
        err for err in dsh_report.failures if err.startswith("gate_emitter_unwitnessed:")
    ]
    assert dsh_unwitnessed and all(
        "adapters/dsh/lib/events.js" in err for err in dsh_unwitnessed
    ), dsh_unwitnessed

    kimi_report = gates.evaluate_matrix(
        matrix,
        registry=registry,
        emitted_kinds=["session.start"],
        adapter_id="kimi-code",
    )
    kimi_unwitnessed = [
        err for err in kimi_report.failures if err.startswith("gate_emitter_unwitnessed:")
    ]
    assert kimi_unwitnessed and all(
        "the kimi-code host bridge and captured fixtures" in err for err in kimi_unwitnessed
    ), kimi_unwitnessed


def test_r47_s2_doctor_reports_corrupt_hooks_json_without_unhandled_traceback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R47-S2: corrupt PACT_PLUGIN_ROOT hooks/hooks.json fails doctor cleanly with structured JSON parity_matrix_invalid coverage diagnostic and zero traceback."""
    home = tmp_path / "home-r47-s2"
    state = tmp_path / "state-r47-s2"
    agy_cfg = tmp_path / "agy-r47-s2"
    corrupt_plugin = tmp_path / "corrupt-plugin-r47-s2"
    for directory in (home, state, agy_cfg, corrupt_plugin / "hooks"):
        directory.mkdir(parents=True)
    (corrupt_plugin / "hooks" / "hooks.json").write_text("{not valid json\n", encoding="utf-8")

    with monkeypatch.context() as mp_doc:
        for var in list(os.environ):
            if var == "PACT_GH":
                continue
            if var.startswith(("AGY_", "ANTIGRAVITY_", "DSH_", "CLAUDE_", "KIMI_", "PACT_")):
                mp_doc.delenv(var, raising=False)
        mp_doc.setenv("HOME", str(home))
        mp_doc.setenv("PACT_HOME", str(state))
        mp_doc.setenv("ANTIGRAVITY_CONFIG_DIR", str(agy_cfg))
        mp_doc.setenv("PACT_PLUGIN_ROOT", str(corrupt_plugin))
        rc = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        captured = capsys.readouterr()

    assert rc == cli.EXIT_PROBLEM, captured
    assert "Traceback" not in captured.err
    doc = json.loads(captured.out)
    assert any(
        err.startswith("parity_matrix_invalid: cannot compute live registration coverage:")
        for err in doc["errors"]
    ), doc["errors"]


def test_r48_s1_corrupt_hooks_json_variants_raise_registry_error_and_keep_doctor_json_clean(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R48-S1: invalid UTF-8, RecursionError, >4300-digit int, overflow/non-finite timeouts, NUL command paths, and ELOOP symlinks normalize to RegistryError and keep doctor JSON clean."""
    from pact_harness.runtime.registry import RegistryError

    home = tmp_path / "home-r48-s1"
    state = tmp_path / "state-r48-s1"
    agy_cfg = tmp_path / "agy-r48-s1"
    for directory in (home, state, agy_cfg):
        directory.mkdir(parents=True)

    # Prepare a symlink-loop plugin directory (ELOOP on resolve()).
    eloop_plugin = tmp_path / "plugin-eloop"
    (eloop_plugin / "hooks").mkdir(parents=True)
    loop_a = eloop_plugin / "hooks" / "loop_a.py"
    loop_b = eloop_plugin / "hooks" / "loop_b.py"
    loop_a.symlink_to(loop_b)
    loop_b.symlink_to(loop_a)
    (eloop_plugin / "hooks" / "hooks.json").write_text(
        json.dumps(
            {
                "hooks": {
                    "PreToolUse": [
                        {
                            "hooks": [
                                {
                                    "command": 'python3 "${CLAUDE_PLUGIN_ROOT}/hooks/loop_a.py"',
                                }
                            ]
                        }
                    ]
                }
            }
        )
        + "\n",
        encoding="utf-8",
    )

    def _timeout_payload(raw_timeout_literal: str) -> bytes:
        return (
            '{"hooks": {"PreToolUse": [{"hooks": ['
            '{"command": "python3 \\"${CLAUDE_PLUGIN_ROOT}/hooks/a.py\\"", '
            f'"timeout": {raw_timeout_literal}'
            "}]}]}}\n"
        ).encode("utf-8")

    payload_cases: list[tuple[str, bytes]] = [
        ("invalid_utf8", b"\xff\xfe\xfd\x80"),
        ("deep_recursion", ("[" * 12000 + "]" * 12000).encode("utf-8")),
        ("huge_int_str_digits", _timeout_payload("9" * 5000)),
        ("timeout_float_overflow", _timeout_payload("1" + ("0" * 400))),
        ("timeout_nan", _timeout_payload("NaN")),
        ("timeout_pos_inf", _timeout_payload("Infinity")),
        ("timeout_neg_inf", _timeout_payload("-Infinity")),
        (
            "embedded_nul_path",
            (
                '{"hooks": {"PreToolUse": [{"hooks": ['
                '{"command": "python3 \\"${CLAUDE_PLUGIN_ROOT}/hooks/a\\u0000b.py\\""}'
                "]}]}}\n"
            ).encode("utf-8"),
        ),
    ]

    cases: list[tuple[str, Path]] = []
    for label, raw_bytes in payload_cases:
        plugin_dir = tmp_path / f"plugin-{label}"
        (plugin_dir / "hooks").mkdir(parents=True)
        (plugin_dir / "hooks" / "hooks.json").write_bytes(raw_bytes)
        cases.append((label, plugin_dir))
    cases.append(("symlink_eloop", eloop_plugin))

    for label, case_plugin in cases:
        with pytest.raises(RegistryError) as exc_info:
            HookRegistry.from_plugin_root(case_plugin)
        if label == "deep_recursion":
            # R109-TEST-S2: Python 3.12 hits json.loads RecursionError ("hook registry unreadable:");
            # Python 3.14's C-stack JSON decoder may parse 12k arrays and fail root-object validation
            # ("hook registry has no hooks object:"). Also assert RecursionError handling deterministically.
            assert (
                "hook registry unreadable:" in str(exc_info.value)
                or "hook registry has no hooks object:" in str(exc_info.value)
            ), str(exc_info.value)
            from pact_harness.runtime import registry as registry_mod

            with monkeypatch.context() as mp_rec_json:
                mp_rec_json.setattr(
                    registry_mod.json,
                    "loads",
                    lambda _raw: (_ for _ in ()).throw(
                        RecursionError("maximum recursion depth exceeded")
                    ),
                )
                with pytest.raises(RegistryError, match="hook registry unreadable:"):
                    HookRegistry.from_plugin_root(case_plugin)

        with monkeypatch.context() as mp_doc:
            for var in list(os.environ):
                if var == "PACT_GH":
                    continue
                if var.startswith(("AGY_", "ANTIGRAVITY_", "DSH_", "CLAUDE_", "KIMI_", "PACT_")):
                    mp_doc.delenv(var, raising=False)
            mp_doc.setenv("HOME", str(home))
            mp_doc.setenv("PACT_HOME", str(state))
            mp_doc.setenv("ANTIGRAVITY_CONFIG_DIR", str(agy_cfg))
            mp_doc.setenv("PACT_PLUGIN_ROOT", str(case_plugin))
            rc = cli.main(["doctor", "--adapter", "antigravity", "--json"])
            captured = capsys.readouterr()

        assert rc == cli.EXIT_PROBLEM, (label, captured)
        assert "Traceback" not in captured.err, (label, captured.err)
        doc = json.loads(captured.out)
        assert any(
            err.startswith("parity_matrix_invalid: cannot compute live registration coverage:")
            for err in doc["errors"]
        ), (label, doc["errors"])
