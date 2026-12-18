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
    """Round-16 truth: evidence-tooling lifecycle plus separate adapter hardening."""
    root = harness_root()
    readme = _plain(_page("README.md"))
    dsh = _plain(_page("docs/platforms/dsh.md"))
    plan = _plain(_page("docs/plans/dsh-behavioral-parity-remediation.md"))

    def require(label: str, text: str, claims: Iterable[str]) -> None:
        missing = _missing(text, claims)
        assert not missing, label + " missing:\n" + "\n".join(missing)

    # ---- Plan: Revision 18 controls; §§24-26 are dated history. ----
    assert plan.startswith("# DSH Behavioral Parity Remediation Plan (Revision 18)")
    require("plan status", plan, [
        "**Status:** Revision 18 is the controlling Round-16 truth reconciliation and retains Revision 2 decisions and Revisions 3–17 accuracy corrections where not superseded here.",
        "Round 16 hardens the interruption lifecycle and ownership-proof reporting of receipts/evidence-core production tooling",
        "Separately, Round 16 hardens DSH adapter support code: confined atomic forge-readiness persistence and canonical task-mirror path handling.",
        "These changes do not patch or replace the externally supplied installed 0.3.0-rc.4 host, add no runtime-witness instruction or runtime predicate or arm, and make no gate verdict, promotion or parity change.",
        "Round 15 changed owned receipt tooling for interruption-bounded cleanup, strict process-snapshot decoding and reserved cleanup-failure exit handling; that receipts-only hardening remains historical and landed, with no installed-host adapter or runtime behavior change.",
        "Round 14 changed owned receipt tooling to identity-anchored, non-reaping process-group supervision; that receipts-only hardening remains historical and landed.",
        "Round 12 runtime-witness root-anchor verification, fail-closed reporting and candidate-inventory clarifications remain landed.",
    ])
    assert plan.count("Revision 18 and Section 27 control") == 3
    assert "Revision 17 and Section 26 control" not in plan
    historic26 = plan.index("## 26. Revision 17 Addendum")
    plan27 = plan.index("## 27. Revision 18 Addendum")
    assert historic26 < plan27
    assert "(historical; superseded by Revision 18 §27)" in plan[historic26:plan27]
    assert "Revision 17 was the controlling Round-15 truth reconciliation" in plan[historic26:plan27]
    assert "under plan revision 17 and audit run final-round15-" in plan[historic26:plan27]
    assert "it is never evidence, an oracle or source truth" in plan[historic26:plan27]
    current = plan[plan27:]
    assert current.startswith("## 27. Revision 18 Addendum — Round-16 interruption lifecycle, accurate owned-group proof and adapter-support hardening truth")
    require("plan §27 identity and scope", current, [
        "Round 16 changes owned receipts/evidence-core production code in evidence tooling and separately hardens tracked DSH adapter support code in forge_readiness.js and tasks.js together with their owned tests.",
        "It does not patch or replace the externally supplied installed 0.3.0-rc.4 host, adds no installed-host adapter or runtime-witness behavior, no runtime predicate or arm, and makes no gate verdict, promotion or parity change.",
        "The deterministic runtime contracts remain 27 arms and 801 predicates for F01 and 209 predicates for D7; product hardening is covered by owned adapter tests, not a new runtime arm.",
        "Round 15 receipt hardening, Round 14 identity-anchored receipt hardening, Round 13 test-only fixture tolerance corrections, and the excluded evidence-tooling-only generations are historical; Round 12 runtime-witness root-anchor verification and reporting remain landed.",
        "Round-16 receipts are owned evidence-tooling changes and must not be described as leaving the whole round free of product behavior changes: adapter support hardening in this round is separate tracked product code.",
        "**Record-only receipt interruption checkpoints and accurate proof propagation.**",
    ])
    require("plan §27 receipt lifecycle", current, [
        "Cleanup remains identity-anchored, non-reaping supervision of the fresh owned session/process group under the retained Round-14 and Round-15 boundaries",
        "Unanchored, unverifiable, missing or malformed snapshots, already-reaped or mismatched leaders fail closed as ProcessCleanupError without numeric signalling and preserve producer scratch/stage.",
        "Strict UTF-8 snapshot decoding fails closed on unavailable, malformed, duplicated, non-numeric, empty or invalid UTF-8 output.",
        "A PermissionError on a racing group triggers an immediate fresh anchored snapshot, and only positive exited/zombie-leader proof with no live non-zombie same-group members permits drained success; other signal OSErrors fail closed.",
        "ps lstart remains a coarse portable textual start marker, not pidfd or cgroup ownership.",
        "The embedded probe runner installs a signal handler only for catchable SIGTERM and only when run as __main__; module import installs or calls no signal handler, and the outer producer performs no signal.signal installation.",
        "Imported callers or other callers supply their own handlers.",
        "The handler records a pending interruption and never raises asynchronously; observations occur at explicit safe checkpoints.",
        "Protection covers catchable, handled SIGTERM or injected BaseException at those controlled checkpoints, not universal asynchronous safety: SIGKILL, os._exit, native crashes, hard termination and detached setsid/start_new_session descendants remain outside.",
        "Cleanup is attempted even when interruption arrives at entry or transiently.",
        "Anchored TERM, grace verification and KILL retries run against fixed absolute deadlines that are independent per forwarding stage and bookkeeping and never reset.",
        "Finite interruption budgets per stage reset only on successful progress; exhaustion fails closed as ProcessCleanupError.",
        "When repeated interruption exhausts proof, owned_group_verified is False (false in JSON), producer scratch is preserved beside any possibly live owned member, dedicated cleanup failure is propagated, and external operator cleanup may be required.",
        "This is not infinite retry and never ordinary success.",
        "Only fresh verified drain of the owned group or actual leader reap proves ownership cleanup.",
        "owned_group_verified: True is propagated only when that proof was actually obtained, accurately through normal, timeout, setup, waiting, finalization and reserved-exit reporting paths.",
        "A verified drained group whose cleanup was interrupted still reports cleanup failure with owned_group_verified: True, not success; interrupted verified reaping likewise reports failure.",
        "A handled interruption during setup, waiting, cleanup, finalization or reporting becomes a structured ProcessCleanupError embedded JSON failure with reserved exit code 86 and is never downgraded to ordinary success or timeout.",
        "Interruption while waiting for an owned command no longer re-raises the original exception: cleanup and reaping are performed, and the outcome is converted to structured cleanup failure with accurate proof.",
        "A cleanup failure while waiting, including nested interruption, raises chained ProcessCleanupError.",
        "Reporting is robust to catchable SIGTERM.",
        "Exit code 86 remains reserved for cleanup failure: a child that itself exits 86 on a normal or timed-out path is always cleanup failure through ProcessCleanupError, never ordinary success or timeout.",
        "Embedded cleanup-failure JSON includes processCleanupFailed: true; producers preserve scratch and do not mask the reserved result.",
        "Binary reader threads drain stdout and stderr concurrently, preserving large output, invalid UTF-8 in captured stdout/stderr by replacement decoding and partial output on timeout.",
        "Timeout diagnostics preserve best-effort pre-cleanup partial output and may omit tail or late writes; they are not complete output capture or universal signal immunity.",
        "Only commands invoked through the owned supervisor receive this protection; metadata helpers using direct subprocess calls do not.",
        "Detached setsid/start_new_session descendants remain unobserved and outside receipt cleanup, and a detached pipe holder still surfaces OwnedProcessTimeout, not false success.",
        "Receipts disclose processGroupSupervised: true, processGroupAnchoring: identity_anchored_non_reaping_unreaped_leader and processGroupScope for the verified fresh owned group only, with no broader process-tree guarantee or processTreeSupervised claim.",
        "If verification is unavailable, cleanup may fail closed and need operator action from the preserved scratch.",
        "Internal retry bounds and deadlines are implementation limits, not public numeric timing guarantees or a claim of universal signal immunity.",
        "Default timeout, grace and hard-timeout values are unchanged.",
    ])
    require("plan §27 separate product hardening", current, [
        "**Separate Round-16 adapter-support hardening — not receipt supervision.**",
        "Forge-readiness writes use the hardened private state-path helpers: ensure and repair a same-UID existing pact-harness directory as 0700, then write the JSON record atomically through a cryptographically unpredictable O_EXCL|O_NOFOLLOW temporary in that verified private directory, with an owned descriptor, mode 0600, fsync and rename.",
        "Symlinked or foreign components, non-directory parents or an unsafe record leaf fail with typed errors and never fabricate a record.",
        "Stale temporary cleanup runs only in the validated private directory and only unlinks regular files owned by the same UID older than one hour; it skips symlinks, foreign entries and fresh names, so planted predictable legacy temporary symlink names cannot redirect cleanup or victim files.",
        "A readiness write that is refused is nonfatal to the owning readiness flow: it warns and leaves the record undefined rather than creating a stub.",
        "The public legacy root-relative return path may alias through a symlinked state root; the actual record is in the repaired real private directory.",
        "Git-config remote parsing treats section names and the url key case-insensitively while keeping the remote-name subsection exact: lower-case exact origin is preferred, otherwise the first URL is used, matching the real Git oracle; a distinct remote named Origin does not masquerade as origin.",
        "Task-mirror path handling normalizes string task ids by trimming at every public boundary so padded ids map to one canonical filename for reads, writes, derived blocks, claim-completion and removal, never padded names.",
        "Non-string or trimmed-invalid ids fail closed with TypeError and create no files or directories.",
        "Invalid reads return {} and removal is quiet; completion claim on an absent task, null/undefined id or missing task is a no-op, while invalid nonempty ids and direct canonicalization missing ids throw.",
        "Writes use unpredictable atomic temporaries with mode 0600 and a canonical payload id, with no mutable predictable counter.",
        "These adapter support changes are exercised by owned Node tests, change no installed host, gate verdict, parity verdict or promotion, and are not a new runtime-witness arm.",
    ])
    require("plan §27 dated observations and evidence contract", current, [
        "**Dated, scoped development observations — not official evidence.**",
        "For Round 16, the evidence-core owner reported the owned evidence suite at 97 passed with one third-party warning in 98.97 seconds, and the lead reported the full precommit Node suite at 496 passed.",
        "This report follows an accepted test-only fixture timing and cleanup correction that adds four collected tests and changes no production receipt behavior.",
        "**Round-16 test-only fixture timing and cleanup correction.** The accepted correction is confined to owned evidence tests and adds no production receipt behavior.",
        "In the repeated-interruption test's kill-verification stage, SIGKILL has already been delivered before each verification-snapshot interruption: the leader remains unreaped, while the TERM-ignoring writer must die, so the test now uses a bounded wait of up to five seconds for writer death instead of asserting immediate liveness.",
        "Every pre-KILL stage retains its liveness assertion because SIGKILL has not yet been delivered there.",
        "The test-only fixture cleanup helper disposes only a fresh fixture-owned group after its leader was not reaped: a vanished group (ProcessLookupError) or a macOS zombie-only group (PermissionError) leaves no live owned member to signal, and the helper proceeds to bounded leader reaping.",
        "Its first wait is bounded at 15 seconds; on timeout it calls proc.kill() and then allows a second wait of up to five seconds.",
        "These 15-second and 5-second values are test-fixture bounds only, not production timing guarantees.",
        "Unexpected cleanup errors propagate when the test otherwise passed, and annotate rather than mask an active test failure.",
        "Four newly collected tests cover bounded reap and escalation after a wait timeout, the two tolerated vanished and zombie-only error cases, and unexpected-error visibility without masking the primary assertion.",
        "These are test-fixture semantics, not production supervisor behavior or an installed-host/runtime-witness arm.",
        "The current measured hermetic collection is 1,417 tests, replacing the earlier 1,413 candidate pin; the actual owner-reported suite count is 97 passed, not official evidence.",
        "These are dated, scoped candidate observations only, not a fresh complete official evidence result, not receipt predicates and not stable documentation counts.",
        "For the earlier Round-15 candidate, the evidence-core owner reported the owned evidence suite candidate at 63 passed in 86.67 seconds with one third-party warning",
        "those are retained only as dated observations of that historical candidate.",
        "Earlier Round-14 evidence-core reports were 43 passed in 121.80 seconds with 122.85 seconds wall time, one third-party warning, and targeted ownership tests passing three CPU-saturation stress runs.",
        "No fresh complete passing Round-16 runtime-witness count or official evidence result is asserted here; none of these reports is official evidence or supplies eligibility.",
        "**F-TR-01 and Round-16 evidence contract.**",
        "promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts; the generic evidence audit validates receipt, schema, manifest, inventory, archive and closure structure only and never reads gate-matrix.json or checks per-gate coverage or promotion eligibility; gates.py checks static parity/blocker consistency only.",
        "its human-maintained static eligible: true declaration is justified only when the final official emitted-and-audited Round-16 EV-RUNTIME-F01-ARMS schemaVersion 2 receipt establishes comparison.result: match, all emitted predicates true, the full 27-arm matrix matched pinned-hook expectations and binding to that exact frozen Round-16 source tree.",
        "The declaration is static metadata, never dynamically computed; stale or missing evidence leaves it unjustified without rewriting it.",
        "Actual measured counts are only those in the final emitted and audited Round-16 receipts, never anticipated counts, a prior generation or a dated candidate observation.",
        "The deterministic evidence contract remains 68 owned receipts (63 fresh-equivalent and five fresh L8, with 67 matches and the one honest bounded divergence EV-L8-016, raw exit 1 untouched) plus seven additive boundary receipts, 75 total, zero schema errors, with both nested runtime receipts match only when the final Round-16 emission and audit establish measured values on the exact source.",
        "Only final official Round-16 receipts emitted and audited on the exact frozen Round-16 source supply current proof; earlier receipts including Round 15 remain historical.",
        "The excluded claims sidecar, only when separately authorized after final freeze and emission, is a supplementary Round-16 witness/provenance snapshot under plan revision 18 and audit run final-round16- plus the first eight live source-fingerprint characters; it is never evidence, an oracle or source truth.",
        "Dynamic tests derive the live fingerprint and read actual emitted receipts, never hardcode a prospective commit, fingerprint or artifact hash, and freshness failures are never suppressed.",
    ])
    for stale in ("final official Round-15", "final official emitted-and-audited Round-15", "frozen Round-15 source tree", "final-round15-", "plan revision 17", "r5.r15 proof pending"):
        assert stale not in plan[:historic26], stale
    # The superseded R15 exception-re-raise rule is history only, never current.
    assert "the leader has been reaped it re-raises the original exception" in plan[historic26:plan27]
    assert "Interruption while waiting for an owned command no longer re-raises the original exception" in current
    assert "the leader has been reaped it re-raises the original exception" not in current
    assert plan.count("processTreeSupervised: true") == 0 and plan.count("processTreeSupervised:true") == 0

    # ---- README: current proof conditional, dated reports scoped, process truth exact. ----
    require("README release and proof", readme, [
        "Current proof is the final official Round-16 EV-RUNTIME-F01-ARMS receipt only when emitted and audited on the exact frozen Round-16 source tree: schemaVersion 2, comparison.result: match, all 801 emitted predicates true and its full arm matrix of 27 unique arms matched pinned-hook expectations, bound to that source.",
        "Missing, stale, unaudited or mismatching evidence supplies no current proof.",
        "Round-16 adds record-only receipt interruption checkpoints with accurate owned-group proof propagation in owned evidence tooling and hardens confined atomic forge-readiness persistence and canonical task-mirror path handling in adapter support code, with no installed host patch and no gate verdict or promotion changes.",
        "Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change.",
        "The Round-15 official, the Round-14 official, the Round-13 official, the Round-12 official, the Round-11 official, the Round-10 official, the Round-9 official, the Round-8 official, the Round-7 official, the Round-6 official, the Round-5 staged (never official), Round-4 official, Round-3 official, Round-2, Round-1 rc.3 and flat-only receipts are superseded historical evidence and cannot retain eligibility.",
        "Round-16 hardens receipt interruption lifecycles and accurate owned-group proof propagation in owned evidence tooling, and separately hardens forge-readiness and task-mirror adapter support code; it adds no installed-host adapter runtime or runtime-witness behavior, no runtime predicate or arm, and leaves that 27-arm/801-predicate contract unchanged.",
        "Round 15 changed receipt process-group cleanup interruption handling, strict process-snapshot decoding and reserved cleanup-failure exit handling in owned evidence tooling; it retained the identity-anchored non-reaping supervision and added no runtime predicate or arm.",
        "Round-9 added two hook-facing projections, retained through Round-16, while leaving native/model-facing values untouched.",
        "The matrix row keeps its actual enforced/proven mode.",
        "Its human-maintained static eligible: true declaration is justified only when the final official emitted and audited Round-16 EV-RUNTIME-F01-ARMS receipt establishes schemaVersion 2, comparison.result: match, all 801 emitted predicates true, its full arm matrix of 27 unique arms matched and binding to the exact frozen Round-16 source tree.",
        "The stored declaration is static governance metadata, never a dynamically computed result; stale evidence leaves it unjustified without rewriting it.",
        "Promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts.",
        "Audit success therefore says nothing about whether eligible: true is justified",
        "For Round-16 record-only interruption lifecycle and adapter-support hardening, the evidence-core owner reported the owned evidence suite at 97 passed in 98.97 seconds with one third-party warning, and the lead precommit reported the Node suite at 496 passed.",
        "This report follows an accepted test-only fixture timing and cleanup correction that adds four collected tests and changes no production receipt behavior.",
        "These are dated, scoped development observations only; neither those owner reports nor the earlier candidate observations are official evidence or receipt predicates.",
    ])
    require("README dated history", readme, [
        "The earlier Round-14 receipt-supervision hardening had a dated evidence-core owner report of the owned evidence module at 43 passed in 121.80 seconds (wall 122.85 seconds) with one third-party warning, and targeted ownership tests passing across three CPU-stress runs",
        "For Round-15 receipt cleanup-interruption, strict snapshot-decoding and reserved cleanup-failure hardening, the evidence-core owner reported the owned evidence suite candidate at 63 passed in 86.67 seconds with one third-party warning, and the lead reported an isolated regression run at 19 passed, 44 deselected, in 17.62 seconds with one third-party warning.",
    ])
    require("README Round16 receipts", readme, [
        "Round-16 revises the interruption lifecycle and ownership-proof reporting of receipt cleanup while preserving that same identity-anchored, non-reaping boundary.",
        "The embedded probe runner's catchable SIGTERM handler is record-only: it records a pending termination observed only at explicit safe checkpoints, never raises asynchronously, and is installed only when that embedded runner executes as __main__.",
        "Importing the module installs no process signal handler; callers or import users supply their own.",
        "Only catchable handled SIGTERM and injected BaseException are within this mechanism; this is not universal asynchronous-signal safety.",
        "SIGKILL, os._exit, native crash, hard termination and detached setsid descendants remain outside its protection.",
        "Cleanup is attempted at entry and transient interruptions and drives anchored TERM, grace and verification through KILL.",
        "Fixed absolute deadlines are independent per forwarding stage and independent of successful signal bookkeeping; finite interruption budgets are maintained per stage against deadlines that are never reset.",
        "Exhausting a budget or deadline before proof fails closed with ProcessCleanupError and owned_group_verified: false, preserving producer scratch beside possibly live owned processes that may need external operator cleanup; cleanup is never ordinary success and there is no infinite retry.",
        "For an owned child, only a fresh verified drain or actual reap establishes proof; owned_group_verified is true only when that proof exists and is propagated accurately through wrappers for normal exit, timeout, setup, wait, finalization and reserved exit 86.",
        "Interrupted cleanup that still verified drain and reap reports cleanup failure with owned_group_verified: true, not success.",
        "A handled interruption during setup, wait, cleanup, finalization or reporting becomes a structured ProcessCleanupError cleanup failure in the embedded runner with reserved exit 86 and is never downgraded to ordinary success or timeout.",
        "Pre-cleanup wait interruption is likewise converted to ProcessCleanupError with accurate proof, not the former original-exception re-raise.",
        "Exit code 86 remains reserved for cleanup-failure reporting and even a child that naturally exits 86 on a normal or timed-out path is a cleanup failure, never ordinary success or timeout.",
        "Embedded failure reporting is robust to catchable SIGTERM.",
        "Internal retry bounds and fixed deadlines are implementation limits, not public timing guarantees.",
        "Process snapshots still decode strictly as UTF-8 and fail closed without numeric signalling when unavailable, malformed, duplicated, non-numeric, invalid UTF-8 or mismatched.",
        "A PermissionError while sending to a racing group triggers an immediate fresh anchored snapshot; only proof of an exited or zombie leader with no live non-zombie same-group members permits drained success, and other signal errors fail closed.",
        "Timeout diagnostics preserve best-effort pre-cleanup partial output, which may omit tail or late writes; this is not complete output capture or universal signal immunity.",
        "Unanchored, unverifiable, missing or malformed ps, already-reaped or mismatched leaders raise ProcessCleanupError without numeric signalling and preserve producer scratch/stage; the embedded runner reports cleanup failure as structured JSON with reserved exit 86, including handled catchable interruption, and it installs no SIGTERM handler on module import.",
        "A descendant that calls setsid or start_new_session remains unobserved and outside receipt cleanup; a detached pipe holder surfaces OwnedProcessTimeout, not false success.",
        "Binary reader threads drain stdout/stderr, preserving large output, invalid UTF-8 in captured stdout/stderr by replacement and partial timeout output.",
        "Receipts disclose processGroupSupervised: true, processGroupAnchoring: identity_anchored_non_reaping_unreaped_leader and processGroupScope for that verified fresh group only, with no broader process-tree guarantee.",
        "ps lstart is a coarse textual start marker, not pidfd or cgroup ownership; if verification is unavailable, cleanup may need operator action from the preserved scratch.",
    ])
    require("README Round16 separate adapter hardening", readme, [
        "Round-16 separately hardens DSH adapter support code, not receipt supervision.",
        "Forge-readiness persistence uses the hardened private state-path helpers: it validates and repairs a same-UID existing pact-harness directory to mode 0700, writes the JSON record atomically through a cryptographically unpredictable O_EXCL|O_NOFOLLOW temporary file with owned-descriptor mode 0600, fsync and rename, and fails closed with typed errors for symlinked, foreign or non-directory parents or record leaves without fabricating a record.",
        "Stale-temp cleanup runs only inside that validated private directory and unlinks only regular same-UID files older than one hour, skipping symlinks, foreign-owned entries and fresh files, so predictable legacy temporary names cannot redirect cleanup.",
        "Readiness is nonfatal: a refused write warns and leaves the record undefined rather than claiming success.",
        "The public return path keeps its legacy root-relative shape and may be an alias through a symlinked state root whose actual record lives in the repaired real private directory.",
        "Forge Git-config remote discovery treats section names and the url key case-insensitively while matching the remote-name subsection exactly, prefers lowercase exact origin and falls back to the first URL, aligned with the real git oracle.",
        "Task-mirror support normalizes string task ids by trimming at each public boundary, so padded ids map to one canonical filename, read, write, derived-block, claim and removal path without ever creating padded names.",
        "Non-string or trimmed-invalid ids fail closed with TypeError and create no files or directories; reads of invalid ids return {} and removals are quietly ignored, while absent tasks or null/undefined claim ids are no-ops and invalid nonempty claim ids throw.",
        "Task writes use unpredictable atomic temporary names and mode 0600.",
        "These product-support hardenings change no gate verdict, parity claim or promotion status.",
        "The runtime-witness supervisor separately samples the process table continuously at a default 100 ms interval.",
    ])
    for stale in ("final official Round-15", "final official emitted-and-audited Round-15", "audited Round-15", "frozen Round-15 source tree", "retained through Round-15", "final-round15-", "plan revision 17", "processTreeSupervised: true", "processTreeSupervised:true", "re-raises the original"):
        assert stale not in readme, stale

    # ---- DSH manual: conditional proof, dated observations, lifecycle and product. ----
    require("DSH Round16 status and proof", dsh, [
        "**Round-16 final evidence status.** Current official evidence is the final Round-16 evidence generation only when emitted and audited on the exact frozen Round-16 source tree.",
        "The installed DSH host was externally re-baselined from rc.3 to rc.4 during verification without a patch from this worktree.",
        "Current proof is the final official Round-16 EV-RUNTIME-F01-ARMS receipt only when emitted and audited on the exact frozen Round-16 source tree: schemaVersion 2, comparison.result: match, all 801 emitted predicates true and its full arm matrix of 27 unique arms matched pinned-hook expectations, bound to that source.",
        "Round-16 adds record-only receipt interruption checkpoints with accurate owned-group proof propagation in owned evidence tooling and hardens confined atomic forge-readiness persistence and canonical task-mirror path handling in adapter support code, with no installed host patch and no gate verdict or promotion changes;",
        "Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change.",
        "The Round-15 official, the Round-14 official, the Round-13 official, the Round-12 official, the Round-11 official, the Round-10 official, the Round-9 official, the Round-8 official, the Round-7 official, the Round-6 official, the Round-5 staged (never official), the Round-4 official and older receipts, manifests, audits, dispositions, provenance and sidecar bindings are superseded historical evidence and cannot retain current eligibility.",
        "Round 16 hardens receipt interruption lifecycles and accurate owned-group proof propagation in owned evidence tooling, and separately hardens adapter-support forge-readiness persistence and task-mirror path handling; it adds no installed-host adapter runtime or runtime-witness behavior, no runtime predicate or arm, and leaves that determin",
        "The Round-9 task-result projection, retained through Round-16, keeps hook-facing TaskCreate truthful without shadowing TaskUpdate disk fallback.",
        "Its human-maintained static eligible: true declaration is justified only when the final official emitted-and-audited Round-16 EV-RUNTIME-F01-ARMS receipt establishes schemaVersion 2, comparison.result: match, all 801 emitted predicates true, the full 27-arm matrix matched and binding to the exact frozen Round-16 source tree.",
        "The stored declaration is static governance metadata, never a dynamically computed result; stale evidence leaves it unjustified without rewriting it.",
        "Promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts.",
        "For Round-16 record-only interruption lifecycle and accurate ownership-proof reporting in owned evidence tooling, plus separate forge-readiness and task-mirror adapter-support hardening, the evidence-core owner reported the owned evidence suite at 97 passed in 98.97 seconds with one third-party warning, and the lead precommit reported the Node suite at 496 passed.",
        "This report follows an accepted test-only fixture timing and cleanup correction that adds four collected tests and changes no production receipt behavior.",
        "As dated, scoped development observations only, no fresh complete Round-16 passing count is claimed here and these owner reports are neither official evidence nor receipt predicates.",
    ])
    require("DSH Round16 receipts", dsh, [
        "Round-16 tightens the interruption lifecycle and ownership-proof reporting of receipt cleanup while preserving that same identity-anchored, non-reaping boundary.",
        "The embedded probe runner's catchable SIGTERM handler is record-only: it records a pending termination observed only at explicit safe checkpoints, never raises asynchronously, and is installed only when that embedded runner executes as __main__.",
        "Importing the module installs no process signal handler; callers or import users supply their own.",
        "Only catchable handled SIGTERM and injected BaseException are within this mechanism; this is not universal asynchronous-signal safety.",
        "SIGKILL, os._exit, native crash, hard termination and detached setsid descendants remain outside its protection.",
        "Fixed absolute deadlines are independent per forwarding stage and independent of successful signal bookkeeping; finite interruption budgets are maintained per stage against deadlines that are never reset.",
        "Exhausting a budget or deadline before proof fails closed with ProcessCleanupError and owned_group_verified: false, preserving producer scratch beside possibly live owned processes that may need external operator cleanup; cleanup is never ordinary success and there is no infinite retry.",
        "For an owned child, only a fresh verified drain or actual reap establishes proof; owned_group_verified is true only when that proof exists and is propagated accurately through wrappers for normal exit, timeout, setup, wait, finalization and reserved exit 86.",
        "Interrupted cleanup that still verified drain and reap reports cleanup failure with owned_group_verified: true, not success.",
        "A handled interruption during setup, wait, cleanup, finalization or reporting becomes a structured ProcessCleanupError cleanup failure in the embedded runner with reserved exit 86 and is never downgraded to ordinary success or timeout.",
        "Pre-cleanup wait interruption is likewise converted to ProcessCleanupError with accurate proof, not the former original-exception re-raise.",
        "Exit code 86 remains reserved for cleanup-failure reporting and even a child that naturally exits 86 on a normal or timed-out path is a cleanup failure, never ordinary success or timeout.",
        "Embedded failure reporting is robust to catchable SIGTERM.",
        "Internal retry bounds and fixed deadlines are implementation limits, not public timing guarantees.",
        "Process snapshots still decode strictly as UTF-8 and fail closed without numeric signalling when unavailable, malformed, duplicated, non-numeric, invalid UTF-8 or mismatched.",
        "A PermissionError while sending to a racing group triggers an immediate fresh anchored snapshot; only proof of an exited or zombie leader with no live non-zombie same-group members permits drained success, and other signal errors fail closed.",
        "Timeout diagnostics preserve best-effort pre-cleanup partial output, which may omit tail or late writes; this is not complete output capture or universal signal immunity.",
        "Unanchored, unverifiable, missing or malformed ps, already-reaped or mismatched leaders raise ProcessCleanupError without numeric signalling and preserve producer scratch/stage; the embedded runner reports cleanup failure as structured JSON with reserved exit 86, including handled catchable interruption, and installs no SIGTERM handler on module import.",
        "A descendant that calls setsid or start_new_session remains unobserved and outside receipt cleanup; a detached pipe holder surfaces OwnedProcessTimeout, not false success.",
        "Binary reader threads drain stdout/stderr, preserving large output, invalid UTF-8 in captured stdout/stderr by replacement and partial timeout output.",
        "Receipts disclose processGroupSupervised: true, processGroupAnchoring: identity_anchored_non_reaping_unreaped_leader and processGroupScope for that verified fresh group only, with no broader process-tree guarantee.",
    ])
    require("DSH Round16 separate adapter hardening", dsh, [
        "Round-16 separately hardens DSH adapter support code, not receipt supervision.",
        "Forge-readiness persistence uses the hardened private state-path helpers: it validates and repairs a same-UID existing pact-harness directory to mode 0700, writes the JSON record atomically through a cryptographically unpredictable O_EXCL|O_NOFOLLOW temporary file with owned-descriptor mode 0600, fsync and rename, and fails closed with typed errors for symlinked, foreign or non-directory parents or record leaves without fabricating a record.",
        "Stale-temp cleanup runs only inside that validated private directory and unlinks only regular same-UID files older than one hour, skipping symlinks, foreign-owned entries and fresh files, so predictable legacy temporary names cannot redirect cleanup.",
        "Readiness is nonfatal: a refused write warns and leaves the record undefined rather than claiming success.",
        "Forge Git-config remote discovery treats section names and the url key case-insensitively while matching the remote-name subsection exactly, prefers lowercase exact origin and falls back to the first URL, aligned with the real git oracle.",
        "Task-mirror support normalizes string task ids by trimming at each public boundary, so padded ids map to one canonical filename, read, write, derived-block, claim and removal path without ever creating padded names.",
        "Non-string or trimmed-invalid ids fail closed with TypeError and create no files or directories; reads of invalid ids return {} and removals are quietly ignored, while absent tasks or null/undefined claim ids are no-ops and invalid nonempty claim ids throw.",
        "Task writes use unpredictable atomic temporary names and mode 0600.",
        "These product-support hardenings change no gate verdict, parity claim or promotion status.",
        "Round-16 adds record-only receipt interruption checkpoints with accurate owned-group proof propagation in owned evidence tooling and hardens confined atomic forge-readiness persistence and canonical task-mirror path handling in adapter support code, with no installed host patch and no gate verdict or promotion changes; Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change;",
        "Receipt cleanup is identity-anchored and scoped to what is actually owned or verified",
    ])
    for stale in ("final official Round-15", "final official emitted-and-audited Round-15", "audited Round-15", "frozen Round-15 source tree", "retained through Round-15", "final-round15-", "plan revision 17", "processTreeSupervised: true", "processTreeSupervised:true", "re-raises the original"):
        assert stale not in dsh, stale
    sidecar_dsh = dsh[dsh.index("**Test and receipt-isolation boundaries.**"):]
    require("DSH sidecar current and historical", sidecar_dsh, [
        "The excluded claims sidecar is a supplementary Round-16 witness/provenance snapshot bound to the final official emitted-and-audited Round-16 generation when current, under plan revision 18 and audit run “final-round16-” plus the first eight hexadecimal characters of the current source fingerprint; it is never evidence, an oracle or a source of truth for the tracked matrices.",
        "**Round-5 hardening and process boundaries (scoped through Round-16).**",
    ])

    # ---- Matrices: every selected truth field reflects R16, not a stale R15 proof. ----
    gate = json.loads(_page("docs/conformance/gate-matrix.json"))
    claims = json.loads(_page("docs/conformance/claim-matrix.json"))
    rows = gate["rows"]
    cap = claims["capabilities"]
    flat = lambda value: _normalise(_plain(value))
    fields = {
        "merge_w": rows[0]["witness"][0],
        "merge_s": rows[0]["sideEffects"][1],
        "worktree": rows[5]["witness"][2],
        "val_w0": rows[11]["witness"][0],
        "val_b0": rows[11]["promotion"]["blockedBy"][0],
        "acc_w0": rows[12]["witness"][0],
        "acc_w1": rows[12]["witness"][1],
        "acc_b0": rows[12]["promotion"]["blockedBy"][0],
        "acc_b1": rows[12]["promotion"]["blockedBy"][1],
        "veto": cap["control.tool.veto"]["honestLimit"],
        "turn": cap["control.turn.block"]["honestLimit"],
        "stop": cap["event.agent.stop"]["honestLimit"],
    }
    NEW = "Round-16 adds record-only receipt interruption checkpoints with accurate owned-group proof propagation in owned evidence tooling and hardens confined atomic forge-readiness persistence and canonical task-mirror path handling in adapter support code, with no installed host patch and no gate verdict or promotion changes;"
    OLD15 = "Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change;"
    for name, value in fields.items():
        text = flat(value)
        assert NEW in text, name
        assert OLD15 in text, name
        assert "the round-15 official" in text.lower() or name == "merge_s", name
        for stale in ("final official Round-15", "final official emitted-and-audited Round-15", "final official emitted/audited Round-15", "frozen Round-15 source tree", "final-round15-", "plan revision 17", "pending emission and audit", "re-raises the original"):
            assert stale not in text, (name, stale)
    assert "Round-15 official, Round-14 official, Round-13 official" in flat(fields["merge_s"])
    scope16 = flat(fields["merge_w"])
    for name in ("merge_w", "veto"):
        scope = flat(fields[name])
        require("matrix R16 scope " + name, scope, [
            "Round-16 tightens the interruption lifecycle and ownership-proof reporting of receipt command cleanup while preserving the same identity-anchored, non-reaping boundary.",
            "The embedded runner catchable SIGTERM handler is record-only and installed only when that runner executes as __main__: it records a pending termination observed explicitly at safe checkpoints and never raises asynchronously; importing the module installs no process signal handler, so callers or import users supply handlers.",
            "Only catchable handled SIGTERM and injected BaseException are within this scope; SIGKILL, os._exit or native crash, hard termination and detached setsid descendants remain outside it.",
            "Cleanup is attempted on entry and at transient interruptions and drives anchored TERM, grace and KILL.",
            "Fixed absolute deadlines are independent per forwarding stage and independent of successful signal bookkeeping; finite interruption budgets are maintained per stage against deadlines that are never reset, and exhausting a budget or deadline before proof fails closed with ProcessCleanupError, owned_group_verified False and preserved producer scratch beside possibly live owned processes that may need external operator cleanup.",
            "For an owned child, only a fresh verified drain or actual reap establishes proof; owned_group_verified is True only with that proof and is propagated accurately through wrappers for normal exit, timeout, setup, wait, finalization and reserved exit 86.",
            "An interrupted cleanup that still verified drain and reap reports cleanup failure with owned_group_verified True rather than success.",
            "A handled interruption during setup, wait, cleanup, finalization or reporting becomes structured ProcessCleanupError cleanup failure in the embedded runner with reserved exit 86, never downgraded to ordinary success or timeout; pre-cleanup wait interruption is converted to ProcessCleanupError with accurate proof instead of the former original-exception re-raise.",
            "A reserved child exit 86 on normal or timed-out paths remains cleanup failure, and embedded failure reporting is robust to catchable SIGTERM.",
            "Retained Round-14/Round-15 properties: strict UTF-8 process snapshots fail closed; a racing PermissionError permits drained success only after a fresh anchored snapshot of an exited or zombie leader with zero live non-zombie same-group members; other signal errors fail closed; unverified PGIDs are never numeric-signalled; there is no fallback or numeric PGID signalling after leader reaping.",
            "Internal retry bounds and fixed deadlines are implementation limits, not public timing guarantees; this is not universal asynchronous-signal safety or process-tree containment.",
            "Round-16 also hardens adapter support code separately from receipts: forge-readiness persistence confines atomic record writes to validated same-user private storage, repairs a same-UID pact-harness directory to mode 0700, uses O_EXCL|O_NOFOLLOW unpredictable temporary files with owned-descriptor mode 0600 and rename, fails closed with typed errors for symlinked, foreign or non-directory parents or leaves without fabricating a record, and stale-temp cleanup removes only regular same-UID files older than one hour inside that validated private directory, skipping symlinks, foreign entries and fresh files.",
            "The legacy returned path keeps its root-relative shape and may resolve through a symlinked state root to the real private file.",
            "Forge Git-config remote discovery treats section names and the url key case-insensitively while matching the remote-name subsection exactly, prefers lowercase origin and falls back to the first URL.",
            "Task-mirror support normalizes string task ids by trimming at each public boundary so padded ids map to the same canonical filename, read, write, derived-block, claim and removal path without creating padded names; non-string or trimmed-invalid ids fail closed with TypeError, reads return empty and removals are quiet for invalid ids, absent tasks or null/undefined claim ids are no-ops while invalid nonempty claim ids throw, refused writes create no files or directories, and atomic task writes use unpredictable temporary names with mode 0600.",
            "These product-support hardenings change no gate verdict, parity claim or promotion status.",
        ])
    require("merge_w static eligibility closing", scope16, [
        "The Round-16 runtime contract and promotion condition records the row's actual enforced/proven mode.",
        "Its human-maintained static eligible:true declaration is justified only when the final official runtime receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/runtime-witnesses/receipts/EV-RUNTIME-F01-ARMS.json is emitted and audited on the exact frozen Round-16 source tree: schemaVersion 2, comparison.result: match, all 801 emitted predicates true and its full arm matrix of 27 unique arms matched pinned-hook expectations, bound to that final source.",
        "The declaration is static governance metadata, never a dynamically computed result; stale evidence leaves it unjustified without rewriting it.",
        "Missing, stale, unaudited or mismatching evidence, any schema, predicate or missing-arm mismatch supplies no current proof and cannot support or justify eligible:true.",
    ])
    require("merge_post R16 proof", flat(fields["merge_s"]), [
        "Only the final official emitted-and-audited Round-16 EV-RUNTIME-F01-ARMS receipt on the exact frozen Round-16 source tree with schemaVersion 2, comparison.result: match, all 801 emitted predicates true and all 27 unique arms matched and bound to that final source supplies current proof; missing, stale, unaudited or mismatching evidence supplies no current proof and cannot support eligible:true.",
        "That promotion field is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts; the generic evidence audit validates receipt, schema, manifest, inventory, archive and closure structure only and never reads gate-matrix.json or checks per-receipt gate coverage or promotion eligibility, gates.py checks static parity/blocker consistency only, and stale evidence never rewrites live gate behavior.",
    ])
    require("veto R16 eligibility", flat(fields["veto"]), [
        "Only the final official emitted-and-audited Round-16 EV-RUNTIME-F01-ARMS receipt on the exact frozen Round-16 source tree establishes the current condition: schemaVersion 2, comparison.result: match, all 801 emitted predicates true and its full arm matrix of 27 unique arms matched pinned-hook expectations, bound to that final source.",
        "Promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts.",
        "Audit success therefore says nothing about whether eligible:true is justified; missing, stale, unaudited or mismatching evidence supplies no current proof and cannot justify eligible:true, and stale evidence never rewrites live gate behavior.",
        "Owned tests, local candidate counts and superseded receipts never supply that eligibility.",
    ])
    require("worktree R16 conditional boundary", flat(fields["worktree"]), [
        "Round-16 F07 adapter fail-closed boundary",
        "final official Round-16 boundary receipt is the only current receipt proof",
    ])
    require("validate_handoff R16 external D08", flat(fields["val_w0"]) + " " + flat(fields["val_b0"]), [
        "The current boundary proof condition is the final official Round-16 boundary receipt",
        "EV-BOUND-D08.json",
        "P4 product-scope external limit: current boundary evidence is the final official Round-16 EV-BOUND-D08",
        "schemaVersion 2, comparison.result: match, all 11 emitted predicates true",
    ])
    require("acceptance D7 R16 runtime and external limits", flat(fields["acc_w0"]) + " " + flat(fields["acc_w1"]) + " " + flat(fields["acc_b0"]) + " " + flat(fields["acc_b1"]) + " " + flat(fields["turn"]), [
        "Current deterministic evidence is the final official Round-16 runtime receipt",
        "EV-RUNTIME-D7-CALLS.json",
        "calls 1–6",
        "Current boundary evidence is the final official Round-16 boundary receipt",
        "EV-BOUND-F05.json for EXT-F05",
        "P4 / EXT-F05 external host limit: current boundary evidence is the final official Round-16 EV-BOUND-F05",
        "all 16 emitted predicates true",
        "Current deterministic runtime evidence is the final official Round-16 EV-RUNTIME-D7-CALLS only when emitted and audited on the exact frozen Round-16 source tree",
        "all 209 emitted predicates true",
    ])
    require("stop R16 D08 external only", flat(fields["stop"]), [
        "Current boundary evidence for the separate product-scope external limit is the final official Round-16 EV-BOUND-D08",
        "all 11 emitted predicates true",
        "shadow, blocked and ineligible",
        "not promoted by evidence",
    ])

    # ---- Negative controls: the canonical constraints cannot be replaced by overclaims. ----
    ELIG = "Promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts."
    FALSE_ELIG = "Promotion eligibility is verified and computed by the evidence audit and tests."
    for label, surface in (("README", readme), ("DSH", dsh), ("veto", flat(fields["veto"]))):
        n = surface.count(ELIG)
        assert n >= 1, label
        mutated = surface.replace(ELIG, FALSE_ELIG, 1)
        assert FALSE_ELIG in mutated and mutated.count(ELIG) == n - 1
        assert _missing(readme, [FALSE_ELIG]) and _missing(dsh, [FALSE_ELIG])
    PLAN_ELIG = "promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts"
    assert current.count(PLAN_ELIG) == 1
    bad_plan = current.replace(PLAN_ELIG, "promotion eligibility is automatically computed and verified by the evidence audit", 1)
    assert _missing(bad_plan, [PLAN_ELIG]) and "automatically computed and verified by the evidence audit" in bad_plan
    for label, surface in (("README", readme), ("DSH", dsh), ("merge_w", scope16), ("veto", flat(fields["veto"]))):
        assert ("not complete output capture or universal signal immunity." in surface) or ("not universal asynchronous-signal safety or process-tree containment." in surface), label
        assert "complete output capture and universal signal immunity" not in surface, label
        assert "guarantees universal asynchronous-signal safety" not in surface, label
        assert "processTreeSupervised: true" not in surface and "processTreeSupervised:true" not in surface, label
    immunity = "this is not complete output capture or universal signal immunity."
    assert readme.count(immunity) == 1 and dsh.count(immunity) == 1
    bad_readme = readme.replace(immunity, "this is complete output capture and universal signal immunity.", 1)
    assert _missing(bad_readme, [immunity])
    scope_immunity = "this is not universal asynchronous-signal safety or process-tree containment."
    assert scope16.count(scope_immunity) == 1
    bad_scope = scope16.replace(scope_immunity, "this guarantees universal asynchronous-signal safety and process-tree containment.", 1)
    assert _missing(bad_scope, [scope_immunity])
    # Stale proof generations and R15's superseded re-raise exception are not current.
    assert "Round-15 EV-RUNTIME-F01-ARMS receipt only when emitted and audited on the exact frozen Round-16" not in readme
    assert "Pre-cleanup wait interruption is likewise converted to ProcessCleanupError with accurate proof, not the former original-exception re-raise." in readme
    assert "pre-cleanup wait interruption is converted to ProcessCleanupError with accurate proof instead of the former original-exception re-raise." in dsh
    assert "Interruption while waiting for an owned command no longer re-raises the original exception" in plan
    assert "when cleanup completes without interruption and the leader has been reaped it re-raises the original exception" not in readme + dsh + current
    assert "Revision 18 is the controlling Round-16 truth reconciliation" in plan[:historic26]
    # Reopened test-only candidate truth: old suite numbers are obsolete and the four-test census is exact; the correction is never promoted to production or official evidence.
    for label, surface in (("README", readme), ("DSH", dsh), ("plan", current)):
        assert "93 passed" not in surface and "100.62 seconds" not in surface, label
        assert "97 passed" in surface and "98.97 seconds" in surface, label
        assert "adds four collected tests and changes no production receipt behavior" in surface, label
    assert readme.count("97 passed") == 1 and dsh.count("97 passed") == 2 and current.count("97 passed") == 2
    assert "1,417 tests" in current and "1,413 candidate pin" in current and "not official evidence" in current
    assert "test-fixture semantics, not production supervisor behavior or an installed-host/runtime-witness arm" in current
    # Negative controls: rewording the fixture correction as a production or official change is rejected.
    fixture_truth = "The accepted correction is confined to owned evidence tests and adds no production receipt behavior."
    assert current.count(fixture_truth) == 1
    bad_fixture = current.replace(fixture_truth, "The accepted correction changes production receipt behavior and supplies official evidence.", 1)
    assert _missing(bad_fixture, [fixture_truth]) and "supplies official evidence" in bad_fixture
    old_stage_truth = "Every pre-KILL stage retains its liveness assertion because SIGKILL has not yet been delivered there."
    assert current.count(old_stage_truth) == 1
    bad_stage = current.replace(old_stage_truth, "Every pre-KILL stage asserts the writer is already dead.", 1)
    assert _missing(bad_stage, [old_stage_truth])
