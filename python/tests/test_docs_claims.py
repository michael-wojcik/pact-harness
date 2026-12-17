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
    """Round-9 truth: lifecycle/recipient + whole-bundle consent, static eligibility, retained repairs."""
    plan = _plain(_page("docs/plans/dsh-behavioral-parity-remediation.md"))
    readme = _plain(_page("README.md"))
    page = _plain(_page("docs/platforms/dsh.md"))
    gate = json.loads(_page("docs/conformance/gate-matrix.json"))
    claim_doc = json.loads(_page("docs/conformance/claim-matrix.json"))
    merge_w = _plain(gate["rows"][0]["witness"][0])
    merge_s = _plain(gate["rows"][0]["sideEffects"][1])
    worktree = _plain(gate["rows"][5]["witness"][2])
    d08_w = _plain(gate["rows"][11]["witness"][0])
    d08_b = _plain(gate["rows"][11]["promotion"]["blockedBy"][0])
    d7_w = _plain(gate["rows"][12]["witness"][0])
    d7_f05 = _plain(gate["rows"][12]["witness"][1])
    d7_b0 = _plain(gate["rows"][12]["promotion"]["blockedBy"][0])
    d7_b1 = _plain(gate["rows"][12]["promotion"]["blockedBy"][1])
    veto = _plain(claim_doc["capabilities"]["control.tool.veto"]["honestLimit"])
    turn = _plain(claim_doc["capabilities"]["control.turn.block"]["honestLimit"])
    stop = _plain(claim_doc["capabilities"]["event.agent.stop"]["honestLimit"])
    regex = r"/\s*(?:\((?:recommended|推荐)\)|（(?:recommended|推荐)）)\s*$/i"

    assert plan.startswith("# DSH Behavioral Parity Remediation Plan (Revision 11)")
    assert "Revision 11 is the controlling Round-9 truth reconciliation" in plan[:700]

    eligibility_truth = "Promotion eligibility is a human-maintained static declaration in the governance matrix"
    eligibility_audit_limit = "rather than enforced or verified by audit_receipts"
    audit_structure = "The generic evidence audit validates receipt, schema, manifest, inventory, archive and closure structure only"
    audit_no_eligibility = "it never reads gate-matrix.json or checks per-receipt gate coverage or promotion eligibility"
    gates_static = "gates.py checks static parity/blocker consistency only, not measured evidence coverage"
    false_audit_claims = (
        "verified by the evidence audit and tests",
        "verified by the audit and tests",
        "checked by gates.py and verified by the evidence audit and tests",
        "verifies eligibility declarations against actual measured evidence",
        "evidence-audit metadata",
        "declarative evidence-audit",
    )
    invalidation = (
        "Round-9 task lifecycle result/recipient projection corrections, whole-bundle AskUserQuestion duplicate/malformed identity fail-closed and global offered-label collision boundary, and Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 parser, native pwsh normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch, and Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts"
    )

    plan_required = (
        "retains Revision 2 decisions and Revisions 3–10 accuracy corrections where not superseded here",
        "Revision 11 Addendum — Round-9 task lifecycle, native-recipient and whole-bundle consent truth",
        "it does not patch or replace the externally supplied installed 0.3.0-rc.4 host.",
        "These are hook-facing projections only; native/model-facing values and raw native/worker DTOs stay untouched.",
        "only a strict descriptor-only plain closed installed flat task view is projected fresh as {task: {...}}: own nonempty-after-trim string id; safe integer revision >= 0; string subject and description; status in pending/in_progress/completed/deleted; strict plain string arrays blockedBy, writeScopes, writeScopeWarnings; boolean ready; and optional string owner only.",
        "No metadata, timestamps, updatedFields or statusChange is invented.",
        "TaskUpdate is deliberately unprojected and stays the honest raw {value} wrapper",
        "real pinned-worker tests show a valid team_task_create journals task_created and lifecycle allows, malformed results fabricate no task_created, while real team_task_update injects the missing-handoff advisory from disk metadata and preserves agent_handoff metadata.",
        "SendMessage from native send_message snapshots descriptor-only plain raw args, deletes any forged raw to, then adopts a nonblank string native agent as that exact hook-facing to; TaskStop from native stop_agent deletes forged raw task_id and shell_id, then adopts a nonblank native agent's trimmed identity as hook-facing task_id.",
        "malformed raw args become {} without a forged recipient and a blank native agent projects none.",
        "no dedicated task-result arm is claimed in the runtime-witness matrix.",
        "Round-9 validates the whole question bundle before projecting anything: questions and answers must both be nonempty plain arrays and every question must be a strict plain descriptor-only record with own nonempty string id and own nonempty string question text.",
        "makes the whole projection return raw {value} with no partial dict, mint or consumption.",
        "any true, nonboolean/null/number/string, conflicting value or malformed/non-plain question fails closed as hook-facing multiSelect: true.",
        "Valid snake_case true/false projects camelCase true/false without mutating native records.",
        "Offered string option labels from all plain projected questions, answered or unanswered, form one global offered-label union used for collision protection, so tagged output for one question never becomes raw exact-label consent for another.",
        "Raw selected retains only truthy strings.",
        "Non-blank string custom is preserved verbatim including surrounding whitespace; absent, non-string or whitespace-only custom is absent.",
        "raw selected-only becomes an ordinary clicked offered label only when the answered question is proven single-select, has no duplicate offered string labels and raw selected is an array with exactly one nonempty string.",
        "An exact offered label wins even if another offered label could strip to it; otherwise the submitted string is restored only if exactly one offered label strips to it under installed rc.4's Recommended-suffix regex",
        regex,
        "Zero or multiple normalized matches are tagged; duplicate offered labels never permit raw-click.",
        "Every other selected-bearing answer, including multi-select even with one clicked label, multi-element/mixed/trailing-empty or malformed selected, unoffered or ambiguous labels and duplicate-label questions, is tagged.",
        "Tagged answers therefore never equal an offered label and selected-bearing answers are never omitted; pinned hook refusal on mismatch neither mints nor consumes a token.",
        "An ordinary proven single-select click on an exact offered label, or an unambiguous Recommended restoration to the original offered label, can mint, and successful guarded Bash merge consumes the token; multi-select, duplicate-label, ambiguous or custom-bearing answers cannot mint and pinned refusal mints or consumes nothing.",
        "Dict keys including prototype-named question text are own enumerable data properties with no prototype pollution.",
        "The Round-8 worker socket-path refusal remains: preparePrivateSocketPath preflights resolved UTF-8 socket path bytes before directory changes or spawning",
        "Its Linux constant is platform-rule-derived and not host-probed.",
        "repeated-EOF refusal and fail-closed handling, not repair",
        "Native pwsh foreground success retains the strict closed normalization and narrower sandbox whitelist excluding remote; the synthetic legacy flat shape is native bash-only.",
        "F-TR-01 remains controlling governance truth",
        eligibility_truth, eligibility_audit_limit, audit_structure, audit_no_eligibility, gates_static,
        "merge_guard_pre keeps its actual enforce/proven mode and records eligible: true only under that final official emitted-and-audited Round-9 EV-RUNTIME-F01-ARMS schemaVersion 2 receipt condition: comparison.result: match, every emitted predicate, the full arm matrix of 27 unique arms and binding to that exact frozen Round-9 source.",
        "D7, F05, D8 and worktree_guard remain shadow, blocked and ineligible for external limits or separate unproven host facts regardless of a matching deterministic receipt.",
        "the one honest bounded divergence EV-L8-016, raw exit 1 untouched",
        "Frozen verdicts and oracle hashes remain unchanged and unupgraded.",
        "audit run name final-round9- followed by the first eight hexadecimal characters of the final source fingerprint, plan revision 11",
        "freshness failures are never suppressed.",
        "js-bridge reported its full hermetic Node adapter suite candidate at 482/482 passes on the Round-9 candidate source",
        "those local candidate results are not official audited evidence, not receipt predicates, not permanent stable documentation counts and do not supply promotion eligibility.",
    )
    missing = _missing(plan, plan_required)
    assert not missing, f"controlling plan is missing Round-9 truths: {missing}"

    readme_required = (
        "The installed DSH executable was externally re-baselined from rc.3 to rc.4 during verification; this worktree did not patch the host.",
        "Round-9 task lifecycle result and native-recipient projections, whole-bundle AskUserQuestion identity fail-closed handling and global offered-label collision protection",
        "Current proof is the final official Round-9 EV-RUNTIME-F01-ARMS receipt only when emitted and audited on the exact frozen Round-9 source tree: schemaVersion 2, comparison.result: match, all 801 emitted predicates true and its full arm matrix of 27 unique arms matched pinned-hook expectations, bound to that source.",
        "Missing, stale, unaudited or mismatching evidence supplies no current proof.",
        "The Round-8 official, Round-7 official, Round-6 official, Round-5 staged (never official), Round-4 official, Round-3 official, Round-2, Round-1 rc.3 and flat-only receipts are superseded historical evidence and cannot retain eligibility.",
        "they add no dedicated task-result/pwsh/custom-answer arm and no runtime-witness arm to that measured 27-arm/801-predicate list.",
        "As a dated, scoped development observation only, the js-bridge owner reported the full Node adapter candidate at 482/482; this is not official evidence.",
        "so an affirmative native pwsh success retires the pinned merge token just as native bash does.",
        "only native bash also accepts optional remote (boolean).",
        "Native pwsh rejects remote and any unknown or mistyped sandbox field.",
        "The earlier synthetic flat success shape is accepted only for native bash as a legacy pinned-worker compatibility fixture; native pwsh never accepts it",
        "Result retirement requires the strict affirmative installed rc.4 foreground terminal DTO and an affirmative native input",
        "including duplicate/malformed identity bundles returning raw and minting nothing",
        "Round-9 adds two hook-facing projections while leaving native/model-facing values untouched.",
        "For TaskCreate from native team_task_create, only a strict descriptor-only plain closed installed flat task view is projected fresh as {task: {...}}: own nonempty-after-trim string id; safe integer revision >= 0; string subject and description; status in pending/in_progress/completed/deleted; strict plain string arrays blockedBy, writeScopes, writeScopeWarnings; boolean ready; and optional string owner only.",
        "TaskUpdate is deliberately not projected and stays the honest raw {value} wrapper",
        "real-worker tests show a valid team_task_create journals task_created and lifecycle allows, malformed results fabricate no task_created, while real team_task_update injects the missing-handoff advisory from disk metadata and preserves agent_handoff metadata.",
        "SendMessage from native send_message snapshots descriptor-only plain raw args, deletes any forged raw to, then adopts a nonblank string native agent as that exact hook-facing to",
        "TaskStop from native stop_agent deletes forged raw task_id and shell_id, then adopts a nonblank native agent's trimmed identity as hook-facing task_id.",
        "Native agent/message fields stay untouched; malformed raw args become {} without a forged recipient and a blank native agent projects none.",
        "Round-9 validates the whole question bundle before projecting anything. questions and answers must both be nonempty plain arrays and every question must be a strict plain descriptor-only record with own nonempty string id and own nonempty string question text.",
        "Any malformed, non-plain or empty identity anywhere, or any duplicate id or duplicate exact question text anywhere in the bundle including unanswered or skipped entries, makes the whole projection return the raw {value} with no partial dict, mint or consumption.",
        "any true, nonboolean/null/number/string, conflicting value or malformed/non-plain question fails closed to hook-facing multiSelect: true.",
        "Valid snake_case true/false projects camelCase true/false without mutating native records.",
        "Offered string option labels from all plain projected questions, answered or unanswered, form one global offered-label union used for collision protection, so tagged output for one question never becomes raw exact-label consent for another.",
        "Raw selected retains only truthy strings.",
        "Non-blank string custom is preserved verbatim including surrounding whitespace; absent, non-string or whitespace-only custom is absent.",
        "An answer with neither retained selected strings nor nonblank custom is skipped.",
        "Without custom, raw selected-only becomes an ordinary clicked offered label only when the answered question is proven single-select, has no duplicate offered string labels and raw selected is an array with exactly one nonempty string.",
        "An exact offered label wins; otherwise it is restored only if exactly one offered label strips to the submitted string under installed rc.4's Recommended-suffix regex",
        regex,
        "Zero or multiple normalized matches are tagged; duplicate offered labels never permit raw-click.",
        "Every other selected-bearing answer, including multi-select even with one clicked label, multi-element/mixed/trailing-empty or malformed selected, unoffered or ambiguous labels and duplicate-label questions, is tagged.",
        "plus retained selections joined with , ; custom-only uses [PACT custom answer]",
        "plus raw custom text; mixed uses [PACT selected]",
        "then ; [PACT custom answer] , then raw custom text.",
        "If a tagged or custom base equals any label in the global offered union, append",
        "for the smallest integer N starting at 2 that avoids the whole global union.",
        "Tagged answers therefore never equal an offered label and selected-bearing answers are never omitted; pinned hook refusal on mismatch neither mints nor consumes a token.",
        "An ordinary proven single-select click on an exact offered label, or an unambiguous Recommended restoration to the original offered label, can mint, and successful guarded Bash merge consumes the token; multi-select, duplicate-label, ambiguous or custom-bearing answers cannot mint and pinned refusal mints or consumes nothing.",
        "Real pinned merge_guard_post and real pinned-worker tests confirm these cases",
        "These are hook-facing tests, not live UI clicks.",
        "Dict keys including prototype-named question text are own enumerable data properties with no prototype pollution.",
        "The matrix row keeps its actual enforced/proven mode and records eligible: true only when that final official emitted and audited Round-9 receipt meets schemaVersion 2, every emitted predicate, the full 27-arm matrix and exact-source binding.",
        eligibility_truth, eligibility_audit_limit, audit_structure, audit_no_eligibility, gates_static,
        "Owned tests, local candidate counts or superseded receipts alone never supply that eligibility.",
        "a matching deterministic runtime receipt does not promote a gate whose host control channel remains an external limit.",
        "macOS/Darwin permits at most 103 path bytes in a 104-byte buffer and Linux at most 107 in a 108-byte buffer",
        "the Linux constant is not host-probed here.",
        "An overlong path raises the typed WORKER_SOCKET_PATH_TOO_LONG / WorkerSocketPathError",
        "HarnessWorker preserves it as a non-retryable start failure, so retryStale never retries it.",
        "There is no silent relocation or insecure fallback directory, while valid short roots and genuine stale-tree retries are unchanged.",
        "repeated EOF markers after an anchored hunk make the whole patch limited with reason malformed_patch, bounded targetCount and no file_path, never an additional anchor or picked target.",
        "Single valid EOF anchors and the other canonical controls remain accepted.",
        "one-sided soundness coverage over the deterministic corpus, not full installed-grammar parity or a complete adversarial grammar proof.",
        "When the ASAR is absent or unreadable, those two real-oracle lanes explicitly skip while a separate static observed snapshot/fixture test still runs without executing the installed parser.",
    )
    missing = _missing(readme, readme_required)
    assert not missing, f"README is missing Round-9 truths: {missing}"

    page_required = (
        "Round-9 task lifecycle result and native-recipient projections, whole-bundle AskUserQuestion identity fail-closed handling and global offered-label collision protection",
        "Current proof is the final official Round-9 EV-RUNTIME-F01-ARMS receipt only when emitted and audited on the exact frozen Round-9 source tree: schemaVersion 2, comparison.result: match, all 801 emitted predicates true and its full arm matrix of 27 unique arms matched pinned-hook expectations, bound to that source.",
        "Missing, stale, unaudited or mismatching evidence supplies no current proof.",
        "Round-9 task/recipient projections and whole-bundle consent-identity protections have owned JS, real-pinned-hook and real-pinned-worker witnesses",
        "none adds a dedicated task-result/pwsh/custom-answer arm or a runtime-witness arm to this measured 27-arm/801-predicate list.",
        "As a dated, scoped development observation only, the js-bridge owner reported the full Node adapter candidate at 482/482; it is not official evidence.",
        "Native bash admits mode, denied, enforcement, runnerFailed and remote (when present, with their installed types), whereas native pwsh admits only mode, denied, enforcement and runnerFailed and rejects the extra remote field.",
        "A synthetic flat legacy fixture is accepted only for native bash, never for pwsh.",
        "Malformed, mistyped, accessor, exotic, legacy-on-pwsh, background, promoted or uncertain results stay wrapped as raw { value } and keep the token active; raw native DTOs are never mutated.",
        "Raw argument admission is descriptor-only plain JSON: a non-array object with Object.prototype or a null prototype may expose only own enumerable string-key data descriptors.",
        "Round-9 task-result projection keeps hook-facing TaskCreate truthful without shadowing TaskUpdate disk fallback.",
        "Only a strict descriptor-only plain closed installed flat team_task_create task view projects fresh as {task: {...}}: own nonempty-after-trim string id; safe integer revision >= 0; string subject and description; status one of pending, in_progress, completed or deleted; strict plain string arrays blockedBy, writeScopes and writeScopeWarnings; boolean ready; and optional string owner only.",
        "No metadata, timestamps, updatedFields or statusChange is invented.",
        "TaskUpdate is deliberately not projected and remains the honest raw {value} wrapper",
        "real pinned-worker tests show a valid team_task_create journals task_created and lifecycle allows, malformed results fabricate no task_created, and real team_task_update injects the missing-handoff advisory from disk metadata and preserves agent_handoff metadata.",
        "SendMessage from native send_message snapshots descriptor-only plain raw args, deletes any forged raw to, then only for a nonblank string native agent adopts that exact string as hook-facing to.",
        "TaskStop from native stop_agent deletes forged raw task_id and shell_id, then for a nonblank native agent adopts its trimmed identity as hook-facing task_id.",
        "Round-9 validates the whole question bundle first. questions and answers must both be nonempty plain arrays and every question must be a strict descriptor-only plain record with own nonempty string id and own nonempty string question text.",
        "Any malformed, non-plain or empty identity anywhere, or any duplicate id or duplicate exact question text anywhere in the bundle including unanswered or skipped entries, makes the whole projection return raw {value} with no partial dict, mint or consumption.",
        "Among own plain-data descriptor mode fields, only both multi_select and multiSelect absent or literal boolean false is proven single-select; any true, nonboolean/null/number/string, conflicting value or malformed/non-plain mode record fails closed to hook-facing multiSelect: true.",
        "Valid installed snake_case true/false projects camelCase true/false without mutating native records.",
        "Offered string option labels from all plain projected questions, answered or unanswered, form one global offered-label union for collision protection, so tagged output for one question never becomes raw exact-label consent for another.",
        "Nonblank string custom is preserved verbatim including surrounding whitespace; absent, non-string or whitespace-only custom is absent; an answer with neither retained selections nor nonblank custom is skipped.",
        "Without custom, raw selected-only becomes an ordinary clicked offered label only when that answered question is proven single-select, has no duplicate offered string labels and raw selected is an array with exactly one nonempty string.",
        "An exact offered label wins; otherwise it is restored only if exactly one offered label strips to the submitted string under installed rc.4's Recommended-suffix regex",
        regex,
        "Zero or multiple normalized matches are tagged; duplicate offered labels never raw-click.",
        "Every other selected-bearing answer, including multi-select even with one clicked label, multi-element/mixed/trailing-empty or malformed selected, unoffered or ambiguous labels and duplicate-label questions, is tagged.",
        "Tagged answers never equal an offered label and selected-bearing answers are never omitted; pinned mismatch refusal neither mints nor consumes.",
        "An ordinary proven single-select click on an exact offered label, or an unambiguous Recommended restoration to the original offered label, can mint, and successful guarded Bash merge consumes the token; multi-select, duplicate-label, ambiguous or custom-bearing answers cannot mint.",
        "Real pinned merge_guard_post and real pinned-worker tests confirm these behaviors, including duplicate/malformed identity bundles returning raw and minting nothing, safe distinct controls, and global-union collision protection.",
        "These are hook-facing tests, not live UI clicks.",
        "Dict keys including prototype-named question text are own enumerable data properties with no prototype pollution.",
        eligibility_truth, eligibility_audit_limit, audit_structure, audit_no_eligibility, gates_static,
        "This is not an executable runtime rollback: stale evidence never rewrites live gate behavior.",
        "The row keeps its actual default enforced/proven mode and records eligible: true only when the final official emitted-and-audited Round-9 EV-RUNTIME-F01-ARMS receipt meets schemaVersion 2, every emitted predicate, the full 27-arm matrix and exact frozen Round-9-source binding.",
        "Missing, stale, unaudited or mismatching evidence, or any schema, predicate or missing-arm mismatch, supplies no current proof and cannot support eligible: true.",
        "The installed DSH host was externally re-baselined from rc.3 to rc.4 during verification without a patch from this worktree.",
        "74 comparisons match and one honest bounded divergence EV-L8-016",
        "raw exit 1 outputs remain untouched, never rewritten as all-match or used to upgrade frozen verdicts)",
        "Dispositions close all four audit findings as closed_verified_not_a_defect with zero verdict changes; external-evidence provenance records closed_documented_external_limit, frozen_unchanged: true, nine old receipts and five affected rows with zero old verdicts upgraded.",
        "Actual measured results are only those in the final emitted and audited Round-9 receipts, never anticipated counts or Round-8 values.",
        "validate_handoff stays shadow, blocked and ineligible: a matching final official Round-9 EV-BOUND-D08 receipt verifies all 11 predicates for the product-scope external limit with docs-only visibility and no runtime warning.",
        "A matching final official Round-9 EV-BOUND-F07 receipt verifies all 25 predicates for the adapter's conservative canonical recognizer with repeated-EOF fail-closed handling and the enforced limited-patch boundary",
        "which stays shadow, blocked and ineligible for separate unproven hook-side host facts.",
        "The excluded claims sidecar is a supplementary Round-9 witness/provenance snapshot bound to the final official emitted-and-audited Round-9 generation when current, with audit run name final-round9- plus the first eight hexadecimal characters of the current frozen source fingerprint; it is never evidence, an oracle or a source of truth for the tracked matrices.",
        "By default it reads the installed rc.4 parsePatch function from the ASAR read-only in memory, without extraction or writing, and executes that real installed parser over a deterministic generated corpus in two real-oracle lanes",
        "Real-oracle repeated-EOF agreement controls verify that both the adapter recognizer and the installed rc.4 parser reject plain, spaced and repeated markers separated by a blank line after an EOF-anchored hunk, while valid single-EOF controls remain admitted.",
        "preparePrivateSocketPath resolves and measures the UTF-8 byte length of the socket path before creating directories, changing modes or spawning a worker.",
        "The Linux value is the platform-rule constant, not a host probe run on this macOS machine.",
        "WORKER_SOCKET_PATH_TOO_LONG / WorkerSocketPathError naming the path, actual bytes, buffer limit and permitted maximum bytes with guidance to configure a shorter stateRoot or socketPath.",
        "HarnessWorker preserves this deterministic typed refusal as a non-retryable start failure (including its cause), so retryStale never retries it",
        "The Round-8 AskUserQuestion consent rules and Round-9 whole-bundle identity and global offered-label collision protections are likewise exercised through the real pinned hooks against the adapter's hook-facing projection, not a live desktop UI click or installed model reasoner.",
    )
    # Drop the intentionally blank probe entry while still checking the stricter facts above.
    page_required = tuple(c for c in page_required if c)
    missing = _missing(page, page_required)
    assert not missing, f"DSH page is missing Round-9 truths: {missing}"

    # The merge row and all boundary/claim rows carry current Round-9 conditions; historical rc.3/Round-8 mentions stay historical.
    for name, text in (
        ("merge witness", merge_w), ("merge side effects", merge_s), ("worktree boundary", worktree),
        ("validate_handoff witness", d08_w), ("validate_handoff blocker", d08_b),
        ("acceptance_stall runtime", d7_w), ("acceptance_stall F05", d7_f05),
        ("acceptance_stall F05 blocker", d7_b0), ("acceptance_stall runtime blocker", d7_b1),
    ):
        assert invalidation in text, f"{name} must record the Round-9 truth-changing invalidations"
        forbidden = [c for c in false_audit_claims if c in text]
        assert not forbidden, f"{name} still overclaims audit enforcement: {forbidden}"

    assert merge_w.startswith("The Round-9 runtime contract and promotion condition records the row's actual enforced/proven mode and eligible:true")
    merge_w_required = (
        "the final official runtime receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/runtime-witnesses/receipts/EV-RUNTIME-F01-ARMS.json is emitted and audited on the exact frozen Round-9 source tree: schemaVersion 2, comparison.result: match, all 801 emitted predicates true and its full arm matrix of 27 unique arms matched pinned-hook expectations, bound to that final source.",
        eligibility_truth, eligibility_audit_limit, audit_structure, audit_no_eligibility, gates_static,
        "missing, stale, unaudited or mismatching evidence supplies no current proof and cannot justify eligible:true, and stale evidence never rewrites live gate behavior.",
        "The Round-8 official generation, the Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official, Round-2 final, flat-only and Round-1 rc.3 receipts are superseded historical evidence and cannot retain eligibility.",
        "The runtime-witness suite exercises 27 arms and 801 predicates: the affirmative installed terminal arm plus exactly seven uncertain terminal arms",
        "Canonical Bash from native pwsh is normalized by the same strict closed foreground-success contract and an affirmative pwsh success therefore retires the token.",
        "only native bash also allows optional remote boolean; pwsh rejects remote, unknown keys and mistyped optionals.",
        "The earlier synthetic flat success shape is retained only as a legacy pinned-worker compatibility arm for native bash without its own kind, never for pwsh and not as an installed-host emission claim.",
        "requires the strict affirmative installed rc.4 foreground DTO with exactly own keys kind, viewport, waitReason, sessionStatus, truncated",
        "a present own submit: undefined, inherited value, false or any other value is not affirmative, and untrusted accessor/proxy/exotic raw arguments never qualify.",
        "The Round-9 task-result projection keeps hook-facing TaskCreate truthful without shadowing TaskUpdate's disk metadata fallback.",
        "Canonical TaskUpdate is deliberately not projected and stays the honest raw {value} wrapper, so pinned task_lifecycle_gate still reads stored disk metadata",
        "real pinned-worker tests confirm valid team_task_create journals task_created and lifecycle allows, malformed results fabricate no task_created, and real team_task_update injects the missing-handoff advisory from disk metadata while preserving agent_handoff metadata.",
        "canonical SendMessage from send_message snapshots descriptor-only plain raw args, deletes any forged raw to, and only for a nonblank native agent string sets hook-facing to to that exact native agent string",
        "canonical TaskStop from stop_agent deletes forged raw task_id and shell_id, then only for a nonblank native agent string sets hook-facing task_id to the trimmed native agent identity.",
        "Round-9 AskUserQuestion hook-facing projection starts only from strict descriptor-only plain input and value while leaving native and model-facing data untouched.",
        "Questions and answers must both be nonempty plain arrays.",
        "any duplicate id or duplicate exact question text anywhere in the bundle, fails the whole projection closed to the raw {value} with no partial dictionary, mint or consumption, including for skipped or unanswered entries.",
        "Offered labels are string option labels from all plain projected questions, answered or unanswered; global offered-label union protects every tagged and custom encoding, so an answer for one question never becomes raw exact-label consent for another question.",
        "any true, nonboolean, null, number, string, conflicting value or malformed/nonplain mode record fails closed as hook-facing multiSelect:true.",
        "A valid installed snake_case multi_select projects camelCase multiSelect:true or false without mutating native question records.",
        "Without custom, a raw selected-only answer stays an ordinary clicked offered label only when that question is proven single-select, has no duplicate offered string labels, and raw selected is exactly one nonempty string.",
        regex,
        "Zero or multiple normalized matches are tagged; raw-click never occurs for duplicate offered labels.",
        "Every other selected-bearing shape, including multi-select even with one selected label, multi-element, mixed, trailing-empty or malformed selected, unoffered or ambiguous labels, and duplicate offered labels in any order, is tagged.",
        "append ' [collision N]' for the smallest integer N starting at 2 that avoids the whole global union.",
        "Tagged answers therefore never equal any offered label and selected-bearing answers are never omitted; pinned hook refusal on mismatch neither mints nor consumes.",
        "An ordinary proven single-select click on an exact offered label, or unambiguous Recommended restoration to the original offered label, can mint, and a successful guarded Bash merge consumes the token; multi-select, duplicate-label, ambiguous or custom-bearing answers cannot mint.",
        "These are real pinned-hook and pinned-worker test facts, not live UI claims.",
        "Missing, stale, unaudited or mismatching evidence, any schema, predicate or missing-arm mismatch supplies no current proof and cannot support eligible:true.",
        "Runtime-witness arms use deterministic real pinned hooks through the real worker, not a live GitHub merge or an installed-host/model run.",
    )
    missing = _missing(merge_w, merge_w_required)
    assert not missing, f"merge witness is missing Round-9 truths: {missing}"

    merge_s_required = (
        "Native pwsh is accepted only through the same strict descriptor-only closed foreground-success contract and projects to that flat shape, so an affirmative pwsh success retires the token; its sandbox whitelist is narrower and excludes remote, unknown keys and mistyped optionals",
        "Round-9 hook-facing task results and native recipients preserve both truthful lifecycle visibility and disk fallback",
        "AskUserQuestion ordinary proven single-select click on an exact offered label, or unambiguous installed Recommended-suffix restoration to the offered label, can mint and a successful guarded Bash merge consumes it.",
        "Whole-bundle identity preflight fails closed on any malformed, nonplain or empty question identity or any duplicate id or duplicate exact question text, returning raw with no mint or consumption.",
        "Tagged/custom suffixes collide safely against the global union of offered string labels from all plain questions including unanswered.",
        "Multi-select even with one element, multi-element/mixed/trailing-empty/malformed/unoffered/ambiguous/duplicate offered-label or custom-bearing answers are never raw consent",
        "These are real pinned-hook and real pinned-worker test facts, not live UI claims.",
        "Only the final official emitted-and-audited Round-9 EV-RUNTIME-F01-ARMS receipt on the exact frozen Round-9 source tree with schemaVersion 2, comparison.result: match, all 801 emitted predicates true and all 27 unique arms matched and bound to that final source supplies current proof; missing, stale, unaudited or mismatching evidence supplies no current proof and cannot support eligible:true.",
        "The row keeps its actual enforced/proven mode and records eligible:true only when that final official audited Round-9 receipt meets schemaVersion 2, every emitted predicate, the full 27-arm matrix and exact-source binding",
        "that promotion field is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts",
        "the generic evidence audit validates receipt, schema, manifest, inventory, archive and closure structure only and never reads gate-matrix.json or checks per-receipt gate coverage or promotion eligibility",
        "gates.py checks static parity/blocker consistency only, and stale evidence never rewrites live gate behavior.",
    )
    missing = _missing(merge_s, merge_s_required)
    assert not missing, f"merge side effects are missing Round-9 truths: {missing}"

    assert worktree.startswith("Round-9 F07 adapter fail-closed boundary (conservative canonical recognizer with repeated-EOF refusal")
    worktree_required = (
        "A repeated EOF marker after a hunk is already EOF-anchored makes the whole patch malformed: the recognizer returns limited with reason malformed_patch, bounded targetCount and no file_path, never a second anchor or a guessed target.",
        "Plain repeated markers, spaced markers and repeated markers separated by a blank line are all limited; valid single-EOF controls and canonical single-target patches remain admitted.",
        "Real-oracle repeated-EOF agreement controls record that both the adapter recognizer and installed rc.4 parser reject plain, spaced and blank-line repeated-EOF forms, while valid single-EOF controls remain admitted.",
        "this is one-sided admitted-single soundness coverage over the deterministic corpus, not full grammar parity or a complete adversarial proof.",
        "When the ASAR is absent or unreadable, those two real-oracle lanes explicitly skip while a separate static observed snapshot/fixture test still runs without executing the parser.",
        "This real installed-parser differential oracle is test-only, not a live installed-host invocation, native tool execution or enforcement claim, a production path or a change to adapter behavior, and it does not promote worktree_guard.",
        "The current boundary proof condition is the final official Round-9 real-worker boundary receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/receipts/EV-BOUND-F07.json emitted and audited on the exact frozen Round-9 source tree: schemaVersion 2, comparison.result: match, all 25 emitted predicates true and bound to that final source.",
        "Missing, stale, unaudited or mismatching evidence proves no current boundary.",
        "worktree_guard remains shadow, blocked and ineligible for its separate unproven hook-side promotion facts regardless of matching evidence.",
    )
    missing = _missing(worktree, worktree_required)
    assert not missing, f"worktree boundary is missing Round-9 truths: {missing}"
    assert "repeated-EOF repair" not in worktree and "repeated-EOF repair" not in page and "repeated-EOF repair" not in plan

    assert d08_w.startswith("The current boundary proof condition is the final official Round-9 boundary receipt")
    for name, text in (("validate_handoff witness", d08_w), ("validate_handoff blocker", d08_b)):
        assert "EV-BOUND-D08.json" in text and "schemaVersion 2, comparison.result: match, all 11 emitted predicates true" in text, name
        assert "exact frozen Round-9 source" in text, name
        assert "the Round-8 official generation, the Round-7 official generation, Round-6 official generation" in text, name
        assert "cannot retain eligibility." in text or "remains ineligible regardless." in text, name
    assert "This external product-scope limit remains shadow, blocked and ineligible regardless of matching evidence." in d08_w
    assert "adapter emits no runtime warning" in d08_w and "documentation-level only" in d08_w and "does not promote the gate." in d08_w
    assert "this external limit remains ineligible regardless." in d08_b and "adapter emits no runtime warning" in d08_b and "UNSUPPORTED_VERIFIED" in d08_b

    assert d7_w.startswith("Current deterministic evidence is the final official Round-9 runtime receipt")
    for name, text in (("D7 witness", d7_w), ("D7 F05 witness", d7_f05), ("D7 F05 blocker", d7_b0), ("D7 runtime blocker", d7_b1)):
        assert invalidation in text, name
        assert "the Round-8 official generation, the Round-7 official generation, Round-6 official generation" in text, name
        assert "superseded historical evidence and cannot retain eligibility." in text, name
    assert "all 209 emitted predicates true and bound to that final source" in d7_w and "EV-RUNTIME-D7-CALLS.json" in d7_w
    assert "This gate stays shadow, parity blocked and ineligible even when the receipt matches, because the external host limit below is independent of evidence freshness." in d7_w
    assert "The final official emitted and audited Round-9 receipt meeting that condition confirms the real-bridge + pinned-launcher behavior on the exact frozen Round-9 source tree; it is never a live installed-host/model turn." in d7_w
    assert "all 16 emitted predicates true and bound to that final source" in d7_f05 and "EV-BOUND-F05.json" in d7_f05
    assert "the external host limit below remains ineligible regardless." in d7_f05
    assert "the matching final emitted audited Round-9 runtime receipt separately proves calls 1–2 allowed and calls 3–4 pinned deny only." in d7_f05
    assert "this external limit remains ineligible regardless." in d7_b0 and "closed_documented_external_limit, not parity promotion" in d7_b0
    assert "all 209 emitted predicates true and bound to that final source" in d7_b1
    assert "Even a deterministic receipt cannot witness an installed live host/model turn actually ending after guidance, so the external host limit keeps the gate shadow, parity blocked and ineligible." in d7_b1

    for name, text in (("veto", veto), ("turn.block", turn), ("event.agent.stop", stop)):
        assert invalidation in text, name
        assert not [c for c in false_audit_claims if c in text], name
    veto_required = (
        "Only the final official emitted-and-audited Round-9 EV-RUNTIME-F01-ARMS receipt on the exact frozen Round-9 source tree establishes the current condition: schemaVersion 2, comparison.result: match, all 801 emitted predicates true and its full arm matrix of 27 unique arms matched pinned-hook expectations, bound to that final source.",
        eligibility_truth, eligibility_audit_limit, audit_structure, audit_no_eligibility, gates_static,
        "Native pwsh foreground success, landed in Round 7 and retained through Round 9, follows the same strict closed descriptor-only contract and retires the pinned token",
        "Round-9 hook-facing task and recipient projections leave model-facing data untouched.",
        "Canonical TaskCreate from native team_task_create accepts only a strict descriptor-only closed plain installed flat task view with the required and optional TaskView fields exactly typed and returns a fresh {task: {...}} without invented metadata, updatedFields or statusChange",
        "Canonical TaskUpdate is deliberately not projected and stays the honest raw {value} wrapper so pinned task_lifecycle_gate still reads disk metadata rather than a shadowed empty surface.",
        "SendMessage native send_message deletes forged raw to and exposes a nonblank string native agent as that exact to; TaskStop native stop_agent deletes forged raw task_id and shell_id and exposes a nonblank native agent's trimmed identity as task_id",
        "Hook-facing AskUserQuestion projection leaves model-facing data untouched.",
        "Questions and answers must be nonempty plain arrays and every question must have a strict plain own nonempty string id and own nonempty string question text; any malformed/nonplain/empty identity or any duplicate id or duplicate exact question text in the whole bundle returns raw {value} with no partial projection, mint or consumption.",
        "Tagged/custom outputs are collision-safe against the global union of offered string labels from all plain questions including unanswered.",
        "Ordinary raw selected-only answers remain plain submitted labels only for proven single-select questions with no duplicate offered labels and exactly one nonempty string element",
        "that ordinary click can mint and a successful guarded Bash merge consumes it.",
        "Multi-select in either mode spelling, multi-element/mixed/malformed/unoffered/ambiguous or duplicate-label answers, and custom-only or mixed answers use exact PACT selected/custom tags with collision suffix space [collision N] from 2 avoiding the global offered union; tagged outputs never equal an offered label and such answers cannot mint or consume.",
        "Any true, nonboolean, conflicting or malformed mode value fails closed as multi-select; a valid installed snake_case multi_select projects to camelCase multiSelect without mutating native values.",
        "These are real pinned-hook and pinned-worker test facts, not live UI claims.",
        "Owned tests, local candidate counts and superseded receipts never supply that eligibility.",
    )
    missing = _missing(veto, veto_required)
    assert not missing, f"claim-matrix veto is missing Round-9 truths: {missing}"
    assert "the Round-8 official generation, the Round-7 official generation, Round-6 official generation" in veto

    turn_required = (
        "Current deterministic runtime evidence is the final official Round-9 EV-RUNTIME-D7-CALLS only when emitted and audited on the exact frozen Round-9 source tree: schemaVersion 2, comparison.result: match, all 209 emitted predicates true and bound to that final source; missing, stale, unaudited or mismatching evidence supplies no current proof.",
        "A matching deterministic receipt cannot witness a live installed host/model turn actually ending after guidance; that external host limit keeps the gate shadow, blocked and ineligible regardless.",
        "current boundary evidence is the final official Round-9 EV-BOUND-F05 only when emitted and audited on the exact frozen Round-9 source tree (schemaVersion 2, comparison.result: match, all 16 emitted predicates true and bound to that final source), and missing, stale or mismatching evidence leaves that limit in force.",
        "Installed DSH cannot gracefully end a turn from denied pre-execute",
        "That gate stays shadow, parity blocked and ineligible; no installed live host/model turn-end claim is made, and deterministic guidance cannot remove the external host limit.",
    )
    missing = _missing(turn, turn_required)
    assert not missing, f"claim-matrix turn.block is missing Round-9 truths: {missing}"
    stop_required = (
        "Current boundary evidence for the separate product-scope external limit is the final official Round-9 EV-BOUND-D08 only when emitted and audited on the exact frozen Round-9 source tree",
        "schemaVersion 2, comparison.result: match, all 11 emitted predicates true and bound to that final source",
        "missing, stale, unaudited or mismatching evidence supplies no current boundary and this external limit persists regardless; it stays shadow, blocked and ineligible and is not promoted by evidence.",
        "The host-boundary facts remain: installed observe-only subagent/end is not a Claude-Code SubagentStop hook-control channel, forwards no transcript/validation inputs",
        "This row claims only the event.agent.stop lifecycle emission; the validation surface is product-scope unsupported",
        "the frozen verdict remains the scoped UNSUPPORTED_VERIFIED.",
    )
    missing = _missing(stop, stop_required)
    assert not missing, f"claim-matrix event.agent.stop is missing Round-9 truths: {missing}"

    # Negative controls: audit overclaims, stale round proof, broad consent raw-click, repair wording and host probes are detectable.
    for name, text in (("plan", plan), ("README", readme), ("DSH page", page), ("merge witness", merge_w), ("veto", veto)):
        assert eligibility_truth in text and eligibility_audit_limit in text, name
        assert not [c for c in false_audit_claims if c in text], name
        mutated = text.replace(eligibility_truth, "Promotion eligibility is verified by the evidence audit and tests")
        assert mutated != text, name
        assert _missing(mutated, (eligibility_truth,)) == [eligibility_truth], name
        assert not _missing(mutated, ("verified by the evidence audit and tests",)), name
    for name, text in (("plan", plan), ("README", readme), ("DSH page", page), ("merge witness", merge_w), ("veto", veto)):
        mutated = text.replace(audit_no_eligibility, "it reads gate-matrix.json and verifies per-receipt coverage and promotion eligibility")
        assert mutated != text, name
        assert _missing(mutated, (audit_no_eligibility,)) == [audit_no_eligibility], name
    round9_proof = "Current proof is the final official Round-9 EV-RUNTIME-F01-ARMS receipt only when emitted and audited on the exact frozen Round-9 source tree"
    assert round9_proof in readme
    stale = readme.replace(round9_proof, round9_proof.replace("Round-9", "Round-8"))
    assert _missing(stale, (round9_proof,)) == [round9_proof]
    whole_rule = "Any malformed, non-plain or empty identity anywhere, or any duplicate id or duplicate exact question text anywhere in the bundle including unanswered or skipped entries, makes the whole projection return the raw {value} with no partial dict, mint or consumption."
    assert whole_rule in readme
    relaxed_bundle = readme.replace(whole_rule, "Malformed or duplicate identities are ignored per answer and partial projection is allowed.")
    assert _missing(relaxed_bundle, (whole_rule,)) == [whole_rule]
    raw_rule = "Without custom, raw selected-only becomes an ordinary clicked offered label only when the answered question is proven single-select, has no duplicate offered string labels and raw selected is an array with exactly one nonempty string."
    assert raw_rule in readme
    broad_mint = readme.replace(raw_rule, "Without custom, raw selected-only always becomes an ordinary clicked offered label.")
    assert _missing(broad_mint, (raw_rule,)) == [raw_rule]
    assert "tagged answers therefore never equal an offered label" in readme.lower()
    task_rule = "TaskUpdate is deliberately not projected and stays the honest raw {value} wrapper"
    assert task_rule in readme
    task_overclaim = readme.replace(task_rule, "TaskUpdate is projected as a fresh invented task result with metadata.")
    assert _missing(task_overclaim, (task_rule,)) == [task_rule]
    eof_rule = "repeated EOF markers after an anchored hunk make the whole patch limited with reason malformed_patch, bounded targetCount and no file_path, never an additional anchor or picked target."
    assert eof_rule in readme
    repaired = readme.replace(eof_rule, "repeated EOF markers after an anchored hunk are repaired by anchoring another guessed target.")
    assert _missing(repaired, (eof_rule,)) == [eof_rule]
    assert "repeated-EOF repair" not in readme.replace("not repair", "")
    linux_rule = "the Linux constant is not host-probed here."
    assert linux_rule in readme
    probed = readme.replace(linux_rule, "the Linux constant was host-probed on Linux here.")
    assert _missing(probed, (linux_rule,)) == [linux_rule]
    assert "planned final Round-9 receipt already exists" not in readme and "prospective commit" not in readme and "prospective fingerprint" not in readme
    plan_current = plan[plan.index("## 20. Revision 11 Addendum"):]
    for name, text in (("plan", plan_current), ("README", readme), ("DSH page", page), ("merge witness", merge_w), ("veto", veto)):
        assert "final-round8-" not in text, name
        assert ("final-round9-" in text) == (name in ("plan", "DSH page")), name
