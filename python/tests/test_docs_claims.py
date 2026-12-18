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
    """Round-17 truth: receipt report authority, turn-stop origin attribution and separate product hardening."""
    readme = _plain(_page("README.md"))
    dsh = _plain(_page("docs/platforms/dsh.md"))
    plan = _plain(_page("docs/plans/dsh-behavioral-parity-remediation.md"))

    def require(label: str, surface: str, claims: Iterable[str]) -> None:
        missing = _missing(surface, claims)
        assert not missing, label + " missing:\n" + "\n".join(missing)

    # ---- Plan Revision 19: section 28 controls; section 27 is past history. ----
    assert plan.startswith("# DSH Behavioral Parity Remediation Plan (Revision 19)")
    assert plan.count("Revision 19 and Section 28 control") == 3
    historic = plan.index("## 27. Revision 18 Addendum")
    current = plan.index("## 28. Revision 19 Addendum")
    assert historic < current
    assert plan.count("## 27. Revision 19 Addendum") == 0
    assert plan.count("## 28. Revision 19 Addendum") == 1
    assert plan.startswith("## 27. Revision 18 Addendum", historic)
    history = plan[historic:current]
    require("plan historical section 27", history, [
        "(historical; superseded by Revision 19 §28)",
        "Revision 18 was the controlling Round-16 truth reconciliation",
        "under plan revision 18 and audit run final-round16-",
        "it is never evidence, an oracle or source truth.",
    ])
    require("plan current section 28", plan[current:], [
        "Revision 19 is the controlling Round-17 truth reconciliation.",
        "It does not patch or replace the externally supplied installed 0.3.0-rc.4 host.",
        "D7 and acceptance_stall_launcher remain shadow, blocked and ineligible; EXT-F05 remains closed_documented_external_limit.",
        "promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts.",
        "Missing, stale, unaudited or mismatching evidence supplies no current proof and cannot justify eligible: true; stale evidence never rewrites live gate behavior.",
        "The static eligible: true declaration on merge_guard_pre is justified only when the final official emitted-and-audited Round-17 EV-RUNTIME-F01-ARMS receipt is bound to the exact frozen Round-17 source tree",
        "all emitted predicates true and its full emitted arm matrix matched pinned-hook expectations.",
        "The deterministic runtime-witness generation contract remains 68 owned receipts (63 fresh-equivalent and five fresh L8, with 67 matches and the one honest bounded divergence EV-L8-016) plus seven additive boundary receipts, 75 total",
        "D7 retains its deterministic 209 emitted predicates; fresh F05 becomes 18 emitted predicates; D08 remains 11, F04 32, F07 25",
        "Actual measured counts are only those in the final emitted and audited Round-17 receipts, never anticipated counts or Round-16 or earlier values.",
        "The excluded claims sidecar, when separately authorized after final freeze and emission, is only a supplementary Round-17 witness/provenance snapshot under plan revision 19 and audit run final-round17- plus the first eight live source-fingerprint characters; it is never evidence, an oracle or source truth.",
        "Dynamic tests derive the live fingerprint and read actual emitted receipts, never hardcode a prospective commit, fingerprint or artifact hash, and freshness failures are never suppressed.",
        "The Round-17 hermetic Python collect-only census measured 1,477 tests, up from the Round-16 reopened measured 1,417, and the owned evidence ledger pins that measured count; candidate execution counts remain non-official observations; no fresh complete Round-17 passing runtime-witness count or official predicate total is asserted here.",
    ])
    require("plan accepted reporting authority", plan, [
        "Ordinary stdout is staged in memory; SIGTERM is masked for emission; handled or pending OS signals and ownership proof are checked; handled or deferred SIGTERM dominates ordinary success or errors including the emit step; and ordinary output is withheld whenever termination was observed or proof is unavailable.",
        "Cleanup-failure reporting masks SIGTERM, retries structured JSON serialization and uses a failsafe when retries exhaust.",
        "The prior broad RuntimeError pass-through is narrowed to cleanup-classified ProcessCleanupError only; raw RuntimeError or another unexpected BaseException at wait, finalization or reporting checkpoints enters bounded anchored cleanup and produces a truthful ProcessCleanupError or embedded reserved exit 86.",
        "A public ProcessCleanupError reports owned_group_verified: True only from a fresh verified drain, actual reap, or an early ordinary failure before the child started; wrappers copy or conservatively downgrade that proof; the producer propagates verified versus unconfirmed diagnostics and always preserves scratch; exit 86 remains reserved.",
        "Only catchable handled SIGTERM and injected BaseException at controlled checkpoints are covered, not SIGKILL, os._exit, native crash, direct file-descriptor writes, hard termination or universal asynchronous-signal safety.",
        "A narrow final ordinary-stdout underlying-delivery race remains inherent.",
        "Internal bounds and deadlines are implementation limits, not public timing guarantees.",
    ])
    plan_current = plan[current:]
    plan_history = plan[historic:current]
    # Explicit retained proof/limits assertions, not only grouped presence checks.
    assert "Ordinary stdout is staged in memory; SIGTERM is masked for emission;" in plan_current
    assert "handled or deferred SIGTERM dominates ordinary success or errors including the emit step" in plan_current
    assert "ordinary output is withheld whenever termination was observed or proof is unavailable." in plan_current
    assert "Cleanup-failure reporting masks SIGTERM, retries structured JSON serialization and uses a failsafe when retries exhaust." in plan_current
    assert "The prior broad RuntimeError pass-through is narrowed to cleanup-classified ProcessCleanupError only;" in plan_current
    assert "raw RuntimeError or another unexpected BaseException at wait, finalization or reporting checkpoints enters bounded anchored cleanup" in plan_current
    assert "produces a truthful ProcessCleanupError or embedded reserved exit 86." in plan_current
    assert "A public ProcessCleanupError reports owned_group_verified: True only from a fresh verified drain, actual reap, or an early ordinary failure before the child started;" in plan_current
    assert "wrappers copy or conservatively downgrade that proof; the producer propagates verified versus unconfirmed diagnostics and always preserves scratch; exit 86 remains reserved." in plan_current
    assert "Only catchable handled SIGTERM and injected BaseException at controlled checkpoints are covered, not SIGKILL, os._exit, native crash, direct file-descriptor writes, hard termination or universal asynchronous-signal safety." in plan_current
    assert "A narrow final ordinary-stdout underlying-delivery race remains inherent." in plan_current
    assert "Internal bounds and deadlines are implementation limits, not public timing guarantees." in plan_current
    assert "anchored TERM, grace and KILL under fixed absolute deadlines never reset" in plan_current
    assert "finite interruption budgets fail closed as unverified ProcessCleanupError with preserved scratch beside possibly live owned processes that may need external operator cleanup" in plan_current
    assert "interrupted verified drain or reap reports failure with verified proof rather than success." in plan_current
    assert "Strict UTF-8 snapshots fail closed;" in plan_current
    assert "a racing PermissionError permits drained success only after a fresh anchored snapshot shows an exited or zombie leader with zero live non-zombie same-group members" in plan_current
    assert "Unverified PGIDs are never numeric-signalled; there is no numeric liveness or signal after leader reaping and no fallback." in plan_current
    assert "Receipt metadata remains processGroupSupervised: True, processGroupAnchoring: identity_anchored_non_reaping_unreaped_leader and processGroupScope for the verified fresh owned group only, with no broader process-tree guarantee or processTreeSupervised claim." in plan_current
    assert "Detached setsid/start_new_session descendants remain outside receipt cleanup, a detached pipe holder surfaces OwnedProcessTimeout rather than false success, and ps lstart is a coarse portable textual marker, not pidfd or cgroup ownership." in plan_current
    assert "re-raises the original exception" not in plan_current
    # The accepted R16 lifecycle and fixture-scoped coverage remain visible only as dated history.
    assert "The embedded probe runner installs a signal handler only for catchable SIGTERM and only when run as __main__; module import installs or calls no signal handler, and the outer producer performs no signal.signal installation." in plan_history
    assert "Protection covers catchable, handled SIGTERM or injected BaseException at those controlled checkpoints, not universal asynchronous safety: SIGKILL, os._exit, native crashes, hard termination and detached setsid/start_new_session descendants remain outside." in plan_history
    assert "This is not infinite retry and never ordinary success." in plan_history
    assert "owned_group_verified: True is propagated only when that proof was actually obtained, accurately through normal, timeout, setup, waiting, finalization and reserved-exit reporting paths." in plan_history
    assert "Interruption while waiting for an owned command no longer re-raises the original exception: cleanup and reaping are performed, and the outcome is converted to structured cleanup failure with accurate proof." in plan_history
    assert "Internal retry bounds and deadlines are implementation limits, not public numeric timing guarantees or a claim of universal signal immunity." in plan_history
    assert "**Separate Round-16 adapter-support hardening — not receipt supervision.**" in plan_history
    assert "Stale temporary cleanup runs only in the validated private directory and only unlinks regular files owned by the same UID older than one hour; it skips symlinks, foreign entries and fresh names, so planted predictable legacy temporary symlink names cannot redirect cleanup or victim files." in plan_history
    assert "Task-mirror path handling normalizes string task ids by trimming at every public boundary so padded ids map to one canonical filename for reads, writes, derived blocks, claim-completion and removal, never padded names." in plan_history
    assert "**Round-16 test-only fixture timing and cleanup correction.**" in plan_history
    require("plan origin gate", plan, [
        "Round 17 adds an optional additive gate naming the actual emitting hook to validated v2 turn_stop only.",
        "The wire gate is absent or null for legacy attribution, which remains wire-valid but unattributed and carries no authority, guidance or steering suppression.",
        "A present gate must be a nonblank string of at most 200 Unicode code points (TURN_STOP_GATE_MAX_CHARS; astral characters count as one code point each); a non-string, empty, whitespace-only or overlong gate rejects the whole envelope.",
        "turnStopOf returns only {continue:false, stopReason, gate:string|null}; turnStopAttribution uses only the validated stop directive's own gate and never infers origin from meta.hook, a deny or block rule/gate, fallback metadata or stop text.",
        "The current Python decoder stamps the actual registered hook argument as gate on every decoded v2 stop, including a stop with the generated missing-reason fallback.",
        "The engine fold keeps the first winning stop directive and its own gate; a later authored stop replacing an earlier fallback carries that later winning hook's own gate.",
        "Version-1 wire bytes are unchanged and cannot carry turn_stop.",
        "Pre-execute policy is per-origin: an enforced origin appends bounded PACT_TURN_STOP_GUIDANCE once only to an existing enforced strict deny and logs turn_stop_requested shadowed:false, never fabricating a deny or guidance when no enforced deny exists; a shadow origin logs structured requested shadowed:true diagnostic only, never guides the enforced deny or alters unrelated enforced decisions; off is silent; a missing origin logs distinct bounded turn_stop_unattributed with gate:null and gives no guidance or suppression.",
        "Fresh D7 validation requires the real additive gate naming acceptance_stall_launcher and positively rejects missing, null, blank, overlong, non-string, wrong-origin and cross-mode-differing gates while preserving its deterministic 209-predicate contract",
        "the fresh controlled rc4 probe exercises 14 checks and the R17 F05 boundary receipt contract carries 18 emitted predicates, adding two positive attribution controls beyond the historical 16.",
        "This is structured intent and diagnostic guidance only: no installed live host or model turn is ended gracefully.",
    ])
    require("plan separate product hardening", plan, [
        "State_paths atomic writes retain predictable normal temporary names only while the component fits, and otherwise shorten only the temporary name to a hidden compact 128-bit-random same-directory name while leaving target and returned paths unchanged.",
        "Automatic compact-name collision fails closed as typed STATE_PATH_UNSAFE without replacing or deleting the existing entry; explicit legacy temporarySuffix behavior, including its slash/backslash/NUL rejection, is unchanged.",
        "Task-mirror ids are bounded to at most 250 trimmed safe characters at every public boundary and canonical writes use that trimmed id for both path and payload, so padded forms map to one canonical file and never mint padded filenames.",
        "Dependency references retain only valid canonical ids in original order including duplicates and drop invalid, non-string or overlong entries without coercion.",
        "Inverse blocks derive only from valid sibling references.",
        "Canonical writes normalize id, blockedBy and blocks while leaving writeScopes untouched; invalid reads stay {}, removals stay quiet, absent claims no-op and invalid nonempty claims throw.",
        "These product-support changes are separate from receipt supervision and change no installed host, gate verdict, parity verdict or promotion status.",
    ])
    assert "shorten only the temporary name to a hidden compact 128-bit-random same-directory name while leaving target and returned paths unchanged" in plan_current
    assert "Automatic compact-name collision fails closed as typed STATE_PATH_UNSAFE without replacing or deleting the existing entry" in plan_current
    assert "explicit legacy temporarySuffix behavior, including its slash/backslash/NUL rejection, is unchanged." in plan_current
    assert "Task-mirror ids are bounded to at most 250 trimmed safe characters at every public boundary" in plan_current
    assert "Dependency references retain only valid canonical ids in original order including duplicates and drop invalid, non-string or overlong entries without coercion." in plan_current
    assert "Inverse blocks derive only from valid sibling references." in plan_current
    assert "Canonical writes normalize id, blockedBy and blocks while leaving writeScopes untouched; invalid reads stay {}, removals stay quiet, absent claims no-op and invalid nonempty claims throw." in plan_current
    assert "These product-support changes are separate from receipt supervision and change no installed host, gate verdict, parity verdict or promotion status." in plan_current
    # No stale current-sounding claims in controlling prose.
    assert "binding to that exact frozen Round-16 source tree" not in plan
    assert "normally still re-raises" not in plan[:historic]
    assert "Round-17 adds strict optional origin-gate attribution" in plan[:historic]

    # ---- README: conditional eligibility, R17 reporting and separate support hardening. ----
    require("README proof and supersession", readme, [
        "Current proof is the final official Round-17 EV-RUNTIME-F01-ARMS receipt only when emitted and audited on the exact frozen Round-17 source tree: schemaVersion 2, comparison.result: match, all emitted predicates true and its full emitted arm matrix matched pinned-hook expectations, bound to that source.",
        "Missing, stale, unaudited or mismatching evidence supplies no current proof.",
        "The Round-16 official, the Round-15 official, the Round-14 official, the Round-13 official, the Round-12 official, the Round-11 official, the Round-10 official, the Round-9 official, the Round-8 official, the Round-7 official, the Round-6 official, the Round-5 staged (never official), Round-4 official, Round-3 official, Round-2, Round-1 rc.3 and flat-only receipts are superseded historical evidence and cannot retain eligibility.",
        "Round-17 centralizes embedded receipt report classification with accurate ownership-proof propagation, adds strict validated optional origin-gate attribution and per-origin policy for v2 turn_stop, bounds and canonicalizes task ids and dependency references, makes overlong atomic temporary names compact and fail-closed, and tightens fresh D7/F05 validator gates; it adds no installed-host runtime or runtime-witness behavior, no runtime predicate or arm, and retains the emitted deterministic receipt contract with updated fresh validator coverage.",
        "The D7 runtime receipt retains its 209 predicates.",
        "The fresh controlled rc4 F05 boundary probe exercises 14 checks and the Round-17 F05 boundary receipt carries 18 emitted predicates, adding two positive attribution controls beyond the historical 16; historical Round-16 evidence remains 16 and is never substituted for current proof.",
        "For Round-17 receipt-report classification, origin-gate, task/atomic-path and D7/F05 validator hardening, the evidence-core owner reported the owned evidence suite candidate at 129 passed in 106.03 seconds with one third-party warning.",
        "These are dated, scoped development observations only; neither those owner reports nor the earlier candidate observations are official evidence or receipt predicates.",
    ])
    require("README governance", readme, [
        "Promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts.",
        "The generic evidence audit validates receipt, schema, manifest, inventory, archive and closure structure only; it never reads gate-matrix.json or checks per-receipt gate coverage or promotion eligibility.",
        "gates.py checks static parity/blocker consistency only, not measured evidence coverage.",
        "stale evidence never rewrites live gate behavior",
        "retained through Round-17, while leaving native/model-facing values untouched.",
    ])
    require("README receipt report authority", readme, [
        "Round-17 updates receipt report authority and ownership-proof propagation while retaining identity-anchored, non-reaping cleanup and the Round-16 interruption lifecycle.",
        "The embedded runner uses one reporting classification and emission authority: ordinary stdout is staged in memory, SIGTERM is masked for emission, handled or pending OS signals and ownership proof are checked, and handled or deferred SIGTERM dominates ordinary success or errors including the emit step; ordinary output is withheld whenever termination was observed or proof is unavailable.",
        "The prior broad RuntimeError pass-through is narrowed to cleanup-classified ProcessCleanupError only; raw RuntimeError or other unexpected BaseException at wait, finalization or reporting checkpoints enters bounded anchored cleanup and produces a truthful ProcessCleanupError or embedded reserved exit 86.",
        "A public ProcessCleanupError has owned_group_verified True only from a fresh verified drain, actual reap, or an early ordinary failure before the child started; wrappers copy or conservatively downgrade that proof, the producer propagates verified versus unconfirmed diagnostics and always preserves scratch, and exit 86 stays reserved.",
        "Only catchable handled SIGTERM and injected BaseException at controlled checkpoints are covered; SIGKILL, os._exit, native crash, direct file-descriptor writes and hard termination remain outside it.",
        "A narrow final ordinary-stdout underlying-delivery race remains inherent, and Python handlers are not universal asynchronous-signal safety.",
        "Internal retry bounds and deadlines are implementation limits, not public timing guarantees, and this is not universal process-tree containment.",
        "the embedded runner reports cleanup failure as structured JSON with reserved exit 86, including handled catchable interruption, and it installs no SIGTERM handler on module import.",
        "processGroupSupervised: true, processGroupAnchoring: identity_anchored_non_reaping_unreaped_leader and processGroupScope for that verified fresh group only, with no broader process-tree guarantee.",
    ])
    require("README separate product hardening", readme, [
        "Round-17 also extends the separate adapter-support hardening with no gate verdict, parity claim or promotion change.",
        "Confined atomic state writes retain predictable normal temporary names only while the component fits, and otherwise shorten only the temporary name to a hidden compact 128-bit-random same-directory name while leaving target and returned paths unchanged",
        "automatic compact-name collision fails closed as typed STATE_PATH_UNSAFE without replacing or deleting the existing entry, and explicit legacy temporarySuffix behavior is unchanged.",
        "Task-mirror ids are bounded to at most 250 trimmed safe characters; dependency references retain only valid canonical ids in original order including duplicates and drop invalid, non-string or overlong entries without coercion, inverse blocks derive only from valid sibling references, and canonical writes normalize id, blockedBy and blocks while leaving writeScopes untouched.",
        "Earlier Round-16 forge-readiness private-directory repair, unpredictable atomic write, symlink and foreign-entry refusal, one-hour stale-temp cleanup restricted to regular same-UID files, nonfatal readiness warning, legacy returned-path alias and case-insensitive Git remote section/key parsing with exact remote-name fallback remain retained",
        "The runtime-witness supervisor separately samples the process table continuously at a default 100 ms interval.",
    ])

    # ---- DSH: dated status, receipt scope, turn-stop attribution and limits. ----
    require("DSH current status", dsh, [
        "**Round-17 final evidence status.** Current official evidence is the final Round-17 evidence generation only when emitted and audited on the exact frozen Round-17 source tree.",
        "The Round-16 official, the Round-15 official, the Round-14 official, the Round-13 official, the Round-12 official, the Round-11 official, the Round-10 official, the Round-9 official, Round-8 official, Round-7 official, Round-6 official, Round-5 staged (never official) and Round-4/older receipts are superseded historical evidence and cannot retain eligibility.",
        "Round-17 adds strict optional origin-gate attribution on v2 turn_stop with per-origin policy handling in the adapter/Python contract and runtime, bounds and canonicalizes task-mirror ids and dependency references while making overlong atomic temporary names compact and fail-closed in adapter support code, and centralizes receipt report classification with accurate ownership-proof propagation and strict fresh D7/F05 validator gates in owned evidence tooling, with no installed host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-16 adds record-only receipt interruption checkpoints",
        "Round-17 centralizes embedded receipt report classification with accurate ownership-proof propagation, adds strict validated optional origin-gate attribution and per-origin policy for v2 turn_stop, bounds and canonicalizes task ids and dependency references, makes overlong atomic temporary names compact and fail-closed, and tightens fresh D7/F05 validator gates; it adds no installed-host adapter runtime or runtime-witness behavior, no runtime predicate or arm, retains the D7 runtime receipt at 209 predicates",
        "The fresh controlled rc4 F05 probe exercises 14 checks and the Round-17 F05 boundary receipt carries 18 emitted predicates, adding two positive attribution controls beyond the historical 16; historical Round-16 evidence remains 16 and is never substituted for current proof.",
        "retained through Round-17, keeps hook-facing TaskCreate truthful without shadowing TaskUpdate disk fallback.",
        "The excluded claims sidecar is a supplementary Round-17 witness/provenance snapshot bound to the final official emitted-and-audited Round-17 generation when current, under plan revision 19 with audit run name final-round17- plus the first eight hexadecimal characters of the current frozen source fingerprint; it is never evidence, an oracle or a source of truth for the tracked matrices.",
        "scoped through Round-17).** Argument and installed-result admission are descriptor-only plain JSON",
    ])
    assert dsh.count("evidence suite candidate at 129 passed in 106.03 seconds with one third-party warning, as a dated, scoped development observation only; no fresh complete Round-17 passing count is claimed here and that owner report is neither official evidence nor receipt predicate.") == 2
    require("DSH governance", dsh, [
        "Promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts.",
        "The generic evidence audit validates receipt, schema, manifest, inventory, archive and closure structure only; it never reads gate-matrix.json or checks per-receipt gate coverage or promotion eligibility.",
        "gates.py checks static parity/blocker consistency only, not measured evidence coverage.",
    ])
    require("DSH origin gate and per-origin policy", dsh, [
        "optional additive gate to the v2 turn_stop directive naming the hook that authored the stop.",
        "Absence or null on legacy wire remains schema-valid and unattributed: it carries no authority, guidance or steering suppression.",
        "When present it must be a nonblank string of at most 200 Unicode code points (TURN_STOP_GATE_MAX_CHARS), counted by code points like the reason, or the whole envelope is rejected.",
        "The adapter's turnStopOf returns only {continue: false, stopReason, gate} with gate a string or null",
        "A stop with missing or null attribution logs distinct bounded turn_stop_unattributed with gate: null and no guidance or suppression.",
        "a shadow origin logs requested with shadowed: true and hostAlreadyStopping: true then continues the existing block policy",
        "Fresh D7 acceptance for acceptance_stall_launcher requires the real additive gate on the validated v2 stop and rejects missing, null, blank, overlong, non-string, wrong-origin or cross-mode-differing gates; it verifies controlled calls 1–6, shadow never steering enforcement, and structured intent plus diagnostic guidance only.",
        "Fresh F05 boundary validation likewise requires the real additive gate.",
        "No installed live host or model turn is ended gracefully: D7 remains shadow, blocked and ineligible, and EXT-F05 remains the documented external host limit without a graceful turn-end control channel.",
    ])
    require("DSH receipt authority and product hardening", dsh, [
        "The embedded runner uses one reporting classification and emission authority: ordinary stdout is staged in memory, SIGTERM is masked for emission, handled or pending OS signals and ownership proof are checked, and handled or deferred SIGTERM dominates ordinary success or errors including the emit step; ordinary output is withheld whenever termination was observed or proof is unavailable.",
        "A public ProcessCleanupError has owned_group_verified True only from a fresh verified drain, actual reap, or an early ordinary failure before the child started",
        "Only catchable handled SIGTERM and injected BaseException at controlled checkpoints are covered; SIGKILL, os._exit, native crash, direct file-descriptor writes and hard termination remain outside it.",
        "A narrow final ordinary-stdout underlying-delivery race remains inherent, and Python handlers are not universal asynchronous-signal safety.",
        "Round-17 also extends the separate adapter-support hardening with no gate verdict, parity claim or promotion change.",
        "automatic compact-name collision fails closed as typed STATE_PATH_UNSAFE",
        "Task-mirror ids are bounded to at most 250 trimmed safe characters",
        "Round-17 also extends the separate adapter-support hardening with no gate verdict, parity claim or promotion change.",
        "**Product-scope limit: SubagentStop validation on DSH.** DSH has no SubagentStop control channel",
    ])
    assert readme.count("Pre-cleanup wait interruption is likewise converted to ProcessCleanupError with accurate proof, not the former original-exception re-raise.") == 1
    assert "one reporting classification and emission authority" in readme
    assert "handled or deferred SIGTERM dominates ordinary success or errors including the emit step" in readme
    assert "ordinary output is withheld whenever termination was observed or proof is unavailable." in readme
    assert "wrappers copy or conservatively downgrade that proof, the producer propagates verified versus unconfirmed diagnostics and always preserves scratch, and exit 86 stays reserved." in readme
    assert "Cleanup-failure reporting masks SIGTERM, retries structured JSON serialization and uses a failsafe when retries exhaust." in readme
    assert "Process snapshots decode strictly as UTF-8 and fail closed;" in readme
    assert "Internal retry bounds and deadlines are implementation limits, not public timing guarantees, and this is not universal process-tree containment." in readme
    assert "The runtime-witness supervisor separately samples the process table continuously at a default 100 ms interval." in readme
    assert "The embedded runner uses one reporting classification and emission authority:" in dsh
    assert "handled or deferred SIGTERM dominates ordinary success or errors including the emit step" in dsh
    assert "ordinary output is withheld whenever termination was observed or proof is unavailable." in dsh
    assert "Cleanup-failure reporting masks SIGTERM, retries structured JSON serialization and uses a failsafe when retries exhaust." in dsh
    assert "prior broad RuntimeError pass-through is narrowed to cleanup-classified ProcessCleanupError only" in dsh
    assert "raw RuntimeError or other unexpected BaseException at wait, finalization or reporting checkpoints enters bounded anchored cleanup and produces a truthful ProcessCleanupError or embedded reserved exit 86." in dsh
    assert "public ProcessCleanupError has owned_group_verified True only from a fresh verified drain, actual reap, or an early ordinary failure before the child started" in dsh
    assert "wrappers copy or conservatively downgrade that proof, the producer propagates verified versus unconfirmed diagnostics and always preserves scratch, and exit 86 stays reserved." in dsh
    assert "Cleanup-failure reporting masks SIGTERM" in dsh and "A narrow final ordinary-stdout underlying-delivery race remains inherent, and Python handlers are not universal asynchronous-signal safety." in dsh
    assert "Retained Round-14 to Round-16 boundaries: cleanup attempts use anchored TERM, grace and KILL under fixed absolute deadlines never reset" in dsh
    assert "finite interruption budgets fail closed as unverified ProcessCleanupError with preserved scratch beside possibly live owned processes that may need external operator cleanup" in dsh
    assert "interrupted verified drain or reap reports failure with verified proof rather than success." in dsh
    assert "Process snapshots decode strictly as UTF-8 and fail closed;" in dsh
    assert "racing PermissionError permits drained success only after a fresh anchored snapshot shows an exited or zombie leader with zero live non-zombie same-group members" in dsh
    assert "other signal errors fail closed; unverified PGIDs are never numeric-signalled and there is no numeric liveness or signal after leader reaping and no fallback." in dsh
    assert "Internal retry bounds and deadlines are implementation limits, not public timing guarantees, and this is not universal process-tree containment." in dsh
    assert "Round-17 separately updates the v2 turn_stop origin-gate contract and adapter policy." in dsh
    assert "Confined atomic state writes retain predictable normal temporary names only while the component fits" in dsh
    assert "automatic compact-name collision fails closed as typed STATE_PATH_UNSAFE without replacing or deleting the existing entry, and explicit legacy temporarySuffix behavior is unchanged." in dsh
    assert "canonical padded-id task operations, quiet invalid reads and removals, absent-claim no-ops and fail-closed invalid nonempty claims." in dsh
    assert "processTreeSupervised: true" not in readme + dsh + plan
    assert "the Round-17 F05 boundary receipt carries 16" not in readme + dsh
    assert "Round-16 final evidence status" not in readme + dsh

    # ---- Machine matrices carry the same Round-17 contract and dated history. ----
    gate = json.loads(_page("docs/conformance/gate-matrix.json"))
    claim = json.loads(_page("docs/conformance/claim-matrix.json"))
    merge_w = _plain(gate["rows"][0]["witness"][0])
    merge_s = _plain(gate["rows"][0]["sideEffects"][1])
    worktree = _plain(gate["rows"][5]["witness"][2])
    d7_witness = _plain(gate["rows"][11]["witness"][0])
    d7_boundary = _plain(gate["rows"][11]["promotion"]["blockedBy"][0])
    d7_runtime = _plain(gate["rows"][12]["witness"][0])
    f05_boundary = _plain(gate["rows"][12]["witness"][1])
    ext_f05 = _plain(gate["rows"][12]["promotion"]["blockedBy"][0])
    d7_again = _plain(gate["rows"][12]["promotion"]["blockedBy"][1])
    veto = _plain(claim["capabilities"]["control.tool.veto"]["honestLimit"])
    turn = _plain(claim["capabilities"]["control.turn.block"]["honestLimit"])
    stop = _plain(claim["capabilities"]["event.agent.stop"]["honestLimit"])
    fields = {
        "merge witness": merge_w, "merge side effects": merge_s, "worktree": worktree,
        "D7 promotion witness": d7_witness, "D7 promotion boundary": d7_boundary,
        "D7 runtime": d7_runtime, "F05 boundary": f05_boundary, "EXT-F05": ext_f05, "D7 repeated": d7_again,
        "claim veto": veto, "claim turn block": turn, "claim agent stop": stop,
    }
    invalidation = "Round-17 adds strict optional origin-gate attribution on v2 turn_stop with per-origin policy handling in the adapter/Python contract and runtime, bounds and canonicalizes task-mirror ids and dependency references while making overlong atomic temporary names compact and fail-closed in adapter support code, and centralizes receipt report classification with accurate ownership-proof propagation and strict fresh D7/F05 validator gates in owned evidence tooling, with no installed host patch, no graceful-turn-end claim and no gate verdict or promotion changes;"
    for label, surface in fields.items():
        require(label, surface, [invalidation, "Round-16 adds record-only receipt interruption checkpoints", "Round-16 official", "Round-17"])
        assert "final official Round-16" not in surface, label
        assert "final-round16-" not in surface, label
        assert "plan revision 18" not in surface, label
        assert "SIGTERM unwinding are preserved" not in surface, label
        assert "normally still re-raises" not in surface, label
    require("matrix receipt reporting authority round-trip", merge_w + " " + veto, [
        "the embedded runner reports cleanup failure as structured JSON with reserved exit 86, including handled catchable interruption, and it installs no SIGTERM handler on module import.",
        "Round-17 updates receipt report authority and ownership-proof propagation",
    ])
    require("matrix merge witness Round-17 contract", merge_w, [
        "Its human-maintained static eligible:true declaration is justified only when the final official runtime receipt",
        "all emitted predicates true and its full emitted arm matrix matched pinned-hook expectations",
        "Round-17 separately updates the v2 turn_stop origin-gate contract and adapter policy.",
        "this is not universal process-tree containment.",
    ])
    require("matrix claim veto governance", veto, [
        "Only the final official emitted-and-audited Round-17 EV-RUNTIME-F01-ARMS receipt on the exact frozen Round-17 source tree establishes the current condition",
        "It is static governance metadata, not a dynamically computed result",
        "retained through Round-17",
        "this is not universal process-tree containment.",
    ])
    require("matrix merge approval", merge_s, [
        "Only the final official emitted-and-audited Round-17 EV-RUNTIME-F01-ARMS receipt on the exact frozen Round-17 source tree",
        "cannot support eligible:true",
        "Round-16 official",
    ])
    require("matrix worktree boundary", worktree, ["the final official Round-17 boundary receipt is the only current receipt proof", "worktree_guard remains shadow, blocked and ineligible"])
    require("matrix D7 external D08 witness", d7_witness, [
        "The current boundary proof condition is the final official Round-17 boundary receipt",
        "shadow, blocked and ineligible", "the adapter emits no runtime warning", "documentation-level only",
    ])
    require("matrix D08 boundary", d7_boundary, ["final official Round-17 EV-BOUND-D08", "all 11 emitted predicates true"])
    require("matrix D7 runtime rows", d7_runtime + " " + d7_again, [
        "per-origin", "all 209 emitted predicates true", "shadow, parity blocked and ineligible",
        "final official Round-17 EV-RUNTIME-D7-CALLS",
    ])
    require("matrix F05 boundary", f05_boundary, ["all 18 emitted predicates true", "identical mirror boundaries/ext-f05.json regenerated from the same evidence"])
    require("matrix EXT-F05 external limit", ext_f05, [
        "all 18 emitted predicates true", "final official Round-17 EV-BOUND-F05",
        "closed_documented_external_limit", "stays shadow, parity blocked and ineligible",
    ])
    require("matrix turn block boundary", turn, ["all 18 emitted predicates true", "final official Round-17 EV-BOUND-F05", "closed_documented_external_limit"])
    require("matrix D08 stop", d7_witness + " " + stop, [
        "all 11 emitted predicates true", "shadow, blocked and ineligible", "not promoted by evidence",
        "emits no runtime warning", "documentation-level only",
    ])

    # ---- Negative controls: unsupported promotion, old proof or universal safety must bite. ----
    eligibility = "Promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts."
    for label, surface in [("README", readme), ("DSH", dsh), ("veto", veto)]:
        assert eligibility in surface, label
        false_claim = "Promotion eligibility is verified by the evidence audit and tests."
        changed = surface.replace(eligibility, false_claim, 1)
        assert changed.count(eligibility) == surface.count(eligibility) - 1, label
        assert changed.count(false_claim) == surface.count(false_claim) + 1, label
    for label, surface in [("plan", plan), ("README", readme), ("DSH", dsh), ("merge", merge_w), ("veto", veto)]:
        truth = "this is not complete output capture or universal signal immunity." if label == "README" else "this is not universal process-tree containment."
        assert truth in surface, (label, truth)
        bad = surface.replace(truth, "this guarantees universal containment and output delivery.")
        assert _missing(bad, [truth]) and "guarantees universal containment" in bad, label
    old_proof = plan[current:].replace("Round-17 EV-RUNTIME-F01-ARMS", "Round-16 EV-RUNTIME-F01-ARMS", 1)
    assert _missing(old_proof, ["final official emitted-and-audited Round-17 EV-RUNTIME-F01-ARMS"])
    stale_sidecar = plan[current:].replace("final-round17-", "final-round16-", 1)
    assert _missing(stale_sidecar, ["audit run final-round17-"])
    no_gate = plan[current:].replace("Round 17 adds an optional additive gate naming the actual emitting hook to validated v2 turn_stop only.", "v2 turn_stop carries no origin attribution.", 1)
    assert _missing(no_gate, ["Round 17 adds an optional additive gate naming the actual emitting hook to validated v2 turn_stop only."])
    old_eight = readme.replace("carries 18 emitted predicates", "carries 16 emitted predicates", 1)
    assert _missing(old_eight, ["carries 18 emitted predicates"])
    fewer = readme.replace("the Round-15 official, the Round-14 official, ", "", 1)
    assert _missing(fewer, ["The Round-16 official, the Round-15 official, the Round-14 official, the Round-13 official"])
    no_clone = merge_w.replace("its full emitted arm matrix matched pinned-hook expectations", "it did not check the full emitted arm matrix", 1)
    assert _missing(no_clone, ["its full emitted arm matrix matched pinned-hook expectations"])
    # R17-specific negative controls: false audit-computed eligibility and stronger
    # safety/output promises must not satisfy the accepted truth assertions.
    plan_eligibility = "promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts."
    assert plan_current.count(plan_eligibility) == 1
    miscomputed = plan_current.replace(plan_eligibility, "promotion eligibility is automatically computed and verified by the evidence audit.", 1)
    assert _missing(miscomputed, [plan_eligibility]) and "automatically computed and verified by the evidence audit" in miscomputed
    dominance = "handled or deferred SIGTERM dominates ordinary success or errors including the emit step"
    assert dominance in plan_current
    assert _missing(plan_current.replace(dominance, "ordinary output is always delivered regardless of termination", 1), [dominance])
    limited_output = "A narrow final ordinary-stdout underlying-delivery race remains inherent."
    assert limited_output in plan_current
    assert _missing(plan_current.replace(limited_output, "Ordinary stdout delivery has no race and is always complete.", 1), [limited_output])
    readme_withhold = "ordinary output is withheld whenever termination was observed or proof is unavailable."
    assert readme.count(readme_withhold) == 1
    assert _missing(readme.replace(readme_withhold, "ordinary output is always delivered even when termination was observed or proof is unavailable.", 1), [readme_withhold])
    narrowed = "The prior broad RuntimeError pass-through is narrowed to cleanup-classified ProcessCleanupError only;"
    assert narrowed in dsh
    assert _missing(dsh.replace(narrowed, "Every raw RuntimeError is passed through unchanged;"), [narrowed])
    assert "all 801 emitted predicates true" not in readme + dsh
    assert "its full arm matrix of 27 unique arms" not in readme + dsh
    assert "all 801 emitted predicates true" not in merge_w + veto
    assert "not official evidence" in plan_current and "candidate execution counts remain non-official observations" in plan_current
    assert "at 129 passed with one third-party warning in 106.03 seconds, against the earlier Round-16 reported baseline of 97 passed" in plan_current
    assert "93 passed" not in plan_current and "100.62 seconds" not in plan_current and "98.97 seconds" not in plan_current
