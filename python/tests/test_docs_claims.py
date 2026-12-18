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

import json
import re
from pathlib import Path
from typing import Iterable

import pytest

from pact_harness import paths
from pact_harness.adapters.registry import get_adapter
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

# --- A29/A30 documentation-truth bindings -----------------------------------
#
# Each check below has two halves: the shipped pages must carry the corrected
# wording, and a violated copy of that wording must be rejected by the same
# helper the page check uses. The negative controls are deliberate mutations of
# the current text, never edits to the files on disk.

_RELEASE_REQUIRED = (
    "The current released harness version is v0.11.1",
    "verified on PyPI",
    "npm publish job succeeded",
    "registry propagation was pending at close-out",
    "v0.11.1 npm availability is not claimed verified",
    "PACT v4.9.5",
    "not released and not verified as a release",
    "never be read as PACT v4.9.5 release parity",
)
_RELEASE_FORBIDDEN = (
    "pact v4.9.5 is released",
    "pact v4.9.5 was released",
    "pact v4.9.5 release parity is verified",
    "v4.9.5 is verified as a release",
    "v0.11.1 is verified on npm",
    "v0.11.1 npm availability is verified",
    "v0.11.1 is published on npm",
    "published on github, pypi and npm",
)


def _release_truth_violations(text: str) -> list[str]:
    """Return the release-truth claims a README copy breaks."""
    flat = _plain(text).replace("**", "")
    problems = [f"missing: {claim!r}" for claim in _RELEASE_REQUIRED if claim not in flat]
    lowered = flat.lower()
    problems.extend(
        f"forbidden release overclaim: {claim!r}"
        for claim in _RELEASE_FORBIDDEN
        if claim in lowered
    )
    return problems


def test_t01_t05_t08_release_truth_and_pending_npm_are_not_overclaimed() -> None:
    roadmap = _page("docs/roadmap.md")
    assert "Pinned PACT plugin: v4.9.5" in _plain(roadmap)
    assert "absorbed but **not released and not verified as a release**" in roadmap
    assert "PyPI verified" in roadmap
    assert "registry propagation pending at close-out" in roadmap
    assert "not claimed verified" in roadmap
    assert "PACT v4.9.5 is pinned/absorbed but not released" in roadmap
    readme = _page("README.md")
    assert _release_truth_violations(readme) == []
    # The release mapping is historical and must not be edited to make an
    # unreleased pin look released.
    assert RELEASED_PIN_VERSIONS == {
        "4.8.42": "v0.6.2",
        "4.9.1": "v0.8.0",
        "4.9.4": "v0.10.1",
    }
    # Negative controls: parity inflation and pending-npm-as-verified.
    parity = readme + "\nPACT v4.9.5 is released and verified as a release.\n"
    assert any("forbidden release overclaim" in item for item in _release_truth_violations(parity))
    npm = readme + "\nv0.11.1 is verified on npm.\n"
    assert any("forbidden release overclaim" in item for item in _release_truth_violations(npm))
    missing = readme.replace("not released and not verified as a release", "released")
    assert any("missing" in item for item in _release_truth_violations(missing))


