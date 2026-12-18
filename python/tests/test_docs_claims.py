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
    """Round-13 truth: test-only fixture robustness changes the source pin only; retained behavior and evidence contracts stay scoped."""
    plan = _plain(_page("docs/plans/dsh-behavioral-parity-remediation.md"))
    readme = _plain(_page("README.md"))
    dsh = _plain(_page("docs/platforms/dsh.md"))
    gate = json.loads(_page("docs/conformance/gate-matrix.json"))
    claim_doc = json.loads(_page("docs/conformance/claim-matrix.json"))
    rows = gate["rows"]
    merge_w = _plain(rows[0]["witness"][0])
    merge_s = _plain(rows[0]["sideEffects"][1])
    worktree = _plain(rows[5]["witness"][2])
    d08_w = _plain(rows[11]["witness"][0])
    d08_b = _plain(rows[11]["promotion"]["blockedBy"][0])
    d7_w = _plain(rows[12]["witness"][0])
    d7_f05 = _plain(rows[12]["witness"][1])
    d7_b0 = _plain(rows[12]["promotion"]["blockedBy"][0])
    d7_b1 = _plain(rows[12]["promotion"]["blockedBy"][1])
    veto = _plain(claim_doc["capabilities"]["control.tool.veto"]["honestLimit"])
    turn = _plain(claim_doc["capabilities"]["control.turn.block"]["honestLimit"])
    stop = _plain(claim_doc["capabilities"]["event.agent.stop"]["honestLimit"])

    def check(label: str, text: str, phrases) -> None:
        for phrase in phrases:
            assert phrase in text, f"{label}: missing {phrase!r}"

    assert plan.startswith("# DSH Behavioral Parity Remediation Plan (Revision 15)")
    assert "Revision 15 is the controlling Round-13 truth reconciliation and retains Revision 2 decisions and Revisions 3–14 accuracy corrections where not superseded here." in plan
    assert "## 24. Revision 15 Addendum — Round-13 test-only evidence-fixture robustness truth" in plan
    assert "## 23. Revision 14 Addendum — Round-12 root-anchor verification, fail-closed reporting and candidate inventory (historical; superseded by Revision 15 §24)" in plan
    assert "## 22. Revision 13 Addendum" in plan and "historical; superseded by Revision 15 §24" in plan
    plan_current = plan[plan.index("## 24. Revision 15 Addendum"):]

    plan_truth = "F-TR-01 remains controlling governance truth: promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts. The generic evidence audit validates receipt, schema, manifest, inventory, archive and closure structure only; it never reads gate-matrix.json or checks per-receipt gate coverage or promotion eligibility. gates.py checks static parity/blocker consistency only. Audit success says nothing about whether eligible: true is justified. Missing, stale, unaudited or mismatching evidence supplies no current proof and cannot justify eligibility; stale evidence never rewrites live gate behavior."
    assert plan_truth in plan_current
    check("plan current", plan_current, (
        "Round 13 changes only owned evidence-test fixture startup readiness and timing margins in python/tests/test_parity_evidence.py; it adds no product, receipts/runtime-production or behavior change, no runtime predicate and no arm.",
        "The installed 0.3.0-rc.4 host remains externally supplied and is not patched or replaced by this worktree.",
        "Round 13 adds the owned test wrapper _timeout_starts_after_stubborn_stub_ready(monkeypatch, pid_path, tick_path, parent_pid_path, startup_timeout=90.0), which delays the timeout until the parent, child and tick readiness signals are ready, and wraps all three timeout fixtures with it.",
        "_wait_dead 15 seconds, _wait_for_tick and _wait_tick_changes 30 seconds, and lingering/detached-detection waits 120 seconds.",
        "These are test-fixture synchronization and margin corrections only; no assertion was weakened and no production timeout, retry, cleanup or pass criterion changed.",
        "The evidence-core owner reported its owned evidence suite at 39 passed in 96 seconds and six CPU-saturation stress iterations returning zero; those are dated, scoped owner observations of the Round-13 candidate, not a fresh complete official evidence result, not receipt predicates and not stable documentation counts.",
        "The production receipts/evidence-core code is unchanged from Round 12: receipts remain scoped to the fresh owned process group only, with processGroupSupervised: true and processGroupScope, no processTreeSupervised, and no guarantee for descendants that leave with setsid or start_new_session.",
        "rootAnchorState is never_verified, anchored, verified_empty or revoked",
        "rootIdentityVerified, rootAnchorCaptured, rootUnverifiedReason (transientSnapshotOrFastExit or rootIdentityMismatchRevoked)",
        "verified anchored PGIDs are intentionally cleaned with killpg, including unsampled surviving same-group members after an observed detached leader exits, while only verified anchors authorize numeric-group targeting and unverified numeric PGIDs are never signalled; treeSnapshot.groups is candidate pre-signal inventory, not proof of verified anchors or signalling.",
        "Forced fallback signals only the live unreaped root’s individual PID and remains non-ok (root_group_unverified when gone and reaped are confirmed, otherwise termination_failed).",
        "transient first-sample or early-exit quiet same-root-group survivors can escape verification, and the bounded PGID-reuse TOCTOU window remains for both root and detached-leader anchors.",
        "Receipt cleanup failure still reports a dedicated nonzero outcome and preserves scratch beside a possibly live owned-group member.",
        "The hook-facing AskUserQuestion, task-result and native-recipient projections and their landed limits are unchanged.",
        "The Round-10 nested descriptor-only snapshots read once apply only to the nested structures actually consumed by the question projection; this is not a universal deep clone, and task arguments still pass nested blocked_by and write_scopes arrays by reference while shallow snapshots retain other nested references.",
        "Ordinary proven single-select exact-offered clicks and unambiguous Recommended-suffix restorations can mint; multi-select, duplicate offered labels, ambiguous or custom answers remain tagged/refused and cannot mint.",
        "Repeated-EOF patches remain refused as limited malformed_patch without file_path, never “repaired”; a valid single EOF anchor remains admitted.",
        "Native pwsh retains its strict closed foreground normalization and narrower sandbox whitelist without remote; legacy flat success remains pinned-worker native-bash-only.",
        "The D7/acceptance-stall, D8/validate-handoff, F04/F07 boundaries and worktree guard retain their earlier shadow/blocked/ineligible or external-limit statuses where recorded; no frozen verdict is upgraded.",
        "The matrix row keeps its actual enforce/proven mode, and its static eligible: true declaration is justified only when the final official emitted and audited Round-13 EV-RUNTIME-F01-ARMS receipt establishes schemaVersion 2, comparison.result: match, all 801 emitted predicates true, the full 27-arm matrix matched and binding to the exact frozen Round-13 source tree.",
        "Actual measured counts are only those in the final emitted and audited Round-13 receipts, never anticipated counts, a prior generation or a dated candidate observation.",
        "The deterministic evidence contract is unchanged at 68 owned receipts (63 fresh-equivalent and five fresh L8, with 67 matches and the one honest bounded divergence EV-L8-016, raw exit 1 untouched) plus seven additive boundary receipts, 75 total, zero schema errors, with both nested runtime receipts match only when the final Round-13 emission and audit establish measured values on the exact source.",
        "Round 13 changes only evidence-test fixture startup readiness and timing margins; it leaves the 27-arm/801-predicate F01 contract and 209-predicate D7 contract unchanged, adds no runtime arm and no dedicated task-result, native pwsh or interactive custom-answer arm.",
        "no fresh complete passing Round-13 runtime count is asserted and neither is official evidence.",
        "audit run final-round13- plus the first eight live source-fingerprint characters; it is never evidence, oracle or source truth.",
        "Dynamic tests derive the live fingerprint and read actual emitted receipts, never hardcode a prospective commit, fingerprint or artifact hash, and freshness failures are never suppressed.",
    ))
    assert "final official Round-12" not in plan_current and "final-round12-" not in plan_current

    r13_invalidation = "Round-13 test-only evidence-fixture startup-readiness robustness corrections with no product, receipts/runtime-production or behavior change"
    r12_invalidation = "Round-12 root-anchor verification, root_group_unverified fail-closed reporting and candidate-inventory corrections"
    r11_invalidation = "Round-11 identity-anchored runtime supervision and timeout live-root fallback corrections"
    r10_invalidation = "Round-10 descriptor-only nested AskUserQuestion input snapshots, strict raw-answer identity validation, owned process-group supervision scope and observed-descendant runtime cleanup corrections"
    eligibility = "Promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts."
    audit_limit = "The generic evidence audit validates receipt, schema, manifest, inventory, archive and closure structure only; it never reads gate-matrix.json or checks per-receipt gate coverage or promotion eligibility."
    gates_limit = "gates.py checks static parity/blocker consistency only, not measured evidence coverage."
    proof_phrase = "Current proof is the final official Round-13 EV-RUNTIME-F01-ARMS receipt only when emitted and audited on the exact frozen Round-13 source tree: schemaVersion 2, comparison.result: match, all 801 emitted predicates true and its full arm matrix of 27 unique arms matched pinned-hook expectations, bound to that source."
    no_arm_sentence = "Round 13 changes only owned evidence-test fixture startup readiness and timing margins; it adds no product or runtime-production behavior, no runtime predicate or arm, and leaves that 27-arm/801-predicate contract unchanged."
    check("README current", readme, (
        "Round-13 test-only evidence-fixture startup-readiness robustness corrections, with no product, receipts/runtime-production or behavior change, Round-12 explicit root-anchor verification state and truthful root_group_unverified reporting corrections, " + r11_invalidation + ", " + r10_invalidation,
        proof_phrase,
        "The Round-12 official, the Round-11 official, the Round-10 official, the Round-9 official, the Round-8 official, the Round-7 official, the Round-6 official, the Round-5 staged (never official), Round-4 official, Round-3 official, Round-2, Round-1 rc.3 and flat-only receipts are superseded historical evidence and cannot retain eligibility.",
        no_arm_sentence,
        "For the Round-13 test-only correction, the evidence-core owner reported the owned evidence suite at 39 passed in 96 seconds and six CPU-saturation stress iterations returning zero, as dated, scoped development observations only; neither those owner reports nor the earlier candidate observations are official evidence or receipt predicates.",
        "retained through Round-13, while leaving native/model-facing values untouched.",
        eligibility, audit_limit, gates_limit,
        "Audit success therefore says nothing about whether eligible: true is justified; missing, stale, unaudited or mismatching evidence supplies no current proof and cannot justify eligible: true, and stale evidence never rewrites live gate behavior.",
        "The matrix row keeps its actual enforced/proven mode. Its human-maintained static eligible: true declaration is justified only when the final official emitted and audited Round-13 EV-RUNTIME-F01-ARMS receipt establishes schemaVersion 2, comparison.result: match, all 801 emitted predicates true, its full arm matrix of 27 unique arms matched and binding to the exact frozen Round-13 source tree.",
        "The nested structures actually consumed by this projection are snapshotted descriptor-only and read once: questions, each question's optional options array and each option record, answers, each raw answer record and each optional raw selected array.",
        "Each raw answer must also be a strict plain record with an own nonempty string id; any malformed answer record, missing, blank, non-string, duplicate or unknown answer id fails the whole bundle closed to the raw {value}, never a partial mapping or fallback to the first duplicate.",
        "That scoped descriptor-only guarantee is not a universal deep clone of every tool argument or nested metadata; it applies only to these consumed AskUserQuestion structures.",
        "normalizeTaskArguments still passes nested blocked_by and write_scopes arrays by reference, and shallow snapshots retain other nested references.",
        "Process cleanup claims are scoped to what is actually owned or observed.",
        "a descendant that calls setsid or start_new_session leaves that owned group and is not observed or guaranteed killed by that receipt cleanup alone.",
        "Receipts disclose processGroupSupervised: true and processGroupScope for the fresh owned group only, with no broader processTreeSupervised claim.",
"A normal exit whose root was never verified or was revoked is non-ok root_group_unverified with groupGone: false even when observed residual targets disappear; a final probe failure is observation_failed.",
"Verified anchored PGIDs are intentionally cleaned with killpg, including a surviving same-group member after its observed detached leader exits even if that member was never sampled itself, because the kernel reserves the PGID while live members remain. Only verified anchors authorize that numeric-group targeting; unverified numeric PGIDs are never signalled as targets.",
        "A descendant that detaches and is orphaned wholly between samples can survive with status ok.",
"termination.treeSnapshot.groups is a candidate inventory of numeric groups from the pre-signal snapshot, not a list of verified anchors or proof that every entry was signalled.",
"A descendant that detaches and is orphaned wholly between samples can survive with status ok.",
"The same bounded kernel TOCTOU residual applies to both the anchored root group and observed detached-leader anchors. ps lstart is a textual one-second-granularity portable start marker, not pidfd or cgroup ownership.",
    ))

    check("DSH current", dsh, (
        "**Round-13 final evidence status.** Current official evidence is the final Round-13 evidence generation only when emitted and audited on the exact frozen Round-13 source tree.",
        "Round-13 test-only evidence-fixture startup-readiness robustness corrections, with no product, receipts/runtime-production or behavior change, changed the tracked source and, together with the landed corrections below, invalidated the Round-12 official generation and earlier bindings.",
        r12_invalidation + ", " + r11_invalidation + ", " + r10_invalidation,
        "Current proof is the final official Round-13 EV-RUNTIME-F01-ARMS receipt only when emitted and audited on the exact frozen Round-13 source tree: schemaVersion 2, comparison.result: match, all 801 emitted predicates true and its full arm matrix of 27 unique arms matched pinned-hook expectations, bound to that source. Missing, stale, unaudited or mismatching evidence supplies no current proof.",
        "The Round-12 official, the Round-11 official, the Round-10 official, the Round-9 official, Round-8 official, Round-7 official, Round-6 official, Round-5 staged (never official) and Round-4/older receipts are superseded historical evidence and cannot retain eligibility.",
        "Round-13 changes only owned evidence-test fixture startup readiness and timing margins, adding no product or runtime-production behavior change, runtime predicate or arm; the deterministic 27-arm/801-predicate contract is unchanged.",
        "For the Round-13 test-only correction, the evidence-core owner reported the owned evidence suite at 39 passed in 96 seconds and six CPU-saturation stress iterations returning zero, as dated, scoped development observations only; no fresh complete Round-13 passing count is claimed here and these owner reports are neither official evidence nor receipt predicates.",
        "Its human-maintained static eligible: true declaration is justified only when the final official emitted-and-audited Round-13 EV-RUNTIME-F01-ARMS schemaVersion 2 receipt establishes comparison.result: match, all emitted predicates true, the full 27-arm matrix matched pinned-hook expectations and binding to the exact frozen Round-13 source tree.",
        "The declaration is static governance metadata, never a dynamically computed result; stale evidence leaves it unjustified without rewriting it.",
        eligibility, audit_limit, gates_limit,
        "Audit success therefore says nothing about whether eligible: true is justified, and stale evidence never rewrites live gate behavior.",
        "The excluded claims sidecar is a supplementary Round-13 witness/provenance snapshot bound to the final official emitted-and-audited Round-13 generation when current, under plan revision 15 and audit run “final-round13-” plus the first eight hexadecimal characters of the current source fingerprint; it is never evidence, an oracle or a source of truth for the tracked matrices.",
        "**Round-5 hardening and process boundaries (scoped through Round 13).**",
        "Process cleanup claims are scoped to what is actually owned or observed.",
        "a descendant that calls setsid or start_new_session leaves that owned group and is not observed or guaranteed killed by that receipt cleanup alone.",
"A normal exit whose root was never verified or was revoked is non-ok root_group_unverified with groupGone:false even if observed residual targets disappear.",
"Verified anchored PGIDs are intentionally cleaned with killpg, including unsampled surviving same-group members after an observed detached leader exits; only verified anchors authorize numeric-group targeting and unverified numeric PGIDs are never signalled.",
        "Round-10 snapshots descriptor-only and reads once the nested structures actually consumed by this projection: questions, each question's optional options array and each option record, answers, each raw answer record and each optional raw selected array.",
"termination.treeSnapshot.groups is candidate pre-signal inventory, not verified anchors or proof of signalling.",
"Forced inactivity, hard-ceiling or output-limit fallback directly signals only the live unreaped root's individual PID; a forced run that never verifies root remains non-ok, root_group_unverified when gone and reaped is confirmed and otherwise termination_failed.",
"External limits remain, including transient first-sample or early-exit quiet same-root-group survivors and bounded PGID-reuse TOCTOU.",
        "The same bounded kernel TOCTOU residual applies to both the anchored root group and observed detached-leader anchors. ps lstart is a textual one-second-granularity portable start marker, not pidfd or cgroup ownership.",
        "A descendant that detaches and is orphaned wholly between samples can survive with status ok.",
        "The same bounded kernel TOCTOU residual applies to both the anchored root group and observed detached-leader anchors. ps lstart is a textual one-second-granularity portable start marker, not pidfd or cgroup ownership.",
    ))
    for stale in ("**Round-12 final evidence status.**", "final official Round-12 EV-", "final-round12-"):
        assert stale not in dsh

    matrix_root_rule = "Round-12 makes root-group verification explicit in runtime-witness termination diagnostics: root identity is captured only while proc.poll() is None from a successful snapshot with pid==pgid==root_pid and a ps-start; rootAnchorState is never_verified, anchored, verified_empty or revoked, rootIdentityVerified and rootAnchorCaptured report the condition, and rootUnverifiedReason is transientSnapshotOrFastExit or rootIdentityMismatchRevoked."
    matrix_gone = "A normal exit whose root was never verified or was revoked is non-ok root_group_unverified with groupGone:false even if observed residual targets disappear."
    matrix_anchor = "Verified anchored PGIDs are intentionally cleaned with killpg, including unsampled surviving same-group members after an observed detached leader exits; only verified anchors authorize numeric-group targeting and unverified numeric PGIDs are never signalled."
    matrix_inventory = "termination.treeSnapshot.groups is candidate pre-signal inventory, not verified anchors or proof of signalling."
    matrix_forced = "Forced inactivity, hard-ceiling or output-limit fallback directly signals only the live unreaped root's individual PID; a forced run that never verifies root remains non-ok, root_group_unverified when gone and reaped is confirmed and otherwise termination_failed."
    matrix_limits = "External limits remain, including transient first-sample or early-exit quiet same-root-group survivors and bounded PGID-reuse TOCTOU."
    proof_r13_tokens = "final official emitted-and-audited Round-13 receipt"
    check("merge witness", merge_w, (
        "The Round-13 runtime contract and promotion condition records the row's actual enforced/proven mode.",
        "Its human-maintained static eligible:true declaration is justified only when the final official runtime receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/runtime-witnesses/receipts/EV-RUNTIME-F01-ARMS.json is emitted and audited on the exact frozen Round-13 source tree: schemaVersion 2, comparison.result: match, all 801 emitted predicates true and its full arm matrix of 27 unique arms matched pinned-hook expectations, bound to that final source.",
        eligibility, audit_limit, gates_limit,
        "Audit success therefore says nothing about whether eligible:true is justified; missing, stale, unaudited or mismatching evidence supplies no current proof and cannot justify eligible:true, and stale evidence never rewrites live gate behavior.",
        r13_invalidation + ", " + r12_invalidation + ", " + r11_invalidation + ", " + r10_invalidation,
        "The Round-12 official generation, the Round-11 official generation, the Round-10 official generation, the Round-9 official generation, the Round-8 official generation, the Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official, Round-2 final, flat-only and Round-1 rc.3 receipts are superseded historical evidence and cannot retain eligibility.",
        matrix_root_rule, matrix_gone, matrix_anchor, matrix_inventory, matrix_forced, matrix_limits,
        "This guarantee is limited to those consumed AskUserQuestion structures; it is not a universal deep clone, and normalizeTaskArguments still passes nested blocked_by and write_scopes arrays by reference while its shallow snapshots retain other nested references.",
        "The row keeps its actual enforced/proven mode, and its human-maintained static eligible:true declaration is justified only when the final official emitted-and-audited Round-13 EV-RUNTIME-F01-ARMS receipt establishes that condition: schemaVersion 2, comparison.result: match, every emitted predicate true, the full arm matrix of 27 unique arms matched, and binding to the exact frozen Round-13 source tree.",
        "Runtime-witness arms use deterministic real pinned hooks through the real worker, not a live GitHub merge or an installed-host/model run.",
    ))
    assert "final official emitted-and-audited Round-12 EV-RUNTIME-F01-ARMS receipt establishes schemaVersion" not in merge_w
    assert "final official Round-12" not in merge_w
    check("merge side effects", merge_s, (
        "retire-after-merge lifecycle: pinned merge_guard_post retires the minted token to .consumed immediately after a confirmed successful guarded merge",
        r13_invalidation + ", " + r12_invalidation + ", " + r11_invalidation + ", " + r10_invalidation,
        "Only the final official emitted-and-audited Round-13 EV-RUNTIME-F01-ARMS receipt on the exact frozen Round-13 source tree with schemaVersion 2, comparison.result: match, all 801 emitted predicates true and all 27 unique arms matched and bound to that final source supplies current proof;",
        "Round-12 official, Round-11 official, Round-10 official, Round-9 official, Round-8 official, Round-7 official, Round-6 official, Round-5 staged (never official), Round-4 official, Round-3 official, Round-2 matched, flat-only and Round-1 rc.3 generations are superseded historical evidence and cannot retain eligibility.",
        "That promotion field is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts; the generic evidence audit validates receipt, schema, manifest, inventory, archive and closure structure only and never reads gate-matrix.json or checks per-receipt gate coverage or promotion eligibility, gates.py checks static parity/blocker consistency only, and stale evidence never rewrites live gate behavior.",
    ))

    check("worktree F07 boundary", worktree, (
        "Round-13 F07 adapter fail-closed boundary (conservative canonical recognizer with repeated-EOF refusal;",
        "The current boundary proof condition is the final official Round-13 real-worker boundary receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/receipts/EV-BOUND-F07.json emitted and audited on the exact frozen Round-13 source tree: schemaVersion 2, comparison.result: match, all 25 emitted predicates true and bound to that final source.",
        "A repeated EOF marker after a hunk is already EOF-anchored makes the whole patch malformed: the recognizer returns limited with reason malformed_patch, bounded targetCount and no file_path, never a second anchor or a guessed target.",
        "Real-oracle repeated-EOF agreement controls record that both the adapter recognizer and installed rc.4 parser reject plain, spaced and blank-line repeated-EOF forms, while valid single-EOF controls remain admitted.",
        r13_invalidation + ", " + r12_invalidation + ", " + r11_invalidation + ", " + r10_invalidation,
        "worktree_guard remains shadow, blocked and ineligible for its separate unproven hook-side promotion facts regardless of matching evidence.",
    ))
    assert "repeated-EOF repair" not in worktree and "repeated-EOF refusal" in worktree
    check("validate_handoff D08 boundary", d08_w, (
        "The current boundary proof condition is the final official Round-13 boundary receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/receipts/EV-BOUND-D08.json emitted and audited on the exact frozen Round-13 source tree: schemaVersion 2, comparison.result: match, all 11 emitted predicates true and bound to that final source, with its identical mirror boundaries/ext-d08.json regenerated from the same evidence.",
        r13_invalidation + ", " + r12_invalidation + ", " + r11_invalidation + ", " + r10_invalidation,
        "Only that final official emitted and audited Round-13 receipt bound to the exact frozen source proves the current boundary; it binds the external host limit and does not promote the gate. This external product-scope limit remains shadow, blocked and ineligible regardless of matching evidence.",
        "installed DSH provides no Claude-Code SubagentStop hook-control channel",
        "the adapter emits no runtime warning — the product-scope limit is documentation-level only.",
    ))
    check("validate_handoff D08 blocker", d08_b, (
        "P4 product-scope external limit: current boundary evidence is the final official Round-13 EV-BOUND-D08 (docs/review/dsh-parity-remediation-2026-12-17/evidence/receipts/EV-BOUND-D08.json, schemaVersion 2, comparison.result: match, all 11 emitted predicates true and bound to the exact frozen Round-13 source) only when emitted and audited on that source;",
        r13_invalidation + ", " + r12_invalidation + ", " + r11_invalidation + ", " + r10_invalidation,
    ))
    check("acceptance_stall_launcher runtime", d7_w, (
        "Current deterministic evidence is the final official Round-13 runtime receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/runtime-witnesses/receipts/EV-RUNTIME-D7-CALLS.json only when emitted and audited on the exact frozen Round-13 source tree: schemaVersion 2, comparison.result: match, all 209 emitted predicates true and bound to that final source;",
        r13_invalidation + ", " + r12_invalidation + ", " + r11_invalidation + ", " + r10_invalidation,
        "This gate stays shadow, parity blocked and ineligible even when the receipt matches, because the external host limit below is independent of evidence freshness.",
        "The final official emitted and audited Round-13 receipt meeting that condition confirms the real-bridge + pinned-launcher behavior on the exact frozen Round-13 source tree; it is never a live installed-host/model turn.",
    ))
    check("acceptance_stall_launcher F05", d7_f05, (
        "Current boundary evidence is the final official Round-13 boundary receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/receipts/EV-BOUND-F05.json for EXT-F05 only when emitted and audited on the exact frozen Round-13 source tree: schemaVersion 2, comparison.result: match, all 16 emitted predicates true and bound to that final source, with its identical mirror boundaries/ext-f05.json regenerated from the same evidence.",
        r13_invalidation + ", " + r12_invalidation + ", " + r11_invalidation + ", " + r10_invalidation,
        "the matching final emitted audited Round-13 runtime receipt separately proves calls 1–2 allowed and calls 3–4 pinned deny only.",
    ))
    check("D7 F05 blocker", d7_b0, (
        "P4 / EXT-F05 external host limit: current boundary evidence is the final official Round-13 EV-BOUND-F05 (docs/review/dsh-parity-remediation-2026-12-17/evidence/receipts/EV-BOUND-F05.json, schemaVersion 2, comparison.result: match, all 16 emitted predicates true and bound to the exact frozen Round-13 source) only when emitted and audited on that source;",
        r13_invalidation + ", " + r12_invalidation + ", " + r11_invalidation + ", " + r10_invalidation,
    ))
    check("D7 runtime blocker", d7_b1, (
        "Current deterministic runtime evidence is the final official Round-13 EV-RUNTIME-D7-CALLS only when emitted and audited on the exact frozen Round-13 source tree: schemaVersion 2, comparison.result: match, all 209 emitted predicates true and bound to that final source;",
        r13_invalidation + ", " + r12_invalidation + ", " + r11_invalidation + ", " + r10_invalidation,
        "Even a deterministic receipt cannot witness an installed live host/model turn actually ending after guidance, so the external host limit keeps the gate shadow, parity blocked and ineligible.",
    ))
    for label, field in (("merge witness", merge_w), ("worktree boundary", worktree), ("D8 witness", d08_w), ("D8 blocker", d08_b), ("D7 runtime", d7_w), ("D7 F05", d7_f05), ("D7 F05 blocker", d7_b0), ("D7 runtime blocker", d7_b1)):
        assert r13_invalidation in field, label
        assert "final official Round-12" not in field, label
        assert "final official Round-11" not in field, label
        assert "Round-12 official" in field, label

    check("claim veto", veto, (
        "Only the final official emitted-and-audited Round-13 EV-RUNTIME-F01-ARMS receipt on the exact frozen Round-13 source tree establishes the current condition: schemaVersion 2, comparison.result: match, all 801 emitted predicates true and its full arm matrix of 27 unique arms matched pinned-hook expectations, bound to that final source.",
        "Native pwsh foreground success, landed in Round 7 and retained through Round 13, follows the same strict closed descriptor-only contract and retires the pinned token; malformed, uncertain or disallowed results, including pwsh remote sandbox fields, remain wrapped and active, and the legacy synthetic flat fixture is native-bash-only.",
        "merge_guard_pre keeps its actual enforced/proven mode, and its human-maintained static eligible:true declaration is justified only when the final official emitted-and-audited Round-13 EV-RUNTIME-F01-ARMS receipt establishes schemaVersion 2, comparison.result: match, every emitted predicate true, the full 27-arm matrix matched and binding to the exact frozen Round-13 source tree.",
        eligibility, audit_limit, gates_limit,
        "Audit success therefore says nothing about whether eligible:true is justified; missing, stale, unaudited or mismatching evidence supplies no current proof and cannot justify eligible:true, and stale evidence never rewrites live gate behavior.",
        "Round-10 does not claim universal deep cloning, and normalizeTaskArguments passes nested blocked_by and write_scopes arrays by reference while shallow snapshots retain other nested references.",
        "Round-10 snapshots descriptor-only, once, every nested structure consumed by this projection: questions array, each question's optional options array and option records, answers array, each raw answer record and optional selected array.",
        r13_invalidation + ", " + r12_invalidation + ", " + r11_invalidation + ", " + r10_invalidation,
    ))
    check("claim turn block", turn, (
        "Current deterministic runtime evidence is the final official Round-13 EV-RUNTIME-D7-CALLS only when emitted and audited on the exact frozen Round-13 source tree: schemaVersion 2, comparison.result: match, all 209 emitted predicates true and bound to that final source;",
        "current boundary evidence is the final official Round-13 EV-BOUND-F05 only when emitted and audited on the exact frozen Round-13 source tree (schemaVersion 2, comparison.result: match, all 16 emitted predicates true and bound to that final source), and missing, stale or mismatching evidence leaves that limit in force.",
        r13_invalidation + ", " + r12_invalidation + ", " + r11_invalidation + ", " + r10_invalidation,
        "That gate stays shadow, parity blocked and ineligible; no installed live host/model turn-end claim is made, and deterministic guidance cannot remove the external host limit.",
    ))
    check("claim agent stop", stop, (
        "Current boundary evidence for the separate product-scope external limit is the final official Round-13 EV-BOUND-D08 only when emitted and audited on the exact frozen Round-13 source tree (docs/review/dsh-parity-remediation-2026-12-17/evidence/receipts/EV-BOUND-D08.json: schemaVersion 2, comparison.result: match, all 11 emitted predicates true and bound to that final source);",
        r13_invalidation + ", " + r12_invalidation + ", " + r11_invalidation + ", " + r10_invalidation,
        "This row claims only the event.agent.stop lifecycle emission; the validation surface is product-scope unsupported (docs/platforms/dsh.md, docs/platforms/unsupported.md), and the frozen verdict remains the scoped UNSUPPORTED_VERIFIED.",
    ))
    for label, field in (("claim veto", veto), ("claim turn", turn), ("claim stop", stop)):
        assert r13_invalidation in field, label
        assert "final official Round-12" not in field and "final official Round-11" not in field, label
        assert "Round-12 official" in field, label

    # Negative controls: overclaims and stale proof generations must be detectable.
    forbidden = ("verified by the evidence audit and tests", "checked by gates.py and verified by the evidence audit and tests", "verifies eligibility declarations against actual measured evidence", "declarative evidence-audit metadata", "processTreeSupervised: true", "repeated-EOF repair")
    for label, surface in (("plan", plan_current), ("README", readme), ("DSH", dsh), ("merge witness", merge_w), ("merge side effects", merge_s), ("claim veto", veto), ("claim turn", turn), ("claim stop", stop)):
        for bad in forbidden:
            assert bad not in surface, f"{label}: forbidden {bad!r}"
    assert plan_truth in plan_current
    mutated_plan_eligibility = plan_current.replace(plan_truth, "Promotion eligibility is verified by the evidence audit and tests.", 1)
    assert "verified by the evidence audit and tests" in mutated_plan_eligibility and plan_truth not in mutated_plan_eligibility
    for label, surface in (("README", readme), ("DSH", dsh), ("merge witness", merge_w), ("claim veto", veto)):
        assert eligibility in surface, label
        mutated = surface.replace(eligibility, "Promotion eligibility is verified by the evidence audit and tests.", 1)
        assert "verified by the evidence audit and tests" in mutated, label
        assert mutated.count(eligibility) == surface.count(eligibility) - 1, label
    audit_success = "Audit success therefore says nothing about whether eligible: true is justified"
    for label, surface in (("README", readme), ("DSH", dsh)):
        assert audit_success in surface, label
        mutated = surface.replace(audit_success, "Audit success verifies promotion eligibility", 1)
        assert "Audit success verifies promotion eligibility" in mutated and "verified by the evidence audit" not in surface, label
    assert no_arm_sentence in readme
    mutated_readme = readme.replace(no_arm_sentence, "Round 13 changes product runtime behavior and adds a runtime predicate and arm.", 1)
    assert no_arm_sentence not in mutated_readme and "changes product runtime behavior" in mutated_readme
    assert proof_phrase in readme
    stale_readme = readme.replace(proof_phrase, proof_phrase.replace("Round-13", "Round-12"), 1)
    assert proof_phrase not in stale_readme and "final official Round-12 EV-RUNTIME-F01-ARMS" in stale_readme
    assert "final official emitted-and-audited Round-13 EV-RUNTIME-F01-ARMS receipt establishes" in merge_w
    stale_merge = merge_w.replace("final official emitted-and-audited Round-13 EV-RUNTIME-F01-ARMS receipt establishes", "final official emitted-and-audited Round-12 EV-RUNTIME-F01-ARMS receipt establishes", 1)
    assert "final official emitted-and-audited Round-13 EV-RUNTIME-F01-ARMS receipt establishes" not in stale_merge
    d7_proof = "Current deterministic evidence is the final official Round-13 runtime receipt"
    assert d7_proof in d7_w
    stale_turn = d7_w.replace(d7_proof, d7_proof.replace("Round-13", "Round-12"), 1)
    assert d7_proof not in stale_turn and "final official Round-12 runtime receipt" in stale_turn
    assert "audit run final-round13-" in plan_current and "audit run name final-round13-" in dsh
    stale_sidecar = plan_current.replace("final-round13-", "final-round12-", 1)
    assert "final-round13-" not in stale_sidecar
    assert "test-only" in plan_current and "the owned test wrapper _timeout_starts_after_stubborn_stub_ready" in plan_current
    mutated_plan = plan_current.replace("The evidence-core owner reported its owned evidence suite at 39 passed in 96 seconds", "The evidence-core owner reported a fresh complete official evidence suite at 39 passed in 96 seconds", 1)
    assert "fresh complete official evidence suite" not in plan_current and "fresh complete official evidence suite" in mutated_plan
    # The historical Revision 14 §23 and earlier addenda keep their original Round-12 wording.
    historical = plan[:plan.index("## 24. Revision 15 Addendum")]
    assert "Only the final official Round-12 generation emitted and audited on the exact frozen Round-12 source tree supplied current proof under Revision 14" in historical
    assert "historical Revision 14 records Round-12 corrections" in historical or "Revision 14 was the controlling Round-12 truth reconciliation." in historical
