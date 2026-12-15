"""W-DOCS-2 (G-23/G-24): bind the docs' claims to the files they describe.

The design promised a link/claim check for the docs reconciliation, but until
now nothing read docs/progress.md or docs/latency.md: the pin could move, a
corpus baseline could be renamed, or the Phase-E/L4 declarations could be
deleted, and every test would stay green while the pages lied. These bindings are
deliberately narrow. Each claim is an exact phrase (whitespace-normalised) on the
page, and where a page names a file the file must exist and agree with the claim
- so removing a claim or moving the thing it names is red, not silent.

Not a style check: the pages may be rewritten freely as long as the claims and
the files they point at stay true.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from typing import Iterable

import pytest

from pact_harness import paths
from pact_harness.adapters.registry import get_adapter
from pact_harness.runtime.registry import HookRegistry
from pact_harness.vendor import load_pin


def harness_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    return root


def _normalise(text: str) -> str:
    """Collapse whitespace so a claim is not defeated by a reflowed paragraph."""
    return re.sub(r"\s+", " ", text).strip()


def _missing(text: str, claims: Iterable[str]) -> list[str]:
    """The claims absent from the page (empty list = every claim is present)."""
    flat = _normalise(text)
    return [claim for claim in claims if _normalise(claim) not in flat]


def _page(relative: str) -> str:
    return (harness_root() / relative).read_text(encoding="utf-8")


def _plain(text: str) -> str:
    """Normalise for a claim that must not depend on backtick styling."""
    return _normalise(text).replace("`", "")


def _raw_native_agent_calls(path: Path) -> list[dict[str, str | None]]:
    calls: dict[str, dict] = {}
    order: list[str] = []
    results: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        value = json.loads(line)
        update = value.get("params", {}).get("update", {})
        kind = update.get("sessionUpdate")
        call_id = update.get("toolCallId")
        if kind == "tool_call" and update.get("title") == "Agent":
            calls[call_id] = json.loads(update["content"][0]["content"]["text"])
            order.append(call_id)
        elif kind == "tool_call_update" and call_id in calls:
            if isinstance(update.get("rawInput"), dict):
                calls[call_id].update(update["rawInput"])
            raw = update.get("rawOutput")
            if update.get("status") == "completed" and isinstance(raw, str):
                match = re.search(r"^agent_id:\s*(agent-[0-9]+)", raw, re.MULTILINE)
                if match:
                    results[call_id] = match.group(1)
    assert set(order) == set(results), (path, order, results)
    return [
        {
            "description": calls[call_id]["description"],
            "resume": calls[call_id].get("resume"),
            "agentId": results[call_id],
        }
        for call_id in order
    ]


def _assert_kimi_parity_inventory(root: Path) -> None:
    matrix = json.loads(
        (root / "docs" / "conformance" / "kimi-code-parity-matrix.json").read_text(
            encoding="utf-8"
        )
    )
    upstream = matrix["upstream"]
    assert matrix["adapter"] == "kimi-code"
    assert matrix["tier"] == get_adapter("kimi-code").capabilities.tier.value
    pin = load_pin(root)
    assert upstream["version"] == pin.pact_version
    assert upstream["commit"] == pin.commit
    plugin = paths.resolve_plugin_root(env={}, harness_root=root)
    assert plugin is not None and plugin.is_dir()
    registry = HookRegistry.from_plugin_root(plugin)
    assert upstream["events"] == len(registry.events) == len(matrix["events"]) == 13
    assert upstream["registrations"] == len(registry.registrations) == len(matrix["registrations"]) == 35
    assert upstream["registeredModules"] == len(registry.modules()) == len(matrix["modules"]) == 29
    assert upstream["asyncRegistrations"] == sum(
        registration.async_ for registration in registry.registrations
    ) == sum(row["async"] for row in matrix["registrations"]) == 4
    actual_registrations = Counter(
        (item.event, item.hook, item.matcher, item.async_)
        for item in registry.registrations
    )
    matrix_registrations = Counter(
        (row["event"], row["hook"], row["matcher"], row["async"])
        for row in matrix["registrations"]
    )
    assert matrix_registrations == actual_registrations
    assert {row["module"] for row in matrix["modules"]} == set(registry.modules())
    host = root / "adapters" / "kimi-code"
    assert (host / "hooks" / "hooks.json").is_file()
    for module in (
        [row["module"] for row in matrix["modules"]]
        + [row["module"] for row in matrix["unregisteredModules"]]
    ):
        assert (host / "hooks" / f"{module}.py").is_file(), module
    event_counts = Counter(item.event for item in registry.registrations)
    assert {row["event"]: row["registrations"] for row in matrix["events"]} == dict(event_counts)

    for kind, count, pattern in (
        ("agents", 13, "agents/*.md"),
        ("commands", 14, "commands/*.md"),
        ("skills", 21, "skills/*/SKILL.md"),
        ("protocols", 22, "protocols/*.md"),
    ):
        assert upstream[kind] == len(matrix[kind]) == count
        disk = {path.parent.name if kind == "skills" else path.stem for path in host.glob(pattern)}
        assert {row["name"] for row in matrix[kind]} == disk
    behavioral = [
        *host.glob("agents/*.md"),
        *host.glob("commands/*.md"),
        *host.glob("protocols/*.md"),
        *host.glob("skills/*/SKILL.md"),
    ]
    assert len(behavioral) == 70
    forbidden = (
        "TaskCreate", "TaskUpdate", "TaskList", "TaskGet", "SendMessage", "taskId",
        "TeamCreate", "TeamDelete", "two-call", "provisioned automatically",
        "platform-provisioned", "platform pre-creates", "platform provisions",
        "Agent resume does not work",
    )
    for path in behavioral:
        text = path.read_text(encoding="utf-8")
        assert "## Kimi Code execution contract" in text, path
        for phrase in forbidden:
            assert phrase not in text, (path, phrase)
    orchestrator = (host / "agents" / "pact-orchestrator.md").read_text(encoding="utf-8")
    bootstrap = (host / "commands" / "bootstrap.md").read_text(encoding="utf-8")
    peer_review = (host / "commands" / "peer-review.md").read_text(encoding="utf-8")
    assert "pact_team_create" in bootstrap
    assert "Durable board messages do not natively wake an idled Agent" in peer_review
    assert 'Agent(description="Cold re-check"' in peer_review
    assert "serially" in peer_review and "general-purpose" not in peer_review
    assert "Agent(description=..., prompt=..., resume=" in orchestrator
    for tool in (
        "pact_team_create", "pact_member_add", "pact_task_create", "pact_task_update",
        "pact_message_send", "pact_message_list", "pact_message_ack",
    ):
        assert tool in orchestrator, tool
    policies = matrix["policies"]
    for section in (
        "events", "registrations", "modules", "agents", "commands", "skills",
        "protocols", "workflows", "state", "mcp", "security",
    ):
        for row in matrix[section]:
            policy = policies[row["policy"]]
            assert policy["disposition"] != "blocked-dependency", row
            assert policy["mitigation"].strip(), row
            for witness in policy["witnesses"]:
                assert (root / witness).is_file(), (section, witness)
    assert matrix["openActionableGaps"] == []
    assert all(not row["status"].startswith("pending-") for row in matrix["workflows"])
    assets = matrix["adapterAssets"]
    assert assets["reviewedMarkdown"] == assets["reviewedMarkdownProvenance"]["integratedTree"] == 134
    assert assets["reviewedMarkdownProvenance"]["m14SourceTree"] == 129
    expected_routes = {"bootstrap", "orchestrate", "comPACT", "rePACT", "imPACT", "plan-mode", "peer-review", "pause", "refresh", "wrap-up"}
    assert set(assets["commandRoutes"]) == expected_routes
    receipt_document = json.loads(
        (root / "docs" / "conformance" / "kimi-code-workflow-receipts.json").read_text(encoding="utf-8")
    )
    assert "fresh native Agents" in receipt_document["crossSessionAgentReplayBoundary"]["disposition"]
    receipts = receipt_document["receipts"]
    by_workflow = {receipt["workflow"]: receipt for receipt in receipts}
    assert {"rePACT", "imPACT", "plan-mode", "pause", "refresh", "wrap-up"} <= by_workflow.keys()
    for workflow, receipt in by_workflow.items():
        assert receipt["returncode"] == 0, workflow
        assert receipt["promptStop"] == "end_turn", workflow
        assert receipt["postToolUseFailures"] == 0, workflow
        assert receipt["leftoverWorkers"] == [], workflow
        assert receipt["cleanCloseResponses"] >= 1, workflow
        assert receipt["providerStderrEmpty"] and receipt["driverStderrEmpty"], workflow
        assert f"pact-harness:{workflow}" in receipt["skillInvocations"], workflow
        assert receipt["nativeAgentCalls"], workflow
        assert receipt["mcpCalls"] > 0, workflow
        assert len(receipt["sha256"]["provider"]) == 64, workflow
        acp_path = Path(receipt["root"])
        if not acp_path.is_absolute():
            acp_path = root / acp_path
        acp_path = acp_path / "artifacts" / "acp-workflow.jsonl"
        assert acp_path.is_file(), (workflow, acp_path)
        assert hashlib.sha256(acp_path.read_bytes()).hexdigest() == receipt["sha256"]["acp"], workflow
        assert receipt["nativeAgentCalls"] == _raw_native_agent_calls(acp_path), workflow
    assert by_workflow["pause"]["resumeStop"] == "end_turn"
    assert by_workflow["pause"]["cleanCloseResponses"] == 2
    assert by_workflow["pause"]["resumeProviderActions"] > 0
    assert by_workflow["refresh"]["resumeStop"] == "end_turn"
    assert by_workflow["refresh"]["resumeProviderActions"] > 0
    assert by_workflow["refresh"]["hookCounts"].get("PreCompact", 0) >= 1
    assert by_workflow["refresh"]["hookCounts"].get("PostCompact", 0) >= 1
    assert by_workflow["plan-mode"]["planArtifact"]["bytes"] > 0
    assert "artifact_paths" in by_workflow["plan-mode"]["journalEventTypes"]
    assert "session_paused" in by_workflow["pause"]["journalEventTypes"]
    assert "session_refreshed" in by_workflow["refresh"]["journalEventTypes"]
    assert "session_end" in by_workflow["wrap-up"]["journalEventTypes"]
    assert by_workflow["wrap-up"]["cleanup"] == {"worktreeAbsent": True, "branchAbsent": True, "prState": "NONE"}


def test_workflow_receipts_have_no_credentials_or_host_local_paths() -> None:
    root = harness_root()
    sensitive_field = re.compile(
        r'(?i)(?:\\?")[^"\n]*(?:token|secret|password|credential|authorization|api_?key|private_key)[^"\n]*(?:\\?")\s*:'
    )
    credential_material = re.compile(
        r'Bearer\s+[A-Za-z0-9_.-]{8,}|sk-[A-Za-z0-9_-]+|ghp_[A-Za-z0-9]+|'
        r'github_pat_[A-Za-z0-9_]+|AIza[0-9A-Za-z_-]+|xox[baprs]-[A-Za-z0-9-]+|'
        r'BEGIN [A-Z ]*PRIVATE KEY'
    )
    host_local_path = re.compile(
        r'(?:/private)?/tmp(?:/|\b)|/Users(?:/|\b)|/home(?:/|\b)|'
        r'/var/folders(?:/|\b)|/opt/hostedtoolcache(?:/|\b)'
    )
    for path in sorted((root / "docs" / "conformance" / "kimi-code-workflow-receipts").rglob("*")):
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        assert not sensitive_field.search(text), path
        assert not credential_material.search(text), path
        assert not host_local_path.search(text), path
    readme = _page("README.md")
    assert "29 registered modules, 4 async" in _normalise(readme)
    assert "docs/platforms/kimi-code.md" in readme


#: Pin versions whose absorption has a release line, keyed by the release tag.
#: A pin bump is not a release: a version ABSENT here must not be described as
#: released, and a version PRESENT here must be. The release-close commit flips
#: this mapping and the page together, in the same commit.
RELEASED_PIN_VERSIONS: dict[str, str] = {
    "4.8.42": "v0.6.2",
    "4.9.1": "v0.8.0",
    "4.9.4": "v0.10.1",
}


#: Acceptance lanes progress.md names, and the script each name stands for.
LANE_SCRIPTS: dict[str, str] = {
    "orchestration lane": "tools/orchestration-lane.sh",
    "memory lane": "tools/memory-lane.sh",
    "state-contract": "tools/state-contract-lane.sh",
    "durability": "tools/durability-lane.sh",
    "lifecycle": "tools/lifecycle-lane.sh",
}


def test_the_progress_page_names_the_pin_of_record() -> None:
    pin = load_pin(harness_root())
    claims = [
        f"the pin now follows upstream's latest, {pin.pact_version}",
        f"the pin is now PACT v{pin.pact_version}",
    ]
    missing = _missing(_page("docs/progress.md"), claims)
    assert missing == [], f"progress.md no longer states the pin of record ({pin.pact_version})"


def test_every_corpus_baseline_named_in_progress_exists_and_follows_the_pin() -> None:
    # The page names the committed verdict baseline; the file must be there and
    # its version must be the pin's, or the claim points at nothing.
    pin = load_pin(harness_root())
    page = _page("docs/progress.md")
    referenced = re.findall(r"harness/corpus/pact-([0-9][0-9A-Za-z.\-]*)\.json", page)
    assert referenced, "progress.md names no corpus baseline"
    # The page may mention the baseline more than once; every mention must be
    # the pin's version, and at least one must exist.
    assert set(referenced) == {pin.pact_version}, (
        f"progress.md names corpus baseline(s) {referenced}, pin is {pin.pact_version}"
    )
    relative = f"harness/corpus/pact-{pin.pact_version}.json"
    corpus_path = harness_root() / relative
    assert corpus_path.is_file(), f"progress.md names {relative}, which does not exist"
    corpus = json.loads(corpus_path.read_text(encoding="utf-8"))
    assert corpus["pactVersion"] == pin.pact_version, (
        f"{relative} declares pactVersion {corpus.get('pactVersion')!r}, "
        f"pin is {pin.pact_version!r}"
    )
    assert corpus["pactCommit"] == pin.commit, (
        f"{relative} declares pactCommit {corpus.get('pactCommit')!r}, "
        f"pin is {pin.commit!r}"
    )


def test_the_upstream_parity_corpus_state_is_honest() -> None:
    # The verdict baseline follows the pin; the harvested upstream parity corpus
    # is a separate, older artifact. Today only the v4.8.38 harvest is committed
    # and the pin has no upstream corpus, so a new harvest (or a docs rewrite
    # that pretends otherwise) must update this honest-state assertion.
    root = harness_root()
    pin = load_pin(root)
    upstream = root / "harness" / "corpus" / "upstream"
    versions = sorted(path.name for path in upstream.glob("pact-*.json"))
    assert "pact-4.8.38.json" in versions
    assert not (upstream / f"pact-{pin.pact_version}.json").exists(), (
        f"an upstream corpus for PACT {pin.pact_version} now exists; "
        "update the docs claim and this honest-state assertion"
    )
    # The page must state the same honest state, not merely be silent about it.
    page = _normalise(_page("docs/progress.md"))
    claims = [
        "upstream parity corpus is a CI/recorder artifact not committed for this pin",
        f"`harness/corpus/upstream/` has no `pact-{pin.pact_version}.json`",
        # G-53 is DONE (PR #23): the real cause of the absent current-pin
        # parity corpus is the unset optional PACT_UPSTREAM_REPO during sync.
        "G-53 (DONE, PR #23) already harvests the upstream parity corpus when the optional `PACT_UPSTREAM_REPO` is set",
        "that variable was unset during this sync, so the recorder skipped it",
    ]
    assert _missing(page, claims) == [], (
        f"progress.md no longer states the honest upstream-corpus state: {_missing(page, claims)}"
    )
    # Only the current-pin paragraph carries this release-state wording; an
    # earlier historical paragraph cannot mask a regression here.
    start = page.index("The 4.9.5 **verdict** corpus")
    end = page.index("Pin-dependent tests and the corpus baseline filename", start)
    current_pin = page[start:end]
    assert "The PACT 4.9.5 absorption is prepared on this branch" not in current_pin
    assert "G-53 covering the sync pipeline's corpus-harvest gap" not in current_pin
    assert (
        "The PACT 4.9.5 absorption is not released; the tag and release-close "
        "remain a separate user decision."
    ) in current_pin


def test_the_progress_page_records_the_milestone_and_release_heads() -> None:
    pin = load_pin(harness_root())
    claims = [
        "P1–P5 (universalization)",
        "P1 event/memory truth (v0.2.0)",
        "P2 tool/agent coverage and enforcement (v0.3.0)",
        "P3 state neutrality (v0.4.0)",
        "P3b dispatch durability (v0.4.1)",
        "P4 lifecycle parity (v0.5.0)",
        # The release line is static history, not the current pin: v0.6.2
        # absorbed 4.8.42, and a pin bump must not rewrite that claim.
        "The PACT 4.8.42 absorption is released as v0.6.2 "
        "(PR #19 → `d2a04c7`; tag `v0.6.2`)",
        "v0.6.2 (PR #19 → `d2a04c7`)",
        "v0.5.1 (PR #13 → `433deac`)",
        # v0.8.0 released the 4.9.1 absorption; this claim and the page's release
        # line were flipped from prepared to released by the release-close commit.
        "The PACT 4.9.1 absorption is released as `v0.8.0` (tag `v0.8.0`; "
        "PR #35 → `f3cea0b`; verified GitHub, PyPI and npm)",
        "P6 — DSH plugin integration",
        # v0.5.1 and v0.6.1 are released history; the 4.8.42 absorption is
        # released as v0.6.2 (PR #19 → `d2a04c7`), and the release-close docs
        # flipped this wording from prepared after the tag landed.
        "is closed and released as `v0.6.1` (PR #14 → `ed84298` plus the "
        "`0.5.1`→`0.6.1` manifest bump)",
        "the release line has since reached v0.5.0",
        "P5 — platform generality and honest docs",
        "is the last released milestone before the D1–D8 close",
        "G-15..G-19, G-23..G-25",
    ]
    missing = _missing(_page("docs/progress.md"), claims)
    assert missing == [], f"progress.md lost milestone/release claims: {missing}"
    # The page records released history only. A pin bump is not a release: a pin
    # whose absorption has no release line must NOT be described as released, and
    # a pin whose release line EXISTS must be (see RELEASED_PIN_VERSIONS). This is
    # the guard's two directions -- the release-close commit flips both together.
    page_plain = _plain(_page("docs/progress.md"))
    claim = f"The PACT {pin.pact_version} absorption is released as"
    tag = RELEASED_PIN_VERSIONS.get(pin.pact_version)
    if tag is None:
        assert claim not in page_plain, (
            f"progress.md claims the PACT {pin.pact_version} absorption is released; "
            "the current pin has no release line yet"
        )
    else:
        assert _plain(f"{claim} {tag}") in page_plain, (
            f"progress.md no longer states the PACT {pin.pact_version} absorption is "
            f"released as {tag}; the pin has a release line"
        )


def test_dsh_v495_contract_docs_state_the_corrected_limits() -> None:
    """Live-documentation drift guard for docs/platforms/dsh.md (v4.9.5).

    Requires the harness checkout. These are prose snapshot assertions, not
    runtime witnesses: the state-root/export/hook-env claims are witnessed by
    the Node adapter and Python runtime-env tests.
    """
    doc = _page("docs/platforms/dsh.md")
    flat = _normalise(doc)
    lines = doc.splitlines()
    # F4: one corrected roster/alarm bullet, no orphan truncated remnant.
    alarm_bullets = [line for line in lines if line.startswith("- **Peer-wait alarm timing")]
    assert len(alarm_bullets) == 1
    assert alarm_bullets[0].startswith(
        "- **Peer-wait alarm timing and teammate roster (G-71).**"
    )
    orphan = (
        "- **Peer-wait alarm timing (G-71).** The vendored `missed_wake_scan` hook runs"
    )
    assert not any(line.startswith(orphan) for line in lines)
    claims = [
        # State root: present-but-invalid throws, no fallback; only omitted/null falls through.
        "The bridge resolves its state root from an explicit `stateRoot` config when present (not null): it must be a non-empty string without `..` segments, otherwise a `TypeError` is thrown and the bridge does not activate — there is no fallback.",
        "Only an omitted or null `stateRoot` falls through to `PACT_HOME`",
        # Export is host-process-only when unset; hook children are always overridden.
        "The bridge exports the active root as `CLAUDE_CONFIG_DIR` only in the host process when the variable is unset",
        "Hook children are different: `runtime/env.py` `build_hook_env` always sets `CLAUDE_CONFIG_DIR` to the active state root, overriding any inherited operator value.",
        "derive `Team config` paths and PACT state from the active state root, never assume the shell's `CLAUDE_CONFIG_DIR` equals it",
        # Notes are inherited by spawned teammates, but static; lead carries details.
        "**Static notes, lead-carried dispatch details.**",
        "a spawned DSH teammate inherits the parent's prompt section, so teammates do see the generated notes",
        "The notes are static: they contain the literal placeholder and no resolved team-config path and no live roster.",
        # Boundary reason is a DSH-specific extension of the template.
        "they report the deliberate DSH-specific reason `boundary-drain: unavailable — mirrored inbox is an existence witness only, not populated from native DSH messages` and proceed without blocking",
        "That reason extends the vendored `unavailable — <reason>` template/shape; it is not one of the vendored enumeration's listed cases (no team-config path, missing file, read error), and no hook parses `boundary-drain`, so the extension breaks no runtime parser.",
        # Roster: no PACT spawn injection, but native list_agents remains available.
        "PACT's vendored spawn-time `session_init` injects no peer roster on DSH",
        "hook runs under the child session id and resolves no lead-derived mirrored team config, so no peer list is injected at spawn, and no compaction-time roster refresh is promised",
        "DSH's native `list_agents` tool remains available to a PACT teammate for peer discovery, but it is not PACT roster delivery",
        "the lead's dispatch task-text `Your peers: ...` line from the live roster is a PACT dispatch convention that must be repeated in every Task B description",
    ]
    missing = _missing(doc, claims)
    assert missing == [], f"docs/platforms/dsh.md lost corrected v4.9.5 truths: {missing}"
    forbidden = [
        "**Lead-only delivery.**",
        "teammates see only their persona body",
        "platform notes reach only your orchestrator persona",
        "only roster channel",
        "in the vendored fail-safe form",
        "The state root is an explicit non-empty `stateRoot` config, else non-empty",
        "resolves its state root as an explicit non-empty `stateRoot` config, else",
        # Withdrawn F3 claim: without a leading 'and' or capital, this substring
        # catches both its former lowercase continuation and a capitalized
        # standalone sentence once matching is case-insensitive.
        "a teammate's roster arrives through `session_init` at spawn",
    ]
    # Compare normalized, casefolded forms on both sides so reflowed text or a
    # changed initial capital cannot evade a withdrawn-claim control.
    folded_flat = flat.casefold()
    hits = [phrase for phrase in forbidden if _normalise(phrase).casefold() in folded_flat]
    assert hits == [], f"docs/platforms/dsh.md contains withdrawn v4.9.5 claims: {hits}"


def test_roadmap_v495_gaps_are_open_with_the_corrected_scope() -> None:
    """Live-documentation drift guard for G-70/G-71 in docs/roadmap.md."""
    rows = _page("docs/roadmap.md").splitlines()
    g70 = [row for row in rows if row.startswith("| G-70 |")]
    g71 = [row for row in rows if row.startswith("| G-71 |")]
    assert len(g70) == 1 and len(g71) == 1
    assert g70[0].rstrip().endswith("| OPEN |")
    assert g71[0].rstrip().endswith("| OPEN |")
    assert "deliberate DSH-specific extension reason" in g70[0]
    assert "not one of the vendored enumeration's listed cases" in g70[0]
    assert "boundary-drain: unavailable — mirrored inbox is an existence witness only, not populated from native DSH messages" in g70[0]
    # G-71 names the missing vendored PACT spawn/refresh delivery, the deferred
    # alarm timing, and explicitly distinguishes native DSH list_agents.
    for phrase in [
        "PACT's vendored spawn-time `session_init` runs under the child session id and resolves no lead-derived mirrored team config, so PACT injects no peer roster at spawn or refresh at compaction",
        "DSH's native `list_agents` tool remains available to a PACT teammate and exposes the live roster",
        "restore vendored PACT peer roster delivery at spawn",
        "distinguish this from native DSH peer discovery (`list_agents`), which already works",
    ]:
        assert phrase in g71[0], f"G-71 lost corrected scope phrase: {phrase}"
    assert "only roster channel" not in "".join(g70 + g71)
    # Require the corrected non-exclusivity wording and forbid the old
    # exclusivity overclaim it replaced.
    assert "not the only discovery channel" in g71[0]
    assert "is the only discovery channel" not in g71[0]


def test_the_progress_page_names_the_acceptance_lanes_and_their_scripts_exist() -> None:
    root = harness_root()
    page = _page("docs/progress.md")
    flat = _normalise(page)
    for lane, script in LANE_SCRIPTS.items():
        assert lane in flat, f"progress.md no longer names the {lane!r} lane"
        assert (root / script).is_file(), f"progress.md names the {lane!r} lane but {script} is missing"


def test_the_progress_dsh_tier_claim_matches_the_adapter() -> None:
    # The page makes a capability claim a reader can check against the code.
    tier = get_adapter("dsh").capabilities.tier.value
    claim = f"The DSH adapter declares tier **{tier}** honestly"
    missing = _missing(_page("docs/progress.md"), [claim])
    assert missing == [], (
        f"progress.md no longer declares the DSH tier ({tier}) the adapter derives"
    )


def test_latency_declares_the_phase_e_daemon_uncommitted() -> None:
    root = harness_root()
    claims = [
        "The **optional POSIX pre-warm daemon** named in the plan's Phase E",
        "**not committed and not enabled**",
        "The shipped warm worker (`runtime/warm.py`) is the supported transport",
        "optional future optimization that is additive and changes no contract",
    ]
    missing = _missing(_page("docs/latency.md"), claims)
    assert missing == [], f"latency.md lost the Phase-E declaration: {missing}"
    # The declaration is an anchor, not a claim about a ghost: the plan line it
    # refers to and the supported transport it names must both still exist.
    assert (root / "python/src/pact_harness/runtime/warm.py").is_file()
    assert "pre-warms the interpreter in a daemon and forks per hook (POSIX only)" in _normalise(
        _page("docs/plan.md")
    ), "plan.md no longer carries the Phase-E optimization latency.md declares uncommitted"


def test_latency_declares_the_l4_manual_policy_with_its_chain() -> None:
    root = harness_root()
    latency_claims = [
        "**L4 upstream changes remain manual by policy**",
        "L2/L3/L4 handling is a human review path",
        "(radar issue → assessment → sync plan → review)",
        "never an automatic absorb",
    ]
    missing = _missing(_page("docs/latency.md"), latency_claims)
    assert missing == [], f"latency.md lost the L4 policy declaration: {missing}"

    # The policy is repeated as a rule in the roadmap and enforced by the sync
    # tool never committing; both anchors must survive.
    roadmap_claims = [
        "L0/L1 automated; L2/L3/L4 manual and reviewed",
        "L2/L3/L4 upstream changes are manual",
    ]
    assert _missing(_page("docs/roadmap.md"), roadmap_claims) == [], (
        "roadmap.md no longer states the manual L2/L3/L4 policy"
    )
    sync_script = (root / "tools/sync-upstream.sh").read_text(encoding="utf-8")
    sync_claims = ["It never commits", "a human reviews exactly what moved"]
    assert _missing(sync_script, sync_claims) == [], (
        "tools/sync-upstream.sh no longer leaves the decisions to a human"
    )


def test_removing_a_claim_makes_the_check_red() -> None:
    # Deterministic proof that the binding bites: the checker reports a removed
    # claim, so deleting a declaration from the page cannot leave this suite
    # green. The removal runs on the normalised text because a claim may wrap
    # across a line in the source, and the checker deliberately normalises it.
    text = _normalise(_page("docs/latency.md"))
    claim = "**not committed and not enabled**"
    assert _missing(text, [claim]) == []
    assert _missing(text.replace(_normalise(claim), ""), [claim]) == [claim]
    _assert_kimi_parity_inventory(harness_root())