def _latency_scope_violations(text: str) -> list[str]:
    """Return why a latency page copy fails to label its historical scope."""
    flat = _plain(text).replace("**", "")
    required = (
        "Hook latency, measured (historical PACT v4.8.36, 2026-12-03)",
        "PACT v4.8.36 on 2026-12-03",
        "not current PACT v4.9.5 or DSH runtime latency",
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
        "# Hook latency, measured: current PACT v4.9.5 DSH runtime latency",
    ).replace("PACT v4.8.36 on 2026-12-03", "today's runtime")
    assert _latency_scope_violations(mutated)
    plain_readme = _plain(_normalise(_page("README.md"))).replace("**", "")
    assert "Latency (historical measurement)" in plain_readme
    assert "PACT v4.8.36 on 2026-12-03" in plain_readme
    mutated_readme = (plain_readme
        .replace("Latency (historical measurement)", "Latency (current runtime)")
        .replace("PACT v4.8.36 on 2026-12-03", "PACT v4.9.5 today"))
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
    from pact_harness.runtime.registry import HookRegistry

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PACT_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh"))
    for marker in ("PACT_ADAPTER", "DSH_SESSION_ID", "DSH_PROFILE", "CLAUDE_PLUGIN_ROOT", "CLAUDE_CONFIG_DIR"):
        monkeypatch.delenv(marker, raising=False)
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
    """Round 15 hardens owned receipt cleanup truth; R14 remains superseded history."""
    root = harness_root()
    readme = _normalise(_plain(_page("README.md")))
    dsh = _normalise(_plain(_page("docs/platforms/dsh.md")))
    plan = _normalise(_plain(_page("docs/plans/dsh-behavioral-parity-remediation.md")))
    gate = json.loads(_page("docs/conformance/gate-matrix.json"))
    claim_matrix = json.loads(_page("docs/conformance/claim-matrix.json"))
    rows = gate["rows"]

    def flat(value: str) -> str:
        return _normalise(_plain(value))

    def require(label: str, surface: str, claims: list[str]) -> None:
        absent = _missing(surface, claims)
        assert not absent, f"{label} is missing Round-15 truth: {absent}"

    merge_w = flat(rows[0]["witness"][0])
    merge_s = flat(rows[0]["sideEffects"][1])
    worktree = flat(rows[5]["witness"][2])
    d7_w = flat(rows[11]["witness"][0])
    d7_f05 = flat(rows[11]["promotion"]["blockedBy"][0])
    d7_b0 = flat(rows[12]["witness"][0])
    d7_b1 = flat(rows[12]["witness"][1])
    d08_w = flat(rows[12]["promotion"]["blockedBy"][0])
    d08_b = flat(rows[12]["promotion"]["blockedBy"][1])
    veto = flat(claim_matrix["capabilities"]["control.tool.veto"]["honestLimit"])
    turn = flat(claim_matrix["capabilities"]["control.turn.block"]["honestLimit"])
    stop = flat(claim_matrix["capabilities"]["event.agent.stop"]["honestLimit"])

    # ---- The plan is Revision 17; R15 is receipts/tooling only, R14 is history. ----
    assert plan.startswith("# DSH Behavioral Parity Remediation Plan (Revision 17)")
    assert "**Status:** Revision 17 is the controlling Round-15 truth reconciliation" in plan
    assert "## 26. Revision 17 Addendum — Round-15 receipt cleanup-interruption, strict snapshot-decoding and reserved cleanup-failure truth" in plan
    assert "## 25. Revision 16 Addendum — Round-14 identity-anchored non-reaping receipt supervision truth (historical; superseded by Revision 17 §26)" in plan
    assert "Revision 16 was the controlling Round-14 truth reconciliation" in plan
    assert "Revision 15 and Section 24 control" not in plan
    assert plan.count("Revision 17 and Section 26 control where any earlier summary conflicts.") == 3
    require("plan", plan, [
        "Revision 17 is the controlling Round-15 truth reconciliation and retains Revision 2 decisions and Revisions 3–16 accuracy corrections where not superseded here.",
        "Round 15 hardens owned receipts/evidence-core production tooling for interruption during owned-process timeout cleanup, strict UTF-8 process-snapshot decoding and reserved cleanup-failure exit handling, while preserving identity-anchored non-reaping process-group supervision.",
        "It adds no installed-host adapter or runtime behavior, runtime predicate or arm, and it does not patch or replace the externally supplied installed 0.3.0-rc.4 host.",
        "Round 14 changed owned receipt tooling to identity-anchored, non-reaping process-group supervision; that receipts-only hardening remains historical and landed, with no installed-host adapter or runtime behavior change.",
        "Round 13 changed only owned evidence-test fixture startup readiness and wall-clock tolerances, together with docs-truth reconciliation; that test-only robustness correction remains historical and added no product, receipts/runtime-production or behavior change.",
        "Receipt command cleanup is identity-anchored, non-reaping supervision of the fresh owned session/process group.",
        "Its leader is anchored only while unreaped (live or zombie) by C-locale ps evidence pid == pgid == leader plus the leader start token.",
        "Root exit is observed with os.waitid(WEXITED|WNOHANG|WNOWAIT) without reaping.",
        "A normal or timeout cleanup termination and final leader reaping are shielded against interruption and retried only against their fixed absolute deadlines, never resetting those deadlines.",
        "Repeated interruption that exhausts the bound before termination is delivered or before reaping is verified fails closed with ProcessCleanupError and owned_group_verified: false, chained from the first interruption; cleanup is never reported as ordinary success.",
        "Even when the owned group was positively verified drained, an interruption during that cleanup still raises ProcessCleanupError with owned_group_verified: true rather than claiming success.",
        "If interruption occurs while waiting for an owned command, the supervisor still performs the bounded cleanup and reaping; when cleanup completes without interruption and the leader has been reaped it re-raises the original exception, which may be a BaseException.",
        "A cleanup failure or cleanup interruption instead raises ProcessCleanupError chained from the interruption.",
        "Interruption during ownership capture refuses the unproven anchor and raises ProcessCleanupError.",
        "Reader joins after cleanup are also bounded; a reader join that cannot complete because of interruption raises ProcessCleanupError even if the anchored group was verified drained.",
        "Internal retry bounds are implementation limits, not public timing guarantees or a claim of universal signal immunity.",
        "Captured process-table output is decoded as strict UTF-8.",
        "Unavailable, malformed, duplicated, non-numeric, empty or invalid-UTF-8 snapshot output, an unreaped anchor that cannot be positively matched, or a reaped/mismatched leader fails closed without numeric signalling and maps to the dedicated cleanup-failure result.",
        "A PermissionError while signalling a racing group triggers an immediate fresh anchored snapshot; only positive proof that the leader is exited or a zombie with no live non-zombie same-group members permits drained success.",
        "Other signal OSError values fail closed as ProcessCleanupError.",
        "The embedded probe runner catches cleanup failure and emits structured JSON including processCleanupFailed: true with exit code 86.",
        "Exit code 86 is reserved for this cleanup-failure reporting: a child that itself exits 86, on a normal or timed-out path, is reported as cleanup failure through ProcessCleanupError, never as ordinary success or an ordinary timeout.",
        "Producers preserve scratch and do not mask that reserved result; the embedded runner also reports JSON exit 86 on parent SIGTERM cleanup failure.",
        "timeout diagnostics remain best-effort snapshots taken before cleanup and may omit tail bytes or late writes, so they are not a complete capture guarantee.",
        "Only commands invoked through the owned supervisor receive this protection; metadata helpers using direct subprocess calls do not.",
        "Detached setsid/start_new_session descendants remain outside observation and cleanup, and a detached pipe holder still surfaces OwnedProcessTimeout, not false success.",
        "The disclosed metadata remains processGroupSupervised: true, processGroupAnchoring: identity_anchored_non_reaping_unreaped_leader and processGroupScope for the verified fresh owned group only, with no broader process-tree guarantee or processTreeSupervised claim.",
        "For Round 15, the evidence-core owner reported the owned evidence suite candidate at 63 passed in 86.67 seconds with one third-party warning, and the lead reported an isolated regression run at 19 passed, 44 deselected, in 17.62 seconds with one third-party warning.",
        "These are dated, scoped development observations only, not a fresh complete official evidence result, not receipt predicates and not stable documentation counts.",
        "The earlier Round-14 evidence-core owner report was 43 passed in 121.80 seconds (wall 122.85 seconds) with one third-party warning and targeted ownership tests passing three CPU-saturation stress runs; it is retained only as a dated observation of that historical candidate.",
        "No fresh complete passing Round-15 runtime-witness count is asserted here and no dated observation is official evidence or supplies eligibility.",
        "F-TR-01 remains controlling governance truth: promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts.",
        "The generic evidence audit validates receipt, schema, manifest, inventory, archive and closure structure only; it never reads gate-matrix.json or checks per-receipt gate coverage or promotion eligibility.",
        "Audit success says nothing about whether eligible: true is justified.",
        "The matrix row keeps its actual enforce/proven mode, and its human-maintained static eligible: true declaration is justified only when the final official emitted-and-audited Round-15 EV-RUNTIME-F01-ARMS schemaVersion 2 receipt establishes comparison.result: match, all 801 emitted predicates true, the full 27-arm matrix matched pinned-hook expectations and binding to the exact frozen Round-15 source tree.",
        "Actual measured counts are only those in the final emitted and audited Round-15 receipts, never anticipated counts, a prior generation or a dated candidate observation.",
        "The deterministic evidence contract is unchanged at 68 owned receipts (63 fresh-equivalent and five fresh L8, with 67 matches and the one honest bounded divergence EV-L8-016, raw exit 1 untouched) plus seven additive boundary receipts, 75 total, zero schema errors",
        "Round-14 official receipts and receipts from Round 13, Round 12 and all earlier generations are superseded historical evidence and never supply current eligibility.",
        "Round 15 changes only receipt process-group cleanup interruption handling, strict process-snapshot decoding and reserved cleanup-failure exit handling in owned evidence tooling; it adds no installed-host adapter or runtime behavior, runtime predicate or arm, and leaves the 27-arm/801-predicate F01 and 209-predicate D7 contracts unchanged.",
        "The excluded claims sidecar, when separately authorized after final freeze and emission, is only a supplementary Round-15 witness/provenance snapshot under plan revision 17 and audit run final-round15- plus the first eight live source-fingerprint characters; it is never evidence, an oracle or source truth.",
        "Dynamic tests derive the live fingerprint and read actual emitted receipts, never hardcode a prospective commit, fingerprint or artifact hash, and freshness failures are never suppressed.",
    ])
    # Numeric internal retry bounds are implementation details, not public timing promises.
    assert "not public timing guarantees" in plan
    assert "Revision 17 is the controlling Round-15 truth reconciliation" in plan[plan.find("## 26."):]

    # ---- README: current Round-15 proof is conditional; R14 is superseded. ----
    require("README", readme, [
        "Current proof is the final official Round-15 EV-RUNTIME-F01-ARMS receipt only when emitted and audited on the exact frozen Round-15 source tree: schemaVersion 2, comparison.result: match, all 801 emitted predicates true and its full arm matrix of 27 unique arms matched pinned-hook expectations, bound to that source. Missing, stale, unaudited or mismatching evidence supplies no current proof.",
        "Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change.",
        "Round-14 adds identity-anchored non-reaping receipt process-group supervision corrections with no installed-host adapter or runtime behavior change.",
        "Round 15 changes receipt process-group cleanup interruption handling, strict process-snapshot decoding and reserved cleanup-failure exit handling in owned evidence tooling; it retains the identity-anchored non-reaping supervision, adds no installed-host adapter or runtime behavior, no runtime predicate or arm, and leaves that 27-arm/801-predicate contract unchanged.",
        "The Round-14 official, the Round-13 official, the Round-12 official, the Round-11 official, the Round-10 official, the Round-9 official, the Round-8 official, the Round-7 official, the Round-6 official, the Round-5 staged (never official), Round-4 official, Round-3 official, Round-2, Round-1 rc.3 and flat-only receipts are superseded historical evidence and cannot retain eligibility.",
        "Round-9 added two hook-facing projections, retained through Round-15, while leaving native/model-facing values untouched.",
        "Its human-maintained static eligible: true declaration is justified only when the final official emitted and audited Round-15 EV-RUNTIME-F01-ARMS receipt establishes schemaVersion 2, comparison.result: match, all 801 emitted predicates true, its full arm matrix of 27 unique arms matched and binding to the exact frozen Round-15 source tree.",
        "The stored declaration is static governance metadata, never a dynamically computed result; stale evidence leaves it unjustified without rewriting it.",
        "Promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts.",
        "The generic evidence audit validates receipt, schema, manifest, inventory, archive and closure structure only; it never reads gate-matrix.json or checks per-receipt gate coverage or promotion eligibility.",
        "gates.py checks static parity/blocker consistency only, not measured evidence coverage.",
        "Audit success therefore says nothing about whether eligible: true is justified; missing, stale, unaudited or mismatching evidence supplies no current proof and cannot justify eligible: true, and stale evidence never rewrites live gate behavior.",
        "The earlier Round-14 receipt-supervision hardening had a dated evidence-core owner report of the owned evidence module at 43 passed in 121.80 seconds (wall 122.85 seconds) with one third-party warning, and targeted ownership tests passing across three CPU-stress runs.",
        "For Round-15 receipt cleanup-interruption, strict snapshot-decoding and reserved cleanup-failure hardening, the evidence-core owner reported the owned evidence suite candidate at 63 passed in 86.67 seconds with one third-party warning, and the lead reported an isolated regression run at 19 passed, 44 deselected, in 17.62 seconds with one third-party warning.",
        "These are dated, scoped development observations only; neither those owner reports nor the earlier candidate observations are official evidence or receipt predicates.",
        "Process cleanup claims are scoped to what is actually owned or verified.",
        "Round-15 hardens interruption handling during owned-process timeout cleanup while preserving that same identity-anchored ownership boundary.",
        "Cleanup termination and final leader reaping are shielded, retry interruption-bounded and fail closed with ProcessCleanupError and an unverified status if the fixed deadline expires or interruption prevents proof; cleanup is never reported ordinary success.",
        "A verified drained group reached despite interruption also remains ProcessCleanupError rather than success.",
        "Interruption while waiting for an owned command normally still re-raises the original BaseException once cleanup and reaping complete without interruption; a cleanup failure instead raises ProcessCleanupError chained from that interruption.",
        "Process snapshots decode strictly as UTF-8 and fail closed without numeric signalling when unavailable, malformed, duplicated, non-numeric, invalid UTF-8 or mismatched.",
        "A PermissionError while sending to a racing group triggers an immediate fresh anchored snapshot; only proof of an exited or zombie leader with no live non-zombie same-group members permits drained success.",
        "Exit code 86 is reserved for embedded cleanup-failure reporting as structured JSON and is always ProcessCleanupError, even if the child exits 86 on a normal or timed-out path.",
        "Timeout diagnostics preserve best-effort pre-cleanup partial output, which may omit tail or late writes; this is not complete output capture or universal signal immunity.",
        "Receipts disclose processGroupSupervised: true, processGroupAnchoring: identity_anchored_non_reaping_unreaped_leader and processGroupScope for that verified fresh group only, with no broader process-tree guarantee.",
    ])
    assert "final official Round-14" not in readme
    assert "retained through Round-14" not in readme
    assert "audited Round-14 EV-RUNTIME-F01-ARMS" not in readme
    assert "frozen Round-14 source tree" not in readme
    assert "complete output capture guarantee is provided" not in readme
    assert "universal signal immunity is guaranteed" not in readme

    # ---- DSH manual + canonically generated table carry the same R15 contract. ----
    require("DSH", dsh, [
        "**Round-15 final evidence status.** Current official evidence is the final Round-15 evidence generation only when emitted and audited on the exact frozen Round-15 source tree.",
        "Current proof is the final official Round-15 EV-RUNTIME-F01-ARMS receipt only when emitted and audited on the exact frozen Round-15 source tree: schemaVersion 2, comparison.result: match, all 801 emitted predicates true and its full arm matrix of 27 unique arms matched pinned-hook expectations, bound to that source. Missing, stale, unaudited or mismatching evidence supplies no current proof.",
        "Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change.",
        "Round-14 adds identity-anchored non-reaping receipt process-group supervision corrections with no installed-host adapter or runtime behavior change.",
        "Round 15 changes receipt process-group cleanup interruption handling, strict process-snapshot decoding and reserved cleanup-failure exit handling in owned evidence tooling; it retains identity-anchored non-reaping supervision, adds no installed-host adapter or runtime behavior, no runtime predicate or arm to that 27-arm/801-predicate contract.",
        "The Round-14 official, the Round-13 official, the Round-12 official, the Round-11 official, the Round-10 official, the Round-9 official, Round-8 official, Round-7 official, Round-6 official, Round-5 staged (never official) and Round-4/older receipts are superseded historical evidence and cannot retain eligibility.",
        "The Round-9 task-result projection, retained through Round-15, keeps hook-facing TaskCreate truthful without shadowing TaskUpdate disk fallback.",
        "Its human-maintained static eligible: true declaration is justified only when the final official emitted-and-audited Round-15 EV-RUNTIME-F01-ARMS receipt establishes schemaVersion 2, comparison.result: match, all 801 emitted predicates true, the full 27-arm matrix matched and binding to the exact frozen Round-15 source tree.",
        "The stored declaration is static governance metadata, never a dynamically computed result; stale evidence leaves it unjustified without rewriting it.",
        "Promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts.",
        "The generic evidence audit validates receipt, schema, manifest, inventory, archive and closure structure only; it never reads gate-matrix.json or checks per-receipt gate coverage or promotion eligibility.",
        "Audit success therefore says nothing about whether eligible: true is justified; missing, stale, unaudited or mismatching evidence supplies no current proof and cannot justify eligible: true.",
        "Round-14 receipt-supervision hardening had a dated evidence-core owner report of the owned evidence module at 43 passed in 121.80 seconds (wall 122.85 seconds) with one third-party warning, and targeted ownership tests passing across three CPU-stress runs.",
        "For Round-15 receipt cleanup-interruption, strict snapshot-decoding and reserved cleanup-failure hardening, the evidence-core owner reported the owned evidence suite candidate at 63 passed in 86.67 seconds with one third-party warning, and the lead reported an isolated regression run at 19 passed, 44 deselected, in 17.62 seconds with one third-party warning, as dated, scoped development observations only; no fresh complete Round-15 passing count is claimed here and these owner reports are neither official evidence nor receipt predicates.",
        "Receipt command cleanup is identity-anchored non-reaping supervision of the fresh owned session/process group.",
        "Round-15 hardens interruption handling during owned-process timeout cleanup while preserving the same identity-anchored ownership boundary.",
        "Cleanup termination and final leader reaping are shielded, retry interruption-bounded and fail closed with ProcessCleanupError and an unverified status if the fixed deadline expires or interruption prevents proof; cleanup is never reported ordinary success.",
        "A verified drained group reached despite interruption also remains ProcessCleanupError rather than success.",
        "Interruption while waiting for an owned command normally still re-raises the original BaseException once cleanup and reaping complete without interruption; a cleanup failure instead raises ProcessCleanupError chained from that interruption.",
        "Process snapshots decode strictly as UTF-8 and fail closed without numeric signalling when unavailable, malformed, duplicated, non-numeric, invalid UTF-8 or mismatched.",
        "A PermissionError while sending to a racing group triggers an immediate fresh anchored snapshot; only proof of an exited or zombie leader with no live non-zombie same-group members permits drained success.",
        "Exit code 86 is reserved for embedded cleanup-failure reporting as structured JSON and is always ProcessCleanupError, even if the child exits 86 on a normal or timed-out path.",
        "Timeout diagnostics preserve best-effort pre-cleanup partial output, which may omit tail or late writes; this is not complete output capture or universal signal immunity.",
        "Receipts disclose processGroupSupervised:true, processGroupAnchoring:identity_anchored_non_reaping_unreaped_leader and processGroupScope for that verified fresh group only, with no broader process-tree guarantee.",
        "The excluded claims sidecar is a supplementary Round-15 witness/provenance snapshot bound to the final official emitted-and-audited Round-15 generation when current, under plan revision 17 with audit run name final-round15- plus the first eight hexadecimal characters of the current frozen source fingerprint",
        "**Round-5 hardening and process boundaries (scoped through Round-15).**",
    ])
    assert "final official Round-14" not in dsh
    assert "plan revision 16" not in dsh
    assert "final-round14-" not in dsh
    assert "complete output capture guarantee is provided" not in dsh
    assert "universal signal immunity is guaranteed" not in dsh

    # ---- Matrix evidence honesty: current conditional proofs are Round 15 only. ----
    new15 = "Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change;"
    old14 = "Round-14 adds identity-anchored non-reaping receipt process-group supervision corrections with no installed-host adapter or runtime behavior change;"
    fields = [merge_w, merge_s, worktree, d7_w, d7_f05, d7_b0, d7_b1, d08_w, d08_b, veto, turn, stop]
    for label, field in zip(["merge_w", "merge_s", "worktree", "d7_w", "d7_f05", "d7_b0", "d7_b1", "d08_w", "d08_b", "veto", "turn", "stop"], fields):
        assert new15 in field, f"{label} lacks Round-15 invalidation"
        assert old14 in field, f"{label} lost historical Round-14 invalidation"
        assert "Round-14 official" in field, f"{label} lacks historical supersession list"
        assert "final official Round-14" not in field, f"{label} still claims current Round-14 proof"
        assert "final-round13-" not in field and "plan revision 15" not in field

    require("merge_guard_pre witness", merge_w, [
        "its human-maintained static eligible:true declaration is justified only when the final official emitted-and-audited Round-15 EV-RUNTIME-F01-ARMS receipt establishes that condition: schemaVersion 2, comparison.result: match, every emitted predicate true, the full arm matrix of 27 unique arms matched, and binding to the exact frozen Round-15 source tree.",
        "The declaration is static governance metadata, never a dynamically computed result; stale evidence leaves it unjustified without rewriting it.",
        "Round-15 hardens interruption handling during owned-process timeout cleanup while preserving the same identity-anchored ownership boundary.",
        "Exit code 86 is reserved for embedded cleanup-failure reporting as structured JSON and is always ProcessCleanupError, even if the child exits 86 on a normal or timed-out path.",
        "this is not complete output capture or universal signal immunity.",
        "The Round-14 official generation, the Round-13 official generation, the Round-12 official generation",
    ])
    require("merge_guard_pre side effect", merge_s, [
        "Only the final official emitted-and-audited Round-15 EV-RUNTIME-F01-ARMS receipt on the exact frozen Round-15 source tree with schemaVersion 2, comparison.result: match, all 801 emitted predicates true and all 27 unique arms matched and bound to that final source supplies current proof; missing, stale, unaudited or mismatching evidence supplies no current proof and cannot support eligible:true.",
        "Round-14 official, Round-13 official, Round-12 official, Round-11 official",
    ])
    require("worktree witness", worktree, [
        "the final official Round-15 boundary receipt is the only current receipt proof",
        "The Round-14 official generation, the Round-13 official generation, the Round-12 official generation",
    ])
    require("validate_handoff product scope witness", d7_w, [
        "The current boundary proof condition is the final official Round-15 boundary receipt",
        "This external product-scope limit remains shadow, blocked and ineligible regardless of matching evidence.",
    ])
    require("validate_handoff blocked F05", d7_f05, [
        "P4 product-scope external limit: current boundary evidence is the final official Round-15 EV-BOUND-D08",
        "all 11 emitted predicates true and bound to the exact frozen Round-15 source",
    ])
    require("acceptance_stall runtime witness", d7_b0, [
        "Current deterministic evidence is the final official Round-15 runtime receipt",
        "This gate stays shadow, parity blocked and ineligible even when the receipt matches, because the external host limit below is independent of evidence freshness.",
    ])
    require("acceptance_stall F05 blocked", d7_b1, [
        "Current boundary evidence is the final official Round-15 boundary receipt",
        "for EXT-F05 only when emitted and audited on the exact frozen Round-15 source tree",
    ])
    require("acceptance_stall F05 host witness", d08_w, [
        "P4 / EXT-F05 external host limit: current boundary evidence is the final official Round-15 EV-BOUND-F05",
        "stays shadow, parity blocked and ineligible, never a claim of host-managed graceful termination",
    ])
    require("acceptance_stall D7 proof", d08_b, [
        "Current deterministic runtime evidence is the final official Round-15 EV-RUNTIME-D7-CALLS",
        "all 209 emitted predicates true and bound to that final source",
    ])
    require("tool veto", veto, [
        "Only the final official emitted-and-audited Round-15 EV-RUNTIME-F01-ARMS receipt on the exact frozen Round-15 source tree establishes the current condition: schemaVersion 2, comparison.result: match, all 801 emitted predicates true and its full arm matrix of 27 unique arms matched pinned-hook expectations, bound to that final source.",
        "Promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts.",
        "Audit success therefore says nothing about whether eligible:true is justified;",
        "Round-15 hardens interruption handling during owned-process timeout cleanup while preserving the same identity-anchored ownership boundary.",
        "retained through Round-15",
    ])
    require("turn block", turn, [
        "Current deterministic runtime evidence is the final official Round-15 EV-RUNTIME-D7-CALLS only when emitted and audited on the exact frozen Round-15 source tree: schemaVersion 2, comparison.result: match, all 209 emitted predicates true and bound to that final source; missing, stale, unaudited or mismatching evidence supplies no current proof.",
        "The EXT-F05 external limit remains closed_documented_external_limit; current boundary evidence is the final official Round-15 EV-BOUND-F05",
    ])
    require("agent stop", stop, [
        "Current boundary evidence for the separate product-scope external limit is the final official Round-15 EV-BOUND-D08",
        "it stays shadow, blocked and ineligible and is not promoted by evidence.",
    ])

    # ---- Negative controls: mutating asserted truth must make the binding fail. ----
    eligibility = "Promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts."
    eligibility_bad = "Promotion eligibility is verified by the evidence audit and tests."
    for label, surface in [("README", readme), ("DSH", dsh), ("veto", veto)]:
        assert eligibility in surface, label
        mutated = surface.replace(eligibility, eligibility_bad)
        assert eligibility_bad in mutated and eligibility not in mutated, label
        assert _missing(mutated, [eligibility]), f"{label} negative control was not detected"

    plan_bad = "Promotion eligibility is computed by the generic evidence audit that also checks gate-matrix.json and grants eligibility."
    assert "F-TR-01 remains controlling governance truth: promotion eligibility is a human-maintained static declaration in the governance matrix" in plan
    mutated_plan = plan.replace(
        "F-TR-01 remains controlling governance truth: promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts.",
        plan_bad,
    )
    assert plan_bad in mutated_plan and plan_bad not in plan
    assert _missing(mutated_plan, ["F-TR-01 remains controlling governance truth: promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts."])

    immunity_truth = "this is not complete output capture or universal signal immunity."
    immunity_bad = "this is a complete output capture guarantee and full universal signal immunity."
    for label, surface in [("README", readme), ("DSH", dsh), ("merge witness", merge_w), ("veto", veto)]:
        assert immunity_truth in surface, label
        mutated = surface.replace(immunity_truth, immunity_bad)
        assert immunity_bad in mutated and immunity_truth not in mutated, label
        assert _missing(mutated, [immunity_truth]), f"{label} immunity negative control was not detected"

    exit86_truth = "Exit code 86 is reserved for embedded cleanup-failure reporting as structured JSON and is always ProcessCleanupError, even if the child exits 86 on a normal or timed-out path."
    exit86_bad = "Exit code 86 is ordinary success, even if the child exits 86 on a normal or timed-out path."
    for label, surface in [("README", readme), ("DSH", dsh)]:
        assert exit86_truth in surface, label
        mutated = surface.replace(exit86_truth, exit86_bad)
        assert exit86_bad in mutated and exit86_truth not in mutated, label
        assert _missing(mutated, [exit86_truth]), f"{label} exit-86 negative control was not detected"

    current_r14 = "final official emitted and audited Round-14 EV-RUNTIME-F01-ARMS"
    stale_readme = readme.replace(
        "final official emitted and audited Round-15 EV-RUNTIME-F01-ARMS",
        current_r14,
    )
    assert current_r14 in stale_readme
    assert "final official emitted and audited Round-14 EV-RUNTIME-F01-ARMS" in stale_readme
    assert _missing(readme, ["audited Round-15 EV-RUNTIME-F01-ARMS"]) == []
    assert _missing(stale_readme, ["audited Round-15 EV-RUNTIME-F01-ARMS"])
