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
    """Round-8 truth: consent projection, socket-path refusal, static eligibility."""
    plan = _plain(_page("docs/plans/dsh-behavioral-parity-remediation.md"))
    readme = _plain(_page("README.md"))
    page = _plain(_page("docs/platforms/dsh.md"))
    gate = json.loads(_page("docs/conformance/gate-matrix.json"))
    claim_doc = json.loads(_page("docs/conformance/claim-matrix.json"))
    regex = r"/\s*(?:\((?:recommended|推荐)\)|（(?:recommended|推荐)）)\s*$/i"

    assert plan.startswith("# DSH Behavioral Parity Remediation Plan (Revision 10)")
    assert "Revision 10 is the controlling Round-8 truth reconciliation" in plan[:650], (
        "the controlling plan revision must name the Round-8 reconciliation"
    )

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

    plan_required = (
        # Historical behavior corrections remain recorded; current proof is Round-8 only.
        "retains Revision 2 decisions and Revisions 3–9 accuracy corrections where not superseded here",
        "Revision 10 Addendum — Round-8 hook-facing consent projection and truthful static eligibility",
        "Round 8 repairs tracked hook-facing adapter projection and owned documentation/tests on the current source; it does not patch or replace the installed host.",
        "Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official and all earlier generations are superseded historical evidence and supply no current proof.",
        "Current proof is only the final official Round-8 generation emitted and audited on the exact frozen Round-8 source tree.",
        "D7, D8 and worktree_guard remain shadow, blocked and ineligible",
        "EV-L8-016",
        "raw exit 1 untouched",
        "Frozen verdicts and oracle hashes remain unchanged and unupgraded.",
        "Revision 10 controls where any earlier summary conflicts.",
        "No prospective commit, fingerprint or mutable receipt hash is recorded here",
        eligibility_truth,
        eligibility_audit_limit,
        audit_structure,
        audit_no_eligibility,
        "Audit success therefore says nothing about whether eligible: true is justified",
        "It is not an executable runtime rollback switch",
        "cannot justify eligible: true",
        "stale evidence never rewrites live gate behavior",
        # Accepted hook-facing consent semantics, including exact suffix regex and boundaries.
        "Only both absent or literal boolean false is single-select.",
        "Any true, nonboolean, null, number, string, conflicting values or malformed/non-plain question fails closed as hook-facing multiSelect: true",
        "valid snake_case true/false projects camelCase true/false, and the raw question is not mutated.",
        "A raw selected-only click is admitted only for a proven single-select question, with no duplicate offered string option labels, no custom text, and raw selected consisting of exactly one nonempty string.",
        "If that submitted string is exactly an offered label, the exact offered string wins, even if another offered label could strip to it.",
        "under the installed Recommended-suffix regex " + regex,
        "Zero matches means treated as unoffered and tagged; multiple matches are ambiguous and tagged.",
        "An exact offered-label raw click or unambiguous restoration can mint and, after a successful guarded Bash, consume the real pinned token.",
        "An ambiguous restoration never mints a wrong label: an exact click for one label takes precedence over another recommended label stripping to the same text.",
        "Every other selected-bearing answer is encoded deterministically as a nonmatching tag",
        "Duplicate offered labels fail closed regardless of which label was selected.",
        "the base is [PACT selected]" , "followed by those retained strings joined with",
        "[collision N] is appended to the base using the smallest integer N starting at 2 that avoids every offered label",
        "The tagged encoding therefore never equals an offered label, never mints and is never omitted as an answer.",
        "A nonblank string custom is preserved verbatim, including surrounding whitespace.",
        "Custom-only encodes as [PACT custom answer]", "followed by raw custom text.",
        "Selected-plus-custom encodes as [PACT selected]", "then raw custom text.",
        "Such an encoding never equals an offered label, so the real pinned hook refuses it without minting or consuming a token.",
        "An answer with no nonempty selected string and no nonblank custom is skipped.",
        "including prototype-named text, without prototype pollution.",
        "Real pinned merge_guard_post witnesses in owned JS tests confirm ordinary single-select clicks mint and a successful Bash consumes",
        "multi-select modes never mint or consume; duplicate labels fail closed without minting or consuming",
        "an unambiguous Recommended-stripped click restores the original offered label and can mint; exact-label precedence avoids wrong minting; ambiguous cases tag and fail closed.",
        "These witnesses are real pinned-hook invocations in tests, not live interactive UI clicks.",
        # Accepted deterministic overlong socket-path refusal (N-01) and its limits.
        "preparePrivateSocketPath preflights the resolved socket path's UTF-8 byte length before any directory creation, chmod or spawn.",
        "macOS/Darwin allows at most 103 path bytes from a 104-byte buffer and Linux at most 107 bytes from a 108-byte buffer",
        "the Linux constant is not host-probed on this macOS host.",
        "An overlong path raises the typed structured refusal naming the actual and permitted bytes with guidance to configure a shorter stateRoot or socketPath.",
        "It does not fall back to or silently relocate into an insecure directory.",
        "so retryStale does not retry a deterministic path refusal.",
        "This is a refusal-and-guidance path safety repair, not a runtime-witness arm, a live installed-host claim, a Linux host probe or permission to relax the private-parent or test-scratch boundaries.",
        "The deterministic runtime fixture generation/audit contract remains 27 arms and 801 predicates for F01 and 209 predicates for D7",
        "do not contain a dedicated native pwsh or custom-answer interactive arm.",
        "68 owned receipts (63 fresh-equivalent and five fresh L8, with 67 matches and the one honest bounded divergence EV-L8-016, raw exit 1 untouched) plus seven additive boundary receipts, 75 total",
        "js-bridge reported its full hermetic Node suite candidate at 470/470 passes on the Round-8 candidate source",
        "not official audited evidence, not a receipt predicate, not a permanent stable documentation count",
        "final-round8- followed by the first eight hexadecimal characters of the final source fingerprint, plan revision 10",
        "freshness failures are never suppressed",
    )
    plan_absent = [c for c in plan_required if _plain(c) not in plan]
    assert not plan_absent, "plan truth claims missing: " + repr(plan_absent)

    readme_required = (
        "The installed DSH executable was externally re-baselined from rc.3 to rc.4 during verification; this worktree did not patch the host.",
        "Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, together with Round-7 parser, pwsh and answer-projection changes, the Round-6 external host re-baseline and Round-5 descriptor-only argument admission",
        "Current proof is the final official Round-8 EV-RUNTIME-F01-ARMS receipt only when emitted and audited on the exact frozen Round-8 source tree",
        "all 801 emitted predicates true and its full arm matrix of 27 unique arms matched pinned-hook expectations",
        "Missing, stale, unaudited or mismatching evidence supplies no current proof.",
        "The Round-7 official, Round-6 official, Round-5 staged (never official), Round-4 official, Round-3 official, Round-2, Round-1 rc.3 and flat-only receipts are superseded historical evidence and cannot retain eligibility.",
        "The Round-8 consent and overlong-socket refusal corrections have owned JS and real-pinned-hook witnesses; neither adds a dedicated pwsh/custom-answer arm or a runtime-witness arm to that measured 27-arm/801-predicate list.",
        "installed DSH foreground result for native bash or pwsh is a nested DTO",
        "an affirmative native pwsh success retires the pinned merge token just as native bash does",
        "Raw argument admission is descriptor-only plain JSON",
        "Result admission is likewise descriptor-only plain JSON",
        "own string text and either own submit === true or no own submit property at all",
        eligibility_truth,
        eligibility_audit_limit,
        audit_structure + "; it never reads gate-matrix.json or checks per-receipt gate coverage or promotion eligibility.",
        gates_static + ".",
        "Audit success therefore says nothing about whether eligible: true is justified",
        "stale evidence never rewrites live gate behavior",
        "The matrix row keeps its actual enforced/proven mode and records eligible: true only when that final official emitted and audited Round-8 receipt meets schemaVersion 2",
        # README consent rules.
        "only both multi_select and multiSelect absent or literal boolean false is proven single-select",
        "any true, nonboolean/null/number/string, conflicting value or malformed/non-plain question fails closed to hook-facing multiSelect: true.",
        "Valid snake_case true/false projects camelCase true/false.",
        "A raw selected-only click is normalized to an original offered label only when the question is proven single-select, has no duplicate offered string labels and no custom text, and raw selected is an array with exactly one nonempty string.",
        "If submitted is exactly an offered label, that exact offered string wins, even if another offered label could strip to it",
        "under installed rc.4's Recommended-suffix regex " + regex,
        "Multiple matching offered labels are ambiguous. Zero matches or an unoffered label is tagged.",
        "Multi-select answers even with a single clicked label, multi-element/mixed/trailing-empty raw selections, malformed/unoffered selections and any answered question with duplicate offered labels are never raw clicks.",
        "All other selected-bearing answers encode deterministically as [PACT selected]",
        "plus retained selections joined with",
        "[collision N] is appended using the smallest integer N starting at 2 that avoids every offered label.",
        "Such tagged answers never equal an offered label, never mint, and are never omitted as answers.",
        "A non-blank string custom is preserved verbatim, including surrounding whitespace",
        "Custom-only encodes as [PACT custom answer]",
        "plus raw custom text; selected-plus-custom as [PACT selected]",
        "then raw custom text.",
        "so any custom-bearing answer is tagged, never equals an offered label and never mints or consumes a token.",
        "Real pinned merge_guard_post tests confirm ordinary single-select clicks can mint and successful Bash consumes, while multi-select, duplicate-label and ambiguous/custom-bearing cases never mint",
        "These are hook-facing tests, not live UI clicks.",
        "Dict keys are own enumerable data properties (including prototype-named question text), with no prototype pollution.",
        # README parser/oracle scope retained and socket safety development truth.
        "reads the installed rc.4 parsePatch function from the ASAR read-only in memory",
        "repeated EOF markers after an anchored hunk make the whole patch limited with reason malformed_patch",
        "Single valid EOF anchors and the other canonical controls remain accepted.",
        "real-oracle controls also record agreement where both the recognizer and the installed parser reject the repeated-EOF forms",
        "one-sided soundness coverage over the deterministic corpus, not full installed-grammar parity or a complete adversarial grammar proof",
        "not a live installed-host invocation, native tool execution or enforcement claim",
        "a reason to promote worktree_guard",
        "Production worker startup also fails closed on an overlong path: Round-8 preparePrivateSocketPath preflights the resolved socket path UTF-8 byte length before creating directories, changing modes or spawning.",
        "Including the terminating NUL, macOS/Darwin permits at most 103 path bytes in a 104-byte buffer and Linux at most 107 in a 108-byte buffer",
        "the Linux constant is not host-probed here.",
        "HarnessWorker preserves it as a non-retryable start failure, so retryStale never retries it.",
        "There is no silent relocation or insecure fallback directory, while valid short roots and genuine stale-tree retries are unchanged.",
    )
    readme_absent = [c for c in readme_required if _plain(c) not in readme]
    assert not readme_absent, "README truth claims missing: " + repr(readme_absent)

    page_required = (
        "Round-8 final evidence status.",
        "Current official evidence is the final Round-8 evidence generation only when emitted and audited on the exact frozen Round-8 source tree.",
        "The installed DSH host was externally re-baselined from rc.3 to rc.4 during verification without a patch from this worktree.",
        "Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths",
        "invalidated the Round-7 official generation and earlier bindings.",
        "The Round-7 official, Round-6 official, Round-5 staged (never official), Round-4 official and older receipts, manifests, audits, dispositions, provenance and sidecar bindings are superseded historical evidence and cannot retain current eligibility.",
        "they do not add a dedicated pwsh/custom-answer arm or a runtime-witness arm to the measured 27-arm/801-predicate runtime-witness list.",
        "68 owned receipts (63 fresh-equivalent and five fresh L8) plus seven additive boundary receipts, 75 in total, with zero schema errors",
        "74 comparisons match and one honest bounded divergence EV-L8-016",
        "raw exit 1 outputs remain untouched, never rewritten as all-match or used to upgrade frozen verdicts",
        "Actual measured results are only those in the final emitted and audited Round-8 receipts, never anticipated counts or Round-7 values.",
        eligibility_truth,
        eligibility_audit_limit,
        audit_structure + "; it never reads gate-matrix.json or checks per-receipt gate coverage or promotion eligibility.",
        gates_static + ".",
        "Audit success therefore says nothing about whether eligible: true is justified.",
        "This is not an executable runtime rollback",
        "stale evidence never rewrites live gate behavior",
        "installed rc.4 terminal_send foreground contract",
        "native bash and native pwsh shell results",
        "Malformed, mistyped, accessor, exotic, legacy-on-pwsh, background, promoted or uncertain results stay wrapped",
        "raw native DTOs are never mutated",
        "Raw argument admission is descriptor-only plain JSON",
        # DSH hook-facing consent paragraphs.
        "The hook-facing AskUserQuestion approval projection is part of the merge lifecycle; the pinned hook sees a fresh hook-facing projection and dict keyed by question text",
        "Among own plain-data descriptor mode fields, only both multi_select and multiSelect absent or literal boolean false is proven single-select; any true, nonboolean/null/number/string, conflicting value or malformed/non-plain question fails closed to hook-facing multiSelect: true.",
        "Valid snake_case true/false projects camelCase true/false.",
        "A raw selected-only click is normalized to an original offered label only when the question is proven single-select, has no duplicate offered string labels and no custom text, and raw selected is an array with exactly one nonempty string.",
        "If submitted is exactly an offered label, that exact offered string wins, even if another offered label could strip to it",
        "under installed rc.4's Recommended-suffix regex " + regex,
        "Multiple matching offered labels are ambiguous. Zero matches or an unoffered label is tagged.",
        "Multi-select answers even with a single clicked label, multi-element/mixed/trailing-empty raw selections, malformed/unoffered selections and any answered question with duplicate offered labels are never raw clicks.",
        "All other selected-bearing answers encode deterministically as [PACT selected]",
        "plus retained selections joined with",
        "[collision N] is appended using the smallest integer N starting at 2 that avoids every offered label.",
        "Such tagged answers never equal an offered label, never mint, and are never omitted as answers.",
        "A non-blank string custom is preserved verbatim, including surrounding whitespace; non-string, absent or whitespace-only custom is no custom text.",
        "Custom-only encodes as [PACT custom answer]",
        "plus raw custom text; selected-plus-custom as [PACT selected]",
        "then raw custom text.",
        "Real pinned merge_guard_post tests confirm ordinary single-select clicks can mint and successful Bash consumes, while multi-select, duplicate-label and ambiguous/custom-bearing cases never mint",
        "These are hook-facing tests, not live UI clicks.",
        "Dict keys are own enumerable data properties (including prototype-named question text), with no prototype pollution.",
        # DSH N-01 paragraph and limitations.
        "Overlong socket path refusal (Round 8, N-01).",
        "preparePrivateSocketPath resolves and measures the UTF-8 byte length of the socket path before creating directories, changing modes or spawning a worker.",
        "the macOS/Darwin limit is 104 bytes giving at most 103 path bytes, Linux uses a 108-byte buffer giving at most 107 path bytes, and other platforms conservatively use the 104-byte/103-byte bound.",
        "The Linux value is the platform-rule constant, not a host probe run on this macOS machine.",
        "There is no relocation, insecure fallback directory or partial creation before refusal.",
        "so retryStale never retries it; valid short roots and genuine stale-tree retries keep their previous behavior.",
        "This is a refusal-and-guidance safety repair, not a relaxation of the parent or scratch boundaries and not a live-host or Linux runtime-witness claim.",
        # DSH merge approval bullet and retained parser/oracle scope.
        "An exact offered label takes precedence over suffix stripping.",
        "Multi-select even with one clicked label, multi-element/mixed/trailing-empty selections, malformed/unoffered answers and duplicate offered labels are tagged.",
        "A tagged answer therefore never equals an offered label, is never omitted and never mints or consumes a token.",
        "Ordinary single-select clicks and an unambiguous Recommended restoration can mint; duplicate-label, multi-select and ambiguous/custom-bearing answers cannot.",
        "Real pinned guard tests exercise these hook-facing outcomes; they are not live desktop UI clicks.",
        "malformed_patch",
        "A repeated EOF marker after a hunk is already EOF-anchored makes the whole patch malformed",
        "Real-oracle repeated-EOF agreement controls verify that both the adapter recognizer and the installed rc.4 parser reject plain, spaced and repeated markers separated by a blank line after an EOF-anchored hunk",
        "Installed rc.4 ASAR coverage in adapters/dsh/test/apply_patch_oracle.test.js is test-only",
        "the final official Round-8 real-worker boundary receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/receipts/EV-BOUND-F07.json emitted and audited on the exact frozen Round-8 source tree",
        "Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 parser, native pwsh normalization and answer-projection corrections",
        "The Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official and earlier Round-2 receipts are superseded historical evidence and cannot retain eligibility.",
    )
    page_absent = [c for c in page_required if _plain(c) not in page]
    assert not page_absent, "DSH platform truth claims missing: " + repr(page_absent)

    rows = gate["rows"]
    merge_row = _plain(json.dumps(rows[0], ensure_ascii=False))
    assert rows[0]["gate"] == "merge_guard_pre"
    assert rows[0]["mode"] == "enforce" and rows[0]["parity"] == "proven"
    assert rows[0]["promotion"]["eligible"] is True
    for claim in (
        "Round-8 runtime contract and promotion condition records the row's actual enforced/proven mode",
        "eligible:true only when the final official runtime receipt",
        "emitted and audited on the exact frozen Round-8 source tree",
        "schemaVersion 2",
        "all 801 emitted predicates true",
        "full arm matrix of 27 unique arms",
        "Promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts.",
        "The generic evidence audit validates receipt, schema, manifest, inventory, archive and closure structure only; it never reads gate-matrix.json or checks per-receipt gate coverage or promotion eligibility.",
        "gates.py checks static parity/blocker consistency only, not measured evidence coverage.",
        "Audit success therefore says nothing about whether eligible:true is justified",
        "stale evidence never rewrites live gate behavior",
        "Canonical Bash from native pwsh is normalized by the same strict closed foreground-success contract and an affirmative pwsh success therefore retires the token.",
        "pwsh rejects remote, unknown keys and mistyped optionals",
        "legacy pinned-worker compatibility arm for native bash without its own kind, never for pwsh",
        "result retirement is separate and requires the strict affirmative installed rc.4 foreground DTO",
        "Only questions with own string id and string question and answers whose id matches qualify",
        "Both mode fields absent or the literal boolean false on a plain descriptor record prove single-select; any true, null, number, string, conflicting values or malformed/non-plain mode record fails closed as hook-facing multiSelect:true.",
        "Valid installed snake_case multi_select projects to camelCase multiSelect:true or false without mutating native values.",
        "recommended or 推荐, in either ASCII or fullwidth parentheses",
        "An exact match to an offered label wins; otherwise if the installed UI-normalized submitted label matches exactly one offered label, the original offered label is restored.",
        "Any other selected-only shape",
        "duplicate offered labels in any attribution order",
        "is tagged, never taken as raw consent.",
        "Tagged selected-only encodes as [PACT selected] followed by retained truthy strings joined with ', '.",
        "Custom-only encodes as [PACT custom answer] followed by raw custom text; mixed selected-plus-custom encodes as [PACT selected] followed by selected.join(', '), then semicolon-space, then [PACT custom answer] followed by raw custom text.",
        "append space [collision N] with the smallest integer N starting at 2 that avoids every offered label.",
        "A tagged answer therefore never equals an offered label and is never omitted when selected-bearing; the pinned hook refuses a nonmatching answer with its mismatch advisory without minting or consuming a token.",
        "An ordinary proven single-select click on an offered label, including unambiguous Recommended-suffix restoration, can mint and a successful guarded Bash merge consumes it; multi-select, duplicate-label, ambiguous or custom-bearing answers cannot mint.",
        "These are hook-facing pinned-hook facts, not live UI claims.",
        "Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths",
        "The Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official, Round-2 final, flat-only and Round-1 rc.3 receipts are superseded historical evidence and cannot retain eligibility.",
        "records eligible:true only under that final official emitted-and-audited Round-8 receipt condition",
        "binding to the exact frozen Round-8 source tree.",
    ):
        assert _plain(claim) in merge_row, f"merge row missing Round-8 condition: {claim!r}"

    worktree_row = _plain(json.dumps(rows[5]))
    assert rows[5]["gate"] == "worktree_guard"
    assert rows[5]["promotion"]["eligible"] is False
    for claim in (
        "Round-8 F07 adapter fail-closed boundary",
        "A repeated EOF marker after a hunk is already EOF-anchored makes the whole patch malformed",
        "malformed_patch",
        "no file_path",
        "never a second anchor or a guessed target",
        "one-sided admitted-single soundness",
        "Real-oracle repeated-EOF agreement controls record that both the adapter recognizer and installed rc.4 parser reject plain, spaced and blank-line repeated-EOF forms",
        "it does not promote worktree_guard",
        "not a live installed-host invocation, native tool execution or enforcement claim",
        "current boundary proof condition is the final official Round-8 real-worker boundary receipt",
        "emitted and audited on the exact frozen Round-8 source tree: schemaVersion 2, comparison.result: match, all 25 emitted predicates true",
        "Missing, stale, unaudited or mismatching evidence proves no current boundary.",
        "Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 parser, native pwsh normalization and answer-projection corrections",
        "The Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official and earlier Round-2 receipts are superseded historical evidence and cannot retain eligibility.",
    ):
        assert _plain(claim) in worktree_row, f"worktree row missing Round-8 boundary truth: {claim!r}"

    d7 = _plain(json.dumps(rows[12]))
    d8 = _plain(json.dumps(rows[11]))
    assert rows[12]["gate"] == "acceptance_stall_launcher"
    assert rows[11]["gate"] == "validate_handoff"
    for row, name in ((rows[12], "D7"), (rows[11], "D8")):
        assert row["mode"] == "shadow" and row["parity"] == "blocked"
        assert row["promotion"]["eligible"] is False
    for claim in (
        "Current deterministic evidence is the final official Round-8 runtime receipt",
        "EV-RUNTIME-D7-CALLS.json only when emitted and audited on the exact frozen Round-8 source tree",
        "all 209 emitted predicates true and bound to that final source",
        "missing, stale, unaudited or mismatching evidence supplies no current proof",
        "stays shadow, parity blocked and ineligible even when the receipt matches, because the external host limit below is independent of evidence freshness.",
        "Even a deterministic receipt cannot witness an installed live host/model turn actually ending after guidance",
        "stays shadow, parity blocked and ineligible",
        "Current boundary evidence is the final official Round-8 boundary receipt",
        "EV-BOUND-F05.json for EXT-F05 only when emitted and audited on the exact frozen Round-8 source tree",
        "all 16 emitted predicates true and bound to that final source",
        "no graceful turn-end control channel exists",
        "never a claim of host-managed graceful termination",
        "Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 parser, native pwsh normalization and answer-projection corrections",
        "the Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official, Round-2 final and Round-1 rc.3 runtime receipts are superseded historical evidence",
    ):
        assert _plain(claim) in d7, f"D7 row missing Round-8 truth: {claim!r}"
    for claim in (
        "current boundary proof condition is the final official Round-8 boundary receipt",
        "EV-BOUND-D08.json emitted and audited on the exact frozen Round-8 source tree",
        "all 11 emitted predicates true and bound to that final source",
        "missing, stale or mismatching evidence proves no current boundary and this external limit remains ineligible regardless",
        "no DSH SubagentStop hook-control channel",
        "adapter emits no runtime warning and docs-only visibility is deliberate",
        "Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 parser, native pwsh normalization and answer-projection corrections",
        "the Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official, Round-2 final and Round-1 rc.3 receipts are superseded historical evidence and cannot retain eligibility",
    ):
        assert _plain(claim) in d8, f"D8 row missing Round-8 truth: {claim!r}"

    caps = claim_doc["capabilities"]
    stop = _plain(caps["event.agent.stop"]["honestLimit"])
    veto = _plain(caps["control.tool.veto"]["honestLimit"])
    block = _plain(caps["control.turn.block"]["honestLimit"])
    assert "final official Round-8 EV-BOUND-D08 only when emitted and audited on the exact frozen Round-8 source tree" in stop
    assert "stays shadow, blocked and ineligible and is not promoted by evidence" in stop
    assert "Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 parser, native pwsh normalization and answer-projection corrections" in stop
    for phrase in (
        "Only the final official emitted-and-audited Round-8 EV-RUNTIME-F01-ARMS receipt on the exact frozen Round-8 source tree establishes the current condition",
        "all 801 emitted predicates true and its full arm matrix of 27 unique arms matched pinned-hook expectations",
        eligibility_truth,
        eligibility_audit_limit,
        audit_structure,
        audit_no_eligibility,
        gates_static,
        "Audit success therefore says nothing about whether eligible:true is justified",
        "Native pwsh foreground success, landed in Round 7 and retained in Round 8, follows the same strict closed descriptor-only contract and retires the pinned token",
        "including pwsh remote sandbox fields",
        "legacy synthetic flat fixture is native-bash-only",
        "Hook-facing AskUserQuestion projection leaves model-facing data untouched.",
        "Ordinary raw selected-only answers remain plain submitted labels only for proven single-select questions with no duplicate offered labels and exactly one nonempty string element",
        "an unambiguous installed Recommended-suffix restoration back to the original offered label may proceed; that ordinary click can mint and a successful guarded Bash merge consumes it.",
        "Multi-select in either mode spelling, multi-element/mixed/malformed/unoffered/ambiguous or duplicate-label answers, and custom-only or mixed answers use exact PACT selected/custom tags",
        "tagged outputs never equal an offered label and such answers cannot mint or consume a token.",
        "Whitespace-only custom is absent and fully empty answers skip; malformed or nonboolean mode fields fail closed as multi-select; installed snake_case multi_select projects to camelCase multiSelect without mutating native values.",
        "These are pinned-hook results, not live UI claims.",
        "Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 parser, native pwsh normalization and answer-projection corrections",
        "records eligible:true only when that final official emitted and audited Round-8 receipt meets schemaVersion 2",
        "binding to the exact frozen Round-8 source tree",
    ):
        assert _plain(phrase) in veto, f"veto honestLimit missing Round-8 truth: {phrase!r}"
    assert "Current deterministic runtime evidence is the final official Round-8 EV-RUNTIME-D7-CALLS only when emitted and audited on the exact frozen Round-8 source tree" in block
    assert "all 209 emitted predicates true and bound to that final source" in block
    assert "stays shadow, parity blocked and ineligible" in block
    assert "Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 parser, native pwsh normalization and answer-projection corrections" in block
    assert "current boundary evidence is the final official Round-8 EV-BOUND-F05 only when emitted and audited on the exact frozen Round-8 source tree" in block

    # Current proof is Round-8 only; historical sections may retain old supersession notes.
    current_plan = plan.split("## 19. Revision 10 Addendum", 1)[1]
    surfaces = (current_plan, readme, page, json.dumps(gate), json.dumps(claim_doc))
    assert "rolls eligibility back" not in " ".join(surfaces)
    for stale in ("final official Round-7 generation emitted", "Round-7 final evidence status.", "final-round7-", "pure offered-label click mints", "pure selected offered-label approval mints"):
        assert all(stale not in surface for surface in surfaces), stale

    # F-TR-01: no surface may claim the audit or gates.py verifies eligibility.
    for surface_name, surface in (("plan", plan), ("README", readme), ("DSH page", page), ("gate matrix", merge_row), ("claim matrix", veto)):
        assert eligibility_truth in surface, f"{surface_name} lacks static-declaration truth"
        for forbidden_claim in false_audit_claims:
            assert forbidden_claim not in surface, f"{surface_name} retains false audit verification: {forbidden_claim}"
    assert _missing(readme.replace(eligibility_truth, "Promotion eligibility is declarative static matrix metadata verified by the evidence audit and tests"), [eligibility_truth])
    assert _missing(readme.replace(eligibility_audit_limit, "and verified by audit_receipts"), [eligibility_audit_limit])
    assert _missing(page.replace(eligibility_audit_limit, "with independent evidence-audit verification"), [eligibility_audit_limit])
    assert _missing(merge_row.replace(eligibility_truth, "Promotion eligibility is approved automatically after audit success"), [eligibility_truth])
    assert _missing(merge_row.replace(eligibility_truth, "Promotion eligibility is checked by gates.py and verified by the evidence audit and tests"), [eligibility_truth])
    assert _missing(veto.replace(eligibility_truth, "Promotion eligibility is verified by audit_receipts"), [eligibility_truth])
    assert _missing(veto.replace("never reads gate-matrix.json", "reads gate-matrix.json and validates promotion.eligible"), ["never reads gate-matrix.json"])

    # Accepted Round-8 consent semantics: removing restoration, fail-closed handling, or the suffix regex is detected.
    for surface_name, surface in (("plan", plan), ("README", readme), ("DSH page", page)):
        assert regex in surface, f"{surface_name} lacks exact Recommended-suffix regex"
        assert _missing(surface.replace(regex, regex.replace("|推荐", "")), [regex])
    assert "case-insensitive parentheses containing recommended or 推荐, in either ASCII or fullwidth parentheses" in merge_row
    assert _missing(merge_row.replace("case-insensitive parentheses containing recommended or 推荐", "case-sensitive ASCII-only parentheses"), ["case-insensitive parentheses containing recommended or 推荐"])
    assert _missing(readme.replace("Valid snake_case true/false projects camelCase true/false.", "Snake_case mode fields are ignored."), ["Valid snake_case true/false projects camelCase true/false."])
    assert _missing(plan.replace("Duplicate offered labels fail closed regardless of which label was selected.", "Duplicate offered labels resolve to the first matching label."), ["Duplicate offered labels fail closed regardless of which label was selected."])
    assert _missing(page.replace("Such tagged answers never equal an offered label, never mint, and are never omitted as answers.", "Such tagged answers can equal an offered label and mint."), ["Such tagged answers never equal an offered label, never mint, and are never omitted as answers."])
    assert _missing(merge_row.replace("An exact match to an offered label wins; otherwise if the installed UI-normalized submitted label matches exactly one offered label, the original offered label is restored.", "Any suffix match is returned without checking ambiguity."), ["An exact match to an offered label wins; otherwise if the installed UI-normalized submitted label matches exactly one offered label, the original offered label is restored."])
    assert _missing(veto.replace("tagged outputs never equal an offered label and such answers cannot mint or consume a token.", "tagged outputs may mint like a raw click."), ["tagged outputs never equal an offered label and such answers cannot mint or consume a token."])

    # N-01: implementation limit is platform-rule based, not a host probe or runtime arm.
    assert _missing(page.replace("not a host probe run on this macOS machine", "a host probe run on this macOS machine"), ["not a host probe run on this macOS machine"])
    assert _missing(plan.replace("the Linux constant is not host-probed on this macOS host.", "the Linux constant was host-probed on this macOS host."), ["the Linux constant is not host-probed on this macOS host."])
    assert _missing(readme.replace("neither adds a dedicated pwsh/custom-answer arm or a runtime-witness arm", "adds a dedicated runtime-witness arm"), ["neither adds a dedicated pwsh/custom-answer arm or a runtime-witness arm"])

    # Existing retained truth/safety controls remain mutation-sensitive.
    assert _missing(plan.replace("Revision 10 is the controlling", "Revision 9 is the controlling"), ["Revision 10 is the controlling Round-8 truth reconciliation"])
    assert _missing(plan.replace("not an executable runtime rollback switch", "an executable runtime rollback switch"), ["not an executable runtime rollback switch"])
    assert _missing(plan.replace("raw exit 1 untouched", "rewritten as all-match"), ["raw exit 1 untouched"])
    assert _missing(plan.replace("never for native pwsh", "also for native pwsh"), ["never for native pwsh"])
    assert _missing(readme.replace("rc.4 parsePatch", "rc.3 parsePatch"), ["reads the installed rc.4 parsePatch function from the ASAR read-only in memory"])
    assert _missing(page.replace("never a claim of host-managed graceful termination", "host-managed graceful termination"), ["never a claim of host-managed graceful termination"])
    assert _missing(worktree_row.replace("malformed_patch", "second_anchor"), ["malformed_patch"])
    assert _missing(d7.replace("cannot witness an installed live host/model turn actually ending", "can witness an installed live host/model turn actually ending"), ["cannot witness an installed live host/model turn actually ending"])
    assert _missing(d8.replace("all 11 emitted predicates true", "some emitted predicates false"), ["all 11 emitted predicates true"])
    assert _missing(plan.replace("Current proof is only the final official Round-8 generation emitted and audited on the exact frozen Round-8 source tree.", "Current proof is any locally reported candidate."), ["Current proof is only the final official Round-8 generation emitted and audited on the exact frozen Round-8 source tree."])
