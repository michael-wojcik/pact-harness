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
    """Round-22 truth: adapter-owned socket-parent ancestor-ownership hardening and F-ARCH-R21-01 verified-not-defect record; prior revisions remain dated history."""
    readme = _plain(_page("README.md"))
    dsh = _plain(_page("docs/platforms/dsh.md"))
    plan = _plain(_page("docs/plans/dsh-behavioral-parity-remediation.md"))

    def require(label: str, surface: str, claims: Iterable[str]) -> None:
        missing = _missing(surface, claims)
        assert not missing, label + " missing:\n" + "\n".join(missing)
    observer_truth = [
        'In owned evidence tooling, payload serialization and the literal cleanup failsafe are bounded in memory before attaching the embedded reporting stdout delivery observer, which wraps only the active Python-level stdout text seam.',
        'It records Python-level write and flush outcomes, counts Python str characters returned by strict built-in int counts against the staged text length, and confirms delivery only after at least one write, exact complete character counts, and a clean unambiguous flush.',
        'These are character counts, not byte measurements: the active json.dumps default ASCII escaping makes them coincide with UTF-8 byte counts for that active serialized payload only, and this fact does not generalize to arbitrary Unicode text or native streams.',
        'After attachment, failed attempts retry only while the observer reports the stream untouched, with zero characters forwarded and no ambiguity; only a rejected write returning strict integer zero can leave it untouched for bounded retry, whereas an exception, non-integer, None, out-of-range or short positive count, or non-None flush result is ambiguous and suppresses any further write.',
        'Complete confirmed delivery returns immediately and is never retried.',
        'A writer seam claiming success without observer confirmation while untouched breaks to a single checked direct cleanup failsafe, or fails the ordinary commit; bounded retry exhaustion also fails closed.',
        'Once any positive character count was forwarded or an attempt is ambiguous, cleanup append is suppressed and cleanup failure is reported at reserved exit 86.',
        'Partial or ambiguous ordinary delivery raises delivery_error ProcessCleanupError mapped to reserved exit 86 without a cleanup suffix even if complete-looking characters were forwarded; partial cleanup JSON may leave only a prefix and still exits 86.',
        'Direct file-descriptor, pre-bound native or external writes, SIGKILL, os._exit, native crash and hard termination are outside the observer; it is not transactional and gives no exactly-once guarantee on a broken stream.',
    ]

    resolver_claims = [
        'Round-21 also extends project-memory symlink-loop refusal to the pinned session-directory leaf under <stateRoot>/pact-sessions/<safe_slug>/<safe_session>.',
        'A self or multi-step cyclic session leaf is refused deterministically as typed ERROR_MISMATCH resolver_mismatch with the stable message cannot canonicalise pinned session directory: symlink loop detected while resolving the pinned session directory on supported Python versions.',
        'The earlier baseline/parent and state-root cyclic messages remain retained.',
        'On the pinned derivation RuntimeError path the adapter classifies a real loop by probing the operands baseline/parent first and then the pinned session candidate, mirroring pinned slug/session sanitization only to identify which component loops and never matching exception text; a baseline or parent loop keeps its stable baseline diagnosis, a cyclic session leaf reports the session message, and a valid sibling baseline still resolves when only the session leaf loops.',
        'A non-loop pinned-derivation RuntimeError, and the Python 3.12-style loop normalization that is not attributable to a real loop by operand probing, keeps the distinct generic typed diagnosis pinned session directory derivation failed: RuntimeError: ... rather than the cyclic session message; other canonicalization errors retain their prior handling.',
        'The failure is typed and pathless with no baselinePath, no tree or state mutation, and existing point-in-time metadata-only reading without openat2, pinned directory handles or path-absence guarantees remains unchanged.',
        'These Round-21 corrections install no installed host patch and change no parity verdict or promotion; dated owner and lead candidate observations are not official evidence, and only final emitted and audited Round-21 receipts at the exact frozen Round-21 source tree establish current measured counts.',
        'Earlier Round-20 default derived-socket repair and session-leaf loop-classification statements are historical only and superseded by these current rules.',
    ]

    # ---- Plan Revision 25 controls; Revision 24 (§33), 23 (§32), 22 (§31), 21 (§30), 20 (§29), 19 (§28) and 18 (§27) are dated history. ----
    assert plan.startswith("# DSH Behavioral Parity Remediation Plan (Revision 25)")
    assert plan.count("Revision 25 and Section 34 control") == 3
    historic = plan.index("## 27. Revision 18 Addendum")
    previous = plan.index("## 28. Revision 19 Addendum")
    historical = plan.index("## 29. Revision 20 Addendum")
    prior_docs = plan.index("## 30. Revision 21 Addendum")
    r19_history = plan.index("## 31. Revision 22 Addendum")
    r20_history = plan.index("## 32. Revision 23 Addendum")
    r21_history = plan.index("## 33. Revision 24 Addendum")
    current = plan.index("## 34. Revision 25 Addendum")
    assert historic < previous < historical < prior_docs < r19_history < r20_history < r21_history < current
    for heading in ["## 27. Revision 18 Addendum", "## 28. Revision 19 Addendum", "## 29. Revision 20 Addendum", "## 30. Revision 21 Addendum", "## 31. Revision 22 Addendum", "## 32. Revision 23 Addendum", "## 33. Revision 24 Addendum", "## 34. Revision 25 Addendum"]:
        assert plan.count(heading) == 1, heading
    history = plan[historic:previous]
    initial_history = plan[previous:historical]
    plan_history = plan[historical:prior_docs]
    docs_history = plan[prior_docs:r19_history]
    plan_r19_history = plan[r19_history:r20_history]
    plan_r20_history = plan[r20_history:r21_history]
    plan_r21_history = plan[r21_history:current]
    plan_current = plan[current:]
    require("plan historical section 27", history, [
        "(historical; superseded by Revision 25 §34)",
        "Revision 18 was the controlling Round-16 truth reconciliation",
        "under plan revision 18 and audit run final-round16-",
        "it is never evidence, an oracle or source truth.",
    ])
    require("plan historical section 28", initial_history, [
        "Revision 19 was the controlling Round-17 truth reconciliation at that earlier freeze",
        "Revision 25 §34 controls the shared raw blank gate admission, the independent per-origin turn-stopping policy, enforced-first block/refusal selection, corrected bounded delivery observation and the corrected wording of this earlier Round-17 summary.",
        "(historical; superseded by Revision 25 §34)",
        "Revision 19 Addendum",
    ])
    require("plan historical section 29", plan_history, [
        "Revision 20 recorded the accepted Round-17c/d behavior and evidence state at that earlier freeze; this section is retained only as history under Revision 25 §34.",
        "Its old delivery-observer lifecycle and byte-count wording was inaccurate and is withdrawn; §34 states the corrected semantics.",
        "Round-17c/d behavior remains landed without a product or receipts-production change in Round 18.",
        "The initial Round-17 official generation and the earlier Round-17c/d official generation are superseded historical evidence and supply no current proof at this freeze.",
        "(historical; superseded by Revision 25 §34)",
        "The earlier Revision 20 observer lifecycle and byte-count wording was inaccurate and is superseded by the accurate character-count and bounded-retry semantics, residual limits and observer scope recorded in Revision 25 §34.",
    ])
    require("plan historical section 30 Round-18 docs-only record", docs_history, [
        "(historical; superseded by Revision 25 §34)",
        "Revision 21 was the controlling Round-18 truth reconciliation at that earlier freeze; this section is retained only as history under Revision 25 §34.",
        "Round 18 was documentation-only: it corrected the description of the existing Round-17c/d delivery observer, removed an obsolete duplicate gate paragraph from the DSH platform page, and updated proof labels and tests without changing product, receipts-production or host behavior.",
        "Its observer lifecycle and character-count correction remains accurate landed truth and is restated for the current freeze in §34.3.",
        "The Round-18 official generation and the earlier Round-17c/d and Round-17 initial official generations are superseded historical evidence and supply no current proof at this freeze.",
    ])
    require("plan retained historical Round-19 record", plan_r19_history, [
        "(historical; superseded by Revision 25 §34)",
        "Revision 22 recorded the accepted Round-19 truth reconciliation at that earlier freeze; this section is retained only as history under Revision 25 §34.",
        "Round 19 landed two product corrections and their owned truth and tests with no installed-host patch and no gate verdict or promotion change.",
        "Its closed affirmative native-bash-only legacy flat success admission, dual lexical-plus-canonical project-memory pinned-baseline containment, and its then-current F-TR-01 evidence condition and dated scoped observations are accurate history and remain retained where §34 does not supersede them.",
        "The Round-19 official generation and all earlier official generations are superseded historical evidence at this freeze and cannot retain eligibility.",
        "Strict installed foreground DTO normalization for bash and pwsh, descriptor-only JSON argument admission and all other parity verdicts are unchanged.",
    ])
    require("plan historical Round-20 revision record", plan_r20_history, [
        "(historical; superseded by Revision 25 §34)",
        "Revision 23 recorded the accepted Round-20 truth reconciliation at that earlier freeze; this section is retained only as history under Revision 25 §34.",
        "At that earlier freeze Round 20 landed two further product corrections and their owned truth and tests without patching the installed DSH host, changing host behavior, or changing any gate verdict, parity or promotion.",
        "The installed DSH host remained the externally supplied 0.3.0-rc.4 executable; no host behavior change or graceful host turn-end claim was made.",
        "Revision 22's Round-19 strict closed affirmative legacy flat bash admission and dual normalized lexical-plus-canonical project-memory pinned-baseline containment remain landed behavior from that earlier round.",
        "Revision 21's Round-18 documentation-only observer lifecycle and character-count correction, Revision 20's accepted Round-17c/d raw gate/origin/block/observer semantics, and the retained receipt authority and task/state hardening remain accurate where not superseded here.",
        "The Round-19 official generation and all earlier official generations are superseded historical evidence.",
        "At that earlier freeze proof was only final official Round-20 evidence emitted and audited on the exact frozen Round-20 source tree, and that authority is superseded.",
        "The Round-20 official generation is superseded historical evidence; current proof is only final official Round-22 evidence emitted and audited on the exact frozen Round-22 source tree, and missing, stale, unaudited or mismatching evidence supplies none.",
        "Round-20's regular-file state-leaf checks and state-root/baseline loop rejection remain landed retained behavior; its earlier default derived socket-parent repair and cyclic session-leaf baseline classification are historical only and superseded by Round-21 and later Round-22 ownership qualifications.",
    ])
    require("plan historical Round-21 revision record", plan_r21_history, [
        "(historical; superseded by Revision 25 §34)",
        "Revision 24 recorded the accepted Round-21 truth reconciliation at that earlier freeze; this section is retained only as history under Revision 25 §34.",
        "At that earlier freeze Round 21 landed two product corrections and their owned truth and tests without patching the installed DSH host, changing host behavior or changing any gate verdict, parity or promotion.",
        "The installed DSH host remained externally supplied 0.3.0-rc.4; no host behavior change or graceful host turn-end claim was made.",
        "D7 remained shadow, blocked and ineligible with EXT-F05 a documented external limit; D8 and worktree_guard remained shadow, blocked and ineligible as previously documented, and no frozen oracle verdict was upgraded.",
        "At that earlier freeze proof was only the final official emitted-and-audited Round-21 evidence on the exact frozen Round-21 source tree, and that authority is superseded.",
        "The Round-21 official generation and all earlier official generations are superseded historical evidence; current proof is only the final official emitted-and-audited Round-22 evidence on the exact frozen Round-22 source tree, and missing, stale, unaudited or mismatching evidence supplies none.",
        "Round-21's narrow adapter-owned strict socket-parent mode and dedicated cyclic pinned-session-leaf rejection remain landed behavior, with Round-22's ancestor-ownership refinement and verified-not-defect classification stated in Revision 25 §34.",
        "Round-21 adds a narrow adapter-owned socket-parent mode for HarnessWorker's default derived path with stateRoot.",
        "Round-21 also extends project-memory symlink-loop refusal to the pinned session-directory leaf",
        "**F-TR-01 and Round-21 evidence contract.**",
        "Dated owner candidate observations in the historical Round-21 record are not official evidence and established no current measured count or eligibility.",
    ])
    require("plan current Round-22 introduction", plan_current, [
        "Revision 25 is the controlling Round-22 truth reconciliation.",
        "Round 22 lands two corrections with owned truth and regression tests without patching the installed DSH host, changing host behavior or changing any gate verdict, parity or promotion.",
        "The installed DSH host remains externally supplied 0.3.0-rc.4; no host behavior change or graceful host turn-end claim is made.",
        "D7 remains shadow, blocked and ineligible with EXT-F05 a documented external limit; D8 and worktree_guard remain shadow, blocked and ineligible as previously documented, and no frozen oracle verdict is upgraded.",
        "Current proof authority is only the final official emitted-and-audited Round-22 receipts on the exact frozen Round-22 source tree.",
        "The original immutable architectural review remains untouched; the lead-approved excluded addendum docs/review/dsh-parity-remediation-2026-12-17/reviews/final-peer-review-r21-architect-lead-correction.md records the F-ARCH-R21-01 evidence and verified-not-defect outcome.",
    ])
    for stale_control in ["Revision 24 is the controlling Round-21 truth reconciliation.", "Revision 22 is the controlling Round-19 truth reconciliation.", "Revision 21 was the controlling Round-18 truth reconciliation"]:
        assert stale_control not in plan_current
    assert "initial Round-17 official generation is superseded historical evidence and supplies no current proof." not in plan_current
    assert "Current proof is only the final official Round-17c/d evidence generation" not in plan_current
    assert "Round-17c/d adds a bounded embedded reporting stdout delivery observer" not in plan_current
    # Round-19 product truth in the controlling addendum.
    require("plan historical Round-19 legacy-flat closure", plan_r19_history, [
        "The legacy flat compatibility fixture is a closed affirmative native-bash-only shape: a plain own-data record with no own kind, keys restricted to stdout and stderr strings, exitCode a finite number exactly equal to 0, and optional own interrupted exactly false.",
        "Missing interrupted is allowed and the normalized success returns interrupted: false;",
        "any other, unknown or extra key (including error, isError, errorMessage, interruption or signal), wrong type, nonzero or non-finite exit, truthy or nonboolean interrupted, accessor, exotic or proxy value, or native pwsh remains the untouched wrapped raw value.",
        "This is a legacy pinned-worker compatibility fixture, never a claim that the installed host emits that shape.",
        "Admission is limited to native bash with no own kind on a plain own-data, non-array record; exitCode accepts finite numeric zero including signed zero, and an absent optional interrupted is allowed.",
        "An own kind, accessor, symbol, hidden, inherited or proxy-exotic value, boxed or mistyped scalar, error-bearing or unknown key, truthy or nonboolean interrupted, nonzero/non-finite exit, or native pwsh never enters this compatibility path and stays the untouched wrapped raw value.",
        "Strict installed foreground DTO normalization for bash and pwsh, descriptor-only JSON argument admission and all other parity verdicts are unchanged.",
    ])
    require("plan historical Round-19 project-memory dual containment", plan_r19_history, [
        "Round-19 hardens _confined_baseline_path in the Python resolver with two independent strict-descendant requirements.",
        "First it normalizes baselinePath and raw request stateRoot through lexical normpath and requires the baseline strictly below the raw state root.",
        "Second it resolves both through resolve(strict=False) and requires the canonical baseline strictly below the canonical state root.",
        "Only after both pass does it return the canonical resolved baseline as the effective pinned baseline.",
        "A symlink-alias stateRoot is accepted and resolves to its canonical physical baseline, while the raw request.stateRoot echo and pinned sessionDir spelling and target are preserved.",
        "Either lexical or resolved equality or escape, or canonicalization raising OSError, RuntimeError or ValueError, fails before any baselinePath is returned as typed ERROR_MISMATCH resolver_mismatch.",
        "These are point-in-time checks only: they are not openat2, TOCTOU-free, existence or creation guarantees, and no other resolver paths are refactored.",
    ])
    # Round-20 product corrections in the controlling addendum.
    require("plan historical Round-20 symlink-loop rejection", plan_r20_history, [
        "After the existing normalized lexical strict-descendant checks and before the lenient resolve(strict=False) calls, _reject_symlink_loop calls os.path.realpath(..., strict=True) on stateRoot and then baselinePath solely to detect an OS-reported symlink loop (ELOOP).",
        "A detected loop raises typed ERROR_MISMATCH resolver_mismatch before any baselinePath is returned.",
        "The exact state-root message is 'cannot canonicalise state root: symlink loop detected while resolving state root'; the exact baseline message is 'cannot canonicalise pinned baseline path: symlink loop detected while resolving baseline or its parent components'.",
        "State-root loop rejection runs before the public isdir availability gate in _resolve_with_pinned.",
        "A cyclic pinned sessionDir derivation RuntimeError containing a symlink loop maps to the baseline loop mismatch; other RuntimeErrors keep their distinct pinned-derivation diagnostic.",
        "Non-loop OSError, RuntimeError or ValueError retains the existing canonicalization mismatch.",
        "Symlink-alias roots continue to be accepted only where existing checks allow them, contained leaf symlinks to existing targets remain valid, the raw request echo and pinned sessionDir spelling and target are preserved, and the same pathless typed mismatch payload and exact keys apply with no baselinePath and no mutation.",
        "These remain point-in-time checks: no pinned handle, openat2, TOCTOU-free, existence or creation guarantee is claimed, and other resolver paths are not refactored.",
        "Real symlink-loop tests cover self, multistep and cyclic-parent baseline loops and cyclic state-root loops before the availability gate, alongside affirmative contained-target and existing injected canonicalization controls.",
    ])
    require("plan historical Round-20 state-leaf publication", plan_r20_history, [
        "Both the existing-leaf preflight before any temporary is created and the second leaf check after fsync and close require a regular file after symlink refusal.",
        "An existing directory or other non-regular leaf is rejected as typed STATE_PATH_UNSAFE with exact message 'pact-dsh: state leaf is not a regular file: <canonical target>', without chmod, replacement or creation of a new persistent directory; only the owned temporary is cleaned up.",
        "At rename publication only a native error whose code is EISDIR is normalized to typed StatePathError STATE_PATH_UNSAFE with the same exact canonical-target message and the original native Error preserved as cause; every other rename error is rethrown as the identical original object with no guessed errno mapping.",
        "Existing compact temporary naming, collision refusal, O_EXCL|O_NOFOLLOW, regular same-UID owned leaf, mode 0600, fsync, cleanup and explicit suffix behavior remain retained.",
        "These are point-in-time path guards without a pinned directory handle: same-UID substitution can still make publication fail typed on the host, but it is neither prevented nor rolled back.",
        "EISDIR mapping was directly observed only on the macOS host; other errnos are exercised only as synthetic injected objects, and deterministic instrumentation at the fsync or rename seam is not a scheduler or multiprocess race proof.",
    ])

    require("README historical Round-20 pinned-baseline record", readme, [
        "Historical Round-20 record, superseded by Round-21 and later Round-22 and retained for provenance only: at that earlier freeze Round-20 corrected two further landed product seams with no installed-host patch and no gate verdict or promotion change.",
        "At Round-20 a cyclic pinned session-directory derivation RuntimeError containing a symlink loop mapped to the baseline loop mismatch while other RuntimeErrors kept their distinct pinned-derivation diagnostic; Round-21 superseded that session-leaf classification with the dedicated typed session-directory message and operand probing; Round-22 retains that behavior and records F-ARCH-R21-01 as verified not a defect.",
        "Those checks were point-in-time only, added no pinned directory handle or openat2 and made no TOCTOU-free, existence or creation guarantee; other resolver paths were not refactored.",
        "The earlier Round-19 statements above and this Round-20 record describe superseded authority; current proof is only the final official emitted-and-audited Round-22 evidence on the exact frozen Round-22 source tree.",
    ])
    require("README current Round-22 ownership and verified-not-defect truth", readme, [
        "Round-22 makes no installed-host patch and no gate verdict or promotion change. It refines Round-21 ownership checks for the adapter-owned strict socket-parent mode and records F-ARCH-R21-01 as verified not a defect while retaining the dedicated cyclic session-leaf rejection.",
        "Round-22 refines ownership checks for the Round-21 adapter-owned strict socket-parent mode and records architectural concern F-ARCH-R21-01 as verified not a defect, with no installed-host patch and no gate verdict or promotion change.",
        "Existing non-final state ancestors may be owned by the current uid or root uid 0 in strict JS validation, while the final existing adapter-owned state root must still belong to the current uid and newly created directories are owned by the current user at mode 0700; a missing root beneath a root-owned platform prefix is supported, whereas root-owned existing final roots and foreign roots or ancestors are refused.",
        "Python refuses the filesystem root, requires an existing physical canonical root to be a real directory owned by the current effective uid, and permits a missing root only beneath an existing physical ancestor owned by the current effective uid or root; foreign ancestors are refused before creation.",
        "Round-21's dedicated cyclic pinned session-leaf rejection remains landed: the pinned sanitizer maps dots to underscores, so raw claude-md-baseline.json lands on the distinct underscore leaf claude-md-baseline_json and cannot collide with the dotted baseline constant; production resolver is unchanged and new tests cover both truthful classifications.",
        "Round-21's earlier same-UID-only ancestor wording and dated proof authority are historical and superseded by Round-22; Round-20's regular-leaf checks and raw baseline-loop rejection remain landed, while its withdrawn default repair and cyclic mapping remain historical.",
        'Round-22 refines ownership checks for the Round-21 adapter-owned strict socket-parent mode without adding an installed-host patch or widening legacy helpers. In JS strict existing-state validation, existing non-final ancestors may be owned by the current uid or root uid 0 (for example root-owned /private/tmp platform aliases); foreign-owned ancestors are refused before creating state or private directories or repairing them, while the final existing adapter-owned state root must be owned by the current uid and newly created directories are owned by the current user with mode 0700. A missing canonical root beneath a root-owned platform prefix is supported; root-owned existing final state roots and foreign roots or ancestors are refused. Python _canonical_adapter_root refuses the filesystem root, requires an existing physical canonical root to be a real directory owned by the current effective uid, and for a missing root requires its nearest existing physical ancestor to be owned by the current effective uid or root; foreign ancestors are refused before creation. The retained Round-21 guarantees remain: adapter-owned mode requires the exact raw derived parent and dsh-<pid>-<counter>.sock leaf shape; explicit configured paths, direct/default CLI without opt-in and unopted helpers retain prior contracts; raw alias spelling is returned for bind, identity and cleanup; JS and Python validations occur before hooks import, after tree pin before unlink/bind, and before identity payload, dead-record pruning or temp creation. Existing below-root symlinked parents remain typed MIRROR_SYMLINKED_COMPONENT, while existing broad, foreign-owned, non-directory or bad-shape leaves remain typed STATE_PATH_UNSAFE without victim mutation. These remain point-in-time cooperating same-UID pathname checks, not inode or directory-handle identity, openat2 atomicity, privilege separation, or TOCTOU immunity.',
    ])
    require("README current Round-22 resolver and proof authority truth", readme, [
        "Round-22 retains Round-21's dedicated cyclic pinned-session-leaf rejection and records architectural concern F-ARCH-R21-01 as verified not a defect, with no production resolver change.",
        "The pinned PACT v4.9.5 session-directory derivation sanitizes every character outside [A-Za-z0-9_-] to underscore, including dots; a raw public session id claude-md-baseline.json therefore maps to the distinct underscore leaf claude-md-baseline_json and cannot name the dotted baseline leaf claude-md-baseline.json.",
        "A cycle at the actual dotted baseline with a reserved-looking raw id truthfully reports the baseline message; a cycle at the actual sanitized underscore session leaf reports the dedicated message cannot canonicalise pinned session directory: symlink loop detected while resolving the pinned session directory, even when the raw id contains dots.",
        "New Round-22 tests cover cyclic dotted baseline self and multi-step cases with a reserved-looking raw id, cyclic sanitized underscore session-leaf self and multi-step cases with that raw dotted id, and valid baseline resolution with the session id landing at its distinct sanitized leaf.",
        "All retain typed pathless ERROR_MISMATCH resolver_mismatch with no baselinePath and no tree or state mutation.",
        "Earlier R21 behavior remains landed: baseline/parent and state-root cyclic messages are retained; RuntimeError classification probes operands rather than matching exception text, keeps a distinct generic pinned-derivation diagnostic for non-loop or unattributable failures, and reads metadata only point-in-time without openat2, pinned handles or path-absence guarantees.",
        "The earlier Round-21 official proof authority and its dated ownership wording are historical after Round-22 source changes; Round-22's ancestor-ownership refinement and verified-not-defect correction govern the current socket-parent and pinned-session-leaf classification.",
        "Current proof authority is only the final official emitted-and-audited Round-22 receipts on the exact frozen Round-22 source tree.",
        "These corrections change no installed host, parity verdict or promotion.",
        "Dated owner candidate observations are not official evidence and establish no measured count or eligibility; only final emitted and audited Round-22 receipts at the exact frozen Round-22 source tree establish current measured counts.",
    ])
    require("README Round-20 state-leaf publication truth", readme, [
        "Round-20 tightens that same atomic-publication confinement: both the existing-leaf preflight before any temporary is created and the second leaf check after fsync and close require a regular file after symlink refusal.",
        "An existing directory or other non-regular leaf is rejected as typed STATE_PATH_UNSAFE with message pact-dsh: state leaf is not a regular file: <canonical target>, without chmod, replacement or new persistent directory, and any owned temporary is cleaned up.",
        "At the rename publication step only a native error whose code is EISDIR is normalized to the same typed STATE_PATH_UNSAFE message and canonical target, preserving the original native Error as cause; any other rename error is rethrown as the identical original object without guessed errno mapping.",
        "This is a point-in-time path guard, not a directory-handle pin: same-UID substitution can still make publication fail typed on the host, but it is neither prevented nor rolled back.",
        "The EISDIR mapping was directly observed on the macOS host only; other errnos are exercised only as synthetic injected objects, and deterministic instrumentation at the fsync or rename seam is not a scheduler or multiprocess race proof.",
        "For adapter state publication, an existing directory or other non-regular leaf was rejected in preflight and the second check as described above with no chmod of an existing file and cleanup of only the owned temporary, while at rename only a native EISDIR error mapped to typed STATE_PATH_UNSAFE preserving its original cause; other errnos were rethrown identically and neither broad errno guessing nor prevention or rollback of same-UID substitution was claimed.",
    ])
    require("DSH historical Round-20 pinned-baseline record", dsh, [
        "Historical Round-20 record, superseded by Round-21 and later Round-22 and retained for provenance only: at that earlier freeze Round-20 corrected two further landed product seams with no installed-host patch and no gate verdict or promotion change.",
        "At Round-20 a cyclic pinned session-directory derivation RuntimeError containing a symlink loop mapped to the baseline loop mismatch while other RuntimeErrors kept their distinct pinned-derivation diagnostic; Round-21 superseded that session-leaf classification with the dedicated typed session-directory message and operand probing; Round-22 retains that behavior and records F-ARCH-R21-01 as verified not a defect.",
        "Those checks were point-in-time only, added no pinned directory handle or openat2 and made no TOCTOU-free, existence or creation guarantee; other resolver paths were not refactored.",
        "The earlier Round-19 statements above and this Round-20 record describe superseded authority; current proof is only the final official emitted-and-audited Round-22 evidence on the exact frozen Round-22 source tree.",
    ])
    require("DSH current Round-21 worker socket-parent truth", dsh, [
        "Round-21 handles a narrow adapter-owned socket-parent mode for HarnessWorker's default derived path with stateRoot".replace("handles", "adds"),
        "Round-21 adds a narrow adapter-owned socket-parent mode for HarnessWorker's default derived path with stateRoot.",
        'preparePrivateSocketPath(socketPath, stateRoot, {configured, adapterOwned}) requires mutually exclusive booleans; explicit configured socketPath, direct/default CLI without opt-in and unopted helpers retain prior strict or legacy contracts without this alias allowance.',
        'adapterOwned requires string/String stateRoot, raw absolute parent equal to path.resolve(String(stateRoot))/pact-harness and a derived dsh-<pid>-<counter>.sock leaf.',
        'It resolves the operator state-root alias to its physical root, refuses the filesystem anchor, requires the canonical pact-harness parent to already be a real same-UID exact-0700 directory or creates only missing directories 0700 beneath the resolved prefix, never chmods or repairs an existing broad, foreign, symlinked or mismatched leaf, requires canonical parent equality with expected parent and observed raw-parent realpath, and returns raw absolute alias spelling so a short operator symlink alias can start a real worker within AF_UNIX limits.',
        'Existing below-root symlinked parents are refused with typed StatePathError MIRROR_SYMLINKED_COMPONENT, while existing broad, foreign-owned, non-directory or bad-shape leaves are refused with typed StatePathError STATE_PATH_UNSAFE without victim mutation.',
        'HarnessWorker passes hidden optional --adapter-state-root only for this opt-in default.',
        'warm.serve(strict_parent=True, adapter_state_root=...) validates before hooks import, revalidates after tree pin before unlink/bind requiring the same canonical parent path, and write_identity_record(adapter_state_root=..., expected_parent=validated_parent) revalidates before payload and again before dead-record pruning or temp creation.',
        'Raw spelling is kept for bind, identity and cleanup.',
        'These point-in-time same-UID cooperating-agent pathname checks compare canonical paths, not inodes or directory-handle identities; they give no openat2 atomicity or privilege separation and cannot prevent concurrent same-UID rename between validation and bind/write.',
    ])
    require("DSH retained Round-21 resolver record and Round-22 supersession", dsh, resolver_claims[:6] + [
        "The earlier Round-19 and Round-20 proof-authority sentences and Round-20 default-socket-repair or session-leaf classifications are historical records of superseded generations only; current proof authority is only the final official emitted-and-audited Round-21 receipts on the exact frozen Round-21 source tree.",
        "These Round-21 product corrections change no installed host, parity verdict or promotion.",
        "Dated owner candidate observations are not official evidence and establish no measured count or eligibility; only final emitted and audited Round-21 receipts at the exact frozen Round-21 source tree establish current measured counts.",
        "Round-22 supersedes that Round-21 official proof authority and its earlier ancestor-ownership wording; the current Round-22 rules that follow govern.",
        "Round-22 refines ownership checks for the Round-21 adapter-owned strict socket-parent mode without adding an installed-host patch or widening legacy helpers.",
        "Existing below-root symlinked parents remain typed MIRROR_SYMLINKED_COMPONENT, while existing broad, foreign-owned, non-directory or bad-shape leaves remain typed STATE_PATH_UNSAFE without victim mutation.",
        "These remain point-in-time cooperating same-UID pathname checks, not inode or directory-handle identity, openat2 atomicity, privilege separation, or TOCTOU immunity.",
    ])
    require("DSH Round-20 state-leaf publication truth", dsh, [
        "both the existing-leaf preflight before temporary creation and the second leaf check after fsync and close require a regular file after symlink refusal.",
        "An existing directory or other non-regular leaf is rejected as typed STATE_PATH_UNSAFE with exact message pact-dsh: state leaf is not a regular file: <canonical target>, without chmod, replacement or a new persistent directory, with only the owned temporary cleaned up.",
        "At rename only a native error whose code is EISDIR is normalized to typed StatePathError STATE_PATH_UNSAFE with the same exact canonical-target message and original native Error preserved as cause; every other rename error is rethrown as the identical original object without guessed errno mapping.",
        "These are point-in-time path guards without a pinned directory handle: same-UID substitution can still make publication fail typed on the host, but it is neither prevented nor rolled back.",
        "EISDIR mapping was directly observed only on the macOS host; other errnos are synthetic injected objects only, and deterministic instrumentation at the fsync or rename seam is not a scheduler or multiprocess race proof.",
        "Those Round-20 product corrections changed no installed host, parity verdict or promotion.",
    ])
    # Shared raw policy admission contract, preserved raw provenance and separate sanitization.
    assert "A present turn_stop gate must be a string of at most 200 Unicode code points with at least one code point outside the 30-code-point blank set: U+0009 through U+000D, U+001C through U+0020, U+0085, U+00A0, U+1680, U+2000 through U+200A, U+2028, U+2029, U+202F, U+205F, U+3000 and U+FEFF." in plan_history
    assert "U+200B is nonblank and host trim or strip is not the contract." in plan_history
    assert "A present non-string, overlong or raw-blank gate rejects the whole envelope." in plan_history
    assert "The raw validated gate is preserved unchanged for policy selection and provenance" in plan_history
    assert "pure control code point such as U+0001 is admitted raw and drives policy while separate diagnostic rendering sanitization omits it from the rendered attribution or guidance suffix." in plan_history
    assert "Rendered attribution is therefore not a claim of visual gate exactness." in plan_history
    assert "absent or null remains wire-valid legacy attribution without authority, guidance or steering suppression." in plan_history
    assert "turnStopOf returns only continue:false, stopReason and gate string-or-null." in plan_history
    assert "the fold preserves the first authored winner and its own gate, and a later authored stop replacing an earlier fallback carries its own gate." in plan_history
    assert "Version-1 bytes remain unchanged and unattributed legacy attribution cannot authorize a v1 stop; older strict readers reject the field fail-closed without a new handshake." in plan_history
    # Independent per-origin turn-stopping policy and enforced-first block/refusal selection.
    assert "**Independent per-origin turn-stopping policy and enforced-first block/refusal selection.**" in plan_history
    assert "The adapter keeps turn_stop origin handling independent of and earlier than block selection, while block/refusal selection itself is enforced-first." in plan_history
    assert "At tools/pre-execute, the raw validated gate selects origin policy and is preserved for provenance while emitted log fields are sanitized, bounded renderings rather than raw values." in plan_history
    assert "An enforced origin appends bounded visible guidance once only to an existing enforced deny and logs turn_stop_requested with shadowed:false carrying sanitized, bounded turn_stop attribution hook and gate fields and a sanitized, bounded reason, never raw values; it never fabricates a deny or guidance when the enforced path produced none." in plan_history
    assert "Rendering may omit control characters, normalize line endings, truncate overlong fields or show a pure-control raw gate as empty without replacing or changing the raw gate used in policy or provenance." in plan_history
    assert "A shadow origin logs turn_stop_requested with shadowed:true and those same rendered attribution and reason fields as diagnostic only without guidance or altering unrelated enforced decisions; off is silent and inert; missing or null origin logs bounded turn_stop_unattributed with gate:null and rendered attribution hook and a sanitized, bounded reason without guidance or suppression." in plan_history
    assert "At agent/turn-stopping, when a validated turn_stop exists the adapter first evaluates its own origin gate originMode independently of any block directives." in plan_history
    assert "An enforce origin logs turn_stop_requested with hostAlreadyStopping:true, omits the shadowed field entirely, and returns immediately suppressing steering regardless of whether any enforced block exists; its emitted hook and gate fields are sanitized, bounded turn_stop attribution renderings and its reason is a sanitized, bounded stopReason rendering, never raw fields and never from a block; the raw validated gate still drives origin policy and provenance even when its rendered form is empty." in plan_history
    assert "A shadow origin always logs turn_stop_requested with those same rendered attribution and reason fields shadowed:true and hostAlreadyStopping:true, then continues regardless of an enforced block and does not suppress that block steering." in plan_history
    assert "Off is silent and continues; missing/null logs turn_stop_unattributed gate:null carrying rendered attribution hook and a sanitized, bounded reason and continues." in plan_history
    assert "Legacy, off or unattributed stops do not themselves suppress later block policy." in plan_history
    assert "Only after those origin decisions, the separate block branch selects the first visible enforced block, enforced-first over earlier shadow or off blocks; that block alone steers using its own gate and sanitized bounded reason unless loop guard, a missing sink or a failed steer prevents it." in plan_history
    assert "If no enforced block is visible, a visible shadow block yields only the existing would-have-refused-turn-end diagnostic and never steers." in plan_history
    assert "The same block branch applies when no turn_stop is present." in plan_history
    assert "enforced-first pre-step/post-execute block or refusal selection" in plan_history
    assert "The agent/turn-stopping origin log never reports shadowed:false, and a block gate or reason is never the source of an origin log." in plan_history
    assert "Existing block, loop and sink behavior is otherwise preserved; no graceful host turn end, steering capability or enforcement promotion is claimed." in plan_history
    assert "hostAlreadyStopping:true omitting the shadowed field, while shadow-first cases fall back" not in plan_history
    assert "turn-stopping uses the first visible enforced block and logs" not in plan_history
    assert "Only when no enforced block is visible does it use the first visible shadow block as diagnostic" not in plan_history
    # Historical Round-17c/d acceptance and retained authority remain dated history.
    require("plan historical retained receipt authority", plan_history, [
        "Earlier Round-17 staged stdout, SIGTERM masking, termination dominance, cleanup-reporting masks and failsafe, narrow RuntimeError pass-through, accurate owned_group_verified proof propagation and preserved scratch remain retained.",
        "These adapter-support and policy corrections are separate from owned receipts observation and do not alter any parity verdict.",
        "The product turn-stop correction is confined to DSH adapter and Python contract behavior and adds no installed-host patch or gate-promotion change.",
        "Raw blank-set admission, preserved raw gate provenance, independent per-origin turn-stopping policy with truthful host-enforcement logging, and enforced-first pre-step/post-execute block or refusal selection refine Round-17 policy without changing EXT-F05 external guidance-only limits.",
        "Round-17a bounded canonical task ids and dependency references, compact hidden unpredictable atomic temporary names, fail-closed symlink/foreign/non-directory checks and retained Round-16 forge-readiness/task hardening remain as previously accepted.",
        "The fresh controlled rc4 F05 boundary probe exercises 14 checks",
        "No fresh complete Round-17c/d passing runtime-witness or evidence-suite count and no officially measured R17c/d predicate total are asserted here.",
    ])
    # Current Round-19 documentation-only observer lifecycle and character semantics.
    require("plan current observer ownership and counts", plan_current, [
        "Round-18 documentation-only corrections state its lifecycle and character-count semantics accurately without changing receipts-production behavior.",
        "In owned evidence tooling, payload serialization and the literal cleanup failsafe are bounded in memory before attaching the embedded reporting stdout delivery observer, which wraps only the active Python-level stdout text seam.",
        "It records Python-level write and flush outcomes, counts Python str characters returned by strict built-in int counts against the staged text length, and confirms delivery only after at least one write, exact complete character counts, and a clean unambiguous flush.",
        "These are character counts, not byte measurements: the active json.dumps default ASCII escaping makes them coincide with UTF-8 byte counts for that active serialized payload only, and this fact does not generalize to arbitrary Unicode text or native streams.",
        "Payload serialization and the literal cleanup failsafe are therefore prepared before observer attachment; the observer counts Python str characters, and only the active ASCII-escaped JSON payload happens to equate those character counts with UTF-8 bytes.",
    ])
    require("plan current observer retry and fail-closed boundaries", plan_current, [
        "After attachment, failed attempts retry only while the observer reports the stream untouched, with zero characters forwarded and no ambiguity; only a rejected write returning strict integer zero can leave it untouched for bounded retry, whereas an exception, non-integer, None, out-of-range or short positive count, or non-None flush result is ambiguous and suppresses any further write.",
        "Complete confirmed delivery returns immediately and is never retried.",
        "A writer seam claiming success without observer confirmation while untouched breaks to a single checked direct cleanup failsafe, or fails the ordinary commit; bounded retry exhaustion also fails closed.",
        "Once any positive character count was forwarded or an attempt is ambiguous, cleanup append is suppressed and cleanup failure is reported at reserved exit 86.",
        "Partial or ambiguous ordinary delivery raises delivery_error ProcessCleanupError mapped to reserved exit 86 without a cleanup suffix even if complete-looking characters were forwarded; partial cleanup JSON may leave only a prefix and still exits 86.",
        "Direct file-descriptor, pre-bound native or external writes, SIGKILL, os._exit, native crash and hard termination are outside the observer; it is not transactional and gives no exactly-once guarantee on a broken stream.",
        "The older description that retried cleanup serialization only while delivery was confirmed or spoke of complete-byte counts is withdrawn.",
    ])
    require("plan current retained authority and limits", plan_current, [
        "The existing ordinary and cleanup authority, reserved exit 86, accurate owned_group_verified proof propagation, preserved scratch, and direct-file-descriptor/native/non-Python limits remain retained; no fresh complete Round-22 passing runtime-witness or evidence-suite count and no officially measured Round-22 predicate total are asserted here.",
    ])
    assert "re-raises the original exception" not in plan_current
    require("plan current T0 governance", plan_current, [
        "F-TR-01 remains controlling governance truth: promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts.",
        "The generic audit validates receipt, schema, manifest, inventory, archive and closure structure only; it never reads gate-matrix.json or computes coverage or eligibility.",
        "Audit success says nothing about whether eligible:true is justified.",
        "The declarative Round-22 eligible:true condition is justified only when the final official emitted-and-audited Round-22 EV-RUNTIME-F01-ARMS schemaVersion 2 receipt establishes comparison.result match, all emitted predicates true, the full emitted arm matrix matched pinned-hook expectations and binding to that exact frozen Round-22 source tree; stale evidence leaves the declaration unjustified without rewriting live gate behavior.",
        "Only final emitted and audited Round-22 receipts establish actual measured counts; they are never anticipated, and no fixed new F01 numeric total is asserted in advance.",
        "D7, D8 and worktree_guard remain shadow, blocked and ineligible for their documented external or separately unproven facts; EXT-F05 remains a documented external limit and no frozen oracle verdict is upgraded.",
        "The excluded claims sidecar, only when separately authorized after final freeze and emission, is a supplementary Round-22 witness and provenance snapshot under plan revision 25 and audit run final-round22- plus the first eight live source-fingerprint characters; it is never evidence, an oracle, a closure decision or source truth.",
        "Dynamic truth tests derive the live fingerprint and read actual emitted receipts; they never hardcode prospective hashes and never suppress freshness failures.",
    ])
    # Current claims never retain the withdrawn prose or mislabel dated history.
    for stale in [
        "treats delivery as confirmed only after at least one write, strict integer return counts covering exactly the expected bytes",
        "Cleanup-failure serialization retries only while delivery remains confirmed",
        "Once any byte was forwarded",
        "complete-looking ordinary bytes may already be present",
        "initial Round-17 official generation is superseded historical evidence and supplies no current proof.",
    ]:
        assert stale not in plan_current, stale
    for stale in ["## 27. Revision 19 Addendum", "## 28. Revision 20 Addendum"]:
        assert stale not in plan, stale

    # ---- README current c/d condition, observer authority and limits. ----
    require("README current proof", readme, [
        "Current proof is the final official Round-22 EV-RUNTIME-F01-ARMS receipt only when emitted and audited on the exact frozen Round-22 source tree: schemaVersion 2, comparison.result: match, all emitted predicates true and its full emitted arm matrix matched pinned-hook expectations, bound to that source.",
        "Missing, stale, unaudited or mismatching evidence supplies no current proof.",
        "The Round-20 official generation, the Round-19 official generation, the Round-18 official generation, the Round-17c/d official generation, the Round-17 initial official, the Round-16 official, the Round-15 official, the Round-14 official, the Round-13 official, the Round-12 official, the Round-11 official, the Round-10 official, the Round-9 official, the Round-8 official, the Round-7 official, the Round-6 official, the Round-5 staged (never official), Round-4 official, Round-3 official, Round-2, Round-1 rc.3 and flat-only receipts are superseded historical evidence and cannot retain eligibility.",
    ])
    require("README R17cd summary", readme, [
        "Round-17c/d refines the Round-17 receipt report classification, origin-gate and task/atomic-path corrections without patching the installed host or adding a runtime-witness arm or predicate.",
        "It shares across JavaScript and Python the raw policy admission rule for a present turn_stop gate: at most 200 Unicode code points with at least one code point outside the 30-code-point blank set U+0009 through U+000D, U+001C through U+0020, U+0085, U+00A0, U+1680, U+2000 through U+200A, U+2028, U+2029, U+202F, U+205F, U+3000 and U+FEFF.",
        "U+200B is nonblank; host trim or strip is not the contract; the raw validated gate drives policy and provenance while emitted turn-stop log hook, gate and reason fields are sanitized and bounded renderings rather than raw values: they may omit control characters, normalize line endings, truncate overlong text or render a pure-control raw gate empty, without changing the raw gate used for policy.",
        "At tools/pre-execute, an enforced origin appends bounded visible guidance once only to an existing enforced deny and logs turn_stop_requested with shadowed:false carrying those rendered attribution hook and gate fields and a sanitized, bounded reason, never the raw gate, and never fabricates a deny or guidance when none exists; a shadow origin logs turn_stop_requested shadowed:true as diagnostic only without guidance or altering unrelated enforced decisions; off is silent; missing or null origin logs turn_stop_unattributed gate:null carrying rendered attribution hook and a sanitized, bounded reason and gives no guidance or suppression.",
        "Block/refusal selection is enforced-first: post-execute selects the first visible enforced block even after earlier shadow or off blocks and uses the first visible shadow only as fallback diagnostic; pre-step rejects on the first visible enforced deny and logs a shadow only when none is enforced.",
        "At agent/turn-stopping, turn_stop origin handling is independent of and happens before block selection.",
        "When a validated turn_stop exists, the adapter evaluates its own stop origin gate first: an enforce origin logs turn_stop_requested with hostAlreadyStopping:true, omits the shadowed field entirely, and returns immediately suppressing steering regardless of whether any enforced block exists, using the sanitized, bounded turn_stop attribution hook and gate fields and a sanitized, bounded reason rather than any block, while the raw validated gate still drives policy and provenance even when rendered fields omit characters or a pure-control raw gate renders empty; a shadow origin always logs turn_stop_requested carrying those same rendered attribution and reason fields with shadowed:true and hostAlreadyStopping:true, then continues regardless of an enforced block so that block can still steer; off is silent and continues; missing/null logs turn_stop_unattributed with gate:null carrying rendered attribution hook and a sanitized, bounded reason and continues.",
        "A legacy, off or unattributed stop does not itself suppress later block policy.",
        "After those origin decisions, the separate block branch steers alone with the first visible enforced block using its own gate and sanitized bounded reason unless loop guard or an unavailable or failing sink prevents it; with no visible enforced block, a visible shadow block yields only the existing would-have-refused-turn-end diagnostic and never steers.",
        "The same block branch applies when no turn_stop is present.",
        "The agent/turn-stopping origin log never reports shadowed:false, and a block gate or reason is never the source of an origin log.",
    ])
    require("README R17cd observed delivery semantics", readme, observer_truth)

    require("README R17cd observer truth and retained authority", readme, [
        'Round-17c/d introduced a bounded embedded reporting stdout delivery observer at that active Python-level reporting seam; Round-18 documentation-only corrections state its lifecycle and character-count semantics accurately without changing receipts-production behavior.',
        'In owned evidence tooling, payload serialization and the literal cleanup failsafe are bounded in memory before attaching the embedded reporting stdout delivery observer, which wraps only the active Python-level stdout text seam.',
        'It records Python-level write and flush outcomes, counts Python str characters returned by strict built-in int counts against the staged text length, and confirms delivery only after at least one write, exact complete character counts, and a clean unambiguous flush.',
        'These are character counts, not byte measurements: the active json.dumps default ASCII escaping makes them coincide with UTF-8 byte counts for that active serialized payload only, and this fact does not generalize to arbitrary Unicode text or native streams.',
        'After attachment, failed attempts retry only while the observer reports the stream untouched, with zero characters forwarded and no ambiguity; only a rejected write returning strict integer zero can leave it untouched for bounded retry, whereas an exception, non-integer, None, out-of-range or short positive count, or non-None flush result is ambiguous and suppresses any further write.',
        'Complete confirmed delivery returns immediately and is never retried.',
        'A writer seam claiming success without observer confirmation while untouched breaks to a single checked direct cleanup failsafe, or fails the ordinary commit; bounded retry exhaustion also fails closed.',
        'Once any positive character count was forwarded or an attempt is ambiguous, cleanup append is suppressed and cleanup failure is reported at reserved exit 86.',
        'Partial or ambiguous ordinary delivery raises delivery_error ProcessCleanupError mapped to reserved exit 86 without a cleanup suffix even if complete-looking characters were forwarded; partial cleanup JSON may leave only a prefix and still exits 86.',
        'Direct file-descriptor, pre-bound native or external writes, SIGKILL, os._exit, native crash and hard termination are outside the observer; it is not transactional and gives no exactly-once guarantee on a broken stream.',
    ])
    require("README retained authority", readme, [
        "The embedded runner uses one reporting classification and emission authority: ordinary stdout is staged in memory, SIGTERM is masked for emission, handled or pending OS signals and ownership proof are checked, and handled or deferred SIGTERM dominates ordinary success or errors including the emit step; ordinary output is withheld whenever termination was observed or proof is unavailable.",
        "The prior broad RuntimeError pass-through is narrowed to cleanup-classified ProcessCleanupError only; raw RuntimeError or other unexpected BaseException at wait, finalization or reporting checkpoints enters bounded anchored cleanup and produces a truthful ProcessCleanupError or embedded reserved exit 86.",
        "A public ProcessCleanupError has owned_group_verified True only from a fresh verified drain, actual reap, or an early ordinary failure before the child started",
        "Only catchable handled SIGTERM and injected BaseException at controlled checkpoints are covered; SIGKILL, os._exit, native crash, direct file-descriptor writes and hard termination remain outside it.",
        "A narrow final ordinary-stdout underlying-delivery race remains inherent, and Python handlers are not universal asynchronous-signal safety.",
        "Internal retry bounds and deadlines are implementation limits, not public timing guarantees, and this is not universal process-tree containment.",
        "the embedded runner reports cleanup failure as structured JSON with reserved exit 86, including handled catchable interruption, and it installs no SIGTERM handler on module import.",
        "processGroupSupervised: true",
        "processGroupAnchoring: identity_anchored_non_reaping_unreaped_leader",
    ])
    require("README retained product hardening and provenance", readme, [
        "Round-17c/d corrects the turn-stop policy and shared blank-gate contract in adapter and Python product code with no installed-host patch and no gate verdict or promotion change.",
        "The shared raw blank set admits only a present gate with at least one code point outside the listed 30 code points; raw validated attribution is preserved for policy and provenance even when separate rendering sanitization drops control characters.",
                "Pre-step and post-execute select enforced blocks before shadow or off entries.",
        "Emitted turn-stop log hook, gate and reason fields are sanitized, bounded renderings rather than raw values; they may omit control characters, normalize line endings, truncate overlong text or render a pure-control raw gate empty without changing raw policy.",
        "At tools/pre-execute, an enforced origin logs turn_stop_requested with shadowed:false carrying those rendered attribution hook and gate fields and a sanitized, bounded reason only when an existing enforced deny receives bounded visible guidance, and never fabricates a deny or guidance; a shadow origin logs turn_stop_requested shadowed:true with those same rendered fields as diagnostic only without guidance or altering unrelated enforced decisions; off is silent; missing or null logs turn_stop_unattributed gate:null carrying rendered attribution hook and a sanitized, bounded reason.",
        "At agent/turn-stopping, a validated turn_stop is handled first by its own origin gate, independently of any block: an enforce origin logs turn_stop_requested carrying those rendered attribution and reason fields with hostAlreadyStopping:true, omits the shadowed field and returns immediately suppressing steering regardless of any block; a shadow origin always logs turn_stop_requested carrying those rendered attribution and reason fields with shadowed:true and hostAlreadyStopping:true and continues regardless of any enforced block; off is silent and continues; missing or null logs turn_stop_unattributed gate:null carrying rendered attribution hook and a sanitized, bounded reason and continues.",
        "Only after those origin decisions, the separate block branch steers with the first visible enforced block using its own gate and sanitized bounded reason; with no enforced block, a visible shadow block logs only the existing would-have-refused diagnostic and never steers.",
        "A legacy, off or unattributed stop does not itself suppress later block policy, and the same block branch applies with no turn_stop.",
        "The agent/turn-stopping origin log never reports shadowed:false.",
        "automatic compact-name collision fails closed as typed STATE_PATH_UNSAFE without replacing or deleting the existing entry, and explicit legacy temporarySuffix behavior is unchanged.",
        "Task-mirror ids are bounded to at most 250 trimmed safe characters; dependency references retain only valid canonical ids in original order including duplicates and drop invalid, non-string or overlong entries without coercion, inverse blocks derive only from valid sibling references, and canonical writes normalize id, blockedBy and blocks while leaving writeScopes untouched.",
        "The provenance/ext-evidence.json file is produced in the earlier generation phase: its archiveVerification.objectCount is computed at generatedAtUtc before the boundary lane later archives its scripts, so it can be lower than the final bundle count.",
        "For example, the initial Round-17 provenance snapshot recorded 38 objects while the final accepted manifest and audit recorded 40.",
        "No fixed future provenance or archive count is claimed in advance, and a provenance snapshot count is never substituted for final manifest or audit counts.",
    ])
    assert readme.count("The prior broad RuntimeError pass-through is narrowed to cleanup-classified ProcessCleanupError only;") >= 1
    assert readme.count("ordinary output is withheld whenever termination was observed or proof is unavailable.") >= 1
    assert readme.count("this is not universal process-tree containment.") >= 1
    assert "processTreeSupervised: true" not in readme
    assert "guarantees universal containment" not in readme
    require("README observed delivery truth", readme, observer_truth)
    assert "Round-17c/d introduced a bounded embedded reporting stdout delivery observer at that active Python-level reporting seam; Round-18 documentation-only corrections state its lifecycle and character-count semantics accurately without changing receipts-production behavior." in readme
    assert "Round-17c/d adds a bounded embedded reporting stdout delivery observer only at that active Python-level seam" not in readme

    # ---- DSH: dated status, raw admission, enforced-first policy, observer and provenance. ----
    require("DSH current status", dsh, [
        "**Round-22 final evidence status.** Current official evidence is the final Round-22 evidence generation only when emitted and audited on the exact frozen Round-22 source tree.",
        "Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set, enforced-first block/refusal selection and independent per-origin turn-stopping policy with truthful host-enforcement logging, and bounded embedded stdout delivery observation with partial or ambiguous delivery reported as cleanup failure at reserved exit 86 in owned evidence tooling, with no installed-host patch, no graceful-turn-end claim and no gate verdict or promotion changes.",
        "The Round-21 official generation, The Round-20 official generation, The Round-19 official generation, the Round-18 official generation, the Round-17c/d official generation, the Round-17 initial official, The Round-16 official, the Round-15 official",
    ])
    require("DSH current proof and sidecar", dsh, [
        "Round-17c/d refines the Round-17 receipt report classification, origin-gate and task/atomic-path corrections without patching the installed host or adding a runtime-witness arm or predicate.",
        "The excluded claims sidecar is a supplementary Round-22 witness/provenance snapshot bound to the final official emitted-and-audited Round-22 generation when current, under plan revision 25 with audit run name final-round22- plus the first eight hexadecimal characters of the current frozen source fingerprint; it is never evidence, an oracle or a source of truth for the tracked matrices.",
        "The Round-21 official generation, The Round-20 official generation, The Round-19 official generation, the Round-18 official generation, the Round-17c/d official generation, the Round-17 initial official, The Round-16 official, the Round-15 official",
    ])
    require("DSH raw gate admission", dsh, [
        "Round-17c/d makes the gate admission rule a shared raw policy contract.",
        "A present gate must be a string of at most 200 Unicode code points (TURN_STOP_GATE_MAX_CHARS) with at least one code point outside the shared 30-code-point blank set: U+0009 through U+000D, U+001C through U+0020, U+0085, U+00A0, U+1680, U+2000 through U+200A, U+2028, U+2029, U+202F, U+205F, U+3000 and U+FEFF.",
        "U+200B is nonblank and host trim or strip is not the contract.",
        "The raw validated gate is preserved unchanged for policy and provenance; separate diagnostic rendering sanitization may omit control characters from the rendered attribution or guidance even though those raw code points still drive admission and policy selection.",
        "An absent or null gate remains legacy unattributed as before.",
        "Version-1 wire bytes remain unchanged and cannot carry turn_stop; older strict readers reject the additive field so version skew fails closed without a new handshake.",
        "The mirrored Python contract exposes the same 30-code-point set and admits a present raw nonblank gate of at most 200 code points; the decoder stamps the actual emitting hook including generated missing-reason fallback; the fold preserves the first authored winner and a later authored stop replacing an earlier fallback carries its own gate.",
    ])
    require("DSH detailed enforced-first policy", dsh, [
        "The turn_stop origin policy is evaluated independently of block selection.",
        "At tools/pre-execute, the raw validated gate selects origin policy and is preserved for provenance while emitted log fields are sanitized, bounded renderings rather than raw values.",
        "An enforce origin appends bounded visible guidance once only to an existing enforced deny and logs turn_stop_requested with shadowed:false carrying sanitized, bounded turn_stop attribution hook and gate fields and a sanitized, bounded reason, never the raw gate or necessarily the verbatim actual hook; it never fabricates a deny or guidance when no enforced deny exists.",
        "Rendering may omit control characters, normalize line endings, truncate overlong fields or show a pure-control raw gate as empty without replacing or changing the raw gate used for policy or provenance.",
        "A shadow origin logs turn_stop_requested with shadowed:true and those same rendered attribution and reason fields as diagnostic only without guidance or altering unrelated enforced decisions; off is silent and inert; a missing or null origin logs distinct bounded turn_stop_unattributed with gate:null and rendered attribution hook and sanitized, bounded reason and gives no guidance or suppression.",
        "At agent/turn-stopping, when a validated turn_stop exists, the adapter first evaluates that stop directive's own origin gate independently of any block directives.",
        "An enforce origin logs turn_stop_requested with hostAlreadyStopping:true, omits the shadowed field entirely and returns immediately without steering, regardless of whether any enforced block exists; its emitted hook and gate fields are sanitized, bounded turn_stop attribution renderings and its reason is a sanitized, bounded stopReason rendering, never raw fields and never from a block; the raw validated gate still drives origin policy and provenance even when its rendered form is empty.",
        "A shadow origin always logs turn_stop_requested with those same rendered attribution and reason fields, shadowed:true and hostAlreadyStopping:true, then continues regardless of any enforced block and does not suppress that block's steering.",
        "Off is silent and continues; missing or null origin logs turn_stop_unattributed with gate:null and rendered attribution hook and sanitized, bounded reason and continues.",
        "A legacy, off or unattributed stop does not itself suppress later block policy.",
        "Only after those origin decisions, the separate block branch selects the first visible enforced block even after an earlier shadow or off block; that block alone steers using its own gate and sanitized, bounded reason unless loop guard or an unavailable or failing sink prevents it.",
        "If no enforced block is visible, a visible shadow block yields only the existing would-have-refused-turn-end diagnostic and never steers.",
        "The same block branch applies when no turn_stop is present.",
        "Post-execute selects the first visible enforced block even after an earlier shadow or off block and uses the first visible shadow diagnostic only if none is enforced; pre-step rejects on the first visible enforced deny and logs a shadow only when none is enforced.",
        "The agent/turn-stopping origin log is either shadowed:true or omits shadowed and never reports shadowed:false, and a block gate or reason is never the source of an origin log.",
        "Existing block, loop and sink behavior is otherwise preserved.",
        "Fresh D7 acceptance for acceptance_stall_launcher requires the real additive gate on the validated v2 stop and rejects missing, null, blank, overlong, non-string, wrong-origin or cross-mode-differing gates; it verifies controlled calls 1–6, shadow never steering enforcement, and structured intent plus diagnostic guidance only.",
        "The fresh controlled rc4 F05 probe exercises 14 checks and the Round-22 F05 boundary receipt carries 18 emitted predicates, adding two positive attribution controls beyond the historical 16; historical Round-16 evidence remains 16 and is never substituted for current proof.",
        "No installed live host or model turn is ended gracefully: D7 remains shadow, blocked and ineligible, and EXT-F05 remains the documented external host limit without a graceful turn-end control channel.",
    ])
    require("DSH governance summary policy and fresh validators", dsh, [
        "Block and refusal selection is enforced-first, while agent/turn-stopping turn_stop origin handling is independent of and evaluated before block selection.",
        "At tools/pre-execute the raw validated gate selects origin policy and is preserved for provenance while emitted turn_stop_requested and turn_stop_unattributed hook, gate and reason fields are sanitized, bounded renderings rather than raw values; rendering may omit control characters, normalize line endings, truncate overlong fields or show a pure-control raw gate as empty without replacing or changing the raw gate used for policy.",
        "An enforced origin appends bounded visible guidance once only to an existing enforced strict deny and logs turn_stop_requested with shadowed:false carrying sanitized, bounded attribution hook and gate fields and a sanitized, bounded reason, never the raw gate or necessarily the verbatim actual hook; it never fabricates a deny or guidance when none exists.",
        "A shadow origin logs turn_stop_requested with shadowed:true and those same rendered attribution and reason fields as diagnostic only without guidance or altering unrelated enforced decisions; off is silent and inert; missing or null origin logs distinct bounded turn_stop_unattributed with gate:null and rendered attribution hook and sanitized, bounded reason and no guidance or suppression.",
        "At agent/turn-stopping, when a validated turn_stop exists the adapter first evaluates its own stop origin gate independently of any block directives: an enforce origin logs turn_stop_requested with hostAlreadyStopping:true, omits the shadowed field entirely and returns immediately suppressing steering regardless of whether any enforced block exists, using sanitized, bounded turn_stop attribution hook and gate fields and a sanitized, bounded reason rather than any block; the raw validated gate still drives policy and provenance even when its rendered form is empty; a shadow origin always logs turn_stop_requested carrying those same sanitized, bounded attribution and reason fields with shadowed:true and hostAlreadyStopping:true and continues regardless of any enforced block, without suppressing that block steering; off is silent and continues; missing or null origin logs turn_stop_unattributed gate:null carrying rendered attribution hook and a sanitized, bounded reason and continues.",
        "A legacy, off or unattributed stop does not itself suppress later block policy.",
        "After those origin decisions, the separate block branch selects the first visible enforced block even after an earlier shadow or off entry and that block alone steers using its own gate and sanitized bounded reason unless loop guard or an unavailable or failing sink prevents it; with no visible enforced block, a visible shadow block yields only the existing would-have-refused-turn-end diagnostic and never steers.",
        "The same block branch applies when no turn_stop is present.",
        "The agent/turn-stopping origin log is either shadowed:true or omits shadowed and never reports shadowed:false, and a block gate or reason is never the source of an origin log.",
        "Existing block, loop and sink behavior is otherwise preserved, and no graceful host turn end, steering capability or enforcement promotion is claimed.",
        "Fresh D7 validation requires the real additive gate naming acceptance_stall_launcher and rejects missing, null, raw-blank, overlong, non-string, wrong-origin and cross-mode-differing gates while retaining its deterministic 209 emitted predicates and controlled calls 1–6 shadow-never-steering evidence.",
        "Fresh F05 boundary validation likewise requires that real gate; the fresh controlled rc4 probe exercises 14 checks and the fresh Round-22 F05 boundary receipt carries 18 emitted predicates, adding two positive attribution controls beyond the historical 16, which remains 16 and is never substituted.",
        "This remains structured intent and diagnostic guidance only: no installed live host or model turn is ended gracefully, D7 stays shadow, blocked and ineligible, and EXT-F05 remains a documented external limit.",
        "These turn-stop and policy corrections are product/contract changes separate from owned receipts observation tooling and change no installed host, gate verdict, parity verdict or promotion status.",
    ])

    require("DSH observer and retained receipt authority", dsh, [
        "The embedded runner uses one reporting classification and emission authority: ordinary stdout is staged in memory, SIGTERM is masked for emission, handled or pending OS signals and ownership proof are checked, and handled or deferred SIGTERM dominates ordinary success or errors including the emit step; ordinary output is withheld whenever termination was observed or proof is unavailable.",
        "The prior broad RuntimeError pass-through is narrowed to cleanup-classified ProcessCleanupError only; raw RuntimeError or other unexpected BaseException at wait, finalization or reporting checkpoints enters bounded anchored cleanup and produces a truthful ProcessCleanupError or embedded reserved exit 86.",
        "Only catchable handled SIGTERM and injected BaseException at controlled checkpoints are covered; SIGKILL, os._exit, native crash, direct file-descriptor writes and hard termination remain outside it.",
        "A narrow final ordinary-stdout underlying-delivery race remains inherent, and Python handlers are not universal asynchronous-signal safety.",
        "Retained Round-14 to Round-16 boundaries: cleanup attempts use anchored TERM, grace and KILL under fixed absolute deadlines never reset",
        "Process snapshots decode strictly as UTF-8 and fail closed;",
        "unverified PGIDs are never numeric-signalled and there is no numeric liveness or signal after leader reaping and no fallback.",
        "Internal retry bounds and deadlines are implementation limits, not public timing guarantees, and this is not universal process-tree containment.",
    ])
    require("DSH observed delivery truth", dsh, observer_truth)
    require("DSH product hardening and provenance", dsh, [
        "Round-17c/d corrects the turn-stop policy and shared blank-gate contract in adapter and Python product code with no installed-host patch and no gate verdict or promotion change.",
        "The shared raw blank set admits only a present gate with at least one code point outside the listed 30 code points; raw validated attribution is preserved for policy and provenance even when separate rendering sanitization drops control characters.",
        "Pre-step and post-execute select enforced blocks before shadow or off entries.",
        "Emitted turn-stop log hook, gate and reason fields are sanitized, bounded renderings rather than raw values; they may omit control characters, normalize line endings, truncate overlong text or render a pure-control raw gate empty without changing raw policy.",
        "At tools/pre-execute, an enforced origin logs turn_stop_requested with shadowed:false carrying those rendered attribution hook and gate fields and a sanitized, bounded reason only when an existing enforced deny receives bounded visible guidance, and never fabricates a deny or guidance; a shadow origin logs turn_stop_requested with those same rendered fields shadowed:true as diagnostic only without guidance or altering unrelated enforced decisions; off is silent; missing or null logs turn_stop_unattributed gate:null carrying rendered attribution hook and a sanitized, bounded reason.",
        "At agent/turn-stopping, a validated turn_stop is handled first by its own origin gate independently of any block: an enforce origin logs turn_stop_requested carrying those rendered attribution and reason fields with hostAlreadyStopping:true, omits the shadowed field and returns immediately suppressing steering regardless of any block; a shadow origin always logs turn_stop_requested carrying those same rendered attribution and reason fields with shadowed:true and hostAlreadyStopping:true and continues regardless of any enforced block; off is silent and continues; missing or null logs turn_stop_unattributed gate:null carrying rendered attribution hook and a sanitized, bounded reason and continues.",
        "Only after those origin decisions, the separate block branch steers with the first visible enforced block using its own gate and sanitized bounded reason; with no enforced block, a visible shadow block logs only the existing would-have-refused diagnostic and never steers.",
        "The agent/turn-stopping origin log never reports shadowed:false, a block gate or reason is never the source of an origin log, and a legacy, off or unattributed stop does not itself suppress later block policy.",
        "The separate R17a atomic compact-name and bounded canonical task-reference hardening remains retained as described above.",
        "automatic compact-name collision fails closed as typed STATE_PATH_UNSAFE",
        "Task-mirror ids are bounded to at most 250 trimmed safe characters",
        "For audit provenance, provenance/ext-evidence.json is a Phase-A generation-time snapshot: its archiveVerification.objectCount is computed at generatedAtUtc before the boundary lane later archives its scripts, so that snapshot count can be lower than the final manifest and audit archive count.",
        "The final accepted manifest and audit are authoritative for the delivered evidence bundle, closure is assessed separately, and no fixed future object count is claimed in advance.",
        "For example, the initial Round-17 provenance snapshot recorded 38 objects while the final accepted manifest and audit recorded 40.",
    ])
    assert "Round-17c/dc" not in dsh and "Round-17c/dc" not in readme and "Round-17c/dc" not in plan
    assert "processTreeSupervised: true" not in dsh and "processTreeSupervised: true" not in plan
    assert dsh.count("this is not universal process-tree containment.") >= 1
    require("DSH observed no-exactly-once limit", dsh, observer_truth)
    assert "guarantees universal containment" not in dsh
    assert "Round-17 final evidence status" not in dsh
    assert "Promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts." in dsh
    assert "it never reads gate-matrix.json or checks per-receipt gate coverage or promotion eligibility." in dsh
    assert "gates.py checks static parity/blocker consistency only, not measured evidence coverage." in dsh

    # ---- Machine matrices carry the same c/d proof condition and dated supersession. ----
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
    require("gate merge witness Round-20 product corrections", merge_w, [
        "Round-20 tightens adapter-support confinement without an installed-host patch or any parity verdict or promotion change.",
        "project-memory pinned-baseline resolution probes raw stateRoot and baselinePath with os.path.realpath(strict=True) solely to detect an OS-reported symlink loop (ELOOP), raising typed ERROR_MISMATCH resolver_mismatch before any baselinePath is returned.",
        "Exact state-root message: cannot canonicalise state root: symlink loop detected while resolving state root. Exact baseline message: cannot canonicalise pinned baseline path: symlink loop detected while resolving baseline or its parent components.",
        "For adapter atomic state publication, both the existing-leaf preflight before temporary creation and the second leaf check after fsync and close require a regular file after symlink refusal.",
        "An existing directory or other non-regular leaf is rejected as typed STATE_PATH_UNSAFE with exact message pact-dsh: state leaf is not a regular file: <canonical target>, without chmod, replacement or a new persistent directory, with only the owned temporary cleaned up.",
        "At rename only a native error whose code is EISDIR is normalized to typed StatePathError STATE_PATH_UNSAFE with the same exact canonical-target message and original native Error preserved as cause; every other rename error is rethrown as the identical original object without guessed errno mapping.",
        "These are point-in-time path guards without a pinned directory handle: same-UID substitution can still make publication fail typed on the host, but it is neither prevented nor rolled back.",
    ])
    require("claim veto Round-20 product corrections", veto, [
        "Round-20 tightens adapter-support confinement without an installed-host patch or any parity verdict or promotion change.",
        "project-memory pinned-baseline resolution probes raw stateRoot and baselinePath with os.path.realpath(strict=True) solely to detect an OS-reported symlink loop (ELOOP), raising typed ERROR_MISMATCH resolver_mismatch before any baselinePath is returned.",
        "Exact state-root message: cannot canonicalise state root: symlink loop detected while resolving state root. Exact baseline message: cannot canonicalise pinned baseline path: symlink loop detected while resolving baseline or its parent components.",
        "For adapter atomic state publication, both the existing-leaf preflight before temporary creation and the second leaf check after fsync and close require a regular file after symlink refusal.",
        "These are point-in-time path guards without a pinned directory handle: same-UID substitution can still make publication fail typed on the host, but it is neither prevented nor rolled back.",
    ])
    require("merge short witness historical Round-20 product record", merge_s, [
        "Round-20 adds raw symlink-loop detection with strict realpath for project-memory stateRoot and baseline operands before lenient canonical resolution: ELOOP raises pathless typed resolver_mismatch with distinct exact state-root or baseline loop messages, state-root detection precedes the public availability gate, cyclic session-dir symlink-loop RuntimeError maps to the baseline mismatch, and other errors keep existing behavior; checks remain point-in-time only.",
        "Adapter state publication now requires a regular file at both existing-leaf checks, rejects existing directories or non-regular leaves with typed STATE_PATH_UNSAFE and cleans only its owned temporary, maps only native rename EISDIR to that typed error preserving its cause, rethrows all other errors identically, and claims no handle pin or race prevention or rollback.",
        "Host EISDIR mapping and deterministic seam tests are scoped observations only.",
        "Those Round-20 product corrections changed no parity verdict or promotion; only final audited Round-20 receipts at that earlier freeze established the then-current counts, and that authority statement and its receipts are historical only and superseded by Round-21.",
    ])
    historical_wrapper = "Historical earlier-round record, superseded by Round-21 and later Round-22 and retained for provenance only:"
    historical_r21 = "Historical Round-21 record, retained as accepted at that earlier freeze for provenance only; its product behavior remains landed except where Round-22 ownership qualifications refine it, and its official proof authority is superseded by Round-22."
    revised_old_r21 = "Round-21 supersedes the earlier Round-20 default derived adapter socket-parent repair description and its session-leaf loop classification; those earlier statements were later superseded or refined and do not describe current Round-22 startup or resolver classification; Round-22 further refines ancestor ownership and records F-ARCH-R21-01 as verified not a defect."
    require("matrix current Round-22 merge witness truth and historical ownership supersession", merge_w, [historical_wrapper, revised_old_r21, historical_r21,
        "Round-22 supersedes that Round-21 official proof authority and its earlier ancestor-ownership wording; the current Round-22 rules that follow govern.",
        "Round-22 refines ownership checks for the Round-21 adapter-owned strict socket-parent mode without adding an installed-host patch or widening legacy helpers.",
        "In JS strict existing-state validation, existing non-final ancestors may be owned by the current uid or root uid 0 (for example root-owned /private/tmp platform aliases); foreign-owned ancestors are refused before creating state or private directories or repairing them, while the final existing adapter-owned state root must be owned by the current uid and newly created directories are owned by the current user with mode 0700.",
        "Existing below-root symlinked parents remain typed MIRROR_SYMLINKED_COMPONENT, while existing broad, foreign-owned, non-directory or bad-shape leaves remain typed STATE_PATH_UNSAFE without victim mutation.",
        "Round-22 retains Round-21's dedicated cyclic pinned-session-leaf rejection and records architectural concern F-ARCH-R21-01 as verified not a defect, with no production resolver change.",
        "The pinned PACT v4.9.5 session-directory derivation sanitizes every character outside [A-Za-z0-9_-] to underscore, including dots; a raw public session id claude-md-baseline.json therefore maps to the distinct underscore leaf claude-md-baseline_json and cannot name the dotted baseline leaf claude-md-baseline.json.",
    ])
    require("matrix current Round-22 veto truth and historical supersession", veto, [historical_wrapper, revised_old_r21, historical_r21,
        "Round-22 refines ownership checks for the Round-21 adapter-owned strict socket-parent mode without adding an installed-host patch or widening legacy helpers.",
        "root-owned existing final state roots and foreign roots or ancestors are refused.",
        "foreign ancestors are refused before creation.",
        "Existing below-root symlinked parents remain typed MIRROR_SYMLINKED_COMPONENT, while existing broad, foreign-owned, non-directory or bad-shape leaves remain typed STATE_PATH_UNSAFE without victim mutation.",
        "These remain point-in-time cooperating same-UID pathname checks, not inode or directory-handle identity, openat2 atomicity, privilege separation, or TOCTOU immunity.",
        "The pinned PACT v4.9.5 session-directory derivation sanitizes every character outside [A-Za-z0-9_-] to underscore, including dots;",
    ])
    require("matrix current Round-22 merge side effects truth and historical supersession", merge_s, [historical_wrapper, historical_r21,
        "Round-22 supersedes that Round-21 official proof authority and its earlier ancestor-ownership wording; the current Round-22 rules that follow govern.",
        "Round-22 refines Round-21 adapter-owned socket-parent ownership: JS strict existing-state validation permits existing non-final ancestors owned by the current uid or root uid 0 but still requires the final existing adapter-owned state root to be owned by the current uid, refuses foreign ancestors before creation and creates missing owned directories at mode 0700;",
        "Python _canonical_adapter_root refuses the filesystem root and existing root-owned or foreign roots, requires an existing physical canonical root owned by the current effective uid, and permits a missing root only beneath an existing physical ancestor owned by the current effective uid or root, refusing foreign ancestors before creation.",
    ])
    turn = _plain(claim["capabilities"]["control.turn.block"]["honestLimit"])
    stop = _plain(claim["capabilities"]["event.agent.stop"]["honestLimit"])
    fields = {
        "merge witness": merge_w, "merge side effects": merge_s, "worktree": worktree,
        "D7 witness": d7_witness, "D08 block": d7_boundary, "D7 runtime": d7_runtime,
        "F05 witness": f05_boundary, "EXT-F05": ext_f05, "D7 gap": d7_again,
        "claim veto": veto, "claim turn": turn, "claim stop": stop,
    }
    for label, surface in fields.items():
        assert "Round-22" in surface, label
        assert any(marker in surface for marker in ["final official Round-22", "final official emitted-and-audited Round-22", "final emitted and audited Round-22"]), label
        assert ("Round-21 official generation" in surface or "Round-21 official," in surface), label
        assert "Only final emitted and audited Round-20 receipts establish actual measured counts" not in surface, label
        assert "current proof authority is only the final official emitted-and-audited Round-20 receipts" not in surface, label
        assert "final-round20-" not in surface and "final-round19-" not in surface, label
        assert "final official Round-16" not in surface, label
        assert "final official Round-17 " not in surface, label
        assert "final official Round-17c/d" not in surface, label
        assert "final official emitted-and-audited Round-17c/d" not in surface, label
        assert "final-round16-" not in surface, label
        assert "final-round17-" not in surface, label
        assert all(token not in surface for token in ["plan revision 23", "plan revision 22", "plan revision 20", "plan revision 19"]), label
        assert "SIGTERM unwinding are preserved" not in surface, label
        assert "normally still re-raises" not in surface, label
    for label in ("claim stop", "claim turn", "EXT-F05", "D08 block"):
        assert "Round-17 initial official generation" in fields[label], label
    require("matrix merge witness receipt and observer", merge_w, [
        "Its human-maintained static eligible:true declaration is justified only when the final official runtime receipt",
        "all emitted predicates true and its full emitted arm matrix matched pinned-hook expectations, bound to that final source.",
        "the embedded runner reports cleanup failure as structured JSON with reserved exit 86, including handled catchable interruption, and it installs no SIGTERM handler on module import.",
        "There is no numeric PGID liveness check or signalling after",
        "this is not universal process-tree containment.",
        "Round-17c/d refines the product and Python-contract side of turn_stop origin-gate admission and selection.",
        "A present gate must be a string of at most 200 Unicode code points",
        "the fresh Round-22 F05 boundary receipt carries 18 emitted predicates",
        "Earlier Round-17 staged stdout, SIGTERM masking, termination dominance, cleanup-reporting masks and failsafe",
    ])
    require("matrix merge witness receipt and observer corrected observer truth", merge_w, observer_truth)
    require("matrix merge side effects", merge_s, [
        "Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set",
        "cannot support eligible:true.",
        "Round-17 initial official, Round-16 official, Round-15 official",
    ])
    require("matrix worktree boundary", worktree, [
        "the final official Round-22 boundary receipt is the only current receipt proof",
        "Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set",
        "The Round-21 official generation, the Round-20 official generation, the Round-19 official generation, the Round-18 official generation, the Round-17c/d official generation, the Round-17 initial official generation, the Round-16 official generation",
        "These conservative false negatives are deliberate. This proves adapter fail-closed behavior only on controlled synthetic tool.pre events, not a live installed-host invocation or filesystem edit, and worktree_guard remains shadow, blocked and ineligible for its separate unproven hook-side promotion facts regardless of matching evidence.",
    ])
    require("matrix D08 witness", d7_witness, [
        "The current boundary proof condition is the final official Round-22 boundary receipt",
        "all 11 emitted predicates true and bound to that final source",
        "the adapter emits no runtime warning — the product-scope limit is documentation-level only.",
        "Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set",
        "Round-17 initial official generation",
    ])
    require("matrix D08 boundary", d7_boundary, [
        "current boundary evidence is the final official Round-22 EV-BOUND-D08",
        "all 11 emitted predicates true and bound to the exact frozen Round-22 source",
        "Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set",
    ])
    require("matrix D7 current runtime", d7_runtime + " " + d7_again, [
        "Current deterministic evidence is the final official Round-22 runtime receipt",
        "all 209 emitted predicates true and bound to that final source",
        "This gate stays shadow, parity blocked and ineligible even when the receipt matches",
        "Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set",
    ])
    require("matrix F05 and EXT-F05", f05_boundary + " " + ext_f05 + " " + turn, [
        "all 18 emitted predicates true and bound to that final source",
        "identical mirror boundaries/ext-f05.json regenerated from the same evidence",
        "final official Round-22 EV-BOUND-F05",
        "closed_documented_external_limit, not parity promotion",
        "stays shadow, parity blocked and ineligible",
        "no installed live host/model turn-end claim is made",
    ])
    require("matrix veto governance", veto, [
        "Only the final official emitted-and-audited Round-22 EV-RUNTIME-F01-ARMS receipt on the exact frozen Round-22 source tree establishes the current condition",
        "It is static governance metadata, not a dynamically computed result",
        "retained through Round-22",
        "There is no numeric PGID liveness check or signalling after",
        "this is not universal process-tree containment.",
        "Round-17c/d refines the product and Python-contract side of turn_stop origin-gate admission and selection.",
        "the fresh Round-22 F05 boundary receipt carries 18 emitted predicates",
        "Earlier Round-17 staged stdout, SIGTERM masking, termination dominance, cleanup-reporting masks and failsafe",
    ])
    require("matrix veto governance corrected observer truth", veto, observer_truth)
    require("matrix stop external limit", stop + " " + turn, [
        "DSH has no SubagentStop control channel",
        "validate_handoff parity is blocked",
        "stays shadow, blocked and ineligible and is not promoted by evidence.",
        "the adapter emits no runtime warning.",
        "Current boundary evidence for the separate product-scope external limit is the final official Round-22 EV-BOUND-D08",
    ])

    # Preserve the accepted safety, provenance and governance regression coverage on the
    # historical addendum where those Round-17c/d facts remain recorded, and on the
    # controlling Round-21 F-TR-01 addendum for the current proof and sidecar conditions.
    require("historical Round-17c/d retained hardening and provenance", plan_history, [
        "**Retained product and support hardening.** The product turn-stop correction is confined to DSH adapter and Python contract behavior and adds no installed-host patch or gate-promotion change.",
        "Raw blank-set admission, preserved raw gate provenance, independent per-origin turn-stopping policy with truthful host-enforcement logging, and enforced-first pre-step/post-execute block or refusal selection refine Round-17 policy without changing EXT-F05 external guidance-only limits.",
        "Round-17a bounded canonical task ids and dependency references, compact hidden unpredictable atomic temporary names, fail-closed symlink/foreign/non-directory checks and retained Round-16 forge-readiness/task hardening remain as previously accepted.",
        "These adapter-support and policy corrections are separate from owned receipts observation and do not alter any parity verdict.",
        "Its archiveVerification.objectCount records the count visible at that generation instant before the later boundary lane archives its scripts, so it can be lower than the final bundle count.",
        "For example, the initial Round-17 provenance snapshot recorded 38 objects while the final accepted manifest and audit recorded the complete final archive of 40 objects.",
        "The final accepted manifest and audit are authoritative for the delivered evidence bundle; external-evidence closure is assessed separately by dispositions and provenance.",
        "No fixed future provenance or archive count is asserted in advance, and provenance snapshot counts are never substituted for final manifest or audit counts.",
        "The fresh controlled rc4 F05 boundary probe exercises 14 checks",
        "The Round-17c/d hermetic Python collect-only census measured 1,509 tests, up from the initial Round-17 measured 1,477 and the Round-16 reopened measured 1,417",
    ])
    require("current Round-22 F-TR-01 governance and sidecar limits", plan_current, [
        "F-TR-01 remains controlling governance truth: promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts.",
        "The generic audit validates receipt, schema, manifest, inventory, archive and closure structure only; it never reads gate-matrix.json or computes coverage or eligibility.",
        "Audit success says nothing about whether eligible:true is justified.",
        "The declarative Round-22 eligible:true condition is justified only when the final official emitted-and-audited Round-22 EV-RUNTIME-F01-ARMS schemaVersion 2 receipt establishes comparison.result match, all emitted predicates true, the full emitted arm matrix matched pinned-hook expectations and binding to that exact frozen Round-22 source tree; stale evidence leaves the declaration unjustified without rewriting live gate behavior.",
        "Only final emitted and audited Round-22 receipts establish actual measured counts; they are never anticipated, and no fixed new F01 numeric total is asserted in advance.",
        "D7, D8 and worktree_guard remain shadow, blocked and ineligible for their documented external or separately unproven facts; EXT-F05 remains a documented external limit and no frozen oracle verdict is upgraded.",
        "The excluded claims sidecar, only when separately authorized after final freeze and emission, is a supplementary Round-22 witness and provenance snapshot under plan revision 25 and audit run final-round22- plus the first eight live source-fingerprint characters; it is never evidence, an oracle, a closure decision or source truth.",
        "Dynamic truth tests derive the live fingerprint and read actual emitted receipts; they never hardcode prospective hashes and never suppress freshness failures.",
    ])
    assert plan.count("Section 34 states the controlling Round-22 evidence gate") == 1
    assert plan.count("Section 34 states the controlling Round-22 contract and evidence condition") == 1
    assert "Section 30 states the controlling Round-22" not in plan
    assert "Section 31 states the controlling Round-22" not in plan
    assert "Section 33 states the controlling Round-22" not in plan
    assert "Section 32 states the controlling Round-22" not in plan
    assert "Revision 20 §29 controls" not in plan
    assert "that earlier count was superseded by the Round-17c/d measured count recorded in Section 29." in initial_history
    assert "Round-19 measured count recorded in Section 29" not in plan
    assert plan.count("**Bounded embedded stdout delivery observer and residual limits (withdrawn historical wording; corrected by Revision 25 §34).**") == 1

    # ---- Negative controls: weakening truth, stale proof, false promotion or universal guarantees must fail. ----
    eligibility = "Promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts."
    for label, surface in [("README", readme), ("DSH", dsh), ("veto", veto)]:
        assert eligibility in surface, label
        count = surface.count(eligibility)
        assert count >= 1, label
        false_claim = "Promotion eligibility is verified by the evidence audit and tests."
        changed = surface.replace(eligibility, false_claim, 1)
        assert changed.count(eligibility) == count - 1 and false_claim in changed, label
        if count == 1:
            assert _missing(changed, [eligibility]) == [eligibility], label
    for label, surface in [("README", readme), ("DSH", dsh), ("merge", merge_w), ("veto", veto)]:
        truth = "this is not complete output capture or universal signal immunity." if label in ("README", "worktree") else "this is not universal process-tree containment."
        assert truth in surface, label
        bad = surface.replace(truth, "this guarantees universal containment and output delivery.")
        assert _missing(bad, [truth]) == [truth], label
        assert "guarantees universal containment" in bad, label
    no_once = "gives no exactly-once guarantee on a broken stream."
    no_once_matrix = no_once
    for label, surface, limitation in [("README", readme, no_once), ("DSH", dsh, no_once), ("merge", merge_w, no_once_matrix), ("veto", veto, no_once_matrix)]:
        assert limitation in surface, label
        overclaimed = surface.replace(limitation, "ordinary delivery is exactly-once and always complete.")
        assert _missing(overclaimed, [limitation]) == [limitation], label
    no_host_end = "No installed live host or model turn is ended gracefully: D7 remains shadow, blocked and ineligible, and EXT-F05 remains the documented external host limit without a graceful turn-end control channel."
    assert no_host_end in dsh
    assert _missing(dsh.replace(no_host_end, "The installed host now ends the turn gracefully."), [no_host_end]) == [no_host_end]
    assert "Round-22 EV-RUNTIME-F01-ARMS" in plan_current and "final-round22-" in plan_current
    old_proof = plan_current.replace("Round-22 EV-RUNTIME-F01-ARMS", "Round-17 EV-RUNTIME-F01-ARMS", 1)
    assert old_proof != plan_current and "Round-17 EV-RUNTIME-F01-ARMS" in old_proof and _missing(old_proof, ["Round-22 EV-RUNTIME-F01-ARMS"]) == ["Round-22 EV-RUNTIME-F01-ARMS"]
    stale_sidecar = plan_current.replace("final-round22-", "final-round17-")
    assert stale_sidecar != plan_current and _missing(stale_sidecar, ["final-round21-"]) == ["final-round21-"]
    removed_roster = "The Round-20 official generation, the Round-19 official generation, the Round-18 official generation, the Round-17c/d official generation, the Round-17 initial official, "
    assert readme.count(removed_roster) == 1
    stale_superseded = readme.replace(removed_roster, "", 1)
    assert stale_superseded != readme and removed_roster not in stale_superseded and len(stale_superseded) == len(readme) - len(removed_roster)
    assert _missing(stale_superseded, [removed_roster]) == [removed_roster]
    assert readme.count("carries 18 emitted predicates") >= 1
    old_eight = readme.replace("carries 18 emitted predicates", "carries 16 emitted predicates")
    assert _missing(old_eight, ["carries 18 emitted predicates"]) == ["carries 18 emitted predicates"]
    no_gate = plan_history.replace("A present turn_stop gate must be a string of at most 200 Unicode code points with at least one code point outside the 30-code-point blank set:", "A turn_stop gate uses host trim and any whitespace is blank:", 1)
    assert "host trim and any whitespace is blank" in no_gate and _missing(no_gate, ["30-code-point blank set"]) != []
    unknown_truth = "U+200B is nonblank and host trim or strip is not the contract."
    assert unknown_truth in plan_history
    wrong_unknown = plan_history.replace(unknown_truth, "All zero-width characters are blank.", 1)
    assert wrong_unknown != plan_history and "All zero-width characters are blank." in wrong_unknown and _missing(wrong_unknown, [unknown_truth]) == [unknown_truth]
    enforce_truth = "An enforce origin logs turn_stop_requested with hostAlreadyStopping:true, omits the shadowed field entirely and returns immediately without steering, regardless of whether any enforced block exists; its emitted hook and gate fields are sanitized, bounded turn_stop attribution renderings and its reason is a sanitized, bounded stopReason rendering, never raw fields and never from a block; the raw validated gate still drives origin policy and provenance even when its rendered form is empty."
    assert enforce_truth in dsh
    wrong_shadow = dsh.replace(enforce_truth, "An enforce origin logs shadowed:false and steers according to an enforced block.", 1)
    assert "logs shadowed:false and steers according to an enforced block." in wrong_shadow and _missing(wrong_shadow, ["omits the shadowed field entirely and returns immediately without steering, regardless of whether any enforced block exists"]) == ["omits the shadowed field entirely and returns immediately without steering, regardless of whether any enforced block exists"]
    shadow_truth = "a shadow origin always logs turn_stop_requested carrying those same rendered attribution and reason fields with shadowed:true and hostAlreadyStopping:true, then continues regardless of an enforced block so that block can still steer"
    assert shadow_truth in readme
    wrong_shadow_suppression = readme.replace(shadow_truth, "a shadow origin suppresses an enforced block and logs shadowed:false", 1)
    assert "suppresses an enforced block and logs shadowed:false" in wrong_shadow_suppression and _missing(wrong_shadow_suppression, ["then continues regardless of an enforced block so that block can still steer"]) == ["then continues regardless of an enforced block so that block can still steer"]
    raw_log_phrases = [
        "logs turn_stop_requested with shadowed:false naming its gate and sanitized reason",
        "logs bounded structured turn_stop_requested with shadowed:false naming the actual hook and gate",
        "naming the actual hook, raw gate and sanitized reason",
        "naming actual hook and raw gate",
        "raw validated gate and sanitized reason",
    ]
    policy_surfaces = {"README": readme, "DSH": dsh, "plan": plan_current, "merge witness": merge_w, "claim veto": veto}
    for label, surface in policy_surfaces.items():
        for phrase in raw_log_phrases:
            assert phrase not in surface, (label, phrase)
    rendered_pre = "An enforced origin appends bounded visible guidance once only to an existing enforced deny and logs turn_stop_requested with shadowed:false carrying sanitized, bounded turn_stop attribution hook and gate fields and a sanitized, bounded reason, never raw values"
    assert rendered_pre in plan_history
    raw_pre = plan_history.replace(rendered_pre, "An enforced origin appends bounded visible guidance once only to an existing enforced deny and logs turn_stop_requested with shadowed:false naming the actual hook, raw gate and sanitized reason", 1)
    assert "naming the actual hook, raw gate and sanitized reason" in raw_pre and _missing(raw_pre, [rendered_pre]) == [rendered_pre]
    render_truth = "emitted log fields are sanitized, bounded renderings rather than raw values"
    assert render_truth in dsh
    raw_fields = dsh.replace(render_truth, "emitted log fields contain the raw validated gate and necessarily the verbatim actual hook", 1)
    assert "contain the raw validated gate" in raw_fields and _missing(raw_fields, [render_truth]) == [render_truth]
    assert "never the raw gate or necessarily the verbatim actual hook" in merge_w and "never the raw gate or necessarily the verbatim actual hook" in veto
    for label, surface in [("merge witness", merge_w), ("claim veto", veto)]:
        raw_field_claim = surface.replace("never the raw gate or necessarily the verbatim actual hook", "naming the actual hook and raw gate", 1)
        assert "naming the actual hook and raw gate" in raw_field_claim and _missing(raw_field_claim, ["never the raw gate or necessarily the verbatim actual hook"]) == ["never the raw gate or necessarily the verbatim actual hook"], label
    order_truth = "The adapter keeps turn_stop origin handling independent of and earlier than block selection, while block/refusal selection itself is enforced-first."
    assert order_truth in plan_history
    wrong_order = plan_history.replace(order_truth, "The adapter handles block selection first and only then uses turn_stop origin as a fallback.", 1)
    assert _missing(wrong_order, [order_truth]) == [order_truth]
    conflation = "turn-stopping uses the first visible enforced block and logs hostAlreadyStopping:true"
    assert conflation not in plan_current and conflation not in readme and conflation not in dsh
    ordinary_truth = "Partial or ambiguous ordinary delivery raises delivery_error ProcessCleanupError mapped to reserved exit 86 without a cleanup suffix even if complete-looking characters were forwarded; partial cleanup JSON may leave only a prefix and still exits 86."
    assert ordinary_truth in readme and ordinary_truth in plan_current
    wrong_prefix = readme.replace(ordinary_truth, "Every ordinary report is delivered completely before exit status is known.")
    assert "Every ordinary report is delivered completely before exit status is known." in wrong_prefix and _missing(wrong_prefix, [ordinary_truth]) == [ordinary_truth]
    old_wrong_prefix = "Partial or ambiguous ordinary delivery is a ProcessCleanupError mapped to reserved exit 86, complete-looking ordinary bytes may remain alongside exit 86, and partial cleanup JSON may leave only a prefix."
    assert old_wrong_prefix not in readme and old_wrong_prefix not in plan_history
    exactly_truth = "it is not transactional and gives no exactly-once guarantee on a broken stream."
    assert exactly_truth in plan_current
    wrong_exactly = plan_current.replace(exactly_truth, "Output is transactional and exactly-once even on failure.")
    assert "Output is transactional and exactly-once even on failure." in wrong_exactly and _missing(wrong_exactly, [exactly_truth]) == [exactly_truth]
    assert "There is no exactly-once output guarantee on a broken stream." not in plan_current
    provenance_truth = "initial Round-17 provenance snapshot recorded 38 objects while the final accepted manifest and audit recorded 40."
    assert provenance_truth in readme
    wrong_provenance = readme.replace(provenance_truth, "initial Round-17 provenance snapshot recorded 40 objects and is authoritative over the final manifest.", 1)
    assert wrong_provenance != readme and "recorded 40 objects and is authoritative over the final manifest" in wrong_provenance and _missing(wrong_provenance, [provenance_truth]) == [provenance_truth]
    supersede_truth = "Current proof authority is only the final official emitted-and-audited Round-22 receipts on the exact frozen Round-22 source tree."
    assert supersede_truth in plan_current
    wrong_supersede = plan_current.replace(supersede_truth, "The earlier initial Round-17 official receipt remains current proof after any edit.", 1)
    assert "The earlier initial Round-17 official receipt remains current proof after any edit." in wrong_supersede and _missing(wrong_supersede, [supersede_truth]) == [supersede_truth]
    assert "Round-17c/d" in merge_w and "Round-17c/d" in veto
    merge_promotion_truth = "all emitted predicates true and its full emitted arm matrix matched pinned-hook expectations, bound to that final source."
    assert merge_promotion_truth in merge_w
    wrong_merge = merge_w.replace(merge_promotion_truth, "all emitted predicates were sampled without checking the full arm matrix.", 1)
    assert wrong_merge != merge_w and "sampled without checking the full arm matrix" in wrong_merge and _missing(wrong_merge, ["its full emitted arm matrix matched pinned-hook expectations"]) == ["its full emitted arm matrix matched pinned-hook expectations"]
    counts_truth = "only final emitted and audited Round-22 receipts at the exact frozen Round-22 source tree establish current measured counts."
    assert counts_truth in plan_current
    wrong_counts = plan_current.replace(counts_truth, "Fixed future F01 predicate totals are anticipated in advance and are official without receipts.", 1)
    assert "Fixed future F01 predicate totals are anticipated in advance" in wrong_counts and _missing(wrong_counts, [counts_truth]) == [counts_truth]
    assert "The Round-17c/d hermetic Python collect-only census measured 1,509 tests" in plan_history
    assert "No fresh complete Round-17c/d passing runtime-witness or evidence-suite count and no officially measured R17c/d predicate total are asserted here." in plan_history
    current_limit_truth = "no fresh complete Round-22 passing runtime-witness or evidence-suite count and no officially measured Round-22 predicate total are asserted here."
    assert current_limit_truth in plan_current
    wrong_current_count = plan_current.replace(current_limit_truth, "A fresh complete Round-20 passing runtime-witness count is officially measured here.", 1)
    assert _missing(wrong_current_count, [current_limit_truth]) == [current_limit_truth]
    readme_count_truth = "Round-22 truth reconciliation does not assert a fresh complete evidence-suite passing count here."
    assert readme_count_truth in readme
    assert _missing(readme.replace(readme_count_truth, "Round-20 officially measured a fresh complete evidence-suite pass here."), [readme_count_truth]) == [readme_count_truth]
    # Round-20 historical and retained negative controls: typed ELOOP rejection and narrow native EISDIR mapping are not interchangeable with permissive loops or blanket error mapping.
    loop_truth = "A detected loop raises typed ERROR_MISMATCH resolver_mismatch before any baselinePath is returned."
    assert loop_truth in plan_r20_history
    wrong_loop = plan_r20_history.replace(loop_truth, "A loop is silently resolved and returns a baselinePath without a mismatch.", 1)
    assert "silently resolved and returns a baselinePath" in wrong_loop and _missing(wrong_loop, [loop_truth]) == [loop_truth]
    matrix_loop_truth = "raising typed ERROR_MISMATCH resolver_mismatch before any baselinePath is returned."
    assert matrix_loop_truth in merge_w and matrix_loop_truth in veto
    wrong_matrix_loop = merge_w.replace(matrix_loop_truth, "silently ignoring the loop and continuing to return a baselinePath.", 1)
    assert "silently ignoring the loop" in wrong_matrix_loop and _missing(wrong_matrix_loop, [matrix_loop_truth]) == [matrix_loop_truth]
    path_truth = "At the rename publication step only a native error whose code is EISDIR is normalized to the same typed STATE_PATH_UNSAFE message and canonical target, preserving the original native Error as cause; any other rename error is rethrown as the identical original object without guessed errno mapping."
    assert path_truth in readme
    wrong_path = readme.replace(path_truth, "Every rename error is normalized to typed STATE_PATH_UNSAFE with a guessed errno mapping.", 1)
    assert "Every rename error is normalized" in wrong_path and _missing(wrong_path, [path_truth]) == [path_truth]
    guard_truth = "This is a point-in-time path guard, not a directory-handle pin: same-UID substitution can still make publication fail typed on the host, but it is neither prevented nor rolled back."
    assert guard_truth in readme
    wrong_guard = readme.replace(guard_truth, "The directory handle remains pinned and same-UID substitution is fully prevented and rolled back.", 1)
    assert "directory handle remains pinned" in wrong_guard and _missing(wrong_guard, [guard_truth]) == [guard_truth]
    loop_control = "Round-20 tightens adapter-support confinement without an installed-host patch or any parity verdict or promotion change."
    assert loop_control in merge_w and loop_control in veto
    for label, surface in [("merge witness", merge_w), ("claim veto", veto)]:
        wrong_control = surface.replace(loop_control, "Round-20 changes the installed host and alters parity verdicts and promotion status.", 1)
        assert "changes the installed host and alters parity verdicts" in wrong_control and _missing(wrong_control, [loop_control]) == [loop_control], label
        assert "For adapter atomic state publication, both the existing-leaf preflight before temporary creation and the second leaf check after fsync and close require a regular file after symlink refusal." in surface, label
    assert "A loop is silently resolved and returns a baselinePath" not in dsh
    assert "Every rename error is normalized to typed STATE_PATH_UNSAFE" not in readme
    # Round-21 negative controls: narrow adapter-owned strict confinement and typed session-leaf refusal must not weaken to automatic repair or the superseded baseline classification.
    # Round-22 negative controls: ancestor ownership hardening and the verified-not-defect record must not regress to foreign adoption, legacy widening or production resolver changes.
    ownership_truth = "Round-22 refines ownership checks for the Round-21 adapter-owned strict socket-parent mode without adding an installed-host patch or widening legacy helpers."
    foreign_truth = "foreign-owned ancestors are refused before creating state or private directories or repairing them"
    r22_resolver_truth = "Round-22 retains Round-21's dedicated cyclic pinned-session-leaf rejection and records architectural concern F-ARCH-R21-01 as verified not a defect, with no production resolver change."
    for label, surface in [("README", readme), ("DSH", dsh), ("plan current", plan_current), ("merge witness", merge_w), ("claim veto", veto)]:
        for truth, wrong_claim in [(ownership_truth, "Round-22 widens legacy helpers and automatically repairs broad foreign ancestor directories."), (foreign_truth, "foreign-owned ancestors are repaired and adopted before creation"), (r22_resolver_truth, "Round-22 changes production resolver classification to map cyclic session leaves to the baseline loop mismatch.")]:
            assert truth in surface, (label, truth)
            mutated = surface.replace(truth, wrong_claim)
            assert mutated != surface and wrong_claim in mutated and _missing(mutated, [truth]) == [truth], (label, truth)
    assert "F-ARCH-R21-01 as verified not a defect" in readme and "F-ARCH-R21-01 as verified not a defect" in dsh and "F-ARCH-R21-01 as verified not a defect" in plan_current and "F-ARCH-R21-01 as verified not a defect" in merge_w and "F-ARCH-R21-01 as verified not a defect" in veto
    assert "never chmods or repairs an existing broad, foreign, symlinked or mismatched leaf" in dsh and "never chmods or repairs an existing broad, foreign, symlinked or mismatched leaf" in merge_w and "never chmods or repairs an existing broad, foreign, symlinked or mismatched leaf" in veto
    assert "never matching exception text" in dsh and "never matching exception text" in merge_w and "never matching exception text" in veto
    assert "Round-21 automatically repairs an existing broad socket parent" not in readme and "Round-21 maps cyclic session leaves to the baseline diagnosis" not in dsh
    # R21 error-code classification must remain split: below-root symlinked parents are MIRROR_SYMLINKED_COMPONENT; broad/foreign/non-directory/bad-shape leaves are STATE_PATH_UNSAFE. Neither may regress to the other error or mutate a victim.
    old_socket_classification = "Existing broad, foreign-owned, below-root symlink, non-directory or bad-shape leaves are refused typed STATE_PATH_UNSAFE without victim mutation."
    retained_socket_classification = "Existing below-root symlinked parents are refused with typed StatePathError MIRROR_SYMLINKED_COMPONENT, while existing broad, foreign-owned, non-directory or bad-shape leaves are refused with typed StatePathError STATE_PATH_UNSAFE without victim mutation."
    summary_socket_classification = "Existing below-root symlinked parents remain typed MIRROR_SYMLINKED_COMPONENT, while existing broad, foreign-owned, non-directory or bad-shape leaves remain typed STATE_PATH_UNSAFE without victim mutation."
    for label, surface in [("README", readme), ("DSH", dsh), ("plan current", plan_current), ("merge witness", merge_w), ("claim veto", veto)]:
        surface_truth = retained_socket_classification if label in ("DSH", "merge witness", "claim veto") else summary_socket_classification
        assert surface_truth in surface, label
        wrong_class = surface.replace(surface_truth, "below-root symlinked socket parents are automatically repaired as STATE_PATH_UNSAFE after chmod and victim mutation")
        assert wrong_class != surface and "below-root symlinked socket parents are automatically repaired" in wrong_class and _missing(wrong_class, [surface_truth]) == [surface_truth], label
        assert old_socket_classification not in surface, label
    assert "below-root symlinked socket parents are automatically repaired" not in readme and "below-root symlinked socket parents are automatically repaired" not in dsh and old_socket_classification not in readme and old_socket_classification not in dsh
    # R22 addendum and dated candidate observations must stay scoped and nonofficial.
    assert plan_current.count("final-peer-review-r21-architect-lead-correction.md") == 1
    assert "lead-approved excluded addendum" in plan_current and "records the F-ARCH-R21-01 evidence and verified-not-defect outcome" in plan_current
    for label, surface in [("README", readme), ("DSH", dsh), ("plan current", plan_current)]:
        assert "For Round-22, dated scoped" in surface, label
        assert "522 passed" in surface and "DIRECT_313_OK" in surface, label
    nonofficial_candidates = "These are dated, scoped candidate observations only, not official evidence"
    for label, surface in [("README", readme), ("DSH", dsh)]:
        assert nonofficial_candidates in surface, label
        overstated = surface.replace(nonofficial_candidates, "These are official Round-22 proof counts")
        assert overstated != surface and "official Round-22 proof counts" in overstated and _missing(overstated, [nonofficial_candidates]) == [nonofficial_candidates], label
    plan_nonofficial_candidates = "These are dated scoped candidate observations only, never official evidence"
    assert plan_nonofficial_candidates in plan_current
    overstated_plan = plan_current.replace(plan_nonofficial_candidates, "These are official Round-22 proof counts")
    assert overstated_plan != plan_current and "official Round-22 proof counts" in overstated_plan and _missing(overstated_plan, [plan_nonofficial_candidates]) == [plan_nonofficial_candidates]
