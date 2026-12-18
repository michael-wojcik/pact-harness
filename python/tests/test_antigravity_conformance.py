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
import json
import os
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


def _isolate_antigravity_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> tuple[Path, Path, Path]:
    home = tmp_path / "home"
    agy_config = tmp_path / "agy-config"
    state = tmp_path / "pact-home"
    for directory in (home, agy_config, state):
        directory.mkdir(parents=True, exist_ok=True)
    for var in (
        "ANTIGRAVITY_APP_DATA_DIR",
        "ANTIGRAVITY_CONVERSATION_ID",
        "ANTIGRAVITY_AGENT",
        "ANTIGRAVITY_PLUGIN_ROOT",
        "ANTIGRAVITY_SESSION_ID",
        "AGY_SESSION_ID",
        "DSH_HOME",
        "DSH_PROFILE",
        "DSH_SESSION_ID",
        "KIMI_CODE_HOME",
        "KIMI_PLUGIN_ROOT",
        "CLAUDE_CONFIG_DIR",
        "CLAUDE_PLUGIN_ROOT",
        "PACT_ADAPTER",
        "PACT_DEV_LINK",
        "PACT_PLUGIN_ROOT",
        "PACT_TEST_MEMORY_DIR",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ANTIGRAVITY_CONFIG_DIR", str(agy_config))
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setenv("PACT_GH", str(tmp_path / "missing-gh"))
    monkeypatch.setenv("PACT_ANTIGRAVITY_WARM", "0")
    return home, agy_config, state


def test_antigravity_inventory_exposes_hooks_and_18_live_native_tools() -> None:
    inventory = coverage.read_antigravity_inventory()
    assert len(inventory.emitted) == 7
    assert len(inventory.unsupported) == 7
    assert len(inventory.unsupported_tools) == 2
    assert inventory.native_tools == LIVE_NATIVE_TOOLS
    assert len(inventory.native_tools) == 18
    for item in inventory.emitted:
        assert item.dsh_hook == item.host_hook
        assert item.dsh_hook in {
            "SessionStart",
            "PreInvocation",
            "PreToolUse",
            "PostToolUse",
            "Stop",
        }


def test_antigravity_gate_matrix_evaluates_clean_against_registry_and_default_config() -> None:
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
    assert report.declared == 49
    assert report.observed == 19
    assert report.unverified == 0

    rows = payload["tools"]
    assert sum(1 for row in rows if row["availability"] == "live") == 18
    assert sum(1 for row in rows if row["availability"] == "packaged") == 12
    assert sum(1 for row in rows if row["availability"] == "bridge") == 19
    assert set(payload["snapshot"]["tools"]) == LIVE_NATIVE_TOOLS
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
    )
    assert "gate_unsupported_event_claimed: validate_handoff" in unsupported_report.failures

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
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Doctor validates installed plugin health, 0 skill symlinks, live MCP tools, and drift."""
    home, agy_config, state = _isolate_antigravity_env(monkeypatch, tmp_path)
    plugin = _plugin_root()

    # Fresh uninstalled checkout: installed=False cleanly, exit 0, full conformance blocks.
    code_uninstalled = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc_uninstalled = json.loads(capsys.readouterr().out)
    assert code_uninstalled == 0, doc_uninstalled["errors"]
    assert doc_uninstalled["errors"] == []
    assert doc_uninstalled["antigravity_plugin"]["installed"] is False
    assert len(doc_uninstalled["gates"]["rows"]) == 13
    assert doc_uninstalled["gates"]["enforced"] == ["git_commit_check"]
    assert doc_uninstalled["tool_catalog"]["summary"]["declared"] == 49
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
