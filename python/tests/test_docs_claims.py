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
    """Round-10 truth: scoped nested consent snapshots, static eligibility and owned/observed process cleanup."""
    plan = _plain(_page("docs/plans/dsh-behavioral-parity-remediation.md"))
    readme = _plain(_page("README.md"))
    dsh = _plain(_page("docs/platforms/dsh.md"))
    gate = json.loads(_page("docs/conformance/gate-matrix.json"))
    claim_doc = json.loads(_page("docs/conformance/claim-matrix.json"))

    assert plan.startswith("# DSH Behavioral Parity Remediation Plan (Revision 12)")
    assert "Revision 12 is the controlling Round-10 truth reconciliation" in plan
    plan_current = plan[plan.index("## 21. Revision 12 Addendum"):]
    assert "revision 12" in plan_current.lower()

    eligibility_truth = (
        "Promotion eligibility is a human-maintained static declaration in the governance matrix, "
        "bound by owned governance docs and tests rather than enforced or verified by audit_receipts. "
        "The generic evidence audit validates receipt, schema, manifest, inventory, archive and closure structure only; "
        "it never reads gate-matrix.json or checks per-receipt gate coverage or promotion eligibility. "
        "gates.py checks static parity/blocker consistency only, not measured evidence coverage. "
        "Audit success therefore says nothing about whether eligible: true is justified; "
        "missing, stale, unaudited or mismatching evidence supplies no current proof and cannot justify eligible: true, "
        "and stale evidence never rewrites live gate behavior."
    )
    plan_required = (
        "this worktree did not update or patch it",
        "The Round-10 nested snapshots are scoped only to the structures consumed by that hook-facing projection: they are not a universal deep clone",
        "normalizeTaskArguments still passes nested blocked_by and write_scopes arrays by reference with shallow snapshots retaining other nested references.",
        "Any failure returns the whole original result as {value} without invoking getters and with no partial dictionary, mint or consumption.",
        "Round 10 additionally requires each raw answer to be a strict plain record with an own nonempty string id; any malformed answer record or missing, blank, non-string, duplicate or unknown answer id fails the whole bundle closed to raw {value}, never a partial mapping or fallback to the first duplicate.",
        "Mode fields are inspected only from snapshotted records",
        "Raw selected is filtered from its frozen read-once snapshot; an explicitly present non-array fails the whole bundle.",
        r"Recommended-suffix normalization restores the original offered label under /\s*(?:\((?:recommended|推荐)\)|（(?:recommended|推荐)）)\s*$/i",
        "An ordinary proven single-select exact click or unambiguous Recommended restoration can mint and successful guarded Bash merge consumes the token; multi-select, duplicate-label, ambiguous or custom-bearing answers cannot mint and pinned refusal mints or consumes nothing.",
        "Real pinned merge_guard_post and pinned-worker tests exercise duplicate/malformed identity and raw-answer failures, distinct safe controls, global collision protection and nested getter/proxy/exotic failures returning raw without invoking getters, minting or consuming.",
        "These are hook-facing tests, not live interactive UI or installed model-reasoner claims, and do not claim the installed host emits malformed shapes.",
        "Receipt state metadata discloses processGroupSupervised: true and processGroupScope for the fresh owned process group only, with no processTreeSupervised key or broader process-tree guarantee.",
        "Descendants that call setsid or start_new_session leave the owned group; receipt group cleanup alone does not observe or guarantee killing them.",
        "The runtime-witness supervisor samples process data continuously by default every 100 ms and records PID plus process-start identity of reachable descendants.",
        "stale mismatched start identities and unrelated groups are not signalled.",
        "A probe failure on normal cleanup yields observation_failed, not ok, with diagnostics including termination.descendantObservation, residualObservedTargets and observationError.",
        "a descendant detaching and becoming orphaned wholly between samples can survive with status ok, a disclosed external sampling limit.",
        "Supervisor inactivity resets only on actual captured forward progress",
        "The worker socket-path refusal remains deterministic",
        "the Linux constant is platform-rule-derived and not host-probed here.",
        "F-TR-01 remains controlling governance truth",
        "Current proof is only the final official Round-10 generation emitted and audited on the exact frozen Round-10 source tree.",
        "No prospective commit, fingerprint or mutable receipt hash is recorded here",
        "promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts; the generic evidence audit checks receipt, schema, manifest, inventory, archive and closure structure only and never reads gate-matrix.json or checks per-gate coverage or promotion eligibility; gates.py checks static parity/blocker consistency only. Missing, stale, unaudited or mismatching evidence supplies no current proof and cannot justify eligible: true, and stale evidence never rewrites live gate behavior.",
        "Revision 12 controls where any earlier summary conflicts.",
    )
    assert not _missing(plan, plan_required), _missing(plan, plan_required)
    assert plan.index("Revision 12 controls where any earlier summary conflicts.") > plan.index("## 21. Revision 12 Addendum")
    assert "plan revision 12" in plan_current

    invalidation = (
        "Round-10 descriptor-only nested AskUserQuestion input snapshots, strict raw-answer identity validation, "
        "owned process-group supervision scope and observed-descendant runtime cleanup corrections"
    )
    readme_required = (
        "Current proof is the final official Round-10 EV-RUNTIME-F01-ARMS receipt only when emitted and audited on the exact frozen Round-10 source tree",
        "schemaVersion 2, comparison.result: match, all 801 emitted predicates true and its full arm matrix of 27 unique arms matched pinned-hook expectations, bound to that source.",
        "Missing, stale, unaudited or mismatching evidence supplies no current proof.",
        "The Round-9 official, Round-8 official, Round-7 official, Round-6 official, Round-5 staged (never official), Round-4 official, Round-3 official, Round-2, Round-1 rc.3 and flat-only receipts are superseded historical evidence and cannot retain eligibility.",
        invalidation,
        "have owned JS, real-pinned-hook and real-worker witnesses; they add no dedicated task-result/pwsh/custom-answer arm and no runtime-witness arm to that measured 27-arm/801-predicate list.",
        "As a dated, scoped development observation only, the js-bridge owner reported the Round-9 full Node adapter candidate at 482/482; this is not official evidence.",
        "The nested structures actually consumed by this projection are snapshotted descriptor-only and read once: questions, each question's optional options array and each option record, answers, each raw answer record and each optional raw selected array. Consumed nested records must be ordinary or null-prototype plain records with only own enumerable string-key data descriptors (no accessors, proxies, exotic prototypes, symbols or non-enumerable properties), while consumed nested arrays must be dense strict plain arrays with exact index keys, no sparse slots, accessors, proxies, exotic prototypes, symbols or extra properties. Extra own enumerable string-key data fields on records are allowed: question records and option records retain them as copied own data properties in the hook-facing projection (with options snapshotted and multiSelect projected), while raw-answer fields beyond id, selected and custom are ignored for projection.",
        "Any failure returns the whole original result as {value}, with no partial dictionary, mint or consumption.",
        "That scoped descriptor-only guarantee is not a universal deep clone of every tool argument or nested metadata; it applies only to these consumed AskUserQuestion structures.",
        "Each raw answer must also be a strict plain record with an own nonempty string id; any malformed answer record, missing, blank, non-string, duplicate or unknown answer id fails the whole bundle closed to the raw {value}, never a partial mapping or fallback to the first duplicate.",
        "Raw selected is read once from its strict array snapshot and retains only truthy strings. An answer with an explicit present selected that is not a strict plain array fails the whole bundle closed.",
        "the raw selected snapshot has exactly one nonempty string.",
        "An exact offered label wins; otherwise it is restored only if exactly one offered label strips to the submitted string under installed rc.4's Recommended-suffix regex",
        "Zero or multiple normalized matches are tagged; duplicate offered labels never permit raw-click.",
        "If a tagged or custom base equals any label in the global offered union, append",
        "for the smallest integer N starting at 2 that avoids the whole global union.",
        "An ordinary proven single-select click on an exact offered label, or an unambiguous Recommended restoration to the original offered label, can mint, and successful guarded Bash merge consumes the token; multi-select, duplicate-label, ambiguous or custom-bearing answers cannot mint and pinned refusal mints or consumes nothing.",
        "Round-10 nested accessor/proxy/exotic-array and raw-answer identity failures that return raw without invoking getters, minting or consuming.",
        "These are hook-facing tests, not live UI clicks or a claim that the installed host emits those malformed shapes.",
        "Its human-maintained static eligible: true declaration is justified only when the final official emitted and audited Round-10 EV-RUNTIME-F01-ARMS receipt establishes schemaVersion 2, comparison.result: match, all 801 emitted predicates true, its full arm matrix of 27 unique arms matched and binding to the exact frozen Round-10 source tree.",
        "The stored declaration is static governance metadata, never a dynamically computed result; stale evidence leaves it unjustified without rewriting it.",
        eligibility_truth,
        "Process cleanup claims are scoped to what is actually owned or observed.",
        "a descendant that calls setsid or start_new_session leaves that owned group and is not observed or guaranteed killed by that receipt cleanup alone.",
        "Receipts disclose processGroupSupervised: true and processGroupScope for the fresh owned group only, with no broader processTreeSupervised claim.",
        "The runtime-witness supervisor separately samples process data continuously at a default 100 ms interval, records PID plus process-start identity for reachable descendants and cleans observed detached descendants/groups on normal exit or timeout with bounded TERM grace then KILL and reap.",
        "Stale mismatched start identities and unrelated groups are not signalled; a process-snapshot failure during normal cleanup yields observation_failed, not ok, and diagnostics include termination.descendantObservation, residualObservedTargets and observationError.",
        "This is not universal containment: a descendant that detaches and is orphaned wholly between samples can survive with status ok.",
    )
    assert not _missing(readme, readme_required), _missing(readme, readme_required)
    assert readme.count("eligible: true") >= 1

    dsh_required = (
        "Current proof is the final official Round-10 EV-RUNTIME-F01-ARMS receipt only when emitted and audited on the exact frozen Round-10 source tree",
        invalidation,
        "The nested structures actually consumed by this projection are snapshotted descriptor-only and read once: questions, each question's optional options array and each option record, answers, each raw answer record and each optional raw selected array. Consumed nested records must be ordinary or null-prototype plain records with only own enumerable string-key data descriptors (no accessors, proxies, exotic prototypes, symbols or non-enumerable properties), while consumed nested arrays must be dense strict plain arrays with exact index keys, no sparse slots, accessors, proxies, exotic prototypes, symbols or extra properties. Extra own enumerable string-key data fields on records are allowed: question records and option records retain them as copied own data properties in the hook-facing projection (with options snapshotted and multiSelect projected), while raw-answer fields beyond id, selected and custom are ignored for projection.",
        "Any failure returns the whole original result as {value}, with no partial dictionary, mint or consumption.",
        "That scoped guarantee applies only to these consumed AskUserQuestion structures; it is not a universal deep clone, and normalizeTaskArguments still passes nested blocked_by and write_scopes arrays by reference while shallow snapshots retain other nested references.",
        "Each raw answer must also be a strict plain record with an own nonempty string id; any malformed answer record, missing, blank, non-string, duplicate or unknown answer id fails the whole bundle closed to raw {value}, never a partial mapping or fallback to the first duplicate.",
        "Raw selected is read once from its strict array snapshot and retains only truthy strings; an explicitly present selected that is not a strict plain array fails the whole bundle closed.",
        "The stored declaration is static governance metadata, never a dynamically computed result; stale evidence leaves it unjustified without rewriting it.",
        "Promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts.",
        "The generic evidence audit validates receipt, schema, manifest, inventory, archive and closure structure only; it never reads gate-matrix.json or checks per-receipt gate coverage or promotion eligibility.",
        "gates.py checks static parity/blocker consistency only, not measured evidence coverage.",
        "Audit success therefore says nothing about whether eligible: true is justified, and stale evidence never rewrites live gate behavior.",
        "**Round-10 final evidence status.**",
        "Current official evidence is the final Round-10 evidence generation only when emitted and audited on the exact frozen Round-10 source tree.",
        "The Round-9 official, Round-8 official, Round-7 official, Round-6 official, Round-5 staged (never official), Round-4 official and older receipts, manifests, audits, dispositions, provenance and sidecar bindings are superseded historical evidence and cannot retain current eligibility.",
        "Round-10 nested consent snapshots, raw-answer identity rejection, task/recipient and process-supervision corrections have owned JS, real-pinned-hook, real-pinned-worker, evidence and runtime-tooling witnesses as appropriate",
        "As a dated, scoped development observation only, the js-bridge owner reported the Round-9 full Node adapter candidate at 482/482; it is not official evidence.",
        "The current measured arm and predicate inventory is only what the final emitted and audited Round-10 receipts record; earlier counts are never substituted for it.",
        "The deterministic generation contract is 68 owned receipts (63 fresh-equivalent and five fresh L8) plus seven additive boundary receipts, 75 in total, with zero schema errors: 74 comparisons match and one honest bounded divergence EV-L8-016",
        "The separate nested runtime-witness inventory contract records just the receipts actually emitted and audited for the current final Round-10 generation as matching; local or superseded counts are not measured current evidence.",
        "These counts and behaviors define the binding receipt only when that final official Round-10 emission exists and is audited; missing, stale, unaudited or mismatching evidence is not current proof.",
        "Actual measured results are only those in the final emitted and audited Round-10 receipts, never anticipated counts or Round-9 values.",
        "merge_guard_pre keeps its actual enforce/proven mode. Its human-maintained static eligible: true declaration is justified only when the final official emitted-and-audited Round-10 EV-RUNTIME-F01-ARMS schemaVersion 2 receipt establishes comparison.result: match, all emitted predicates true, the full 27-arm matrix matched pinned-hook expectations and binding to the exact frozen Round-10 source tree.",
        "The declaration is static governance metadata, never a dynamically computed result; stale evidence leaves it unjustified without rewriting it.",
        "Promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts.",
        "Owned tests, local candidate counts such as the dated js-bridge-reported Round-9 482/482 candidate, the superseded Round-9/8/7/6 official generations and earlier receipts never supply current eligibility.",
        "acceptance_stall_launcher stays shadow, blocked and ineligible: a matching final official Round-10 EV-RUNTIME-D7-CALLS receipt verifies its emitted deterministic calls 1–6 thresholds, bounded turn-stop guidance and shadow-never-steers behavior, while a matching final official Round-10 EV-BOUND-F05 receipt verifies the external host limit of no graceful turn-end control channel; live host/model steering remains UNOBSERVED.",
        "validate_handoff stays shadow, blocked and ineligible: a matching final official Round-10 EV-BOUND-D08 receipt verifies the emitted product-scope external-limit predicates with docs-only visibility and no runtime warning.",
        "A matching final official Round-10 EV-BOUND-F07 receipt verifies the emitted predicates for the adapter's conservative canonical recognizer with repeated-EOF refusal and fail-closed handling and the enforced limited-patch boundary",
        "The excluded claims sidecar is a supplementary Round-10 witness/provenance snapshot bound to the final official emitted-and-audited Round-10 generation when current, under plan revision 12 with audit run name final-round10- plus the first eight hexadecimal characters of the current frozen source fingerprint",
        "Archived receipt commands run in a fresh owned session/process group, and producer cleanup terminates and reaps that owned process group with bounded TERM then KILL and confirms its members are gone before removing scratch; on SIGTERM it unwinds an active inner owned group before exit.",
        "Descendants that call setsid or start_new_session leave that owned group; receipt group cleanup alone does not observe or guarantee killing them.",
        "Receipt state metadata discloses processGroupSupervised: true and processGroupScope for the fresh owned process group only, with no broader processTreeSupervised claim.",
        "Cleanup failure is a dedicated nonzero result that preserves producer scratch beside a possibly live member of the owned group; ProcessCleanupError and unconfirmed death are never masked.",
        "The runtime-witness supervisor separately samples process data continuously by default every 100 ms and records PID plus process-start identity for reachable descendants.",
        "It cleans observed detached descendants/groups on normal exit or timeout using SIGTERM with bounded grace then SIGKILL and reap; stale mismatched start identities and unrelated groups are not signalled.",
        "A process-snapshot failure during normal cleanup yields observation_failed, not ok; diagnostics include termination.descendantObservation, residualObservedTargets and observationError.",
        "This is not universal containment: a descendant that detaches and becomes orphaned wholly between samples can survive with status ok.",
        "The supervisor still resets inactivity only on actual captured forward progress (stdout/stderr, including structured PACT_RUNTIME_PROGRESS lines), enforces a fixed absolute hard ceiling, and reports observed residual children after leader exit.",
        "These are deterministic tooling and isolation facts with the disclosed external limits, not an installed-host model execution or live steering claim.",
        "Each raw answer must also be a strict plain record with an own nonempty string id; any malformed answer record, missing, blank, non-string, duplicate or unknown answer id fails the whole bundle closed to raw {value}, never a partial mapping or fallback to the first duplicate.",
        "These are hook-facing tests, not live UI clicks or a claim that the installed host emits those malformed shapes.",
    )
    assert not _missing(dsh, dsh_required), _missing(dsh, dsh_required)

    merge_w = _plain(gate["rows"][0]["witness"][0])
    merge_s = _plain(gate["rows"][0]["sideEffects"][1])
    worktree_w = _plain(gate["rows"][5]["witness"][2])
    d08_w = _plain(gate["rows"][11]["witness"][0])
    d08_b = _plain(gate["rows"][11]["promotion"]["blockedBy"][0])
    d7_w = _plain(gate["rows"][12]["witness"][0])
    d7_f05 = _plain(gate["rows"][12]["witness"][1])
    d7_b0 = _plain(gate["rows"][12]["promotion"]["blockedBy"][0])
    d7_b1 = _plain(gate["rows"][12]["promotion"]["blockedBy"][1])
    veto = _plain(claim_doc["capabilities"]["control.tool.veto"]["honestLimit"])
    turn = _plain(claim_doc["capabilities"]["control.turn.block"]["honestLimit"])
    stop = _plain(claim_doc["capabilities"]["event.agent.stop"]["honestLimit"])

    eligibility_matrix = eligibility_truth.replace("eligible: true", "eligible:true")
    assert "The Round-10 runtime contract and promotion condition records the row's actual enforced/proven mode." in merge_w
    assert "Its human-maintained static eligible:true declaration is justified only when the final official runtime receipt" in merge_w
    assert "records the row's actual enforced/proven mode and eligible:true only when" not in merge_w
    assert "This guarantee is limited to those consumed AskUserQuestion structures; it is not a universal deep clone" in merge_w
    assert "normalizeTaskArguments still passes nested blocked_by and write_scopes arrays by reference" in merge_w
    assert "duplicate answer id, or unknown answer id fails the whole bundle closed to the raw {value}" in merge_w
    assert "Round-10 descriptor-only nested AskUserQuestion input snapshots, strict raw-answer identity validation" in merge_w
    assert "stale evidence never rewrites live gate behavior." in merge_w
    assert eligibility_matrix in merge_w
    assert "This scoped guarantee is not a universal deep clone; normalizeTaskArguments still passes nested blocked_by and write_scopes arrays by reference" in veto
    assert "any malformed answer record, missing, blank, non-string, duplicate or unknown answer id fails the whole bundle closed to raw {value}" in veto
    assert "Round-10 descriptor-only nested AskUserQuestion input snapshots, strict raw-answer identity validation" in veto
    assert "such answers cannot mint or consume." in veto
    assert eligibility_matrix in veto
    for claim in (
        "human-maintained static eligible:true declaration is justified only when the final official emitted-and-audited Round-10 receipt",
        "Promotion eligibility is not dynamically computed and stale evidence does not rewrite the stored static declaration.",
        "That promotion field is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts",
        "Round-10 also requires each raw answer record to be strict plain with an own nonempty string id",
        "never rewrites live gate behavior.",
        invalidation,
    ):
        assert _normalise(claim) in merge_s, claim
    for claim in (
        "Round-10 F07 adapter fail-closed boundary (conservative canonical recognizer with repeated-EOF refusal",
        "A repeated EOF marker after a hunk is already EOF-anchored makes the whole patch malformed: the recognizer returns limited with reason malformed_patch, bounded targetCount and no file_path, never a second anchor or a guessed target.",
        "final official Round-10 real-worker boundary receipt",
        "worktree_guard remains shadow, blocked and ineligible",
        invalidation,
    ):
        assert _normalise(claim) in worktree_w, claim
    for text in (d08_w, d08_b):
        assert "Round-10" in text and "Round-9 official generation" in text and "invalidated earlier official receipts" in text
        assert ("external product-scope limit remains shadow, blocked and ineligible regardless of matching evidence" if text is d08_w else "this external limit remains ineligible regardless") in text
    assert "final official emitted and audited Round-10 receipt bound to the exact frozen source" in d08_w
    assert "final official Round-10 EV-BOUND-D08" in d08_b
    for text in (d7_w, d7_f05, d7_b0, d7_b1):
        assert "Round-10" in text and "Round-9 official generation" in text and "invalidated earlier official receipts" in text
        assert "records the row's actual enforced/proven mode and eligible:true only when" not in text
    assert "final official Round-10 EV-RUNTIME-D7-CALLS" in d7_b1 or "final official Round-10 EV-RUNTIME-D7-CALLS" in d7_w
    assert "shadow, parity blocked and ineligible" in d7_b1
    assert "final official Round-10 EV-BOUND-F05" in d7_b0
    assert "final official Round-10 boundary receipt" in d7_f05 and "EV-BOUND-F05" in d7_f05
    for text in (veto, turn, stop):
        assert "Round-10" in text and "Round-9 official generation" in text and "invalidated earlier official receipts" in text
        assert "final official emitted-and-audited Round-9" not in text and "final official Round-9" not in text
        assert "never rewrites live gate behavior" not in text or "not an executable runtime rollback" in text or "stale evidence never rewrites live gate behavior" in text or "never rewrites live gate behavior" in text
    assert "final official emitted-and-audited Round-10 EV-RUNTIME-F01-ARMS receipt" in veto
    assert "final official Round-10 EV-BOUND-F05" in turn and "final official Round-10 EV-BOUND-D08" in stop
    assert "landed in Round 7 and retained through Round 10" in veto
    assert "shadow, blocked and ineligible" in stop

    # Precision control: plain records may carry extra own enumerable string-key
    # data fields; strict arrays may not carry extra properties. Both halves matter.
    record_array_rule = (
        "Consumed nested records must be ordinary or null-prototype plain records with only own enumerable string-key data descriptors (no accessors, proxies, exotic prototypes, symbols or non-enumerable properties), while consumed nested arrays must be dense strict plain arrays with exact index keys, no sparse slots, accessors, proxies, exotic prototypes, symbols or extra properties. Extra own enumerable string-key data fields on records are allowed: question records and option records retain them as copied own data properties in the hook-facing projection (with options snapshotted and multiSelect projected), while raw-answer fields beyond id, selected and custom are ignored for projection."
    )
    for name, text in (("README", readme), ("DSH", dsh), ("plan-current", plan_current), ("merge_w", merge_w), ("veto", veto)):
        assert record_array_rule in text, name
        assert "must be dense strict plain arrays or plain records with only" not in text, name
        forbid_record_extras = text.replace(
            "Extra own enumerable string-key data fields on records are allowed",
            "Extra own enumerable string-key data fields on records are forbidden",
        )
        assert forbid_record_extras != text, name
        assert _missing(forbid_record_extras, [record_array_rule]) == [record_array_rule], name
        allow_array_extras = text.replace(
            "symbols or extra properties. Extra own enumerable string-key data fields on records are allowed:",
            "symbols; extra properties are allowed on arrays. Extra own enumerable string-key data fields on records are allowed:",
        )
        assert allow_array_extras != text, name
        assert _missing(allow_array_extras, [record_array_rule]) == [record_array_rule], name

    # Negative controls: weakening any new truth changes what _missing reports.
    assert _missing(merge_w.replace("Its human-maintained static eligible:true declaration is justified only when", "Runtime evidence automatically grants eligibility when"), [ "Its human-maintained static eligible:true declaration is justified only when" ])
    assert _missing(readme.replace("is not a universal deep clone", "is a universal getter-free deep clone"), ["is not a universal deep clone"])
    assert _missing(plan_current.replace("fails the whole bundle closed to raw {value}", "falls back to the first answer"), ["fails the whole bundle closed to raw {value}"])
    assert _missing(plan_current.replace("can survive with status ok", "is always contained"), ["can survive with status ok"])
    assert _missing(dsh.replace("with no broader processTreeSupervised claim", "with a full processTreeSupervised guarantee"), ["with no broader processTreeSupervised claim"])
    assert _missing(worktree_w.replace("repeated-EOF refusal", "repeated-EOF repair"), ["repeated-EOF refusal"])
    assert _missing(turn.replace("final official Round-10 EV-BOUND-F05", "final official Round-9 EV-BOUND-F05"), ["final official Round-10 EV-BOUND-F05"])

    forbidden_overclaims = (
        "verified by the evidence audit and tests",
        "verified by the audit and tests",
        "checked by gates.py and verified by the evidence audit and tests",
        "declarative evidence-audit",
        "verifies eligibility declarations against actual measured evidence",
        "repeated-EOF repair",
        "processTreeSupervised: true",
    )
    for name, text in (("plan-current", plan_current), ("README", readme), ("DSH", dsh), ("merge_w", merge_w), ("merge_s", merge_s), ("veto", veto), ("turn", turn), ("stop", stop)):
        for bad in forbidden_overclaims:
            assert bad not in text, (name, bad)
        for bad in ("final official emitted-and-audited Round-9", "final official Round-9", "final-round9-"):
            assert bad not in text, (name, bad)
    # The historical Revision 9 section deliberately retains its old round wording.
    assert "selected-only encodes as" not in plan_current
    assert "final-round9-" in plan and "final-round9-" not in plan_current
