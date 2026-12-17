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
    """Round-7 truth: landed repairs, declarative eligibility, current proof conditions."""
    plan = _plain(_page("docs/plans/dsh-behavioral-parity-remediation.md"))
    readme = _plain(_page("README.md"))
    page = _plain(_page("docs/platforms/dsh.md"))
    gate = json.loads(_page("docs/conformance/gate-matrix.json"))
    claim_doc = json.loads(_page("docs/conformance/claim-matrix.json"))

    assert "Revision 9 is the controlling Round-7 truth reconciliation" in plan[:400], (
        "the controlling plan revision must name the Round-7 reconciliation"
    )
    plan_required = (
        # Historical behavior corrections remain recorded.
        "Revision 2 decisions and Revisions 3–8 accuracy corrections",
        "Round-5 descriptor-only argument admission, installed-result protection, owned-process cleanup, progress-aware runtime supervision, evidence scratch containment and project-memory reclaim-guard safety",
        "D7, D8 and worktree_guard remain shadow/blocked/ineligible",
        "EV-L8-016",
        "raw exit 1 untouched",
        "Frozen verdicts remain unchanged and unupgraded.",
        # Round-7 current truth and provenance.
        "Revision 9 controls where any earlier summary conflicts.",
        "they do not patch or replace the installed host.",
        "The Round-6 official evidence remains historical evidence for its older source tree",
        "Current proof is only the final official Round-7 generation emitted and audited on the exact frozen Round-7 source tree.",
        "No prospective commit, fingerprint or mutable receipt hash is recorded here",
        "malformed_patch",
        "bounded targetCount",
        "no own file_path",
        "repeated-EOF forms",
        "valid single-EOF anchors and other canonical single-target controls remain admitted",
        "one-sided admitted-single soundness",
        "agreement controls for the malformed shape",
        "not a complete grammar or adversarial proof",
        "Missing or unreadable ASAR still skips only those real-oracle lanes",
        "Both natives project {stdout, stderr, interrupted: false} and an affirmative native pwsh success retires the pinned merge_guard_post token.",
        "only bash permits optional remote; pwsh rejects remote, unknown keys and mistyped fields.",
        "compatibility fixture is accepted only for native bash without its own kind, never for native pwsh.",
        "terminal_send is a separate projection and retirement contract and is unchanged.",
        "The model-facing result stays untouched.",
        "A non-blank string custom is preserved verbatim, including surrounding whitespace",
        "Custom-only encodes as [PACT custom answer] followed by the raw custom text",
        "mixed selected-plus-custom encodes as [PACT selected]",
        "then the raw custom text.",
        "to the base with the smallest integer N starting at 2 that avoids every offered label",
        "custom-bearing encoding therefore never equals an offered label",
        "pinned hook returns its refusal advisory without minting or consuming a token",
        "Keys are installed as own enumerable data properties, including prototype-named question text, without prototype pollution.",
        "promotion.eligible in the static gate matrix is evidence-audit metadata checked by gates.py",
        "not an executable runtime rollback switch",
        "stale evidence does not rewrite live gate behavior",
        "Missing, stale, unaudited or mismatching evidence supplies no current proof and cannot support eligible: true",
        "dated, scoped development observation only, js-bridge reported its full Node suite candidate at 458/458",
        "not official audited evidence, not a receipt predicate, not a permanent stable documentation count",
        "audit run name final-round7- followed by the first eight hexadecimal characters of the final source fingerprint, plan revision 9",
        "freshness failures are never suppressed",
    )
    missing = _plain(" ".join(plan_required))
    absent = _missing(plan, [])
    # Compare against the unbroken page directly; punctuation and punctuation spacing matter.
    flat_plan = _plain(plan)
    plan_absent = [c for c in plan_required if _plain(c) not in flat_plan]
    assert not plan_absent, "plan truth claims missing: " + repr(plan_absent)

    readme_required = (
        "The installed DSH executable was externally re-baselined from rc.3 to rc.4 during verification; this worktree did not patch the host.",
        "Current proof is the final official Round-7 EV-RUNTIME-F01-ARMS receipt only when emitted and audited on the exact frozen Round-7 source tree",
        "all 801 emitted predicates true and its full arm matrix of 27 unique arms matched pinned-hook expectations",
        "Missing, stale, unaudited or mismatching evidence supplies no current proof.",
        "installed DSH foreground result for native bash or pwsh is a nested DTO",
        "only a strict verified installed foreground success DTO is projected at the adapter boundary",
        "an affirmative native pwsh success retires the pinned merge token just as native bash does",
        "only native bash also accepts optional remote (boolean). Native pwsh rejects remote and any unknown or mistyped sandbox field.",
        "The earlier synthetic flat success shape is accepted only for native bash as a legacy pinned-worker compatibility fixture; native pwsh never accepts it",
        "Raw argument admission is descriptor-only plain JSON",
        "fail closed without invoking getters or throwing",
        "Result admission is likewise descriptor-only plain JSON",
        "Result retirement requires the strict affirmative installed rc.4 foreground terminal DTO and an affirmative native input",
        "own string text and either own submit === true or no own submit property at all",
        "it is not an executable runtime rollback switch, and stale evidence does not rewrite live gate behavior",
        "cannot support eligible: true",
        "The raw native result and arguments stay untouched.",
        "A non-blank string custom is preserved verbatim",
        "custom-only answer projects as [PACT custom answer]",
        "to the base encoding with the smallest",
        "[collision N]",
        "custom-bearing encoding never equals an offered label",
        "without minting or consuming a token",
        "prototype pollution",
        "reads the installed rc.4 parsePatch function from the ASAR read-only in memory",
        "repeated EOF markers after an anchored hunk make the whole patch limited with reason malformed_patch",
        "Single valid EOF anchors and the other canonical controls remain accepted.",
        "real-oracle controls also record agreement where both the recognizer and the installed parser reject the repeated-EOF forms",
        "this is one-sided soundness coverage over the deterministic corpus, not full installed-grammar parity or a complete adversarial grammar proof",
        "those two real-oracle lanes explicitly skip while a separate static observed snapshot/fixture test still runs",
        "not a live installed-host invocation, native tool execution or enforcement claim",
        "a reason to promote worktree_guard",
    )
    readme_absent = [c for c in readme_required if _plain(c) not in readme]
    assert not readme_absent, "README truth claims missing: " + repr(readme_absent)

    page_required = (
        "Current proof is the final official Round-7 EV-RUNTIME-F01-ARMS receipt only when emitted and audited on the exact frozen Round-7 source tree",
        "Missing, stale, unaudited or mismatching evidence supplies no current proof.",
        "exercises 27 arms and 801 predicates",
        "installed rc.4 terminal_send foreground contract",
        "native bash and native pwsh shell results",
        "Malformed, mistyped, accessor, exotic, legacy-on-pwsh, background, promoted or uncertain results stay wrapped",
        "raw native DTOs are never mutated",
        "Raw argument admission is descriptor-only plain JSON",
        "pinned guard refuses them without minting or consuming an approval token",
        "promotion.eligible in gates.py is declarative static metadata.",
        "This is not an executable runtime rollback",
        "stale evidence never rewrites live gate behavior",
        "test_gate_matrix.py verify eligibility declarations against actual measured evidence",
        "Round-7 final evidence status.",
        "The installed DSH host was externally re-baselined from rc.3 to rc.4 during verification without a patch from this worktree.",
        "Round-7 repeated EOF parser repair, strict native pwsh foreground result normalization and AskUserQuestion answer-projection corrections invalidated the Round-6 official generation",
        "The Round-5 staged generation was never emitted as official evidence and is likewise superseded.",
        "68 owned receipts (63 fresh-equivalent and five fresh L8) plus seven additive boundary receipts, 75 in total",
        "74 comparisons match and one honest bounded divergence EV-L8-016",
        "raw exit 1 outputs remain untouched, never rewritten as all-match or used to upgrade frozen verdicts",
        "both EV-RUNTIME-F01-ARMS and EV-RUNTIME-D7-CALLS as match for the current final generation only when emitted and audited",
        "nine old receipts and five affected rows with zero old verdicts upgraded",
        "final official Round-7 EV-BOUND-F04 receipt only when emitted and audited",
        "all 32 emitted predicates true and bound to that source",
        "stays shadow, blocked and ineligible: a matching final official Round-7 EV-RUNTIME-D7-CALLS receipt verifies all 209 predicates",
        "a matching final official Round-7 EV-BOUND-F05 receipt verifies the external host limit of no graceful turn-end control channel",
        "never promotes this gate given the external host limit",
        "a matching final official Round-7 EV-BOUND-D08 receipt verifies all 11 predicates",
        "receipt verifies all 25 predicates",
        "does not upgrade worktree_guard, which stays shadow, blocked and ineligible for separate unproven hook-side host facts",
        "audit run name final-round7- plus the first eight hexadecimal characters of the current frozen source fingerprint",
        "it is never evidence, an oracle or a source of truth for the tracked matrices",
        "malformed_patch",
        "A repeated EOF marker after a hunk is already EOF-anchored makes the whole patch malformed",
        "conservative false negatives fail closed",
        "reads the installed rc.4 parsePatch function from the ASAR read-only in memory",
        "Real-oracle repeated-EOF agreement controls verify that both the adapter recognizer and the installed rc.4 parser reject plain, spaced and repeated markers separated by a blank line after an EOF-anchored hunk",
        "Installed rc.4 ASAR coverage in adapters/dsh/test/apply_patch_oracle.test.js is test-only",
        "starting at N=2 and incrementing until it is not an offered label",
        "without minting or consuming an approval token",
        "The native/model-facing tool result and raw input answers remain untouched.",
    )
    page_absent = [c for c in page_required if _plain(c) not in page]
    assert not page_absent, "DSH platform truth claims missing: " + repr(page_absent)

    rows = gate["rows"]
    merge_row = _plain(json.dumps(rows[0]))
    assert rows[0]["gate"] == "merge_guard_pre"
    assert rows[0]["mode"] == "enforce" and rows[0]["parity"] == "proven"
    assert rows[0]["promotion"]["eligible"] is True
    for claim in (
        "Round-7 runtime contract and promotion condition records the row's actual enforced/proven mode",
        "eligible:true only when the final official runtime receipt",
        "emitted and audited on the exact frozen Round-7 source tree",
        "schemaVersion 2",
        "all 801 emitted predicates true",
        "full arm matrix of 27 unique arms",
        "Promotion eligibility is declarative static matrix metadata checked by gates.py and verified by the evidence audit and tests",
        "not an executable runtime rollback switch",
        "stale evidence never rewrites live gate behavior",
        "Canonical Bash from native pwsh is normalized by the same strict closed foreground-success contract and an affirmative pwsh success therefore retires the token.",
        "pwsh rejects remote, unknown keys and mistyped optionals",
        "legacy pinned-worker compatibility arm for native bash without its own kind, never for pwsh",
        "result retirement is separate and requires the strict affirmative installed rc.4 foreground DTO",
        "custom-only and mixed answers use the exact PACT tags and collision suffix never equal to an offered label",
        "pure offered-label click mints",
        "model-facing result remains untouched",
    ):
        assert _plain(claim) in merge_row, f"merge row missing Round-7 condition: {claim!r}"

    worktree_row = _plain(json.dumps(rows[5]))
    assert rows[5]["gate"] == "worktree_guard"
    assert rows[5]["promotion"]["eligible"] is False
    for claim in (
        "Round-7 F07 adapter fail-closed boundary",
        "A repeated EOF marker after a hunk is already EOF-anchored makes the whole patch malformed",
        "malformed_patch",
        "no file_path",
        "never a second anchor or a guessed target",
        "one-sided admitted-single soundness",
        "deterministic",
        "Real-oracle repeated-EOF agreement controls record that both the adapter recognizer and installed rc.4 parser reject plain, spaced and blank-line repeated-EOF forms",
        "it does not promote worktree_guard",
        "not a live installed-host invocation, native tool execution or enforcement claim",
        "current boundary proof condition is the final official Round-7 real-worker boundary receipt",
        "Missing, stale, unaudited or mismatching evidence proves no current boundary.",
        "Round-7 parser, native pwsh normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch, and Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts",
        "The Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official and earlier Round-2 receipts are superseded historical evidence and cannot retain eligibility.",
    ):
        assert _plain(claim) in worktree_row, f"worktree row missing Round-7 boundary truth: {claim!r}"

    d7 = _plain(json.dumps(rows[12]))
    d8 = _plain(json.dumps(rows[11]))
    assert rows[12]["gate"] == "acceptance_stall_launcher"
    assert rows[11]["gate"] == "validate_handoff"
    for row, index, name in ((rows[12], 12, "D7"), (rows[11], 11, "D8")):
        assert row["mode"] == "shadow" and row["parity"] == "blocked"
        assert row["promotion"]["eligible"] is False
    for claim in (
        "Current deterministic evidence is the final official Round-7 runtime receipt",
        "EV-RUNTIME-D7-CALLS.json only when emitted and audited on the exact frozen Round-7 source tree",
        "all 209 emitted predicates true and bound to that final source",
        "missing, stale, unaudited or mismatching evidence supplies no current proof",
        "stays shadow, parity blocked and ineligible even when the receipt matches, because the external host limit below is independent of evidence freshness.",
        "Even a deterministic receipt cannot witness an installed live host/model turn actually ending after guidance",
        "stays shadow, parity blocked and ineligible",
        "Current boundary evidence is the final official Round-7 boundary receipt",
        "EV-BOUND-F05.json for EXT-F05 only when emitted and audited on the exact frozen Round-7 source tree",
        "all 16 emitted predicates true and bound to that final source",
        "no graceful turn-end control channel exists",
        "never a claim of host-managed graceful termination",
        "Round-7 parser, native pwsh normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch, and Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts",
        "Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official, Round-2 final and Round-1 rc.3 runtime receipts are superseded historical evidence",
    ):
        assert _plain(claim) in d7, f"D7 row missing Round-7 truth: {claim!r}"
    for claim in (
        "current boundary proof condition is the final official Round-7 boundary receipt",
        "EV-BOUND-D08.json emitted and audited on the exact frozen Round-7 source tree",
        "all 11 emitted predicates true and bound to that final source",
        "missing, stale or mismatching evidence proves no current boundary and this external limit remains ineligible regardless",
        "no DSH SubagentStop hook-control channel",
        "adapter emits no runtime warning and docs-only visibility is deliberate",
        "Round-7 parser, native pwsh normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch, and Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts",
        "Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official, Round-2 final and Round-1 rc.3 receipts are superseded historical evidence and cannot retain eligibility",
    ):
        assert _plain(claim) in d8, f"D8 row missing Round-7 truth: {claim!r}"

    caps = claim_doc["capabilities"]
    stop = _plain(caps["event.agent.stop"]["honestLimit"])
    veto = _plain(caps["control.tool.veto"]["honestLimit"])
    block = _plain(caps["control.turn.block"]["honestLimit"])
    assert "final official Round-7 EV-BOUND-D08 only when emitted and audited on the exact frozen Round-7 source tree" in stop
    assert "stays shadow, blocked and ineligible and is not promoted by evidence" in stop
    assert "Round-7 parser, native pwsh normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch" in stop
    for phrase in (
        "Only the final official emitted-and-audited Round-7 EV-RUNTIME-F01-ARMS receipt on the exact frozen Round-7 source tree establishes the current condition",
        "all 801 emitted predicates true and its full arm matrix of 27 unique arms matched pinned-hook expectations",
        "Promotion eligibility is declarative static matrix metadata checked by gates.py and verified by the audit and tests, not an executable runtime rollback",
        "The Round-7 native pwsh foreground success follows the same strict closed descriptor-only contract and retires the pinned token",
        "including pwsh remote sandbox fields",
        "legacy synthetic flat fixture is native-bash-only",
        "Hook-facing AskUserQuestion projection preserves custom-only and mixed answers with exact PACT tags and collision suffixes never equal to an offered label",
        "pinned hook refuses them without minting or consuming a token, while a pure offered-label click mints and the model-facing result is untouched",
        "Round-7 parser, native pwsh normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch",
    ):
        assert _plain(phrase) in veto, f"veto honestLimit missing Round-7 truth: {phrase!r}"
    assert "Current deterministic runtime evidence is the final official Round-7 EV-RUNTIME-D7-CALLS only when emitted and audited on the exact frozen Round-7 source tree" in block
    assert "all 209 emitted predicates true and bound to that final source" in block
    assert "stays shadow, parity blocked and ineligible" in block
    assert "Round-7 parser, native pwsh normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch" in block
    current_plan = plan.split("## 18. Revision 9 Addendum", 1)[1]
    assert "rolls eligibility back" not in " ".join((current_plan, readme, page, json.dumps(gate), json.dumps(claim_doc)))

    # Negative controls: restoring each stale or overclaimed statement makes the check red.
    assert _missing(plan.replace("Revision 9 is the controlling", "Revision 8 is the controlling"), ["Revision 9 is the controlling Round-7 truth reconciliation"])
    assert _missing(plan.replace("not an executable runtime rollback switch", "an executable runtime rollback switch"), ["not an executable runtime rollback switch"])
    assert _missing(plan.replace("raw exit 1 untouched", "rewritten as all-match"), ["raw exit 1 untouched"])
    assert _missing(plan.replace("never for native pwsh", "also for native pwsh"), ["never for native pwsh"])
    assert _missing(readme.replace("not an executable runtime rollback switch", "an executable runtime rollback switch"), ["not an executable runtime rollback switch"])
    assert _missing(readme.replace("never accepts it", "accepts it"), ["native pwsh never accepts it"])
    assert _missing(readme.replace("rc.4 parsePatch", "rc.3 parsePatch"), ["reads the installed rc.4 parsePatch function from the ASAR read-only in memory"])
    assert _missing(page.replace("declarative static metadata", "runtime rollback switch"), ["promotion.eligible in gates.py is declarative static metadata."])
    assert _missing(page.replace("never a claim of host-managed graceful termination", "host-managed graceful termination"), ["never a claim of host-managed graceful termination"])
    assert _missing(merge_row.replace("Promotion eligibility is declarative static matrix metadata", "Promotion eligibility is runtime approval"), ["Promotion eligibility is declarative static matrix metadata checked by gates.py and verified by the evidence audit and tests"])
    assert _missing(worktree_row.replace("malformed_patch", "second_anchor"), ["malformed_patch"])
    assert _missing(d7.replace("cannot witness an installed live host/model turn actually ending", "can witness an installed live host/model turn actually ending"), ["cannot witness an installed live host/model turn actually ending"])
    assert _missing(d8.replace("all 11 emitted predicates true", "some emitted predicates false"), ["all 11 emitted predicates true"])
    assert _missing(veto.replace("not an executable runtime rollback", "an executable runtime rollback"), ["not an executable runtime rollback"])
    assert _missing(plan.replace("Current proof is only the final official Round-7 generation emitted and audited on the exact frozen Round-7 source tree.", "Current proof is any locally reported candidate."), ["Current proof is only the final official Round-7 generation emitted and audited on the exact frozen Round-7 source tree."])
