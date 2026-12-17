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
    """Round-6 truth: rc.4 external host re-baseline, conditional promotion, landed Round-5 protections and honest external limits."""
    root = harness_root()
    plan = _page("docs/plans/dsh-behavioral-parity-remediation.md")
    readme = _page("README.md")
    page = _page("docs/platforms/dsh.md")
    flat_plan, flat_readme, flat_page = _normalise(plan), _normalise(readme), _normalise(page)
    assert plan.startswith("# DSH Behavioral Parity Remediation Plan (Revision 8)")
    plan_required = (
        "strict verified installed foreground success DTO",
        "decoder sanitization reserves its visible marker within that budget",
        "leaving reasons up to 1952 code points unchanged",
        "Authored provenance comes from the raw payload",
        "construction and decode reject a second stop",
        "An invalid response is discarded as a whole: no embedded deny, ask, block, steer, inject, notify, compact, hook_error or turn_stop acts.",
        "ENVELOPE_REJECTED: the harness returned an invalid protocol",
        "serviceOf(derivedCtx,'forge')",
        "clear the cache only if it still holds that exact rejected promise",
        "A resumed session that writes a later session_start after an earlier session_end is live and preserved while its PID is alive",
        "it is not race-free recovery",
        "baseline count/state are recomputed from the final merged document with pinned-parser parity",
        "conflicting_native_fields",
        "live installed-host jobs and live LLM steering remain UNOBSERVED",
        "canonicalizeLockTarget",
        "cross-slug discovery",
        "STATE_PATH_UNSAFE",
        "EXIT_PROBLEM",
        "Honest L8 fresh-equivalent divergence",
        "not an all-68-match ledger",
        "The raw frozen recorder output is retained untouched",
        "real_read_only_worktree",
        # Revision 8 controlling Round-6 truth.
        "Revision 8 is the controlling Round-6 external installed-host re-baseline and retains Revision 2 decisions and Revisions 3–7 accuracy corrections where not superseded here.",
        "The installed DSH executable was replaced externally from `0.3.0-rc.3` to `0.3.0-rc.4` during verification; this worktree did not update or patch the host, and rc.3 is no longer the installed host.",
        "Round-5 descriptor-only argument admission and installed-result protection, owned-process cleanup, progress-aware runtime supervision, evidence scratch containment and project-memory reclaim-guard safety remain landed behavior from Revision 7.",
        "The external re-baseline superseded the Round-5 staged generation; no final Round-5 generation is current official evidence.",
        "Current proof exists only as the final Round-6 generation emitted and audited on the exact frozen Round-6 source tree.",
        "records `eligible: true` only when the final official Round-6 `EV-RUNTIME-F01-ARMS` schemaVersion 2 receipt is emitted and audited on that exact source with `comparison.result: match`, all 801 emitted predicates true and the full 27-arm matrix matched; missing, stale, unaudited or mismatching evidence rolls eligibility back.",
        "D7, D8 and `worktree_guard` remain shadow/blocked/ineligible for external or separate unproven host facts.",
        "Round-6 changes no software behavior contract.",
        "Revision 8 controls where any earlier summary conflicts.",
        "A promoted result is a bash/pwsh tool-output kind, not a `terminal_send` result or a `JobStatus`",
        "only the final emitted and audited receipt supplies current measured values.",
        "The Round-5 staged generation is superseded and was never current official evidence; Round-4 official and all earlier receipts, manifests, audits, dispositions, provenance, bindings and sidecar snapshots remain superseded historical evidence and cannot retain eligibility.",
        "The excluded claims sidecar is only a supplementary Round-6 witness/provenance snapshot bound to the final audited emission (audit run name `final-round6-` followed by the first eight hexadecimal characters of the final source fingerprint, plan revision 8); it is never evidence, an oracle or a source of truth.",
        # Historical Revision 7 contract remains explicitly retained under §16.
        "## 16. Revision 7 Addendum — Round-5 hardening truth and conditional evidence gate (historical; superseded by §17)",
        "Those behavior contracts remain landed, and those changes invalidated Round-4 official and all earlier receipts, manifests, audits, dispositions, provenance, bindings and sidecar snapshots.",
        "Round-5 conditional evidence statements in this section are retained only as the historical Revision 7 contract and supply no current proof.",
        "Missing, stale, unaudited or mismatching evidence is not proof and is never promoted.",
        "Revision 6 records the historical Round-4 accuracy correction.",
        "This Round-3 historical paragraph originally recorded",
    )
    assert _missing(plan, plan_required) == [], _missing(plan, plan_required)
    for stale in ("seven uncertain terminal controls", "authoritative-result", "never a live-host oracle", "uses a static parser snapshot only", "Fresh final Round-4", "pending emission and audit", "prospective", "pre-emission freshness", "excluded claims sidecar remains", "until rebound after this final emission", "whose final binding is applied by rebind", "sidecar is rebound only after", "is finally promoted `eligible: true`", "The final official Round-4 evidence has been emitted and audited"):
        assert stale not in flat_plan, stale
    assert _missing(plan.replace("not a live git worktree", "the same as a live git worktree"), ["not a live git worktree"]) != []
    assert _missing(plan.replace("Missing, stale, unaudited or mismatching evidence is not proof and is never promoted.", "Missing evidence may keep old eligibility."), ["Missing, stale, unaudited or mismatching evidence is not proof and is never promoted."]) != []

    readme_required = (
        "nested DTO", "{text, truncated}", "interrupted: false",
        "either boolean value", "not an interruption signal",
        "Only a strict verified installed foreground success DTO",
        "the native result stays untouched",
        "Its actual default runtime mode is enforced and the adapter lifecycle behavior is proven by landed tests.",
        "Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts and bindings.",
        "Current proof is the final official Round-6 `EV-RUNTIME-F01-ARMS` receipt only when emitted and audited on the exact frozen Round-6 source tree: schemaVersion 2, `comparison.result: match`, all 801 emitted predicates true and its full arm matrix of 27 unique arms matched pinned-hook expectations, bound to that source.",
        "The installed DSH executable was externally re-baselined from `rc.3` to `rc.4` during verification; this worktree did not patch the host, and the re-baseline superseded the Round-5 staged generation, which is not current official evidence.",
        "The installed-host re-baseline audit confirmed the rc.4 foreground terminal result uses the closed five-key schema with default `submit: true`",
        "A promoted result is a bash/pwsh tool-output kind, not a `terminal_send` result or a `JobStatus`.",
        "These deterministic fixtures validate installed-shaped contracts; they do not exercise in-process input schemas or a complete Bash argument matrix.",
        "Missing, stale, unaudited or mismatching evidence supplies no current proof.",
        "The runtime-witness suite exercises 27 arms and 801 predicates: the affirmative installed terminal arm plus exactly seven uncertain terminal arms",
        "These are the deterministic measures a matching official receipt verifies.",
        "The Round-4 official, Round-3 official, Round-2, Round-1 `rc.3` and flat-only receipts are superseded historical evidence and cannot retain eligibility.",
        "The receipt runs the real adapter wire through the real `HarnessWorker` and pinned pre/post hooks against fresh-state synthetic DSH-shaped envelopes and covers the full arm matrix.",
        "A successful guarded merge retires the token immediately", "a typed non-interruption (`is_interrupt: false`) also retires",
        "The exactly seven uncertain terminal arms in the runtime-witness suite are: (a) exited with nonzero `exitCode: 1`; (b) still-running `inferred_idle`; (c) `waitReason: \"timeout\"` while running; (d) timeout with exited status `kind: \"exited\"` and `exitCode: 0` (non-`session_exit` waitReason); (e) exited with non-null signal `SIGTERM`; (f) explicit input `submit: false`; and (g) contradictory `waitReason: \"session_exit\"` with exited running status.",
        "Each uncertain arm carries a success-looking viewport and preserves the wrapped raw DTO and the active real token.",
        "Direct owned tests additionally cover broader negative shapes: present own `submit: undefined`, `null`, `0`, `1`, `\"true\"` or `false`, inherited or non-object submit; missing, extra or mistyped keys; non-plain or prototype records; nonzero or non-integer exit; non-null signal; wrong kind, waitReason or status; and non-string viewport or non-boolean truncated.",
        "These direct-test negatives also stay wrapped and keep the token active.",
        "Raw argument admission is descriptor-only plain JSON",
        "Custom-prototype or class instances, symbols, non-enumerable fields, accessors and proxy/exotic inputs fail closed without invoking getters or throwing.",
        "Malformed raw arguments normalize to `{}` and cannot impersonate an omitted terminal submit",
        "Result admission is likewise descriptor-only plain JSON for installed Bash and terminal DTOs",
        "never execute a getter, leaving the raw `{ value }` wrapper",
        "The `terminal_send` command projection and result retirement are separate contracts.",
        "Canonical Bash args always delete raw `command` and derive `tool_input.command` from the native string `text` alone, including `submit: false` and staged pending calls",
        "Result retirement requires the strict affirmative installed rc.4 foreground terminal DTO and an affirmative native input",
        "The native input must be a trustable original plain JSON record read descriptor-only from raw arguments, with own string `text` and either own `submit === true` or no own `submit` property at all (lookup yields `undefined`, so the installed default `true` submits)",
        "a present own `submit: undefined`, inherited value, `false`, any other value or untrusted accessor/proxy/exotic raw arguments is not affirmative.",
        "The raw native result and arguments stay untouched.",
        "The matrix row keeps its actual enforced/proven mode and records `eligible: true` only when that final official emitted and audited Round-6 receipt meets schemaVersion 2, every emitted predicate, the full 27-arm matrix and exact-source binding.",
        "Missing, stale, unaudited or mismatching evidence, or any schema, predicate or missing-arm mismatch, rolls eligibility back.",
        "Owned tests, local candidate counts or superseded receipts alone never supply that eligibility.",
        "legacy pinned-worker compatibility fixture", "`is_interrupt: false`", "real `HarnessWorker`", "rolls eligibility back",
        "reads the installed rc.4 `parsePatch` function from the ASAR read-only in memory, without extraction or writing, and executes that real installed parser by default over a deterministic generated corpus",
        "Two real-oracle lanes (measured read-only identity and admitted-single soundness)",
        "this is one-sided soundness coverage, not full installed-grammar parity",
        "When the ASAR is absent or unreadable, those two real-oracle lanes explicitly skip while a separate static observed snapshot/fixture test still runs without executing the installed parser.",
        "This is a real installed-parser differential oracle, not a live installed-host invocation, native tool execution or enforcement claim",
    )
    assert _missing(readme, readme_required) == [], _missing(readme, readme_required)
    for stale in ("seven uncertain terminal controls", "authoritative-result", "job/test-isolation", "not a live host oracle", "Fresh final Round-4", "pending emission and audit", "prospective", "eligibility is contingent", "remains pending fresh final", "The final official Round-4", "These are final measured facts from the official emitted receipt."):
        assert stale not in flat_readme, stale

    dsh_required = (
        "an alive PID with readable final `session_start` (including a resumed start after an older end) is live",
        "The trusted project root and document base are derived independently from `trustedCwd`, `projectDir` and the real on-disk `.git` layout",
        "a symlink or non-regular journal leaf, an unreadable or oversized journal, PID reuse or unresolved identity are unknown and preserved",
        "an existing target must be a real regular non-symlink file resolved through its physical path",
        "Alias and canonical spellings share one canonical lock key and exact stored-target comparison",
        "recovery is not race-free", "never carries forward a stale prior count or state", "Baseline pin",
        "pinned-parser parity", "bullet rows and fenced headings are not pins", "honest `no_markers`/`not_found`",
        "The adapter protocol boundary validates every harness response", "An invalid envelope contributes no directive at all",
        "bounded structured `ENVELOPE_REJECTED` warning", "at most one `turn_stop`",
        "up to 1952 code points pass unchanged", "never splitting an astral character", "Authored provenance comes from the raw payload",
        "PATCH_TRACKING_LIMITED (`", "adapter fail-closed boundary, not hook-side multi-file tracking",
        "Under shadow or mode off the call may proceed with only that honest warning",
        # Round-6 final status and gate truth.
        "**Round-6 final evidence status.** Current official evidence is the final Round-6 evidence generation only when emitted and audited on the exact frozen Round-6 source tree.",
        "The installed DSH host was externally re-baselined from rc.3 to rc.4 during verification without a patch from this worktree; that re-baseline superseded the Round-5 staged generation, which was never emitted as current official evidence.",
        "Round-4 official and older receipts, manifests, audits, dispositions, provenance and bindings are superseded historical evidence invalidated by Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes, and cannot retain final eligibility.",
        "The superseded Round-5 staged generation likewise cannot retain eligibility.",
        "The deterministic generation contract is 68 owned receipts (63 fresh-equivalent and five fresh L8) plus seven additive boundary receipts, 75 in total, with zero schema errors: 74 comparisons `match` and one honest bounded divergence `EV-L8-016` (30 of 32 frozen recorder checks passed; only `create-aliases` and `update-claim-aliases-and-drops-unapplied` failed; raw exit 1 outputs remain untouched, never rewritten as all-match or used to upgrade frozen verdicts).",
        "The separate nested runtime-witness inventory contract records both `EV-RUNTIME-F01-ARMS` and `EV-RUNTIME-D7-CALLS` as `match` for that current final generation; only the emitted and audited receipt establishes the measured result.",
        "Dispositions close all four audit findings as `closed_verified_not_a_defect` with zero verdict changes; external-evidence provenance records `closed_documented_external_limit`, `frozen_unchanged: true`, nine old receipts and five affected rows with zero old verdicts upgraded.",
        "`merge_guard_pre` keeps its actual `enforce`/`proven` mode and records `eligible: true` only when the final official emitted and audited Round-6 `EV-RUNTIME-F01-ARMS` schemaVersion 2 receipt reports `comparison.result: match`, all 801 emitted predicates true and the full 27-arm matrix matched pinned-hook expectations, bound to the exact frozen Round-6 source tree.",
        "A matching receipt exercises the affirmative installed terminal arm plus exactly seven uncertain terminal arms, each carrying a success-looking viewport and preserving the wrapped raw DTO and active real token",
        "Missing, stale, unaudited or mismatching evidence, or any schema, predicate, missing arm or missing/stale binding mismatch, rolls eligibility back.",
        "External limits remain `closed_documented_external_limit`",
        "a matching final official Round-6 `EV-RUNTIME-D7-CALLS` receipt verifies all 209 predicates for deterministic calls 1–6 thresholds, bounded turn-stop guidance and shadow-never-steers behavior",
        "a matching final official Round-6 `EV-BOUND-F05` receipt verifies the external host limit of no graceful turn-end control channel; live host/model steering remains UNOBSERVED.",
        "a matching final official Round-6 `EV-BOUND-D08` receipt verifies all 11 predicates for the product-scope external limit with docs-only visibility and no runtime warning.",
        "A matching final official Round-6 `EV-BOUND-F04` receipt verifies all 32 predicates for controlled installed-shaped projections, real pinned-worker controls, mapped producer kinds, installed `stopping`→`running` and workflow/upstream/unknown negative controls; live host jobs and live LLM steering remain UNOBSERVED.",
        "A matching final official Round-6 `EV-BOUND-F07` receipt verifies all 25 predicates for the adapter's conservative canonical recognizer and fail-closed enforced limited-patch boundary; it covers the controlled synthetic adapter boundary only and does not upgrade `worktree_guard`, which stays shadow, blocked and ineligible for separate unproven hook-side host facts.",
        "Every Round-4 official or older receipt and the superseded Round-5 staged generation cannot retain eligibility.",
        "The excluded claims sidecar is a supplementary Round-6 witness/provenance snapshot bound to the final audited emission when current; it is never evidence, an oracle or a source of truth for the tracked matrices.",
        "Current boundary evidence is the final official Round-6 boundary receipt `EV-BOUND-D08` only when emitted and audited on the exact frozen Round-6 source tree: schemaVersion 2, `comparison.result: match`, all 11 emitted predicates true and bound to that source.",
        "hookFacingJobStatus(kind, status)", "installed `stopping`→`running`",
        "conservative canonical `Begin Patch` subset", "These conservative false negatives fail closed",
        "canonical shared `<stateRoot>/pact-sessions` container", "4096 total entries", "`LOCK_UNSAFE` before any artifacts",
        "strictExisting: true", "STATE_PATH_UNSAFE", "`pact serve` catches `PrivateDirError`", "EXIT_PROBLEM",
        "Existing same-uid path-based TOCTOU exposure remains a disclosed residual",
        # ASAR, operator preconditions and advisory isolation.
        "Installed rc.4 ASAR coverage in `adapters/dsh/test/apply_patch_oracle.test.js` is test-only.",
        "By default it reads the installed rc.4 `parsePatch` function from the ASAR read-only in memory, without extraction or writing, and executes that real installed parser over a deterministic generated corpus in two real-oracle lanes: measured read-only identity and admitted-single soundness.",
        "It is a real installed-parser differential oracle, not a live installed-host invocation, native tool execution or host-enforcement claim.",
        "When the ASAR is absent or unreadable, those two real-oracle lanes explicitly skip while a separate static observed snapshot/fixture test still runs without executing the installed parser.",
        "A configured socket parent and its existing ancestors are also operator-controlled preconditions",
        "hostile other UIDs cannot rename or replace",
        "Earlier existing ancestors are traversed without mode/ownership enforcement for root-owned platform alias compatibility",
        "advisory POSIX `flock` on the worktree directory inode shared by cooperating PACT callers",
        "shared for discovery/hashing, exclusive for the full staging run and cleanup",
        "with no lock artifact written into the tree",
        "advisory isolation, not universal filesystem snapshot atomicity: non-cooperating readers or writers can still observe the transient staging or change files during a run",
        "short socket-safe scratch `TMPDIR` roots under `/tmp` for the macOS `AF_UNIX` path limit",
        "that is a test-only constraint, not a production socket-path change",
        "scratch user/state/XDG roots", "vendored plugin root",
        "no inherited ambient `CLAUDE_CONFIG_DIR` for Node commands and Git config isolation",
    )
    assert _missing(page, dsh_required) == [], _missing(page, dsh_required)
    for stale in ("seven uncertain terminal controls", "authoritative-result", "static one-sided soundness snapshot", "never runs as a live-host oracle", "static installed parser snapshot", "Round-4 pre-freeze evidence status", "Fresh final Round-4 receipts have not yet", "pending emission and audit", "prospective", "excluded claims sidecar remains", "until rebound after this final emission", "whose final binding is applied by rebind", "sidecar is rebound only after", "Round-4 final evidence status", "The final official Round-4"):
        assert stale not in flat_page, stale
    # Bind prose to actual landed implementation/test owners, not to a label.
    assert "ENVELOPE_REJECTED" in (root / "adapters/dsh/index.js").read_text(encoding="utf-8")
    assert "PATCH_TRACKING_LIMITED" in (root / "adapters/dsh/index.js").read_text(encoding="utf-8")
    py_decoder = (root / "python/src/pact_harness/runtime/decode.py").read_text(encoding="utf-8")
    assert 'DIRECTIVE_TRUNCATION_MARKER = "[text truncated; showing first {bound} characters]"' in py_decoder
    assert "def _turn_stop_reason(value: Any, *, bound: int)" in py_decoder
    py_engine = (root / "python/src/pact_harness/engine.py").read_text(encoding="utf-8")
    assert "_authored_stop_reason" in py_engine
    directives = (root / "python/src/pact_harness/contract/directives.py").read_text(encoding="utf-8")
    assert "TURN_STOP_REASON_MAX_CHARS: int = 2000" in directives
    # Negative controls: conditional Round-6 truth and rollback statements are pinned, not accidental.
    wrong_readme = re.sub(r"either\s+boolean\s+value", "`truncated: true` forces the wrapped result", flat_readme, count=1)
    assert _missing(wrong_readme, ["either boolean value"]) != []
    wrong_readme = re.sub(r"all\s+801\s+emitted\s+predicates\s+true", "all emitted predicates true", flat_readme, count=1)
    assert _missing(wrong_readme, ["all 801 emitted predicates true"]) != []
    wrong_readme = re.sub(r"descriptor-only\s+plain\s+JSON", "best-effort JSON", flat_readme, count=1)
    assert _missing(wrong_readme, ["Raw argument admission is descriptor-only plain JSON"]) != []
    assert _missing(re.sub(r"rolls\s+eligibility\s+back", "leaves eligibility untouched", flat_readme, count=1), ["rolls eligibility back"]) != []
    assert _missing(re.sub(r"rolls\s+eligibility\s+back", "leaves eligibility untouched", flat_plan), ["rolls eligibility back"]) != []
    assert _missing(re.sub(r"rolls\s+eligibility\s+back", "leaves eligibility untouched", flat_page), ["rolls eligibility back"]) != []
    assert _missing(flat_page.replace("Round-6 final evidence status", "Round-5 final evidence status"), ["Round-6 final evidence status"]) != []
    assert _missing(flat_plan.replace("Revision 8 is the controlling Round-6 external installed-host re-baseline", "Revision 7 is the controlling Round-5 truth update"), ["Revision 8 is the controlling Round-6 external installed-host re-baseline"]) != []
    assert _missing(flat_plan.replace("Authored provenance comes from the raw payload", "Authored provenance guessed"), ["Authored provenance comes from the raw payload"]) != []
    assert _missing(flat_plan.replace("it is not race-free recovery", "recovery is race-free"), ["it is not race-free recovery"]) != []
    assert _missing(flat_page.replace("recovery is not race-free", "recovery is race-free"), ["recovery is not race-free"]) != []

    # Round-6 matrices: conditional promotion, rc.4 and honest external limits.
    gates = json.loads((root / "docs/conformance/gate-matrix.json").read_text(encoding="utf-8"))
    by_gate = {row["gate"]: row for row in gates["rows"]}
    merge = by_gate["merge_guard_pre"]
    assert (merge["mode"], merge["parity"], merge["promotion"]["eligible"], merge["promotion"]["blockedBy"]) == ("enforce", "proven", True, [])
    assert "truncation" not in json.dumps(merge, ensure_ascii=False).lower()
    assert "timedOut/aborted true" in merge["sideEffects"][1]
    assert "either boolean value" in " ".join(merge["witness"])
    assert merge["witness"][0].startswith("The Round-6 runtime contract and promotion condition records the row's actual enforced/proven mode and eligible:true only when the final official runtime receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/runtime-witnesses/receipts/EV-RUNTIME-F01-ARMS.json is emitted and audited on the exact frozen Round-6 source tree: schemaVersion 2, comparison.result: match, all 801 emitted predicates true and its full arm matrix of 27 unique arms matched pinned-hook expectations, bound to that final source. Missing, stale, unaudited or mismatching evidence rolls eligibility back.")
    for phrase in (
        "The runtime-witness suite exercises 27 arms and 801 predicates: the affirmative installed terminal arm plus exactly seven uncertain terminal arms",
        "these are the deterministic measures the official final receipt verifies",
        "Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts and bindings",
        "Round-4 official, Round-3 official, Round-2 final, flat-only and Round-1 rc.3 receipts are superseded historical evidence and cannot retain eligibility",
        "Raw-argument admission is descriptor-only plain JSON",
        "Malformed raw arguments normalize to {} and cannot impersonate an omitted terminal submit",
        "Result admission is likewise descriptor-only plain JSON for installed Bash and terminal DTOs",
        "never execute a getter, leaving the raw { value } wrapper",
        "The row keeps its actual enforced/proven mode and records eligible:true only under that final official emitted-and-audited Round-6 receipt condition",
        "Any schema, predicate, missing arm or missing/stale/unofficial binding mismatch rolls eligibility back.",
        "Owned tests, local candidate counts and any superseded receipts alone never supply that eligibility.",
        "The exactly seven uncertain terminal arms in the runtime-witness suite are:",
    ):
        assert phrase in merge["witness"][0], phrase
    assert "seven uncertain terminal controls" not in json.dumps(merge, ensure_ascii=False)
    effects = merge["sideEffects"][1]
    for phrase in (
        "only the strict affirmative installed rc.4 foreground terminal_send result with trustable original descriptor-only plain JSON input having own string text and own submit === true or no own submit property at all (the installed default submits) retires",
        "the exactly seven uncertain terminal arms — nonzero exitCode 1, still-running inferred_idle, timeout while running, timeout with exited status and exitCode 0 under a non-session_exit waitReason, exited with non-null signal SIGTERM, explicit submit:false, and contradictory session_exit with exited running status — plus broader non-affirmative results stay wrapped and keep it active",
        "Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts; the current proof condition is the final official Round-6 EV-RUNTIME-F01-ARMS receipt emitted and audited on the exact frozen Round-6 source tree with schemaVersion 2, comparison.result: match, all 801 emitted predicates true and all 27 unique arms matched and bound to that final source.",
        "The row keeps its actual enforced/proven mode and records eligible:true only when that final official audited receipt meets schemaVersion 2, every emitted predicate, the full 27-arm matrix and exact-source binding; missing, stale, unaudited or mismatching proof rolls eligibility back.",
    ):
        assert phrase in effects, phrase

    worktree = by_gate["worktree_guard"]
    assert (worktree["mode"], worktree["parity"], worktree["promotion"]["eligible"]) == ("shadow", "blocked", False)
    assert worktree["witness"][2].startswith("Round-5 F07 adapter fail-closed boundary (conservative canonical recognizer; installed-ASAR differential coverage is test-only; the final official Round-6 boundary receipt is the only current receipt proof), not pinned hook-side multi-file tracking:")
    for phrase in (
        "PATCH_TRACKING_LIMITED", "never pick the first target", "conflicting_native_fields",
        "admits raw arguments only through descriptor-only plain JSON validation. A non-array Object.prototype or null-prototype record must expose only own enumerable string-key data descriptors; accessors, custom prototypes/classes, symbols, non-enumerables and proxy/exotic records are rejected as limited without invoking getters or throwing.",
        "synthetic legacy {patch} fixture is never accepted as an installed DTO",
        "hostile dual-key bypass carrying both valid input and forged patch/file_path is denied before worker/ask/next",
        "deliberately conservative canonical Begin Patch subset", "not a claim to full installed grammar",
        "Test-only installed-ASAR coverage reads the installed rc.4 parsePatch function from the ASAR read-only in memory without extraction or writing",
        "this is one-sided soundness coverage, not full grammar parity",
        "This real installed-parser differential oracle is test-only, not a live installed-host invocation, native tool execution or enforcement claim",
        "The current boundary proof condition is the final official Round-6 real-worker boundary receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/receipts/EV-BOUND-F07.json emitted and audited on the exact frozen Round-6 source tree: schemaVersion 2, comparison.result: match, all 25 emitted predicates true and bound to that final source. Missing, stale, unaudited or mismatching evidence proves no current boundary.",
        "The receipt confirms the controlled synthetic conservative canonical installed rc.4 apply_patch boundary",
        "Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts; Round-4 official, Round-3 official and earlier Round-2 receipts are superseded historical evidence and cannot retain eligibility.",
        "worktree_guard remains shadow, blocked and ineligible for its separate unproven hook-side promotion facts.",
    ):
        assert phrase in worktree["witness"][2], phrase
    assert "shadow or off" in worktree["sideEffects"][0] and "still shadow, parity blocked, promotion ineligible" in worktree["sideEffects"][0]
    assert "separate boundary control" in worktree["promotion"]["blockedBy"][-1]
    assert "static-snapshot" not in json.dumps(worktree, ensure_ascii=False)

    stall = by_gate["acceptance_stall_launcher"]
    assert (stall["mode"], stall["parity"], stall["promotion"]["eligible"]) == ("shadow", "blocked", False)
    assert "strictly valid envelope v2 with exactly one turn_stop" in stall["sideEffects"][1]
    assert stall["witness"][0].startswith("Current deterministic evidence is the final official Round-6 runtime receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/runtime-witnesses/receipts/EV-RUNTIME-D7-CALLS.json only when emitted and audited on the exact frozen Round-6 source tree: schemaVersion 2, comparison.result: match, all 209 emitted predicates true and bound to that final source; missing, stale, unaudited or mismatching evidence supplies no current proof.")
    assert stall["witness"][1].startswith("Current boundary evidence is the final official Round-6 boundary receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/receipts/EV-BOUND-F05.json for EXT-F05 only when emitted and audited on the exact frozen Round-6 source tree: schemaVersion 2, comparison.result: match, all 16 emitted predicates true and bound to that final source, with its identical mirror boundaries/ext-f05.json regenerated from the same evidence.")
    for phrase in (
        "This gate stays shadow, parity blocked and ineligible even when the receipt matches, because the external host limit below is independent of evidence freshness.",
        "The final official emitted and audited Round-6 receipt meeting that condition confirms the real-bridge + pinned-launcher behavior on the exact frozen Round-6 source tree; it is never a live installed-host/model turn.",
        "Earlier runtime generations are superseded historical evidence and cannot retain eligibility.",
        "Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts; Round-4 official, Round-3 official, Round-2 final and Round-1 rc.3 runtime receipts are superseded historical evidence and cannot retain eligibility.",
    ):
        assert phrase in stall["witness"][0], phrase
    for phrase in (
        "the external host limit below remains ineligible regardless",
        "the matching final emitted audited Round-6 runtime receipt separately proves calls 1–2 allowed and calls 3–4 pinned deny only",
    ):
        assert phrase in stall["witness"][1], phrase
    blockers = stall["promotion"]["blockedBy"]
    assert blockers[0].startswith("P4 / EXT-F05 external host limit: current boundary evidence is the final official Round-6 EV-BOUND-F05")
    for phrase in (
        "schemaVersion 2, comparison.result: match, all 16 emitted predicates true and bound to the exact frozen Round-6 source",
        "closed_documented_external_limit", "stays shadow, parity blocked and ineligible",
        "Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts; Round-4 official, Round-3 official, Round-2 final and Round-1 rc.3 receipts are superseded historical evidence and cannot retain eligibility.",
    ):
        assert phrase in blockers[0], phrase
    assert blockers[1].startswith("Current deterministic runtime evidence is the final official Round-6 EV-RUNTIME-D7-CALLS only when emitted and audited on the exact frozen Round-6 source tree: schemaVersion 2, comparison.result: match, all 209 emitted predicates true and bound to that final source; missing, stale, unaudited or mismatching evidence supplies no current proof.")
    for phrase in (
        "A matching receipt confirms the deterministic 209-predicate suite for threshold/reason, strictly validated single v2 turn_stop intent, strict deny plus bounded diagnostic guidance and shadow never steering.",
        "Round-4 official, Round-3 official, Round-2 and rc.3 receipts are superseded historical evidence and cannot retain eligibility.",
        "Even a deterministic receipt cannot witness an installed live host/model turn actually ending after guidance, so the external host limit keeps the gate shadow, parity blocked and ineligible.",
    ):
        assert phrase in blockers[1], phrase

    d8 = by_gate["validate_handoff"]
    assert (d8["mode"], d8["parity"], d8["promotion"]["eligible"]) == ("shadow", "blocked", False)
    assert d8["witness"][0].startswith("The current boundary proof condition is the final official Round-6 boundary receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/receipts/EV-BOUND-D08.json emitted and audited on the exact frozen Round-6 source tree: schemaVersion 2, comparison.result: match, all 11 emitted predicates true and bound to that final source, with its identical mirror boundaries/ext-d08.json regenerated from the same evidence. Missing, stale, unaudited or mismatching evidence proves no current boundary.")
    for phrase in (
        "Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts; Round-4 official, Round-3 official, Round-2 final and Round-1 rc.3 receipts are superseded historical evidence and cannot retain eligibility.",
        "Only that final official emitted and audited Round-6 receipt bound to the exact frozen source proves the current boundary; it binds the external host limit and does not promote the gate",
    ):
        assert phrase in d8["witness"][0], phrase
    d0 = d8["promotion"]["blockedBy"][0]
    for phrase in (
        "P4 product-scope external limit: current boundary evidence is the final official Round-6 EV-BOUND-D08",
        "schemaVersion 2, comparison.result: match, all 11 emitted predicates true and bound to the exact frozen Round-6 source",
        "missing, stale or mismatching evidence proves no current boundary and this external limit remains ineligible regardless",
        "cannot retain eligibility", "not promotable on this host", "scoped UNSUPPORTED_VERIFIED",
    ):
        assert phrase in d0, phrase
    for row in (merge, worktree, stall, d8):
        combined = " ".join(row["witness"]) + " " + " ".join(row["promotion"]["blockedBy"]) + " " + " ".join(row["sideEffects"])
        for stale in ("pending emission and audit", "Fresh final Round-4", "prospective eligible", "not an official final emitted receipt", "landed candidate truth", "finally promoted", "final official Round-4"):
            assert stale not in combined, (row["gate"], stale)

    claims = json.loads((root / "docs/conformance/claim-matrix.json").read_text(encoding="utf-8"))
    block = claims["capabilities"]["control.turn.block"]
    for phrase in (
        "second stop is rejected at construction and decode", "up to 1952 code points unchanged",
        "Authored provenance comes from the raw payload", "no hook authored any reason",
        "EV-RUNTIME-D7-CALLS", "1952", "deterministic pinned threshold and validated v2 turn_stop intent behavior",
        "current boundary evidence is the final official Round-6 EV-BOUND-F05 only when emitted and audited on the exact frozen Round-6 source tree (schemaVersion 2, comparison.result: match, all 16 emitted predicates true and bound to that final source)",
        "Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts; Round-4 official, Round-3 official, Round-2 final and Round-1 rc.3 receipts are superseded historical evidence and cannot retain eligibility.",
        "not a host-managed graceful ending", "closed_documented_external_limit",
        "no installed live host/model turn-end claim is made", "stays shadow, parity blocked and ineligible",
    ): assert phrase in block["honestLimit"], phrase
    veto = claims["capabilities"]["control.tool.veto"]
    assert "truncation" not in veto["honestLimit"].lower()
    for phrase in (
        "Current proof is the final official Round-6 EV-RUNTIME-F01-ARMS receipt only when emitted and audited on the exact frozen Round-6 source tree: schemaVersion 2, comparison.result: match, all 801 emitted predicates true and its full arm matrix of 27 unique arms matched pinned-hook expectations, bound to that final source; missing, stale, unaudited or mismatching evidence rolls eligibility back.",
        "The runtime-witness suite exercises 27 arms and 801 predicates: the affirmative installed terminal arm plus exactly seven uncertain terminal arms",
        "these are the deterministic measures the official final receipt verifies",
        "merge_guard_pre keeps its actual enforced/proven mode and records eligible:true only when that final official emitted and audited Round-6 receipt meets schemaVersion 2, every emitted predicate, the full 27-arm matrix and binding to the exact frozen Round-6 source tree; missing, stale, unaudited or mismatching evidence, any schema, predicate or missing-arm mismatch rolls eligibility back.",
        "Owned tests, local candidate counts and superseded receipts never supply that eligibility.",
        "Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts; Round-4 official, Round-3 official, Round-2 final, flat-only and Round-1 rc.3 receipts are superseded historical evidence and cannot retain eligibility.",
    ): assert phrase in veto["honestLimit"], phrase
    assert "seven uncertain terminal controls" not in veto["honestLimit"]
    stop = claims["capabilities"]["event.agent.stop"]
    for phrase in (
        "Current boundary evidence for the separate product-scope external limit is the final official Round-6 EV-BOUND-D08 only when emitted and audited on the exact frozen Round-6 source tree",
        "schemaVersion 2, comparison.result: match, all 11 emitted predicates true and bound to that final source",
        "Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts; Round-4 official, Round-3 official, Round-2 final and Round-1 rc.3 boundary receipts are superseded historical evidence and cannot retain eligibility.",
        "installed observe-only subagent/end is not a Claude-Code SubagentStop hook-control channel",
        "the adapter emits no runtime warning", "scoped UNSUPPORTED_VERIFIED",
    ): assert phrase in stop["honestLimit"], phrase
    failure = claims["capabilities"]["event.tool.fail"]
    assert "exec.signal?.aborted === true" in failure["honestLimit"] and "error.info?.name === AbortError" in failure["honestLimit"]
    assert "unrelated/invented TOOL_ABORTED_* string code is explicitly non-interrupt false" in failure["honestLimit"]
    assert stop["witnesses"] == [entry for entry in stop["witnesses"] if not entry.startswith("EV-BOUND-D08 ")]
    bindings = json.loads((root / "docs/conformance/witness-bindings.json").read_text(encoding="utf-8"))
    for name, capability in claims["capabilities"].items():
        assert bindings["capabilities"][name]["witnesses"] == capability["witnesses"], name
