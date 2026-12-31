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


def _dsh_off_mode_readiness_prose_problems(text: str) -> list[str]:
    """Bind the DSH docs to the corrected off-mode readiness truth (PR #69).

    R04-F-04: readiness has no mode-label exemption. The withdrawn sentence
    claimed a mode-``off`` record was exempt even though a real off-mode start
    returns before writing any activation record. Compare backtick-free,
    whitespace-normalised text so reflow or styling edits cannot evade the
    positive or withdrawn-claim control.
    """
    plain = _plain(text).casefold()
    corrected = _normalise(
        "There is no mode-label exemption. In off mode the bridge returns "
        "before task-board wiring or any activation-record write, so an "
        "off-mode start writes no record; with no record present, "
        "pact doctor --adapter dsh reports the missing-record readiness "
        "error on demand. Off mode promises no PACT task tools."
    ).casefold()
    withdrawn = _normalise(
        "Only a record whose mode is exactly off is exempt, because off mode "
        "returns before task-board wiring or any activation-record write and "
        "promises no PACT task tools."
    ).casefold()
    problems: list[str] = []
    if corrected not in plain:
        problems.append("missing corrected off-mode readiness prose")
    if withdrawn in plain:
        problems.append("withdrawn off-mode exemption sentence restored")
    return problems


def _dsh_deferred_recapture_prose_problems(text: str) -> list[str]:
    """Bind the DSH docs to the deferred-recapture downgrade guard (PR #69).

    R05-F-02: the deferred recapture refreshes the record only from a
    non-empty agent-scoped view. An existing agent-scoped capture is refreshed
    only when the new view keeps every previously captured name, so a smaller
    non-empty view never replaces a richer capture; a valid agent-scoped view
    does replace a deployment-global fallback. The withdrawn sentence promised
    a refresh from any non-empty result.
    """
    plain = _plain(text).casefold()
    corrected = _normalise(
        "refreshes the record only from a non-empty agent-scoped view. "
        "When the record already holds an agent-scoped capture, the new view "
        "must keep every previously captured name: a smaller non-empty view "
        "never replaces a richer capture. A valid agent-scoped view replaces "
        "a deployment-global fallback even when it names fewer tools. An empty "
        "or throwing later view never replaces a valid capture."
    ).casefold()
    withdrawn = _normalise(
        "refreshes the record from any non-empty result; an empty or throwing "
        "later view never replaces a valid capture."
    ).casefold()
    problems: list[str] = []
    if corrected not in plain:
        problems.append("missing corrected deferred-recapture downgrade prose")
    if withdrawn in plain:
        problems.append("withdrawn any-non-empty-result recapture sentence restored")
    return problems


def _current_p8_collected() -> int:
    matches = re.findall(
        r"^P8_COLLECTED\s*=\s*(\d+)\b",
        _page("python/tests/test_docs_evidence_ledger.py"),
        re.MULTILINE,
    )
    assert len(matches) == 1, f"expected single P8_COLLECTED definition, found {matches!r}"
    return int(matches[0])


_PR65_PART_A_SCOPE_CLARIFICATION = "PR #65 Part A current-scope clarification appended to this gate-specific text: any affirmative merge_guard_pre static promotion eligibility wording above is superseded earlier-round narrative. merge_guard_pre retains its actual enforced/proven runtime behavior, but its current human-maintained static promotion declaration is eligible:false with the explicit archived-R38-receipt blocker: archived Round-38 F01 evidence binds an earlier frozen delivery source tree only and supplies no current-source promotion proof, and no current final official emitted-and-audited F01 receipt exists. Nothing in this note changes this entry's own-gate mode, parity, witnesses, blockers, evidence meaning or ineligibility; promotion eligibility is static governance bound by docs/tests, never verified by audit_receipts. Raw archived bytes must be pinned before trust: manifest 243645 bytes sha256 f66703a9056fda1083cc254102d7e2223ccfde71e9c17a55cd240c018e645eb1; F01 404634 bytes sha256 794519efe43e11696ba073d68098737c13942692e3aaad4fc740905feb4fbf66; D7 194850 bytes sha256 b0b942f86881786bdd064a554a2fe65ba8f8c14aefedab16a752134aeecf38c5; sidecar 436994 bytes sha256 3b22f8ecda39d68e1e613128cdd88110e8e6adfc601b97d23ea62606ad3d5905. Any byte change, including a coherent recomputed rewrite of these cited archived artifacts, is rejected before parsing."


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
        "The PACT 4.9.5 pin absorption is not itself a release and establishes no "
        "PACT v4.9.5 release parity; there is no separate manual tag or release-close "
        "step — merging a pull request that carries the next version in all three "
        "manifests and CHANGELOG notes triggers the release lane automatically."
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
    # PR #69 R04-F-04: the corrected off-mode readiness prose must stay put.
    # Readiness has no mode-label exemption: real off mode returns before
    # task-board wiring or any activation-record write, so no record exists
    # and doctor reports the missing-record readiness error on demand.
    off_mode_problems = _dsh_off_mode_readiness_prose_problems(doc)
    assert off_mode_problems == [], (
        "docs/platforms/dsh.md lost corrected off-mode readiness truth: "
        f"{off_mode_problems}"
    )
    # Negative control: restoring the withdrawn exemption sentence is caught,
    # whether or not the corrected sentence is still present beside it.
    withdrawn_off_mode = (
        "Only a record whose mode is exactly `off` is exempt, because off mode "
        "returns before task-board wiring or any activation-record write and "
        "promises no PACT task tools."
    )
    assert _dsh_off_mode_readiness_prose_problems(withdrawn_off_mode) == [
        "missing corrected off-mode readiness prose",
        "withdrawn off-mode exemption sentence restored",
    ]
    # PR #69 R05-F-02: deferred recapture prose must match the downgrade guard.
    recapture_problems = _dsh_deferred_recapture_prose_problems(doc)
    assert recapture_problems == [], (
        "docs/platforms/dsh.md lost corrected deferred-recapture truth: "
        f"{recapture_problems}"
    )
    # Negative control: the withdrawn any-non-empty-result sentence is caught
    # alone and beside the corrected prose.
    withdrawn_recapture = (
        "The adapter therefore recaptures the view on the next macrotask after "
        "that host sync has completed and refreshes the record from any "
        "non-empty result; an empty or throwing later view never replaces a "
        "valid capture."
    )
    assert _dsh_deferred_recapture_prose_problems(withdrawn_recapture) == [
        "missing corrected deferred-recapture downgrade prose",
        "withdrawn any-non-empty-result recapture sentence restored",
    ]
    assert _dsh_deferred_recapture_prose_problems(doc + "\n\n" + withdrawn_recapture) == [
        "withdrawn any-non-empty-result recapture sentence restored"
    ]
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

# --- A29/A30 documentation-truth bindings -----------------------------------
#
# Each check below has two halves: the shipped pages must carry the corrected
# wording, and a violated copy of that wording must be rejected by the same
# helper the page check uses. The negative controls are deliberate mutations of
# the current text, never edits to the files on disk.

_RELEASE_REQUIRED = (
    # Dated close-out snapshot, not a live or evergreen current-release claim.
    "The repository's dated release snapshot records v0.11.1 as the last verified release at the 2026-12-13 close-out",
    "At that close-out, v0.11.1 was verified on PyPI",
    "Its npm publish job succeeded, but registry propagation was pending at close-out",
    "v0.11.1 npm availability was not claimed verified then",
    "This is maintained static documentation, not a live release-status feed",
    "consult GitHub Releases, PyPI and npm for the current latest version and availability",
    "because release publication does not rewrite these dated notes",
    "the absorption is not itself a PACT release and is not verified as a release",
    "PACT v4.9.12",
    "not released and not verified as a release",
    "must never be read as PACT v4.9.12 release parity",
    "when this release-lane snapshot was recorded on 2026-12-23, it had not yet been tagged, released or published",
)
_RELEASE_FORBIDDEN = (
    # Only claims that are false of these dated records. In particular there is
    # no prohibition on a future candidate being released or published: static
    # records stay true because publication does not rewrite their dated notes.
    "pact v4.9.5 is released",
    "pact v4.9.5 was released",
    "pact v4.9.5 release parity is verified",
    "v4.9.5 is verified as a release",
    "pact v4.9.9 is released",
    "pact v4.9.9 was released",
    "pact v4.9.9 release parity is verified",
    "v4.9.9 is verified as a release",
    "pact v4.9.12 is released",
    "pact v4.9.12 was released",
    "pact v4.9.12 release parity is verified",
    "v4.9.12 is verified as a release",
    "v0.11.1 is verified on npm",
    "v0.11.1 npm availability is verified",
    "v0.11.1 is published on npm",
    "the current released harness version is v0.11.1",
    "the current release line is v0.11.1",
    "this maintained page is a live release-status feed",
    "publishing rewrites this dated page",
    "release publication rewrites these dated notes",
)


def _release_overclaims(text: str) -> list[str]:
    """Return false or timeless release claims present in a page copy."""
    lowered = _plain(text).replace("**", "").lower()
    return [claim for claim in _RELEASE_FORBIDDEN if claim in lowered]


def _release_truth_violations(text: str) -> list[str]:
    """Return the durable release-truth claims a README copy breaks."""
    flat = _plain(text).replace("**", "")
    problems = [f"missing: {claim!r}" for claim in _RELEASE_REQUIRED if claim not in flat]
    problems.extend(
        f"forbidden release overclaim: {claim!r}" for claim in _release_overclaims(text)
    )
    return problems


def test_t01_t05_t08_release_truth_and_pending_npm_are_not_overclaimed() -> None:
    roadmap = _page("docs/roadmap.md")
    # The pinned-PACT state is durable and independent of harness releases.
    assert "Pinned PACT plugin: v4.9.12" in _plain(roadmap)
    assert "absorbed but **not released and not verified as a release**" in roadmap
    assert "PACT v4.9.12 is pinned/absorbed but not released" in roadmap
    assert "PyPI verified" in roadmap
    assert "registry propagation pending at close-out" in roadmap
    assert "not claimed verified" in roadmap
    progress = _page("docs/progress.md")
    readme = _page("README.md")
    roadmap_plain = _plain(roadmap).replace("**", "")
    progress_plain = _plain(progress).replace("**", "")
    flat_readme = _plain(readme).replace("**", "")
    assert _release_truth_violations(readme) == []
    assert _release_overclaims(roadmap) == []
    assert _release_overclaims(progress) == []
    # The pinned-PACT state is durable and independent of harness releases.
    assert "Pinned PACT plugin: v4.9.12" in roadmap_plain
    assert "not itself a release and not verified as a release" in roadmap_plain
    assert "v0.11.1 evidence is not PACT v4.9.12 release parity" in roadmap_plain
    # Each maintained page labels the v0.11.1 facts as a dated snapshot and
    # defers live latest/availability to the authoritative external services.
    assert "v0.11.1 was the last verified release at the 2026-12-13 close-out" in roadmap_plain
    assert "PyPI verified" in roadmap_plain
    assert "registry propagation pending at close-out" in roadmap_plain
    assert "v0.11.1 npm availability was not claimed verified then" in roadmap_plain
    assert "Release status is live external state." in roadmap_plain
    assert "is not a live release-status feed" in roadmap_plain
    assert "consult GitHub Releases, PyPI and npm for the current latest version and availability" in roadmap_plain
    assert "At the 2026-12-13 close-out, the last verified release recorded in this dated snapshot was v0.11.1" in progress_plain
    assert "PyPI verified; the npm publish job succeeded, registry propagation pending at close-out, so v0.11.1 npm availability was not claimed verified then" in progress_plain
    assert "Release status is live external state: this maintained page is not a live release-status feed and publishing does not rewrite it, so consult GitHub Releases, PyPI and npm for the current latest version and availability." in progress_plain
    assert "The PACT 4.9.5 pin absorption is not itself a release and establishes no PACT v4.9.5 release parity" in progress_plain
    # Candidate status is explicitly dated, never a timeless "not yet released"
    # assertion that publication or a later auto-bump would falsify.
    assert "release-lane snapshot was recorded on 2026-12-23, it had not yet been tagged, released or published" in flat_readme
    assert _missing(roadmap_plain, ["At the 2026-12-23 snapshot recording", "had not yet been tagged, released or published"]) == []
    assert _missing(progress_plain, ["At the 2026-12-23 snapshot recording", "had not yet been tagged, released or published", "status after that is live in GitHub Releases, PyPI and npm, and publishing does not rewrite this dated page"]) == []
    # The release mapping is historical and must not be edited to make an
    # unreleased pin look released.
    assert RELEASED_PIN_VERSIONS == {
        "4.8.42": "v0.6.2",
        "4.9.1": "v0.8.0",
        "4.9.4": "v0.10.1",
    }
    # Negative controls: parity inflation for either absorbed pin, pending npm
    # as verified, and loss of the dated/live-status qualifications must each
    # fail the same page check.
    parity = readme + "\nPACT v4.9.12 is released and verified as a release.\n"
    parity_prev = readme + "\nPACT v4.9.9 is released and verified as a release.\n"
    parity_old = readme + "\nPACT v4.9.5 is released and verified as a release.\n"
    assert any("forbidden release overclaim" in item for item in _release_truth_violations(parity_old))
    assert any("forbidden release overclaim" in item for item in _release_truth_violations(parity_prev))
    assert any("forbidden release overclaim" in item for item in _release_truth_violations(parity))
    npm = readme + "\nv0.11.1 is verified on npm.\n"
    assert any("forbidden release overclaim" in item for item in _release_truth_violations(npm))
    missing_npm_caveat = flat_readme.replace(
        "v0.11.1 npm availability was not claimed verified then",
        "v0.11.1 npm availability verified then",
    )
    assert missing_npm_caveat != flat_readme
    assert any("missing" in item for item in _release_truth_violations(missing_npm_caveat))
    live_feed = flat_readme.replace(
        "This is maintained static documentation, not a live release-status feed",
        "This is maintained static documentation and a live release-status feed",
    )
    assert live_feed != flat_readme
    assert any("missing" in item for item in _release_truth_violations(live_feed))
    rewritten_history = flat_readme.replace(
        "because release publication does not rewrite these dated notes",
        "because release publication rewrites these dated notes",
    )
    assert rewritten_history != flat_readme
    assert any("forbidden release overclaim" in item for item in _release_truth_violations(rewritten_history))
    stale_snapshot = flat_readme.replace(
        "The repository's dated release snapshot records v0.11.1 as the last verified release at the 2026-12-13 close-out",
        "The current released harness version is v0.11.1",
    )
    assert stale_snapshot != flat_readme
    assert any("missing" in item for item in _release_truth_violations(stale_snapshot))
    assert any("forbidden release overclaim" in item for item in _release_truth_violations(stale_snapshot))
    assert _release_overclaims(roadmap + "\nv0.11.1 is verified on npm.\n")
    assert _release_overclaims(progress + "\nPACT v4.9.5 is released and verified as a release.\n")


# Every claim below pins a property of the merged-main release contract. None
# pins the name of the current candidate or claims that a candidate has or has
# not been published at test time.
_RELEASE_AUTOMATION_REQUIRED = (
    "Merging a pull request into the protected main branch is the normal release trigger and the publish authority; the lane changes no branch-protection or review requirements",
    "Only a push to main triggers the release workflow",
    "A v* tag push triggers nothing and selects no code",
    "A tag pushed with GITHUB_TOKEN does not trigger another workflow, so the trusted main run verifies, tags, creates the GitHub release and publishes in the same run",
    "Every push to main runs the release lane",
    "three manifests (python/pyproject.toml, adapters/dsh/package.json and python/src/pact_harness/__init__.py) all equal one strict stable X.Y.Z version that is strictly greater than every existing stable vN.N.N tag, or when there are no stable release tags yet",
    "requires a nonempty ## vX.Y.Z section in CHANGELOG.md for the release notes, runs both test suites, the vendor-pin check and python -m build, then revalidates the checkout and tag state against the remote after the build",
    "preflights both registries before tagging",
    "reads the upload-purged PEP 691 JSON simple index (application/vnd.pypi.simple.v1+json)",
    "PyPI preflight validates every served project filename and rejects duplicate or malformed entries; exact SHA-256 is compared with the built wheel and sdist only for the target version, while historical versions are validated but not digest-compared.",
    "npm compares the registry's dist.integrity SHA-512 with the locally packed tarball only for the target version",
    "An absent version is publish-ready, an exact complete version is verified and skipped, and a partial, extra, malformed or digest-mismatched version fails closed",
    "creates and pushes a non-force annotated vX.Y.Z tag at the merged commit and confirms the final tag decision against the remote before publishing",
    "creates or verifies the GitHub release with the nonempty ## vX.Y.Z section from CHANGELOG.md as its notes, and attaches the exact built artifacts; only byte-identical existing assets are skipped",
    "the separate PyPI and npm publish jobs are gated at job level only by their repository variables: publish-pypi runs when vars.PYPI_PUBLISH == 'true' and publish-npm runs when vars.NPM_PUBLISH == 'true'. Within an enabled job, publish-order checking, artifact preparation or packing, preflight, readback and the other steps still run when that registry already has the version; only the actual publish step is gated on its preflight reporting that registry state as absent. After publishing, the lane verifies the served artifacts with --require-present",
    "Registry checks retry only bounded transient conditions: HTTP 408, 425, 429, 5xx and transport failures; an absent version is retried only for post-publish verification",
    "Permanent errors such as partial or mismatched contents, malformed metadata, wrong integrity or authorization failures fail immediately",
    "default to --max-attempts 32, --wait-timeout 600 seconds, --initial-delay 5 seconds and --max-delay 60 seconds: delays double as 5, 10, 20, 40, then cap at 60 seconds, with the final delay clipped to the deadline",
    "The pre-tag preflight runs without --require-present, so absence means publish; post-publish readback uses --require-present and retries absence or transients within those bounds",
    "Each publish job first checks the remote tags with check-publish-order: it refuses to publish a version older than the highest stable tag or when the target tag does not resolve to the workflow's event commit",
    "This check is fail-closed but not atomic with the registry write, so a concurrent newer release can still race an older job's publish; that residual is disclosed rather than claimed impossible",
    "Recovery is manual and stays on the original trusted main run",
    "Re-running its failed jobs or the whole workflow reuses an existing candidate tag at the event commit without moving it, even when a higher stable tag now exists, so GitHub release assets can be repaired",
    "The registry jobs still refuse to publish an older version while a higher stable tag exists",
    "If the candidate tag already exists at another commit, is a lower stale version with no existing tag, or conflicts in any other way, the run fails closed; there is no tag-push recovery",
    "If an original run failed before creating any tag and a newer stable release has merged since, that stale commit is not automatically recovered — ship a forward fix with a new version",
    "Existing byte-identical release assets, registry state and tags are skipped, and mismatches fail closed",
    "Tags are never force-moved or deleted, release assets and mismatched registry versions are never overwritten or republished",
    "A rerun's workflow-artifact upload uses overwrite: true only to carry that run's fresh dist build; it is not a release asset or registry overwrite",
    "The lane stores no registry token",
    "Every pull request, including docs-only and automated upstream-bump PRs, must carry the next version",
    "all three manifests must agree on one strict stable X.Y.Z version strictly ahead of every stable vN.N.N tag, and CHANGELOG.md must carry a nonempty ## vX.Y.Z section for the release notes",
    "Before merge, the required early PR guard in contract-and-pin checks every pull request and manual workflow_dispatch run on a non-main branch: all three manifests must agree on one strict stable candidate strictly ahead of every stable release tag and CHANGELOG.md must carry nonempty ## vX.Y.Z release notes. Pushes to main and manual workflow_dispatch runs on main skip that strict-ahead guard because the release lane revalidates and tags at the commit; a manual main dispatch can rerun validation after a tag already exists, whereas applying the ahead guard there would reject normal release and same-commit recovery. The PR check does not reserve a version: if two PRs prepare the same version, the first merge releases it and the second merge fails closed as stale until a fresh bump PR.",
    "Human review and merge remain mandatory: with AUTO_BUMP=true, auto-bump automation is mechanical preparation for L0/L1 only and at most opens a prepared pull request; it never merges that pull request or creates a tag. After a person reviews and merges it into main, the release lane automatically tags and publishes. The AUTO_BUMP change in .github/workflows/upstream.yml corrects only the explanatory comment; behavior is unchanged.",
    "A TLS certificate verification failure (ssl.SSLCertVerificationError) becomes a permanent plain ReleaseError ('TLS certificate verification failed for …') and is never retried or masked as a transient timeout, even near the deadline; an incomplete handshake that exhausts the total budget remains a transient timeout. HTTP response framing is validated fail-closed after the response begins and the deadline is checked (the deadline check remains first), including for non-2xx responses: parser header defects (msg.defects), conflicting, signed, non-digit or empty Content-Length values, Transfer-Encoding combined with Content-Length, unsupported, list, repeated or empty Transfer-Encoding values, Transfer-Encoding on HTTP 204 and nonzero Content-Length on 204 are rejected permanently. Content-Length is accepted only when every header line and comma-separated element is nonempty ASCII digits with one numerically identical value, and the validated normalized byte count is enforced; Transfer-Encoding is accepted only as exactly one case-insensitive chunked token without Content-Length; HTTP 204 is valid only with no Transfer-Encoding and absent or zero Content-Length; a close-delimited response without either header is accepted. Response bodies are both time-bounded and size-bounded: Content-Length values exceeding 16 MiB (16,777,216 bytes) are rejected permanently during framing validation (including on non-2xx responses prior to status classification), and 2xx Content-Length, chunked, and close-delimited response bodies are capped at 16 MiB (16,777,216 bytes) with at most 100 chunk trailers on chunked responses (non-2xx responses with valid framing return an empty body without reading body bytes), failing permanently with ReleaseError without retry when exceeded. Sending an Authorization header over plaintext http:// to non-loopback hosts is refused permanently with ReleaseError (loopback hosts localhost, 127.0.0.1, and ::1 remain allowed for local tests), and deeply nested JSON triggering RecursionError in release-lane JSON parsing fails permanently with ReleaseError.",
    "Final accepted release-devops implementation validation under pinned Python 3.14.6 on 2026-12-23 recorded 513 passed for python/tests/test_release_lane.py plus python/tests/test_version.py (485 release-lane tests including 37 new selected cases, plus 28 version tests), one third-party warning, with the independent audit recording 46.43 seconds.",
    "tools/release_lane.py is 93623 bytes and 2295 lines with SHA-256 c44e88b71247e0d61d07a2d5af7100d888aaa9474ad570b4aa015e3b6cd74c7a",
    "python/tests/test_release_lane.py is 208495 bytes and 4484 lines with SHA-256 e89d5537014d6b9c593a688bfdf6ebf111088bb4daf63ad7fb7c858161e24b6f",
    ".github/workflows/upstream.yml is 6804 bytes and 158 lines with SHA-256 d7057c8de38a8a9faada1ba3b680fbc35e7670f8c54b0fe7d0a52086bb0e05c3",
    ".github/workflows/contract.yml is 7083 bytes and 151 lines with SHA-256 3f61bb94d278496764dd4b275b453df3c8780dd202ee5b69d2d7beb081245a12",
    "Earlier 475 and 504 counts are historical, not final.",
    "These are dated local validation observations, not live GitHub Actions, npm 12, live HTTP registry calls or actual publication proof, and no fresh official Round-39 receipt is claimed.",
    "tools/release_lane.py is 93623 bytes and 2295 lines with SHA-256 c44e88b71247e0d61d07a2d5af7100d888aaa9474ad570b4aa015e3b6cd74c7a; python/tests/test_release_lane.py is 208495 bytes and 4484 lines with SHA-256 e89d5537014d6b9c593a688bfdf6ebf111088bb4daf63ad7fb7c858161e24b6f",
    ".github/workflows/upstream.yml is 6804 bytes and 158 lines with SHA-256 d7057c8de38a8a9faada1ba3b680fbc35e7670f8c54b0fe7d0a52086bb0e05c3; .github/workflows/contract.yml is 7083 bytes and 151 lines with SHA-256 3f61bb94d278496764dd4b275b453df3c8780dd202ee5b69d2d7beb081245a12",
)


def _release_automation_violations(text: str) -> list[str]:
    """Return missing durable automatic-release claims for a page copy."""
    flat = _plain(text).replace("**", "")
    return [
        f"missing automation claim: {claim!r}"
        for claim in _RELEASE_AUTOMATION_REQUIRED
        if claim not in flat
    ]


def test_release_automation_contract_is_documented_and_pinned() -> None:
    readme = _page("README.md")
    assert _release_automation_violations(readme) == []
    # Negative controls: each mutation restores a rejected release-lane design.
    flat = _plain(readme).replace("**", "")
    assert "no byte cap" not in flat.lower()
    mutations = {
        "tag-only trigger": (
            "Only a push to main triggers the release workflow",
            "Pushing a version tag triggers the release workflow",
        ),
        "tag-push recovery": (
            "A v* tag push triggers nothing and selects no code",
            "A v* tag push runs the release workflow in tag-push recovery mode",
        ),
        "version-specific PyPI cache": (
            "reads the upload-purged PEP 691 JSON simple index",
            "reads a version-specific PEP 691 JSON cache",
        ),
        "unconditional publish": (
            "publish-pypi runs when vars.PYPI_PUBLISH == 'true' and publish-npm runs when vars.NPM_PUBLISH == 'true'",
            "publishes to PyPI and npm regardless of registry state or job gating",
        ),
        "publish jobs gated only by absence": (
            "the separate PyPI and npm publish jobs are gated at job level only by their repository variables",
            "the separate PyPI and npm publish jobs run only when the version is absent from each registry",
        ),
        "publish step not absence-gated": (
            "only the actual publish step is gated on its preflight reporting that registry state as absent",
            "the actual publish step runs regardless of whether that registry already has the version",
        ),
        "atomic publish-order overclaim": (
            "This check is fail-closed but not atomic with the registry write, so a concurrent newer release can still race an older job's publish; that residual is disclosed rather than claimed impossible",
            "This check makes registry publication atomic across concurrent releases",
        ),
        "workflow artifact overwrites release assets": (
            "it is not a release asset or registry overwrite",
            "it overwrites release assets and registry entries on rerun",
        ),
        "reserved version": (
            "The PR check does not reserve a version",
            "The PR check reserves the version",
        ),
        "force-moved tag": (
            "never force-moved or deleted",
            "force-moved on rerun and never deleted",
        ),
        "best-effort partial failure": (
            "Recovery is manual and stays on the original trusted main run",
            "A partial failure is ignored and a new tag is created",
        ),
        "historical PyPI digest overclaim": (
            "only for the target version, while historical versions are validated but not digest-compared",
            "against every served historical version too",
        ),
        "main manual dispatch requires ahead guard": (
            "Pushes to main and manual workflow_dispatch runs on main skip that strict-ahead guard",
            "Manual workflow_dispatch runs on main require that strict-ahead guard",
        ),
        "TLS failure treated as transient": (
            "is never retried or masked as a transient timeout, even near the deadline",
            "is retried as a transient timeout before the deadline",
        ),
        "204 framing accepted": (
            "Transfer-Encoding on HTTP 204 and nonzero Content-Length on 204 are rejected permanently",
            "Transfer-Encoding and Content-Length on HTTP 204 are accepted normally",
        ),
        "stale final validation count": (
            "513 passed",
            "475 passed",
        ),
        "misattributed final test module pin": (
            "python/tests/test_release_lane.py is 208495 bytes",
            "python/tests/test_version.py is 208495 bytes",
        ),
        "auto bump merges its own PR": (
            "it never merges that pull request or creates a tag",
            "it may merge that pull request and create the tag",
        ),
        "historical counts presented final": (
            "Earlier 475 and 504 counts are historical, not final.",
            "Earlier 475 and 504 counts are the final validation.",
        ),
        "unbounded response body": (
            "capped at 16 MiB (16,777,216 bytes)",
            "time-bounded with no byte cap",
        ),
        "unbounded chunk trailers": (
            "with at most 100 chunk trailers",
            "with no chunk trailer limit",
        ),
        "plaintext http auth allowed": (
            "Sending an Authorization header over plaintext http:// to non-loopback hosts is refused permanently with ReleaseError",
            "Sending an Authorization header over plaintext http:// to non-loopback hosts is allowed",
        ),
        "nested json recursion retried": (
            "deeply nested JSON triggering RecursionError in release-lane JSON parsing fails permanently with ReleaseError",
            "deeply nested JSON triggering RecursionError in release-lane JSON parsing is retried as transient",
        ),
    }
    for name, (old_claim, rejected) in mutations.items():
        mutated = flat.replace(old_claim, rejected)
        assert mutated != flat, name
        assert _release_automation_violations(mutated), name


def test_roadmap_and_progress_state_automatic_release_without_manual_tagging() -> None:
    roadmap = _plain(_page("docs/roadmap.md")).replace("**", "")
    progress = _plain(_page("docs/progress.md")).replace("**", "")
    assert _missing(roadmap, [
        "Release status is live external state.",
        "v0.11.1 was the last verified release at the 2026-12-13 close-out",
        "the npm publish job succeeded, registry propagation pending at close-out, so v0.11.1 npm availability was not claimed verified then",
        "This maintained page is not updated by release publication and is not a live release-status feed: consult GitHub Releases, PyPI and npm for the current latest version and availability.",
        "Releases are now automatic on merge to the protected main branch (the publish authority; no branch-protection or review requirement changes): only a push to main triggers the release workflow",
        "every such push runs the lane, which verifies the merged commit, creates a non-force annotated tag and GitHub release, and publishes to enabled registries in the same run because a tag pushed with GITHUB_TOKEN does not trigger another workflow.",
        "A v* tag push triggers nothing and selects no code; there is no tag-push recovery.",
        "The lane releases only when all three manifests equal one strict stable version strictly ahead of every existing stable release tag, with a nonempty ## vX.Y.Z CHANGELOG section, after the test suites, vendor-pin check and build.",
        "Preflight checks both registries before tagging: PyPI preflight validates every served project filename and rejects duplicate or malformed entries; exact SHA-256 is compared with the built wheel and sdist only for the target version, while historical versions are validated but not digest-compared. npm checks target-version dist.integrity SHA-512 against the locally packed tarball; absence publishes, an exact complete copy is skipped, and partial, extra or mismatched contents fail closed; verification after publication retries absence or bounded transients and fails immediately on permanent errors.",
        "Re-running a failed trusted main run on the original commit may reuse its existing candidate tag there to repair GitHub assets even after a higher stable release exists, but registry jobs independently refuse to publish an older version using the remote tags; stale versions without an existing tag and conflicting tags fail closed, tags never move, and a failed first release after a newer merge is not auto-recovered — ship a forward fix.",
        "Before merge, the required early PR guard in contract-and-pin checks every pull request and manual workflow_dispatch run on a non-main branch: all three manifests must agree on one strict stable candidate strictly ahead of every stable release tag and CHANGELOG.md must carry nonempty ## vX.Y.Z release notes. Pushes to main and manual workflow_dispatch runs on main skip that strict-ahead guard because the release lane revalidates and tags at the commit; a manual main dispatch can rerun validation after a tag already exists, whereas applying the ahead guard there would reject normal release and same-commit recovery. The PR check does not reserve a version: if two PRs prepare the same version, the first merge releases it and the second merge fails closed as stale until a fresh bump PR.",
        "At the 2026-12-23 snapshot recording",
        "had not yet been tagged, released or published.",
    ]) == []
    assert _missing(progress, [
        "At the 2026-12-13 close-out, the last verified release recorded in this dated snapshot was v0.11.1",
        "PyPI verified; the npm publish job succeeded, registry propagation pending at close-out, so v0.11.1 npm availability was not claimed verified then",
        "Release status is live external state: this maintained page is not a live release-status feed and publishing does not rewrite it, so consult GitHub Releases, PyPI and npm for the current latest version and availability.",
        "The PACT 4.9.5 pin absorption is not itself a release and establishes no PACT v4.9.5 release parity; there is no separate manual tag or release-close step",
        "The PACT v4.9.9 absorption (PR #66, pin c56c722b) is not itself a release and establishes no PACT v4.9.9 release parity; it is not released and not verified as a release, and v0.11.1 release evidence is not v4.9.9 release parity. There is no separate manual tag or release-close step: merging a pull request that carries the next version in all three manifests and CHANGELOG notes triggers the release lane automatically.",
        "merging a pull request that carries the next version in all three manifests and CHANGELOG notes triggers the release lane automatically.",
        "the merge triggers the automatic release lane, and the PR body names the next tag and the merge-triggered release",
        "Merging a pull request into the protected main branch is the normal release trigger and the publish authority; the lane changes no branch-protection or review requirements.",
        "Only pushes to main trigger the release workflow: a v* tag push triggers nothing and selects no code, so an unmerged tag can never run the write/OIDC code.",
        "Every push to main runs the release lane, whose trusted main run verifies and builds the merged commit, checks both registries, tags without force and creates the GitHub release, then publishes to enabled PyPI/npm jobs in the same run because a tag pushed with GITHUB_TOKEN does not trigger another workflow.",
        "The lane releases only when all three manifests equal one strict stable version strictly ahead of every existing stable release tag, or when there are no stable tags yet, and CHANGELOG.md has a nonempty ## vX.Y.Z release-notes section",
        "it runs both test suites, the vendor-pin check and python -m build, then revalidates the checkout and remote tags after building.",
        "Pre-tag preflight reads the PyPI upload-purged PEP 691 JSON simple index (application/vnd.pypi.simple.v1+json): PyPI preflight validates every served project filename and rejects duplicate or malformed entries; exact SHA-256 is compared with the built wheel and sdist only for the target version, while historical versions are validated but not digest-compared. npm checks dist.integrity SHA-512 against the locally packed tarball only for the target version.",
        "Absence means publish-ready; an exact complete copy is verified and skipped; partial, extra, malformed or digest-mismatched contents fail closed.",
        "The separate PyPI and npm publish jobs are gated at job level only by the repository variables PYPI_PUBLISH and NPM_PUBLISH being true.",
        "Within an enabled job, publish-order checking, artifact preparation, preflight, readback and the other job steps still run when the version is already present; only the actual registry publish step is gated on that job's preflight reporting the version absent.",
        "After publishing, the lane verifies the served artifacts with --require-present.",
        "Registry retries cover only HTTP 408/425/429/5xx and transport failures, plus absence during post-publish readback; permanent mismatches and authorization failures fail immediately.",
        "Defaults are --max-attempts 32, --wait-timeout 600 seconds, --initial-delay 5 and --max-delay 60, delaying 5, 10, 20, 40, then capping at 60 seconds with the last delay clipped to the deadline.",
        "Only byte-identical existing release assets are skipped.",
        "Tags never move.",
        "An existing candidate tag at the event commit can be reused by a manual rerun of that trusted main workflow to repair GitHub assets, even when a higher stable tag now exists, but every publish job first runs check-publish-order against the current remote tags and refuses to publish an older version or when the target tag does not resolve to the event commit.",
        "That guard is fail-closed but not atomic with the registry write, so a concurrent newer release could still race an older job; the residual is disclosed.",
        "A lower stale version with no existing tag, or a candidate tag at another commit, fails closed; there is no tag-push recovery.",
        "If the original run failed before creating any tag and a newer stable release has since merged, that commit is not automatically recovered — ship a forward fix with a new version.",
        "A rerun may re-upload its workflow dist artifact with overwrite: true; that is not a release asset or registry overwrite.",
        "Before merge, the required early PR guard in contract-and-pin checks every pull request and manual workflow_dispatch run on a non-main branch: all three manifests must agree on one strict stable candidate strictly ahead of every stable release tag and CHANGELOG.md must carry nonempty ## vX.Y.Z release notes. Pushes to main and manual workflow_dispatch runs on main skip that strict-ahead guard because the release lane revalidates and tags at the commit; a manual main dispatch can rerun validation after a tag already exists, whereas applying the ahead guard there would reject normal release and same-commit recovery. The PR check does not reserve a version: if two PRs prepare the same version, the first merge releases it and the second merge fails closed as stale until a fresh bump PR.",
        "At the 2026-12-23 snapshot recording",
        "had not yet been tagged, released or published; status after that is live in GitHub Releases, PyPI and npm, and publishing does not rewrite this dated page.",
        "No registry token is stored; both registries use OIDC.",
    ]) == []
    assert "the tag and release-close remain a separate user decision" not in progress
    assert "the tag and release-close remain a separate user decision" not in roadmap
    # Negative controls: manual tagging, tag-push recovery, and resurrecting a
    # timeless current-release claim must all fail the page checks.
    old_cadence = roadmap.replace(
        "Releases are now automatic on merge to the protected main branch",
        "Releases are tagged by hand after a merge to the protected main branch",
    )
    assert old_cadence != roadmap
    assert _missing(old_cadence, ["Releases are now automatic on merge to the protected main branch"])
    roadmap_tag_push = roadmap.replace(
        "A v* tag push triggers nothing and selects no code; there is no tag-push recovery.",
        "A v* tag push runs the release lane in tag-push recovery mode.",
    )
    assert roadmap_tag_push != roadmap and _missing(roadmap_tag_push, ["there is no tag-push recovery"])
    progress_tag_push = progress.replace(
        "A lower stale version with no existing tag, or a candidate tag at another commit, fails closed; there is no tag-push recovery.",
        "A lower stale version with no existing tag, or a candidate tag at another commit, runs a tag-push recovery workflow.",
    )
    assert progress_tag_push != progress and _missing(progress_tag_push, ["there is no tag-push recovery"])
    old_snapshot = progress.replace(
        "At the 2026-12-13 close-out, the last verified release recorded in this dated snapshot was v0.11.1",
        "The current release is v0.11.1 and is available on npm.",
    )
    assert old_snapshot != progress and _missing(old_snapshot, ["the last verified release recorded in this dated snapshot was v0.11.1"])


def test_architecture_release_status_is_automatic_not_a_separate_manual_close() -> None:
    arch = _plain(_page("docs/architecture/absorb-upstream-v4.9.5.md")).replace("**", "")
    assert _missing(arch, [
        "Release status is live external state (consult GitHub Releases, PyPI and npm for current latest/availability): v0.11.1 was the last verified release recorded at the 2026-12-13 close-out (PyPI verified; npm propagation pending then, not verified), not a frozen current-release claim.",
        "There is no separate manual tag or release-close step — preparing a release requires one strict stable version in all three manifests and a nonempty ## vX.Y.Z CHANGELOG section, and merging a pull request into the protected main branch triggers the release lane automatically (only main pushes trigger; tags never move).",
        "It ends that the PACT 4.9.5 pin absorption is not itself a release and establishes no PACT v4.9.5 release parity; there is no separate manual tag or release-close step — merging a pull request that carries the next version in all three manifests and CHANGELOG notes triggers the release lane automatically.",
        "It defers current latest/availability to GitHub Releases, PyPI and npm rather than freezing a live status here.",
        "Line 4 records release status as live external state (consult GitHub Releases, PyPI and npm for current latest/availability; this dated page is not rewritten on publication): v0.11.1 was the last verified release recorded at the 2026-12-13 close-out (PyPI verified; npm propagation pending then, not verified), not a frozen live-current claim.",
        "It states that releases are automatic on merge to protected main under the required early PR guard and release-lane revalidation; only pushes to main trigger",
        "A v* tag push triggers nothing and selects no code.",
        "Tags never move: manual rerun of the original main workflow may repair GitHub assets through an existing candidate tag at that commit even if a higher stable tag exists, but registry jobs check remote tags and refuse older versions; stale untagged or conflicting tags fail closed, and a failed first release after a newer merge needs a forward fix.",
        "Release status: the PACT 4.9.5 pin absorption is not itself a release and does not establish PACT v4.9.5 release parity; RELEASED_PIN_VERSIONS and existing release claims are untouched.",
        "It names the pinned PACT plugin v4.9.9 (c56c722b), absorbed but not released and not verified as a release; the earlier v4.9.5 absorption (PR #61) remains historical and v0.11.1 release evidence is not v4.9.9 release parity.",
        "There is no separate manual tag or release-close step: preparing a release requires one strict stable version in all three manifests and a nonempty ## vX.Y.Z CHANGELOG section, and merging the pull request into the protected main branch is the normal automatic release trigger and publish authority (the lane changes no protection or review requirements; only main pushes trigger; a v* tag push triggers nothing and selects no code).",
        "Release status is live external state: corrected documentation keeps dated snapshots (v0.11.1 was verified on PyPI at the 2026-12-13 close-out; npm propagation was pending then, not verified) and points to GitHub Releases, PyPI and npm for current latest/availability because publication does not rewrite these pages.",
        "Tags never move; re-running the original main workflow can repair GitHub release assets through its existing candidate tag at that commit, but registry jobs independently refuse an older version while a higher stable tag exists.",
        "Stale lower versions without a tag or conflicting tags fail closed, and a first release that failed before tagging is not automatically recovered after a newer merge — ship a forward fix with a new version.",
        "Registry checks retry absence during post-publish readback and bounded transient failures, while permanent mismatches fail immediately.",
    ]) == []
    for stale in (
        "v0.11.1 is the current release; the tag and release-close remain a separate user decision",
        "the tag and release-close remain a separate user decision",
        "Line 4 keeps the current release v0.11.1",
        "CHANGELOG/tag/manifests remain for a release-close task",
        "No release implication:",
        "not a frozen current-release claim",
    ):
        # The last item is a truthful negative qualifier and may occur; only
        # affirmative stale current/manual-close claims are forbidden.
        if stale == "not a frozen current-release claim":
            continue
        assert stale not in arch, stale
    # Negative control: restoring old manual-close status fails the same pin.
    restored_manual = arch.replace(
        "not a frozen current-release claim",
        "is the current release; the tag and release-close remain a separate user decision",
        1,
    )
    assert restored_manual != arch
    assert _missing(restored_manual, ["not a frozen current-release claim"])
    restored_risk = arch.replace(
        "There is no separate manual tag or release-close step: preparing a release requires one strict stable version in all three manifests and a nonempty ## vX.Y.Z CHANGELOG section, and merging the pull request into the protected main branch is the normal automatic release trigger and publish authority",
        "CHANGELOG/tag/manifests remain for a release-close task.",
    )
    assert restored_risk != arch
    assert "normal automatic release trigger and publish authority" not in restored_risk
    assert _missing(restored_risk, [
        "merging the pull request into the protected main branch is the normal automatic release trigger and publish authority",
    ])
    # Candidate status stays explicitly dated, so it cannot turn into an
    # evergreen current-status assertion. Use whatever dated candidate the
    # page carries instead of hardcoding a version that auto-bump will change.
    dated_candidate = re.search(
        r"At the (\d{4}-\d{2}-\d{2}) snapshot recording, (v\d+\.\d+\.\d+) was prepared in the manifests and CHANGELOG as the first automatic release candidate and had not yet been tagged, released or published\.",
        arch,
    )
    assert dated_candidate is not None
    unscoped_candidate = arch.replace(
        dated_candidate.group(0),
        f"{dated_candidate.group(2)} was prepared in the manifests and CHANGELOG and had not yet been tagged, released or published.",
    )
    assert unscoped_candidate != arch
    assert _missing(unscoped_candidate, [dated_candidate.group(0)])
    # Later automatic releases do not falsify these dated statements.
    assert _release_overclaims(_page("README.md") + "\n" + arch) == []
    # The page records why its v0.11.1 snapshot is not a live current claim.
    assert "Release status is live external state" in arch
    assert "consult GitHub Releases, PyPI and npm for current latest/availability" in arch


def _latency_scope_violations(text: str) -> list[str]:
    """Return why a latency page copy fails to label its historical scope."""
    flat = _plain(text).replace("**", "")
    required = (
        "Hook latency, measured (historical PACT v4.8.36, 2026-12-03)",
        "PACT v4.8.36 on 2026-12-03",
        "not current PACT v4.9.12 or DSH runtime latency",
        "five hooks ran on every PreToolUse Edit frame; since the v4.9.4 absorb there are six",
        "acceptance_stall_launcher",
        "have not been re-measured on later pins",
    )
    return [f"missing historical scope: {claim!r}" for claim in required if claim not in flat]


def test_t02_latency_is_dated_historical_and_not_current_runtime_latency() -> None:
    latency = _page("docs/latency.md")
    assert _latency_scope_violations(latency) == []
    readme = _plain(_page("README.md")).replace("**", "")
    for claim in (
        "Latency (historical measurement)",
        "PACT v4.8.36 on 2026-12-03",
        "not DSH runtime latency",
        "six since the v4.9.4 absorb added acceptance_stall_launcher",
    ):
        assert claim in readme, claim
    # Negative controls: a current-runtime title or stripped date fails, and so
    # does a README sentence presenting the numbers as current.
    mutated = latency.replace(
        "# Hook latency, measured (historical PACT v4.8.36, 2026-12-03)",
        "# Hook latency, measured: current PACT v4.9.12 DSH runtime latency",
    ).replace("PACT v4.8.36 on 2026-12-03", "today's runtime")
    assert _latency_scope_violations(mutated)
    plain_readme = _plain(_normalise(_page("README.md"))).replace("**", "")
    assert "Latency (historical measurement)" in plain_readme
    assert "PACT v4.8.36 on 2026-12-03" in plain_readme
    mutated_readme = (plain_readme
        .replace("Latency (historical measurement)", "Latency (current runtime)")
        .replace("PACT v4.8.36 on 2026-12-03", "PACT v4.9.12 today"))
    assert "Latency (historical measurement)" not in mutated_readme
    assert "PACT v4.8.36 on 2026-12-03" not in mutated_readme


def test_t06_generic_mcp_is_t0_implemented_not_t1_planned() -> None:
    roadmap = _page("docs/roadmap.md")
    assert "T0 implemented (G-17 amended to T0 only; no T1 claim)" in roadmap
    assert "T0 implemented / T1 planned" not in roadmap
    assert "plan says T1 — mismatch open" not in roadmap
    assert "T0 advisory only; plan says T1" not in roadmap
    assert "amended to T0 in code and docs" in _normalise(roadmap)

    def generic_row_is_honest(text: str) -> bool:
        rows = [line for line in text.splitlines() if line.startswith("| Declared tier |")]
        assert rows
        return "T1 planned" not in rows[0] and "T0 implemented" in rows[0]

    assert generic_row_is_honest(roadmap)
    assert not generic_row_is_honest(roadmap.replace(
        "T0 implemented (G-17 amended to T0 only; no T1 claim)",
        "T0 implemented / T1 planned",
    ))


def _measured_counts(payload: dict) -> dict[str, int]:
    registry = payload["registry"]
    return {
        "registrations": int(registry["registrations"]),
        "events": int(registry["events"]),
        "modules": int(registry["modules"]),
        "async": sum(1 for module in payload["modules"] if module.get("async")),
        "reachable": int(payload["event_coverage"]["reachable"]),
        "coverage_registrations": int(payload["event_coverage"]["registrations"]),
    }


def _readme_count_violations(text: str, measured: dict[str, int]) -> list[str]:
    flat = _plain(text).replace("**", "")
    expected = (
        f"{measured['registrations']} registrations on {measured['events']} manifest event names",
        f"{measured['modules']} modules, {measured['async']} async",
        f"event coverage {measured['reachable']}/{measured['coverage_registrations']} registrations reachable",
        "1 declared unsupported",
    )
    return [claim for claim in expected if claim not in flat]


def test_t07_measured_counts_match_fresh_isolated_doctor_and_are_dated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from pact_harness import cli
    from pact_harness.adapters.dsh import DshAdapter
    from pact_harness.runtime.registry import HookRegistry

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PACT_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh"))
    for marker in ("PACT_ADAPTER", "DSH_SESSION_ID", "DSH_PROFILE", "CLAUDE_PLUGIN_ROOT", "CLAUDE_CONFIG_DIR"):
        monkeypatch.delenv(marker, raising=False)
    # Readiness fails closed: this census test needs the mounted-host evidence
    # a live session records, independent of the README counts it measures.
    record = tmp_path / "state" / "pact-harness" / "dsh-activation.json"
    record.parent.mkdir(parents=True)
    record.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "mode": "shadow",
                "enforceGates": ["merge_guard_pre", "git_commit_check"],
                "gates": {},
                "tools": {
                    "capturedAt": "2026-12-02T00:00:00Z",
                    "scope": "agent",
                    "names": list(DshAdapter.required_agent_tools),
                },
                "services": {"agentTeams": True, "subagents": True, "tools": True},
            }
        )
    )
    code = cli.main(["doctor", "--json", "--adapter", "dsh"])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    payload = json.loads(captured.out)
    measured = _measured_counts(payload)
    # Independent cross-checks: the registry and the shipped catalog/matrix are
    # the sources the doctor reads; a stale count here fails before any prose.
    registry = HookRegistry.from_plugin_root(harness_root() / "vendor/pact-plugin/pact-plugin")
    assert measured["registrations"] == len(registry.registrations)
    assert measured["events"] == len(registry.events)
    observed = json.loads((harness_root() / "adapters/dsh/lib/tool-catalog.json").read_text(encoding="utf-8"))["observed"]
    profile = payload["claim_matrix"]["summary"]["evidence_profile"]
    catalog_summary = payload["tool_catalog"]["summary"]
    assert catalog_summary["declared"] == 64
    assert catalog_summary["aliases"] == 3
    assert observed == {
        "dshVersion": "0.2.2-rc.5", "profile": "pact", "agentPreset": None,
        "captureScope": "sdk-bindings", "at": "2026-12-02",
    }
    assert profile == observed
    readme = _page("README.md")
    assert "Measured in an isolated hermetic" in readme
    assert "on 2026-12-17" in readme
    assert "harness 0.11.1" in readme
    assert _readme_count_violations(readme, measured) == []
    # Negative control: a page claiming one more registration than the fresh
    # doctor output is rejected, not silently accepted.
    invented = readme.replace(
        f"{measured['registrations']} registrations on", f"{measured['registrations'] + 1} registrations on", 1
    )
    assert _readme_count_violations(invented, measured)
    # Roadmap: count-bearing statements carry their fresh/dated qualification.
    roadmap = _page("docs/roadmap.md")
    assert f"all {measured['registrations']} registrations" in roadmap
    assert f"event coverage: {measured['reachable']}/{measured['coverage_registrations']} registrations reachable, 1 declared unsupported" in _plain(roadmap)
    assert "Fresh isolated measurement on 2026-12-17" in roadmap
    assert "the matrix has **15 rows** (13 gates + 2 policies)" in roadmap
    matrix_rows = json.loads((harness_root() / "docs/conformance/gate-matrix.json").read_text(encoding="utf-8"))["rows"]
    assert len(matrix_rows) == 15
    # Negative control: stale/invented roadmap counts do not satisfy the
    # measured claim strings.
    stale = roadmap.replace(f"all {measured['registrations']} registrations", "all 34 registrations")
    assert f"all {measured['registrations']} registrations" not in stale
    assert "the matrix has **15 rows** (13 gates + 2 policies)" not in stale.replace("15 rows", "14 rows")

    def matrix_count_claim_matches(text: str, count: int) -> bool:
        return f"the matrix has **{count} rows** (13 gates + 2 policies)" in text

    assert matrix_count_claim_matches(roadmap, len(matrix_rows))
    assert not matrix_count_claim_matches(roadmap.replace("15 rows", "16 rows"), len(matrix_rows))


def test_round1_review_corrections_are_documented_truthfully() -> None:
    """Round-35 truth: the accepted two-phase archive mode and bounded exception contract is controlling; Round-34 and earlier are labelled history, newest-final proof authority is generic, and all carried merged and product corrections remain intact."""
    readme = _plain(_page("README.md"))
    dsh = _plain(_page("docs/platforms/dsh.md"))
    plan = _plain(_page("docs/plans/dsh-behavioral-parity-remediation.md"))
    gate = json.loads(_page("docs/conformance/gate-matrix.json"))
    claim = json.loads(_page("docs/conformance/claim-matrix.json"))
    merge_w = _plain(gate["rows"][0]["witness"][0])
    merge_s = _plain(gate["rows"][0]["sideEffects"][1])
    worktree = _plain(gate["rows"][5]["witness"][2])
    d08_boundary_witness = _plain(gate["rows"][11]["witness"][0])
    d08_product_blocker = _plain(gate["rows"][11]["promotion"]["blockedBy"][0])
    d7_runtime_witness = _plain(gate["rows"][12]["witness"][0])
    f05_boundary_witness = _plain(gate["rows"][12]["witness"][1])
    f05_product_blocker = _plain(gate["rows"][12]["promotion"]["blockedBy"][0])
    d7_runtime_blocker = _plain(gate["rows"][12]["promotion"]["blockedBy"][1])
    veto = _plain(claim["capabilities"]["control.tool.veto"]["honestLimit"])
    turn = _plain(claim["capabilities"]["control.turn.block"]["honestLimit"])
    stop = _plain(claim["capabilities"]["event.agent.stop"]["honestLimit"])

    def require(label: str, surface: str, claims: Iterable[str]) -> None:
        missing = _missing(surface, claims)
        assert not missing, label + " missing:\n" + "\n".join(missing)

    # Revision 38 section 47 is the only controlling addendum; Revision 37 section 46 and earlier are dated history.
    assert plan.startswith("# DSH Behavioral Parity Remediation Plan (Revision 41)")
    assert plan.count("Revision 41 and Section 50 control ") == 1
    r23_history = plan.index("## 36. Revision 27 Addendum")
    r24_history = plan.index("## 37. Revision 28 Addendum")
    r26_history = plan.index("## 38. Revision 29 Addendum")
    r27_history = plan.index("## 39. Revision 30 Addendum")
    r28_history = plan.index("## 40. Revision 31 Addendum")
    r29_history = plan.index("## 41. Revision 32 Addendum")
    r30_history = plan.index("## 42. Revision 33 Addendum")
    r31_history = plan.index("## 43. Revision 34 Addendum")
    r32_history = plan.index("## 44. Revision 35 Addendum")
    r33_history = plan.index("## 45. Revision 36 Addendum")
    r34_history = plan.index("## 46. Revision 37 Addendum")
    r35_history = plan.index("## 47. Revision 38 Addendum")
    r36_history = plan.index("## 48. Revision 39 Addendum")
    current = plan.index("## 49. Revision 40 Addendum")
    assert r23_history < r24_history < r26_history < r27_history < r28_history < r29_history < r30_history < r31_history < r32_history < r33_history < r34_history < r35_history < r36_history < current
    assert plan.count("## 36. Revision 27 Addendum") == 1
    assert plan.count("## 37. Revision 28 Addendum") == 1
    assert plan.count("## 38. Revision 29 Addendum") == 1
    assert plan.count("## 39. Revision 30 Addendum") == 1
    assert plan.count("## 40. Revision 31 Addendum") == 1
    assert plan.count("## 41. Revision 32 Addendum") == 1
    assert plan.count("## 42. Revision 33 Addendum") == 1
    assert plan.count("## 43. Revision 34 Addendum") == 1
    assert plan.count("## 44. Revision 35 Addendum") == 1
    assert plan.count("## 45. Revision 36 Addendum") == 1
    assert plan.count("## 46. Revision 37 Addendum") == 1
    assert plan.count("## 47. Revision 38 Addendum") == 1
    assert plan.count("## 48. Revision 39 Addendum") == 1
    assert plan.count("## 49. Revision 40 Addendum") == 1
    assert "controlling Round-23" not in plan[plan.index("**Status:**"):plan.index("**Work item:**")]
    plan_r23_history = plan[r23_history:r24_history]
    plan_r24_history = plan[r24_history:r26_history]
    plan_r26_history = plan[r26_history:r27_history]
    plan_r27_history = plan[r27_history:r28_history]
    plan_r28_history = plan[r28_history:r29_history]
    plan_r29_history = plan[r29_history:r30_history]
    plan_r30_history = plan[r30_history:r31_history]
    plan_r31_history = plan[r31_history:r32_history]
    plan_r32_history = plan[r32_history:r33_history]
    plan_r33_history = plan[r33_history:r34_history]
    plan_r34_history = plan[r34_history:r35_history]
    plan_r35_history = plan[r35_history:r36_history]
    plan_r36_history = plan[r36_history:current]
    # plan_current retains all carried-forward accepted truth plus the
    # labelled historical records and the controlling Round-35 section;
    # controlling assertions use only the active Revision 38 section.
    plan_current = plan[r24_history:]
    plan_controlling = plan[current:]
    for historical_round in (plan_r23_history, plan_r24_history, plan_r26_history, plan_r27_history, plan_r28_history, plan_r29_history, plan_r30_history, plan_r31_history, plan_r32_history, plan_r33_history, plan_r34_history, plan_r35_history, plan_r36_history):
        assert "(historical; superseded by Revision 41 §50)" in historical_round
    assert "(historical; superseded by Revision 41 §50)" in plan_r31_history[:300]
    assert "At that earlier Round-23 freeze, Revision 27 was the controlling truth reconciliation recorded below." in plan_r23_history
    assert "At that earlier freeze Revision 28 was the controlling Round-24 truth reconciliation" in plan_r24_history
    assert "At the earlier Round-26 freeze, Revision 29 was the controlling truth reconciliation after fresh review" in plan_r26_history
    assert "At the earlier Round-27 freeze, Revision 30 was the controlling Round-27 reconciliation; this section is retained as historical record only." in plan_r27_history
    assert "At the earlier Round-28 freeze, Revision 31 was the controlling Round-28 truth and truth-test reconciliation" in plan_r28_history
    assert "At the earlier Round-29 freeze, Revision 32 was the controlling Round-29 truth and truth-test reconciliation for two accepted JavaScript-only product corrections; this section is retained as historical record only and superseded by Revision 41 §50." in plan_r29_history
    assert "At the earlier Round-30 freeze, Round-30 was the controlling truth and truth-test reconciliation for the accepted documentation-only correction RT29-DOC-01." in plan_r30_history
    assert "Round-30 is the controlling truth" not in plan_controlling
    assert "Round-35 is the controlling truth and truth-test reconciliation for two confirmed P3 archive-writer truth-contract defects on the integrated PR #64 branch: F-R34-SEC-01, mode-check ordering, and D-R34-01, exception-contract overstatement." in plan_r35_history
    assert "**Historical Round-34 status record" in plan_r34_history and "Round-34 is the controlling truth" in plan_r34_history
    assert "Round-34 is the controlling truth" not in plan_controlling
    assert "Round-33 is the controlling truth" not in plan_controlling
    assert "Round-33 was the controlling truth and truth-test reconciliation for anchored evidence-archive hardening on the integrated PR #64 branch." in plan_r33_history
    assert "Round-32 is the controlling truth" not in plan_controlling
    assert "At the earlier Round-32 freeze, Round-32 was the controlling truth" in plan_r32_history
    assert "its absolute archive wording is withdrawn and corrected by Revision 41 §50" in plan_r32_history
    assert "At the earlier Round-31 freeze, Round-31 was the controlling truth and truth-test reconciliation for the merged PR #64 delivery." in plan_r31_history
    assert "Round-31 introduces no new gate verdict, parity verdict or promotion" in plan_r31_history
    assert "Round-33 changes only Python evidence-generation archive tooling and its focused tests" in plan_r33_history
    assert "Round-34 changes only seven active docstrings in tools/parity_evidence/archive.py" in plan_r34_history
    assert "Round-35 changes only archive.py docstring accuracy and focused owned regression tests plus truth records and guards" in plan_r35_history
    assert "Round-32 changes no JavaScript or Python adapter product code" in plan_r32_history
    assert "Round-31 was the controlling truth" not in plan_controlling
    assert "The Round-24 and Round-26 substantive landed truth and the Round-27 diagnostic provenance behavior remain carried forward." in plan_current
    assert "Revision 32 is the controlling Round-29" not in plan_controlling
    assert "Round-29 is the controlling truth" not in plan_controlling
    assert "Revision 30 was the controlling Round-27" not in plan_controlling
    assert "Revision 29 was the controlling Round-26" not in plan_controlling
    assert plan.count(")in-state") == 0
    assert plan.count("§37)in-") == 0

    surfaces = {
        "README": readme, "DSH": dsh, "plan": plan_current, "merge witness": merge_w,
        "merge side effects": merge_s, "veto": veto,
    }
    # Every controlling narrative names the merged Round-31 delivery alongside the retained historical Round-30 record, bounded non-promotion and the generic final-official proof condition. Earlier specifics remain in labelled history.
    assert "Round 24 addresses PR #64 peer-review findings" in plan_r24_history
    assert "PR #64 peer-review" not in plan_controlling
    for label, surface in surfaces.items():
        assert "Round-30" in surface, label
        assert "Round-31" in surface, label
        assert "gate verdict" in surface or "gate verdicts" in surface, label
        assert "parity verdict" in surface or "parity verdicts" in surface, label
        assert "promotion" in surface, label
        assert "newest final official emitted-and-audited" in surface or "newest final official emitted and audited" in surface, label
        assert "exact frozen delivery source tree" in surface or "exact frozen merged delivery source tree" in surface, label
        assert "newest final official emitted-and-audited evidence" in surface or label in ("merge witness", "merge side effects", "veto"), label
        for stale_dated_current in [
            "Only the final official emitted-and-audited Round-24 receipts on the exact frozen Round-24 source tree establish current measured counts",
            "Only the final official emitted-and-audited Round-23 receipts on the exact frozen Round-23 source tree establish current measured counts",
            "Current proof is only the final official Round-24 generation",
            "final official emitted-and-audited Round-24 EV-RUNTIME-F01-ARMS receipt establishes the current condition",
        ]:
            assert stale_dated_current not in surface, (label, stale_dated_current)

    # The current plan is self-contained for the corrected background-job honesty and retained EXT-F04 boundary.
    require("plan current F-ARCH-02", plan_current, [
        "F-ARCH-02 corrects a contradiction found in PR #64 review without retroactively weakening the original user/model-visible honesty requirement.",
        "Missing, throwing or rejecting job services emit only structured operator/developer deps.logger.warn diagnostics (JOBS_SERVICE_UNAVAILABLE).",
        "Job entries remain null and background_tasks is simply omitted, never fabricated absence and never a user/model-visible nonfatal diagnostic.",
        "No notify, inject, steer, prompt or other user/model-visible warning is delivered.",
        "The installed DSH Agent inject channel queues context for a later pre-step and does not wake an idle or turn-stopping session",
        "Accordingly the original stronger criterion is **not met as delivered**: installed DSH provides no safe non-waking idle user/model-visible warning channel.",
        "The requirement is recorded honestly as a documented external host/channel limitation alongside EXT-F04 reachability, not deleted, renamed as met, or converted into a positive parity claim.",
        "Owned projection, gating and operator-log facts remain landed.",
        "This is truthful documentation remediation only, not an implemented visible-warning product repair, and no verdict is renamed or upgraded by it.",
        "acceptance_stall_launcher and validate_handoff remain shadow, blocked and ineligible.",
    ])
    assert "no semantic model-visible diagnostic" not in plan_current
    assert "emits a user-visible warning" not in plan_current
    assert "marks F-ARCH-02 fixed" not in plan_current

    # Stopped foreground results fail closed raw and cannot retire a pinned merge token.
    require("plan current R-01", plan_current, [
        "The landed correction makes affirmative foreground normalization stopped-free only: any own stopped property on the nested installed bash or pwsh foreground DTO, regardless of its value or type, fails closed to the untouched raw wrapped {value} result and never retires a pinned token.",
        "This includes present falsey, empty or unexpected values, not merely recognized truthy stop strings.",
        "The strict descriptor-only, closed-field, stream, sandbox and legacy affirmative contracts are otherwise unchanged.",
        "The separate terminal_send closed five-field schema already rejects stopped and was not changed.",
        "A new real pinned merge_guard regression confirms a stopped outcome keeps the token active.",
    ])
    require("README stopped normalization", readme, [
        "stopped-free: any own stopped property on that rich installed DTO, even a string such as user or tool call aborted accompanying exitCode: 0, is non-affirmative and stays the untouched wrapped raw value, so it never retires a pinned merge token.",
        "terminal_send has its own closed five-field foreground schema, which rejects stopped as an unknown key; the other strict descriptor, field, stream and sandbox rules are unchanged.",
    ])
    require("DSH stopped normalization", dsh, [
        "Foreground shell result normalization is affirmative only for a stopped-free rich DTO: any own stopped property on the nested installed bash or pwsh foreground result, regardless of value or type (including strings such as user or tool call aborted with exitCode 0), fails closed to the untouched raw wrapped result and never retires a pinned merge token",
        "the strict descriptor-only, closed-field, stream, sandbox and legacy affirmative contracts and terminal_send's separate closed five-field foreground schema are unchanged.",
    ])
    assert "optional stopped" not in readme
    assert "optional stopped" not in dsh
    assert "stopped: string" not in veto
    assert "retires the token even when stopped" not in merge_w

    # The canonical matrix detail is identical on the three surfaces that carry it.
    canonical = [
        "Round-24 records PR #64 peer-review truth remediation and its landed tracked corrections without changing any gate verdict, parity verdict or promotion.",
        "Foreground shell result normalization is affirmative only for a stopped-free rich DTO: any own stopped property on the nested installed bash or pwsh foreground result, regardless of value or type (including strings such as user or tool call aborted with exitCode 0), fails closed to the untouched raw wrapped result and never retires a pinned merge token",
        "F-ARCH-02 is corrected without weakening its original user/model-visible honesty requirement: missing, throwing or rejecting job services emit only structured operator/developer deps.logger.warn diagnostics (JOBS_SERVICE_UNAVAILABLE); job entries remain null and background_tasks is simply omitted, and no notify, inject, steer, prompt or other user/model-visible nonfatal diagnostic is delivered.",
        "Installed DSH provides no safe non-waking idle user/model-visible warning channel, so that original stronger requirement remains UNMET as delivered and is recorded as a documented external host/channel limitation alongside EXT-F04 live reachability.",
        "This is truthful documentation remediation, not an implemented visible-warning repair, and it does not rename or upgrade any verdict.",
        "boundedTaskField truncation excludes a dangling high surrogate before the ellipsis instead of emitting a lone surrogate",
        "task-mirror hook additions preserve an own metadata key named __proto__ as an own data property",
        "HarnessWorker spawn errors reject startup with a typed WorkerSpawnError (reasonCode worker_spawn_failed) without crashing the host, with per-attempt owned-child cleanup",
        "foreign pinned-owner verification compares a valid recorded process_key start token with the observed live start and treats a valid mismatch as positive PID reuse while malformed, ambiguous or unobservable token evidence remains unknown/preserve",
        "project-memory guard managed-block recognition follows the pinned Markdown boundary grammar for HTML blocks and fences conservatively and never writes through uncertain boundaries",
        "mergeOwnership accepts only an exact validated canonical foreign block before splice.",
        "These are bounded corrections and claims, not universal regex, process-tree, host-visibility or product-parity guarantees.",
    ]
    for label, surface in [("merge witness", merge_w), ("merge side effects", merge_s), ("veto", veto)]:
        require(label + " canonical R24", surface, canonical)
        assert "Round-23" in surface, label
        assert "no current final official emitted-and-audited F01 receipt exists" in surface, label
        if label in ("merge witness", "merge side effects"):
            active_prefix = surface.split("Round-33 is the controlling truth", 1)[0]
            assert "eligible:true" not in active_prefix and "eligible: true" not in active_prefix, label
        else:
            # Non-D2 veto retains its gate-specific original wording; the
            # append-only PR65 clarification scopes the referenced D2 fact.
            assert surface.endswith(_PR65_PART_A_SCOPE_CLARIFICATION), label
    # The canonical matrix detail is asserted explicitly on each carrying surface, including its bounded scope.
    # This keeps the governing truth independently bound to merge witness, merge side effects and veto.
    assert "Round-24 records PR #64 peer-review truth remediation and its landed tracked corrections without changing any gate verdict, parity verdict or promotion." in merge_w, "merge witness canonical R24 detail"
    assert "Foreground shell result normalization is affirmative only for a stopped-free rich DTO: any own stopped property on the nested installed bash or pwsh foreground result, regardless of value or type (including strings such as user or tool call aborted with exitCode 0), fails closed to the untouched raw wrapped result and never retires a pinned merge token" in merge_w, "merge witness canonical R24 detail"
    assert "F-ARCH-02 is corrected without weakening its original user/model-visible honesty requirement: missing, throwing or rejecting job services emit only structured operator/developer deps.logger.warn diagnostics (JOBS_SERVICE_UNAVAILABLE); job entries remain null and background_tasks is simply omitted, and no notify, inject, steer, prompt or other user/model-visible nonfatal diagnostic is delivered." in merge_w, "merge witness canonical R24 detail"
    assert "Installed DSH provides no safe non-waking idle user/model-visible warning channel, so that original stronger requirement remains UNMET as delivered and is recorded as a documented external host/channel limitation alongside EXT-F04 live reachability." in merge_w, "merge witness canonical R24 detail"
    assert "This is truthful documentation remediation, not an implemented visible-warning repair, and it does not rename or upgrade any verdict." in merge_w, "merge witness canonical R24 detail"
    assert "boundedTaskField truncation excludes a dangling high surrogate before the ellipsis instead of emitting a lone surrogate" in merge_w, "merge witness canonical R24 detail"
    assert "task-mirror hook additions preserve an own metadata key named __proto__ as an own data property" in merge_w, "merge witness canonical R24 detail"
    assert "HarnessWorker spawn errors reject startup with a typed WorkerSpawnError (reasonCode worker_spawn_failed) without crashing the host, with per-attempt owned-child cleanup" in merge_w, "merge witness canonical R24 detail"
    assert "foreign pinned-owner verification compares a valid recorded process_key start token with the observed live start and treats a valid mismatch as positive PID reuse while malformed, ambiguous or unobservable token evidence remains unknown/preserve" in merge_w, "merge witness canonical R24 detail"
    assert "project-memory guard managed-block recognition follows the pinned Markdown boundary grammar for HTML blocks and fences conservatively and never writes through uncertain boundaries" in merge_w, "merge witness canonical R24 detail"
    assert "mergeOwnership accepts only an exact validated canonical foreign block before splice." in merge_w, "merge witness canonical R24 detail"
    assert "These are bounded corrections and claims, not universal regex, process-tree, host-visibility or product-parity guarantees." in merge_w, "merge witness canonical R24 detail"
    assert "Round-24 records PR #64 peer-review truth remediation and its landed tracked corrections without changing any gate verdict, parity verdict or promotion." in merge_s, "merge side effects canonical R24 detail"
    assert "Foreground shell result normalization is affirmative only for a stopped-free rich DTO: any own stopped property on the nested installed bash or pwsh foreground result, regardless of value or type (including strings such as user or tool call aborted with exitCode 0), fails closed to the untouched raw wrapped result and never retires a pinned merge token" in merge_s, "merge side effects canonical R24 detail"
    assert "F-ARCH-02 is corrected without weakening its original user/model-visible honesty requirement: missing, throwing or rejecting job services emit only structured operator/developer deps.logger.warn diagnostics (JOBS_SERVICE_UNAVAILABLE); job entries remain null and background_tasks is simply omitted, and no notify, inject, steer, prompt or other user/model-visible nonfatal diagnostic is delivered." in merge_s, "merge side effects canonical R24 detail"
    assert "Installed DSH provides no safe non-waking idle user/model-visible warning channel, so that original stronger requirement remains UNMET as delivered and is recorded as a documented external host/channel limitation alongside EXT-F04 live reachability." in merge_s, "merge side effects canonical R24 detail"
    assert "This is truthful documentation remediation, not an implemented visible-warning repair, and it does not rename or upgrade any verdict." in merge_s, "merge side effects canonical R24 detail"
    assert "boundedTaskField truncation excludes a dangling high surrogate before the ellipsis instead of emitting a lone surrogate" in merge_s, "merge side effects canonical R24 detail"
    assert "task-mirror hook additions preserve an own metadata key named __proto__ as an own data property" in merge_s, "merge side effects canonical R24 detail"
    assert "HarnessWorker spawn errors reject startup with a typed WorkerSpawnError (reasonCode worker_spawn_failed) without crashing the host, with per-attempt owned-child cleanup" in merge_s, "merge side effects canonical R24 detail"
    assert "foreign pinned-owner verification compares a valid recorded process_key start token with the observed live start and treats a valid mismatch as positive PID reuse while malformed, ambiguous or unobservable token evidence remains unknown/preserve" in merge_s, "merge side effects canonical R24 detail"
    assert "project-memory guard managed-block recognition follows the pinned Markdown boundary grammar for HTML blocks and fences conservatively and never writes through uncertain boundaries" in merge_s, "merge side effects canonical R24 detail"
    assert "mergeOwnership accepts only an exact validated canonical foreign block before splice." in merge_s, "merge side effects canonical R24 detail"
    assert "These are bounded corrections and claims, not universal regex, process-tree, host-visibility or product-parity guarantees." in merge_s, "merge side effects canonical R24 detail"
    assert "Round-24 records PR #64 peer-review truth remediation and its landed tracked corrections without changing any gate verdict, parity verdict or promotion." in veto, "veto canonical R24 detail"
    assert "Foreground shell result normalization is affirmative only for a stopped-free rich DTO: any own stopped property on the nested installed bash or pwsh foreground result, regardless of value or type (including strings such as user or tool call aborted with exitCode 0), fails closed to the untouched raw wrapped result and never retires a pinned merge token" in veto, "veto canonical R24 detail"
    assert "F-ARCH-02 is corrected without weakening its original user/model-visible honesty requirement: missing, throwing or rejecting job services emit only structured operator/developer deps.logger.warn diagnostics (JOBS_SERVICE_UNAVAILABLE); job entries remain null and background_tasks is simply omitted, and no notify, inject, steer, prompt or other user/model-visible nonfatal diagnostic is delivered." in veto, "veto canonical R24 detail"
    assert "Installed DSH provides no safe non-waking idle user/model-visible warning channel, so that original stronger requirement remains UNMET as delivered and is recorded as a documented external host/channel limitation alongside EXT-F04 live reachability." in veto, "veto canonical R24 detail"
    assert "This is truthful documentation remediation, not an implemented visible-warning repair, and it does not rename or upgrade any verdict." in veto, "veto canonical R24 detail"
    assert "boundedTaskField truncation excludes a dangling high surrogate before the ellipsis instead of emitting a lone surrogate" in veto, "veto canonical R24 detail"
    assert "task-mirror hook additions preserve an own metadata key named __proto__ as an own data property" in veto, "veto canonical R24 detail"
    assert "HarnessWorker spawn errors reject startup with a typed WorkerSpawnError (reasonCode worker_spawn_failed) without crashing the host, with per-attempt owned-child cleanup" in veto, "veto canonical R24 detail"
    assert "foreign pinned-owner verification compares a valid recorded process_key start token with the observed live start and treats a valid mismatch as positive PID reuse while malformed, ambiguous or unobservable token evidence remains unknown/preserve" in veto, "veto canonical R24 detail"
    assert "project-memory guard managed-block recognition follows the pinned Markdown boundary grammar for HTML blocks and fences conservatively and never writes through uncertain boundaries" in veto, "veto canonical R24 detail"
    assert "mergeOwnership accepts only an exact validated canonical foreign block before splice." in veto, "veto canonical R24 detail"
    assert "These are bounded corrections and claims, not universal regex, process-tree, host-visibility or product-parity guarantees." in veto, "veto canonical R24 detail"
    assert "Round-24" in readme and "Revision 28" in plan
    assert "this is not universal process-tree containment." in veto
    assert "this is not complete output capture or universal signal immunity." in readme
    assert "F-ARCH-02 is corrected without weakening its original user/model-visible honesty requirement" not in turn
    assert "any own stopped property" not in stop

    # Bounded product truth in the plan and dated hashes/counts remain scoped to the candidate.
    require("plan current bounded corrections", plan_current, [
        "boundedTaskField in the adapter avoids splitting an astral surrogate at the ellipsis boundary",
        "The existing 512-unit bound and control sanitization are retained.",
        "Task-mirror hook additions preserve an own metadata key named __proto__ as an own enumerable data property through defineProperty.",
        "HarnessWorker now reports spawn errors with a typed stable WorkerSpawnError (reasonCode worker_spawn_failed, with effective code/cause detail).",
        "Startup installs an immediate permanent child error listener; an error or exit racing startup wakes the terminal wait, clears owned state and rejects cleanly without an unhandled rejection or host crash.",
        "An error after warm startup is logged without discarding an otherwise healthy child.",
        "**PB-2**, Python warm SIGTERM SystemExit, is a pre-existing defect not fixed by Round 24, explicitly out of scope and left untouched.",
        "It is not closed_fixed, its verdict is not upgraded, and the limitation is reported candidly.",
        "This is POSIX darwin/linux/freebsd only; real ps lstart has disclosed one-second coarse resolution, so a same-second PID recycle can match and then fails safe as live/preserve, never as unsafe takeover.",
        "reconcile.js is unchanged: G-69 liveness reuse there suppresses only optional reconciliation and grants no ownership; Round 24 does not claim reconciled PID identity fixed.",
        "An uncertain boundary yields state unknown with reason prefix uncertain-markdown-boundary:; markers in prose inside HTML blocks type 1–5 yield unknown with markers-inside-html-block.",
        "a managed block wrapped in multiline HTML, a complete leading valid block followed by an unclosed fence, and uncertain boundaries.",
        "No exhaustive equivalence beyond tested classifications is claimed.",
        "mergeOwnership requires the exact canonical foreign bytes (foreign.block === foreignExact) and rejects leading or trailing injected junk, BOM, duplicate or malformed foreign blocks with foreign_block_not_canonical_exact before any splice.",
        "The guarantee is exact canonical validation at this merge boundary, not a general parser guarantee.",
    ])
    assert "Python warm SIGTERM SystemExit was fixed" not in plan_current
    assert "exhaustively equivalent to the pinned locator" not in plan_current
    assert "universal PID identity guarantee" not in plan_current

    # Dated candidate observations are present, consistently scoped, and never official predicates or eligibility.
    candidate_markers = [
        "Node 535 tests, 535 passed, 0 failed, 0 skipped", "31230.54 ms",
        "duration 103825.486 ms",
        "not official Round-24 evidence, receipt predicates, eligibility or a fresh complete official Round-24 pass count",
        "No Python product or test logic changed",
    ]
    for label, surface in [("plan", plan_current), ("merge witness", merge_w), ("merge side effects", merge_s), ("veto", veto)]:
        require(label + " candidate facts", surface, candidate_markers)
        assert "135/135" in surface and "46/46" in surface and "guard 31, integration 15" in surface, label
        assert "dated" in surface and "scoped" in surface, label
        assert "official pass count established here" not in surface, label
    require("README candidate facts", readme, ["535 passed", "135/135", "46/46", "No Python product or test logic changed"])
    require("DSH candidate facts", dsh, candidate_markers)
    # Measured candidate source hashes are disclosed as dated candidate identity, not as the final source fingerprint.
    assert "9f311a1f45ee32bc36c7af1e0ac68b509cf5d7d6f59e0eea365e502bda060059" in readme, "README candidate hash"
    assert "a26ecedf84752ac900a7d9c4c2e01b9ee99c7cba83582775373abe06800d7059" in readme, "README candidate hash"
    assert "2b7482e6d7cbbe9be8bed3499087450910c8d2f4958ac30a902ae637d31cdfb5" in readme, "README candidate hash"
    assert "9212d48f2d1ff4a6584fd15d12ec07951aa7c14aa7101cff5b6521301f1cb6a0" in readme, "README candidate hash"
    assert "96f81a8f118b4696e722c50939d9a8c9139079272c17aa74ef03f179880beaff" in readme, "README candidate hash"
    assert "9f311a1f45ee32bc36c7af1e0ac68b509cf5d7d6f59e0eea365e502bda060059" in dsh, "DSH candidate hash"
    assert "a26ecedf84752ac900a7d9c4c2e01b9ee99c7cba83582775373abe06800d7059" in dsh, "DSH candidate hash"
    assert "2b7482e6d7cbbe9be8bed3499087450910c8d2f4958ac30a902ae637d31cdfb5" in dsh, "DSH candidate hash"
    assert "9212d48f2d1ff4a6584fd15d12ec07951aa7c14aa7101cff5b6521301f1cb6a0" in dsh, "DSH candidate hash"
    assert "96f81a8f118b4696e722c50939d9a8c9139079272c17aa74ef03f179880beaff" in dsh, "DSH candidate hash"
    assert "9f311a1f45ee32bc36c7af1e0ac68b509cf5d7d6f59e0eea365e502bda060059" in plan_current, "plan candidate hash"
    assert "a26ecedf84752ac900a7d9c4c2e01b9ee99c7cba83582775373abe06800d7059" in plan_current, "plan candidate hash"
    assert "2b7482e6d7cbbe9be8bed3499087450910c8d2f4958ac30a902ae637d31cdfb5" in plan_current, "plan candidate hash"
    assert "9212d48f2d1ff4a6584fd15d12ec07951aa7c14aa7101cff5b6521301f1cb6a0" in plan_current, "plan candidate hash"
    assert "96f81a8f118b4696e722c50939d9a8c9139079272c17aa74ef03f179880beaff" in plan_current, "plan candidate hash"
    assert "9f311a1f45ee32bc36c7af1e0ac68b509cf5d7d6f59e0eea365e502bda060059" in merge_w, "merge witness candidate hash"
    assert "a26ecedf84752ac900a7d9c4c2e01b9ee99c7cba83582775373abe06800d7059" in merge_w, "merge witness candidate hash"
    assert "2b7482e6d7cbbe9be8bed3499087450910c8d2f4958ac30a902ae637d31cdfb5" in merge_w, "merge witness candidate hash"
    assert "9212d48f2d1ff4a6584fd15d12ec07951aa7c14aa7101cff5b6521301f1cb6a0" in merge_w, "merge witness candidate hash"
    assert "96f81a8f118b4696e722c50939d9a8c9139079272c17aa74ef03f179880beaff" in merge_w, "merge witness candidate hash"
    assert "9f311a1f45ee32bc36c7af1e0ac68b509cf5d7d6f59e0eea365e502bda060059" in merge_s, "merge side effects candidate hash"
    assert "a26ecedf84752ac900a7d9c4c2e01b9ee99c7cba83582775373abe06800d7059" in merge_s, "merge side effects candidate hash"
    assert "2b7482e6d7cbbe9be8bed3499087450910c8d2f4958ac30a902ae637d31cdfb5" in merge_s, "merge side effects candidate hash"
    assert "9212d48f2d1ff4a6584fd15d12ec07951aa7c14aa7101cff5b6521301f1cb6a0" in merge_s, "merge side effects candidate hash"
    assert "96f81a8f118b4696e722c50939d9a8c9139079272c17aa74ef03f179880beaff" in merge_s, "merge side effects candidate hash"
    assert "9f311a1f45ee32bc36c7af1e0ac68b509cf5d7d6f59e0eea365e502bda060059" in veto, "veto candidate hash"
    assert "a26ecedf84752ac900a7d9c4c2e01b9ee99c7cba83582775373abe06800d7059" in veto, "veto candidate hash"
    assert "2b7482e6d7cbbe9be8bed3499087450910c8d2f4958ac30a902ae637d31cdfb5" in veto, "veto candidate hash"
    assert "9212d48f2d1ff4a6584fd15d12ec07951aa7c14aa7101cff5b6521301f1cb6a0" in veto, "veto candidate hash"
    assert "96f81a8f118b4696e722c50939d9a8c9139079272c17aa74ef03f179880beaff" in veto, "veto candidate hash"
    for label, surface in [("README", readme), ("DSH", dsh), ("plan", plan_current), ("merge witness", merge_w), ("merge side effects", merge_s), ("veto", veto)]:
        wrong = surface.replace("not official Round-24 evidence", "official Round-24 evidence")
        assert wrong != surface if "not official Round-24 evidence" in surface else True, label
    # Candidate counts and scoping are explicit on each narrative surface.
    assert "Node 535 tests, 535 passed, 0 failed, 0 skipped" in plan_current, "plan scoped candidate fact"
    assert "31230.54 ms" in plan_current, "plan scoped candidate fact"
    assert "duration 103825.486 ms" in plan_current, "plan scoped candidate fact"
    assert "not official Round-24 evidence, receipt predicates, eligibility or a fresh complete official Round-24 pass count" in plan_current, "plan scoped candidate fact"
    assert "No Python product or test logic changed" in plan_current, "plan scoped candidate fact"
    assert "Node 535 tests, 535 passed, 0 failed, 0 skipped" in merge_w, "merge witness scoped candidate fact"
    assert "31230.54 ms" in merge_w, "merge witness scoped candidate fact"
    assert "duration 103825.486 ms" in merge_w, "merge witness scoped candidate fact"
    assert "not official Round-24 evidence, receipt predicates, eligibility or a fresh complete official Round-24 pass count" in merge_w, "merge witness scoped candidate fact"
    assert "No Python product or test logic changed" in merge_w, "merge witness scoped candidate fact"
    assert "Node 535 tests, 535 passed, 0 failed, 0 skipped" in merge_s, "merge side effects scoped candidate fact"
    assert "31230.54 ms" in merge_s, "merge side effects scoped candidate fact"
    assert "duration 103825.486 ms" in merge_s, "merge side effects scoped candidate fact"
    assert "not official Round-24 evidence, receipt predicates, eligibility or a fresh complete official Round-24 pass count" in merge_s, "merge side effects scoped candidate fact"
    assert "No Python product or test logic changed" in merge_s, "merge side effects scoped candidate fact"
    assert "Node 535 tests, 535 passed, 0 failed, 0 skipped" in veto, "veto scoped candidate fact"
    assert "31230.54 ms" in veto, "veto scoped candidate fact"
    assert "duration 103825.486 ms" in veto, "veto scoped candidate fact"
    assert "not official Round-24 evidence, receipt predicates, eligibility or a fresh complete official Round-24 pass count" in veto, "veto scoped candidate fact"
    assert "No Python product or test logic changed" in veto, "veto scoped candidate fact"
    assert "Node 535 tests, 535 passed, 0 failed, 0 skipped" in dsh, "DSH scoped candidate fact"
    assert "31230.54 ms" in dsh, "DSH scoped candidate fact"
    assert "duration 103825.486 ms" in dsh, "DSH scoped candidate fact"
    assert "not official Round-24 evidence, receipt predicates, eligibility or a fresh complete official Round-24 pass count" in dsh, "DSH scoped candidate fact"
    assert "No Python product or test logic changed" in dsh, "DSH scoped candidate fact"
    assert "535 passed" in readme, "README scoped candidate fact"
    assert "135/135" in readme, "README scoped candidate fact"
    assert "46/46" in readme, "README scoped candidate fact"
    assert "No Python product or test logic changed" in readme, "README scoped candidate fact"
    assert "not official Round-24 evidence" in plan_current
    assert "not official Round-24 evidence" in veto
    mut_candidate = plan_current.replace("not official Round-24 evidence, receipt predicates, eligibility or a fresh complete official Round-24 pass count", "official Round-24 proof counts for every consumer")
    assert "official Round-24 proof counts for every consumer" in mut_candidate
    assert "not official Round-24 evidence, receipt predicates, eligibility or a fresh complete official Round-24 pass count" not in mut_candidate

    # Surgical whitespace attributes and the outstanding closure-author correction are described honestly.
    attrs = _plain(_page(".gitattributes"))
    assert "reviews/*.md whitespace=-blank-at-eol" in _page(".gitattributes")
    assert "review-phase2/*.md whitespace=-blank-at-eol" in _page(".gitattributes")
    assert "evidence/raw/EV-L8-015/state-diff.txt whitespace=-blank-at-eof" in _page(".gitattributes")
    assert "whitespace=-blank-at-eof" in _page(".gitattributes")
    require("plan current attributes", plan_current, [
        "reviews/*.md and review-phase2/*.md ignore blank-at-EOL whitespace, and evidence/raw/EV-L8-015/state-diff.txt ignores blank-at-EOF whitespace.",
        "These exact scoped rules cover 153 historical diagnostic findings without modifying archived review bytes or the hash-bound evidence file, and without any blanket whitespace disable for active source.",
        "The excluded closure markdown's blank line at EOF remains the closure author's correction.",
        "Round 24 records the attribute rule and scope only; it does not claim a measured clean final triple-dot diff-check or official closure result before those updates and final verification occur.",
    ])
    assert "archived review bytes were changed" not in plan_current
    assert "closure is verified clean" not in plan_current
    assert "blank-at-eol" in attrs and "blank-at-eof" in attrs
    assert "whitespace=trailing-space" not in _page(".gitattributes")

    # README and DSH carry the honesty correction explicitly and do not present logging as visible-warning repair.
    for label, surface in [("README", readme), ("DSH", dsh)]:
        assert "JOBS_SERVICE_UNAVAILABLE" in surface, label
        assert "F-ARCH-02" in surface, label
        assert "operator/developer" in surface or "operator log" in surface or "operator-log" in surface, label
        assert "background_tasks" in surface, label
        assert "UNMET as delivered" in surface or "unmet host/channel limit" in surface, label
        assert "documented external host/channel limitation" in surface, label
        assert "truthful documentation remediation" in surface, label
        assert "not an implemented visible-warning repair" in surface or "not implemented visible-warning repair" in surface or "not an implemented visible-warning product repair" in surface, label
    require("DSH F04 honesty correction", dsh, [
        "Missing, throwing or rejecting job services emit only structured operator/developer deps.logger.warn diagnostics (JOBS_SERVICE_UNAVAILABLE); job entries remain null and background_tasks is simply omitted, never fabricated absence and never a user/model-visible message.",
        "No notify, inject, steer, prompt or other user/model-visible nonfatal diagnostic is delivered.",
        "The earlier expectation that these services remain visible to the user or model is not retroactively weakened but is honestly UNMET as delivered: installed DSH provides no safe non-waking idle warning channel, so this stronger visibility requirement is recorded as an unmet external host/channel limitation alongside EXT-F04 live reachability.",
        "This is truthful documentation remediation, not an implemented visible-warning repair; it changes no verdict, parity or promotion.",
        "Current boundary evidence is only the newest final official emitted-and-audited EV-BOUND-F04 receipt bound to the exact frozen delivery source tree and commit: schemaVersion 2, comparison.result: match, all 32 emitted predicates true and bound to that source.",
    ])
    assert "remain visible JOBS_SERVICE_UNAVAILABLE diagnostics" not in dsh
    assert "visible to the user or model" in dsh
    assert "meets the stronger visibility requirement" not in dsh
    assert "no safe non-waking idle warning channel" in dsh
    require("README F-ARCH-02 honesty correction", readme, [
        "F-ARCH-02 is corrected without weakening its original user/model-visible honesty requirement",
        "missing, throwing or rejecting job services emit only structured operator/developer deps.logger.warn diagnostics (JOBS_SERVICE_UNAVAILABLE)",
        "job entries remain null and background_tasks is simply omitted, and no notify, inject, steer, prompt or other user/model-visible nonfatal diagnostic is delivered.",
        "Installed DSH provides no safe non-waking idle user/model-visible warning channel, so that original stronger requirement remains UNMET as delivered and is recorded as a documented external host/channel limitation alongside EXT-F04 live reachability.",
    ])

    # Governance proof labels: current Round 24, superseded Round 23 and earlier, no stale current label.
    proof_fields = {
        "merge witness": merge_w, "merge side effects": merge_s, "worktree": worktree,
        "validate_handoff D08 boundary witness": d08_boundary_witness, "validate_handoff D08 product blocker": d08_product_blocker,
        "D7 runtime witness": d7_runtime_witness, "D7 runtime blocker": d7_runtime_blocker,
        "F05 boundary witness": f05_boundary_witness, "F05 product blocker": f05_product_blocker,
        "veto": veto, "turn": turn, "stop": stop,
    }
    for label, surface in proof_fields.items():
        assert "newest final official emitted-and-audited" in surface or "newest final official emitted and audited" in surface, label
        assert "exact frozen delivery source tree" in surface, label
        for stale_current in [
            "Only the final official emitted-and-audited Round-23 receipts on the exact frozen Round-23 source tree establish current measured counts or eligibility",
            "only the final official emitted-and-audited Round-23 receipts establish actual measured counts",
            "Current proof is only the final official Round-23 generation",
            "final official emitted-and-audited Round-23 EV-RUNTIME-F01-ARMS receipt establishes the current condition",
            "only final emitted and audited Round-23 receipts establish actual measured counts",
            "Only the final official emitted-and-audited Round-24 receipts on the exact frozen Round-24 source tree establish current measured counts or eligibility",
            "Current proof is only the final official Round-24 generation",
            "final official emitted-and-audited Round-24 EV-RUNTIME-F01-ARMS receipt establishes the current condition",
            "final official emitted-and-audited Round-24 EV-BOUND-F04 receipt only when emitted and audited on the exact frozen Round-24 source tree",
        ]:
            assert stale_current not in surface, (label, stale_current)
    for label, surface in [("merge witness", merge_w), ("merge side effects", merge_s), ("veto", veto)]:
        assert "Round-23 official" in surface or "Round-23 was" in surface or "Round-23" in surface, label
        assert "Historical Round-23" in surface or "historical" in surface, label
        assert "superseded by Round-24" in surface or "superseded" in surface, label
    assert "The Round-23 official generation and all earlier official generations are superseded historical evidence" in plan_current or "The Round-23 official generation and all earlier official generations are superseded historical evidence" in _plain(_page("docs/plans/dsh-behavioral-parity-remediation.md"))
    assert "final-round24-" not in plan_controlling
    assert "final-round<NN>" in dsh
    assert "final-round<NN>" in plan_current or "final-round NN" in plan_current
    assert "final-round24-" not in dsh
    assert "final-round23-" not in dsh
    assert "plan revision 28" not in dsh
    assert "no future fingerprint, label, receipt hash, count or eligibility is hardcoded or anticipated as evidence here" in plan_r31_history
    assert "Only the lead freeze, official emission and audit can establish final Round-32 artifact hashes, counts, fingerprint or eligibility; none is anticipated or invented here." in plan_r32_history
    assert "no future fingerprint or label is hardcoded as evidence" in plan_r30_history
    assert "No final Round-28 count, fingerprint or receipt hash is anticipated here" in plan_r28_history
    assert "No final Round-29 count, fingerprint or receipt hash is anticipated here" in plan_r29_history
    assert "No final Round-30 count, fingerprint or receipt hash is anticipated here" in plan_r30_history
    assert "No final Round-31 count, fingerprint or receipt hash is anticipated here." in plan_r31_history
    assert "No final Round-32 count, fingerprint or receipt hash is anticipated here." in plan_r32_history or "none is anticipated or invented here." in plan_r32_history
    assert "Revision 27 is the controlling Round-24" not in plan
    assert "Revision 26 recorded the earlier accepted Round-22 corrections" not in plan

    # F-TR-01 remains human-maintained static governance; PR #65 demotes the
    # stored declaration to eligible:false with an explicit archived-R38 blocker.
    eligibility = "Promotion eligibility is human-maintained in the governance matrix, bound by owned docs and tests rather than enforced or verified by audit_receipts."
    for label, surface, eligibility_text in [
        ("README", readme, eligibility),
        ("DSH", dsh, "Promotion eligibility is human-maintained in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts."),
    ]:
        assert eligibility_text in surface, label
        count = surface.count(eligibility_text)
        assert count >= 1, label
        false_claim = "Promotion eligibility is verified by the evidence audit and tests."
        changed = surface.replace(eligibility_text, false_claim, 1)
        assert changed.count(eligibility_text) == count - 1 and false_claim in changed, label
        if count == 1:
            assert _missing(changed, [eligibility_text]) == [eligibility_text], label
    # Veto retains its original gate-specific F-TR-01 wording; the appended
    # PR65 clarification supplies the bounded D2 status without pasting D2 text.
    veto_eligibility = "Promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts."
    veto_count = veto.count(veto_eligibility)
    assert veto_count == 2
    false_veto_eligibility = "Promotion eligibility is verified by the evidence audit and tests."
    changed = veto.replace(veto_eligibility, false_veto_eligibility)
    assert changed != veto and false_veto_eligibility in changed
    assert changed.count(veto_eligibility) == 0 and changed.count(false_veto_eligibility) == veto_count
    assert _missing(changed, [veto_eligibility]) == [veto_eligibility]
    assert veto.endswith(_PR65_PART_A_SCOPE_CLARIFICATION)
    assert "merge_guard_pre keeps its actual enforced/proven runtime contract" not in veto
    for label, surface in [("README", readme), ("DSH", dsh), ("plan current", plan_current), ("veto", veto)]:
        compact = surface.replace("eligible: false", "eligible:false")
        assert "archived-R38-receipt" in compact and "eligible:false" in compact, label
        assert "supplies no current-source promotion proof" in surface or "supplies no current-source" in surface, label
    require("plan current governance", plan_current, [
        "F-TR-01 remains controlling: promotion.eligible: true is human-maintained static governance metadata bound by owned docs and tests, not verified or enforced by audit_receipts; gates.py checks static parity and blockers only; generic audit structure checks never establish whether eligibility is justified.",
        "The declarative Round-24 eligibility condition is justified only when final emitted and audited Round-24 evidence on the exact frozen tree supplies the required schema and match predicates.",
        "Stale, unaudited or mismatching evidence leaves the declaration unjustified and never rewrites the actual mode.",
        "The excluded supplementary claims sidecar, only when separately authorized after final freeze and emission, is a witness/provenance snapshot under plan revision 28 and audit run final-round24- plus the first eight hexadecimal characters of the live source fingerprint.",
        "It is never evidence, an oracle, source truth or closure authority and cannot change verdicts, eligibility, F-TR-01 or archived receipts.",
        "Live installed host jobs, live LLM steering and other explicitly UNOBSERVED reach remain unobserved; bounded tested behavior and honest external limits above are not universal guarantees.",
    ])
    assert "permanently stable documentation count" not in plan_current
    assert "audit_receipts verifies promotion eligibility" not in plan_current
    assert "Round-24 eligibility is human-computed from candidate counts" not in plan_current

    # Retained external limits and truth boundaries remain unmodified and never silently promoted.
    for label, surface in [("README", readme), ("DSH", dsh), ("merge witness", merge_w), ("veto", veto)]:
        limitation = "this is not complete output capture or universal signal immunity." if label == "README" else "this is not universal process-tree containment."
        assert limitation in surface, label
        overclaimed = surface.replace(limitation, "this guarantees universal containment and output delivery.")
        assert _missing(overclaimed, [limitation]) == [limitation], label
    no_once = "gives no exactly-once guarantee on a broken stream."
    for label, surface in [("README", readme), ("DSH", dsh), ("merge witness", merge_w), ("veto", veto)]:
        assert no_once in surface, label
        overclaimed_once = surface.replace(no_once, "ordinary delivery is exactly-once and always complete.")
        assert _missing(overclaimed_once, [no_once]) == [no_once], label
    # Current proof tokens bind each external limit to its actual official receipt family.
    assert "newest final official runtime receipt" in d7_runtime_witness and "EV-RUNTIME-D7-CALLS.json" in d7_runtime_witness
    assert "newest final official boundary receipt" in d08_boundary_witness and "EV-BOUND-D08.json" in d08_boundary_witness
    assert "newest final official boundary receipt" in f05_boundary_witness and "EV-BOUND-F05.json" in f05_boundary_witness
    assert "newest final official EV-RUNTIME-D7-CALLS" in d7_runtime_blocker and "comparison.result: match" in d7_runtime_blocker
    assert "newest final official EV-BOUND-D08" in d08_product_blocker and "comparison.result: match" in d08_product_blocker
    assert "newest final official EV-BOUND-F05" in f05_product_blocker and "comparison.result: match" in f05_product_blocker
    # Every external limit remains ineligible and never claims a graceful installed-host end.
    assert "ineligible" in d08_boundary_witness and "no graceful-turn-end claim" in d08_boundary_witness
    assert "ineligible" in d08_product_blocker and "no graceful-turn-end claim" in d08_product_blocker
    assert "ineligible" in d7_runtime_witness and "no graceful-turn-end claim" in d7_runtime_witness
    assert "ineligible" in d7_runtime_blocker and "no graceful-turn-end claim" in d7_runtime_blocker
    assert "ineligible" in f05_boundary_witness and "no graceful-turn-end claim" in f05_boundary_witness
    assert "ineligible" in f05_product_blocker and "no graceful-turn-end claim" in f05_product_blocker
    assert "shadow" in d08_boundary_witness and "blocked" in d08_boundary_witness
    assert "shadow" in d7_runtime_witness and "blocked" in d7_runtime_witness
    assert "shadow" in d7_runtime_blocker and "blocked" in d7_runtime_blocker
    assert "shadow, blocked and ineligible" in worktree
    assert "no installed-host patch" in plan_current or "patches no installed host" in plan_current
    assert "changes no product Python code" in plan_current
    assert "No Python product or test logic changed" in plan_current

    # R23 truth is retained as history only; no active claim cites R23 proof as current.
    assert "Historical Round-23 record" in readme
    assert "Historical Round-23 record" in dsh
    assert "Round-23 did not change resolver production code" in dsh
    assert "The Round-23 official generation and all earlier official generations are superseded historical evidence" in plan or "Round-23 official generation" in plan_current
    assert "Current proof is the final official Round-23 EV-RUNTIME-F01-ARMS receipt" not in readme
    assert "current proof is only final official Round-23 evidence" not in plan_current
    assert "current proof is only the final official emitted-and-audited Round-23 evidence on the exact frozen Round-23 source tree" not in readme
    assert "current proof is only the final official emitted-and-audited Round-23 evidence on the exact frozen Round-23 source tree" not in dsh
    for label, surface in [("README", readme), ("DSH", dsh), ("plan current", plan_current)]:
        for stale in ["Round-17c/dc", "guarantees universal containment", "optionally admits stopped", "fixed universal PID identity", "exhaustive Markdown equivalence guarantee"]:
            assert stale not in surface, (label, stale)
    for label, surface in surfaces.items():
        for forbidden in ["F-ARCH-02 is fixed with a visible warning", "all stopped outcomes are normalized as success", "universal PID reuse protection", "official Round-24 pass is established"]:
            assert forbidden not in surface, (label, forbidden)


def test_round26_active_truth_is_generic_operator_log_only_and_fails_closed():
    """R26 review corrections are active normative truth, not appendix-only prose.

    Negative controls mutate the actual owned surfaces and prove stale visible
    warnings or dated current-proof claims are rejected, while historical
    Round-24 limits remain truthful carried-forward facts.
    """
    import json as _json
    readme = _plain(_page("README.md"))
    dsh = _plain(_page("docs/platforms/dsh.md"))
    plan = _plain(_page("docs/plans/dsh-behavioral-parity-remediation.md"))
    r23_history = plan.index("## 36. Revision 27 Addendum")
    r24_history = plan.index("## 37. Revision 28 Addendum")
    r26_history = plan.index("## 38. Revision 29 Addendum")
    r27_history = plan.index("## 39. Revision 30 Addendum")
    r28_history = plan.index("## 40. Revision 31 Addendum")
    current = plan.index("## 43. Revision 34 Addendum")
    assert r23_history < r24_history < r26_history < r27_history < r28_history < current
    plan_active = plan[:r23_history]
    plan_r26_history = plan[r26_history:r27_history]
    plan_r27_history = plan[r27_history:r28_history]
    plan_controlling = plan[current:]
    plan_current = plan[r24_history:]
    gate = _json.loads(_page("docs/conformance/gate-matrix.json"))
    claim = _json.loads(_page("docs/conformance/claim-matrix.json"))
    merge_w = _plain(gate["rows"][0]["witness"][0])
    merge_s = _plain(gate["rows"][0]["sideEffects"][1])
    worktree = _plain(gate["rows"][5]["witness"][2])
    veto = _plain(claim["capabilities"]["control.tool.veto"]["honestLimit"])

    # F-TR25-02: generic present-tense proof policy at each active authority.
    for label, surface in [("README", readme), ("DSH", dsh), ("plan controlling", plan_controlling), ("merge witness", merge_w), ("merge side effects", merge_s), ("worktree", worktree), ("veto", veto)]:
        assert "newest final official emitted-and-audited" in surface, label
        lowered = surface.lower()
        assert "later final generation supersedes earlier official proof as historical" in lowered, label
        assert "missing, stale, unaudited" in lowered, label
        for stale_dated in [
            "final official emitted-and-audited Round-24 EV-RUNTIME-F01-ARMS receipt establishes the current condition",
            "final official emitted-and-audited Round-23 EV-RUNTIME-F01-ARMS receipt establishes the current condition",
            "Current proof is only the final official Round-24 generation",
            "Current proof is only the final official Round-23 generation",
        ]:
            assert stale_dated not in surface, (label, stale_dated)
    assert "never by a hardcoded future fingerprint, hash, count or HEAD" in plan_r26_history
    assert "Round-25 two test-only expectation alignments are historical illustrative evidence of this policy" in plan_r26_history
    assert "No final Round-26 count, fingerprint or receipt hash is anticipated here" in plan_r26_history
    assert "No final Round-27 count, fingerprint or receipt hash is anticipated here" in plan_r27_history
    assert "Round-26 official receipts and corrected supplementary sidecar are historical snapshots after these tracked Round-27 truth edits" in plan_r27_history
    assert "no future fingerprint, label, receipt hash, count or eligibility is hardcoded or anticipated as evidence here" in plan_controlling
    assert "final-round NN" in plan_controlling
    assert "a later final generation supersedes earlier official proof as historical" in merge_w
    assert "No final Round-26 counts, fingerprint or receipt hash is anticipated" in veto
    assert "final-round24-" not in plan_controlling
    assert "final-round23-" not in plan_controlling
    assert "final-round24-" not in dsh
    assert "final-round23-" not in dsh
    assert "plan revision 28" not in plan_controlling
    assert "plan revision 28" not in dsh
    assert "final-round<NN>" in dsh
    assert "final-round NN" in plan_controlling

    # Narrow active-manual proof guard: historical-labelled records are exempt,
    # while present-tense boundary evidence in the product-scope paragraph must
    # use generic delivery-relative wording and never a stale dated final claim.
    import re as _re

    def _active_manual_plain(raw):
        active = []
        for paragraph in raw.split("\n\n"):
            paragraph_plain = _plain(paragraph)
            if not paragraph_plain:
                continue
            if _re.match(r"^(?:\*\*)?Historical\b", paragraph_plain):
                continue
            active.append(paragraph_plain)
        return " ".join(active)

    raw_page = _page("docs/platforms/dsh.md")
    raw_pre, raw_tail = raw_page.split("<!-- gate-matrix:begin -->", 1)
    assert "<!-- gate-matrix:end -->" in raw_tail
    raw_manual = raw_pre + raw_tail.split("<!-- gate-matrix:end -->", 1)[1]
    active_manual = _active_manual_plain(raw_manual)
    canonical_d08 = "Current boundary evidence is only the newest final official emitted-and-audited EV-BOUND-D08 receipt bound to the exact frozen delivery source tree and commit: schemaVersion 2, comparison.result: match, all 11 emitted predicates true and bound to that source."
    stale_d08 = "Current boundary evidence is the final official Round-24 boundary receipt EV-BOUND-D08 only when emitted and audited on the exact frozen Round-24 source tree: schemaVersion 2, comparison.result: match, all 11 emitted predicates true and bound to that source."
    assert canonical_d08 in active_manual
    assert stale_d08 not in active_manual
    corrupted_boundary = active_manual.replace(canonical_d08, stale_d08)
    assert stale_d08 in corrupted_boundary
    assert _missing(corrupted_boundary, [canonical_d08]) == [canonical_d08]
    assert stale_d08 not in _active_manual_plain("Historical Round-24 record, retained for provenance. " + stale_d08)
    assert stale_d08 in _active_manual_plain("Active product-scope paragraph. " + stale_d08)

    # Negative control for dated proof labels: reinserting the former active claim
    # into any active narrative is detected as stale even when history remains.
    stale_claim = "Current proof is only the final official Round-24 generation"
    canonical_proof = "newest final official emitted-and-audited"
    for label, surface in [("README", readme), ("DSH", dsh), ("plan controlling", plan_controlling), ("merge witness", merge_w), ("veto", veto)]:
        assert canonical_proof in surface, label
        corrupted = surface.replace(canonical_proof, stale_claim)
        assert stale_claim in corrupted, label
        assert _missing(corrupted, [canonical_proof]) == [canonical_proof], label

    # F-R25-ARCH-01: merge eligibility is static conditional governance, not audit certification.
    for phrase in [
        "merge_guard_pre keeps its actual enforced/proven mode.",
        "justified only by the newest final official emitted-and-audited EV-RUNTIME-F01-ARMS receipt on the exact frozen delivery source tree and commit",
        "schemaVersion 2, comparison.result match, all emitted predicates true, its full emitted arm matrix matching pinned-hook expectations and binding to that source",
        "not verified or enforced by audit_receipts or gates.py",
        "Stale evidence leaves eligible:true unjustified without rewriting the declared mode.",
        "generic audit checks receipt/schema/manifest/inventory/archive/closure structure only and never reads gate-matrix.json or certifies eligibility",
    ]:
        assert phrase in plan_current, phrase
    assert "but its human-maintained static promotion declaration is eligible:false with the explicit archived-R38-receipt blocker" in merge_w
    assert "eligible:true" not in merge_w.split("Round-33 is the controlling truth", 1)[0]
    stale_eligibility = "merge_guard_pre eligibility is verified dynamically by audit_receipts"
    governance_requirement = "not verified or enforced by audit_receipts or gates.py"
    corrupted = plan_current.replace(governance_requirement, stale_eligibility)
    assert stale_eligibility in corrupted
    assert _missing(corrupted, [governance_requirement]) == [governance_requirement]
    assert "never reads gate-matrix.json or certifies eligibility" in plan_current

    # F-R25-ARCH-02: actual active summary, derivation, acceptance, action, register and risk text is operator-log-only.
    for phrase in [
        "Missing, throwing or rejecting optional service emits only an operator/developer structured logger diagnostic, never fake-empty success and never a user/model-visible warning",
        "job entries remain null and background_tasks is omitted",
        "The original stronger user/model-visible honesty requirement is UNMET as delivered",
        "No notify, inject, steer, prompt or other user/model-visible nonfatal diagnostic is delivered for missing or unavailable service",
        "this is not a user/model-visible warning and is never injected, prompted or steered",
        "Agent.steer is supported continuation of a real enforced pinned block, not a user/model-visible missing-service warning",
        "missing/throwing service emit operator/developer structured logger diagnostics only, no user/model-visible warning",
        "JOBS_SERVICE_UNAVAILABLE only, never a user/model-visible warning, skip fake check",
        "absent_service_operator_logging_not_fake_pass",
        "with no user/model-visible warning",
        "not delivered by a visible warning",
        "not a user/model-visible missing-service warning",
    ]:
        assert phrase in plan_active, phrase
    assert "CRON_COVERAGE_UNSUPPORTED" in plan_active and "this is not a user/model-visible warning" in plan_active
    assert "not a visibility repair for absent services" in plan_r26_history
    assert "operator/developer deps.logger.warn diagnostics (JOBS_SERVICE_UNAVAILABLE)" in dsh
    assert "original stronger user/model-visible honesty requirement remains UNMET" in dsh
    assert "no notify, inject, steer, prompt or other user/model-visible nonfatal diagnostic is delivered" in readme
    stale_visibility = "Missing optional service is visible, never fake-empty success"
    canonical_visibility = "operator/developer structured logger diagnostic, never fake-empty success and never a user/model-visible warning"
    corrupted = plan_active.replace(canonical_visibility, stale_visibility)
    assert stale_visibility in corrupted
    assert _missing(corrupted, [canonical_visibility]) == [canonical_visibility]
    for label, surface in [("plan active", plan_active), ("plan controlling", plan_controlling), ("README", readme), ("DSH", dsh)]:
        for stale_promise in [
            "Missing optional service is visible, never fake-empty success",
            "absent service visible diagnostic",
            "absent/throw/reject => structured visible JOBS_SERVICE_UNAVAILABLE",
            "absent_service_visible_not_fake_pass",
            "list rejection and missing/throws service emit visible diagnostic",
            "emit explicit unsupported-coverage warning if pinned evaluation inspects schedules",
            "Fall back only to visible",
            "JOBS_SERVICE_UNAVAILABLE warning/docs",
            "Missing/failed/unavailable job service remains a visible diagnostic",
        ]:
            assert stale_promise not in surface, (label, stale_promise)
    assert "PB-2 pre-existing unfixed/not closed_fixed" in veto
    assert "F-ARCH-02 is fixed with a visible warning" not in plan_controlling

    # F-TR25-03: the historical Round-26 wording is retained; active Round-27 truth states the verified older-self-consistent allowance too.
    for phrase in [
        "A mismatch is never silently reclassified as historical",
        "only when the artifact itself explicitly declares status superseded_historical_snapshot_not_current_pin",
        "Regression tests synthesize both a claimed-current mismatch and an explicitly historical snapshot in memory",
    ]:
        assert phrase in plan_r26_history, phrase
    assert "superseded_historical_snapshot_not_current_pin" in plan_r26_history
    assert "Sidecar handling fails closed on claimed-current mismatches and recognizes history only for explicitly superseded or verified older self-consistent snapshots; it never supplies current proof." in plan_controlling


def test_round26_accepted_ownership_fix_is_bounded_and_truthfully_documented():
    """F-COLD25-01 is recorded as an accepted bounded product fix in R26 delivery.

    The docs-truth reconciliation itself remains documentation/tests only. These
    assertions and mutation controls reject an unqualified universal guarantee,
    a Linux runtime claim, or an upgrade/closure claim not established here.
    """
    import json as _json
    readme = _plain(_page("README.md"))
    dsh = _plain(_page("docs/platforms/dsh.md"))
    plan = _plain(_page("docs/plans/dsh-behavioral-parity-remediation.md"))
    plan_active = plan[:plan.index("## 36. Revision 27 Addendum")]
    plan_controlling = plan[plan.index("## 38. Revision 29 Addendum"):plan.index("## 39. Revision 30 Addendum")]
    gate = _json.loads(_page("docs/conformance/gate-matrix.json"))
    claim = _json.loads(_page("docs/conformance/claim-matrix.json"))
    matrix_surfaces = {
        "merge witness": _plain(gate["rows"][0]["witness"][0]),
        "merge side effects": _plain(gate["rows"][0]["sideEffects"][1]),
        "worktree": _plain(gate["rows"][5]["witness"][2]),
        "veto": _plain(claim["capabilities"]["control.tool.veto"]["honestLimit"]),
    }
    plan_r26_history = plan[plan.index("## 38. Revision 29 Addendum"):plan.index("## 39. Revision 30 Addendum")]
    for label, surface in [("README", readme), ("DSH", dsh), ("plan R26 history", plan_r26_history), ("plan controlling", plan_controlling)]:
        assert "owned documentation, matrices and truth tests only" in surface, label
        assert "F-COLD25-01" in surface, label
    for label, surface in matrix_surfaces.items():
        assert "docs-truth owned changes" in surface and "F-COLD25-01" in surface, label
        assert "separately in the same round-26 delivery" in surface.lower(), label
    cold_surfaces = {**matrix_surfaces, "README": readme, "DSH": dsh, "plan controlling": plan_controlling}
    for label, surface in cold_surfaces.items():
        for phrase in [
            "New York" , "Tokyo", "processStartIdentity", "LC_ALL=C TZ=UTC", "observeProcessStartToken",
            "ps-lstart-utc:<validated canonical token>", "identityKind=process-start-canonical",
            "linux-starttime:<digits>", "leading-zero-free, bounded to at most 30 digits",
            "held_by_live_or_reused_owner", "held_by_live_owner",
            "definite ESRCH or a same-family canonical token mismatch can reclaim",
            "wallclock-fallback wall:<now>", "public API, release token and atomic guard paths are unchanged",
            "four Round-26 regressions plus a canonical assertion",
            "real child New York/Tokyo holder survives",
            "Linux numeric branches are conditional and unexecuted here",
            "Runtime was measured on macOS darwin",
            "Owned guard+integration tests reported 50 passed exit 0",
            "539 passed exit 0", "independently reran the owned 50/50 green",
        ]:
            assert phrase in surface, (label, phrase)
    for label, surface in cold_surfaces.items():
        assert "adapters/dsh/lib/project-memory-guard.js sha256 b542d84d4f0929be42b31abc69b43fc10c75e3d0e7050a231714b88abe7ee6a2" in surface, label
        assert "103699 bytes, +56/-17" in surface, label
        assert "adapters/dsh/test/project_memory_guard.test.js sha256 71eb19d52952c3393a7bd7f9f494cbb4f1e08e6f39834c090f6f4f06df0b7246" in surface, label
        assert "192222 bytes, +312" in surface, label
        assert "bounded ownership-lock correction, not a universal guarantee" in surface, label
    # Negative controls: the no-product-behavior blanket claim and overclaims are rejected.
    for label, surface in [("README", readme), ("DSH", dsh), ("plan active", plan_active), ("plan controlling", plan_controlling)]:
        assert "It changes owned documentation, matrices and truth tests only: no product or installed-host behavior change" not in surface, label
        assert "docs-truth reconciliation itself changes owned documentation, matrices and truth tests only. It adds no product" not in surface, label
        for overclaim in [
            "eliminates all PID reuse", "guarantees universal ownership protection", "Linux runtime verified",
            "F-COLD25-01 upgrades the gate verdict", "closes all Round-26 findings", "fixes every fault in this review",
        ]:
            assert overclaim not in surface, (label, overclaim)
    for label, surface in [("README", readme), ("DSH", dsh), ("plan controlling", plan_controlling)]:
        limitation = "This is a bounded ownership-lock correction, not a universal guarantee"
        assert limitation in surface, label
        corrupted = surface.replace(limitation, "This fully guarantees ownership protection on every platform and closes the review.")
        assert corrupted != surface and _missing(corrupted, [limitation]) == [limitation], label
    for label, surface in matrix_surfaces.items():
        assert "corrects documentation and truth tests only; it changes no product behavior" not in surface, label
        limitation = "not a universal guarantee and not a closure or promotion claim"
        assert limitation in surface, label
        corrupted = surface.replace(limitation, "a complete guarantee closing every finding and promoting the gate", 1)
        assert corrupted != surface and _missing(corrupted, [limitation]) == [limitation], label


def test_round26_stage1_active_truth_rejects_dated_current_and_bounds_fingerprint_modes() -> None:
    """REV29: active dated-current truth fails closed while declared history is retained; fingerprint mode portability is bounded."""
    readme = _plain(_page("README.md"))
    dsh = _plain(_page("docs/platforms/dsh.md"))
    plan = _plain(_page("docs/plans/dsh-behavioral-parity-remediation.md"))
    stale_current = [
        r"only when the final official emitted and audited Round-24 EV-RUNTIME-F01-ARMS receipt",
        r"binding to the exact frozen Round-24 source tree",
        r"historical for the current Round-24 status",
        r"is not current Round-24 adapter-derived startup behavior",
        r"not the current Round-24 HarnessWorker stateRoot-derived startup path",
        r"Current Round-24 adapter-derived startup",
        r"the Round-24 F05 boundary receipt carries 18 emitted predicates",
    ]
    # README active eligibility: PR #65 demotion is static archived-source truth, never a stale grant.
    el_start = readme.index("The merge_guard_pre matrix row keeps its actual enforce/proven runtime mode.")
    el_end = readme.index("never supply current eligibility.", el_start) + len("never supply current eligibility.")
    active_elig = readme[el_start:el_end]
    generic_elig = "Its human-maintained static promotion declaration is demoted to eligible: false with the explicit archived-R38-receipt blocker"
    assert generic_elig in active_elig
    assert "the archived Round-38 official EV-RUNTIME-F01-ARMS receipt binds an earlier frozen delivery source tree and supplies no current-source promotion proof, and no current final official emitted-and-audited F01 receipt exists" in active_elig
    assert "The stored declaration is static governance metadata, never a dynamically computed result; stale or archived evidence never rewrites the declaration or live gate behavior" in active_elig
    assert "bound by owned docs and tests rather than enforced or verified by audit_receipts" in active_elig
    assert "eligible:true" not in active_elig and "eligible: true" not in active_elig
    for pattern in stale_current:
        assert not re.search(pattern, active_elig, re.I), pattern
    corrupted_elig = active_elig.replace(
        generic_elig,
        "Its human-maintained static promotion declaration is eligible: true only when the final official emitted and audited Round-24 EV-RUNTIME-F01-ARMS receipt establishes schemaVersion 2",
        1,
    )
    assert corrupted_elig != active_elig and _missing(corrupted_elig, [generic_elig]) == [generic_elig]
    assert re.search(stale_current[0], corrupted_elig)
    assert "eligible: true" in corrupted_elig and "eligible: false" not in corrupted_elig

    # README Round-19 provenance: earlier counts are historical, never a current-status claim.
    p_start = readme.index("and other resolver paths are not refactored.")
    p_end = readme.index("Historical Round-20 record", p_start)
    active_provenance = readme[p_start:p_end]
    assert "only final emitted and audited Round-19 receipts at that earlier freeze established the measured counts then" in active_provenance
    assert "Those Round-19 receipts and counts are historical only and supply no current proof or eligibility" in active_provenance
    current_proof_provenance = "current proof is only the newest final official emitted-and-audited evidence bound to the exact frozen delivery source tree and commit"
    assert current_proof_provenance in active_provenance
    for pattern in stale_current:
        assert not re.search(pattern, active_provenance, re.I), pattern
    corrupted_provenance = active_provenance.replace(
        "Those Round-19 receipts and counts are historical only and supply no current proof or eligibility; current proof is only the newest final official emitted-and-audited evidence bound to the exact frozen delivery source tree and commit.",
        "Round-19 receipts are historical for the current Round-24 status.",
        1,
    )
    assert corrupted_provenance != active_provenance
    assert _missing(corrupted_provenance, [current_proof_provenance]) == [current_proof_provenance]
    assert re.search(stale_current[2], corrupted_provenance)

    # DSH: exclude only the explicitly historical Round-24 record before active checks.
    hist_start = dsh.index("Historical Round-24 evidence record and carried-forward landed behavior.")
    hist_end = dsh.index("The deterministic generation contract is", hist_start)
    dsh_history_round24 = dsh[hist_start:hist_end]
    dsh_active = dsh[:hist_start] + dsh[hist_end:]
    assert "the Round-24 F05 boundary receipt carries 18 emitted predicates" in dsh_history_round24
    for phrase in [
        "that repair default applies only to unopted low-level callers and is not current adapter-derived startup behavior",
        "It is not the current HarnessWorker stateRoot-derived startup path",
        "Current adapter-derived startup opts into strict validation and refuses an existing broad or mismatched parent",
        "newest final official F05 boundary receipt carries 18 emitted predicates",
    ]:
        assert phrase in dsh_active, phrase
    for pattern in stale_current:
        assert not re.search(pattern, dsh_active, re.I), pattern
    corrupted_dsh = dsh_active.replace(
        "is not current adapter-derived startup behavior",
        "is not current Round-24 adapter-derived startup behavior",
        1,
    )
    assert corrupted_dsh != dsh_active and re.search(stale_current[3], corrupted_dsh)
    corrupted_f05 = dsh_active.replace(
        "newest final official F05 boundary receipt carries 18 emitted predicates",
        "Round-24 F05 boundary receipt carries 18 emitted predicates",
        1,
    )
    assert corrupted_f05 != dsh_active and re.search(stale_current[6], corrupted_f05)

    # Declared history stays recognized and is not falsely rejected by active guards.
    assert "Historical Round-23 record, superseded by Round-24 and retained for provenance only" in readme
    assert "Historical Round-24 evidence record and carried-forward landed behavior." in dsh
    plan_controlling = plan[plan.index("### 38.8 Fingerprint mode canonicalization portability"):]
    assert "## 38. Revision 29 Addendum" in plan
    assert "## 39. Revision 30 Addendum" in plan
    assert "historical; superseded by Revision 41 §50" in plan
    for pattern in stale_current:
        assert not re.search(pattern, plan_controlling, re.I), pattern

    # ARCH-R26-O1: bounded regular-file mode canonicalization, including explicit nonregular raw-mode sensitivity.
    regular_class = "Git-style mode 100755 when its lstat mode has the owner-execute bit (S_IXUSR) and 100644 otherwise"
    nonregular_raw = "Every other recorded kind, including symlinks, directories/gitlinks and absent entries, retains its original raw worktree mode or absent marker verbatim"
    readme_fp = "Receipt-fingerprint mode canonicalization covers regular files only:"
    dsh_fp = "Receipt-fingerprint mode canonicalization covers regular files only:"
    plan_fp = "Receipt source-tree fingerprints canonicalize mode for regular files only."
    for label, surface, marker in [("README", readme, readme_fp), ("DSH", dsh, dsh_fp), ("plan section 38", plan_controlling, plan_fp)]:
        assert marker in surface, label
        assert regular_class in surface, label
        assert "setuid/setgid/sticky bits and checkout umask do not alter that" in surface or "setuid/setgid/sticky bits and checkout umask do not alter that canonical class" in surface, label
        assert nonregular_raw in surface, label
        assert "same-layout nonregular modes" in surface, label
        assert "real gitlink mode may vary with" in surface and "checkout umask" in surface, label
        assert "is not normalized by this rule" in surface, label
        for overclaim in ["mode canonicalization applies to every entry", "canonicalizes mode for every recorded kind", "portable across every checkout layout", "all nonregular modes are normalized"]:
            assert overclaim not in surface, (label, overclaim)
    readme_scope = "portability across clean checkouts is therefore scoped to regular files and same-layout nonregular modes"
    assert readme_scope in readme and readme_scope in dsh
    assert "Portability across clean checkouts is therefore bounded to regular files and same-layout nonregular modes" in plan_controlling
    assert "If a path classified as a file is not a regular file at lstat, fingerprinting raises ValueError and fails closed." in plan_controlling
    assert "not universal checkout-layout equality" in plan_controlling
    corrupted_fp = readme.replace(readme_scope, "mode canonicalization applies to every entry and is portable across every checkout layout", 1)
    assert corrupted_fp != readme and _missing(corrupted_fp, [readme_scope]) == [readme_scope]
    corrupted_raw = dsh.replace(nonregular_raw, "Every other recorded kind is normalized into the same portable class.", 1)
    assert corrupted_raw != dsh
    assert _missing(corrupted_raw, [nonregular_raw]) == [nonregular_raw]
    assert nonregular_raw not in corrupted_raw and "same-layout nonregular modes" in corrupted_raw


def test_round27_turn_stop_diagnostic_provenance_is_truthful_and_bounded():
    """R27 reports the received validated gate without authority/promotion.

    The defect and its runtime-settings trust boundary are stated explicitly;
    removed legacy/null behavior stays null and no graceful-end or visible-warning
    repair is claimed. Active docs, matrices and plan share the correction while
    mutations reintroducing present-tense stale/discounting claims fail closed.
    """
    import json as _json
    readme = _plain(_page("README.md"))
    dsh = _plain(_page("docs/platforms/dsh.md"))
    plan = _plain(_page("docs/plans/dsh-behavioral-parity-remediation.md"))
    r27_history = plan.index("## 39. Revision 30 Addendum")
    r28_history = plan.index("## 40. Revision 31 Addendum")
    current = plan.index("## 43. Revision 34 Addendum")
    r27_history_text = plan[r27_history:r28_history]
    controlling = plan[current:]
    gate = _json.loads(_page("docs/conformance/gate-matrix.json"))
    claim = _json.loads(_page("docs/conformance/claim-matrix.json"))
    matrix_fields = [
        ("merge witness", gate["rows"][0]["witness"][0]),
        ("merge side effects", gate["rows"][0]["sideEffects"][1]),
        ("worktree", gate["rows"][5]["witness"][2]),
        ("D7 handoff witness", gate["rows"][11]["witness"][0]),
        ("D7 handoff blocker", gate["rows"][11]["promotion"]["blockedBy"][0]),
        ("D7 acceptance witness", gate["rows"][12]["witness"][0]),
        ("F05 acceptance witness", gate["rows"][12]["witness"][1]),
        ("D08 handoff blocker", gate["rows"][12]["promotion"]["blockedBy"][0]),
        ("D08 acceptance blocker", gate["rows"][12]["promotion"]["blockedBy"][1]),
        ("veto", claim["capabilities"]["control.tool.veto"]["honestLimit"]),
        ("turn block", claim["capabilities"]["control.turn.block"]["honestLimit"]),
        ("agent stop", claim["capabilities"]["event.agent.stop"]["honestLimit"]),
    ]
    fields = [(label, _plain(text)) for label, text in matrix_fields]

    # Named source facts and measured dated observations are recorded on every
    # active narrative and in the accepting matrices, not only in the plan.
    common = [
        "JavaScript-only",
        "diagnostic provenance",
        "one const gate = attribution.gate ?? null is declared once and reused",
        "it now logs that existing gate",
        "A missing or null legacy stop gate still logs gate:null",
        "200-code-point astral emoji gate remains intact",
        "normalizeConfig rejects invalid configured gate modes",
        "already-normalized runtime settings object",
        "remains explicitly unfixed and out of scope",
        "not closed_fixed",
        "original stronger user/model-visible warning",
        "UNMET",
        "operator/developer",
        "final-round26-",
    ]
    for label, surface in [("README", readme), ("DSH", dsh), ("plan r27_history_text", r27_history_text)] + fields:
        for phrase in common:
            if phrase == "final-round26-":
                # Dated proof names are never current authority.
                assert phrase not in surface, (label, phrase)
            else:
                assert phrase in surface, (label, phrase)

    for label, surface in fields + [("plan r27_history_text", r27_history_text)]:
        assert "No final Round-27 count" in surface, label
        assert "requires separate post-emission authorization" in surface, label

    # Docs describe the present-tense diagnostic and its exact scope boundary.
    for label, surface in [("README", readme), ("DSH", dsh)]:
        for phrase in [
            "hardcoded gate:null even though the attribution gate was already validated, sanitized and bounded",
            "controls may be omitted, a pure-control gate renders as empty, mixed gates retain non-control text",
            "diagnostic provenance only, grants no authority, promotes no gate and adds no graceful host turn-end capability",
            "normalizeConfig rejects invalid configured gate modes including null or an unrecognized value",
            "not a normal configuration acceptance claim, and the fix relaxes no validation",
            "an existing enforced deny still refuses without fabricated guidance",
            "an unrelated enforced block still steers once",
            "545 of 545",
            "19762.982834",
            "two tests above the prior 543 baseline",
            "F-ARCH-02/F-04 remains truthful documentation of operator/developer logging only",
        ]:
            assert phrase in surface, (label, phrase)
    for phrase in [
        "The defect was provenance-only in the diagnostic fields of genuinely unattributed turn-stop records",
        "previously hardcoded gate:null even though the adapter had already validated, sanitized and bounded the attribution gate",
        "pure-control gate renders as the empty string",
        "mixed gate has controls removed while its other text survives",
        "grants no authority, does not promote a gate, does not create a graceful host turn-end capability",
        "normalizeConfig rejects invalid configured gate modes, including null or unrecognized values",
        "not a claim that invalid configured modes are accepted through normal configuration",
        "No validation, configuration acceptance or authority rule is relaxed",
        "Passed 545 of 545".lower(),
        "19762.982834",
        "two tests above the prior 543 baseline",
        "an existing enforced deny still refuses without fabricated guidance",
        "an unrelated enforced block still steers once",
        "F-ARCH-02/F-04 remains docs-only",
    ]:
        if phrase == "passed 545 of 545":
            assert "545 of 545" in r27_history_text, phrase
        else:
            assert phrase in r27_history_text, phrase

    # Matrices state the exact trust-boundary diagnostic, unchanged branches and
    # diagnostic-only status; all twelve notes retain the scoped counts/hashes.
    for label, surface in fields:
        for phrase in [
            "Round-27 accepted product correction is JavaScript-only turn-stop diagnostic provenance",
            "had hardcoded gate:null even though the attribution gate was already validated, sanitized and bounded",
            "one const gate = attribution.gate ?? null is declared once and reused by requested enforce, requested shadow and unattributed diagnostics",
            "controls may be omitted, a pure-control gate renders as empty, mixed gates retain non-control text and a valid 200-code-point astral emoji gate remains intact",
            "diagnostic provenance only: it grants no authority, promotes no gate and adds no graceful host turn-end capability",
            "normalizeConfig rejects invalid configured gate modes including null or an unrecognized value",
            "not normal configuration acceptance, and the fix relaxes no validation",
            "agent hermetic focused run 43 passed",
            "agent full Node suite 545 of 545 passed",
            "duration 19762.982834 milliseconds",
            "two tests above the prior 543 baseline",
            "This truth reconciliation changes owned documentation, matrices and truth tests only",
            "F-ARCH-02/F-04 remains truthful documentation of operator/developer logging only with the original stronger user/model-visible warning criterion UNMET",
            "supplies no current proof or eligibility until a fresh final emission",
        ]:
            assert phrase in surface, (label, phrase)
        for path_sha in [
            "adapters/dsh/index.js 148122 bytes sha256 4f4539dbadeb96e0e6af63be4c875ff5fdb151e921485a5f431ecb7fddc41a0b",
            "adapters/dsh/test/turn_stop.test.js 66086 bytes sha256 041f607f9b4f5a2bd79c1c15d3cc3cc72c8b4a3bc0c66bd8a8a8c2dc18b7b011",
            "adapters/dsh/test/turn_stopping.test.js 60467 bytes sha256 0122787711bb754339faf9d6245d31503079cf34d68a62b7a2f4277fec77bad1",
        ]:
            assert path_sha in surface, (label, path_sha)

    # Negative controls: reinserting a present-tense null attribution, invalid
    # config acceptance, enforcement authority/graceful end, or editing the docs
    # to drop the runtime-settings qualification must be detected.
    stale_null = "it still reports gate:null for that validated attribution gate"
    canonical_null = "it now logs that existing gate"
    stale_config = "normalizeConfig accepts invalid configured gate modes"
    canonical_config = "normalizeConfig rejects invalid configured gate modes"
    stale_authority = "enforcement authority and graceful turn-end promotion"
    canonical_scope = "diagnostic provenance only"
    for label, surface in [("README", readme), ("DSH", dsh), ("plan r27_history_text", r27_history_text)] + fields:
        assert stale_null not in surface and stale_config not in surface and stale_authority not in surface, label
        mutated = surface.replace(canonical_null, stale_null)
        assert stale_null in mutated and _missing(mutated, [canonical_null]) == [canonical_null], label
        mutated = surface.replace(canonical_config, stale_config)
        assert stale_config in mutated and _missing(mutated, [canonical_config]) == [canonical_config], label
        mutated = surface.replace(canonical_scope, stale_authority)
        assert stale_authority in mutated and _missing(mutated, [canonical_scope]) == [canonical_scope], label
    for label, surface in [("README", readme), ("DSH", dsh)]:
        stale_blanket = "normalizeConfig accepts invalid configured modes including null"
        assert stale_blanket not in surface
        mutated = surface.replace("fix relaxes no validation", "fix relaxes validation")
        assert "fix relaxes validation" in mutated and _missing(mutated, ["fix relaxes no validation"]) == ["fix relaxes no validation"], label
    assert "not a normal configuration acceptance claim, and the fix relaxes no validation" in readme or "not a normal configuration acceptance claim, and the fix relaxes no validation" in dsh
    # Historical R26 receipts are explicitly not current proof, and the sidecar
    # is never elevated to evidence/oracle/truth/closure authority or eligibility.
    for label, surface in [("README", readme), ("DSH", dsh)]:
        assert "supplementary excluded sidecar is never proof, oracle, truth or closure authority" in surface, label
    assert "is never an oracle, truth or closure authority" in r27_history_text
    assert "cannot alter verdicts, eligibility or F-TR-01" in r27_history_text
    assert "requires separate post-emission authorization" in r27_history_text
    for label, surface in fields:
        assert "is never evidence, truth, oracle or closure authority" in surface, label
        assert "grants no authority" in surface, label
    stale_sidecar_authority = "The excluded sidecar is evidence, an oracle and closure authority"
    assert stale_sidecar_authority not in r27_history_text and stale_sidecar_authority not in readme and stale_sidecar_authority not in dsh
    canonical_sidecar_limit = "is never an oracle, truth or closure authority"
    corrupted_sidecar = r27_history_text.replace(canonical_sidecar_limit, "is an oracle, truth and closure authority")
    assert "is an oracle, truth and closure authority" in corrupted_sidecar
    assert _missing(corrupted_sidecar, [canonical_sidecar_limit]) == [canonical_sidecar_limit]

    # R31 is the current controlling record. It carries the bounded R27 behavior
    # and earlier unmet limits forward into active authority, while historical R27 counts
    # above remain truthful history and matrix provenance rather than current proof.
    for label, surface in [("README", readme), ("DSH", dsh), ("plan controlling", controlling), ("merge witness", fields[0][1]), ("veto", fields[9][1])]:
        assert "newest final official emitted-and-audited" in surface, label
        assert "later final generation supersedes earlier official proof as historical" in surface.lower(), label
        assert "UNMET" in surface and "operator/developer" in surface, label
        assert "remains explicitly unfixed and out of scope" in surface, label
        assert "final-round27-" not in surface, label
    assert "The Round-24 and Round-26 substantive landed truth and the Round-27 diagnostic provenance behavior remain carried forward." in plan[:current]
    assert "no gate verdict, no parity verdict and no promotion" in plan[plan.index("## 42. Revision 33 Addendum"):current]
    for phrase in [
        "Round-31 introduces no new gate verdict, parity verdict or promotion",
        "F-ARCH-02/F-04 remains documentation-only",
        "remains explicitly unfixed and out of scope",
        "No final Round-28 count, fingerprint or receipt hash is anticipated here.",
    ]:
        if phrase.startswith("No final Round-28 count"):
            assert phrase in plan[plan.index("## 40. Revision 31 Addendum"):plan.index("## 41. Revision 32 Addendum")], phrase
        else:
            assert phrase in controlling, phrase
    assert "No final Round-27 count" in r27_history_text

def test_round28_session_disposal_cleanup_truth_is_bounded():
    """R28 states only the accepted JavaScript session-disposal guard cleanup.

    The active narrative and all twelve matrix provenance tails carry the exact
    verified-key cleanup, its unit-only regression and dated nonofficial counts,
    while retaining every external/product limit. Negative controls mutate the
    actual active words and require stale or overclaiming replacements to fail.
    """
    import json as _json
    readme = _plain(_page("README.md"))
    dsh = _plain(_page("docs/platforms/dsh.md"))
    plan = _plain(_page("docs/plans/dsh-behavioral-parity-remediation.md"))
    controlling = plan[plan.index("## 40. Revision 31 Addendum"):plan.index("## 41. Revision 32 Addendum")]
    gate = _json.loads(_page("docs/conformance/gate-matrix.json"))
    claim = _json.loads(_page("docs/conformance/claim-matrix.json"))
    matrix_fields = [
        ("merge witness", gate["rows"][0]["witness"][0]),
        ("merge side effects", gate["rows"][0]["sideEffects"][1]),
        ("worktree", gate["rows"][5]["witness"][2]),
        ("D7 handoff witness", gate["rows"][11]["witness"][0]),
        ("D7 handoff blocker", gate["rows"][11]["promotion"]["blockedBy"][0]),
        ("D7 acceptance witness", gate["rows"][12]["witness"][0]),
        ("F05 acceptance witness", gate["rows"][12]["witness"][1]),
        ("D08 handoff blocker", gate["rows"][12]["promotion"]["blockedBy"][0]),
        ("D08 acceptance blocker", gate["rows"][12]["promotion"]["blockedBy"][1]),
        ("veto", claim["capabilities"]["control.tool.veto"]["honestLimit"]),
        ("turn block", claim["capabilities"]["control.turn.block"]["honestLimit"]),
        ("agent stop", claim["capabilities"]["event.agent.stop"]["honestLimit"]),
    ]
    fields = [(label, _plain(text)) for label, text in matrix_fields]
    active = [("README", readme), ("DSH", dsh), ("plan controlling", controlling)] + fields

    # The accepted cleanup and its exact verification boundary appear on every
    # currently authoritative surface, not only in an addendum or a test name.
    common = [
        "verifiedSessionIdOf({session})",
        "raw nonblank string at agent.session.id",
        "that exact verified key",
        "turnSteerState",
        "prefix sweep",
        "prefix-overlapping live session ids",
        "already-steered guard in that same live turn",
        "later stop bearing that disposed session's old turn identifier is fresh again",
        "enforced block may steer again",
        "session_disposal_drops_only_its_own_retained_turn_steer_guard",
        "installed-host graceful turn-end control",
        "no runtime-witness predicate",
        "no full Python pass is claimed",
        "Round-27 official receipts and supplementary sidecar are historical",
        "newest final official emitted-and-audited",
        "exact frozen delivery source tree and commit",
        "546 of 546",
        "15500.901083",
        "No final Round-28 count, fingerprint or receipt hash is anticipated here.",
    ]
    for label, surface in active:
        assert "Round-28" in surface and "JavaScript" in surface, label
        for phrase in common:
            haystack = surface.lower() if phrase == "prefix-overlapping live session ids" else surface
            assert phrase in haystack, (label, phrase)
        assert re.search(r"\b44\b", surface), label
        assert re.search(r"\b545\b", surface), label
        assert "d5a1f8a8a23e5bf2af162a33bb46cf6c1bac30499b0a143d4eceda5e61f551bf" in surface, label
        assert "164424db6cad0fb49fcae16ebad60292370005619f84622f6a0b7376edcddb3e" in surface, label
        assert "final-round28-" not in surface and "final-round-28-" not in surface, label
    for label, surface in [("README", readme), ("DSH", dsh)] + fields:
        if label in ("README", "DSH"):
            assert "Historical Round-28 record, superseded by the Round-29 record above and retained for provenance only." in surface, label
            assert "Round-28 was the controlling truth and truth-test reconciliation" in surface and "Round-28 is the controlling" not in surface, label
        else:
            assert "Round-28 accepted JavaScript-only session-disposal cleanup" in surface, label
        assert "with zero failed, skipped, todo or cancelled" in surface, label
        assert "one more test than the prior 545" in surface, label
        for phrase in [
            "F-ARCH-02/F04 original stronger user/model-visible warning requirement remains UNMET as delivered",
            "only operator/developer logger.warn diagnostics",
            "PB-2 pre-existing Python warm SIGTERM SystemExit remains unfixed and out of scope, neither closed nor upgraded",
            "D7/F05 stays shadow, blocked and ineligible external guidance only with no graceful installed-host end",
            "D08 remains docs-only external without runtime warning",
            "EV-L8-016 remains the sole honest raw divergence",
            "AF03 through AF06 remain verified-not-defect without upgrades",
        ]:
            assert phrase in surface, (label, phrase)
    for label, surface in [("merge witness", fields[0][1]), ("merge side effects", fields[1][1]), ("veto", fields[9][1])]:
        assert "human-maintained static eligible:true" in surface, label
        assert "generic audit is structural only and never certifies eligibility" in surface, label
        assert "newest final official emitted-and-audited F01 schemaVersion 2 evidence" in surface, label
    for label, surface in [("README", readme), ("DSH", dsh)]:
        assert "Historical Round-28 record, superseded by the Round-29 record above and retained for provenance only." in surface, label
        assert "Round-28 was the controlling truth and truth-test reconciliation" in surface, label
        assert "Round-28 is the controlling" not in surface, label
        assert "Round-27 is the controlling" not in surface, label
        assert "original stronger user/model-visible warning requirement remains UNMET as delivered" in surface, label
        assert "supplementary sidecar is never proof, oracle, truth, closure or eligibility authority and requires separate post-emission authorization" in surface, label
        assert "546 of 546 tests with zero failed, skipped, todo or cancelled" in surface, label

    # The controlling plan states the exact scope and its dated observations in
    # its own precise wording, including carried limits and the no-future-pin rule.
    for phrase in [
        "It alters no product code beyond that accepted JavaScript-only cleanup, no installed host, no runtime-witness evidence, no gate verdict, no parity verdict and no promotion.",
        "this reconciliation changes only owned tracked documentation, canonical matrices and truth tests",
        "when nonblank calls turnSteerState.delete(disposedSessionId). It deletes only that exact verified key.",
        "There is no prefix sweep for turnSteerState, no widened identifier, fallback or sanitization rule, and no cross-session deletion",
        "existing separate compactionSummaries prefix cleanup is retained unchanged",
        "Prefix-overlapping live session ids therefore keep independent guards.",
        "Live-session behavior is unchanged",
        "This is context-level unit behavior only.",
        "adds no installed-host graceful turn-end control",
        "no full Python pass is claimed for the Round-28 product candidate",
        "F-ARCH-02/F-04 remains documentation-only: the original stronger user/model-visible honest-warning requirement remains UNMET as delivered",
        "only structured operator/developer deps.logger.warn diagnostics exist",
        "PB-2, the pre-existing Python warm SIGTERM SystemExit defect, remains explicitly unfixed and out of scope, not closed_fixed and not upgraded.",
        "acceptance_stall_launcher/validate_handoff and the other shadow/blocked/ineligible limits remain unchanged.",
        "D7/F05 remains structured intent and guidance diagnostics only, shadow, blocked and ineligible under the external host limit with no graceful installed-host end.",
        "D08 remains documentation-only external without runtime warning.",
        "The Round-24 and Round-26 substantive landed truth and the Round-27 diagnostic provenance behavior remain carried forward.",
        "The Round-27 official receipts and supplementary sidecar are historical snapshots after these tracked Round-28 truth edits; they are not current proof or eligibility.",
        "no future fingerprint or label is hardcoded as evidence",
        "pre-emission receipt/fingerprint freshness failures from edited tracked truth are expected consequences of invalidation and are reported candidly, never suppressed or worked around.",
        "the pre-fix targeted witness failed because post-disposal stop_hook_active was true rather than false",
        "one test above the prior 545 baseline",
        "Python collection count is re-measured after the truth-test edits and recorded in the ledger and handoff; no unmeasured Python pass or count change is invented.",
    ]:
        assert phrase in controlling, phrase
    assert "Round-27 is the controlling" not in controlling

    # Negative controls: stale scope expansion, suppression after disposal,
    # fabricated graceful ending, invented Python pass, officialized candidate
    # counts, or a claimed visibility repair must be rejected by the guards.
    broad = [("README", readme), ("DSH", dsh)] + fields
    for label, surface in broad:
        canonical_prefix = "no prefix sweep for this guard"
        stale_prefix = "performs a prefix sweep deleting other sessions"
        assert canonical_prefix in surface and stale_prefix not in surface, label
        mutated = surface.replace(canonical_prefix, stale_prefix)
        assert stale_prefix in mutated and _missing(mutated, [canonical_prefix]) == [canonical_prefix], label
        stale_graceful = "creates a new installed-host graceful turn-end capability"
        canonical_graceful = "creates no new installed-host graceful turn-end control"
        assert canonical_graceful in surface and stale_graceful not in surface, label
        mutated = surface.replace(canonical_graceful, stale_graceful)
        assert stale_graceful in mutated and _missing(mutated, [canonical_graceful]) == [canonical_graceful], label
    assert "There is no prefix sweep for turnSteerState" in controlling
    mutated = controlling.replace("There is no prefix sweep for turnSteerState", "A prefix sweep clears turnSteerState globally")
    assert "A prefix sweep clears turnSteerState globally" in mutated and _missing(mutated, ["There is no prefix sweep for turnSteerState"]) == ["There is no prefix sweep for turnSteerState"]
    assert "adds no installed-host graceful turn-end control" in controlling
    mutated = controlling.replace("adds no installed-host graceful turn-end control", "adds an installed-host graceful turn-end control")
    assert "adds an installed-host graceful turn-end control" in mutated and _missing(mutated, ["adds no installed-host graceful turn-end control"]) == ["adds no installed-host graceful turn-end control"]
    for label, surface in active:
        canonical_fresh = "later stop bearing that disposed session's old turn identifier is fresh again"
        stale_fresh = "later stop remains suppressed as already steered"
        assert canonical_fresh in surface and stale_fresh not in surface, label
        mutated = surface.replace(canonical_fresh, stale_fresh)
        assert stale_fresh in mutated and _missing(mutated, [canonical_fresh]) == [canonical_fresh], label
        canonical_zero = "no full Python pass is claimed"
        stale_zero = "a full Python product pass is officially confirmed for Round-28"
        assert canonical_zero in surface and stale_zero not in surface, label
        mutated = surface.replace(canonical_zero, stale_zero)
        assert stale_zero in mutated and _missing(mutated, [canonical_zero]) == [canonical_zero], label
        assert "546 of 546" in surface
        mutated_count = surface.replace("546 of 546", "801 official final predicates")
        assert "801 official final predicates" in mutated_count and _missing(mutated_count, ["546 of 546"]) == ["546 of 546"], label
        canonical_visible = "warning requirement remains UNMET as delivered"
        stale_visible = "warning requirement is met by an installed user-visible warning"
        assert canonical_visible in surface and stale_visible not in surface, label
        mutated = surface.replace(canonical_visible, stale_visible)
        assert stale_visible in mutated and _missing(mutated, [canonical_visible]) == [canonical_visible], label
    # The actual active statements never supply a current R27 pin or claim that
    # the historical receipts/closure were edited or upgraded in this round.
    for label, surface in active:
        assert "R27 is the current final generation" not in surface, label
        assert "R28 final receipt sha256" not in surface, label
        assert "all verdicts upgraded" not in surface, label

def test_round29_inflight_disposal_and_malformed_custom_consent_truth_are_bounded():
    """R29 states the two accepted JavaScript-only corrections and their limits.

    The Round-29 record is retained as labelled history below the controlling
    Round-30 documentation-only correction. Its truthful narratives and all
    twelve matrix provenance tails still carry both bounded changes, dated
    nonofficial evidence and explicit coverage honesty. Negative controls
    mutate the historical wording and require stale R28 or overclaiming
    replacements to fail."""
    import json as _json
    readme = _plain(_page("README.md"))
    dsh = _plain(_page("docs/platforms/dsh.md"))
    plan = _plain(_page("docs/plans/dsh-behavioral-parity-remediation.md"))
    controlling = plan[plan.index("## 41. Revision 32 Addendum"):plan.index("## 42. Revision 33 Addendum")]
    gate = _json.loads(_page("docs/conformance/gate-matrix.json"))
    claim = _json.loads(_page("docs/conformance/claim-matrix.json"))
    matrix_fields = [
        ("merge witness", gate["rows"][0]["witness"][0]),
        ("merge side effects", gate["rows"][0]["sideEffects"][1]),
        ("worktree", gate["rows"][5]["witness"][2]),
        ("D7 handoff witness", gate["rows"][11]["witness"][0]),
        ("D7 handoff blocker", gate["rows"][11]["promotion"]["blockedBy"][0]),
        ("D7 acceptance witness", gate["rows"][12]["witness"][0]),
        ("F05 acceptance witness", gate["rows"][12]["witness"][1]),
        ("D08 handoff blocker", gate["rows"][12]["promotion"]["blockedBy"][0]),
        ("D08 acceptance blocker", gate["rows"][12]["promotion"]["blockedBy"][1]),
        ("veto", claim["capabilities"]["control.tool.veto"]["honestLimit"]),
        ("turn block", claim["capabilities"]["control.turn.block"]["honestLimit"]),
        ("agent stop", claim["capabilities"]["event.agent.stop"]["honestLimit"]),
    ]
    fields = [(label, _plain(text)) for label, text in matrix_fields]
    note_backed = [("README", readme), ("DSH", dsh)] + fields

    # Both accepted corrections and the bounded lifecycle must appear in the
    # active truth surfaces, not only in test names or historical prose.
    common = [
        "Round-29",
        "JavaScript-only",
        "turnStopsInFlight",
        "turnSteerState",
        "wire keeps a turnStopsInFlight Map from a verified raw session id to the Set of records for that id's currently pending agent/turn-stopping handlers",
        "Each invocation registers its own local record; its finally block removes only that record while the Map still points to the record's own Set, deleting the Map entry only when that current Set is empty",
        "marks every record in that id's current Set cancelled, clears the Set and removes the Map entry before deleting the retained turnSteerState loop guard",
        "after awaiting listBackgroundJobs, after awaiting the hook ask/evaluation, immediately before calling steer, and after awaiting steer before inserting a guard",
        "discards late job or ask results, never steers the disposed agent and never reinserts or overwrites the guard or tracking for a fresh session reusing the same verified raw session id and turn",
        "Fresh same-id tracking stays independent even while multiple old handlers remain pending, and one sibling handler finishing cannot untrack another handler",
        "There are no per-id tombstones or permanent cancellation entries after disposal: only a still-running handler retains its local cancelled record, and the Map entry is already removed",
        "Unverified, null or blank ids retain the prior no-guess behavior",
        "An already-dispatched steer cannot be retracted through the host API; if it rejects the adapter may log the sink failure and sets no guard",
        "An already-invoked steer promise that never settles holds only the cancelled local record until settlement, while its Map entry is already gone, so this is not a per-id Map leak",
        "There is no new adapter timeout, host cancellation or graceful installed-host turn ending",
        "The Round-28 synchronous key deletion on disposal is historical and superseded as incomplete for this asynchronous race by the bounded Round-29 in-flight cancellation",
        "retains separate compactionSummaries cleanup",
        "only omitted/undefined, null, or a string custom value, including a blank or whitespace string, as absent for raw-click eligibility",
        "rawCustom!==undefined && rawCustom!==null && typeof rawCustom!=='string'",
        "A malformed non-string, non-null custom value such as an object, number, boolean or array beside a valid selected offered label bypasses both exact offered-label raw submission and recommended-suffix raw restoration",
        "falls through to the existing collision-safe selected tag beginning [PACT selected], without serializing the malformed custom content into the answer",
        "retains collision suffix safety against all offered labels across the bundle",
        "never emits the raw offered label, so pinned merge_guard_post exact-label handling cannot treat it as a user click or mint consent",
        "Malformed custom with no valid selection stays skipped and unmapped",
        "blank-string custom with a genuine single-select exact offered label still produces the raw click",
        "recommended-suffix restoration remains valid only when custom is absent, null or blank string",
        "Nonblank string custom remains preserved and tagged as before, multi-select remains tagged, input and answer DTO snapshots remain unchanged and deterministic, and the raw native DTO is untouched",
        "Python product is unchanged and no full Python pass is claimed for Round-29",
        "Coverage is deliberately bounded",
        "Deterministic controlled async tests with fakeCtx and owned and full JavaScript regressions, including the malformed custom unit cases, exercise these two JavaScript-only changes",
        "The official deterministic runtime fixtures F01 and D7 do not positively exercise the new disposal race or the new malformed-custom kinds; Round-29 adds no runtime arm, predicate or live-host witness",
        "The D7/F05 lane remains shadow, blocked and ineligible under its external host limit: structured intent and guidance diagnostics only, never an installed-host graceful turn end",
        "No new live host, model, UI or merge claim is made",
        "These are dated accepted-candidate observations, not official proof",
        "five new async disposal-race tests were recorded failing before the fix",
        "passed 553 tests with 0 failed, 0 cancelled, 0 skipped and 0 todo, exit 0 and duration 27110.3045 milliseconds, up from the prior 546",
        "focused tool_normalization passed 68, exit 0, duration 4375.32 milliseconds",
        "focused turn_stopping plus turn_stop passed 49 when measured before the disjoint tools edit",
        "Python collection is re-measured after truth edits and recorded only in the ledger and handoff",
        "candidate JavaScript counts are nonofficial and no self-measured test output establishes official evidence",
    ]
    for label, surface in note_backed:
        assert "JavaScript-only remediation" in surface, label
        for phrase in common:
            assert phrase in surface, (label, phrase)
        for path_sha in [
            "adapters/dsh/index.js, 150977 bytes, SHA-256 c938b16891e31ea7cf0922525ec895fcb1978a67e01eec5a2a5a19bc41958bb2, +62/-4",
            "adapters/dsh/test/turn_stopping.test.js, 69860 bytes, SHA-256 6c3b614754fd7dd726b7f1344682191a5fd223bb97357bcf97ecaecc56c003c3, +165/-0",
            "adapters/dsh/lib/tools.js, 54457 bytes, SHA-256 2f0a29358485369d41a798e8114fc731408047c46faf98f3d73150f9417c70e4, +13/-9",
            "adapters/dsh/test/tool_normalization.test.js, 222815 bytes, SHA-256 5318c34d69c4d7b2267697767d82543d5c5aaef43379d7f9ff077c790c11233d, +95/-0",
        ]:
            assert path_sha in surface, (label, path_sha)
        assert "final-round29-" not in surface and "final-round-29-" not in surface, label

    # Every matrix field retains its old Round-28 note as provenance and adds
    # the Round-29 correction and unchanged limits rather than replacing it.
    for label, surface in fields:
        assert "Round-28 accepted JavaScript-only session-disposal cleanup" in surface, label
        assert "Round-29 accepted JavaScript-only remediation and truth reconciliation" in surface, label
        assert surface.index("Round-28 accepted JavaScript-only session-disposal cleanup") < surface.index("Round-29 accepted JavaScript-only remediation and truth reconciliation"), label
        for phrase in [
            "F-ARCH-02/F04 original stronger user/model-visible warning requirement remains UNMET as delivered with only operator/developer logger.warn diagnostics",
            "PB-2, the pre-existing Python warm SIGTERM SystemExit defect, remains unfixed and out of scope, neither closed nor upgraded",
            "D08 validate_handoff remains a product-scope documentation-only external limit with no runtime warning",
            "EV-L8-016 remains the sole honest raw divergence; AF03 through AF06 remain verified-not-defect without upgrades",
            "Generic audit is structural only and never certifies eligibility; stale evidence never rewrites live modes; F-TR-01 remains declarative",
            "The excluded supplementary sidecar is never proof, oracle, truth, closure or eligibility authority and requires separate post-emission authorization",
            "The Round-28 official receipts and supplementary sidecar are historical after these tracked Round-29 edits and supply no current proof or eligibility",
            "Current proof and eligibility rest only on the newest final official emitted-and-audited evidence bound to the exact frozen delivery source tree and commit",
            "A later final generation supersedes earlier official proof as historical; missing, stale, unaudited, dirty or mismatching evidence supplies no current proof or eligibility",
            "Its run name remains generic final-round NN with the live fingerprint first eight hexadecimal characters as suffix for the actual final round; no future fingerprint or label is hardcoded as evidence; no future receipt hash or eligibility is anticipated in advance",
            "No final Round-29 count, fingerprint or receipt hash is anticipated here",
        ]:
            assert phrase in surface, (label, phrase)
        if label in ("merge witness", "merge side effects"):
            assert "merge_guard_pre keeps its actual enforced/proven runtime contract, but its human-maintained static promotion declaration is eligible:false with the explicit archived-R38-receipt blocker" in surface, label
            active_prefix = surface.split("Round-33 is the controlling truth", 1)[0]
            assert "eligible:true" not in active_prefix and "eligible: true" not in active_prefix, label
        else:
            # D2-only demotion is never pasted into another row's gate-specific
            # evidence/blocker text. This row keeps its own original meaning
            # plus the clearly labeled append-only PR65 scope clarification.
            assert "merge_guard_pre keeps its actual enforced/proven runtime contract" not in surface, label
            assert surface.endswith(_PR65_PART_A_SCOPE_CLARIFICATION), label
            assert surface.count(_PR65_PART_A_SCOPE_CLARIFICATION) == 1, label

    # The controlling plan uses its own precise wording for both corrections,
    # coverage honesty, every carried limit and the strict sidecar classifier.
    for phrase in [
        "At the earlier Round-29 freeze, Revision 32 was the controlling Round-29 truth and truth-test reconciliation for two accepted JavaScript-only product corrections; this section is retained as historical record only and superseded by Revision 41 §50.",
        "The first closes a bounded in-flight continuation cleanup race for agent/turn-stopping handlers across session disposal in adapters/dsh/index.js.",
        "The second hardens AskUserQuestion answer normalization in adapters/dsh/lib/tools.js so malformed non-string custom values beside a selected offered label never collapse into a raw click.",
        "Both corrections alter adapter behavior only; this reconciliation changes only its owned tracked documentation, canonical matrices and truth tests.",
        "wire now keeps turnStopsInFlight, a Map from each verified raw session id to the Set of records for that id's currently pending agent/turn-stopping handlers.",
        "Each invocation registers its own local record before doing work.",
        "Its finally block calls endTurnStopContinuation",
        "On a verified session/disposed event, the adapter synchronously cancels the bounded in-flight work before deleting the retained turnSteerState loop guard.",
        "A running old handler checks its local cancellation state after awaiting listBackgroundJobs, after awaiting the hook ask/evaluation, immediately before calling steer, and after awaiting steer before it could set a guard.",
        "An already-dispatched steer cannot be retracted through the host API",
        "An already-invoked steer that never settles holds only that cancelled local record while its Map entry is already gone, so this is not a per-id Map leak.",
        "answersByQuestion now allows raw-click handling only when custom is omitted/undefined, null, or a string, including a blank or whitespace-only string.",
        "It explicitly computes malformedCustom = rawCustom!==undefined && rawCustom!==null && typeof rawCustom!=='string'.",
        "That tagged result never equals an offered label on any question, so pinned merge_guard_post exact-label handling cannot treat it as a user click or mint consent",
        "Malformed custom with no valid selection stays skipped and unmapped.",
        "This is JavaScript adapter normalization only: it changes no merge authority, enforce policy or gate verdict and adds no new live host, model, UI or merge claim.",
        "Coverage honesty is explicit.",
        "The official deterministic runtime fixtures F01 and D7 do not positively exercise the new disposal race or the new malformed custom kinds",
        "All earlier limits are carried unchanged.",
        "F-ARCH-02/F-04 remains documentation-only.",
        "Generic audit is structural only and never certifies eligibility; stale evidence never rewrites live modes; F-TR-01 remains declarative.",
        "Sidecar handling fails closed on claimed-current mismatches and recognizes history only for explicitly superseded or verified older self-consistent snapshots; it never supplies current proof.",
        "A later final generation supersedes earlier official proof as historical; missing, stale, unaudited, dirty or mismatching evidence supplies no current proof or eligibility.",
        "No final Round-29 count, fingerprint or receipt hash is anticipated here.",
        "no future fingerprint or label is hardcoded as evidence; no future receipt hash or eligibility is anticipated in advance.",
        "pre-emission receipt/fingerprint freshness failures from edited tracked truth are expected consequences of invalidation",
        "candidate JavaScript counts are nonofficial, and no unmeasured pass or final official count is invented",
    ]:
        assert phrase in controlling, phrase
    assert "Round-29" in controlling and "Round-28 is the controlling" not in controlling
    assert "## 40. Revision 31 Addendum" in plan and "## 41. Revision 32 Addendum" in plan
    assert "At the earlier Round-28 freeze, Revision 31 was the controlling Round-28 truth and truth-test reconciliation" in plan[plan.index("## 40. Revision 31 Addendum"):plan.index("## 41. Revision 32 Addendum")]
    assert "this section is retained as historical record only." in plan[plan.index("## 40. Revision 31 Addendum"):plan.index("## 41. Revision 32 Addendum")]
    for label, surface in [("README", readme), ("DSH", dsh)]:
        assert "Historical Round-29 record, superseded by the Round-30 record above and retained for provenance only." in surface, label
        assert "Historical Round-29 technical note, superseded by the Round-30 record above and retained for provenance only." in surface, label
        assert "At the earlier Round-29 freeze, Round-29 was the controlling truth and truth-test reconciliation for the accepted JavaScript-only remediation" in surface, label
        assert "At the earlier Round-31 freeze, Round-31 was the controlling truth and truth-test reconciliation for the merged PR #64 delivery." in surface, label
        assert "At the earlier Round-30 freeze, Round-30 was the controlling truth and truth-test reconciliation for the accepted documentation-only correction RT29-DOC-01" in surface, label
        assert "Round-30 is the controlling truth" not in surface, label
        assert "Historical Round-28 record, superseded by the Round-29 record above and retained for provenance only." in surface, label
        assert "Round-29 is the controlling truth" not in surface, label
        assert "Round-28 is the controlling" not in surface, label
        assert "newest final official emitted-and-audited" in surface, label
        assert "requires separate post-emission authorization" in surface, label

    # Negative controls: restoring a stale affirmative Round-28 or Round-29
    # current claim, dropping cancellation boundaries, restoring raw-label
    # minting, inventing host coverage, officialized counts or visible warnings
    # must be detectable.
    stale_r28 = "Round-28 is the controlling truth and truth-test reconciliation for the accepted JavaScript-only session-disposal cleanup"
    canonical_r29_history = "At the earlier Round-29 freeze, Round-29 was the controlling truth and truth-test reconciliation for the accepted JavaScript-only remediation"
    for label, surface in [("README", readme), ("DSH", dsh)]:
        assert canonical_r29_history in surface and stale_r28 not in surface, label
        mutated = surface.replace(canonical_r29_history, stale_r28)
        assert stale_r28 in mutated and _missing(mutated, [canonical_r29_history]) == [canonical_r29_history], label
    stale_plan = "Revision 31 is the controlling Round-28 truth and truth-test reconciliation"
    canonical_plan_history = "At the earlier Round-29 freeze, Revision 32 was the controlling Round-29 truth and truth-test reconciliation"
    assert canonical_plan_history in controlling and stale_plan not in controlling
    mutated = controlling.replace(canonical_plan_history, stale_plan)
    assert stale_plan in mutated and _missing(mutated, [canonical_plan_history]) == [canonical_plan_history]

    replacements = [
        ("There are no per-id tombstones or permanent cancellation entries after disposal", "Disposal leaves permanent per-id tombstones that cancel all fresh same-id turns"),
        ("never steers the disposed agent and never reinserts or overwrites the guard or tracking for a fresh session", "may steer the disposed agent and reinserts and overwrites the guard and tracking for a fresh session"),
        ("An already-dispatched steer cannot be retracted through the host API", "An already-dispatched steer is retracted through the host API"),
        ("There is no new adapter timeout, host cancellation or graceful installed-host turn ending", "There is a new adapter timeout, host cancellation and graceful installed-host turn ending"),
        ("never emits the raw offered label, so pinned merge_guard_post exact-label handling cannot treat it as a user click or mint consent", "emits the raw offered label so pinned merge_guard_post treats the malformed value as a genuine user click and mints consent"),
        ("Malformed custom with no valid selection stays skipped and unmapped", "Malformed custom with no valid selection becomes a raw user click"),
        ("still produces the raw click", "is forced into the selected tag instead of producing the raw click"),
        ("An already-invoked steer promise that never settles holds only the cancelled local record until settlement", "A permanently pending old handler retains a per-id Map entry that leaks until settlement"),
        ("The official deterministic runtime fixtures F01 and D7 do not positively exercise the new disposal race or the new malformed-custom kinds", "The official deterministic runtime fixtures F01 and D7 positively exercise the new disposal race and the new malformed-custom kinds"),
        ("no full Python pass is claimed for Round-29", "a full Python pass is officially confirmed for Round-29"),
        ("passed 553 tests with 0 failed, 0 cancelled, 0 skipped and 0 todo", "passed 801 official final runtime predicates with full installed-host proof"),
        ("warning requirement remains UNMET as delivered", "warning requirement is met by an installed user-visible warning"),
    ]
    for canonical, stale in replacements:
        assert stale not in readme and stale not in dsh, stale
        for label, surface in note_backed:
            assert canonical in surface, (label, canonical)
            mutated = surface.replace(canonical, stale)
            assert stale in mutated, (label, stale)
            assert _missing(mutated, [canonical]) == [canonical], (label, canonical)
    # The plan-specific truthful boundary is also non-vacuous.
    plan_canonical = "Sidecar handling fails closed on claimed-current mismatches and recognizes history only for explicitly superseded or verified older self-consistent snapshots; it never supplies current proof."
    plan_stale = "Sidecar handling accepts any claimed-current sidecar as evidence and treats its run name as current proof."
    assert plan_canonical in controlling and plan_stale not in controlling
    mutated = controlling.replace(plan_canonical, plan_stale)
    assert plan_stale in mutated and _missing(mutated, [plan_canonical]) == [plan_canonical]
    assert "all verdicts upgraded" not in controlling and "R29 is the current final generation" not in controlling
    for label, surface in note_backed + [("plan controlling", controlling)]:
        assert "all verdicts upgraded" not in surface and "R29 is the current final generation" not in surface, label
        assert "final-round28-" not in surface and "final-round-28-" not in surface, label

def test_round30_docs_only_malformed_custom_consent_correction_is_bounded():
    """The labelled historical R30 record corrected malformed-custom consent prose without claiming product changes; Round-35 controls.

    The retained historical R30 note remains provenance; current assertions distinguish
    the Round-35 active record from the explicitly withdrawn Round-34 quotations.

    The documentation-only RT29-DOC-01 correction reconciles the living README,
    DSH manual, retained plan acceptance paragraph, canonical matrices and truth
    tests with the already-correct Round-29 adapter behavior. Positive checks
    bind the absent-versus-malformed contract and all carried limits; negative
    controls reject stale current wording, raw-click/mint collapse, invented
    runtime witnesses or official counts, and generic absolute parity while
    preserving explicitly labelled historical records."""
    import json as _json
    readme_raw = _page("README.md")
    dsh_raw = _page("docs/platforms/dsh.md")
    plan_raw = _page("docs/plans/dsh-behavioral-parity-remediation.md")
    readme = _plain(readme_raw)
    dsh = _plain(dsh_raw)
    plan = _plain(plan_raw)
    gate = _json.loads(_page("docs/conformance/gate-matrix.json"))
    claim = _json.loads(_page("docs/conformance/claim-matrix.json"))
    matrix_fields = [
        ("merge witness", gate["rows"][0]["witness"][0]),
        ("merge side effects", gate["rows"][0]["sideEffects"][1]),
        ("worktree", gate["rows"][5]["witness"][2]),
        ("D7 handoff witness", gate["rows"][11]["witness"][0]),
        ("D7 handoff blocker", gate["rows"][11]["promotion"]["blockedBy"][0]),
        ("D7 acceptance witness", gate["rows"][12]["witness"][0]),
        ("F05 acceptance witness", gate["rows"][12]["witness"][1]),
        ("D08 handoff blocker", gate["rows"][12]["promotion"]["blockedBy"][0]),
        ("D08 acceptance blocker", gate["rows"][12]["promotion"]["blockedBy"][1]),
        ("veto", claim["capabilities"]["control.tool.veto"]["honestLimit"]),
        ("turn block", claim["capabilities"]["control.turn.block"]["honestLimit"]),
        ("agent stop", claim["capabilities"]["event.agent.stop"]["honestLimit"]),
    ]
    fields = [(label, _plain(text)) for label, text in matrix_fields]
    note_backed = [("README", readme), ("DSH", dsh)] + fields

    # All twelve matrix tails retain the earlier R28 and R29 notes and append
    # the R30 correction; README/DSH carry it in their live R30 record.
    common = [
  "changes no product code in JavaScript or Python",
  "no installed-host behavior, no receipts-production behavior, no runtime arm, predicate or witness, no gate verdict, no parity verdict, no promotion and no closure verdict.",
  "no fresh product test pass or final official evidence count is claimed or invented for Round-30.",
  "older living reference paragraphs in README.md, the manual portion of docs/platforms/dsh.md and the retained non-historical product-design Acceptance paragraph in docs/plans/dsh-behavioral-parity-remediation.md",
  "old narrative inside gate row merge_guard_pre witness and claim veto honestLimit",
  "treated every non-string custom as absent",
  "explicitly historical older revisions in the plan remain unchanged as dated historical record",
  "truthful labelled Round-29 product records remain retained",
  "Only an omitted/undefined custom, null, or a string custom that is empty, blank or whitespace-only is absent for raw-click eligibility.",
  "Nonblank string custom is preserved verbatim including surrounding whitespace and is tagged alone or with selections, never raw-clicked.",
  "A malformed non-string, non-null custom value such as an object, number, boolean or array is distinct from absence",
  "alone with no retained selected strings it is skipped and unmapped",
  "beside any retained selected string, including a genuine single-select exact offered label, it bypasses both exact offered-label raw submission and Recommended-suffix raw restoration",
  "falls through to the existing collision-safe selected-only tag beginning [PACT selected].",
  "Collision suffix safety against all offered labels across the bundle is retained",
  "the malformed custom value is never serialized into the answer",
  "tagged output never emits the raw offered label so pinned merge_guard_post exact-label handling cannot treat it as a user click or mint consent",
  "Recommended-suffix restoration is valid only when custom is omitted/undefined, null or an empty/blank/whitespace-only string.",
  "Nonblank string custom alone or mixed is preserved and tagged as before, multi-select remains tagged, input and answer DTO snapshots remain deterministic and unchanged, and native/model-facing DTOs remain untouched.",
  "A fully empty answer with neither retained selected strings nor nonblank string custom is skipped.",
  "JavaScript adapter normalization only and does not change merge authority, enforce policy or gate verdict",
  "no new live host, model, UI or merge claim is made",
  "earlier controlled consent arms do not claim a new malformed-kind runtime witness",
  "Round-29 accepted JavaScript-only product corrections remain in force unchanged",
  "bounded turnStopsInFlight cleanup",
  "answersByQuestion",
  "Round-28 synchronous disposal deletion remains historical and incomplete for the asynchronous race",
  "official deterministic runtime fixtures F01 and D7 do not positively exercise",
  "Round-29 dated candidate JavaScript observations are historical and nonofficial",
  "no new runtime arm, predicate, witness, durable host graceful ending or fresh Round-30 product test count is supplied",
  "documentation-only correction changes the tracked truth tree fingerprint",
  "Round-29 official receipts, audited bundle, supplementary sidecar and all earlier official generations are historical and withdrawn as current proof or eligibility after these edits.",
  "No final Round-30 count, fingerprint, receipt hash or run binding is anticipated or invented here.",
  "Current proof and eligibility rest only on the newest final official emitted-and-audited evidence bound to the exact frozen delivery source tree and commit.",
  "A later final generation supersedes earlier official proof as historical; missing, stale, unaudited, dirty or mismatching evidence supplies no current proof or eligibility.",
  "final-round NN with the live fingerprint first eight hexadecimal characters as suffix for the actual final round",
  "no future fingerprint or label is hardcoded as evidence",
  "excluded supplementary sidecar is never proof, oracle, truth, closure or eligibility authority and requires separate post-emission authorization",
  "All earlier accepted limits are carried unchanged.",
  "original stronger user/model-visible warning requirement remains UNMET as delivered",
  "only structured operator/developer logger.warn diagnostics",
  "PB-2, the pre-existing Python warm SIGTERM SystemExit defect, remains unfixed and out of scope, neither closed nor upgraded.",
  "D7 and acceptance_stall_launcher under EXT-F05 remain shadow, blocked and ineligible",
  "structured intent and guidance diagnostics only, never an installed-host graceful turn end",
  "D08 validate_handoff remains a product-scope documentation-only external limit with no runtime warning.",
  "EV-L8-016 remains the sole honest raw divergence; AF03 through AF06 remain verified-not-defect without upgrades",
  "merge_guard_pre keeps its actual enforced/proven mode",
  "human-maintained static eligible:true declaration is justified only by newest final official emitted-and-audited F01 schemaVersion 2 evidence",
  "Generic audit is structural only and never certifies eligibility; stale evidence never rewrites live modes; F-TR-01 remains declarative.",
  "Live installed-host jobs, live LLM steering, UI clicks and other explicitly unobserved reach remain unobserved",
  "none of these bounded truth corrections is a generic absolute parity or universal guarantee claim."
]
    for label, surface in note_backed:
        missing = _missing(surface, common)
        assert missing == [], (label, missing)
        assert "Round-28" in surface and "Round-29" in surface, label
        assert "Round-30" in surface and "documentation-only" in surface, label
        for stale in (
            "Round-30 changes product JavaScript code",
            "Round-30 changes product Python code",
            "Round-30 introduces a new runtime witness",
        ):
            assert stale not in surface, (label, stale)
    for label, surface in fields:
        assert "Round-28 accepted JavaScript-only session-disposal cleanup" in surface, label
        assert "Round-29 accepted JavaScript-only" in surface, label
        assert "Round-30 accepted documentation-only truth correction" in surface, label

    stale_consent = [
        "Non-blank string custom is preserved verbatim including surrounding whitespace; absent, non-string or whitespace-only custom is absent.",
        "Nonblank string custom is preserved verbatim including surrounding whitespace; absent, non-string or whitespace-only custom is absent.",
        "absent, non-string or whitespace-only custom is absent",
        "absent, non-string or whitespace-only custom is null.",
        "An answer with neither retained selected strings nor nonblank custom is skipped.",
        "Without custom, raw selected-only becomes an ordinary clicked offered label",
    ]
    for label, surface in [("README", readme), ("DSH", dsh)]:
        assert "Round-35 is the controlling truth and truth-test reconciliation for two confirmed P3 archive-writer truth-contract defects on the integrated PR #64 branch: F-R34-SEC-01, mode-check ordering, and D-R34-01, exception-contract overstatement." in surface, label
        active_manual = surface if label == "README" else _plain(dsh_raw[:dsh_raw.index("<!-- gate-matrix:begin -->")])
        assert "**Historical Round-33 record, superseded by the Round-34 record above and retained for provenance only.** At the earlier Round-33 freeze, Round-33 was the controlling truth and truth-test reconciliation for anchored evidence-archive hardening on the integrated PR #64 branch." in active_manual, label
        assert "**Historical Round-33 technical note, superseded by the Round-34 record above and retained for provenance only.** At the earlier Round-33 freeze, Round-33 was the truth and evidence-tooling reconciliation for anchored evidence-archive hardening on the integrated PR #64 branch." in active_manual, label
        r34_record_label = "**Historical Round-34 record, superseded by the Round-35 record above and retained for provenance only; its claims that exact mode was checked before fchmod and that later normalization failures propagate raw exceptions are withdrawn and corrected by the Round-35 record.** At that earlier freeze the inaccurate Round-34 record read verbatim: Round-34 is the controlling truth and truth-test reconciliation for the accepted docstring-only correction of the Round-33 evidence-archive writer contract on the integrated PR #64 branch."
        r34_technical_label = "**Historical Round-34 technical note, superseded by the Round-35 record above and retained for provenance only; its overbroad mode-check ordering and universal raw-exception claims are withdrawn and corrected by the Round-35 record.** At that earlier freeze the inaccurate Round-34 technical note read verbatim: Round-34 is the truth and evidence-tooling reconciliation for the accepted docstring-only correction of Round-33 archive-writer contracts on the integrated PR #64 branch."
        assert r34_record_label in active_manual, label
        assert r34_technical_label in active_manual, label
        assert active_manual.count("Round-35 is the controlling truth") == 1, label
        assert active_manual.index("Round-35 is the controlling truth") < active_manual.index("Historical Round-34 record"), label
        assert "Round-33 is the controlling truth" not in active_manual, label
        assert "**Historical Round-32 record, superseded by the Round-33 record above and retained for provenance only; its absolute archive wording is withdrawn and corrected by the Round-33 record.** At the earlier Round-32 freeze, Round-32 was the controlling truth and truth-test reconciliation for bounded evidence-archive normalization hygiene on the integrated PR #64 branch." in surface, label
        assert "Round-32 is the controlling truth" not in active_manual, label
        assert "Round-30 is the controlling truth" not in surface, label
        assert "**Historical Round-30 record, superseded by the Round-31 record above and retained for provenance only.**" in surface, label
        assert "**Historical Round-30 technical note, superseded by the Round-31 record above and retained for provenance only.**" in surface, label
        assert "At the earlier Round-30 freeze, Round-30 was the controlling truth and truth-test reconciliation for the accepted documentation-only correction RT29-DOC-01" in surface, label
        assert "Historical Round-29 record, superseded by the Round-30 record above and retained for provenance only." in surface, label
        assert "Historical Round-29 technical note, superseded by the Round-30 record above and retained for provenance only." in surface, label
        assert "Round-29 is the controlling truth" not in surface, label
        assert "Round-28 is the controlling truth" not in surface, label
        for stale in stale_consent:
            assert stale not in surface, (label, stale)

    # The DSH task-board merge-approval paragraph is living manual prose, not
    # generated history: bind its correction directly rather than relying on
    # the active summary elsewhere in the same page.
    marker = "**Merge approvals (continued).**"
    assert dsh_raw.count(marker) == 1
    dsh_merge_tail = _plain(dsh_raw[dsh_raw.index(marker):])
    dsh_tail_claims = [
        "Nonblank string custom is preserved verbatim including surrounding whitespace and is tagged alone or with selections, never raw-clicked.",
        "Only an omitted/undefined custom, null, or a string custom that is empty, blank or whitespace-only is absent for raw-click eligibility; a malformed non-string, non-null custom value is not absence.",
        "malformed non-string custom with no retained selection is likewise skipped and unmapped",
        "never uses Recommended-suffix restoration: it falls through to the collision-safe selected-only tag beginning [PACT selected] , without serializing the malformed custom value into the answer",
        "can mint only when custom is omitted/undefined, null, or an empty, blank or whitespace-only string",
        "multi-select, duplicate-label, ambiguous, malformed-custom-bearing or nonblank string custom-bearing answers cannot mint and pinned refusal mints or consumes nothing.",
    ]
    assert _missing(dsh_merge_tail, dsh_tail_claims) == []
    for stale in stale_consent:
        assert stale not in dsh_merge_tail, stale

    # The retained nonhistorical product-design Acceptance paragraph in the
    # plan is corrected; older explicitly historical sections stay verbatim.
    acceptance_lines = [
        line for line in plan_raw.splitlines()
        if line.startswith("**Acceptance.** A05/A08/A10 tests plus fresh real worker/pinned hook receipt")
    ]
    assert len(acceptance_lines) == 1
    acceptance = _plain(acceptance_lines[0])
    acceptance_claims = [
        "Only omitted/undefined, null, or a string custom that is empty, blank or whitespace-only is absent for raw-click eligibility; a malformed non-string, non-null custom value is not absence.",
        "An answer with neither retained selected strings nor nonblank string custom is skipped; malformed non-string custom with no retained selection is likewise skipped and unmapped.",
        "Without a nonblank string custom, and only when custom is omitted/undefined, null or an empty, blank or whitespace-only string, raw selected-only becomes an ordinary clicked offered label",
        "A malformed non-string, non-null custom beside any retained selected string likewise never raw-clicks and never uses Recommended-suffix restoration",
        "falls through to the collision-safe selected-only tag beginning [PACT selected] , without serializing the malformed custom value into the answer.",
        "malformed non-string custom never reaches either raw-custom serialization branch.",
        "can mint only when custom is omitted/undefined, null, or an empty, blank or whitespace-only string, and successful guarded Bash merge consumes the token",
        "multi-select, duplicate-label, ambiguous, malformed-custom-bearing or nonblank string custom-bearing answers cannot mint and pinned refusal mints or consumes nothing.",
    ]
    assert _missing(acceptance, acceptance_claims) == []
    for stale in stale_consent:
        assert stale not in acceptance, stale

    active_marker = "## 50. Revision 41 Addendum"
    r34_history_marker = "## 46. Revision 37 Addendum"
    r33_history_marker = "## 45. Revision 36 Addendum"
    r32_history_marker = "## 44. Revision 35 Addendum"
    r31_history_marker = "## 43. Revision 34 Addendum"
    r30_marker = "## 42. Revision 33 Addendum"
    assert plan_raw.splitlines()[0] == "# DSH Behavioral Parity Remediation Plan (Revision 41)"
    active_index = plan.index(active_marker)
    assert r34_history_marker in plan
    r33_history_index = plan.index(r33_history_marker)
    r32_history_index = plan.index(r32_history_marker)
    r31_history_index = plan.index(r31_history_marker)
    r30_index = plan.index(r30_marker)
    history = plan[:r30_index]
    controlling = plan[r30_index:r31_history_index]
    plan_claims = [
  "## 42. Revision 33 Addendum — Round-30 docs-only malformed-custom consent truth correction RT29-DOC-01 (historical; superseded by Revision 41 §50)",
  "At the earlier Round-30 freeze, Round-30 was the controlling truth and truth-test reconciliation for the accepted documentation-only correction RT29-DOC-01.",
  "reconciles active prose, canonical matrices and truth tests with adapter behavior already correctly implemented and accepted in Round 29",
  "Revision 32 §41 is retained as historical record only and superseded by controlling Revision 41 §50.",
  "substantive Round-29 JavaScript-only product corrections remain landed and in force unchanged",
  "Round-28 synchronous disposal deletion remains historical and incomplete for that asynchronous race.",
  "Round-24 and Round-26 substantive landed truth and the Round-27 diagnostic provenance behavior remain carried forward.",
  "Round-30 corrects those passages and matrices.",
  "Explicitly historical earlier plan sections remain verbatim as dated historical record, including the earlier revision wording that described the behavior before Round 29; they are not current truth.",
  "A nonblank string custom is preserved verbatim including surrounding whitespace and is tagged alone or with selections, never raw-clicked.",
  "Alone with no retained selected strings it is skipped and unmapped.",
  "Beside any retained selected string, including a genuine single-select exact offered label, it bypasses both exact offered-label raw submission and Recommended-suffix raw restoration and falls through to the existing collision-safe selected-only tag beginning [PACT selected].",
  "Recommended-suffix restoration remains valid only when custom is omitted/undefined, null or an empty, blank or whitespace-only string.",
  "This is JavaScript adapter normalization only: it changes no merge authority, enforce policy or gate verdict",
  "Truth tests in python/tests/test_docs_claims.py assert the corrected absent-versus-malformed distinction across README.md, the manual DSH reference paragraphs and the twelve matrix truth fields that carry the current bounded note.",
  "Positive assertions require omitted/undefined and null and empty, blank or whitespace-only string custom to remain the only absent kinds for raw-click eligibility",
  "Recommended-suffix restoration is limited to the absent kinds.",
  "Mutation negative controls reject the old stale assertions that non-string custom is absent or that malformed custom beside a selection returns a raw offered label, collapses into a raw click, restores a Recommended label, serializes malformed content or mints or consumes a token.",
  "Truthful labelled Round-29 and Round-28 records remain retained and are distinguished from active controlling truth",
  "earlier meaningful assertions and strict receipt-freshness checks are not weakened.",
  "Sidecar handling fails closed on claimed-current mismatches and recognizes history only for explicitly superseded or verified older self-consistent snapshots; it never supplies current proof.",
  "pre-emission receipt and fingerprint freshness failures from edited tracked truth are expected consequences of invalidation and are reported candidly, never suppressed or worked around.",
  "Round-30 changes documentation, canonical matrices, truth tests and the measured Python collection ledger only.",
  "No fresh product test run, installed-host run, live UI/LLM observation or official evidence count is claimed for Round-30.",
  "Dated Round-29 candidate JavaScript observations remain historical, scoped and nonofficial",
  "The Python collect-only count is freshly re-measured after these truth-test edits and recorded only in the test ledger and handoff.",
  "Only the lead's freeze, official emission and audit on the exact frozen delivery source can establish final Round-30 artifact hashes, counts, fingerprint or eligibility."
]
    assert _missing(controlling, plan_claims) == []
    for stale in stale_consent:
        assert stale not in controlling, stale
    assert "Revision 32 §41 is retained as historical record only and superseded by controlling Revision 41 §50." in controlling
    assert "Revision 41 and Section 50 control current truth." in plan[:12000]
    assert "Revision 33 and Section 42 controlled current truth at that earlier freeze." in history
    assert plan[active_index:].startswith(active_marker + " — Round-38 test-only fixture portability for the native /tmp spelling maintenance candidate truth reconciliation (controlling)")
    assert "Revision 34 §43 record is retained as dated historical provenance" in plan[r32_history_index:r33_history_index]
    assert "The Revision 34 §43 record is retained as dated historical provenance" in plan[r32_history_index:r33_history_index]
    assert "Round-31 was the controlling truth and truth-test reconciliation for the merged PR #64 delivery." in plan[r31_history_index:active_index]
    assert "## 41. Revision 32 Addendum" in history
    assert "(historical; superseded by Revision 41 §50)" in history
    assert "At the earlier Round-29 freeze, Revision 32 was the controlling Round-29 truth and truth-test reconciliation for two accepted JavaScript-only product corrections; this section is retained as historical record only and superseded by Revision 41 §50." in history
    assert "Round-29 is the controlling truth" not in history and "Revision 32 is the controlling Round-29" not in history
    # Historical older wording remains verbatim as dated record, not active truth.
    for old_record in (
        stale_consent[0],
        stale_consent[2],
        stale_consent[4],
        stale_consent[5],
    ):
        assert old_record in history, old_record

    # Mutation controls: replacing the repaired contract with each stale or
    # overclaiming assertion must remove the canonical claim from every active
    # truth surface, so a missing phrase cannot pass vacuously.
    replacements = [
        (
            "Only an omitted/undefined custom, null, or a string custom that is empty, blank or whitespace-only is absent for raw-click eligibility.",
            "Every non-string custom, including a malformed object, number, boolean or array, is treated as absent for raw-click eligibility.",
        ),
        (
            "alone with no retained selected strings it is skipped and unmapped",
            "Malformed non-string custom with no retained selection returns a raw offered label and mints consent",
        ),
        (
            "falls through to the existing collision-safe selected-only tag beginning [PACT selected].",
            "falls through to a raw click on the offered label, serializes malformed custom content into the answer and mints consent.",
        ),
        (
            "the malformed custom value is never serialized into the answer",
            "the malformed custom value is serialized into the answer as JSON text",
        ),
        (
            "Recommended-suffix restoration is valid only when custom is omitted/undefined, null or an empty/blank/whitespace-only string.",
            "Recommended-suffix restoration is valid even with malformed non-string custom and collapses into a raw clicked label.",
        ),
        (
            "Nonblank string custom is preserved verbatim including surrounding whitespace and is tagged alone or with selections, never raw-clicked.",
            "Nonblank string custom is trimmed and converted into a raw-clicked offered label.",
        ),
        (
            "no new live host, model, UI or merge claim is made",
            "a new live installed-host UI and model merge witness is established",
        ),
        (
            "earlier controlled consent arms do not claim a new malformed-kind runtime witness",
            "earlier controlled consent arms positively witnessed every malformed custom kind",
        ),
        (
            "Round-29 dated candidate JavaScript observations are historical and nonofficial",
            "Round-29 dated candidate JavaScript observations are official Round-30 runtime proof",
        ),
        (
            "no new runtime arm, predicate, witness, durable host graceful ending or fresh Round-30 product test count is supplied",
            "new runtime arms and witness supply the installed-host graceful ending and fresh Round-30 product count",
        ),
        (
            "No final Round-30 count, fingerprint, receipt hash or run binding is anticipated or invented here.",
            "Final Round-30 hashes, count 801 and run binding final-round30-00000000 are established here.",
        ),
        (
            "documentation-only correction changes the tracked truth tree fingerprint",
            "documentation-only correction leaves the tracked truth tree fingerprint unchanged and preserves Round-29 proof current",
        ),
        (
            "Round-29 official receipts, audited bundle, supplementary sidecar and all earlier official generations are historical and withdrawn as current proof or eligibility after these edits.",
            "Round-29 official receipts and sidecar remain current proof and eligibility after these truth-only edits.",
        ),
        (
            "A later final generation supersedes earlier official proof as historical; missing, stale, unaudited, dirty or mismatching evidence supplies no current proof or eligibility.",
            "Any claimed-current, stale or unaudited generation supplies current proof and eligibility.",
        ),
        (
            "excluded supplementary sidecar is never proof, oracle, truth, closure or eligibility authority and requires separate post-emission authorization",
            "excluded supplementary sidecar is proof and eligibility authority without further authorization",
        ),
        (
            "PB-2, the pre-existing Python warm SIGTERM SystemExit defect, remains unfixed and out of scope, neither closed nor upgraded.",
            "PB-2 is closed_fixed and upgraded after this documentation-only correction.",
        ),
        (
            "D7 and acceptance_stall_launcher under EXT-F05 remain shadow, blocked and ineligible",
            "D7 and acceptance_stall_launcher under EXT-F05 are promoted to enforced and eligible diagnostics",
        ),
        (
            "structured intent and guidance diagnostics only, never an installed-host graceful turn end",
            "structured diagnostics now provide an installed-host graceful turn end",
        ),
        (
            "D08 validate_handoff remains a product-scope documentation-only external limit with no runtime warning.",
            "D08 validate_handoff is enforced with a visible runtime warning.",
        ),
        (
            "EV-L8-016 remains the sole honest raw divergence; AF03 through AF06 remain verified-not-defect without upgrades",
            "EV-L8-016 is eliminated and all verdicts are upgraded",
        ),
        (
            "original stronger user/model-visible warning requirement remains UNMET as delivered",
            "original stronger user/model-visible warning requirement is met as delivered with a visible warning",
        ),
        (
            "Generic audit is structural only and never certifies eligibility; stale evidence never rewrites live modes; F-TR-01 remains declarative.",
            "Generic audit certifies eligibility and stale evidence rewrites live modes to enforce.",
        ),
        (
            "Live installed-host jobs, live LLM steering, UI clicks and other explicitly unobserved reach remain unobserved",
            "Live installed-host jobs, LLM steering, UI clicks and all other reach are observed and universally guaranteed",
        ),
        (
            "none of these bounded truth corrections is a generic absolute parity or universal guarantee claim.",
            "these corrections establish generic absolute parity and universal guarantees.",
        ),
    ]
    for canonical, stale in replacements:
        assert canonical in common, canonical
        assert stale not in readme and stale not in dsh and stale not in controlling, stale
        for label, surface in note_backed:
            assert canonical in surface, (label, canonical)
            mutated = surface.replace(canonical, stale)
            assert stale in mutated, (label, stale)
            assert _missing(mutated, [canonical]) == [canonical], (label, canonical)

    plan_replacements = [
        (
            "Revision 32 §41 is retained as historical record only and superseded by controlling Revision 41 §50.",
            "Revision 32 §41 remains the active controlling rule and Revision 33 §42 is decorative history.",
        ),
        (
            "Explicitly historical earlier plan sections remain verbatim as dated historical record, including the earlier revision wording that described the behavior before Round 29; they are not current truth.",
            "Earlier plan sections are silently rewritten to current truth and their old consent wording is active.",
        ),
        (
            "Mutation negative controls reject the old stale assertions that non-string custom is absent or that malformed custom beside a selection returns a raw offered label, collapses into a raw click, restores a Recommended label, serializes malformed content or mints or consumes a token.",
            "Mutation negative controls accept malformed custom beside a selection as a raw offered label, click and mint.",
        ),
        (
            "No fresh product test run, installed-host run, live UI/LLM observation or official evidence count is claimed for Round-30.",
            "Round-30 officially reruns JavaScript and Python products with fresh live UI/LLM observations.",
        ),
        (
            "Only the lead's freeze, official emission and audit on the exact frozen delivery source can establish final Round-30 artifact hashes, counts, fingerprint or eligibility.",
            "Truth-test output alone establishes final Round-30 eligibility without freeze, emission or audit.",
        ),
    ]
    for canonical, stale in plan_replacements:
        assert canonical in controlling, canonical
        assert stale not in controlling, stale
        mutated = controlling.replace(canonical, stale)
        assert stale in mutated and _missing(mutated, [canonical]) == [canonical]

    # Corrected active prose never permits raw-output collapse, minting from a
    # malformed custom value, upgraded witness status or an absolute parity claim.
    forbidden = (
        "all verdicts upgraded",
        "generic absolute parity is achieved",
        "Round-30 is a final official proof",
    )
    for label, surface in note_backed + [("plan controlling", controlling), ("DSH merge tail", dsh_merge_tail), ("plan acceptance", acceptance)]:
        for stale in forbidden:
            # These affirmative overclaims are absent from the canonical note;
            # mutation controls above exercise the rejected-negative wording.
            assert stale not in surface, (label, stale)


def test_round31_merged_pr64_integration_truth_is_bounded():
    """R31 remains landed product and historical truth, now explicitly superseded as active status.

    Revision 38 carries the merged Kimi/DSH scope and failure boundary with its corrected carried limits. The old
    Round-31 record is labelled history in the living manual and plan, while the
    appended matrix provenance retains the complete earlier note after R32.
    """
    import json as _json

    raw_readme = _page("README.md")
    raw_dsh = _page("docs/platforms/dsh.md")
    raw_plan = _page("docs/plans/dsh-behavioral-parity-remediation.md")
    readme = _plain(raw_readme)
    dsh_manual_only = _plain(raw_dsh[: raw_dsh.index("<!-- gate-matrix:begin -->")])
    plan = _plain(raw_plan)

    r31_start = raw_plan.index("## 43. Revision 34 Addendum")
    r32_start = raw_plan.index("## 44. Revision 35 Addendum")
    historical_r31_plan = _plain(raw_plan[r31_start:r32_start])
    active_r32_plan = _plain(raw_plan[r32_start:])
    earlier_plan = _plain(raw_plan[:r31_start])

    assert raw_plan.startswith("# DSH Behavioral Parity Remediation Plan (Revision 41)\n")
    assert raw_plan.splitlines()[0] == "# DSH Behavioral Parity Remediation Plan (Revision 41)"
    assert raw_plan.count("(controlling)") == 1
    r33_start = raw_plan.index("## 45. Revision 36 Addendum")
    r34_start = raw_plan.index("## 46. Revision 37 Addendum")
    r35_start = raw_plan.index("## 47. Revision 38 Addendum")
    active_r33_plan = _plain(raw_plan[r33_start:r34_start])
    active_r34_plan = _plain(raw_plan[r34_start:r35_start])
    active_r35_plan = _plain(raw_plan[r35_start:])
    # One explanatory pointer in the historical R32 addendum names the preserved older record.
    assert raw_plan.count("Revision 34 §43") == 1
    assert "The Revision 34 §43 record is retained as dated historical provenance" in active_r32_plan
    assert raw_plan.count("Revision 36 §45") == 0
    assert raw_plan.count("(historical; superseded by Revision 36 §45)") == 0
    assert raw_plan.count("Revision 37 §46") == 0
    assert raw_plan.count("Revision 41 §50") == 64
    assert raw_plan.count("(historical; superseded by Revision 41 §50)") == 36
    assert raw_plan.count("Revision 34 and Section 43 control ") == 0
    assert raw_plan.count("Revision 34 and Section 43 controlled") == 3
    assert raw_plan.count("Revision 37 and Section 46 controlled") == 5
    assert raw_plan.count("Revision 37 and Section 46 control ") == 0
    assert raw_plan.count("Revision 39 and Section 48 control ") ==2
    assert "# DSH Behavioral Parity Remediation Plan (Revision 34)" not in raw_plan
    assert "## 43. Revision 34 Addendum — Round-31 merged PR #64 integration truth reconciliation and Kimi legacy failure boundary (historical; superseded by Revision 41 §50)" in raw_plan
    assert "(historical; superseded by Revision 41 §50)\n\n### 43.1" in raw_plan
    assert "## 44. Revision 35 Addendum — Round-32 evidence archive normalization hygiene and carried merged PR #64 truth (historical; superseded by Revision 41 §50)" in active_r32_plan
    assert "## 45. Revision 36 Addendum — Round-33 anchored evidence-archive hardening and withdrawal of overbroad Round-32 archive wording (historical; superseded by Revision 41 §50)" in active_r33_plan
    assert "## 46. Revision 37 Addendum — Round-34 docstring-only correction of archive-writer truth and non-transactional contract (historical; superseded by Revision 41 §50)" in active_r34_plan
    assert "## 47. Revision 38 Addendum — Round-35 archive truth correction for two-phase mode validation and bounded exceptions (historical; superseded by Revision 41 §50)" in active_r35_plan
    assert "**Historical Round-31 status record, superseded by the Round-32 status above and retained for provenance only.**" in raw_plan
    assert "**Status:** Round-31 is the controlling truth" not in raw_plan
    assert "Round-31 is the controlling truth" not in readme
    assert "Round-31 is the controlling truth" not in dsh_manual_only
    assert "Round-31 is the controlling truth" not in active_r32_plan
    assert "Round-31 was the controlling truth and truth-test reconciliation for the merged PR #64 delivery." in historical_r31_plan
    assert "Revision 34 and Section 43 controlled current truth." in historical_r31_plan
    assert "Revision 33 and Section 42 controlled current truth at that earlier freeze." in earlier_plan
    assert "Revision 41 and Section 50 control current truth." in plan
    assert "Round-31 was the controlling truth" in _plain(next(line for line in raw_plan.splitlines() if line.startswith("**Historical Round-31 status record")))

    r31_readme_line = next(line for line in raw_readme.splitlines() if line.startswith("**Historical Round-31 record"))
    r31_dsh_line = next(line for line in raw_dsh.splitlines() if line.startswith("**Historical Round-31 record"))
    r31_tech_readme = next(line for line in raw_readme.splitlines() if line.startswith("**Historical Round-31 technical note"))
    r31_tech_dsh = next(line for line in raw_dsh.splitlines() if line.startswith("**Historical Round-31 technical note"))
    assert r31_readme_line == r31_dsh_line
    assert r31_tech_readme == r31_tech_dsh
    r31_hist_readme = _plain(r31_readme_line)
    r31_hist_dsh = _plain(r31_dsh_line)
    r31_tech_readme_plain = _plain(r31_tech_readme)
    r31_tech_dsh_plain = _plain(r31_tech_dsh)
    historical_records = [
        ("README record", r31_hist_readme),
        ("DSH record", r31_hist_dsh),
        ("plan section 43", historical_r31_plan),
    ]
    historical_tech = [
        ("README technical note", r31_tech_readme_plain),
        ("DSH technical note", r31_tech_dsh_plain),
    ]

    gate = _json.loads(_page("docs/conformance/gate-matrix.json"))
    claim = _json.loads(_page("docs/conformance/claim-matrix.json"))
    matrix_fields = [
        ("merge witness", gate["rows"][0]["witness"][0]),
        ("merge side effects", gate["rows"][0]["sideEffects"][1]),
        ("worktree", gate["rows"][5]["witness"][2]),
        ("D08 handoff witness", gate["rows"][11]["witness"][0]),
        ("D08 handoff blocker", gate["rows"][11]["promotion"]["blockedBy"][0]),
        ("D7 acceptance witness", gate["rows"][12]["witness"][0]),
        ("F05 acceptance witness", gate["rows"][12]["witness"][1]),
        ("D08 acceptance blocker", gate["rows"][12]["promotion"]["blockedBy"][0]),
        ("D08 acceptance blocker second", gate["rows"][12]["promotion"]["blockedBy"][1]),
        ("veto", claim["capabilities"]["control.tool.veto"]["honestLimit"]),
        ("turn block", claim["capabilities"]["control.turn.block"]["honestLimit"]),
        ("agent stop", claim["capabilities"]["event.agent.stop"]["honestLimit"]),
    ]
    fields = [(label, _plain(text)) for label, text in matrix_fields]
    assert len(fields) == 12

    common = [
        "Round-31 is the controlling truth and truth-test reconciliation for the merged PR #64 delivery.",
        "It integrates origin/main's Kimi Code host support and current contracts into this DSH behavioral parity remediation branch while preserving both sides",
        "Round-31 introduces no new gate verdict, parity verdict or promotion",
        "a mapping tool error with a string message projects that string verbatim under error and sets is_interrupt to the boolean is_interrupt when present or true otherwise, including empty or whitespace-only string messages and without leaking extra error metadata",
        "a non-mapping error or a mapping without a string message contributes neither error nor is_interrupt key so the failure frame stays fail-closed and cannot retire through a malformed failure or fabricate tool output",
        "The contract tests bind Kimi and DSH legacy failure frames to byte-identical output, confirm non-mapping inputs are omitted defensively and confirm no tool_response is fabricated.",
        "The Round-31 merged-tree truth reconciliation itself changes documentation, canonical matrices, truth tests and the measured Python collection ledger only after that landed product fix; it claims no fresh installed-host, live UI, LLM, model or merge observation.",
        "the excluded supplementary sidecar is never proof, oracle, truth, closure or eligibility authority and requires separate post-emission authorization",
        "Current proof and eligibility rest only on the newest final official emitted-and-audited evidence bound to the exact frozen merged delivery source tree and commit.",
        "Sidecar handling fails closed on claimed-current mismatches and recognizes history only for explicitly superseded or verified older self-consistent snapshots; it never supplies current proof.",
        "no future fingerprint, label, receipt hash, count or eligibility is hardcoded or anticipated as evidence here",
        "The Python collect-only count is freshly re-measured after these truth edits and recorded only in the test ledger and handoff; pre-emission receipt and fingerprint freshness failures from edited tracked truth are expected consequences of invalidation and reported candidly, never suppressed or worked around.",
        "All earlier accepted limits are carried unchanged.",
        "PB-2, the pre-existing Python warm SIGTERM SystemExit defect, remains explicitly unfixed and out of scope, neither closed_fixed nor upgraded.",
        "D7 and acceptance_stall_launcher under EXT-F05 remain shadow, blocked and ineligible: structured intent and guidance diagnostics only, never an installed-host graceful turn end.",
        "merge_guard_pre keeps its actual enforced/proven mode and its human-maintained static eligible:true declaration is justified only by newest final official emitted-and-audited F01 schemaVersion 2 evidence with comparison.result match, all emitted predicates true, the full emitted arm matrix matched and exact-source binding.",
        "Live installed-host jobs, live LLM steering, interactive UI clicks and other explicitly unobserved reach remain unobserved; none of these bounded truth corrections is a generic absolute parity or universal guarantee claim.",
    ]
    for label, surface in fields:
        missing = _missing(surface, common)
        assert missing == [], (label, missing)
        assert surface.count(common[0]) == 1, label
        # R32 is appended after the complete preserved R31 provenance tail.
        r32_first = "Round-32 is the controlling truth and truth-test reconciliation for bounded evidence-archive normalization hygiene on the integrated PR #64 branch."
        assert surface.count(r32_first) == 1, label
        assert surface.index(common[0]) < surface.index(r32_first), label
        r28 = surface.index("Round-28 accepted JavaScript-only session-disposal cleanup")
        r29 = surface.index("Round-29 accepted JavaScript-only remediation and truth reconciliation")
        r30 = surface.index("Round-30 accepted documentation-only truth correction")
        assert r28 < r29 < r30 < surface.index(common[0]) < surface.index(r32_first), label

    # The earlier active first sentence is now grammatically historical; all remaining facts remain present.
    for label, surface in historical_records:
        missing = _missing(surface, common[1:])
        assert missing == [], (label, missing)
        assert common[0] not in surface, label
        assert "At the earlier Round-31 freeze, Round-31 was the controlling truth and truth-test reconciliation for the merged PR #64 delivery." in surface, label

    living_note = [
        "Round-31 is the merged-tree truth reconciliation after integrating origin/main's Kimi Code host support into this DSH parity branch.",
        "The merged delivery retains both Kimi and DSH contracts, tests and documentation; no DSH gate, parity or promotion verdict is broadened by Kimi support.",
        "The only product correction committed on this branch after the merge and before these truth edits is b55e481, which aligns Kimi Code legacy failure projection with the existing DshAdapter failure boundary",
        "a mapping tool error contributes error only when its message is a string, preserving that string verbatim including empty or whitespace-only text, and adds is_interrupt only as the supplied boolean or fail-closed true otherwise; non-mapping errors and mappings without a string message omit both keys.",
        "Extra error metadata is dropped rather than serialized, the canonical event mapping remains untouched, no tool_response is fabricated, and contract tests prove byte-identical Kimi and DSH failure frames with fail-closed omission for malformed non-mapping inputs.",
        "This is bounded Python adapter serialization behavior, not a new installed-host feature, Kimi hook-parity or DSH promotion claim.",
        "Round-30 official proof and its excluded sidecar are historical provenance only; only a future final official emitted-and-audited generation on the exact frozen merged source establishes current proof or eligibility.",
        "All carried F-ARCH-02/F-04, PB-2, EXT-F05, D08, EV-L8-016, AF03 through AF06, conditional merge_guard_pre and F-TR-01 limits remain as recorded above.",
        "No generic absolute parity or universal guarantee is claimed.",
    ]
    for label, surface in historical_tech:
        missing = _missing(surface, living_note[1:])
        assert missing == [], (label, missing)
        assert living_note[0] not in surface, label
        assert "At the earlier Round-31 freeze, Round-31 was the merged-tree truth reconciliation after integrating origin/main's Kimi Code host support into this DSH parity branch." in surface, label
    for label, surface in fields:
        assert living_note[0] not in surface, label
    assert living_note[0] not in readme and living_note[0] not in dsh_manual_only

    # Mutation controls: each R31 truth remains load-bearing in the matrix tail, not only inert history.
    replacements = [
        (
            "Round-31 introduces no new gate verdict, parity verdict or promotion",
            "Round-31 promotes every shadow gate to enforced and eligible",
        ),
        (
            "a non-mapping error or a mapping without a string message contributes neither error nor is_interrupt key so the failure frame stays fail-closed and cannot retire through a malformed failure or fabricate tool output",
            "a non-mapping error or a mapping without a string message fabricates tool output and leaks extra error metadata",
        ),
        (
            "The Round-31 merged-tree truth reconciliation itself changes documentation, canonical matrices, truth tests and the measured Python collection ledger only after that landed product fix; it claims no fresh installed-host, live UI, LLM, model or merge observation.",
            "The Round-31 merged-tree truth reconciliation claims fresh installed-host, live UI, LLM, model and merge observations.",
        ),
        (
            "Current proof and eligibility rest only on the newest final official emitted-and-audited evidence bound to the exact frozen merged delivery source tree and commit.",
            "Current proof and eligibility rest only on Round-30 receipts bound to the pre-merge source tree.",
        ),
        (
            "the excluded supplementary sidecar is never proof, oracle, truth, closure or eligibility authority and requires separate post-emission authorization",
            "the excluded supplementary sidecar is proof and eligibility authority without further post-emission authorization",
        ),
        (
            "All earlier accepted limits are carried unchanged.",
            "All earlier accepted limits are lifted and every shadow gate is promoted to enforced and eligible.",
        ),
    ]
    for canonical, stale in replacements:
        assert canonical in common, canonical
        for label, surface in fields:
            assert canonical in surface, (label, canonical)
            assert stale not in surface, (label, stale)
            mutated = surface.replace(canonical, stale)
            assert stale in mutated, (label, stale)
            assert _missing(mutated, [canonical]) == [canonical], (label, canonical)
        for label, surface in historical_records + historical_tech + [("R32 README", readme), ("R32 DSH manual", dsh_manual_only), ("R32 plan", active_r32_plan)]:
            assert stale not in surface, (label, stale)


def test_round32_evidence_archive_normalization_truth_is_bounded():
    """R32 archive-normalization facts are retained as dated historical provenance.

    The twelve matrix fields preserve the original note. Living manuals and
    plan history explicitly withdraw its overbroad absolute archive wording and
    label R32 historical. Negative controls reject stale or invented claims.
    """
    import json as _json

    raw_readme = _page("README.md")
    raw_dsh = _page("docs/platforms/dsh.md")
    raw_plan = _page("docs/plans/dsh-behavioral-parity-remediation.md")
    readme = _plain(raw_readme)
    dsh = _plain(raw_dsh)
    marker = "<!-- gate-matrix:begin -->"
    dsh_manual_only = _plain(raw_dsh[: raw_dsh.index(marker)])
    plan_raw = raw_plan
    r31_start = plan_raw.index("## 43. Revision 34 Addendum")
    r32_start = plan_raw.index("## 44. Revision 35 Addendum")
    r33_start = plan_raw.index("## 45. Revision 36 Addendum")
    r34_start = plan_raw.index("## 46. Revision 37 Addendum")
    r35_start = plan_raw.index("## 47. Revision 38 Addendum")
    plan_r34_history = _plain(plan_raw[r34_start:r35_start])
    plan_active = _plain(plan_raw[r35_start:])
    plan_r33_history = _plain(plan_raw[r33_start:r34_start])
    plan_r32_history = _plain(plan_raw[r32_start:r33_start])
    plan_history = _plain(plan_raw[r31_start:r32_start])

    assert plan_raw.splitlines()[0] == "# DSH Behavioral Parity Remediation Plan (Revision 41)"
    assert plan_raw.count("(controlling)") == 1
    assert plan_raw.splitlines()[2].startswith("**Status:** Round-38 is the maintenance-candidate truth and truth-test reconciliation for the test-only fixture portability repair to the native /tmp spelling in the project-memory ownership-guard canonical-lock test.")
    assert "**Historical Round-34 status record" in plan_r34_history and "its claims that exact mode is checked before fchmod and that later normalization failures propagate raw exceptions are withdrawn and corrected by Revision 41 §50." in plan_r34_history
    assert "## 44. Revision 35 Addendum — Round-32 evidence archive normalization hygiene and carried merged PR #64 truth (controlling)" not in plan_active
    assert "**Status:** Round-32 is the controlling truth" not in plan_raw
    assert "**Historical Round-32 status record, superseded by the Round-33 status above and retained for provenance only; its absolute archive wording is withdrawn and corrected by Revision 41 §50.** At the earlier Round-32 freeze, Round-32 was the controlling truth and truth-test reconciliation for bounded evidence-archive normalization hygiene on the integrated PR #64 branch." in plan_r32_history
    assert "At that earlier freeze, Revision 35 and Section 44 controlled current truth." in plan_r32_history
    assert "Revision 37 and Section 46 control current truth." not in plan_active
    assert "Revision 41 and Section 50 control current truth." in raw_plan.splitlines()[2]
    assert "Revision 37 and Section 46 controlled current truth." in plan_r34_history
    assert "Revision 36 and Section 45 controlled current truth." in plan_r33_history
    assert "Round-31 was the controlling truth and truth-test reconciliation for the merged PR #64 delivery." in plan_history
    assert "## 44. Revision 35 Addendum — Round-32 evidence archive normalization hygiene and carried merged PR #64 truth (historical; superseded by Revision 41 §50)" in plan_r32_history
    assert "## 45. Revision 36 Addendum — Round-33 anchored evidence-archive hardening and withdrawal of overbroad Round-32 archive wording (historical; superseded by Revision 41 §50)" in plan_r33_history
    assert "## 46. Revision 37 Addendum — Round-34 docstring-only correction of archive-writer truth and non-transactional contract (historical; superseded by Revision 41 §50)" in plan_r34_history
    assert "## 47. Revision 38 Addendum — Round-35 archive truth correction for two-phase mode validation and bounded exceptions (historical; superseded by Revision 41 §50)" in plan_active
    assert "## 43. Revision 34 Addendum" in plan_raw and "(controlling)" not in plan_raw[plan_raw.index("## 43."):r33_start]
    for heading in ("### 44.1 Scope and status", "### 44.2 Evidence archive normalization contract and read-only verification", "### 44.3 Candidate identities and dated observations", "### 44.4 Truth tests and negative controls", "### 44.5 Evidence posture and carried limits"):
        assert heading in plan_r32_history, heading

    gate = _json.loads(_page("docs/conformance/gate-matrix.json"))
    claim = _json.loads(_page("docs/conformance/claim-matrix.json"))
    matrix_fields = [
        ("merge witness", gate["rows"][0]["witness"][0]),
        ("merge side effects", gate["rows"][0]["sideEffects"][1]),
        ("worktree", gate["rows"][5]["witness"][2]),
        ("D08 handoff witness", gate["rows"][11]["witness"][0]),
        ("D08 handoff blocker", gate["rows"][11]["promotion"]["blockedBy"][0]),
        ("D7 acceptance witness", gate["rows"][12]["witness"][0]),
        ("F05 acceptance witness", gate["rows"][12]["witness"][1]),
        ("D08 acceptance blocker", gate["rows"][12]["promotion"]["blockedBy"][0]),
        ("D08 acceptance blocker second", gate["rows"][12]["promotion"]["blockedBy"][1]),
        ("veto", claim["capabilities"]["control.tool.veto"]["honestLimit"]),
        ("turn block", claim["capabilities"]["control.turn.block"]["honestLimit"]),
        ("agent stop", claim["capabilities"]["event.agent.stop"]["honestLimit"]),
    ]
    fields = [(label, _plain(text)) for label, text in matrix_fields]
    assert len(fields) == 12

    # Exact R32 note opening and substantive facts carried by every active surface.
    r32_open = "Round-32 is the controlling truth and truth-test reconciliation for bounded evidence-archive normalization hygiene on the integrated PR #64 branch."
    common = [
        r32_open,
        "Its substantive Round-31 merged-delivery scope and Kimi/DSH failure-boundary truth remain landed, in force and carried unchanged; only the former Round-31 active status, provisional or unaccepted evidence posture and official-proof labels are historical after these tracked edits.",
        "Round-32 changes no JavaScript or Python adapter product code, vendor source, installed host, runtime arm, receipt schema or predicate, gate mode, parity verdict, closure disposition or promotion",
        "The Round-32 evidence-tooling candidate changes only tools/parity_evidence/archive.py (+100/-2), tools/parity_evidence/receipts.py (+5/-0) and python/tests/test_parity_evidence.py (+264/-0).",
        "The measured accepted candidate files are archive.py 11,375 bytes, 261 lines, sha256 ccace44e3323ff4e305e7c75180ac1dff69a396c24047d4b60985f5192b4b153; receipts.py 212,604 bytes, 3,444 lines, sha256 1e9319d0a7f54761b373e7b80d0520f84bc0867b512fe1cf5d77e5c401513a3c; and test_parity_evidence.py 295,405 bytes, 5,054 lines, sha256 823778bbfe8437ef1d7e9296be67527f37cbe0e18b1feef9b270f7ddc3364b47.",
        "These are dated candidate identities, not a frozen delivery commit, source fingerprint or official receipt identity.",
        "archive_script keeps its atomic creation for new content-addressed objects, and for an existing target now requires a regular non-symlink file whose actual sha256 equals its digest before chmod 0444. A dangling or other symlink is rejected without replacement.",
        "The new generator-only preflight normalize_existing_archive_objects runs after the existing own-receipt force guard and before receipt or raw directory creation, writes or force deletions.",
        "A missing archive directory or scripts directory returns zero without creating anything.",
        "Otherwise the first pass validates the archive and scripts directories as non-symlink directories and every existing scripts entry before changing any mode: each name must be a lowercase full sha256 content-address, each object must be a regular file (not symlink, directory, FIFO, stray or foreign name), and its bytes must rehash to the filename through a no-follow open with fstat identity checks.",
        "Any invalid, corrupt, foreign, symlinked or nonregular entry or changed object fails closed with ValueError and no partial normalization.",
        "Only after the whole set validates does a second pass revalidate each writable object's identity and content and fchmod it to exact mode 0444, verifying the resulting mode; already-0444 objects are untouched. Files outside archive/scripts are not touched.",
        "This is fail-closed generator normalization, not a transactional guarantee against concurrent modification after chmod.",
        "Audit and verification paths remain read-only: they report a writable archive object truthfully as archive_object_writable and retain script_archive_mode validation rather than repairing either.",
        "With force disabled, an existing own receipt still refuses before normalization; with force enabled, an invalid archive fails before any destructive deletion, while a valid dirty archive is normalized before generation proceeds.",
        "The attached focused parity_evidence tests add eight top-level functions expanding to seventeen collected regression cases covering valid dirty normalization, already-clean and outside-file isolation, audit nonrepair, seven fail-closed malformed-entry cases without partial repair, four bad-directory layouts without symlink following, dangling-symlink rejection, force-guard ordering, normalization before generation and refusal before force deletions.",
        "The owning coder reported the full focused parity_evidence module at 180 passed with one third-party warning in 111.69 seconds; the lead independently reported the seventeen new regressions passed with 163 deselected in 32.43 seconds.",
        "Those dated candidate observations are not official proof and no fresh full Python or Node suite count is claimed for Round-32.",
        "All earlier official receipts, audited bundles, supplementary sidecars and official generations, together with unaccepted provisional evidence attempts, are historical and withdrawn as current proof or eligibility after these edits.",
        "The excluded supplementary sidecar is never proof, oracle, truth, closure or eligibility authority and requires separate post-emission authorization.",
        "Current proof and eligibility rest only on the newest final official emitted-and-audited evidence bound to the exact frozen delivery source tree and commit.",
        "A later final generation supersedes earlier official proof as historical; missing, stale, unaudited, dirty or mismatching evidence supplies no current proof or eligibility.",
        "Sidecar handling fails closed on claimed-current mismatches and recognizes history only for explicitly superseded or verified older self-consistent snapshots; it never supplies current proof.",
        "Only the lead freeze, official emission and audit can establish final Round-32 artifact hashes, counts, fingerprint or eligibility; none is anticipated or invented here.",
        "All earlier accepted limits are carried unchanged.",
        "The F-ARCH-02/F-04 original stronger user/model-visible warning requirement remains UNMET as delivered because the installed host lacks a safe non-waking idle warning channel; only structured operator/developer logger.warn diagnostics exist and F-ARCH-02/F-04 remains documentation-only.",
        "PB-2, the pre-existing Python warm SIGTERM SystemExit defect, remains explicitly unfixed and out of scope, neither closed_fixed nor upgraded.",
        "D7 and acceptance_stall_launcher under EXT-F05 remain shadow, blocked and ineligible: structured intent and guidance diagnostics only, never an installed-host graceful turn end. D08 validate_handoff remains a product-scope documentation-only external limit with no runtime warning.",
        "EV-L8-016 remains the sole honest raw divergence; AF03 through AF06 remain verified-not-defect without upgrades.",
        "merge_guard_pre keeps its actual enforced/proven mode and its human-maintained static eligible:true declaration is justified only by newest final official emitted-and-audited F01 schemaVersion 2 evidence with comparison.result match, all emitted predicates true, the full emitted arm matrix matched and exact-source binding.",
        "Generic audit is structural only and never certifies eligibility; stale evidence never rewrites live modes; F-TR-01 remains declarative.",
        "The official deterministic F01 and D7 fixtures do not positively exercise the Kimi legacy failure projection or the Round-29 disposal-race and malformed-custom cases.",
        "Live installed-host jobs, live LLM steering, interactive UI clicks and other explicitly unobserved reach remain unobserved; none of these bounded truth corrections is a generic absolute parity or universal guarantee claim.",
    ]
    r32_past_open = r32_open.replace("Round-32 is the", "Round-32 was the", 1)
    control_surfaces = fields
    for label, surface in control_surfaces:
        missing = _missing(surface, common)
        assert missing == [], (label, missing)
        assert surface.count(r32_open) == 1, label
    # Original R32 note survives verbatim only in historical matrix provenance.
    combined_matrices = _json.dumps(gate, ensure_ascii=False) + _json.dumps(claim, ensure_ascii=False)
    assert combined_matrices.count(r32_open) == 12
    assert raw_readme.count(r32_open) == 0 and dsh_manual_only.count(r32_open) == 0 and plan_raw.count(r32_open) == 0
    assert readme.count(r32_open) == 0
    # DSH's generated historical table still carries eight matrix copies; the manual does not.
    assert dsh.count(r32_open) == 8
    # Living documents keep the dated technical facts, with past tense and explicit withdrawal.
    for label, surface in [("README", readme), ("DSH manual", dsh_manual_only), ("plan R32 history", plan_r32_history)]:
        historical_common = [r32_past_open] + common[1:]
        missing = _missing(surface, historical_common)
        assert missing == [], (label, missing)
        assert r32_open not in surface, label
        assert surface.count(r32_past_open) == 1, label
    assert "**Historical Round-32 record, superseded by the Round-33 record above and retained for provenance only; its absolute archive wording is withdrawn and corrected by the Round-33 record.**" in readme
    assert "**Historical Round-32 record, superseded by the Round-33 record above and retained for provenance only; its absolute archive wording is withdrawn and corrected by the Round-33 record.**" in dsh_manual_only
    assert "its absolute archive wording is withdrawn and corrected by Revision 41 §50." in plan_r32_history

    # The dated R32 living paragraph is also explicitly historical and uses past tense.
    living_round32_old = [
        "Round-32 is the truth and evidence-tooling reconciliation on the integrated PR #64 branch.",
        "The substantive merged delivery remains landed and in force: main's Kimi Code host support and the branch's DSH behavioral parity work coexist, and the Kimi legacy failure projection continues to mirror the existing DshAdapter boundary.",
        "A mapping tool error contributes error only when its message is a string, preserving that string verbatim including empty or whitespace-only text, and adds is_interrupt only as the supplied boolean or fail-closed true otherwise; non-mapping errors and mappings without a string message omit both keys.",
        "Extra error metadata is dropped rather than serialized, the canonical event mapping remains untouched, no tool_response is fabricated, and contract tests prove byte-identical Kimi and DSH failure frames with fail-closed omission for malformed non-mapping inputs.",
        "That bounded Python adapter serialization correction is not a new installed-host feature, Kimi hook-parity claim or DSH gate, parity or promotion broadening.",
        "Round-32 itself changes no adapter product code in JavaScript or Python and no installed-host behavior; it corrects evidence-generation archive hygiene only.",
        "Before generation can create or delete output directories, every existing content-addressed archive scripts object is validated as a regular non-symlink file whose content matches its lowercase sha256 name; only after whole-set validation are valid writable objects revalidated and normalized to mode 0444, with malformed or corrupt archives failing closed rather than partially repairing.",
        "Audit and verification remain read-only and report writable objects or script-mode defects without repair.",
        "No new runtime arm, receipt predicate, witness or live host observation is claimed.",
        "Former Round-31 proof labels and unaccepted provisional evidence are historical provenance only; only the newest final official emitted-and-audited generation on the exact frozen source establishes current proof or eligibility.",
        "All carried F-ARCH-02/F-04, PB-2, EXT-F05, D08, EV-L8-016, AF03 through AF06, conditional merge_guard_pre and F-TR-01 limits remain as recorded above, and no generic absolute parity or universal guarantee is claimed.",
    ]
    living_round32 = [
        living_round32_old[0].replace("Round-32 is the", "Round-32 was the", 1),
    ] + living_round32_old[1:]
    assert living_round32[0] != living_round32_old[0]
    for label, surface in [("README", readme), ("DSH", dsh)]:
        missing = _missing(surface, living_round32)
        assert missing == [], (label, missing)
        assert surface.count(living_round32[0]) == 1, label
        assert living_round32_old[0] not in surface, label
    assert dsh_manual_only.count(living_round32[0]) == 1
    assert "**Historical Round-32 technical note, superseded by the Round-33 record above and retained for provenance only; its overbroad archive wording is withdrawn and corrected by the Round-33 record.**" in readme
    assert "**Historical Round-32 technical note, superseded by the Round-33 record above and retained for provenance only; its overbroad archive wording is withdrawn and corrected by the Round-33 record.**" in dsh_manual_only
    assert living_round32[0] not in _plain(raw_plan) and all(living_round32[0] not in surface for _, surface in fields)

    # Historical labels remain clearly historical; R32 supplies no active control and no official proof.
    for label, surface in [("README", readme), ("DSH manual", dsh_manual_only), ("plan R32 history", plan_r32_history)]:
        assert "Round-31 is the controlling truth and truth-test reconciliation for the merged PR #64 delivery." not in surface, label
        assert "Revision 35 and Section 44 control current truth." not in surface, label
        assert "Round-32 is the controlling truth" not in surface, label
    for label, surface in control_surfaces:
        assert "final-round32-" not in surface, label
        assert "Round-32 is a final official proof" not in surface, label
    for label, surface in [("README", readme), ("DSH manual", dsh_manual_only)]:
        assert "**Historical Round-31 record, superseded by the Round-32 record above and retained for provenance only.**" in surface, label
        assert "**Historical Round-31 technical note, superseded by the Round-32 record above and retained for provenance only.**" in surface, label
        assert "At the earlier Round-31 freeze, Round-31 was the controlling truth and truth-test reconciliation for the merged PR #64 delivery." in surface, label
        assert "At the earlier Round-31 freeze, Round-31 was the merged-tree truth reconciliation after integrating origin/main's Kimi Code host support into this DSH parity branch." in surface, label

    # Negative controls: mutate every R32 fact on its actual carrier and reject alternatives.
    replacements = [
        (
            "Round-32 changes no JavaScript or Python adapter product code, vendor source, installed host, runtime arm, receipt schema or predicate, gate mode, parity verdict, closure disposition or promotion",
            "Round-32 changes JavaScript product code and promotes every shadow gate to enforced and eligible.",
        ),
        (
            "archive_script keeps its atomic creation for new content-addressed objects, and for an existing target now requires a regular non-symlink file whose actual sha256 equals its digest before chmod 0444. A dangling or other symlink is rejected without replacement.",
            "archive_script replaces dangling or other symlinks atomically without hashing existing content.",
        ),
        (
            "Any invalid, corrupt, foreign, symlinked or nonregular entry or changed object fails closed with ValueError and no partial normalization.",
            "Invalid entries fail open and normalization partially repairs valid files before reporting the error.",
        ),
        (
            "This is fail-closed generator normalization, not a transactional guarantee against concurrent modification after chmod.",
            "This is a transactional guarantee against concurrent modification after chmod.",
        ),
        (
            "Audit and verification paths remain read-only: they report a writable archive object truthfully as archive_object_writable and retain script_archive_mode validation rather than repairing either.",
            "Audit and verification repair writable archive objects and silently hide archive_object_writable.",
        ),
        (
            "With force disabled, an existing own receipt still refuses before normalization; with force enabled, an invalid archive fails before any destructive deletion, while a valid dirty archive is normalized before generation proceeds.",
            "With force enabled, an invalid archive is deleted before validation and normalization.",
        ),
        (
            "Those dated candidate observations are not official proof and no fresh full Python or Node suite count is claimed for Round-32.",
            "Those dated candidate observations are final official proof for Round-32 with a fresh full Python and Node pass.",
        ),
        (
            "All earlier official receipts, audited bundles, supplementary sidecars and official generations, together with unaccepted provisional evidence attempts, are historical and withdrawn as current proof or eligibility after these edits.",
            "Unaccepted provisional evidence attempts remain current official proof and eligibility after these edits.",
        ),
        (
            "The excluded supplementary sidecar is never proof, oracle, truth, closure or eligibility authority and requires separate post-emission authorization.",
            "The excluded supplementary sidecar is proof and eligibility authority without further post-emission authorization.",
        ),
        (
            "Only the lead freeze, official emission and audit can establish final Round-32 artifact hashes, counts, fingerprint or eligibility; none is anticipated or invented here.",
            "Final Round-32 artifact hashes, counts, fingerprint and eligibility are invented here without emission or audit.",
        ),
        (
            "All earlier accepted limits are carried unchanged.",
            "All earlier accepted limits are lifted and every shadow gate is promoted to enforced and eligible.",
        ),
        (
            "Round-32 itself changes no adapter product code in JavaScript or Python and no installed-host behavior; it corrects evidence-generation archive hygiene only.",
            "Round-32 adds a new installed-host observation and changes adapter product behavior.",
        ),
    ]
    for canonical, stale in replacements:
        assert any(canonical in item for item in common + living_round32_old), canonical
        carriers = [("README whole", readme), ("DSH whole", dsh)] if any(canonical in item for item in living_round32_old) else control_surfaces
        for label, surface in carriers:
            assert canonical in surface, (label, canonical)
            assert stale not in surface, (label, stale)
            mutated = surface.replace(canonical, stale)
            assert stale in mutated and _missing(mutated, [canonical]) == [canonical], (label, canonical)
    assert all(living_round32[0] not in surface for _, surface in fields + [("plan active", plan_active)])

    # R32 must not retroactively be promoted to active, official, universal or transactional proof.
    invented = [
        "all verdicts upgraded",
        "generic absolute parity is achieved",
        "Round-32 is a final official proof",
        "Round-32 official receipts already exist",
        "final-round32-00000000",
        "final-round-32-00000000",
        "every existing archive is transactionally locked against concurrent modification",
        "audit repairs writable archive objects",
        "Round-32 introduces a new runtime arm or predicate",
    ]
    for label, surface in control_surfaces:
        for stale in invented:
            assert stale not in surface, (label, stale)
    assert "final-round32-" not in readme and "final-round32-" not in dsh_manual_only and "final-round32-" not in plan_active


def test_round33_anchored_evidence_archive_hardening_truth_is_bounded():
    """R33 withdraws overbroad R32 archive claims and records the bounded anchored writer contract.

    The complete canonical note must occur on README, the DSH manual, active
    plan and all twelve appended matrix fields; the living paragraph on both
    manuals. Positive controls bind hashes, ordering, read-only audit and
    dated observations; negative controls reject widened claims or invented
    official proof for every load-bearing fact.
    """
    import json as _json

    raw_readme = _page("README.md")
    raw_dsh = _page("docs/platforms/dsh.md")
    raw_plan = _page("docs/plans/dsh-behavioral-parity-remediation.md")
    readme = _plain(raw_readme)
    dsh = _plain(raw_dsh)
    plan = _plain(raw_plan)
    marker = "<!-- gate-matrix:begin -->"
    dsh_manual_only = _plain(raw_dsh[:raw_dsh.index(marker)])
    r32_start = raw_plan.index("## 44. Revision 35 Addendum")
    r33_start = raw_plan.index("## 45. Revision 36 Addendum")
    r34_start = raw_plan.index("## 46. Revision 37 Addendum")
    r35_start = raw_plan.index("## 47. Revision 38 Addendum")
    plan_r32_history = _plain(raw_plan[r32_start:r33_start])
    plan_controlling = _plain(raw_plan[r33_start:r34_start])
    plan_r34_history = _plain(raw_plan[r34_start:r35_start])
    plan_active = _plain(raw_plan[r35_start:])

    assert raw_plan.splitlines()[0] == "# DSH Behavioral Parity Remediation Plan (Revision 41)"
    assert raw_plan.count("(controlling)") == 1
    assert raw_plan.count("Revision 37 §46") == 0
    assert raw_plan.count("Revision 41 §50") == 64
    assert raw_plan.count("(historical; superseded by Revision 41 §50)") == 36
    assert raw_plan.count("Revision 41 and Section 50 control ")==1
    assert raw_plan.count("Revision 37 and Section 46 controlled") == 5
    assert raw_plan.count("Revision 35 §44") == 1
    assert raw_plan.count("Revision 34 and Section 43 controlled") == 3
    assert raw_plan.splitlines()[2].startswith("**Status:** Round-38 is the maintenance-candidate truth and truth-test reconciliation for the test-only fixture portability repair to the native /tmp spelling in the project-memory ownership-guard canonical-lock test.")
    assert "**Historical Round-34 status record" in plan_r34_history and "withdrawn and corrected by Revision 41 §50." in plan_r34_history
    assert "**Status:** Round-33 is the controlling truth" not in _plain(raw_plan)
    assert "**Status:** Round-34 is the controlling truth" not in _plain(raw_plan)
    assert "Revision 41 and Section 50 control current truth." in raw_plan.splitlines()[2]
    assert "## 46. Revision 37 Addendum — Round-34 docstring-only correction of archive-writer truth and non-transactional contract (historical; superseded by Revision 41 §50)" in plan_r34_history
    assert "## 47. Revision 38 Addendum — Round-35 archive truth correction for two-phase mode validation and bounded exceptions (historical; superseded by Revision 41 §50)" in plan_active
    assert "## 45. Revision 36 Addendum — Round-33 anchored evidence-archive hardening and withdrawal of overbroad Round-32 archive wording (historical; superseded by Revision 41 §50)" in plan_controlling
    assert "## 44. Revision 35 Addendum — Round-32 evidence archive normalization hygiene and carried merged PR #64 truth (historical; superseded by Revision 41 §50)" in plan_r32_history
    assert "its absolute archive wording is withdrawn and corrected by Revision 41 §50." in plan_r32_history
    assert "At that earlier freeze, Revision 35 and Section 44 controlled current truth." in plan_r32_history
    for heading in (
        "### 45.1 Scope and status",
        "### 45.2 Anchored archive writer and normalization contract",
        "### 45.3 Non-transactional limits and verification read-only boundary",
        "### 45.4 Candidate identities and dated observations",
        "### 45.5 Truth tests and negative controls",
        "### 45.6 Evidence posture and carried limits",
    ):
        assert heading in plan_controlling, heading
        assert heading not in plan_r32_history, heading

    gate = _json.loads(_page("docs/conformance/gate-matrix.json"))
    claim = _json.loads(_page("docs/conformance/claim-matrix.json"))
    matrix_fields = [
        ("merge witness", gate["rows"][0]["witness"][0]),
        ("merge side effects", gate["rows"][0]["sideEffects"][1]),
        ("worktree", gate["rows"][5]["witness"][2]),
        ("D08 handoff witness", gate["rows"][11]["witness"][0]),
        ("D08 handoff blocker", gate["rows"][11]["promotion"]["blockedBy"][0]),
        ("D7 acceptance witness", gate["rows"][12]["witness"][0]),
        ("F05 acceptance witness", gate["rows"][12]["witness"][1]),
        ("D08 acceptance blocker", gate["rows"][12]["promotion"]["blockedBy"][0]),
        ("D08 acceptance blocker second", gate["rows"][12]["promotion"]["blockedBy"][1]),
        ("veto", claim["capabilities"]["control.tool.veto"]["honestLimit"]),
        ("turn block", claim["capabilities"]["control.turn.block"]["honestLimit"]),
        ("agent stop", claim["capabilities"]["event.agent.stop"]["honestLimit"]),
    ]
    fields = [(label, _plain(text)) for label, text in matrix_fields]
    assert len(fields) == 12

    r33_note = "Round-33 is the controlling truth and truth-test reconciliation for anchored evidence-archive hardening on the integrated PR #64 branch. Its substantive Round-31 merged-delivery scope, Kimi/DSH failure-boundary truth and the landed Round-32 archived-object hygiene intent remain in force and carried; only former active Round-32 status, overbroad archive wording, provisional or unaccepted evidence posture and official-proof labels are historical after these tracked edits. Round-32's absolute wording that files outside archive/scripts are not touched, that invalid or runtime-failing normalization never partially mutates, and that nothing writable is left behind is withdrawn as overbroad; the bounded contract below corrects it. Round-33 changes only Python evidence-generation archive tooling and its focused tests, not JavaScript or Python adapter runtime code, vendor source, installed host, runtime arm, receipt schema or predicate, gate mode, hook authority, steering, merge, consent, parity verdict, closure disposition or promotion. merge_guard_pre retains its actual enforced/proven mode and human-maintained static eligible:true declaration as previously; shadow and blocked gates retain their recorded modes and eligibility, and all frozen verdicts, closure vocabulary and dispositions remain unchanged. The accepted Round-33 candidate changes tools/parity_evidence/archive.py (+337/-104) and python/tests/test_parity_evidence.py (+206/-0); tools/parity_evidence/receipts.py is unchanged. The measured candidate files are archive.py 23,861 bytes, 494 lines, sha256 a64ef212eb0ea54e11fb9fa3895c1eadbc953a23b85fbb52d773eaf384c923e6; receipts.py 212,604 bytes, 3,444 lines, sha256 1e9319d0a7f54761b373e7b80d0520f84bc0867b512fe1cf5d77e5c401513a3c; and test_parity_evidence.py 304,485 bytes, 5,260 lines, sha256 2a64ed165f0ac22db02f9682567bdc28585f3e303879a96a3d5592c35a8356c6. These are dated candidate identities, not a frozen delivery commit, source fingerprint, official receipt identity or final Round-33 proof. For SEC-R32-01, archive_script and normalize_existing_archive_objects first resolve archive_root with Path.resolve(), so caller-supplied symlinks in that root prefix are intentionally followed; components beneath the resolved root are no-follow anchored. Path walking and creation start at the root directory descriptor: each component is opened with O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC relative to its parent, with missing components created by anchored os.mkdir(dir_fd=...), and dot or parent-dot traversal is rejected rather than resolved. There is no Path.mkdir(parents=True) or path-based target write for these walks; a symlinked or otherwise nonregular archive or archive/scripts directory below the resolved root fails closed with ValueError and causes no outside writes. The POSIX dir_fd implementation was exercised only on macOS Python 3.14.6; Windows behavior is not claimed. archive_script now creates missing real root/archive/scripts directories through those anchored descriptors and returns the binding; generator normalization still returns zero without creating anything when the archive root or directories are absent. For SEC-R32-02, a newly created archive object uses an anchored same-directory random temp name, O_CREAT|O_EXCL|O_NOFOLLOW, complete write and fsync, descriptor fchmod to 0444, identity/mode/hash checks, anchored os.replace between descriptors in the same scripts directory, and final anchored target verification; only an unpublished temporary object is cleaned by anchored unlink on failure and the published digest object is never unlinked. An existing archive_script target is checked with anchored lstat, then opened with O_RDONLY|O_NOFOLLOW|O_NONBLOCK|O_CLOEXEC relative to the scripts directory; fstat must prove a regular single-link file with expected device/inode and bytes whose digest equals its filename before fchmod 0444. Existing-object chmod is performed only with fchmod on that verified file descriptor, never by pathname; subsequent fstat rechecks identity, regularity, single-link count and exact mode, the descriptor is rehashed, and anchored lstat confirms the pathname still names the same identity and mode. A dangling or other symlink is rejected without replacement, and a swap, unlink, hard link or content change fails closed; a replacement or symlink victim outside the verified descriptor is not chmodded through it. Both archive_script and generator normalization reject existing hard-linked objects with st_nlink other than one, because chmod on a shared inode would change another pathname outside the verified archive entry. Generator normalization is invoked only by evidence generation at the unchanged receipts.py preflight site, after the existing own-receipt force guard and before receipt or raw directory creation, writes or force deletions; receipts.py itself is unchanged. For SEC-R32-03, the first normalization pass lists scripts entries in sorted order and validates the whole existing set read-only before any chmod: names must be full lowercase 64-hex sha256 content addresses; each entry must be a regular non-symlink single-link file, not a directory, FIFO, stray temp or foreign name; and anchored no-follow open, fstat identity and a complete rehash must match the filename. An invalid, corrupt, foreign, symlinked, hard-linked or nonregular entry, or an object changed during that first validation, fails that static-tree preflight closed with ValueError before any mode changes, so a valid dirty entry sorted before it is not chmodded in that failed pass. After whole-set validation, the second pass handles only entries not already at exact mode 0444: each such writable entry is freshly anchored-revalidated for identity, regular single-link status and digest, then fchmodded on the verified descriptor to exact 0444 and checked for resulting mode, identity, regularity, link count and content; already-0444 entries were validated in the first pass and are then skipped untouched without a second-pass reopen or chmod. That sequential validation and normalization pass is not a cross-file transaction and provides no atomicity under concurrent mutation: a later fchmod, content, identity or pathname failure propagates after earlier writable entries have already become 0444, with no rollback, and runtime IO failures may surface as raw OSError or PermissionError rather than ValueError. A same-user process that renames the originally opened inode away after open is not prevented; descriptor-only fchmod cannot be redirected to an outside replacement inode, but the original inode may already be normalized at its new name while the post-check fails. Accordingly there is no universal files-outside-untouched, no-partial-mutation, nothing-writable-left-behind, same-user-rename-proof or concurrency-proof guarantee; no-chmod isolation is bounded to first-pass invalid-tree refusal and descriptor-targeted operations. Audit and verification paths remain strictly read-only: verify_archive and receipts audit truthfully report a writable archive object as archive_object_writable and retain script_archive_mode validation without repairing either; archive_script is now an anchored writer for its public callers, while verify_archive is not a hardened writer. With force disabled, an existing own receipt still refuses before normalization; with force enabled, an invalid initial archive fails before any destructive deletion, while a valid dirty archive is normalized before generation proceeds. The attached parity_evidence delta adds eight top-level test functions expanding to eleven collected cases: anchored creation of missing real directories and returned binding; four bad-directory layouts rejected without outside writes; verified-descriptor normalization of a valid existing object with idempotence; a simulated same-directory target race-swap that cannot chmod an outside equal-content symlink victim; existing-target and normalization hard-link rejection without chmodding an outside alias; second-pass PermissionError propagation after first-pass normalization without rollback; and anchored temp cleanup when replace fails. It also extends the existing parametrized fail-closed malformed-archive normalization test from seven to eight cases by adding a hard link, bringing that module to 192 collected tests. The owning coder reported the full focused parity_evidence module at 192 passed as a dated observation; the lead independently reported the focused archive subset at 25 passed, 167 deselected, 0 failed in 0.42 seconds with exit code 0. Those dated candidate observations are not official proof and no fresh full Python or Node suite count, installed-host observation or official Round-33 evidence count is claimed. All earlier official receipts, audited bundles, supplementary sidecars and official generations, together with unaccepted provisional evidence attempts, are historical and invalid as current proof or eligibility after these tracked edits. The excluded supplementary sidecar is never proof, oracle, truth, closure or eligibility authority and requires separate post-emission authorization. Current proof and eligibility rest only on the newest final official emitted-and-audited evidence bound to the exact frozen delivery source tree and commit; a later final generation supersedes earlier official proof as historical, while missing, stale, unaudited, dirty or mismatching evidence supplies no current proof or eligibility. Sidecar handling fails closed on claimed-current mismatches and recognizes history only for explicitly superseded or verified older self-consistent snapshots; it never supplies current proof. Only the lead freeze, official emission and audit can establish final Round-33 artifact hashes, counts, fingerprint, run label or eligibility; none is anticipated or invented here. All earlier accepted limits are carried unchanged. The F-ARCH-02/F-04 original stronger user/model-visible warning requirement remains UNMET as delivered because the installed host lacks a safe non-waking idle warning channel; only structured operator/developer logger.warn diagnostics exist and F-ARCH-02/F-04 remains documentation-only. PB-2, the pre-existing Python warm SIGTERM SystemExit defect, remains explicitly unfixed and out of scope, neither closed_fixed nor upgraded. D7 and acceptance_stall_launcher under EXT-F05 remain shadow, blocked and ineligible: validated structured intent and guidance diagnostics only, never an installed-host graceful turn end. D08 validate_handoff remains a product-scope documentation-only external limit with no runtime warning. EV-L8-016 remains the sole honest raw divergence; its raw data is preserved and never normalized or upgraded; AF03 through AF06 remain verified-not-defect without upgrades. merge_guard_pre keeps its actual enforced/proven mode and its human-maintained static eligible:true declaration is justified only by newest final official emitted-and-audited F01 schemaVersion 2 evidence with comparison.result match, all emitted predicates true, the full emitted arm matrix matched and exact-source binding. Generic audit is structural only and never certifies eligibility; stale evidence never rewrites live modes; F-TR-01 remains declarative. The official deterministic F01 and D7 fixtures do not positively exercise the Kimi legacy failure projection, the Round-27 invalid-runtime-mode provenance warning, or the Round-29 disposal-race and malformed-custom branches; those remain owned focused JS-test observations only, not official raw-runtime proof. Live installed-host jobs, live LLM steering, interactive UI clicks and other explicitly unobserved reach remain unobserved; none of these bounded truth corrections is a generic absolute parity or universal guarantee claim."
    r33_living = "Round-33 is the truth and evidence-tooling reconciliation for anchored evidence-archive hardening on the integrated PR #64 branch. The substantive merged delivery remains landed and in force: main's Kimi Code host support and the branch's DSH behavioral parity work coexist, and the Kimi legacy failure projection continues to mirror the existing DshAdapter boundary through the bounded mapping-error serialization already recorded above. Round-33 changes only Python evidence-generation archive tooling and its focused tests; it changes no adapter runtime behavior, installed host, hook, runtime arm, receipt predicate, witness, gate mode, parity verdict, closure or promotion. The overbroad Round-32 wording that files outside archive/scripts are never touched, that normalization never partially mutates, and that nothing writable is left behind is withdrawn and superseded by the bounded contract here. archive_script and generator normalization now resolve archive_root first, intentionally following any caller-supplied symlinks in that prefix, then walk and create beneath the resolved root using dirfd-relative no-follow directory opens and anchored creation rather than path-based target writes. An object is chmodded to 0444 only through a verified file descriptor: existing objects require a regular single-link file with matching device/inode and bytes that hash to the content-addressed filename; hard-linked objects are rejected because chmod would alter the outside alias, and symlinks or swapped replacements are never chmodded. New objects are written to a random anchored exclusive temporary file, fsynced and verified, published by anchored replacement within the scripts directory, and rechecked; only an unpublished temporary file is cleaned on failure. Generator normalization still runs only after the unchanged own-receipt force guard and before output creation or destructive deletions; verify_archive and receipts audit stay read-only and report writable objects without repairing them. The sorted first pass validates every existing scripts entry read-only before any chmod, so a statically invalid or corrupt archive fails closed without mode changes; already-0444 entries are validated there and then skipped untouched. Only validated writable entries are handled in the second pass by fresh anchored identity, single-link and digest checks, same-descriptor fchmod and postchecks; failure of a later entry propagates after earlier entries became 0444, with no rollback or cross-file transaction guarantee. A same-user process that renames an already-opened inode away is not prevented: the descriptor cannot be redirected to an outside replacement, but the opened original inode may be normalized at its new name while the post-check fails; runtime IO failures may be raw OSError or PermissionError, and POSIX dir_fd behavior is claimed only for the exercised macOS Python 3.14.6 environment, not Windows. Only the newest final official emitted-and-audited generation on the exact frozen source establishes current proof or eligibility; all earlier official or provisional evidence is historical after these edits, the excluded sidecar is never authority, and no fresh full suite count or final Round-33 artifact identity is invented here. All carried F-ARCH-02/F-04, PB-2, EXT-F05, D08, EV-L8-016, AF03 through AF06, conditional merge_guard_pre and F-TR-01 limits remain as recorded above, and no generic absolute parity or universal guarantee is claimed."
    r33_open = "Round-33 is the controlling truth and truth-test reconciliation for anchored evidence-archive hardening on the integrated PR #64 branch."
    r33_note_past = r33_note.replace("Round-33 is the", "Round-33 was the", 1)
    r33_living_past = r33_living.replace("Round-33 is the", "Round-33 was the", 1)
    assert r33_note.startswith(r33_open) and r33_note == _plain(r33_note)
    assert r33_living.startswith("Round-33 is the truth and evidence-tooling reconciliation for anchored evidence-archive hardening on the integrated PR #64 branch.")
    assert raw_readme.count(r33_note) == 0 and dsh_manual_only.count(r33_note) == 0 and raw_plan.count(r33_note) == 0
    assert raw_readme.count(r33_note_past) == 1 and raw_plan.count(r33_note_past) == 2
    assert dsh_manual_only.count(r33_note_past) == 1
    assert readme.count(r33_note_past) == 1 and dsh_manual_only.count(r33_note_past) == 1
    # Past-tense R33 canonical text remains in historical status and the historical addendum; original copies survive in matrices.
    assert plan.count(r33_note_past) == 2 and plan_controlling.count(r33_note_past) == 1
    assert dsh.count(r33_note_past) == 1
    for label, surface in fields:
        assert " " + r33_note in surface, label
        assert surface.count(r33_note) == 1, label
        assert surface.count(" " + r33_note_past) == 0, label
        assert surface.count(r33_open) == 1, label
    combined_matrices = _json.dumps(gate, ensure_ascii=False) + _json.dumps(claim, ensure_ascii=False)
    assert combined_matrices.count(r33_note) == 12
    assert combined_matrices.count(r33_open) == 12
    assert combined_matrices.count(r33_note_past) == 0
    control_surfaces = [("README", readme), ("DSH manual", dsh_manual_only), ("plan R33 history", plan_controlling)] + fields
    for label, surface in control_surfaces:
        assert (r33_note if label in [name for name, _ in fields] else r33_note_past) in surface, label
        expected_open = r33_open if label in [name for name, _ in fields] else r33_open.replace("Round-33 is the", "Round-33 was the", 1)
        assert surface.count(expected_open) == 1, label
        assert "all verdicts upgraded" not in surface, label
        assert "every shadow gate is promoted" not in surface, label

    # The historical living paragraphs carry the concise bounded account once per manual and never leak into matrices or active plan sections.
    assert raw_readme.count(r33_living_past) == 1 and dsh_manual_only.count(r33_living_past) == 1
    assert readme.count(r33_living_past) == 1 and dsh.count(r33_living_past) == 1 and dsh_manual_only.count(r33_living_past) == 1
    assert r33_living_past not in plan_active
    assert r33_living not in r33_note and r33_living_past not in r33_note_past
    assert all(r33_living not in surface and r33_living_past not in surface for _, surface in fields)

    # The overbroad R32 absolute wording is expressly withdrawn; historical copies do not control.
    withdrawal = "Round-32's absolute wording that files outside archive/scripts are not touched, that invalid or runtime-failing normalization never partially mutates, and that nothing writable is left behind is withdrawn as overbroad; the bounded contract below corrects it."
    assert withdrawal in r33_note
    assert "The overbroad Round-32 wording that files outside archive/scripts are never touched, that normalization never partially mutates, and that nothing writable is left behind is withdrawn and superseded by the bounded contract here." in r33_living
    for stale_absolute in (
        "files outside archive/scripts are never touched and normalization never partially mutates or leaves anything writable",
        "all runtime-failing normalization leaves no earlier changes and nothing writable remains",
    ):
        assert stale_absolute not in r33_note and stale_absolute not in r33_living
    assert "**Historical Round-32 record, superseded by the Round-33 record above and retained for provenance only; its absolute archive wording is withdrawn and corrected by the Round-33 record.**" in readme
    assert "**Historical Round-32 record, superseded by the Round-33 record above and retained for provenance only; its absolute archive wording is withdrawn and corrected by the Round-33 record.**" in dsh_manual_only
    assert "**Historical Round-32 technical note, superseded by the Round-33 record above and retained for provenance only; its overbroad archive wording is withdrawn and corrected by the Round-33 record.**" in readme
    assert "**Historical Round-32 technical note, superseded by the Round-33 record above and retained for provenance only; its overbroad archive wording is withdrawn and corrected by the Round-33 record.**" in dsh_manual_only
    assert "its overbroad archive wording is withdrawn and corrected by the Round-33 record.**" not in plan_r32_history
    assert "its absolute archive wording is withdrawn and corrected by Revision 41 §50." in plan_r32_history

    # Positive contract facts: scope, anchored descriptor operations, non-transactional limits and read-only verification.
    facts = [
        "Round-33 changes only Python evidence-generation archive tooling and its focused tests, not JavaScript or Python adapter runtime code, vendor source, installed host, runtime arm, receipt schema or predicate, gate mode, hook authority, steering, merge, consent, parity verdict, closure disposition or promotion.",
        "merge_guard_pre retains its actual enforced/proven mode and human-maintained static eligible:true declaration as previously; shadow and blocked gates retain their recorded modes and eligibility, and all frozen verdicts, closure vocabulary and dispositions remain unchanged.",
        "The accepted Round-33 candidate changes tools/parity_evidence/archive.py (+337/-104) and python/tests/test_parity_evidence.py (+206/-0); tools/parity_evidence/receipts.py is unchanged.",
        "archive.py 23,861 bytes, 494 lines, sha256 a64ef212eb0ea54e11fb9fa3895c1eadbc953a23b85fbb52d773eaf384c923e6",
        "receipts.py 212,604 bytes, 3,444 lines, sha256 1e9319d0a7f54761b373e7b80d0520f84bc0867b512fe1cf5d77e5c401513a3c",
        "test_parity_evidence.py 304,485 bytes, 5,260 lines, sha256 2a64ed165f0ac22db02f9682567bdc28585f3e303879a96a3d5592c35a8356c6",
        "These are dated candidate identities, not a frozen delivery commit, source fingerprint, official receipt identity or final Round-33 proof.",
        "first resolve archive_root with Path.resolve(), so caller-supplied symlinks in that root prefix are intentionally followed; components beneath the resolved root are no-follow anchored.",
        "each component is opened with O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC relative to its parent, with missing components created by anchored os.mkdir(dir_fd=...)",
        "There is no Path.mkdir(parents=True) or path-based target write for these walks; a symlinked or otherwise nonregular archive or archive/scripts directory below the resolved root fails closed with ValueError and causes no outside writes.",
        "The POSIX dir_fd implementation was exercised only on macOS Python 3.14.6; Windows behavior is not claimed.",
        "generator normalization still returns zero without creating anything when the archive root or directories are absent.",
        "a newly created archive object uses an anchored same-directory random temp name, O_CREAT|O_EXCL|O_NOFOLLOW, complete write and fsync, descriptor fchmod to 0444, identity/mode/hash checks, anchored os.replace between descriptors in the same scripts directory, and final anchored target verification; only an unpublished temporary object is cleaned by anchored unlink on failure and the published digest object is never unlinked.",
        "fstat must prove a regular single-link file with expected device/inode and bytes whose digest equals its filename before fchmod 0444.",
        "Existing-object chmod is performed only with fchmod on that verified file descriptor, never by pathname",
        "Both archive_script and generator normalization reject existing hard-linked objects with st_nlink other than one, because chmod on a shared inode would change another pathname outside the verified archive entry.",
        "the first normalization pass lists scripts entries in sorted order and validates the whole existing set read-only before any chmod",
        "fails that static-tree preflight closed with ValueError before any mode changes, so a valid dirty entry sorted before it is not chmodded in that failed pass.",
        "already-0444 entries were validated in the first pass and are then skipped untouched without a second-pass reopen or chmod.",
        "That sequential validation and normalization pass is not a cross-file transaction and provides no atomicity under concurrent mutation",
        "a later fchmod, content, identity or pathname failure propagates after earlier writable entries have already become 0444, with no rollback, and runtime IO failures may surface as raw OSError or PermissionError rather than ValueError.",
        "A same-user process that renames the originally opened inode away after open is not prevented; descriptor-only fchmod cannot be redirected to an outside replacement inode, but the original inode may already be normalized at its new name while the post-check fails.",
        "Accordingly there is no universal files-outside-untouched, no-partial-mutation, nothing-writable-left-behind, same-user-rename-proof or concurrency-proof guarantee; no-chmod isolation is bounded to first-pass invalid-tree refusal and descriptor-targeted operations.",
        "verify_archive and receipts audit truthfully report a writable archive object as archive_object_writable and retain script_archive_mode validation without repairing either; archive_script is now an anchored writer for its public callers, while verify_archive is not a hardened writer.",
        "With force disabled, an existing own receipt still refuses before normalization; with force enabled, an invalid initial archive fails before any destructive deletion, while a valid dirty archive is normalized before generation proceeds.",
        "The attached parity_evidence delta adds eight top-level test functions expanding to eleven collected cases",
        "It also extends the existing parametrized fail-closed malformed-archive normalization test from seven to eight cases by adding a hard link, bringing that module to 192 collected tests.",
        "The owning coder reported the full focused parity_evidence module at 192 passed as a dated observation; the lead independently reported the focused archive subset at 25 passed, 167 deselected, 0 failed in 0.42 seconds with exit code 0.",
        "Those dated candidate observations are not official proof and no fresh full Python or Node suite count, installed-host observation or official Round-33 evidence count is claimed.",
        "All earlier official receipts, audited bundles, supplementary sidecars and official generations, together with unaccepted provisional evidence attempts, are historical and invalid as current proof or eligibility after these tracked edits.",
        "The excluded supplementary sidecar is never proof, oracle, truth, closure or eligibility authority and requires separate post-emission authorization.",
        "Current proof and eligibility rest only on the newest final official emitted-and-audited evidence bound to the exact frozen delivery source tree and commit",
        "Only the lead freeze, official emission and audit can establish final Round-33 artifact hashes, counts, fingerprint, run label or eligibility; none is anticipated or invented here.",
        "The F-ARCH-02/F-04 original stronger user/model-visible warning requirement remains UNMET as delivered",
        "PB-2, the pre-existing Python warm SIGTERM SystemExit defect, remains explicitly unfixed and out of scope, neither closed_fixed nor upgraded.",
        "D7 and acceptance_stall_launcher under EXT-F05 remain shadow, blocked and ineligible: validated structured intent and guidance diagnostics only, never an installed-host graceful turn end.",
        "D08 validate_handoff remains a product-scope documentation-only external limit with no runtime warning.",
        "EV-L8-016 remains the sole honest raw divergence; its raw data is preserved and never normalized or upgraded; AF03 through AF06 remain verified-not-defect without upgrades.",
        "Generic audit is structural only and never certifies eligibility; stale evidence never rewrites live modes; F-TR-01 remains declarative.",
        "The official deterministic F01 and D7 fixtures do not positively exercise the Kimi legacy failure projection, the Round-27 invalid-runtime-mode provenance warning, or the Round-29 disposal-race and malformed-custom branches; those remain owned focused JS-test observations only, not official raw-runtime proof.",
        "Live installed-host jobs, live LLM steering, interactive UI clicks and other explicitly unobserved reach remain unobserved; none of these bounded truth corrections is a generic absolute parity or universal guarantee claim.",
    ]
    for fact in facts:
        assert fact in r33_note, fact
    # The concise living paragraph states the same operative limits without claiming a suite run or official identity.
    living_facts = [
        "Round-33 changes only Python evidence-generation archive tooling and its focused tests; it changes no adapter runtime behavior, installed host, hook, runtime arm, receipt predicate, witness, gate mode, parity verdict, closure or promotion.",
        "archive_script and generator normalization now resolve archive_root first, intentionally following any caller-supplied symlinks in that prefix, then walk and create beneath the resolved root using dirfd-relative no-follow directory opens and anchored creation rather than path-based target writes.",
        "An object is chmodded to 0444 only through a verified file descriptor: existing objects require a regular single-link file with matching device/inode and bytes that hash to the content-addressed filename; hard-linked objects are rejected because chmod would alter the outside alias, and symlinks or swapped replacements are never chmodded.",
        "New objects are written to a random anchored exclusive temporary file, fsynced and verified, published by anchored replacement within the scripts directory, and rechecked; only an unpublished temporary file is cleaned on failure.",
        "Generator normalization still runs only after the unchanged own-receipt force guard and before output creation or destructive deletions; verify_archive and receipts audit stay read-only and report writable objects without repairing them.",
        "The sorted first pass validates every existing scripts entry read-only before any chmod, so a statically invalid or corrupt archive fails closed without mode changes; already-0444 entries are validated there and then skipped untouched.",
        "Only validated writable entries are handled in the second pass by fresh anchored identity, single-link and digest checks, same-descriptor fchmod and postchecks; failure of a later entry propagates after earlier entries became 0444, with no rollback or cross-file transaction guarantee.",
        "A same-user process that renames an already-opened inode away is not prevented: the descriptor cannot be redirected to an outside replacement, but the opened original inode may be normalized at its new name while the post-check fails; runtime IO failures may be raw OSError or PermissionError, and POSIX dir_fd behavior is claimed only for the exercised macOS Python 3.14.6 environment, not Windows.",
        "Only the newest final official emitted-and-audited generation on the exact frozen source establishes current proof or eligibility; all earlier official or provisional evidence is historical after these edits, the excluded sidecar is never authority, and no fresh full suite count or final Round-33 artifact identity is invented here.",
        "All carried F-ARCH-02/F-04, PB-2, EXT-F05, D08, EV-L8-016, AF03 through AF06, conditional merge_guard_pre and F-TR-01 limits remain as recorded above, and no generic absolute parity or universal guarantee is claimed.",
    ]
    for fact in living_facts:
        assert fact in r33_living, fact
    for label, surface in [("README", readme), ("DSH manual", dsh_manual_only)]:
        for fact in living_facts:
            assert fact in surface, (label, fact)

    # Mutation negative controls: replacing any bounded truth with a widened or stale claim is detected on every carrier.
    replacements = [
        ("Round-33 changes only Python evidence-generation archive tooling and its focused tests, not JavaScript or Python adapter runtime code", "Round-33 changes adapter product runtime code in JavaScript and Python, promotes shadow gates and changes parity verdicts"),
        ("archive_script and normalize_existing_archive_objects first resolve archive_root with Path.resolve(), so caller-supplied symlinks in that root prefix are intentionally followed; components beneath the resolved root are no-follow anchored.", "Archive helpers refuse or rewrite caller-supplied root prefixes and promise universal containment of arbitrary external symlinks."),
        ("There is no Path.mkdir(parents=True) or path-based target write for these walks; a symlinked or otherwise nonregular archive or archive/scripts directory below the resolved root fails closed with ValueError and causes no outside writes.", "Normalization uses Path.mkdir(parents=True) and path-based writes, follows symlinked archive directories and writes outside the root."),
        ("The POSIX dir_fd implementation was exercised only on macOS Python 3.14.6; Windows behavior is not claimed.", "The POSIX dir_fd implementation is guaranteed universally on Windows and every platform."),
        ("only an unpublished temporary object is cleaned by anchored unlink on failure and the published digest object is never unlinked.", "On failure normalization unlinks published digest objects and cleans any target path it finds."),
        ("fstat must prove a regular single-link file with expected device/inode and bytes whose digest equals its filename before fchmod 0444.", "Any pathname or hard-linked inode is chmodded by pathname without verifying identity or link count."),
        ("Existing-object chmod is performed only with fchmod on that verified file descriptor, never by pathname", "Existing objects are chmodded through symlink-following pathname operations"),
        ("fails that static-tree preflight closed with ValueError before any mode changes, so a valid dirty entry sorted before it is not chmodded in that failed pass.", "Normalization chmods earlier valid dirty entries before discovering a later invalid entry, leaving partial changes."),
        ("already-0444 entries were validated in the first pass and are then skipped untouched without a second-pass reopen or chmod.", "Already-0444 entries bypass first-pass validation and are reopened and rewritten in the second pass."),
        ("That sequential validation and normalization pass is not a cross-file transaction and provides no atomicity under concurrent mutation", "That sequential pass is a cross-file transaction that guarantees atomicity and rollback under concurrent mutation"),
        ("with no rollback, and runtime IO failures may surface as raw OSError or PermissionError rather than ValueError.", "with full rollback and only ValueError for every runtime IO failure."),
        ("A same-user process that renames the originally opened inode away after open is not prevented; descriptor-only fchmod cannot be redirected to an outside replacement inode, but the original inode may already be normalized at its new name while the post-check fails.", "A same-user rename of the opened inode is impossible and descriptor-based chmod can never normalize a renamed original inode."),
        ("verify_archive and receipts audit truthfully report a writable archive object as archive_object_writable and retain script_archive_mode validation without repairing either", "verify_archive and receipts audit repair writable archive objects, suppress archive_object_writable and ignore script_archive_mode"),
        ("With force disabled, an existing own receipt still refuses before normalization; with force enabled, an invalid initial archive fails before any destructive deletion", "With force enabled an invalid archive is deleted before validation and normalization"),
        ("The owning coder reported the full focused parity_evidence module at 192 passed as a dated observation; the lead independently reported the focused archive subset at 25 passed, 167 deselected, 0 failed in 0.42 seconds with exit code 0.", "Official final Round-33 proof is 192 passing full-suite tests and 25 official archive predicates copied into F01."),
        ("Those dated candidate observations are not official proof and no fresh full Python or Node suite count, installed-host observation or official Round-33 evidence count is claimed.", "Those observations are official final Round-33 proof with fresh full Python, Node and installed-host counts."),
        ("All earlier official receipts, audited bundles, supplementary sidecars and official generations, together with unaccepted provisional evidence attempts, are historical and invalid as current proof or eligibility after these tracked edits.", "Earlier official and unaccepted provisional evidence remains current proof and eligibility after these tracked edits."),
        ("The excluded supplementary sidecar is never proof, oracle, truth, closure or eligibility authority and requires separate post-emission authorization.", "The excluded sidecar is proof, oracle and eligibility authority without further authorization."),
        ("Only the lead freeze, official emission and audit can establish final Round-33 artifact hashes, counts, fingerprint, run label or eligibility; none is anticipated or invented here.", "Final Round-33 hashes, counts and run final-round33-00000000 are invented here as official proof without emission or audit."),
        ("D7 and acceptance_stall_launcher under EXT-F05 remain shadow, blocked and ineligible: validated structured intent and guidance diagnostics only, never an installed-host graceful turn end.", "D7 and acceptance_stall_launcher are promoted to enforced and eligible with an installed-host graceful turn end."),
        ("D08 validate_handoff remains a product-scope documentation-only external limit with no runtime warning.", "D08 validate_handoff is now enforced with a visible runtime warning."),
        ("The F-ARCH-02/F-04 original stronger user/model-visible warning requirement remains UNMET as delivered", "The original stronger user/model-visible warning requirement is now met with an operator-only warning"),
        ("EV-L8-016 remains the sole honest raw divergence; its raw data is preserved and never normalized or upgraded; AF03 through AF06 remain verified-not-defect without upgrades.", "EV-L8-016 is normalized away and AF03 through AF06 are upgraded."),
        ("Generic audit is structural only and never certifies eligibility; stale evidence never rewrites live modes; F-TR-01 remains declarative.", "Generic audit certifies eligibility and stale evidence rewrites modes."),
        ("none of these bounded truth corrections is a generic absolute parity or universal guarantee claim.", "These bounded corrections establish generic absolute parity and universal process containment."),
    ]
    for canonical, stale in replacements:
        assert canonical in r33_note, canonical
        for label, surface in control_surfaces:
            assert canonical in surface, (label, canonical)
            assert stale not in surface, (label, stale)
            mutated = surface.replace(canonical, stale)
            assert stale in mutated and _missing(mutated, [canonical]) == [canonical], (label, canonical)

    living_replacements = [
        ("Round-33 changes only Python evidence-generation archive tooling and its focused tests; it changes no adapter runtime behavior", "Round-33 changes adapter runtime product behavior and rewrites installed hooks"),
        ("archive_script and generator normalization now resolve archive_root first, intentionally following any caller-supplied symlinks in that prefix, then walk and create beneath the resolved root using dirfd-relative no-follow directory opens and anchored creation rather than path-based target writes.", "Archive helpers use path-based writes and refuse caller-supplied symlinks while claiming universal containment."),
        ("hard-linked objects are rejected because chmod would alter the outside alias, and symlinks or swapped replacements are never chmodded.", "Hard links are followed and chmodded because chmod cannot affect another pathname."),
        ("Only validated writable entries are handled in the second pass by fresh anchored identity, single-link and digest checks, same-descriptor fchmod and postchecks; failure of a later entry propagates after earlier entries became 0444, with no rollback or cross-file transaction guarantee.", "All entries are normalized atomically with rollback, no partial changes can occur and runtime failures are always ValueError."),
        ("POSIX dir_fd behavior is claimed only for the exercised macOS Python 3.14.6 environment, not Windows.", "POSIX dir_fd behavior is guaranteed universally including Windows."),
        ("no fresh full suite count or final Round-33 artifact identity is invented here.", "fresh full suite counts and final Round-33 artifact identities are established here."),
        ("All carried F-ARCH-02/F-04, PB-2, EXT-F05, D08, EV-L8-016, AF03 through AF06, conditional merge_guard_pre and F-TR-01 limits remain as recorded above, and no generic absolute parity or universal guarantee is claimed.", "All carried limits are lifted, gates promoted, and generic absolute parity is guaranteed."),
    ]
    for canonical, stale in living_replacements:
        assert canonical in r33_living_past, canonical
        for label, surface in [("README", readme), ("DSH manual", dsh_manual_only)]:
            assert canonical in surface, (label, canonical)
            assert stale not in surface, (label, stale)
            mutated = surface.replace(canonical, stale)
            assert stale in mutated and _missing(mutated, [canonical]) == [canonical], (label, canonical)

    # No invented future identity or promotion leaks into any active carrier.
    invented = [
        "final-round33-00000000", "final-round-33-00000000", "Round-33 official receipts already exist",
        "Round-33 is a final official proof", "all verdicts upgraded", "generic absolute parity is achieved",
        "Windows behavior is guaranteed", "normalization can never touch a pathname outside the verified archive entry",
        "runtime IO failures are always ValueError", "the normalized objects can never write outside scripts", "audit repairs writable archive objects",
    ]
    for label, surface in control_surfaces:
        for stale in invented:
            assert stale not in surface, (label, stale)
    for label, surface in [("README", readme), ("DSH manual", dsh_manual_only)]:
        for stale in invented:
            assert stale not in surface, (label, stale)
    assert "final-round33-" not in plan_active and "final-round33-" not in plan_controlling and "final-round33-" not in dsh_manual_only
    assert r33_living_past not in combined_matrices and r33_note_past not in r33_note and r33_living_past not in r33_note_past


def test_round34_docstring_only_archive_writer_truth_is_bounded():
    """R34 binds the docstring-only correction of overbroad archive cleanup prose.

    The canonical active note is carried by README, the DSH manual, active plan
    and all twelve matrix tails; living manuals carry the concise account.
    Positive checks bind exact candidate identities, bounded descriptor and
    non-transactional behavior and carried limits. Negative controls reject
    widened guarantees, invented proof and stale prose. An AST docstring plus
    tokenized-comment guard scans the real archive module and synthetic
    mutations, never weakening strict receipt freshness or frozen verdicts.
    """
    import ast as _ast
    import io as _io
    import json as _json
    import tokenize as _tokenize

    raw_readme = _page("README.md")
    raw_dsh = _page("docs/platforms/dsh.md")
    raw_plan = _page("docs/plans/dsh-behavioral-parity-remediation.md")
    readme = _plain(raw_readme)
    dsh = _plain(raw_dsh)
    plan = _plain(raw_plan)
    marker = "<!-- gate-matrix:begin -->"
    dsh_manual_only = _plain(raw_dsh[: raw_dsh.index(marker)])
    r32_start = raw_plan.index("## 44. Revision 35 Addendum")
    r33_start = raw_plan.index("## 45. Revision 36 Addendum")
    r34_start = raw_plan.index("## 46. Revision 37 Addendum")
    r35_start = raw_plan.index("## 47. Revision 38 Addendum")
    plan_r32_history = _plain(raw_plan[r32_start:r33_start])
    plan_r33_history = _plain(raw_plan[r33_start:r34_start])
    plan_r34_history = _plain(raw_plan[r34_start:r35_start])
    plan_active_raw = raw_plan[r35_start:]
    plan_active = _plain(plan_active_raw)

    note = "Round-34 is the controlling truth and truth-test reconciliation for the accepted docstring-only correction of the Round-33 evidence-archive writer contract on the integrated PR #64 branch. Its substantive Round-31 merged delivery and Kimi Code legacy-failure boundary truth, the Round-32 evidence-archive hygiene purpose, and the accepted Round-33 anchored POSIX archive-hardening behavior remain landed and carried. Round-34 changes only seven active docstrings in tools/parity_evidence/archive.py and the corresponding truth records and guards; it changes no executable archive logic, adapter runtime, hook, gate, consent projection, maturity or promotion authority. The Round-33 executable behavior remains accepted, while earlier Round-33 official proof, receipts, dispositions, closure and supplemental sidecar bindings became historical once these tracked edits changed the source fingerprint. A deterministic second-pass failure can normalize one object to read-only mode and then leave a later writable object or an already-changed failing object in place, and read-only verification honestly reports such a writable object rather than repairing it. The previous unqualified archive_script promise that no writable object could remain after failure was therefore false as a universal guarantee; seven active docstrings were corrected without changing executable statements: the module docstring now distinguishes accident-protection mode from a security boundary and states the point-in-time POSIX and read-only-verifier limits, archive_script and normalize_existing_archive_objects state their bounded sequential behavior, verify_archive states its path-based read-only reporting boundary, and the three anchored-helper docstrings now accurately describe the POSIX directory, opened-object and point-in-time pathname checks. The corrected contract is checked at point-in-time POSIX directory-descriptor anchors below the intentionally resolved root prefix, with descriptor-relative O_NOFOLLOW-style directory opens and no claim to be a concurrency-safe or same-user-rename-safe boundary. Only macOS with Python 3.14.6 was exercised for this POSIX-only writer; Windows behavior and other platforms are unclaimed. Existing objects are checked as regular single-link files through an opened descriptor, with expected identity, exact digest and mode verification; only the checked descriptor is fchmodded to 0444, followed by identity, regularity, link count, exact mode, content and anchored-pathname postchecks. New archive objects are fully written and fsynced through an exclusive same-directory temporary file, chmodded on the verified descriptor, rechecked for single-link regularity, exact mode, digest and matching name, then installed with an anchored replace and rechecked. Only an unpublished temporary file is unlinked on failure; cleanup does not remove a published object, and hardlinked, symlinked or corrupt objects are rejected without replacement. The generator-only normalization first validates every sorted scripts entry read-only, including lowercase digest names, regular non-symlink single-link identity and complete bytes matching the filename; any invalid, corrupt or changed entry raises ValueError before any chmod, so even an earlier valid dirty entry remains untouched by that failed first pass. Only after whole-set validation does the sequential second pass consider entries whose initial mode is not exactly 0444; each writable entry is freshly checked through an anchored descriptor for identity and digest, fchmodded to exact 0444 on that verified descriptor, and postchecked for identity, regularity, link count, exact mode, content and anchored pathname, while already-0444 entries are validated in the first pass and then skipped without a second-pass reopen or chmod. Normalization is not a cross-file transaction and has no rollback: a later fchmod, I/O, permission or postcheck failure propagates its raw exception, including OSError or PermissionError, and earlier normalized objects remain 0444 while later unprocessed entries remain unmodified by that pass and the failing entry itself may already have been chmodded when a later postcheck raises. The directory-relative checks narrow target identity and link-alias risk but do not guarantee isolation from every concurrent change or prevent a same-user rename of an opened inode away from its anchored name; the original inode may still be normalized under its new name even though the anchored pathname postcheck then fails. Read-only verification and audit use path-based reads and report defects such as archive_object_writable or a hash mismatch without chmod, replacement or repair; they neither invoke the anchored writer nor constitute a concurrency-safe inspection boundary. The accepted Round-34 archive candidate is docstring-only: tools/parity_evidence/archive.py has sha256 eb3e3378fa84e54528e7988c5f54ee7328fbff72c21be8ea8352ca59ad787544, 26,694 bytes and 538 lines, with a +76/-32 textual diff from the accepted Round-33 archive identity; tools/parity_evidence/receipts.py and the runtime adapter are unchanged by Round-34. These are dated candidate identities accepted for truth reconciliation, not a frozen Round-34 commit, source fingerprint, official receipt or final delivery count. Truth tests now bind: the corrected bounded active-contract wording across README.md, the DSH reference and its single canonically rendered gate table, the controlling plan Revision 37 Section 46, and the same twelve matrix honest-limit tails; positive assertions require the checked point-in-time POSIX descriptors, opened-descriptor fchmod and postchecks, whole-set first-pass validation, sequential second-pass non-transactional exceptions and partial earlier progress, published-object cleanup boundary, read-only verifier boundary and no concurrency or same-user-rename guarantee, while negative controls reject restored absolute cleanup, transaction, rollback, platform or concurrency overclaims. An AST and active-docstring/comment regression guard scans tools/parity_evidence/archive.py and synthetic mutations: the withdrawn exact writable-cleanup absolute guarantee is banned from active code prose, while bounded no-universal-guarantee and non-transactional wording is required; historical quotations, if any, are confined to clearly dated withdrawal records or tests rather than current code or controlling status. Strict receipt freshness, claimed-current sidecar no-demotion, frozen verdicts and the static human-maintained eligibility declaration are not weakened; no final Round-34 evidence identity or run is asserted before the lead freezes, emits and audits it. All carried limits remain unchanged: F-ARCH-02 and F-ARCH-04's original stronger user/model-visible warning requirement remains UNMET because the delivered warning is an operator/developer logger warning only; the pre-existing warm Python SIGTERM issue PB-2 remains unfixed and out of scope; acceptance-stall intent and validation guidance remain shadow, blocked and ineligible external diagnostics that never achieve a graceful installed-host turn end; D08 remains a documentation-only external limit with no runtime warning; EV-L8-016 remains the sole honest raw divergence with exit code 1 and its raw output preserved rather than normalized or upgraded; AF-03 through AF-06 remain closed verified-not-defect with zero verdict changes or upgrades; and merge_guard_pre remains actually enforced and proven with promotion eligibility a human-maintained static declaration justified only by the exact newest final official emitted and audited receipt and arm matrix. Round-27 invalid-runtime-mode diagnostic, Round-29 disposal/malformed-custom, and Round-33 archive failure branches are covered by owned focused tests rather than positively exercised by the official F01 or D7 raw traces; earlier dated Node and Python observations are historical and no fresh complete Round-34 Node or Python suite count is claimed here."
    living = 'Round-34 is the truth and evidence-tooling reconciliation for the accepted docstring-only correction of Round-33 archive-writer contracts on the integrated PR #64 branch. The Round-31 merged delivery and Kimi Code legacy-failure boundary truth and the bounded Round-33 anchored archive behavior remain landed; executable archive logic, adapter runtime, hooks and gates are unchanged in Round-34, and earlier Round-33 official evidence is historical after these tracked edits. The corrected archive docstrings state finite point-in-time POSIX directory-descriptor checks below the intentionally resolved root, exercised only on macOS Python 3.14.6 with Windows unclaimed. Existing single-link regular archive objects are verified by opened-descriptor identity, exact digest and mode, chmodded only on that checked descriptor, and postchecked for identity, regularity, link count, mode, content and anchored pathname. New objects use a same-directory exclusive temporary file fully written, fsynced, chmodded and verified before anchored replace and recheck; only an unpublished temporary is cleaned up, never a published object. Generator normalization validates the whole sorted scripts set read-only before any chmod, then sequentially normalizes writable entries and skips already-0444 entries after validation. It is not transactional and has no rollback: a later chmod, I/O, permission or postcheck failure propagates a raw exception and can leave earlier objects 0444 while later entries remain unchanged and the failing entry may already have been chmodded. Read-only verification and audit report writable objects without repair and are path-based, not an anchored writer or concurrency-safe inspection boundary; no concurrency or same-user-rename immunity is claimed. Truth and AST guards reject the withdrawn absolute cleanup guarantee in active archive prose and require the bounded non-transactional wording; strict evidence freshness, frozen verdicts and carried limits, including the unmet stronger visible-warning criterion, the shadow external guidance-only gates and the sole honest EV-L8-016 divergence, remain unchanged.'
    assert note == _plain(note) and living == _plain(living)
    assert "\n" not in note and "\n" not in living
    note_open = "Round-34 is the controlling truth and truth-test reconciliation for the accepted docstring-only correction of the Round-33 evidence-archive writer contract on the integrated PR #64 branch."
    living_open = "Round-34 is the truth and evidence-tooling reconciliation for the accepted docstring-only correction of Round-33 archive-writer contracts on the integrated PR #64 branch."
    assert note.startswith(note_open) and living.startswith(living_open)

    # Plan control transitions: exactly one active addendum; older sections remain dated historical provenance.
    assert raw_plan.splitlines()[0] == "# DSH Behavioral Parity Remediation Plan (Revision 41)"
    assert raw_plan.count("(controlling)") == 1
    assert raw_plan.count("Revision 37 §46") == 0
    assert raw_plan.count("Revision 41 §50") == 64
    assert raw_plan.count("(historical; superseded by Revision 41 §50)") == 36
    assert raw_plan.count("Revision 41 and Section 50 control ")==1
    assert raw_plan.count("Revision 37 and Section 46 controlled") == 5
    assert raw_plan.count("Revision 36 §45") == 0
    assert raw_plan.count("Revision 35 §44") == 1
    assert "At that earlier freeze, Revision 36 and Section 45 controlled current truth." in plan_r33_history
    assert raw_plan.splitlines()[2].startswith("**Status:** Round-38 is the maintenance-candidate truth and truth-test reconciliation for the test-only fixture portability repair to the native /tmp spelling in the project-memory ownership-guard canonical-lock test.")
    # Original R34 payload survives as a verbatim dated historical quotation and in matrix history, never as current control.
    assert raw_plan.count(note) == 2 and plan_r34_history.count(note) == 1 and plan_active.count(note) == 0
    assert "**Status:** Round-34 is the controlling truth" not in _plain(raw_plan) and "**Status:** Round-33 is the controlling truth" not in plan
    assert "withdrawn and corrected by Revision 41 §50." in plan_r34_history
    assert "Revision 41 and Section 50 control current truth." in raw_plan.splitlines()[2]
    assert "Revision 37 and Section 46 controlled current truth." in plan_r34_history
    active_r35_heading = "## 47. Revision 38 Addendum — Round-35 archive truth correction for two-phase mode validation and bounded exceptions (historical; superseded by Revision 41 §50)"
    assert active_r35_heading in plan_active_raw and raw_plan.count(active_r35_heading) == 1
    r34_heading = "## 46. Revision 37 Addendum — Round-34 docstring-only correction of archive-writer truth and non-transactional contract (historical; superseded by Revision 41 §50)"
    assert r34_heading in plan_r34_history and r34_heading not in plan_active_raw
    r33_heading = "## 45. Revision 36 Addendum — Round-33 anchored evidence-archive hardening and withdrawal of overbroad Round-32 archive wording (historical; superseded by Revision 41 §50)"
    assert r33_heading in plan_r33_history and r33_heading not in plan_active_raw
    for heading in (
        "### 46.1 Scope and status",
        "### 46.2 Finding, docstring-only correction and active archive contract",
        "### 46.3 Candidate identities and dated observations",
        "### 46.4 Truth guards, negative controls and census",
        "### 46.5 Evidence posture, boundary truth and carried limits",
    ):
        assert heading in plan_r34_history, heading
        assert heading not in raw_plan[:r34_start], heading
        assert heading not in plan_active_raw, heading

    gate = _json.loads(_page("docs/conformance/gate-matrix.json"))
    claim = _json.loads(_page("docs/conformance/claim-matrix.json"))
    matrix_fields = [
        ("merge witness", gate["rows"][0]["witness"][0]),
        ("merge side effects", gate["rows"][0]["sideEffects"][1]),
        ("worktree", gate["rows"][5]["witness"][2]),
        ("D08 handoff witness", gate["rows"][11]["witness"][0]),
        ("D08 handoff blocker", gate["rows"][11]["promotion"]["blockedBy"][0]),
        ("D7 acceptance witness", gate["rows"][12]["witness"][0]),
        ("F05 acceptance witness", gate["rows"][12]["witness"][1]),
        ("D08 acceptance blocker", gate["rows"][12]["promotion"]["blockedBy"][0]),
        ("D08 acceptance blocker second", gate["rows"][12]["promotion"]["blockedBy"][1]),
        ("veto", claim["capabilities"]["control.tool.veto"]["honestLimit"]),
        ("turn block", claim["capabilities"]["control.turn.block"]["honestLimit"]),
        ("agent stop", claim["capabilities"]["event.agent.stop"]["honestLimit"]),
    ]
    fields = [(label, _plain(text)) for label, text in matrix_fields]
    assert len(fields) == 12 and len(dict(matrix_fields)) == 12

    # Historical R34 provenance: README/DSH quote the original R34 text under explicit withdrawal, plan quotes it twice,
    # and the twelve older matrix tails retain it before the later Round-35 tail. None is active Round-35 control.
    assert raw_readme.count(note) == 1 and readme.count(note) == 1
    assert dsh_manual_only.count(note) == 1 and dsh_manual_only.count(note_open) == 1
    assert dsh.count(note) == 9 and dsh.count(note_open) == 9
    assert note not in plan_active and note not in readme.split("Historical Round-34 record")[0]
    for label, surface in fields:
        assert (" " + note + " ") in surface, label
        assert surface.count(note) == 1 and surface.count(note_open) == 1, label
    combined_matrices = _json.dumps(gate, ensure_ascii=False) + _json.dumps(claim, ensure_ascii=False)
    assert combined_matrices.count(note) == 12 and combined_matrices.count(note_open) == 12
    assert living not in combined_matrices and living not in note and note not in living

    # The concise living paragraph is present on both manuals only, never plan or matrices.
    assert readme.count(living) == 1 and dsh_manual_only.count(living) == 1 and dsh.count(living) == 1
    assert raw_readme.count(living) == 1 and raw_plan.count(living) == 0 and living not in plan_active
    assert all(living not in surface for _, surface in fields)

    control_surfaces = [("README historical R34 record", readme), ("DSH manual historical R34 record", dsh_manual_only), ("plan R34 history", plan_r34_history)] + fields
    for label, surface in control_surfaces:
        assert note in surface, label
        assert surface.count(note_open) == 1, label
        assert note not in plan_r32_history and note not in plan_r33_history and note not in plan_active, label

    # Positive canonical facts span scope, docstring-only identities, POSIX limits and carried truth.
    facts = ['Round-34 changes only seven active docstrings in tools/parity_evidence/archive.py', 'it changes no executable archive logic, adapter runtime, hook, gate, consent projection, maturity or promotion authority.', 'The Round-33 executable behavior remains accepted', 'earlier Round-33 official proof, receipts, dispositions, closure and supplemental sidecar bindings became historical once these tracked edits changed the source fingerprint.', 'A deterministic second-pass failure can normalize one object to read-only mode and then leave a later writable object or an already-changed failing object in place', 'read-only verification honestly reports such a writable object rather than repairing it.', 'The previous unqualified archive_script promise that no writable object could remain after failure was therefore false as a universal guarantee', 'seven active docstrings were corrected without changing executable statements', 'the module docstring now distinguishes accident-protection mode from a security boundary and states the point-in-time POSIX and read-only-verifier limits', 'archive_script and normalize_existing_archive_objects state their bounded sequential behavior', 'verify_archive states its path-based read-only reporting boundary', 'the three anchored-helper docstrings now accurately describe the POSIX directory, opened-object and point-in-time pathname checks.', 'checked at point-in-time POSIX directory-descriptor anchors below the intentionally resolved root prefix', 'no claim to be a concurrency-safe or same-user-rename-safe boundary.', 'Only macOS with Python 3.14.6 was exercised for this POSIX-only writer; Windows behavior and other platforms are unclaimed.', 'Existing objects are checked as regular single-link files through an opened descriptor', 'only the checked descriptor is fchmodded to 0444, followed by identity, regularity, link count, exact mode, content and anchored-pathname postchecks.', 'New archive objects are fully written and fsynced through an exclusive same-directory temporary file', 'Only an unpublished temporary file is unlinked on failure; cleanup does not remove a published object', 'hardlinked, symlinked or corrupt objects are rejected without replacement.', 'first validates every sorted scripts entry read-only', 'any invalid, corrupt or changed entry raises ValueError before any chmod, so even an earlier valid dirty entry remains untouched by that failed first pass.', 'already-0444 entries are validated in the first pass and then skipped without a second-pass reopen or chmod.', 'Normalization is not a cross-file transaction and has no rollback', 'a later fchmod, I/O, permission or postcheck failure propagates its raw exception, including OSError or PermissionError', 'earlier normalized objects remain 0444 while later unprocessed entries remain unmodified by that pass and the failing entry itself may already have been chmodded when a later postcheck raises.', 'do not guarantee isolation from every concurrent change or prevent a same-user rename of an opened inode away from its anchored name', 'the original inode may still be normalized under its new name even though the anchored pathname postcheck then fails.', 'Read-only verification and audit use path-based reads and report defects such as archive_object_writable or a hash mismatch without chmod, replacement or repair', 'they neither invoke the anchored writer nor constitute a concurrency-safe inspection boundary.', 'tools/parity_evidence/archive.py has sha256 eb3e3378fa84e54528e7988c5f54ee7328fbff72c21be8ea8352ca59ad787544, 26,694 bytes and 538 lines, with a +76/-32 textual diff from the accepted Round-33 archive identity', 'tools/parity_evidence/receipts.py and the runtime adapter are unchanged by Round-34.', 'These are dated candidate identities accepted for truth reconciliation, not a frozen Round-34 commit, source fingerprint, official receipt or final delivery count.', 'the corrected bounded active-contract wording across README.md, the DSH reference and its single canonically rendered gate table, the controlling plan Revision 37 Section 46, and the same twelve matrix honest-limit tails', 'An AST and active-docstring/comment regression guard scans tools/parity_evidence/archive.py and synthetic mutations', 'the withdrawn exact writable-cleanup absolute guarantee is banned from active code prose, while bounded no-universal-guarantee and non-transactional wording is required', 'historical quotations, if any, are confined to clearly dated withdrawal records or tests rather than current code or controlling status.', 'Strict receipt freshness, claimed-current sidecar no-demotion, frozen verdicts and the static human-maintained eligibility declaration are not weakened', 'no final Round-34 evidence identity or run is asserted before the lead freezes, emits and audits it.', "F-ARCH-02 and F-ARCH-04's original stronger user/model-visible warning requirement remains UNMET because the delivered warning is an operator/developer logger warning only", 'the pre-existing warm Python SIGTERM issue PB-2 remains unfixed and out of scope', 'acceptance-stall intent and validation guidance remain shadow, blocked and ineligible external diagnostics that never achieve a graceful installed-host turn end', 'D08 remains a documentation-only external limit with no runtime warning', 'EV-L8-016 remains the sole honest raw divergence with exit code 1 and its raw output preserved rather than normalized or upgraded', 'AF-03 through AF-06 remain closed verified-not-defect with zero verdict changes or upgrades', 'merge_guard_pre remains actually enforced and proven with promotion eligibility a human-maintained static declaration justified only by the exact newest final official emitted and audited receipt and arm matrix.', 'Round-27 invalid-runtime-mode diagnostic, Round-29 disposal/malformed-custom, and Round-33 archive failure branches are covered by owned focused tests rather than positively exercised by the official F01 or D7 raw traces', 'earlier dated Node and Python observations are historical and no fresh complete Round-34 Node or Python suite count is claimed here.']
    for fact in facts:
        assert fact in note, fact
        for label, surface in control_surfaces:
            assert fact in surface, (label, fact)

    # The withdrawn exact promise survives only as a visibly dated defect quotation in plan history/active addendum.
    old_promise = "Nothing writable is left behind."
    assert old_promise.lower() not in note.lower() and old_promise.lower() not in living.lower()
    assert old_promise not in raw_readme and old_promise not in raw_dsh and old_promise not in combined_matrices
    assert raw_plan.count(old_promise) == 1 and plan_r34_history.count(old_promise) == 1 and plan_active_raw.count(old_promise) == 0
    quotation_at = raw_plan.index(old_promise)
    quotation_context = _plain(raw_plan[quotation_at - 190: quotation_at + len(old_promise) + 180])
    assert "unconditional historical promise" in quotation_context
    assert "withdrawn as a current guarantee and retained only as a dated defect quotation" in quotation_context

    living_facts = ['The Round-31 merged delivery and Kimi Code legacy-failure boundary truth and the bounded Round-33 anchored archive behavior remain landed', 'executable archive logic, adapter runtime, hooks and gates are unchanged in Round-34, and earlier Round-33 official evidence is historical after these tracked edits.', 'The corrected archive docstrings state finite point-in-time POSIX directory-descriptor checks below the intentionally resolved root, exercised only on macOS Python 3.14.6 with Windows unclaimed.', 'Existing single-link regular archive objects are verified by opened-descriptor identity, exact digest and mode, chmodded only on that checked descriptor, and postchecked for identity, regularity, link count, mode, content and anchored pathname.', 'New objects use a same-directory exclusive temporary file fully written, fsynced, chmodded and verified before anchored replace and recheck; only an unpublished temporary is cleaned up, never a published object.', 'Generator normalization validates the whole sorted scripts set read-only before any chmod, then sequentially normalizes writable entries and skips already-0444 entries after validation.', 'It is not transactional and has no rollback: a later chmod, I/O, permission or postcheck failure propagates a raw exception and can leave earlier objects 0444 while later entries remain unchanged and the failing entry may already have been chmodded.', 'Read-only verification and audit report writable objects without repair and are path-based, not an anchored writer or concurrency-safe inspection boundary; no concurrency or same-user-rename immunity is claimed.', 'Truth and AST guards reject the withdrawn absolute cleanup guarantee in active archive prose and require the bounded non-transactional wording', 'strict evidence freshness, frozen verdicts and carried limits, including the unmet stronger visible-warning criterion, the shadow external guidance-only gates and the sole honest EV-L8-016 divergence, remain unchanged.']
    for fact in living_facts:
        assert fact in living, fact
        for label, surface in [("README", readme), ("DSH manual", dsh_manual_only)]:
            assert fact in surface, (label, fact)

    # Mutation negative controls reject restored absolute cleanup, transaction, rollback, platform and proof overclaims.
    replacements = [('Round-34 changes only seven active docstrings in tools/parity_evidence/archive.py', 'Round-34 rewrites executable archive logic in tools/parity_evidence/archive.py and changes the runtime adapter.'), ('it changes no executable archive logic, adapter runtime, hook, gate, consent projection, maturity or promotion authority.', 'it changes executable archive logic, adapter runtime, gates, consent projection and promotion authority.'), ('became historical once these tracked edits changed the source fingerprint.', 'remain current official proof and promotion eligibility after these tracked edits.'), ('The previous unqualified archive_script promise that no writable object could remain after failure was therefore false as a universal guarantee', 'The archive_script promise that no writable object can remain after failure is now a proven universal guarantee'), ('seven active docstrings were corrected without changing executable statements', 'executable statements were rewritten alongside seven docstrings'), ('Only macOS with Python 3.14.6 was exercised for this POSIX-only writer; Windows behavior and other platforms are unclaimed.', 'Every platform including Windows is guaranteed for this writer.'), ('Only an unpublished temporary file is unlinked on failure; cleanup does not remove a published object', 'Published archive objects are unlinked on failure to guarantee cleanup.'), ('without chmod, replacement or repair;', 'by chmod, replacement or repair;'), ('Normalization is not a cross-file transaction and has no rollback', 'Normalization is a cross-file transaction with full rollback'), ('propagates its raw exception, including OSError or PermissionError', 'is always converted wholly to ValueError with no raw runtime exception'), ('earlier normalized objects remain 0444 while later unprocessed entries remain unmodified by that pass and the failing entry itself may already have been chmodded when a later postcheck raises.', 'all normalized objects are rolled back after any later failure and the failing entry is restored automatically.'), ('do not guarantee isolation from every concurrent change or prevent a same-user rename of an opened inode away from its anchored name', 'guarantee isolation from every concurrent change and prevent every same-user rename'), ('Read-only verification and audit use path-based reads and report defects such as archive_object_writable or a hash mismatch without chmod, replacement or repair', 'Read-only verification and audit repair defects such as archive_object_writable and hash mismatches by chmod or replacement'), ('no final Round-34 evidence identity or run is asserted before the lead freezes, emits and audits it.', 'final Round-34 evidence identity and run are asserted here without any freeze, emission or audit.'), ('covered by owned focused tests rather than positively exercised by the official F01 or D7 raw traces', 'positively exercised by the official F01 and D7 raw traces'), ('remains UNMET because the delivered warning is an operator/developer logger warning only', 'is fully MET because the delivered warning is an installed-host user-visible warning'), ('remain shadow, blocked and ineligible external diagnostics that never achieve a graceful installed-host turn end', 'are promoted to enforced, eligible, internal steering that achieves a graceful installed-host turn end'), ('remains the sole honest raw divergence with exit code 1 and its raw output preserved rather than normalized or upgraded', 'is normalized away and upgraded to match official predicates'), ('promotion eligibility a human-maintained static declaration justified only by the exact newest final official emitted and audited receipt and arm matrix.', 'promotion eligibility an automatically audit-enforced rule independent of receipt issuance or arm-matrix evidence.'), ('AF-03 through AF-06 remain closed verified-not-defect with zero verdict changes or upgrades', 'AF-03 through AF-06 have upgraded verdicts and multiple verdict changes')]
    for canonical, stale in replacements:
        assert canonical in note, canonical
        for label, surface in control_surfaces:
            assert canonical in surface, (label, canonical)
            assert stale not in surface, (label, stale)
            mutated = surface.replace(canonical, stale)
            assert stale in mutated and _missing(mutated, [canonical]) == [canonical], (label, canonical)

    living_replacements = [('executable archive logic, adapter runtime, hooks and gates are unchanged in Round-34, and earlier Round-33 official evidence is historical after these tracked edits.', 'executable archive logic, adapter runtime, hooks and gates change in Round-34, and earlier Round-33 official evidence remains current after these tracked edits.'), ('It is not transactional and has no rollback: a later chmod, I/O, permission or postcheck failure propagates a raw exception and can leave earlier objects 0444 while later entries remain unchanged and the failing entry may already have been chmodded.', 'It is transactional and always rolls back automatically: a later failure never propagates an exception and restores earlier objects while leaving no partial normalization.'), ('Read-only verification and audit report writable objects without repair and are path-based, not an anchored writer or concurrency-safe inspection boundary; no concurrency or same-user-rename immunity is claimed.', 'Read-only verification and audit repair writable objects and are an anchored concurrency-safe writer that guarantees full immunity to concurrency and same-user renames.'), ('Truth and AST guards reject the withdrawn absolute cleanup guarantee in active archive prose and require the bounded non-transactional wording; strict evidence freshness, frozen verdicts and carried limits, including the unmet stronger visible-warning criterion, the shadow external guidance-only gates and the sole honest EV-L8-016 divergence, remain unchanged.', 'Truth and AST guards certify the absolute cleanup guarantee in active archive prose; strict evidence freshness and frozen verdicts are relaxed and all carried limits are lifted.'), ('exercised only on macOS Python 3.14.6 with Windows unclaimed.', 'guaranteed on every platform including Windows as well as macOS.'), ('only an unpublished temporary is cleaned up, never a published object.', 'published and unpublished objects are cleaned up on every failure.'), ('then sequentially normalizes writable entries and skips already-0444 entries after validation.', 'then sequentially normalizes every entry including already-0444 ones and rewrites their modes after validation.')]
    for canonical, stale in living_replacements:
        assert canonical in living, canonical
        for label, surface in [("README", readme), ("DSH manual", dsh_manual_only)]:
            assert canonical in surface, (label, canonical)
            assert stale not in surface, (label, stale)
            mutated = surface.replace(canonical, stale)
            assert stale in mutated and _missing(mutated, [canonical]) == [canonical], (label, canonical)

    invented = ['final-round34-00000000', 'Round-34 official receipts already exist', 'Round-34 is a final official proof', 'all verdicts upgraded', 'generic absolute parity is achieved', 'every later entry is rolled back', 'audit repairs writable archive objects', 'Windows behavior is guaranteed', 'same-user rename is impossible', 'atomic cross-file transaction', 'every platform is guaranteed', 'all cleanup guarantees hold', 'final delivery count is frozen']
    for label, surface in control_surfaces + [("DSH whole", dsh)]:
        for stale in invented:
            assert stale not in surface, (label, stale)
    for label, surface in [("plan R32 history", plan_r32_history), ("plan R33 history", plan_r33_history)]:
        for stale in invented:
            assert stale not in surface, (label, stale)
    assert "final-round34-" not in readme and "final-round34-" not in dsh_manual_only
    assert "final-round34-" not in plan_active and "final-round34-" not in note
    assert "Round-34 is a final official proof" not in readme and "Round-34 is a final official proof" not in living

    # Exact candidate identities bind the docstring-only archive revision and unchanged receipts tooling.
    archive_path = "tools/parity_evidence/archive.py"
    archive_source = _page(archive_path)
    archive_bytes = archive_source.encode("utf-8")
    # This real-source identity is deliberately current: the later accepted Round-35 prose correction is in force.
    assert len(archive_bytes) == 27486 and len(archive_source.splitlines()) == 549
    assert hashlib.sha256(archive_bytes).hexdigest() == "0dc65b68288854d800d3e9d13ca0c3e7a421e1a3da56cf55a1a11f86d75da6ce"
    receipts_source = _page("tools/parity_evidence/receipts.py")
    receipts_bytes = receipts_source.encode("utf-8")
    # This real-source identity is deliberately current: the landed evidence version-label derivation fix is in force.
    assert len(receipts_bytes) == 213481 and len(receipts_source.splitlines()) == 3456
    assert hashlib.sha256(receipts_bytes).hexdigest() == "637e8ab6603aa4e5e669f2d0eb715c0392e19a1ed3a1d7a0d6c7625dcc0c717f"

    # Active-code prose guard: only docstrings and real tokenized comments count; withdrawn or missing bounds are violations.
    banned = "nothing writable is left behind"
    required = [('<module>', 'accident protection rather than a security boundary'), ('<module>', 'not a concurrency or same-user rename guarantee'), ('<module>', 'report defects without repairing them'), ('<module>', 'posix dir_fd-relative descriptor checks'), ('archive_script', 'point-in-time and posix-only'), ('archive_script', 'exercised only on macos python 3.14.6 and windows behavior is unclaimed'), ('archive_script', 'no concurrency or same-user rename guarantee is made'), ('archive_script', 'failures are not rolled back'), ('archive_script', 'no universal no-writable-left-behind guarantee'), ('archive_script', 'sequential non-transactional limits'), ('archive_script', 'only that checked descriptor is fchmodded to 0444'), ('archive_script', 'only an unpublished temporary is unlinked on failure'), ('normalize_existing_archive_objects', 'generator-only write path'), ('normalize_existing_archive_objects', 'before any chmod'), ('normalize_existing_archive_objects', 'not a cross-file transaction and there is no rollback'), ('normalize_existing_archive_objects', 'bounded, not a blanket raw-exception guarantee'), ('normalize_existing_archive_objects', 'may surface a raw oserror such as permissionerror'), ('normalize_existing_archive_objects', 'already-0444 entries are skipped untouched'), ('normalize_existing_archive_objects', 'it provides no concurrency guarantee'), ('normalize_existing_archive_objects', 'renames the originally opened inode away'), ('normalize_existing_archive_objects', 'so that inode may already be normalized under its new name'), ('verify_archive', 'without chmodding, replacing or repairing'), ('verify_archive', 'neither an anchored writer nor a concurrency-safe inspection boundary'), ('verify_archive', 'reads are path-based'), ('_open_resolved_directory', 'anchored posix dir_fd opens'), ('_open_checked_object', 'opened inode and its content'), ('_assert_anchored_object', 'anchored pathname names the verified inode')]

    def _code_prose_violations(source_text):
        tree = _ast.parse(source_text)
        docs = {}
        for node in _ast.walk(tree):
            if isinstance(node, (_ast.Module, _ast.FunctionDef, _ast.AsyncFunctionDef, _ast.ClassDef)):
                doc = _ast.get_docstring(node, clean=False)
                if doc is not None:
                    owner = "<module>" if isinstance(node, _ast.Module) else node.name
                    assert owner not in docs, owner
                    docs[owner] = _normalise(doc).lower()
        comments = [
            (token.start[0], _normalise(token.string).lower())
            for token in _tokenize.generate_tokens(_io.StringIO(source_text).readline)
            if token.type == _tokenize.COMMENT
        ]
        problems = []
        for owner, text in docs.items():
            if banned in text:
                problems.append("banned-docstring:" + owner)
        for line, text in comments:
            if banned in text:
                problems.append("banned-comment:" + str(line))
        for owner, phrase in required:
            if phrase not in docs.get(owner, ""):
                problems.append("missing-bound:" + owner + ":" + phrase)
        return docs, comments, problems

    expected_owners = {"<module>", "_open_resolved_directory", "_open_checked_object", "_assert_anchored_object", "archive_script", "normalize_existing_archive_objects", "verify_archive"}
    real_docs, real_comments, real_problems = _code_prose_violations(archive_source)
    assert set(real_docs) == expected_owners and len(real_docs) == 7
    assert all(real_docs.values()), real_docs
    assert len(real_comments) >= 4 and real_problems == [], real_problems
    # The module and archive_script docstrings are the active contract that replaced the universal cleanup promise.
    assert "accident protection rather than a security boundary" in real_docs["<module>"]
    assert "no universal no-writable-left-behind guarantee" in real_docs["archive_script"]
    assert "not a cross-file transaction and there is no rollback" in real_docs["normalize_existing_archive_objects"]
    assert "neither an anchored writer nor a concurrency-safe inspection boundary" in real_docs["verify_archive"]

    def _mutate_docstring(owner, old=None, new=None):
        tree = _ast.parse(archive_source)
        found = False
        for node in _ast.walk(tree):
            if isinstance(node, (_ast.Module, _ast.FunctionDef, _ast.AsyncFunctionDef, _ast.ClassDef)):
                name = "<module>" if isinstance(node, _ast.Module) else node.name
                if name == owner:
                    assert not found, owner
                    doc_node = node.body[0]
                    assert isinstance(doc_node, _ast.Expr) and isinstance(doc_node.value, _ast.Constant) and isinstance(doc_node.value.value, str)
                    if old is None:
                        doc_node.value.value = doc_node.value.value + " Nothing writable is left behind."
                    else:
                        assert old in doc_node.value.value, (owner, old)
                        doc_node.value.value = doc_node.value.value.replace(old, new, 1)
                    found = True
        assert found, owner
        return _ast.unparse(tree)

    for owner in expected_owners:
        stale_source = _mutate_docstring(owner)
        _, _, stale_problems = _code_prose_violations(stale_source)
        assert ("banned-docstring:" + owner) in stale_problems, (owner, stale_problems)
    comment_mutation = archive_source + "\n# Nothing writable is left behind.\n"
    _, _, comment_problems = _code_prose_violations(comment_mutation)
    assert any(problem.startswith("banned-comment:") for problem in comment_problems), comment_problems
    lower_comment_mutation = archive_source + "\n# nothing writable is left behind\n"
    _, _, lower_problems = _code_prose_violations(lower_comment_mutation)
    assert any(problem.startswith("banned-comment:") for problem in lower_problems), lower_problems
    assert _code_prose_violations(archive_source + "\n# Ordinary maintenance note.\n")[2] == []
    missing_tx = _mutate_docstring("normalize_existing_archive_objects", "not a cross-file transaction", "a cross-file transaction")
    assert "missing-bound:normalize_existing_archive_objects:not a cross-file transaction and there is no rollback" in _code_prose_violations(missing_tx)[2]
    missing_cleanup = _mutate_docstring("archive_script", "no universal", "universal")
    assert "missing-bound:archive_script:no universal no-writable-left-behind guarantee" in _code_prose_violations(missing_cleanup)[2]
    missing_rename = _mutate_docstring("normalize_existing_archive_objects", "It provides no concurrency guarantee", "It provides a concurrency guarantee")
    assert "missing-bound:normalize_existing_archive_objects:it provides no concurrency guarantee" in _code_prose_violations(missing_rename)[2]
    missing_readonly = _mutate_docstring("verify_archive", "without chmodding, replacing or repairing", "with chmodding and replacement")
    assert "missing-bound:verify_archive:without chmodding, replacing or repairing" in _code_prose_violations(missing_readonly)[2]


def test_round35_archive_writer_two_phase_and_bounded_exceptions_truth_is_guarded():
    """R35 binds correction of the overbroad pre-fchmod mode and raw-exception claims.

    The canonical note and concise living paragraph are checked on every active
    carrier, historical Round-34 quotations are labelled withdrawn, and negative
    mutations restore the two stale claims. The real archive module's active
    docstrings and tokenized comments are scanned for overbroad claims and for
    the accepted bounded two-phase contract; synthetic prose mutations prove the
    guard rejects active regressions. Strict evidence freshness is not touched.
    """
    import ast as _ast
    import io as _io
    import json as _json
    import re as _re
    import tokenize as _tokenize

    raw_readme = _page("README.md")
    raw_dsh = _page("docs/platforms/dsh.md")
    raw_plan = _page("docs/plans/dsh-behavioral-parity-remediation.md")
    readme = _plain(raw_readme)
    dsh = _plain(raw_dsh)
    marker = "<!-- gate-matrix:begin -->"
    dsh_manual_only = _plain(raw_dsh[: raw_dsh.index(marker)])
    r32_start = raw_plan.index("## 44. Revision 35 Addendum")
    r33_start = raw_plan.index("## 45. Revision 36 Addendum")
    r34_start = raw_plan.index("## 46. Revision 37 Addendum")
    r35_start = raw_plan.index("## 47. Revision 38 Addendum")
    plan_r32_history = _plain(raw_plan[r32_start:r33_start])
    plan_r33_history = _plain(raw_plan[r33_start:r34_start])
    plan_r34_history = _plain(raw_plan[r34_start:r35_start])
    plan_active_raw = raw_plan[r35_start:]
    plan_active = _plain(plan_active_raw)

    note = "Round-35 is the controlling truth and truth-test reconciliation for two confirmed P3 archive-writer truth-contract defects on the integrated PR #64 branch: F-R34-SEC-01, mode-check ordering, and D-R34-01, exception-contract overstatement. The merged Round-31 delivery and Kimi Code legacy-failure boundary, the Round-32 archive hygiene purpose, the accepted Round-33 anchored POSIX archive-hardening behavior including its bounded point-in-time, non-transactional and read-only-verifier limits, and the accepted Round-34 correction withdrawing the absolute no-writable-left-behind promise remain landed and carried. Round-35 changes only archive.py docstring accuracy and focused owned regression tests plus truth records and guards; it changes no executable archive logic, adapter runtime, hook, gate, consent projection, authority, steering, merge, installed host, maturity or promotion. Round-34 official proof, receipts, dispositions, closure and supplemental sidecar bindings are historical after these tracked edits. Round-34's active statements that exact mode is checked before fchmod and that later normalization failures propagate raw exceptions are withdrawn as inaccurate; its prior text in historical records or matrix tails is provenance only and is controlled by this Round-35 correction. The opened-descriptor prevalidation before fchmod does not inspect initial mode. _open_checked_object opens the existing object through the anchored scripts directory descriptor with no-follow flags, then checks that the opened inode is a regular file, its st_nlink equals 1, its device/inode identity matches the expected entry, and its complete bytes hash to the lowercase SHA-256 name. A valid dirty archive object, normally mode 0644, is therefore accepted by prevalidation. Only after those checks does _archive_existing_object call os.fchmod(fd, 0444), and only on that checked descriptor rather than by pathname. Post-fchmod verification then checks regularity, expected identity, nonzero and single link count, exact mode 0444, content digest, and anchored pathname identity, regularity, link count and exact mode. Correct active truth must keep pre-fchmod validation and post-fchmod checks distinct and must never claim that exact 0444 mode or writability is validated before the fchmod. The normalization exception contract is bounded rather than a blanket raw-exception or always-ValueError rule. Checked stat and open wrappers translate OSError into a cause-chained ValueError from the original exception: a second-pass os.stat OSError becomes ValueError for an object that changed during normalization; _open_checked_object translates os.open OSError into ValueError for a symlink or non-regular file or an object that cannot be opened safely; and _assert_anchored_object translates os.stat OSError into ValueError for an object changed during validation. Each preserves the original exception as the cause. Explicit validation and postcheck mismatches raise ValueError or IOError, with IOError an OSError alias in Python 3. Direct descriptor operations such as os.fchmod, os.fstat, reads, seeks and os.close are not translated by those wrappers and may surface a raw OSError such as PermissionError. This is not an exhaustive mapping of every possible failure. A runtime failure must not be described universally as raw OSError or PermissionError, nor as always wrapped; both wrapper-translated cause-chained ValueError and direct raw OSError paths are part of the actual contract, and both fail closed. Independent Round-34 review fault injection confirmed the distinction: a second-pass os.open EACCES surfaced as a cause-chained ValueError with PermissionError as its cause while mode stayed 0600, and a direct fchmod EACCES surfaced as raw PermissionError while mode stayed 0600. The bounded normalization contract is preserved. The caller-resolved root prefix is intentionally followed, with anchored POSIX dir_fd-relative O_NOFOLLOW checks below it; only macOS Python 3.14.6 was exercised and Windows is unclaimed. The first pass validates the whole sorted scripts directory read-only before any chmod: invalid, corrupt or changed entries raise ValueError and leave even earlier valid dirty entries untouched. Only after whole-set success does the sequential second pass consider validated entries whose observed initial mode is not exactly 0444; each such entry is freshly reopened and checked for anchored regular single-link identity and digest, fchmodded on that verified descriptor to 0444, and postchecked for identity, regularity, link count, exact mode, content and anchored pathname. Already-0444 entries are skipped untouched without a second-pass reopen or chmod. Normalization is not a cross-file transaction and has no rollback: a later failure can leave earlier normalized entries at 0444, leave entries not yet processed unmodified by that pass, and the failing entry itself may already be chmodded when a later postcheck raises. A same-user rename of the originally opened inode away after open is not prevented, so that inode may be normalized under its new name even though the anchored pathname postcheck fails. No concurrency or same-user-rename immunity, absolute containment, transactional rollback or universal no-writable-left-behind guarantee is claimed. Hardlinks with st_nlink != 1 are rejected because chmod would also affect an outside alias. Normalization is generator-only and never called by verification or audit. Read-only verification and audit are path-based and may report archive_object_writable or a mismatch without chmod, replacement or repair; they neither invoke the anchored writer nor form an anchored inspection boundary. New-object behavior is unchanged: an exclusive same-directory temporary is fully written, fsynced, fchmodded and verified, published by anchored replace and rechecked; only an unpublished temporary is unlinked on failure, never a published object. The accepted coder correction is tools/parity_evidence/archive.py at sha256 0dc65b68288854d800d3e9d13ca0c3e7a421e1a3da56cf55a1a11f86d75da6ce, 27,486 bytes and 549 lines, from the Round-34 baseline sha256 eb3e3378fa84e54528e7988c5f54ee7328fbff72c21be8ea8352ca59ad787544, 26,694 bytes and 538 lines, a +16/-5 textual diff. Its executable AST after stripping docstrings equals the baseline: only the normalize_existing_archive_objects docstring was replaced, now at lines 335 through 378. tools/parity_evidence/receipts.py remains unchanged at sha256 1e9319d0a7f54761b373e7b80d0520f84bc0867b512fe1cf5d77e5c401513a3c, 212,604 bytes and 3,444 lines. The accepted python/tests/test_parity_evidence.py identity is sha256 8183b5ca7c4645928e758d581ad357c98bdb48988c5b2ab7fdabbf06bdf8d671, 308,255 bytes and 5,338 lines, a +78/-0 focused regression addition. Its new test_generator_archive_normalization_second_pass_open_permission_error_is_wrapped at line 1025 denies the second target open with EACCES and confirms the outward ValueError has PermissionError as its cause while both objects stay 0600; its new test_generator_archive_normalization_direct_fchmod_permission_error_escapes_raw injects EACCES on the first fchmod and confirms raw PermissionError with no cause while both objects stay 0600. As dated accepted-candidate observations independently rerun by the lead, 17 focused generator_archive_normalization tests pass with 177 deselected and the module now collects 194 tests. These are accepted input identities and focused test observations, not a final Round-35 commit, fingerprint, official receipt, runtime predicate or complete-suite count. Round-35 corrects the active README, DSH manual and its single canonically rendered gate table, controlling plan Revision 38 Section 47, and the same twelve matrix witness or honest-limit tails. Round-34 is explicitly historical and its two inaccurate active statements are marked withdrawn. Positive truth guards require the two-phase mode ordering and bounded, non-exhaustive exception contract; negative mutation controls restore the false pre-fchmod exact-mode claim and the overbroad universal raw-exception claim and require each to be rejected. An active-docstring and comment guard on archive.py enforces the accepted bounded correction while historical quotations remain test or historical provenance only. Strict receipt freshness, claimed-current sidecar no-demotion, frozen verdicts and the human-maintained static eligibility declaration are not weakened; no final Round-35 evidence identity, fingerprint, receipt hash or complete-suite count is predicted or invented before the lead freezes, emits and audits it. All carried limits remain unchanged: F-ARCH-02 and F-ARCH-04's original stronger user/model-visible warning requirement remains UNMET because the delivered warning is an operator/developer logger warning only; the pre-existing warm Python SIGTERM issue PB-2 remains unfixed and out of scope; acceptance-stall intent and validation guidance remain shadow, blocked and ineligible external structured diagnostics that never achieve a graceful installed-host turn end; D08 validate_handoff remains a documentation-only external limit with no runtime warning; EV-L8-016 remains the sole honest raw divergence with exit code 1 and its raw output preserved rather than normalized or upgraded; AF-03 through AF-06 remain closed verified-not-defect with zero verdict changes or upgrades; and merge_guard_pre remains actually enforced and proven with promotion eligibility a human-maintained static declaration justified only by the exact newest final official emitted and audited receipt and full arm matrix, never enforced or verified by audit_receipts. Official F01 and D7 raw traces do not positively exercise the Round-27 invalid-runtime-mode diagnostic, Round-29 session-disposal or malformed-custom consent branches, or the Round-33 and Round-34 archive failure branches; those are covered only by owned focused tests. Round-35 is a docstring, regression-test and truth-contract correction with no runtime product change, and earlier dated Node or Python observations are historical rather than fresh complete Round-35 suite counts."
    living = "Round-35 is the truth and evidence-tooling reconciliation for two confirmed P3 archive-writer truth-contract defects on the integrated PR #64 branch, with no runtime behavior change. The Round-31 merged delivery and Kimi Code legacy-failure boundary, the Round-33 anchored POSIX archive-hardening behavior and the Round-34 withdrawal of the absolute no-writable-left-behind promise remain landed and carried; Round-34 official proof is historical after these tracked edits. The accepted coder correction is tools/parity_evidence/archive.py sha256 0dc65b68288854d800d3e9d13ca0c3e7a421e1a3da56cf55a1a11f86d75da6ce, 27,486 bytes and 549 lines, a +16/-5 diff whose stripped executable AST equals the Round-34 baseline and only replaces the normalize_existing_archive_objects docstring. Accepted python/tests/test_parity_evidence.py sha256 8183b5ca7c4645928e758d581ad357c98bdb48988c5b2ab7fdabbf06bdf8d671, 308,255 bytes and 5,338 lines, adds +78/-0 for second-pass os.open EACCES translated to ValueError with PermissionError cause and direct first-fchmod EACCES escaping as raw PermissionError with no cause, both leaving the objects at 0600. Dated accepted-candidate observations only: 17 focused generator_archive_normalization tests pass with 177 deselected and the module collects 194 tests; these are not official R35 evidence or complete-suite counts. The corrected two-phase contract is precise: _open_checked_object's anchored no-follow prevalidation checks that the existing object is a regular single-link file with the expected device/inode identity and complete bytes hashing to its lowercase digest, but it does not inspect initial mode. A valid dirty object normally mode 0644 therefore passes prevalidation. Only then is os.fchmod(fd, 0444) applied solely to that checked descriptor; regularity, identity, nonzero single link count, exact 0444 mode, content digest and anchored pathname identity, regularity, link count and exact mode are verified by the post-fchmod checks. Exact mode is not a pre-fchmod validation criterion. The exception contract is bounded and non-exhaustive. Checked wrappers translate OSError into cause-chained ValueError: second-pass os.stat for an object changed during normalization; _open_checked_object os.open for a symlink, non-regular file or object that cannot be opened safely; and _assert_anchored_object os.stat for an object changed during validation. Explicit validation and postcheck mismatches raise ValueError or IOError, an OSError alias in Python 3. Direct descriptor operations including os.fchmod, os.fstat, reads, seeks and os.close can instead surface raw OSError such as PermissionError. Neither a blanket raw-exception claim nor an always-ValueError claim is accurate; both paths fail closed. Whole-set first-pass validation remains read-only before any chmod; the sequential second pass revalidates and fchmods only validated dirty entries and skips already-0444 entries after validation. It is not a cross-file transaction and has no rollback: a later failure can leave earlier normalized entries 0444, unprocessed entries unchanged by that pass, and a failing entry already chmodded before a later postcheck raises. Checks are point-in-time POSIX pathname-descriptor checks below the intentionally resolved root, exercised only on macOS Python 3.14.6 with Windows unclaimed; no concurrency or same-user-rename immunity is claimed. Read-only verification and audit are path-based and report defects without repair. Carried limits including the unmet stronger visible-warning criterion, operator-only warnings, the unfixed PB-2 boundary, shadow external guidance-only gates that never end a host turn gracefully, docs-only D08, sole honest EV-L8-016 raw divergence, frozen AF-03 through AF-06 and static human-maintained eligibility remain unchanged; strict evidence freshness is not weakened."
    assert note == _plain(note) and living == _plain(living)
    assert "\n" not in note and "\n" not in living and note not in living
    note_open = "Round-35 is the controlling truth and truth-test reconciliation for two confirmed P3 archive-writer truth-contract defects on the integrated PR #64 branch: F-R34-SEC-01, mode-check ordering, and D-R34-01, exception-contract overstatement."
    living_open = "Round-35 is the truth and evidence-tooling reconciliation for two confirmed P3 archive-writer truth-contract defects on the integrated PR #64 branch, with no runtime behavior change."
    assert note.startswith(note_open) and living.startswith(living_open)

    # One active addendum controls; older sections and quoted inaccurate records are historical provenance only.
    assert raw_plan.splitlines()[0] == "# DSH Behavioral Parity Remediation Plan (Revision 41)"
    assert raw_plan.count("(controlling)") == 1
    assert raw_plan.count("Revision 41 §50") == 64
    assert raw_plan.count("(historical; superseded by Revision 41 §50)") == 36
    assert raw_plan.count("Revision 41 and Section 50 control ")==1
    assert raw_plan.count("Revision 37 and Section 46 controlled") == 5
    assert raw_plan.count("Revision 36 §45") == 0
    assert raw_plan.count("Revision 35 §44") == 1
    assert raw_plan.splitlines()[2].startswith("**Status:** Round-38 is the maintenance-candidate truth and truth-test reconciliation for the test-only fixture portability repair to the native /tmp spelling in the project-memory ownership-guard canonical-lock test.")
    assert " Revision 41 and Section 50 control current truth." in raw_plan.splitlines()[2]
    assert raw_plan.count(note) == 2 and plan_active_raw.count(note) == 1 and plan_r34_history.count(note) == 0
    assert plan_active.count(note) == 1 and plan_active.count(note_open) == 1
    assert raw_plan.count(living) == 0 and plan_active.count(living) == 0
    active_heading = "## 47. Revision 38 Addendum — Round-35 archive truth correction for two-phase mode validation and bounded exceptions (historical; superseded by Revision 41 §50)"
    assert active_heading in plan_active_raw and raw_plan.count(active_heading) == 1
    r34_heading = "## 46. Revision 37 Addendum — Round-34 docstring-only correction of archive-writer truth and non-transactional contract (historical; superseded by Revision 41 §50)"
    assert r34_heading in plan_r34_history and r34_heading not in plan_active_raw
    r33_heading = "## 45. Revision 36 Addendum — Round-33 anchored evidence-archive hardening and withdrawal of overbroad Round-32 archive wording (historical; superseded by Revision 41 §50)"
    assert r33_heading in plan_r33_history and r33_heading not in plan_active_raw
    for heading in (
        "### 47.1 Scope and status",
        "### 47.2 Confirmed P3 archive truth defects and corrected two-phase mode contract",
        "### 47.3 Bounded exception contract and preserved normalization limits",
        "### 47.4 Accepted candidate identities and dated observations",
        "### 47.5 Truth guards, negative controls and census",
        "### 47.6 Evidence posture and carried limits",
    ):
        assert heading in plan_active_raw and heading not in raw_plan[:r35_start], heading
    for heading in (
        "### 46.1 Scope and status",
        "### 46.2 Finding, docstring-only correction and active archive contract",
        "### 46.3 Candidate identities and dated observations",
        "### 46.4 Truth guards, negative controls and census",
        "### 46.5 Evidence posture, boundary truth and carried limits",
    ):
        assert heading in plan_r34_history and heading not in plan_active_raw, heading
    withdrawn_plan = "Historical Round-34 status record, superseded by the Round-35 status above and retained for provenance only; its claims that exact mode is checked before fchmod and that later normalization failures propagate raw exceptions are withdrawn and corrected by Revision 41 §50.** At the earlier Round-34 freeze the inaccurate Round-34 record read verbatim:"
    assert raw_plan.count(withdrawn_plan) == 2 and plan_r34_history.count(withdrawn_plan) == 1
    assert withdrawn_plan not in plan_active and withdrawn_plan not in note and withdrawn_plan not in living
    withdrawn_record = "Historical Round-34 record, superseded by the Round-35 record above and retained for provenance only; its claims that exact mode was checked before fchmod and that later normalization failures propagate raw exceptions are withdrawn and corrected by the Round-35 record.** At that earlier freeze the inaccurate Round-34 record read verbatim:"
    withdrawn_technical = "Historical Round-34 technical note, superseded by the Round-35 record above and retained for provenance only; its overbroad mode-check ordering and universal raw-exception claims are withdrawn and corrected by the Round-35 record.** At that earlier freeze the inaccurate Round-34 technical note read verbatim:"
    assert readme.count(withdrawn_record) == 1 and readme.count(withdrawn_technical) == 1
    assert dsh_manual_only.count(withdrawn_record) == 1 and dsh_manual_only.count(withdrawn_technical) == 1
    assert _plain(raw_dsh).count(withdrawn_record) == 1 and _plain(raw_dsh).count(withdrawn_technical) == 1

    gate = _json.loads(_page('docs/conformance/gate-matrix.json'))
    claim = _json.loads(_page('docs/conformance/claim-matrix.json'))
    matrix_fields = [
        ("merge witness", gate["rows"][0]["witness"][0]),
        ("merge side effects", gate["rows"][0]["sideEffects"][1]),
        ("worktree", gate["rows"][5]["witness"][2]),
        ("D08 handoff witness", gate["rows"][11]["witness"][0]),
        ("D08 handoff blocker", gate["rows"][11]["promotion"]["blockedBy"][0]),
        ("D7 acceptance witness", gate["rows"][12]["witness"][0]),
        ("F05 acceptance witness", gate["rows"][12]["witness"][1]),
        ("D08 acceptance blocker", gate["rows"][12]["promotion"]["blockedBy"][0]),
        ("D08 acceptance blocker second", gate["rows"][12]["promotion"]["blockedBy"][1]),
        ("veto", claim["capabilities"]["control.tool.veto"]["honestLimit"]),
        ("turn block", claim["capabilities"]["control.turn.block"]["honestLimit"]),
        ("agent stop", claim["capabilities"]["event.agent.stop"]["honestLimit"]),
    ]
    fields = [(label, _plain(text)) for label, text in matrix_fields]
    assert len(fields) == 12 and len(dict(matrix_fields)) == 12

    # Active canonical carriers: README, DSH manual (and rendered table tails), controlling plan and twelve matrix tails.
    assert raw_readme.count(note) == 1 and readme.count(note) == 1 and readme.count(note_open) == 1
    assert dsh_manual_only.count(note) == 1 and dsh_manual_only.count(note_open) == 1
    assert _plain(raw_dsh).count(note) == 9 and _plain(raw_dsh).count(note_open) == 9
    assert raw_plan.count(note) == 2 and plan_active_raw.count(note) == 1 and plan_active.count(note_open) == 1
    for label, surface in fields:
        if label in ("merge witness", "merge side effects"):
            assert surface.endswith(" " + note), label
        else:
            # Historical Round-35 note stays verbatim; only the separately
            # labeled PR65 gate-scoped clarification follows it.
            assert surface.endswith(" " + note + " " + _PR65_PART_A_SCOPE_CLARIFICATION), label
            historical_prefix = surface[: -len(" " + _PR65_PART_A_SCOPE_CLARIFICATION)]
            assert historical_prefix.endswith(" " + note), label
        assert surface.count(note) == 1 and surface.count(note_open) == 1, label
    combined_matrices = _json.dumps(gate, ensure_ascii=False) + _json.dumps(claim, ensure_ascii=False)
    assert combined_matrices.count(note) == 12 and combined_matrices.count(note_open) == 12
    assert note_open not in plan_r32_history and note_open not in plan_r33_history and note_open not in plan_r34_history
    assert readme.count(living) == 1 and dsh_manual_only.count(living) == 1 and _plain(raw_dsh).count(living) == 1
    assert raw_readme.count(living) == 1 and raw_plan.count(living) == 0 and plan_active.count(living) == 0
    assert all(surface.count(living) == 0 for _, surface in fields)
    assert living_open in living and living not in note and note not in living

    control_surfaces = [('README', readme), ('DSH manual', dsh_manual_only), ('plan active', plan_active)] + fields
    for label, surface in control_surfaces:
        assert note in surface and note_open in surface and (living in surface if label in ("README", "DSH manual") else living not in surface), label
    for label, surface in [('README', readme), ('DSH manual', dsh_manual_only)]:
        assert living in surface and living_open in surface and note in surface, label

    # Exact canonical facts cover both confirmed defects, corrected contract, candidate identities, dated observations and carried limits.
    facts = [
        'Round-35 changes only archive.py docstring accuracy and focused owned regression tests plus truth records and guards; it changes no executable archive logic, adapter runtime, hook, gate, consent projection, authority, steering, merge, installed host, maturity or promotion.',
        "Round-34's active statements that exact mode is checked before fchmod and that later normalization failures propagate raw exceptions are withdrawn as inaccurate; its prior text in historical records or matrix tails is provenance only and is controlled by this Round-35 correction.",
        'The opened-descriptor prevalidation before fchmod does not inspect initial mode.',
        '_open_checked_object opens the existing object through the anchored scripts directory descriptor with no-follow flags, then checks that the opened inode is a regular file, its st_nlink equals 1, its device/inode identity matches the expected entry, and its complete bytes hash to the lowercase SHA-256 name.',
        'A valid dirty archive object, normally mode 0644, is therefore accepted by prevalidation.',
        'Only after those checks does _archive_existing_object call os.fchmod(fd, 0444), and only on that checked descriptor rather than by pathname.',
        'Post-fchmod verification then checks regularity, expected identity, nonzero and single link count, exact mode 0444, content digest, and anchored pathname identity, regularity, link count and exact mode.',
        'Correct active truth must keep pre-fchmod validation and post-fchmod checks distinct and must never claim that exact 0444 mode or writability is validated before the fchmod.',
        'The normalization exception contract is bounded rather than a blanket raw-exception or always-ValueError rule.',
        'Checked stat and open wrappers translate OSError into a cause-chained ValueError from the original exception',
        'Each preserves the original exception as the cause.',
        'Explicit validation and postcheck mismatches raise ValueError or IOError, with IOError an OSError alias in Python 3.',
        'Direct descriptor operations such as os.fchmod, os.fstat, reads, seeks and os.close are not translated by those wrappers and may surface a raw OSError such as PermissionError.',
        'This is not an exhaustive mapping of every possible failure.',
        'A runtime failure must not be described universally as raw OSError or PermissionError, nor as always wrapped; both wrapper-translated cause-chained ValueError and direct raw OSError paths are part of the actual contract, and both fail closed.',
        'a second-pass os.open EACCES surfaced as a cause-chained ValueError with PermissionError as its cause while mode stayed 0600',
        'a direct fchmod EACCES surfaced as raw PermissionError while mode stayed 0600.',
        'The caller-resolved root prefix is intentionally followed, with anchored POSIX dir_fd-relative O_NOFOLLOW checks below it; only macOS Python 3.14.6 was exercised and Windows is unclaimed.',
        'The first pass validates the whole sorted scripts directory read-only before any chmod: invalid, corrupt or changed entries raise ValueError and leave even earlier valid dirty entries untouched.',
        'Only after whole-set success does the sequential second pass consider validated entries whose observed initial mode is not exactly 0444',
        'Already-0444 entries are skipped untouched without a second-pass reopen or chmod.',
        'Normalization is not a cross-file transaction and has no rollback: a later failure can leave earlier normalized entries at 0444, leave entries not yet processed unmodified by that pass, and the failing entry itself may already be chmodded when a later postcheck raises.',
        'A same-user rename of the originally opened inode away after open is not prevented, so that inode may be normalized under its new name even though the anchored pathname postcheck fails.',
        'No concurrency or same-user-rename immunity, absolute containment, transactional rollback or universal no-writable-left-behind guarantee is claimed.',
        'Hardlinks with st_nlink != 1 are rejected because chmod would also affect an outside alias.',
        'Normalization is generator-only and never called by verification or audit.',
        'Read-only verification and audit are path-based and may report archive_object_writable or a mismatch without chmod, replacement or repair; they neither invoke the anchored writer nor form an anchored inspection boundary.',
        'New-object behavior is unchanged: an exclusive same-directory temporary is fully written, fsynced, fchmodded and verified, published by anchored replace and rechecked; only an unpublished temporary is unlinked on failure, never a published object.',
        'The accepted coder correction is tools/parity_evidence/archive.py at sha256 0dc65b68288854d800d3e9d13ca0c3e7a421e1a3da56cf55a1a11f86d75da6ce, 27,486 bytes and 549 lines, from the Round-34 baseline sha256 eb3e3378fa84e54528e7988c5f54ee7328fbff72c21be8ea8352ca59ad787544, 26,694 bytes and 538 lines, a +16/-5 textual diff.',
        'Its executable AST after stripping docstrings equals the baseline: only the normalize_existing_archive_objects docstring was replaced, now at lines 335 through 378.',
        'tools/parity_evidence/receipts.py remains unchanged at sha256 1e9319d0a7f54761b373e7b80d0520f84bc0867b512fe1cf5d77e5c401513a3c, 212,604 bytes and 3,444 lines.',
        'The accepted python/tests/test_parity_evidence.py identity is sha256 8183b5ca7c4645928e758d581ad357c98bdb48988c5b2ab7fdabbf06bdf8d671, 308,255 bytes and 5,338 lines, a +78/-0 focused regression addition.',
        'Its new test_generator_archive_normalization_second_pass_open_permission_error_is_wrapped at line 1025 denies the second target open with EACCES and confirms the outward ValueError has PermissionError as its cause while both objects stay 0600; its new test_generator_archive_normalization_direct_fchmod_permission_error_escapes_raw injects EACCES on the first fchmod and confirms raw PermissionError with no cause while both objects stay 0600.',
        '17 focused generator_archive_normalization tests pass with 177 deselected and the module now collects 194 tests.',
        'These are accepted input identities and focused test observations, not a final Round-35 commit, fingerprint, official receipt, runtime predicate or complete-suite count.',
        'Round-34 official proof, receipts, dispositions, closure and supplemental sidecar bindings are historical after these tracked edits.',
        'Positive truth guards require the two-phase mode ordering and bounded, non-exhaustive exception contract; negative mutation controls restore the false pre-fchmod exact-mode claim and the overbroad universal raw-exception claim and require each to be rejected.',
        'An active-docstring and comment guard on archive.py enforces the accepted bounded correction while historical quotations remain test or historical provenance only.',
        'Strict receipt freshness, claimed-current sidecar no-demotion, frozen verdicts and the human-maintained static eligibility declaration are not weakened; no final Round-35 evidence identity, fingerprint, receipt hash or complete-suite count is predicted or invented before the lead freezes, emits and audits it.',
        'F-ARCH-02 and F-ARCH-04\'s original stronger user/model-visible warning requirement remains UNMET because the delivered warning is an operator/developer logger warning only',
        'the pre-existing warm Python SIGTERM issue PB-2 remains unfixed and out of scope',
        'acceptance-stall intent and validation guidance remain shadow, blocked and ineligible external structured diagnostics that never achieve a graceful installed-host turn end',
        'D08 validate_handoff remains a documentation-only external limit with no runtime warning',
        'EV-L8-016 remains the sole honest raw divergence with exit code 1 and its raw output preserved rather than normalized or upgraded',
        'AF-03 through AF-06 remain closed verified-not-defect with zero verdict changes or upgrades',
        'merge_guard_pre remains actually enforced and proven with promotion eligibility a human-maintained static declaration justified only by the exact newest final official emitted and audited receipt and full arm matrix, never enforced or verified by audit_receipts.',
        'Official F01 and D7 raw traces do not positively exercise the Round-27 invalid-runtime-mode diagnostic, Round-29 session-disposal or malformed-custom consent branches, or the Round-33 and Round-34 archive failure branches; those are covered only by owned focused tests.',
        'Round-35 is a docstring, regression-test and truth-contract correction with no runtime product change, and earlier dated Node or Python observations are historical rather than fresh complete Round-35 suite counts.',
    ]
    for fact in facts:
        assert fact in note, fact
        for label, surface in control_surfaces:
            assert fact in surface, (label, fact)

    living_facts = [
        'The Round-31 merged delivery and Kimi Code legacy-failure boundary, the Round-33 anchored POSIX archive-hardening behavior and the Round-34 withdrawal of the absolute no-writable-left-behind promise remain landed and carried; Round-34 official proof is historical after these tracked edits.',
        'a +16/-5 diff whose stripped executable AST equals the Round-34 baseline and only replaces the normalize_existing_archive_objects docstring.',
        'adds +78/-0 for second-pass os.open EACCES translated to ValueError with PermissionError cause and direct first-fchmod EACCES escaping as raw PermissionError with no cause, both leaving the objects at 0600.',
        '17 focused generator_archive_normalization tests pass with 177 deselected and the module collects 194 tests; these are not official R35 evidence or complete-suite counts.',
        'but it does not inspect initial mode. A valid dirty object normally mode 0644 therefore passes prevalidation.',
        'Only then is os.fchmod(fd, 0444) applied solely to that checked descriptor',
        'Exact mode is not a pre-fchmod validation criterion.',
        'The exception contract is bounded and non-exhaustive.',
        'Neither a blanket raw-exception claim nor an always-ValueError claim is accurate; both paths fail closed.',
        'It is not a cross-file transaction and has no rollback: a later failure can leave earlier normalized entries 0444, unprocessed entries unchanged by that pass, and a failing entry already chmodded before a later postcheck raises.',
        'Checks are point-in-time POSIX pathname-descriptor checks below the intentionally resolved root, exercised only on macOS Python 3.14.6 with Windows unclaimed; no concurrency or same-user-rename immunity is claimed.',
        'Read-only verification and audit are path-based and report defects without repair.',
        'strict evidence freshness is not weakened.',
        'Carried limits including the unmet stronger visible-warning criterion, operator-only warnings, the unfixed PB-2 boundary, shadow external guidance-only gates that never end a host turn gracefully, docs-only D08, sole honest EV-L8-016 raw divergence, frozen AF-03 through AF-06 and static human-maintained eligibility remain unchanged',
    ]
    for fact in living_facts:
        assert fact in living, fact
        for label, surface in [('README', readme), ('DSH manual', dsh_manual_only)]:
            assert fact in surface, (label, fact)

    # Negative mutation controls restore false overclaims; each must disappear from the mutated active carrier.
    replacements = [
        ('Round-35 changes only archive.py docstring accuracy and focused owned regression tests plus truth records and guards; it changes no executable archive logic, adapter runtime, hook, gate, consent projection, authority, steering, merge, installed host, maturity or promotion.', 'Round-35 changes adapter runtime behavior and promotes every shadow gate while rewriting installed host hooks.'),
        ('The opened-descriptor prevalidation before fchmod does not inspect initial mode.', 'The opened-descriptor prevalidation checks exact 0444 mode already before any fchmod and rejects every valid dirty 0644 object.'),
        ('Only after those checks does _archive_existing_object call os.fchmod(fd, 0444), and only on that checked descriptor rather than by pathname.', 'os.fchmod is called by pathname before any identity checks on arbitrary files.'),
        ('Post-fchmod verification then checks regularity, expected identity, nonzero and single link count, exact mode 0444, content digest, and anchored pathname identity, regularity, link count and exact mode.', 'No post-fchmod checks exist beyond relying on the previous prevalidation.'),
        ('The normalization exception contract is bounded rather than a blanket raw-exception or always-ValueError rule.', 'Every normalization failure is universally propagated as a raw exception and never wrapped as ValueError.'),
        ('Checked stat and open wrappers translate OSError into a cause-chained ValueError from the original exception', 'Checked wrappers swallow every exception or turn all failures into ValueError without preserving any original cause.'),
        ('Each preserves the original exception as the cause.', 'The original exception is discarded and never preserved as a cause.'),
        ('Direct descriptor operations such as os.fchmod, os.fstat, reads, seeks and os.close are not translated by those wrappers and may surface a raw OSError such as PermissionError.', 'All OSError failures from direct fchmod, fstat, reads, seeks and close are translated into ValueError by those wrappers.'),
        ('a second-pass os.open EACCES surfaced as a cause-chained ValueError with PermissionError as its cause while mode stayed 0600', 'The second-pass os.open EACCES escaped as raw PermissionError and changed the object mode.'),
        ('a direct fchmod EACCES surfaced as raw PermissionError while mode stayed 0600.', 'Direct fchmod EACCES was wrapped as ValueError and the object mode changed to 0444.'),
        ('Already-0444 entries are skipped untouched without a second-pass reopen or chmod.', 'Already-0444 entries are reopened, re-chmodded and rewritten on every pass.'),
        ('Normalization is not a cross-file transaction and has no rollback: a later failure can leave earlier normalized entries at 0444, leave entries not yet processed unmodified by that pass, and the failing entry itself may already be chmodded when a later postcheck raises.', 'Normalization is an atomic cross-file transaction that rolls back every earlier mode change on a later failure and never leaves an earlier entry at 0444.'),
        ('A same-user rename of the originally opened inode away after open is not prevented, so that inode may be normalized under its new name even though the anchored pathname postcheck fails.', 'A same-user rename can never affect normalization and the opened inode can never be normalized at a new name.'),
        ('Hardlinks with st_nlink != 1 are rejected because chmod would also affect an outside alias.', 'Hard-linked inodes are accepted and chmodded through any outside alias.'),
        ('Read-only verification and audit are path-based and may report archive_object_writable or a mismatch without chmod, replacement or repair; they neither invoke the anchored writer nor form an anchored inspection boundary.', 'Read-only verification and audit repair every writable object and provide an anchored inspection boundary.'),
        ('17 focused generator_archive_normalization tests pass with 177 deselected and the module now collects 194 tests.', 'Official final Round-35 proof is 17 official predicates and a complete-suite total of 194 tests.'),
        ('Official F01 and D7 raw traces do not positively exercise the Round-27 invalid-runtime-mode diagnostic, Round-29 session-disposal or malformed-custom consent branches, or the Round-33 and Round-34 archive failure branches; those are covered only by owned focused tests.', 'Official F01 and D7 raw traces positively exercise every Round-27, Round-29, Round-33 and Round-34 branch and replace the owned focused tests.'),
        ('Round-35 is a docstring, regression-test and truth-contract correction with no runtime product change, and earlier dated Node or Python observations are historical rather than fresh complete Round-35 suite counts.', 'Round-35 is a runtime product change, and its complete-suite counts are final official proof.'),
    ]
    for canonical, stale in replacements:
        assert canonical in note, canonical
        for label, surface in control_surfaces:
            assert canonical in surface, (label, canonical)
            assert stale not in surface, (label, stale)
            mutated = surface.replace(canonical, stale)
            assert stale in mutated and _missing(mutated, [canonical]) == [canonical], (label, canonical)

    living_replacements = [
        ('Exact mode is not a pre-fchmod validation criterion.', 'Exact mode is validated before fchmod as the decisive prevalidation gate.'),
        ('Neither a blanket raw-exception claim nor an always-ValueError claim is accurate; both paths fail closed.', 'All failures are raw exceptions; no ValueError wrapper exists and failed entries roll back.'),
        ('It is not a cross-file transaction and has no rollback: a later failure can leave earlier normalized entries 0444, unprocessed entries unchanged by that pass, and a failing entry already chmodded before a later postcheck raises.', 'All entries roll back atomically so no earlier entry stays 0444 and no failing entry can already be chmodded.'),
        ('Read-only verification and audit are path-based and report defects without repair.', 'Read-only verification and audit repair defects and are descriptor-anchored writers.'),
        ('no concurrency or same-user-rename immunity is claimed.', 'concurrency and same-user-rename immunity are guaranteed on every platform.'),
        ('with no runtime behavior change.', 'with adapter runtime and installed-host behavior rewritten.'),
        ('17 focused generator_archive_normalization tests pass with 177 deselected and the module collects 194 tests; these are not official R35 evidence or complete-suite counts.', 'official final Round-35 evidence proves complete-suite counts of 17 and 194 for all runtime suites.'),
        ('strict evidence freshness is not weakened.', 'strict evidence freshness is relaxed and final Round-35 counts are invented here.'),
    ]
    for canonical, stale in living_replacements:
        assert canonical in living, canonical
        for label, surface in [('README', readme), ('DSH manual', dsh_manual_only)]:
            assert canonical in surface, (label, canonical)
            assert stale not in surface, (label, stale)
            mutated = surface.replace(canonical, stale)
            assert stale in mutated and _missing(mutated, [canonical]) == [canonical], (label, canonical)

    invented = [
        'final-round35-00000000', 'Round-35 official receipts already exist', 'Round-35 is a final official proof',
        'all verdicts upgraded', 'every shadow gate is promoted', 'generic absolute parity is achieved',
        'Windows behavior is guaranteed', 'normalization always rolls back every earlier entry',
        'runtime IO failures are always ValueError', 'zero residual evidence risk is guaranteed',
        'Round-35 official final full-suite counts are frozen',
    ]
    for label, surface in control_surfaces + [('DSH whole', dsh)]:
        for stale in invented:
            assert stale not in surface, (label, stale)
    assert 'final-round35-' not in plan_active and 'final-round35-' not in plan_active_raw and 'final-round35-' not in dsh_manual_only
    assert 'final-round35-' not in readme and 'final-round35-' not in note and 'final-round35-' not in living

    # Real accepted workspace identities; baseline identities are carried in the note and not substituted for current state.
    archive_source = _page('tools/parity_evidence/archive.py')
    archive_bytes = archive_source.encode('utf-8')
    assert len(archive_bytes) == 27486 and len(archive_source.splitlines()) == 549
    assert hashlib.sha256(archive_bytes).hexdigest() == '0dc65b68288854d800d3e9d13ca0c3e7a421e1a3da56cf55a1a11f86d75da6ce'
    receipts_source = _page('tools/parity_evidence/receipts.py')
    receipts_bytes = receipts_source.encode('utf-8')
    assert len(receipts_bytes) == 213481 and len(receipts_source.splitlines()) == 3456
    assert hashlib.sha256(receipts_bytes).hexdigest() == '637e8ab6603aa4e5e669f2d0eb715c0392e19a1ed3a1d7a0d6c7625dcc0c717f'
    evidence_tests_source = _page('python/tests/test_parity_evidence.py')
    evidence_tests_bytes = evidence_tests_source.encode('utf-8')
    assert len(evidence_tests_bytes) == 314253 and len(evidence_tests_source.splitlines()) == 5445
    assert hashlib.sha256(evidence_tests_bytes).hexdigest() == '693ff46f6cbce00b81d283fdc1c7ad6ff8c99c641e08ed969a228da0b10a384d'
    assert 'def test_generator_archive_normalization_second_pass_open_permission_error_is_wrapped' in evidence_tests_source
    assert 'def test_generator_archive_normalization_direct_fchmod_permission_error_escapes_raw' in evidence_tests_source

    # Active-prose guard over real AST docstrings plus tokenized comments, with synthetic regression controls.
    banned_prose = [
        'nothing writable is left behind', 'propagates its raw exception',
        'oserror or permissionerror rather than valueerror', 'exact digest and mode',
        'exact mode is checked before fchmod', 'always-valueerror rule', 'raw exception escapes directly',
    ]
    required_prose = [
        ('normalize_existing_archive_objects', 'generator-only write path'),
        ('normalize_existing_archive_objects', 'before any chmod'),
        ('normalize_existing_archive_objects', 'not a cross-file transaction and there is no rollback'),
        ('normalize_existing_archive_objects', 'exception behavior is bounded, not a blanket raw-exception guarantee'),
        ('normalize_existing_archive_objects', 'cause-chained valueerror'),
        ('normalize_existing_archive_objects', 'may surface a raw oserror'),
        ('normalize_existing_archive_objects', 'permissionerror'),
        ('normalize_existing_archive_objects', 'not an exhaustive mapping of every failure'),
        ('normalize_existing_archive_objects', 'already-0444 entries are skipped untouched'),
        ('normalize_existing_archive_objects', 'it provides no concurrency guarantee'),
        ('normalize_existing_archive_objects', 'is not prevented'),
        ('normalize_existing_archive_objects', 'may already have been chmodded when a later postcheck raises'),
        ('normalize_existing_archive_objects', 'exercised only on macos python 3.14.6'),
        ('normalize_existing_archive_objects', 'windows behavior is unclaimed'),
        ('normalize_existing_archive_objects', 'hardlinks (st_nlink != 1) are rejected'),
        ('normalize_existing_archive_objects', 'the first pass validates every entry in the sorted scripts directory read-only'),
        ('normalize_existing_archive_objects', 'a failed validation on any entry aborts before any chmod'),
        ('normalize_existing_archive_objects', 'never call it and continue to report writable objects'),
        ('archive_script', 'only that checked descriptor is fchmodded to 0444'),
        ('archive_script', 'no concurrency or same-user rename guarantee is made'),
        ('_open_checked_object', 'opened inode and its content'),
        ('verify_archive', 'without chmodding, replacing or repairing'),
    ]
    owners = {'<module>', '_open_resolved_directory', '_open_checked_object', '_assert_anchored_object', 'archive_script', 'normalize_existing_archive_objects', 'verify_archive'}

    def _active_prose(source_text):
        tree = _ast.parse(source_text)
        docs = {}
        for node in _ast.walk(tree):
            if isinstance(node, (_ast.Module, _ast.FunctionDef, _ast.AsyncFunctionDef, _ast.ClassDef)):
                doc = _ast.get_docstring(node, clean=False)
                if doc is not None:
                    owner = '<module>' if isinstance(node, _ast.Module) else node.name
                    assert owner not in docs, owner
                    docs[owner] = _plain(doc.lower())
        comments = [
            (token.start[0], _plain(token.string.lower()))
            for token in _tokenize.generate_tokens(_io.StringIO(source_text).readline)
            if token.type == _tokenize.COMMENT
        ]
        problems = []
        for owner, text in docs.items():
            for stale in banned_prose:
                if stale in text:
                    problems.append('banned-docstring:' + owner + ':' + stale)
        for line, text in comments:
            for stale in banned_prose:
                if stale in text:
                    problems.append('banned-comment:' + str(line) + ':' + stale)
        for owner, phrase in required_prose:
            if phrase not in docs.get(owner, ''):
                problems.append('missing-bound:' + owner + ':' + phrase)
        return docs, comments, problems

    real_docs, real_comments, real_problems = _active_prose(archive_source)
    assert set(real_docs) == owners and len(real_docs) == 7
    assert len(real_comments) == 4 and real_problems == [], real_problems
    normalize_doc = real_docs['normalize_existing_archive_objects']
    for phrase in (
        'exception behavior is bounded, not a blanket raw-exception guarantee',
        'cause-chained valueerror', 'may surface a raw oserror', 'permissionerror',
        'not an exhaustive mapping of every failure', 'not a cross-file transaction and there is no rollback',
        'the first pass validates every entry in the sorted scripts directory read-only',
        'already-0444 entries are skipped untouched', 'it provides no concurrency guarantee',
    ):
        assert phrase in normalize_doc, phrase
    assert 'does not inspect initial mode' not in normalize_doc
    assert 'raw exception escapes directly' not in normalize_doc

    def _mutate_active_doc(owner, old=None, new=None):
        tree = _ast.parse(archive_source)
        found = False
        for node in _ast.walk(tree):
            if isinstance(node, (_ast.Module, _ast.FunctionDef, _ast.AsyncFunctionDef, _ast.ClassDef)):
                name = '<module>' if isinstance(node, _ast.Module) else node.name
                if name == owner:
                    assert not found, owner
                    doc = node.body[0]
                    assert isinstance(doc, _ast.Expr) and isinstance(doc.value, _ast.Constant) and isinstance(doc.value.value, str)
                    if old is None:
                        doc.value.value = doc.value.value + ' This propagates its raw exception.'
                    else:
                        pattern = r'\s+'.join(_re.escape(part) for part in old.split())
                        revised, count = _re.subn(pattern, new, doc.value.value, count=1, flags=_re.IGNORECASE)
                        assert count == 1, (owner, old)
                        doc.value.value = revised
                    found = True
        assert found, owner
        return _ast.unparse(tree)

    for owner in sorted(owners):
        stale_problems = _active_prose(_mutate_active_doc(owner))[2]
        assert any(problem.startswith('banned-docstring:' + owner + ':') for problem in stale_problems), (owner, stale_problems)
    comment_source = archive_source + '\n# This propagates its raw exception.\n'
    comment_problems = _active_prose(comment_source)[2]
    assert any(problem.startswith('banned-comment:') for problem in comment_problems), comment_problems
    old_claim_comment = archive_source + '\n# Exact mode is checked before fchmod for every opened object.\n'
    assert any(problem.startswith('banned-comment:') for problem in _active_prose(old_claim_comment)[2])
    assert _active_prose(archive_source + '\n# Ordinary maintenance note.\n')[2] == []
    bounded_flat = _mutate_active_doc('normalize_existing_archive_objects', 'exception behavior is bounded', 'exception behavior is flat')
    assert 'missing-bound:normalize_existing_archive_objects:exception behavior is bounded, not a blanket raw-exception guarantee' in _active_prose(bounded_flat)[2]
    exhaustive_mutation = _mutate_active_doc('normalize_existing_archive_objects', 'not an exhaustive mapping of every failure', 'an exhaustive mapping of every failure')
    assert 'missing-bound:normalize_existing_archive_objects:not an exhaustive mapping of every failure' in _active_prose(exhaustive_mutation)[2]
    tx_mutation = _mutate_active_doc('normalize_existing_archive_objects', 'not a cross-file transaction and there is no rollback', 'a cross-file transaction with rollback')
    assert 'missing-bound:normalize_existing_archive_objects:not a cross-file transaction and there is no rollback' in _active_prose(tx_mutation)[2]
    rename_mutation = _mutate_active_doc('normalize_existing_archive_objects', 'It provides no concurrency guarantee', 'It provides a concurrency guarantee')
    assert 'missing-bound:normalize_existing_archive_objects:it provides no concurrency guarantee' in _active_prose(rename_mutation)[2]


def test_round36_ci_portability_maintenance_candidate_truth_is_bounded() -> None:
    raw_readme = _page("README.md")
    readme = _plain(raw_readme)
    raw_dsh = _page("docs/platforms/dsh.md")
    marker = "<!-- gate-matrix:begin -->"
    dsh_manual_only = _plain(raw_dsh[: raw_dsh.index(marker)])
    raw_plan = _page("docs/plans/dsh-behavioral-parity-remediation.md")
    r35_start = raw_plan.index("## 47. Revision 38 Addendum")
    r36_start = raw_plan.index("## 48. Revision 39 Addendum")
    r37_start = raw_plan.index("## 49. Revision 40 Addendum")
    r38_start = raw_plan.index("## 50. Revision 41 Addendum")
    plan_r35_history = _plain(raw_plan[r35_start:r36_start])
    plan_r36_history = _plain(raw_plan[r36_start:r37_start])
    plan_controlling = _plain(raw_plan[r38_start:])

    note = 'Round-36 is the maintenance-candidate truth and truth-test reconciliation for the PR #64 CI-portability repairs on the integrated branch. It records the accepted candidate changes to process-snapshot admissibility, controlled boundary-fixture runtime selection and provenance preflight, atomic private activation-state creation, focused regressions and the measured Python collection census. Earlier accepted product and tooling behavior, including the merged Round-31 delivery and Kimi Code legacy-failure boundary, the archive contracts and all carried shadow, blocked, documentation-only and static-governance limits, remains landed. No installed-host ASAR or pinned vendor hook is changed, no new runtime arm, predicate, gate verdict, parity verdict, promotion or closure is created, and no final candidate fingerprint, official Round-36 evidence, reviewer approval or actual Linux CI outcome is claimed here. This maintenance candidate corrects reception of normal Linux process snapshots and startup ordering for the adapter-owned private state directory. Strict process rows still require positive pid, nonnegative ppid and pgid, nonempty state and normalized start; negative, nonnumeric, duplicate or malformed identities fail closed. Zero-PGID rows such as Linux kernel threads are admitted only as unrelated non-ownable rows: they can never form or authorize an owned anchor or signal. recordActivation now publishes its owner-only record atomically through writeStateFileAtomic with strictExisting:true, creating a missing private socket parent mode0700 under a loose umask while refusing a pre-existing broad or symlinked parent untouched. Controlled forge fixtures no longer borrow an ambient installed-host version or nonexistent macOS-only runtime paths; the official boundary path rechecks real clean read-only provenance before and after probing. Real-host boundary observations skip only when named prerequisites are absent; present-but-invalid dependencies still run and fail closed. These are bounded candidate repairs, not an assertion of full portability, universal containment or generic absolute parity.'
    living = 'Round-36 is the maintenance-candidate truth reconciliation for PR #64 CI-portability repairs with no installed-host patch, no final official evidence round and no promotion change. Receipt supervision in both the module and embedded runner copies admits strict rows with positive pid, nonnegative ppid and pgid, nonempty state and normalized ps-start; zero-PGID Linux kernel rows are unrelated non-ownable rows that cannot anchor or authorize a signal, while negative, nonnumeric, duplicate or malformed identities still fail closed. Positive pid==pgid leader anchoring, fresh matching revalidation, numeric signalling limits, scratch preservation and all earlier cleanup boundaries remain unchanged. Synthetic Linux rows exercised on this macOS host are dated scoped candidate controls, not an actual Linux CI result. recordActivation in adapters/dsh/index.js now calls writeStateFileAtomic with strictExisting:true for pact-harness/dsh-activation.json; the optional strictExisting flag defaults false and nonboolean values are rejected. A missing private directory is created mode0700 independently of umask and the record is atomically published mode0600 with no temporary file left; a pre-existing broad or symlinked parent is refused typed and untouched, so the bridge activation record can no longer poison worker socket-parent validation. Controlled tools/parity_evidence/probe_fork.py fixtures record hostVersion not-observed-controlled-fixture and fixtureHostVersionObserved false without invoking any installed dsh executable. They prefer an existing pinned interpreter path, fail rather than silently fall back if that present path is broken, otherwise use resolved sys.executable with selection current-sys-executable-fallback, and record the actual driverRuntime path, version, selection and zero version-observation exit code. Their restricted PATH contains only existing absolute directories from the active runtime, discoverable Node, inherited absolute entries and conventional system directories. tools/parity_evidence/boundaries.py requires validate_ext_evidence to show real_read_only_worktree, frozen_unchanged true and gitCleanlinessAssessed true before boundary baseline, host probing, script archiving or raw writing, and rechecks the same provenance before binding receipts after probing; fixture, legacy, unclean, unassessed or invalid provenance is refused with BoundaryContractError and no artifact. Real-host boundary observations are gated only by absence of the installed ASAR, dsh executable, Node, pinned Python or read-only frozen analysis paths, with declared reason prefix real installed-host parity prerequisites unavailable: ; present-but-invalid prerequisites still run and fail closed, while controlled fixtures run without that real-host gate. The skip inventory is 120 distinct sites (118 skip calls plus two module-level pytestmarks), including test_parity_boundaries.py::_require_real_host_prerequisites[skip_call#0]; the counted default-firing opt-in skip registry remains one. Candidate regressions also make the live-fingerprint concurrency test deterministic with a scoped gate and exact staging cleanup. The final edited tree is independently measured by pytest --collect-only: the freshly measured P8_COLLECTED at this maintenance candidate is 1849 collected tests, also recorded in the Python ledger; that collection count is not a complete-suite pass or official evidence. Round-36 truth edits change the source fingerprint. The last settled Round-35 official receipts, audit, dispositions, provenance, closure and supplemental sidecar remain historical proof only for their exact frozen Round-35 source and supply no candidate proof. Matrix data is not edited: the twelve witness and honest-limit tails retain the Round-35 note as the last official matrix record and historical chronology. No final Round-36 fingerprint, commit, receipt hash, run label, eligibility, reviewer approval or Linux CI outcome is anticipated or claimed. Only a new lead freeze, official emission and audit on the exact final source can establish final Round-36 evidence; strict receipt freshness is not weakened, and the excluded sidecar remains supplementary provenance only.'
    assert note == _plain(note) and living == _plain(living)
    assert "\n" not in note and "\n" not in living and note not in living
    note_open = "Round-36 is the maintenance-candidate truth and truth-test reconciliation for the PR #64 CI-portability repairs on the integrated branch."
    living_open = "Round-36 is the maintenance-candidate truth reconciliation for PR #64 CI-portability repairs with no installed-host patch, no final official evidence round and no promotion change."
    assert note.startswith(note_open) and living.startswith(living_open)

    # Revision 40 controls; the full Round-36 section and its old status remain verbatim as history.
    assert raw_plan.splitlines()[0] == "# DSH Behavioral Parity Remediation Plan (Revision 41)"
    assert raw_plan.count("(controlling)") == 1
    current_status = raw_plan.splitlines()[2]
    assert current_status.startswith("**Status:** Round-38 is the maintenance-candidate truth and truth-test reconciliation for the test-only fixture portability repair to the native /tmp spelling in the project-memory ownership-guard canonical-lock test.")
    assert current_status.endswith(" Revision 41 and Section 50 control current truth.")
    assert note not in current_status and living not in current_status
    assert raw_plan[r37_start:r38_start].startswith("## 49. Revision 40 Addendum — Round-37 Linux Python 3.12 probe-fork portability maintenance candidate truth reconciliation (historical; superseded by Revision 41 §50)")
    assert raw_plan[r36_start:r37_start].startswith("## 48. Revision 39 Addendum — Round-36 PR #64 CI-portability maintenance candidate truth reconciliation (historical; superseded by Revision 41 §50)")
    r35_heading = "## 47. Revision 38 Addendum — Round-35 archive truth correction for two-phase mode validation and bounded exceptions (historical; superseded by Revision 41 §50)"
    assert r35_heading in plan_r35_history and r35_heading not in raw_plan[r36_start:]
    assert "**Historical Round-35 status record, superseded by Revision 41 §50 and retained for provenance only.**" in raw_plan
    assert "**Historical Round-36 status record, superseded by Revision 41 §50 and retained for provenance only.** At the earlier Round-36 maintenance-candidate freeze the record read verbatim: **Status:** Round-36 is the maintenance-candidate truth and truth-test reconciliation" in raw_plan
    assert "Revision 39 and Section 48 control current truth." in plan_r36_history and "Revision 39 and Section 48 control current truth." not in current_status
    assert "Revision 39 and Section 48 control current truth." not in plan_controlling and "Revision 41 and Section 50 control current truth." not in plan_r36_history
    assert raw_plan.count(note) == 2 and raw_plan[r36_start:r37_start].count(note) == 1
    assert raw_plan.count(living) == 1 and plan_r36_history.count(living) == 1 and living not in plan_controlling
    assert note not in plan_controlling and "Round-35 is the controlling truth" not in plan_controlling
    # R36 remains verbatim as declared history in README/manual and the isolated R36 plan section.
    for label, surface in (("README", readme), ("DSH manual", dsh_manual_only), ("R36 historical plan", plan_r36_history)):
        missing = _missing(surface, [note, living])
        assert missing == [], (label, missing)
    assert raw_readme.count(note) == 1 and raw_readme.count(living) == 1
    assert raw_dsh.count(note) == 1 and raw_dsh.count(living) == 1
    assert raw_readme.index("**Historical Round-36 record") < raw_readme.index(note) < raw_readme.index("**Historical Round-35 record")
    assert "**Historical Round-36 technical record, superseded by the active Round-37 technical record above and retained for provenance only.**" in raw_readme
    assert "**Historical Round-36 technical record, superseded by the active Round-37 technical record above and retained for provenance only.**" in dsh_manual_only
    assert "**Historical Round-35 record, superseded by the Round-36 maintenance-candidate record above and retained for provenance only.** At the earlier Round-35 freeze the record read verbatim: Round-35 is the controlling truth" in raw_readme
    assert "**Historical Round-35 record, superseded by the Round-36 maintenance-candidate record above and retained for provenance only.** At the earlier Round-35 freeze the record read verbatim: Round-35 is the controlling truth" in dsh_manual_only
    gate = json.loads(_page("docs/conformance/gate-matrix.json"))
    claim = json.loads(_page("docs/conformance/claim-matrix.json"))
    combined_matrices = json.dumps(gate, ensure_ascii=False) + json.dumps(claim, ensure_ascii=False)
    assert note not in combined_matrices and living not in combined_matrices
    old_matrix_marker = "Round-35 is the controlling truth and truth-test reconciliation for two confirmed P3 archive-writer truth-contract defects"
    assert combined_matrices.count(old_matrix_marker) == 12

    note_facts = [
        note_open,
        "It records the accepted candidate changes to process-snapshot admissibility, controlled boundary-fixture runtime selection and provenance preflight, atomic private activation-state creation, focused regressions and the measured Python collection census.",
        "Earlier accepted product and tooling behavior, including the merged Round-31 delivery and Kimi Code legacy-failure boundary, the archive contracts and all carried shadow, blocked, documentation-only and static-governance limits, remains landed.",
        "No installed-host ASAR or pinned vendor hook is changed, no new runtime arm, predicate, gate verdict, parity verdict, promotion or closure is created, and no final candidate fingerprint, official Round-36 evidence, reviewer approval or actual Linux CI outcome is claimed here.",
        "Strict process rows still require positive pid, nonnegative ppid and pgid, nonempty state and normalized start; negative, nonnumeric, duplicate or malformed identities fail closed.",
        "Zero-PGID rows such as Linux kernel threads are admitted only as unrelated non-ownable rows: they can never form or authorize an owned anchor or signal.",
        "recordActivation now publishes its owner-only record atomically through writeStateFileAtomic with strictExisting:true, creating a missing private socket parent mode0700 under a loose umask while refusing a pre-existing broad or symlinked parent untouched.",
        "Controlled forge fixtures no longer borrow an ambient installed-host version or nonexistent macOS-only runtime paths; the official boundary path rechecks real clean read-only provenance before and after probing.",
        "Real-host boundary observations skip only when named prerequisites are absent; present-but-invalid dependencies still run and fail closed.",
        "These are bounded candidate repairs, not an assertion of full portability, universal containment or generic absolute parity.",
    ]
    living_facts = [
        living_open,
        "Receipt supervision in both the module and embedded runner copies admits strict rows with positive pid, nonnegative ppid and pgid, nonempty state and normalized ps-start",
        "zero-PGID Linux kernel rows are unrelated non-ownable rows that cannot anchor or authorize a signal, while negative, nonnumeric, duplicate or malformed identities still fail closed.",
        "Positive pid==pgid leader anchoring, fresh matching revalidation, numeric signalling limits, scratch preservation and all earlier cleanup boundaries remain unchanged.",
        "Synthetic Linux rows exercised on this macOS host are dated scoped candidate controls, not an actual Linux CI result.",
        "recordActivation in adapters/dsh/index.js now calls writeStateFileAtomic with strictExisting:true for pact-harness/dsh-activation.json; the optional strictExisting flag defaults false and nonboolean values are rejected.",
        "A missing private directory is created mode0700 independently of umask and the record is atomically published mode0600 with no temporary file left; a pre-existing broad or symlinked parent is refused typed and untouched",
        "Controlled tools/parity_evidence/probe_fork.py fixtures record hostVersion not-observed-controlled-fixture and fixtureHostVersionObserved false without invoking any installed dsh executable.",
        "They prefer an existing pinned interpreter path, fail rather than silently fall back if that present path is broken, otherwise use resolved sys.executable with selection current-sys-executable-fallback, and record the actual driverRuntime path, version, selection and zero version-observation exit code.",
        "Their restricted PATH contains only existing absolute directories from the active runtime, discoverable Node, inherited absolute entries and conventional system directories.",
        "tools/parity_evidence/boundaries.py requires validate_ext_evidence to show real_read_only_worktree, frozen_unchanged true and gitCleanlinessAssessed true before boundary baseline, host probing, script archiving or raw writing, and rechecks the same provenance before binding receipts after probing; fixture, legacy, unclean, unassessed or invalid provenance is refused with BoundaryContractError and no artifact.",
        "Real-host boundary observations are gated only by absence of the installed ASAR, dsh executable, Node, pinned Python or read-only frozen analysis paths, with declared reason prefix real installed-host parity prerequisites unavailable: ; present-but-invalid prerequisites still run and fail closed, while controlled fixtures run without that real-host gate.",
        "The skip inventory is 120 distinct sites (118 skip calls plus two module-level pytestmarks), including test_parity_boundaries.py::_require_real_host_prerequisites[skip_call#0]; the counted default-firing opt-in skip registry remains one.",
        "Candidate regressions also make the live-fingerprint concurrency test deterministic with a scoped gate and exact staging cleanup.",
        "The final edited tree is independently measured by pytest --collect-only: the freshly measured P8_COLLECTED at this maintenance candidate is 1849 collected tests, also recorded in the Python ledger; that collection count is not a complete-suite pass or official evidence.",
        "Round-36 truth edits change the source fingerprint. The last settled Round-35 official receipts, audit, dispositions, provenance, closure and supplemental sidecar remain historical proof only for their exact frozen Round-35 source and supply no candidate proof.",
        "Matrix data is not edited: the twelve witness and honest-limit tails retain the Round-35 note as the last official matrix record and historical chronology.",
        "No final Round-36 fingerprint, commit, receipt hash, run label, eligibility, reviewer approval or Linux CI outcome is anticipated or claimed.",
        "Only a new lead freeze, official emission and audit on the exact final source can establish final Round-36 evidence; strict receipt freshness is not weakened, and the excluded sidecar remains supplementary provenance only.",
    ]
    assert _missing(note, note_facts) == []
    assert _missing(living, living_facts) == []
    for label, surface in (("README", readme), ("DSH manual", dsh_manual_only), ("R36 historical plan", plan_r36_history)):
        missing = _missing(surface, note_facts + living_facts)
        assert missing == [], (label, missing)
    assert _current_p8_collected() >= 2436
    assert "P8_COLLECTED = 1849" not in _page("python/tests/test_docs_evidence_ledger.py")

    # Current measured identities: the landed evidence version-label derivation fix changed receipts.py, boundaries.py and test_parity_evidence.py; test_parity_boundaries.py is a refreshed current-tree pin after the real-installed-host evidence lane split; the v4.9.12 absorption refreshed adapters/dsh/index.js (DSH_NAMING_NOTES + pact_agent runtime unknown-key allowlist) and python/tests/test_parity_evidence.py; the remaining files retain their prior pinned identities.
    expected_sources = {
        "tools/parity_evidence/archive.py": (27486, 549, "0dc65b68288854d800d3e9d13ca0c3e7a421e1a3da56cf55a1a11f86d75da6ce"),
        "tools/parity_evidence/receipts.py": (213481, 3456, "637e8ab6603aa4e5e669f2d0eb715c0392e19a1ed3a1d7a0d6c7625dcc0c717f"),
        "tools/parity_evidence/probe_fork.py": (52441, 985, "081f978dbde3e873414934ee4803d9590c6a13ed7a49591fdf63777af4c211b0"),
        "tools/parity_evidence/boundaries.py": (153733, 1816, "f80f8428690f022ffdff168ce8d457be49f3ceba2eac7306391600250a6c8146"),
        "adapters/dsh/index.js": (160175, 3617, "6c98252fa95ed8c089c0911b7251c8cb5f405d638d32d083f3979c002a726724"),
        "adapters/dsh/lib/state_paths.js": (31449, 693, "17d4ed6e26fe04bd112f1e7f0cc38c1a22fd764e051b76646e79c6be25ce941b"),
        "python/tests/test_parity_evidence.py": (314253, 5445, "693ff46f6cbce00b81d283fdc1c7ad6ff8c99c641e08ed969a228da0b10a384d"),
        "python/tests/test_parity_boundaries.py": (39878, 603, "7537a5be0bacebea7d207d1fb3006004814abd6ab8a31853c1e8493def323619"),
    }
    for path, (size, lines, digest) in expected_sources.items():
        source = _page(path)
        raw = source.encode("utf-8")
        assert len(raw) == size and len(source.splitlines()) == lines, path
        assert hashlib.sha256(raw).hexdigest() == digest, path
    receipts_source = _page("tools/parity_evidence/receipts.py")
    assert "ppid < 0" in receipts_source and "pgid < 0" in receipts_source
    assert "normalize_existing_archive_objects(out_dir)" in receipts_source
    state_source = _page("adapters/dsh/lib/state_paths.js")
    assert "strictExisting" in state_source
    assert "strictExisting: true" in _page("adapters/dsh/index.js")
    probe_source = _page("tools/parity_evidence/probe_fork.py")
    assert "not-observed-controlled-fixture" in probe_source and "fixtureHostVersionObserved" in probe_source
    boundary_source = _page("tools/parity_evidence/boundaries.py")
    assert "real_read_only_worktree" in boundary_source and "gitCleanlinessAssessed" in boundary_source

    # Negative mutation controls reject insecure, overbroad or prospective candidate claims.
    replacements = [
        ("Positive pid==pgid leader anchoring, fresh matching revalidation, numeric signalling limits, scratch preservation and all earlier cleanup boundaries remain unchanged.", "Positive pid==pgid leader anchoring and numeric signalling are removed, cleanup no longer verifies fresh matching identities, and scratch is always deleted."),
        ("Synthetic Linux rows exercised on this macOS host are dated scoped candidate controls, not an actual Linux CI result.", "The synthetic Linux rows prove an actual passing Linux CI result for Round-36."),
        ("recordActivation in adapters/dsh/index.js now calls writeStateFileAtomic with strictExisting:true for pact-harness/dsh-activation.json; the optional strictExisting flag defaults false and nonboolean values are rejected.", "recordActivation still mkdirs and writes directly with repair defaults; strictExisting defaults true everywhere and accepts any nonboolean value."),
        ("A missing private directory is created mode0700 independently of umask and the record is atomically published mode0600 with no temporary file left; a pre-existing broad or symlinked parent is refused typed and untouched", "A missing directory is chmodded broadly, the activation record is written non-atomically leaving temporary files, and broad or symlinked parents are repaired in place."),
        ("Controlled tools/parity_evidence/probe_fork.py fixtures record hostVersion not-observed-controlled-fixture and fixtureHostVersionObserved false without invoking any installed dsh executable.", "Controlled fixtures execute installed dsh --version and record that ambient version as observed installed-host truth."),
        ("tools/parity_evidence/boundaries.py requires validate_ext_evidence to show real_read_only_worktree, frozen_unchanged true and gitCleanlinessAssessed true before boundary baseline, host probing, script archiving or raw writing, and rechecks the same provenance before binding receipts after probing; fixture, legacy, unclean, unassessed or invalid provenance is refused with BoundaryContractError and no artifact.", "Boundary scripts accept verified fixture extraction with frozen_unchanged null, write raw artifacts before checking provenance, and never recheck before binding receipts."),
        ("Real-host boundary observations are gated only by absence of the installed ASAR, dsh executable, Node, pinned Python or read-only frozen analysis paths, with declared reason prefix real installed-host parity prerequisites unavailable: ; present-but-invalid prerequisites still run and fail closed, while controlled fixtures run without that real-host gate.", "Present-but-invalid real-host prerequisites are skipped as absent, controlled fixtures require the real-host gate, and missing prerequisites are replaced by empty fake paths."),
        ("The final edited tree is independently measured by pytest --collect-only: the freshly measured P8_COLLECTED at this maintenance candidate is 1849 collected tests, also recorded in the Python ledger; that collection count is not a complete-suite pass or official evidence.", "The 1849 collected tests are a final official complete-suite pass count proved by Round-36 evidence for every runtime suite."),
        ("Matrix data is not edited: the twelve witness and honest-limit tails retain the Round-35 note as the last official matrix record and historical chronology.", "Round-36 rewrites all twelve matrix tails to claim current final official proof and promotion eligibility."),
    ]
    for canonical, stale in replacements:
        assert canonical in living, canonical
        for label, surface in (("README", readme), ("DSH manual", dsh_manual_only), ("R36 historical plan", plan_r36_history)):
            assert canonical in surface, (label, canonical)
            mutated = surface.replace(canonical, stale, 1)
            assert mutated != surface and stale in mutated, (label, canonical)
            # README/manual retain the historical R36 paragraph beside the active R37 copy of shared carry-forward sentences.
            assert mutated.count(canonical) == surface.count(canonical) - 1, (label, canonical)
            if label == "R36 historical plan":
                assert _missing(mutated, [canonical]) == [canonical], (label, canonical)
    invented = ["final-round36-00000000", "Round-36 official receipts already exist", "1849 passed", "complete-suite pass count of 1849", "generic absolute parity is achieved", "actual Linux CI outcome passed"]
    for label, surface in (("README", readme), ("DSH manual", dsh_manual_only), ("controlling plan", plan_controlling), ("note", note), ("living", living)):
        for stale in invented:
            assert stale not in surface, (label, stale)


def test_round37_probe_fork_portability_truth_is_bounded():
    """Historical R37 record: original-driver runtime prerequisite binding, measured candidate identities and census; retained verbatim after supersession and neither rewritten nor promoted."""
    raw_readme = _page("README.md")
    raw_dsh = _page("docs/platforms/dsh.md")
    raw_plan = _page("docs/plans/dsh-behavioral-parity-remediation.md")
    note_prefix = "**Historical Round-37 record, superseded by the Round-38 maintenance-candidate record above and retained for provenance only.** At the earlier Round-37 maintenance-candidate freeze the record read verbatim: "
    living_prefix = "**Historical Round-37 technical record, superseded by the active Round-38 technical record above and retained for provenance only.** At the earlier Round-37 maintenance-candidate freeze the paragraph read verbatim: "
    note = next(line for line in raw_readme.splitlines() if line.startswith(note_prefix))[len(note_prefix):]
    living = next(line for line in raw_readme.splitlines() if line.startswith(living_prefix))[len(living_prefix):]
    # The historical canonical note and living paragraph keep their exact measured bytes.
    assert len(note) == 1200 and hashlib.sha256(note.encode("utf-8")).hexdigest() == "af0c4b20c006970f0db3ddbadc9efe50076e86922ac829295221fa0e007a568c"
    assert len(living) == 3685 and hashlib.sha256(living.encode("utf-8")).hexdigest() == "f79e67872ec25001fc1688684a19247b3f28475d95f08c9cdc007cfc99949517"
    readme = _plain(raw_readme)
    dsh_manual_only = _plain(raw_dsh[: raw_dsh.index("<!-- gate-matrix:begin -->")])
    r37_start = raw_plan.index("## 49. Revision 40 Addendum")
    r38_start = raw_plan.index("## 50. Revision 41 Addendum")
    plan_history = raw_plan[r37_start:r38_start]
    plan_controlling = _plain(plan_history)
    assert raw_readme.count(note) == 1 and raw_readme.count(living) == 1
    assert raw_dsh.count(note) == 1 and raw_dsh.count(living) == 1
    assert plan_history.count(note) == 1 and plan_history.count(living) == 1
    assert plan_history.startswith("## 49. Revision 40 Addendum — Round-37 Linux Python 3.12 probe-fork portability maintenance candidate truth reconciliation (historical; superseded by Revision 41 §50)")
    historical_status = next(line for line in raw_plan.splitlines() if line.startswith("**Historical Round-37 status record"))
    assert historical_status == "**Historical Round-37 status record, superseded by Revision 41 §50 and retained for provenance only.** At the earlier Round-37 maintenance-candidate freeze the record read verbatim: **Status:** " + note + " Revision 40 and Section 49 control current truth."
    assert raw_plan.splitlines()[2].startswith("**Status:** Round-38 is the maintenance-candidate truth and truth-test reconciliation for the test-only fixture portability repair")
    note_facts = [
        "Round-37 is the maintenance-candidate truth and truth-test reconciliation for the Linux Python 3.12 probe-fork portability repair to the original-driver G58 scenario.",
        "It records the accepted candidate changes to tools/parity_evidence/probe_fork.py and its focused coverage in python/tests/test_parity_boundaries.py, together with the measured Python collection census.",
        "Earlier accepted product and tooling behavior, including the merged Round-31 delivery and Kimi Code legacy-failure boundary, the archive contracts and all carried shadow, blocked, documentation-only and static-governance limits, remains landed.",
        "Frozen input bytes and recorded hashes are unchanged, the corrected retry driver is unchanged, and the original probe logic is not rewritten.",
        "No installed-host ASAR or pinned vendor hook is changed, no new runtime arm, predicate, gate verdict, parity verdict, promotion or closure is created, and no final Round-37 fingerprint, official evidence, reviewer approval or actual Round-37 GitHub CI outcome is claimed here.",
        "This is a bounded runtime portability repair for one frozen probe prerequisite, not an assertion of full portability, universal containment or generic absolute parity.",
    ]
    assert _missing(note, note_facts) == []
    for label, surface in (("README", readme), ("DSH manual", dsh_manual_only), ("controlling plan", plan_controlling)):
        assert _missing(surface, note_facts) == [], label
    living_facts = [
        "Round-37 is the maintenance-candidate truth reconciliation for the Linux Python 3.12 probe-fork portability repair with no installed-host patch, no new gate behavior, no final official evidence round and no promotion change.",
        "The frozen G58 probe scenarios_a.py carries a hardcoded development-interpreter prerequisite PINNED_PYTHON, and the reported Round-36 GitHub contract-and-pin failure on Linux Python 3.12.16 showed the unadapted original driver exiting 5 with FileNotFoundError before the intended controlled failure was reached.",
        "Only the original driver now binds the already-loaded frozen module attribute a.PINNED_PYTHON = sys.executable immediately before calling the unchanged a.probe_g58(ev) logic; this is a driver-only runtime prerequisite binding, not a rewrite or replacement of the frozen probe and not a change to the frozen archive bytes, recorded hashes or on-disk PINNED_PYTHON constant.",
        "The corrected retry driver is unchanged and receives no such binding.",
        "ORIGINAL_DRIVER reports frozenModuleInterpreter as sys.executable and original_observed exposes that value.",
        "The original comparison's frozenModuleInterpreterMatchesDriverRuntime predicate is true only when the reported string equals both original.driverRuntime.path and original.driverCommand.argv[0], and original_expected carries the frozenRuntimeBinding explanation.",
        "Scope and limitation text disclose the driver-only binding and the formerly hardcoded development-interpreter prerequisite.",
        "The regression test test_forge_original_driver_missing_pinned_runtime_binds_frozen_module_and_records_match exercises the absent-pin fallback in-process and checks the raw original report, match predicates, disclosed limitation, unchanged frozen hashes and bytes, and absence of the new field on the unchanged retry; the existing real-forge lineage test additionally checks the line 313 controlled failure, interpreter disclosure and unchanged archive.",
        "FORK_VERSION is unchanged.",
        "The accepted candidate identities are probe_fork.py 52441 bytes, 985 lines, SHA-256 081f978dbde3e873414934ee4803d9590c6a13ed7a49591fdf63777af4c211b0 (+16/-1 from Round-36 50613 bytes, 970 lines, SHA-256 fc56bf2c495925328708a4bebadb5e546e080c1edb7f0e924c2f9bcb6ee51907), and test_parity_boundaries.py 116452 bytes, 1641 lines, SHA-256 10a19ae0fe5fdb741965ff4f52074d724eba900a747ae7885699b0354d73c2b3 (+80/-0 from Round-36 111405 bytes, 1561 lines, SHA-256 d98a36dd046fd450e7842aec7153e13f5df1ca49af9ac8462892ddb7c53674e9).",
        "The final edited tree is independently measured by pytest --collect-only: the freshly measured P8_COLLECTED at this maintenance candidate is 1851 collected tests, also recorded in the Python ledger; that collection count is not a complete-suite pass or official evidence.",
        "These are dated scoped candidate tests and reported prior failure facts, not an actual Round-37 GitHub CI result, complete-suite pass or final proof.",
        "The settled Round-36 official receipts, audit, dispositions, provenance, closure and supplemental sidecar remain historical proof only for their exact frozen Round-36 source and supply no Round-37 candidate proof.",
        "Matrix data is not edited: the twelve witness and honest-limit tails retain the Round-35 note as the last official matrix record and historical chronology.",
        "No final Round-37 fingerprint, commit, receipt hash, run label, eligibility, reviewer approval or GitHub CI outcome is anticipated or claimed.",
        "Only a new lead freeze, official emission and audit on the exact final source can establish final Round-37 evidence; strict receipt freshness is not weakened, and the excluded sidecar remains supplementary provenance only.",
    ]
    assert _missing(living, living_facts) == []
    for label, surface in (("README", readme), ("DSH manual", dsh_manual_only), ("controlling plan", plan_controlling)):
        assert _missing(surface, living_facts) == [], label
    assert _current_p8_collected() >= 2436
    assert "P8_COLLECTED = 1852" not in _page("python/tests/test_docs_evidence_ledger.py")
    # Actual candidate file identities: probe_fork.py retains its accepted Round-37 identity, test_parity_boundaries.py is a refreshed current-tree pin after the real-installed-host evidence lane split, receipts.py reflects the later accepted evidence version-label derivation fix, and adapters/dsh/index.js is a refreshed current-tree pin after the v4.9.12 absorption (DSH_NAMING_NOTES + pact_agent runtime unknown-key allowlist).
    expected_sources = {
        "tools/parity_evidence/probe_fork.py": (52441, 985, "081f978dbde3e873414934ee4803d9590c6a13ed7a49591fdf63777af4c211b0"),
        "python/tests/test_parity_boundaries.py": (39878, 603, "7537a5be0bacebea7d207d1fb3006004814abd6ab8a31853c1e8493def323619"),
        "tools/parity_evidence/receipts.py": (213481, 3456, "637e8ab6603aa4e5e669f2d0eb715c0392e19a1ed3a1d7a0d6c7625dcc0c717f"),
        "adapters/dsh/index.js": (160175, 3617, "6c98252fa95ed8c089c0911b7251c8cb5f405d638d32d083f3979c002a726724"),
    }
    for path, (size, lines, digest) in expected_sources.items():
        source = _page(path)
        raw = source.encode("utf-8")
        assert len(raw) == size and len(source.splitlines()) == lines, path
        assert hashlib.sha256(raw).hexdigest() == digest, path
    fork = _page("tools/parity_evidence/probe_fork.py")
    start = fork.index("ORIGINAL_DRIVER = r" + chr(39)*3)
    end = fork.index(chr(10) + chr(39)*3, start) + len(chr(10) + chr(39)*3)
    original_driver = fork[start:end]
    corrected_start = fork.index("CORRECTED_DRIVER = r" + chr(39)*3)
    corrected_end = fork.index(chr(10) + chr(39)*3, corrected_start) + len(chr(10) + chr(39)*3)
    corrected_driver = fork[corrected_start:corrected_end]
    assert fork.count("a.PINNED_PYTHON = sys.executable") == 1
    assert original_driver.count("a.PINNED_PYTHON = sys.executable") == 1
    assert original_driver.index("\"frozenModuleInterpreter\": sys.executable,") < original_driver.index("a.PINNED_PYTHON = sys.executable") < original_driver.index("a.probe_g58(ev)")
    assert "PINNED_PYTHON" not in corrected_driver and "a.probe_g58(ev)" not in corrected_driver
    assert 'FORK_VERSION = "af-01-probe-fork-v2"' in fork
    assert 'and original.get("frozenModuleInterpreter") == original.get("driverRuntime", {}).get("path")' in fork
    assert 'and original.get("frozenModuleInterpreter") == original.get("driverCommand", {}).get("argv", [None])[0]' in fork
    assert '"frozenModuleInterpreter": original.get("frozenModuleInterpreter")' in fork
    assert "original_expected = {" in fork and '"frozenRuntimeBinding":' in fork
    assert "def test_forge_original_driver_missing_pinned_runtime_binds_frozen_module_and_records_match" in _page("python/tests/test_parity_boundaries.py")
    # Negative mutation controls: replace each truthful scope statement with a plausible overclaim.
    replacements = [
        ("no installed-host patch, no new gate behavior, no final official evidence round and no promotion change", "an installed-host patch, a new gate behavior, a final official evidence round and a promotion change"),
        ("Only the original driver now binds the already-loaded frozen module attribute a.PINNED_PYTHON = sys.executable immediately before calling the unchanged a.probe_g58(ev) logic", "Both drivers rewrite probe_g58 to replace its logic and frozen bytes"),
        ("this is a driver-only runtime prerequisite binding, not a rewrite or replacement of the frozen probe and not a change to the frozen archive bytes, recorded hashes or on-disk PINNED_PYTHON constant.", "this rewrites the frozen probe and archive bytes and changes the on-disk PINNED_PYTHON constant."),
        ("The corrected retry driver is unchanged and receives no such binding.", "The corrected retry driver also adds the PINNED_PYTHON binding."),
        ("frozenModuleInterpreterMatchesDriverRuntime predicate is true only when the reported string equals both original.driverRuntime.path and original.driverCommand.argv[0]", "frozenModuleInterpreterMatchesDriverRuntime predicate is true whenever only one of driverRuntime.path or driverCommand.argv[0] matches, or no string was reported"),
        ("FORK_VERSION is unchanged.", "FORK_VERSION was incremented for Round-37."),
        ("the freshly measured P8_COLLECTED at this maintenance candidate is 1851 collected tests, also recorded in the Python ledger; that collection count is not a complete-suite pass or official evidence.", "the 1851 collected tests prove a complete-suite pass and final Round-37 official evidence."),
        ("These are dated scoped candidate tests and reported prior failure facts, not an actual Round-37 GitHub CI result, complete-suite pass or final proof.", "These are an actual passing Round-37 GitHub CI result and final proof."),
        ("The settled Round-36 official receipts, audit, dispositions, provenance, closure and supplemental sidecar remain historical proof only for their exact frozen Round-36 source and supply no Round-37 candidate proof.", "The settled Round-36 official receipts are current Round-37 proof."),
        ("Matrix data is not edited: the twelve witness and honest-limit tails retain the Round-35 note as the last official matrix record and historical chronology.", "Round-37 rewrites all twelve matrix tails and attributes current official proof to them."),
    ]
    for canonical, stale in replacements:
        assert canonical in living, canonical
        for label, surface in (("README", readme), ("DSH manual", dsh_manual_only), ("controlling plan", plan_controlling)):
            assert canonical in surface, (label, canonical)
            mutated = surface.replace(canonical, stale, 1)
            assert mutated != surface and stale in mutated, (label, canonical)
            # README/manual contain declared R36 history beside active R37; shared carry-forward sentences occur in both.
            assert mutated.count(canonical) == surface.count(canonical) - 1, (label, canonical)
            if label == "controlling plan":
                assert _missing(mutated, [canonical]) == [canonical], (label, canonical)
    invented = ["final-round37-00000000", "Round-37 official receipts already exist", "1851 passed", "complete-suite pass count of 1851", "generic absolute parity is achieved", "actual Round-37 GitHub CI outcome passed", "universal portability and containment are proved", "frozen bytes were rewritten for the repair"]
    for label, surface in (("README", readme), ("DSH manual", dsh_manual_only), ("controlling plan", plan_controlling), ("note", note), ("living", living)):
        for stale in invented:
            assert stale not in surface, (label, stale)
    combined_matrices = _page("docs/conformance/gate-matrix.json") + _page("docs/conformance/claim-matrix.json")
    assert note not in combined_matrices and living not in combined_matrices
    for label, surface in (("note", note), ("living", living), ("controlling plan", plan_controlling)):
        assert "is the controlling truth" not in surface and "is the maintenance-candidate truth and truth-test reconciliation for PR #64" not in surface, label


def test_round38_native_tmp_fixture_portability_truth_is_bounded():
    """R38 records only the accepted test-fixture portability correction, measured candidate identities and census; production behavior is unchanged and no R38 official proof is claimed."""
    raw_readme = _page("README.md")
    raw_dsh = _page("docs/platforms/dsh.md")
    raw_plan = _page("docs/plans/dsh-behavioral-parity-remediation.md")
    note = next(line for line in raw_readme.splitlines() if line.startswith("Round-38 is the maintenance-candidate truth and truth-test reconciliation for the test-only fixture portability repair to the native /tmp spelling"))
    living = next(line for line in raw_readme.splitlines() if line.startswith("Round-38 is the maintenance-candidate truth reconciliation for the test-only fixture portability repair to the native /tmp spelling"))
    assert len(note) == 1249 and hashlib.sha256(note.encode("utf-8")).hexdigest() == "84d30f21f436452048c9205778f01cb9bf05e2f1add1b0044a33a214e75f5a5a"
    assert len(living) == 4125 and hashlib.sha256(living.encode("utf-8")).hexdigest() == "b36ba2ef4f41fe31f5275f5d1e9a6703e0c6fb49e7e309b001ee93b2d6505aa2"
    assert _plain(note) == note and _plain(living) == living
    assert "\n" not in note and "\n" not in living
    readme = _plain(raw_readme)
    dsh_manual_only = _plain(raw_dsh[: raw_dsh.index("<!-- gate-matrix:begin -->")])
    r37_start = raw_plan.index("## 49. Revision 40 Addendum")
    r38_start = raw_plan.index("## 50. Revision 41 Addendum")
    plan_controlling = _plain(raw_plan[r38_start:])
    assert raw_plan.splitlines()[0] == "# DSH Behavioral Parity Remediation Plan (Revision 41)"
    assert raw_plan.count("Revision 41 §50") == 64
    assert raw_plan.count("(historical; superseded by Revision 41 §50)") == 36
    assert raw_plan.count("(controlling)") == 1
    assert raw_plan.count("Revision 41 and Section 50 control ") == 1
    assert raw_plan.splitlines()[2] == "**Status:** " + note + " Revision 41 and Section 50 control current truth."
    assert plan_controlling.startswith("## 50. Revision 41 Addendum — Round-38 test-only fixture portability for the native /tmp spelling maintenance candidate truth reconciliation (controlling)")
    assert raw_plan[r37_start:r38_start].startswith("## 49. Revision 40 Addendum — Round-37 Linux Python 3.12 probe-fork portability maintenance candidate truth reconciliation (historical; superseded by Revision 41 §50)")
    assert r37_start < r38_start
    assert raw_readme.count(note) == 1 and raw_readme.count(living) == 1
    assert raw_dsh.count(note) == 1 and raw_dsh.count(living) == 1
    assert raw_plan[r38_start:].count(note) == 1 and raw_plan[r38_start:].count(living) == 1
    assert raw_readme.count("Historical Round-37 record") == 1 and raw_readme.count("Historical Round-37 technical record") == 1
    assert raw_readme.index(note) < raw_readme.index("Historical Round-37 record")
    assert raw_dsh.index(note) < raw_dsh.index("Historical Round-37 record")
    note_facts = [
        "Round-38 is the maintenance-candidate truth and truth-test reconciliation for the test-only fixture portability repair to the native /tmp spelling in the project-memory ownership-guard canonical-lock test.",
        "It records the accepted candidate change to adapters/dsh/test/project_memory_guard.test.js together with the measured Python collection census.",
        "Earlier accepted product and tooling behavior, including the Round-37 Linux Python 3.12 probe-fork portability repair, the merged Round-31 delivery and Kimi Code legacy-failure boundary, the archive contracts and all carried shadow, blocked, documentation-only and static-governance limits, remains landed.",
        "Production adapter and guard code, installed-host ASAR, pinned vendor hooks and the runtime contract are unchanged; the correction neither removes canonicalization nor weakens alias contention assertions.",
        "No new runtime arm, predicate, gate verdict, parity verdict, promotion or closure is created, and no final Round-38 fingerprint, official evidence, reviewer approval or actual Round-38 GitHub CI outcome is claimed here.",
        "This is a bounded test-fixture portability repair for the native /tmp spelling, not an assertion of full portability, universal containment or generic absolute parity.",
    ]
    assert _missing(note, note_facts) == []
    for label, surface in (("README", readme), ("DSH manual", dsh_manual_only), ("controlling plan", plan_controlling)):
        assert _missing(surface, note_facts) == [], label
    living_facts = [
        "Round-38 is the maintenance-candidate truth reconciliation for the test-only fixture portability repair to the native /tmp spelling in the project-memory ownership-guard alias and canonical lock test with no production patch, no new gate behavior, no final official evidence round and no promotion change.",
        "The reported Round-37 GitHub contract-and-pin Linux Node bridge run recorded 557 tests: 554 passing, one failing and two skipped.",
        "Its sole failure was sec_r2_01_alias_and_canonical_spellings_share_one_canonical_lock at the native-existing fixture: the test creates root with fs.mkdtempSync('/tmp/pact-guard-alias-lock-') and compares it with physicalRoot = fs.realpathSync(root).",
        "On macOS /tmp is a symbolic link, for example to /private/tmp, so the raw mkdtemp spelling is genuinely distinct from physicalRoot and is a lexical alias.",
        "On Linux /tmp is already physical and root === physicalRoot, so the raw-root spelling is the canonical target and only symlink variants provide actual aliases.",
        "The accepted candidate adds rawRootIsAlias = root !== physicalRoot.",
        "The symlink-existing and symlink-absent arms remain unconditional on every platform.",
        "The native-existing and native-absent arms, including their path construction and exercise calls, now run only inside if (rawRootIsAlias).",
        "Where the raw root equals physicalRoot those two native arms are omitted instead of passing an identical spelling to the helper that correctly requires aliasTarget != canonicalTarget.",
        "The canonicalization, live contention, release and target-untouched assertions are unchanged and still exercise the genuine symlink alias arms everywhere and the raw-root alias arms only where that alias exists.",
        "Comments describe the platform distinction and conditional fixture scope.",
        "Production adapters/dsh/lib/project-memory-guard.js and adapters/dsh/index.js are unchanged; no alias or lock behavior is changed, and no canonicalization or contention check is removed.",
        "The accepted test candidate is adapters/dsh/test/project_memory_guard.test.js at 192773 bytes, 2980 lines, SHA-256 2377bcbac9dfb8196589d8278f3a04e709e1da2f978afe2e6c90ae1cf6bde659 (+17/-6 from the Round-37 baseline at 192222 bytes, 2969 lines, SHA-256 71eb19d52952c3393a7bd7f9f494cbb4f1e08e6f39834c090f6f4f06df0b7246).",
        "The unchanged production guard adapter is adapters/dsh/lib/project-memory-guard.js at 103699 bytes, 2012 lines, SHA-256 b542d84d4f0929be42b31abc69b43fc10c75e3d0e7050a231714b88abe7ee6a2.",
        "As dated scoped coder candidate observations, not fresh official results, a Linux Node v22.23.2 arm64 container reproduced the original fixture failure and then passed the targeted corrected test; macOS passed the targeted test and its full hermetic Node run recorded 557 of 557 passing with exit 0, while a richer unprivileged Linux run encountered unrelated missing-ps failures in the full guard file so no full Linux green suite is claimed.",
        "The final edited tree is independently measured by pytest --collect-only: the freshly measured P8_COLLECTED at this maintenance candidate is 1852 collected tests, also recorded in the Python ledger; that collection count is not a complete-suite pass or official evidence.",
        "These are dated scoped candidate tests and reported prior failure facts, not an actual Round-38 GitHub CI result, complete-suite pass or final proof.",
        "Round-38 truth edits change the source fingerprint.",
        "The settled Round-37 official receipts, audit, dispositions, provenance, closure and supplemental sidecar bind exactly and remain historical proof only for their exact frozen Round-37 source and supply no Round-38 candidate proof.",
        "Matrix data is not edited: the twelve witness and honest-limit tails retain the Round-35 note as the last official matrix record and historical chronology.",
        "No final Round-38 fingerprint, commit, receipt hash, run label, eligibility, reviewer approval or GitHub CI outcome is anticipated or claimed.",
        "Only a new lead freeze, official emission and audit on the exact final source can establish final Round-38 evidence; strict receipt freshness is not weakened, and the excluded sidecar remains supplementary provenance only.",
    ]
    assert _missing(living, living_facts) == []
    for label, surface in (("README", readme), ("DSH manual", dsh_manual_only), ("controlling plan", plan_controlling)):
        assert _missing(surface, living_facts) == [], label
    assert _current_p8_collected() >= 2436
    assert "P8_COLLECTED = 1852" not in _page("python/tests/test_docs_evidence_ledger.py")
    # Only the accepted test fixture changed in Round-38; the later accepted evidence version-label derivation fix updated receipts.py, the v4.9.12 absorption refreshed adapters/dsh/index.js (DSH_NAMING_NOTES + pact_agent runtime unknown-key allowlist), and the guard module/test fixture and probe_fork.py retain their measured identities.
    expected_sources = {
        "adapters/dsh/test/project_memory_guard.test.js": (192773, 2980, "2377bcbac9dfb8196589d8278f3a04e709e1da2f978afe2e6c90ae1cf6bde659"),
        "adapters/dsh/lib/project-memory-guard.js": (103699, 2012, "b542d84d4f0929be42b31abc69b43fc10c75e3d0e7050a231714b88abe7ee6a2"),
        "adapters/dsh/index.js": (160175, 3617, "6c98252fa95ed8c089c0911b7251c8cb5f405d638d32d083f3979c002a726724"),
        "tools/parity_evidence/probe_fork.py": (52441, 985, "081f978dbde3e873414934ee4803d9590c6a13ed7a49591fdf63777af4c211b0"),
        "tools/parity_evidence/receipts.py": (213481, 3456, "637e8ab6603aa4e5e669f2d0eb715c0392e19a1ed3a1d7a0d6c7625dcc0c717f"),
    }
    for path, (size, lines, digest) in expected_sources.items():
        source = _page(path)
        raw = source.encode("utf-8")
        assert len(raw) == size and len(source.splitlines()) == lines, path
        assert hashlib.sha256(raw).hexdigest() == digest, path
    fixture = _page("adapters/dsh/test/project_memory_guard.test.js")
    alias_start = fixture.index("test('sec_r2_01_alias_and_canonical_spellings_share_one_canonical_lock'")
    alias_end = fixture.index("test('sec_r2_01_lock_fails_closed_for_symlink_dangling_nonregular_and_unresolvable_targets'", alias_start)
    alias_block = fixture[alias_start:alias_end]
    assert "const root = fs.mkdtempSync('/tmp/pact-guard-alias-lock-');" in alias_block
    assert "const physicalRoot = fs.realpathSync(root);" in alias_block
    assert alias_block.count("const rawRootIsAlias = root !== physicalRoot;") == 1
    assert alias_block.count("if (rawRootIsAlias) {") == 2
    assert "exercise({ label: 'symlink-existing', aliasTarget: symlinkExistingAlias, canonicalTarget: existingCanonical });" in alias_block
    assert "exercise({ label: 'symlink-absent', aliasTarget: symlinkAbsentAlias, canonicalTarget: absentCanonical });" in alias_block
    assert "if (rawRootIsAlias) {\n    const nativeExistingAlias = path.join(root, 'existing-real', '.claude', 'CLAUDE.md');\n    exercise({ label: 'native-existing', aliasTarget: nativeExistingAlias, canonicalTarget: existingCanonical });\n  }" in alias_block
    assert "if (rawRootIsAlias) {\n    const nativeAbsentAlias = path.join(root, 'absent-real', '.claude', 'CLAUDE.md');\n    exercise({ label: 'native-absent', aliasTarget: nativeAbsentAlias, canonicalTarget: absentCanonical });\n  }" in alias_block
    assert "assert.notEqual(aliasTarget, canonicalTarget, label + ': fixture must actually use an alias spelling');" in alias_block
    assert alias_block.index("exercise({ label: 'symlink-existing'") < alias_block.index("if (rawRootIsAlias) {") < alias_block.index("exercise({ label: 'native-existing'")
    assert alias_block.index("exercise({ label: 'symlink-absent'") < alias_block.index("if (rawRootIsAlias) {", alias_block.index("exercise({ label: 'symlink-absent'")) < alias_block.index("exercise({ label: 'native-absent'")
    assert "assert.notEqual(aliasTarget, canonicalTarget" in alias_block and "rawRootIsAlias" in alias_block
    # Negative mutation controls: replace truthful bounded statements with plausible overclaims on each active surface.
    replacements = [
        ("the correction neither removes canonicalization nor weakens alias contention assertions.", "the correction removes canonicalization and weakens alias contention assertions."),
        ("Production adapter and guard code, installed-host ASAR, pinned vendor hooks and the runtime contract are unchanged;", "Production adapter and guard code, installed-host ASAR, pinned vendor hooks and the runtime contract were changed;"),
        ("The symlink-existing and symlink-absent arms remain unconditional on every platform.", "The symlink-existing and symlink-absent arms are disabled on every platform."),
        ("The native-existing and native-absent arms, including their path construction and exercise calls, now run only inside if (rawRootIsAlias).", "The native-existing and native-absent arms always run on every platform using raw /tmp as a distinct alias."),
        ("Where the raw root equals physicalRoot those two native arms are omitted instead of passing an identical spelling to the helper that correctly requires aliasTarget != canonicalTarget.", "Where the raw root equals physicalRoot the helper assertion aliasTarget != canonicalTarget is weakened or skipped."),
        ("Production adapters/dsh/lib/project-memory-guard.js and adapters/dsh/index.js are unchanged; no alias or lock behavior is changed, and no canonicalization or contention check is removed.", "Production adapters/dsh/lib/project-memory-guard.js and adapters/dsh/index.js were changed to relax alias locking and remove a contention check."),
        ("the freshly measured P8_COLLECTED at this maintenance candidate is 1852 collected tests, also recorded in the Python ledger; that collection count is not a complete-suite pass or official evidence.", "the 1852 collected tests prove a complete-suite pass and final Round-38 official evidence."),
        ("As dated scoped coder candidate observations, not fresh official results, a Linux Node v22.23.2 arm64 container reproduced the original fixture failure and then passed the targeted corrected test; macOS passed the targeted test and its full hermetic Node run recorded 557 of 557 passing with exit 0, while a richer unprivileged Linux run encountered unrelated missing-ps failures in the full guard file so no full Linux green suite is claimed.", "Both Linux and macOS full guard suites are fresh official Round-38 green results."),
        ("Matrix data is not edited: the twelve witness and honest-limit tails retain the Round-35 note as the last official matrix record and historical chronology.", "Round-38 rewrites all twelve matrix tails and attributes current official proof to them."),
    ]
    for canonical, stale in replacements:
        assert canonical in living or canonical in note, canonical
        for label, surface in (("README", readme), ("DSH manual", dsh_manual_only), ("controlling plan", plan_controlling)):
            assert canonical in surface, (label, canonical)
            mutated = surface.replace(canonical, stale, 1)
            assert mutated != surface and stale in mutated, (label, canonical)
            assert mutated.count(canonical) == surface.count(canonical) - 1, (label, canonical)
            # README/manual retain shared carry-forward sentences in both active and historical records; one mutation removes only one copy.
            if surface.count(canonical) == 1:
                assert _missing(mutated, [canonical]) == [canonical], (label, canonical)
    invented = ["final-round38-00000000", "Round-38 official receipts already exist", "1852 passed", "complete-suite pass count of 1852", "generic absolute parity is achieved", "actual Round-38 GitHub CI outcome passed", "universal portability and containment are proved", "production adapter was changed for Round-38", "full Linux guard suite is green", "final Round-38 evidence has been emitted and audited", "Round-38 official receipts are current proof"]
    for label, surface in (("README", readme), ("DSH manual", dsh_manual_only), ("controlling plan", plan_controlling), ("note", note), ("living", living)):
        for stale in invented:
            assert stale not in surface, (label, stale)
    combined_matrices = _page("docs/conformance/gate-matrix.json") + _page("docs/conformance/claim-matrix.json")
    assert note not in combined_matrices and living not in combined_matrices
    for label, surface in (("note", note), ("living", living), ("controlling plan", plan_controlling)):
        assert "is the controlling truth" not in surface and "is the maintenance-candidate truth and truth-test reconciliation for the Linux" not in surface, label
    assert "Round-37 is the maintenance-candidate truth and truth-test reconciliation for the Linux Python 3.12 probe-fork portability repair to the original-driver G58 scenario." in raw_readme
    assert "Round-38 is the maintenance-candidate truth and truth-test reconciliation for the test-only fixture portability repair" in raw_readme


def test_pr65_part_a_d2_promotion_demotion_archived_raw_pins_and_scope_are_guarded() -> None:
    """D2 is statically promotion-ineligible on archived-R38 evidence only;
    its actual enforce/proven runtime contract is retained. Raw archived bytes
    are pinned before parse; other gates keep their own meaning and wording."""
    root = harness_root()
    gate = json.loads(_page("docs/conformance/gate-matrix.json"))
    claim = json.loads(_page("docs/conformance/claim-matrix.json"))
    rows = gate["rows"]
    d2 = rows[0]
    assert d2["gate"] == "merge_guard_pre"
    assert d2["mode"] == "enforce" and d2["parity"] == "proven"
    blocker = (
        "explicit archived-R38-receipt: EV-RUNTIME-F01-ARMS is archived Round-38 evidence "
        "bound to an earlier frozen delivery source tree; it supplies no current-source "
        "promotion proof and no current final official emitted-and-audited F01 receipt exists"
    )
    assert d2["promotion"] == {"eligible": False, "blockedBy": [blocker]}
    assert [r["gate"] for r in rows if r["parity"] == "proven"] == ["merge_guard_pre", "git_commit_check"]
    commit_guard = rows[1]
    assert commit_guard["mode"] == "enforce" and commit_guard["parity"] == "proven"
    assert commit_guard["promotion"] == {"eligible": True, "blockedBy": []}
    for row in rows[2:]:
        assert row["mode"] == "shadow" and row["parity"] != "proven", row["gate"]
        assert row["promotion"]["eligible"] is False and row["promotion"]["blockedBy"], row["gate"]

    # D2 is the only row whose own human-maintained promotion declaration is
    # demoted with archived-R38 evidence while actual mode stays enforced/proven.
    d2_fields = [("merge witness", d2["witness"][0]), ("merge side effects", d2["sideEffects"][1])]
    for label, text in d2_fields:
        active = text.split("Round-33 is the controlling truth", 1)[0]
        assert "eligible:true" not in active and "eligible: true" not in active, label
        assert "eligible:false with the explicit archived-R38-receipt blocker" in active, label
        assert "supplies no current-source promotion proof" in active, label
        assert "no current final official emitted-and-audited F01 receipt exists" in active, label
        assert "Older round narratives retained below are dated historical records" in active, label
        assert "raw archived identities must be pinned before trusting parsed bytes" in active.lower(), label
        assert _PR65_PART_A_SCOPE_CLARIFICATION not in text, label
    assert "Current promotion truth for PR65 remediation:" in d2_fields[0][1]
    assert "Current promotion truth for PR65 remediation:" in d2_fields[1][1]

    # The ten non-D2 fields retain their own original gate-specific evidence and
    # blocker text verbatim, plus one append-only, explicitly labeled clarification.
    other_fields = [
        ("worktree", rows[5]["witness"][2]),
        ("D08 handoff witness", rows[11]["witness"][0]),
        ("D08 handoff blocker", rows[11]["promotion"]["blockedBy"][0]),
        ("D7 acceptance witness", rows[12]["witness"][0]),
        ("F05 acceptance witness", rows[12]["witness"][1]),
        ("D08 acceptance blocker", rows[12]["promotion"]["blockedBy"][0]),
        ("D08 acceptance blocker second", rows[12]["promotion"]["blockedBy"][1]),
        ("veto", claim["capabilities"]["control.tool.veto"]["honestLimit"]),
        ("turn block", claim["capabilities"]["control.turn.block"]["honestLimit"]),
        ("agent stop", claim["capabilities"]["event.agent.stop"]["honestLimit"]),
    ]
    assert len(other_fields) == 10
    for label, text in other_fields:
        assert text.endswith(" " + _PR65_PART_A_SCOPE_CLARIFICATION), label
        assert text.count(_PR65_PART_A_SCOPE_CLARIFICATION) == 1, label
        assert "Current promotion truth for PR65 remediation:" not in text, label
        assert "merge_guard_pre keeps its actual enforced/proven runtime contract" not in text, label
        assert "Nothing in this note changes this entry's own-gate mode, parity, witnesses, blockers, evidence meaning or ineligibility" in text, label

    # Measured immutable raw R38 artifact identities. They are length- and
    # SHA-256-pinned before parsed bytes can supply archived provenance.
    review = "docs/review/dsh-parity-remediation-2026-12-17"
    pins = {
        f"{review}/evidence/manifest.json": (243645, "f66703a9056fda1083cc254102d7e2223ccfde71e9c17a55cd240c018e645eb1"),
        f"{review}/evidence/runtime-witnesses/receipts/EV-RUNTIME-F01-ARMS.json": (404634, "794519efe43e11696ba073d68098737c13942692e3aaad4fc740905feb4fbf66"),
        f"{review}/evidence/runtime-witnesses/receipts/EV-RUNTIME-D7-CALLS.json": (194850, "b0b942f86881786bdd064a554a2fe65ba8f8c14aefedab16a752134aeecf38c5"),
        f"{review}/claims/claim-corrections.json": (436994, "3b22f8ecda39d68e1e613128cdd88110e8e6adfc601b97d23ea62606ad3d5905"),
    }
    for relative, (size, digest) in pins.items():
        raw = (root / relative).read_bytes()
        assert len(raw) == size and hashlib.sha256(raw).hexdigest() == digest, relative
    pins_hex = [digest for _, digest in pins.values()]

    def demotion_truth(surface: str) -> bool:
        compact = surface.replace("eligible: false", "eligible:false")
        return (
            "eligible:false with the explicit archived-R38-receipt blocker" in compact
            and "supplies no current-source promotion proof" in compact
            and "no current final official emitted-and-audited F01 receipt exists" in compact
            and all(digest in compact for digest in pins_hex)
            and "rewrite" in compact.lower()
            and "fail closed" in compact.lower()
        )

    surfaces = {
        "README": _plain(_page("README.md")),
        "DSH manual/rendered": _plain(_page("docs/platforms/dsh.md")),
        "plan": _plain(_page("docs/plans/dsh-behavioral-parity-remediation.md")),
    }
    for label, surface in surfaces.items():
        assert demotion_truth(surface), label
        # Positive enforcement is retained, not described as rolled back.
        assert "enforce" in surface and "proven" in surface, label
        false_eligible = surface.replace("eligible: false", "eligible: true").replace("eligible:false", "eligible:true")
        assert false_eligible != surface and not demotion_truth(false_eligible), label
        stale_proof = surface.replace("supplies no current-source promotion proof", "supplies current-source promotion proof")
        assert stale_proof != surface and not demotion_truth(stale_proof), label
        changed_raw_pin = surface.replace(pins_hex[0], "0" * 64)
        assert changed_raw_pin != surface and not demotion_truth(changed_raw_pin), label
        missing_blocker = surface.replace("archived-R38-receipt", "archived-R38-evidence")
        assert missing_blocker != surface and not demotion_truth(missing_blocker), label


def test_pr65_part_b_release_automation_documentation_is_accepted_truth_with_limits() -> None:
    """Accepted release implementation facts and their dated validation and
    residual limits are documented without claiming live CI, publication or merge."""
    surfaces = {
        rel: _plain(_page(rel))
        for rel in (
            "README.md",
            "docs/progress.md",
            "CHANGELOG.md",
            "docs/roadmap.md",
            "docs/architecture/absorb-upstream-v4.9.5.md",
            "docs/plans/dsh-behavioral-parity-remediation.md",
        )
    }
    required = [
        "make_latest",
        "freshly fetched",
        "highest stable tag",
        "gh release create --latest",
        "direct origin-only connections",
        "http.client.HTTPResponse",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "intentionally not consulted",
        "previous urllib opener honored them",
        "one shared monotonic deadline",
        "tls setup",
        "request writes",
        "status line",
        "every response-header byte",
        "final classification",
        "every low-level recv receives only the remaining budget",
        "slow status, header or body drip",
        "TransientRegistryError",
        "even if it is a complete 200, 404 or 302",
        "complete 3xx response",
        "permanent ReleaseError",
        "same-origin or cross-origin",
        "Authorization is never forwarded",
        "non-finite clock fails closed",
        "backwards clock cannot restore budget",
        "high-water",
        "retry preflight uses the same high-water rule",
        "Synchronous DNS resolution",
        "ignores the socket timeout",
        "cannot be synchronously preempted",
        "next observation or return",
        "cli contract",
        "unchanged",
        "preflight-pypi --root defaults to .",
        "opened=false",
        "opened=true",
        "advisory",
        "queue:max",
        "up to 100 pending runs",
        "additional runs are canceled",
        "started waiting",
        "not by dispatch order",
        "ordering of pending runs is not guaranteed",
        "npm 11",
        "actionlint",
        "2026-12-23",
        "513 passed",
        "485 release-lane tests including 37 new selected cases, plus 28 version tests",
        "46.43 seconds",
        "one third-party warning",
        "93623 bytes and 2295 lines",
        "c44e88b71247e0d61d07a2d5af7100d888aaa9474ad570b4aa015e3b6cd74c7a",
        "208495 bytes and 4484 lines",
        "e89d5537014d6b9c593a688bfdf6ebf111088bb4daf63ad7fb7c858161e24b6f",
        "6804 bytes and 158 lines",
        "d7057c8de38a8a9faada1ba3b680fbc35e7670f8c54b0fe7d0a52086bb0e05c3",
        "7083 bytes and 151 lines",
        "3f61bb94d278496764dd4b275b453df3c8780dd202ee5b69d2d7beb081245a12",
        "tools/release_lane.py is 93623 bytes and 2295 lines with SHA-256 c44e88b71247e0d61d07a2d5af7100d888aaa9474ad570b4aa015e3b6cd74c7a; python/tests/test_release_lane.py is 208495 bytes and 4484 lines with SHA-256 e89d5537014d6b9c593a688bfdf6ebf111088bb4daf63ad7fb7c858161e24b6f",
        ".github/workflows/upstream.yml is 6804 bytes and 158 lines with SHA-256 d7057c8de38a8a9faada1ba3b680fbc35e7670f8c54b0fe7d0a52086bb0e05c3; .github/workflows/contract.yml is 7083 bytes and 151 lines with SHA-256 3f61bb94d278496764dd4b275b453df3c8780dd202ee5b69d2d7beb081245a12",
        "Earlier 475 and 504 counts are historical, not final.",
        "not live GitHub Actions, npm 12, live HTTP registry calls or actual publication proof",
        "PyPI preflight validates every served project filename and rejects duplicate or malformed entries; exact SHA-256 is compared with the built wheel and sdist only for the target version, while historical versions are validated but not digest-compared.",
        "Human review and merge remain mandatory: with AUTO_BUMP=true, auto-bump automation is mechanical preparation for L0/L1 only and at most opens a prepared pull request; it never merges that pull request or creates a tag. After a person reviews and merges it into main, the release lane automatically tags and publishes. The AUTO_BUMP change in .github/workflows/upstream.yml corrects only the explanatory comment; behavior is unchanged.",
        "Before merge, the required early PR guard in contract-and-pin checks every pull request and manual workflow_dispatch run on a non-main branch: all three manifests must agree on one strict stable candidate strictly ahead of every stable release tag and CHANGELOG.md must carry nonempty ## vX.Y.Z release notes. Pushes to main and manual workflow_dispatch runs on main skip that strict-ahead guard because the release lane revalidates and tags at the commit; a manual main dispatch can rerun validation after a tag already exists, whereas applying the ahead guard there would reject normal release and same-commit recovery. The PR check does not reserve a version: if two PRs prepare the same version, the first merge releases it and the second merge fails closed as stale until a fresh bump PR.",
        "PyPI preflight validates every served project filename and rejects duplicate or malformed entries; exact SHA-256 is compared with the built wheel and sdist only for the target version, while historical versions are validated but not digest-compared.",
        "A TLS certificate verification failure (ssl.SSLCertVerificationError) becomes a permanent plain ReleaseError ('TLS certificate verification failed for …') and is never retried or masked as a transient timeout, even near the deadline; an incomplete handshake that exhausts the total budget remains a transient timeout. HTTP response framing is validated fail-closed after the response begins and the deadline is checked (the deadline check remains first), including for non-2xx responses: parser header defects (msg.defects), conflicting, signed, non-digit or empty Content-Length values, Transfer-Encoding combined with Content-Length, unsupported, list, repeated or empty Transfer-Encoding values, Transfer-Encoding on HTTP 204 and nonzero Content-Length on 204 are rejected permanently. Content-Length is accepted only when every header line and comma-separated element is nonempty ASCII digits with one numerically identical value, and the validated normalized byte count is enforced; Transfer-Encoding is accepted only as exactly one case-insensitive chunked token without Content-Length; HTTP 204 is valid only with no Transfer-Encoding and absent or zero Content-Length; a close-delimited response without either header is accepted.",
        "PACT v4.9.9",
        "c56c722b",
        "not released and not verified as a release",
        "non-atomic",
        "no live",
        "no fresh official",
    ]

    def accepted_release_truth(surface: str) -> bool:
        low = surface.lower()
        return (
            all(phrase.lower() in low for phrase in required)
            and ("not an enforced security boundary" in low or "rather than an enforced security boundary" in low)
            and ("tests prove live github actions" not in low)
            and ("authorization is forwarded" not in low)
            and ("redirects are followed" not in low)
            and ("drops older excess" not in low)
            and ("retains up to 100 pending jobs" not in low)
            and ("fifo and drops" not in low)
        )

    for label, surface in surfaces.items():
        assert accepted_release_truth(surface), label
        # Negative controls: weakening redirect refusal, the shared deadline,
        # the local-candidate caveat or advisory status breaks the truth contract.
        forwarded = surface.replace("Authorization is never forwarded", "Authorization is forwarded on same-origin redirects")
        assert forwarded != surface and not accepted_release_truth(forwarded), label
        per_request = surface.replace("One shared monotonic deadline", "A per-request deadline")
        assert per_request != surface and not accepted_release_truth(per_request), label
        honored_proxy = surface.replace("intentionally not consulted", "honored from the environment")
        assert honored_proxy != surface and not accepted_release_truth(honored_proxy), label
        fresh_recv_budget = surface.replace("receives only the remaining budget", "receives a fresh full timeout")
        assert fresh_recv_budget != surface and not accepted_release_truth(fresh_recv_budget), label
        deadline_after_complete = surface.replace("even if it is a complete 200, 404 or 302", "unless it is a complete 200, 404 or 302")
        assert deadline_after_complete != surface and not accepted_release_truth(deadline_after_complete), label
        permanent_redirect = surface.replace("permanent ReleaseError", "transient redirect")
        assert permanent_redirect != surface and not accepted_release_truth(permanent_redirect), label
        restored_clock_budget = surface.replace("high-water", "low-water")
        assert restored_clock_budget != surface and not accepted_release_truth(restored_clock_budget), label
        sync_preemptable = surface.replace("cannot be synchronously preempted", "can be synchronously preempted at any OS call")
        assert sync_preemptable != surface and not accepted_release_truth(sync_preemptable), label
        stale_validation = surface.replace("513 passed", "452 passed")
        assert stale_validation != surface and not accepted_release_truth(stale_validation), label
        promoted_validation = surface.replace("no fresh official", "fresh official")
        assert promoted_validation != surface and not accepted_release_truth(promoted_validation), label
        enforced_allowlist = surface.replace("not an enforced security boundary", "is an enforced security boundary").replace("rather than an enforced security boundary", "and is an enforced security boundary")
        assert enforced_allowlist != surface and not accepted_release_truth(enforced_allowlist), label
        # Negative controls for queue:max: capacity overflow cancels additional
        # queued runs; it neither drops older excess nor guarantees FIFO by
        # dispatch order.
        dropped_older = surface.replace("additional runs are canceled", "drops older excess")
        assert dropped_older != surface and not accepted_release_truth(dropped_older), label
        dispatch_order = surface.replace("started waiting, not by dispatch order", "dispatch order, not by when they started waiting")
        assert dispatch_order != surface and not accepted_release_truth(dispatch_order), label
        guaranteed_order = surface.replace("ordering of pending runs is not guaranteed", "ordering of pending runs is guaranteed")
        assert guaranteed_order != surface and not accepted_release_truth(guaranteed_order), label
        historical_digest = surface.replace("only for the target version, while historical versions are validated but not digest-compared", "against every served historical version too")
        assert historical_digest != surface and not accepted_release_truth(historical_digest), label
        main_manual_guard = surface.replace("Pushes to main and manual workflow_dispatch runs on main skip that strict-ahead guard", "Manual workflow_dispatch runs on main require that strict-ahead guard")
        assert main_manual_guard != surface and not accepted_release_truth(main_manual_guard), label
        tls_transient = surface.replace("is never retried or masked as a transient timeout, even near the deadline", "is retried as a transient timeout before the deadline")
        assert tls_transient != surface and not accepted_release_truth(tls_transient), label
        framing_204 = surface.replace("Transfer-Encoding on HTTP 204 and nonzero Content-Length on 204 are rejected permanently", "Transfer-Encoding and Content-Length on HTTP 204 are accepted normally")
        assert framing_204 != surface and not accepted_release_truth(framing_204), label
        wrong_module = surface.replace("python/tests/test_release_lane.py is 208495 bytes", "python/tests/test_version.py is 208495 bytes")
        assert wrong_module != surface and not accepted_release_truth(wrong_module), label
        auto_bump_tag = surface.replace("it never merges that pull request or creates a tag", "it may merge that pull request and create the tag")
        assert auto_bump_tag != surface and not accepted_release_truth(auto_bump_tag), label
        historical_final = surface.replace("Earlier 475 and 504 counts are historical, not final.", "Earlier 475 and 504 counts are the final validation.")
        assert historical_final != surface and not accepted_release_truth(historical_final), label

    # Historical v0.12.0 surfaces preserve the dated PR #65 "no byte cap"
    # record verbatim, while live README.md documents current v0.13.0 size/
    # trailer caps, plaintext-HTTP Authorization refusal, and JSON RecursionError
    # handling.
    historical_body_cap_phrase = "Response bodies remain time-bounded with no byte cap."
    historical_v0120_surfaces = (
        "docs/progress.md",
        "CHANGELOG.md",
        "docs/roadmap.md",
        "docs/architecture/absorb-upstream-v4.9.5.md",
        "docs/plans/dsh-behavioral-parity-remediation.md",
    )
    for label in historical_v0120_surfaces:
        assert historical_body_cap_phrase.lower() in surfaces[label].lower(), label

    live_readme_required = (
        "response bodies are both time-bounded and size-bounded",
        "content-length values exceeding 16 mib (16,777,216 bytes) are rejected permanently during framing validation (including on non-2xx responses prior to status classification)",
        "2xx content-length, chunked, and close-delimited response bodies are capped at 16 mib (16,777,216 bytes) with at most 100 chunk trailers on chunked responses",
        "non-2xx responses with valid framing return an empty body without reading body bytes",
        "failing permanently with releaseerror without retry when exceeded",
        "sending an authorization header over plaintext http:// to non-loopback hosts is refused permanently with releaseerror",
        "deeply nested json triggering recursionerror in release-lane json parsing fails permanently with releaseerror",
    )

    def live_readme_hardening_truth(surface: str) -> bool:
        low = surface.lower()
        return (
            all(phrase in low for phrase in live_readme_required)
            and "no byte cap" not in low
        )

    live_readme = surfaces["README.md"]
    assert live_readme_hardening_truth(live_readme)
    assert "no byte cap" not in live_readme.lower()
    unbounded_body = live_readme.replace("16 MiB (16,777,216 bytes)", "no byte cap")
    assert unbounded_body != live_readme and not live_readme_hardening_truth(unbounded_body)
    weakened_trailers = live_readme.replace("at most 100 chunk trailers", "unbounded chunk trailers")
    assert weakened_trailers != live_readme and not live_readme_hardening_truth(weakened_trailers)
    plaintext_auth_allowed = live_readme.replace(
        "Sending an Authorization header over plaintext http:// to non-loopback hosts is refused permanently with ReleaseError",
        "Sending an Authorization header over plaintext http:// to non-loopback hosts is allowed",
    )
    assert plaintext_auth_allowed != live_readme and not live_readme_hardening_truth(plaintext_auth_allowed)
    retried_recursion = live_readme.replace(
        "triggering RecursionError in release-lane JSON parsing fails permanently with ReleaseError",
        "triggering RecursionError in release-lane JSON parsing is retried as transient",
    )
    assert retried_recursion != live_readme and not live_readme_hardening_truth(retried_recursion)
    restored_no_cap = live_readme + " " + historical_body_cap_phrase
    assert not live_readme_hardening_truth(restored_no_cap)

    # P2: job-level variable gating is distinct from the absence-gated publish
    # step. An enabled job still checks order, prepares, runs preflight/readback
    # and executes its other steps when the version is already present.
    publish_surfaces = {
        label: surfaces[label] for label in ("README.md", "docs/progress.md", "CHANGELOG.md")
    }

    def publish_job_truth(surface: str) -> bool:
        low = surface.lower()
        return (
            "gated at job level only by" in low
            and "pypi_publish" in low
            and "npm_publish" in low
            and "only the actual" in low
            and "publish step is gated on" in low
            and ("version absent" in low or "state as absent" in low)
            and "preflight" in low
            and ("already present" in low or "already has the version" in low)
            and ("still run" in low or "still runs" in low)
        )

    for label, surface in publish_surfaces.items():
        assert publish_job_truth(surface), label
        assert "run only when the version is absent" not in surface.lower(), label
        # Reintroducing the old conflation of job-level variable gating with
        # absence-gated publishing must fail the truth predicate.
        old_conflated = surface.replace(
            "gated at job level only by",
            "run only when the version is absent and repository variables gate",
            1,
        )
        assert old_conflated != surface and not publish_job_truth(old_conflated), label
        absent_only = surface.replace("only the actual", "every", 1)
        assert absent_only != surface and not publish_job_truth(absent_only), label
        gated_at_wrong_level = surface.replace("gated at job level only by", "gated at step level only by", 1)
        assert gated_at_wrong_level != surface and not publish_job_truth(gated_at_wrong_level), label

    # Release status cites a stable heading rather than a brittle line number.
    roadmap = surfaces["docs/roadmap.md"]
    assert roadmap.count("see the v0.11.1 section of CHANGELOG.md") == 2
    assert "CHANGELOG.md:3" not in roadmap
    plan = _plain(_page("docs/plans/dsh-behavioral-parity-remediation.md"))
    assert "CHANGELOG.md:3" not in plan
    changelog_lines = _page("CHANGELOG.md").splitlines()
    assert changelog_lines[2].startswith("## v0.13.2") and not changelog_lines[2].startswith("## v0.13.1")
    v0130_idx = next(i for i, line in enumerate(changelog_lines) if line.startswith("## v0.13.0"))
    v0124_idx = next(i for i, line in enumerate(changelog_lines) if line.startswith("## v0.12.4"))
    v0130_section = _plain("\n".join(changelog_lines[v0130_idx:v0124_idx])).lower()
    for token in (
        "http.client.httpresponse.begin()",
        "16 mib (16,777,216 bytes, max_http_response_bytes)",
        "100 chunk-trailer cap (_max_http_chunk_trailers)",
        "refuses sending authorization over plaintext http:// to non-loopback hosts",
        "deeply nested json recursionerror to permanent releaseerror",
    ):
        assert token in v0130_section, token
    assert any(line.startswith("## v0.13.1") for line in changelog_lines)
    assert any(line.startswith("## v0.12.4") for line in changelog_lines)
    assert any(line.startswith("## v0.12.3") for line in changelog_lines)
    assert any(line.startswith("## v0.12.2") for line in changelog_lines)
    assert any(line.startswith("## v0.12.1") for line in changelog_lines)
    assert any(line.startswith("## v0.12.0") for line in changelog_lines)
    assert any(line.startswith("## v0.11.1") for line in changelog_lines)
