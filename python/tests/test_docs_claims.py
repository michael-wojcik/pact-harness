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
    """Round-12 truth: verified root anchors and fail-closed reporting; retained consent, eligibility and boundary truth."""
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

    assert plan.startswith("# DSH Behavioral Parity Remediation Plan (Revision 14)")
    assert "Revision 14 is the controlling Round-12 truth reconciliation" in plan
    assert "## 23. Revision 14 Addendum — Round-12 root-anchor verification, fail-closed reporting and candidate inventory" in plan
    assert "## 22. Revision 13 Addendum" in plan and "historical; superseded by Revision 14 §23" in plan
    assert "This historical Revision 13 section records the Round-11 runtime-supervision corrections" in plan
    plan_current = plan[plan.index("## 23. Revision 14 Addendum"):]

    eligibility = "Promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts."
    audit_limit = "The generic evidence audit validates receipt, schema, manifest, inventory, archive and closure structure only; it never reads gate-matrix.json or checks per-receipt gate coverage or promotion eligibility."
    gates_limit = "gates.py checks static parity/blocker consistency only, not measured evidence coverage."
    audit_success = "Audit success therefore says nothing about whether eligible: true is justified; missing, stale, unaudited or mismatching evidence supplies no current proof and cannot justify eligible: true, and stale evidence never rewrites live gate behavior."
    r12_invalidation = "Round-12 root-anchor verification, root_group_unverified fail-closed reporting and candidate-inventory corrections"
    r11_invalidation = "Round-11 identity-anchored runtime supervision and timeout live-root fallback corrections"
    r10_invalidation = "Round-10 descriptor-only nested AskUserQuestion input snapshots, strict raw-answer identity validation, owned process-group supervision scope and observed-descendant runtime cleanup corrections"

    plan_required = (
        "Round 12 lands tracked runtime-witness root-identity verification and fail-closed reporting corrections, including the root_group_unverified termination status and candidate-inventory clarification; it does not patch or replace the externally supplied installed 0.3.0-rc.4 host.",
        "receipt cleanup terminates and reaps the fresh owned group only and does not observe or guarantee descendants that leave it with setsid or start_new_session.",
        "Verified anchored PGIDs are intentionally cleaned with killpg, including unsampled surviving same-group members after their observed leader exits; only verified anchors authorize numeric-group targeting and unverified numeric PGIDs are never signalled as targets.",
        "termination.treeSnapshot.groups is candidate pre-signal inventory, not a list of verified anchors or proof every entry was signalled.",
        r12_invalidation + ", " + r11_invalidation + ", " + r10_invalidation,
        "The Round-11 official generation, Round-10 official generation, Round-9 official generation, Round-8 official generation, Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official and all earlier generations are superseded historical evidence and supply no current proof.",
        "Current proof is only the final official Round-12 generation emitted and audited on the exact frozen Round-12 source tree; missing, stale, unaudited or mismatching evidence supplies none.",
        "full 27-arm matrix matched pinned-hook expectations and binding to that exact frozen Round-12 source tree.",
        "The declaration is static governance metadata, never dynamically computed; stale evidence leaves it unjustified without rewriting it.",
        "Audit success therefore says nothing about whether eligible: true is justified; missing, stale, unaudited or mismatching evidence supplies no current proof and cannot justify eligible: true, and stale evidence never rewrites live gate behavior.",
        "Round-12 root-anchor corrections and retained Round-11 supervisor corrections add owned runtime-supervisor unit and real-worker-handshake witnesses only, no new runtime arm and no dedicated task-result, native pwsh or custom-answer interactive arm in that matrix.",
    )
    assert _missing(plan, plan_required) == []
    plan_truth = "F-TR-01 remains controlling governance truth: promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts; the generic evidence audit validates receipt, schema, manifest, inventory, archive and closure structure only and never reads gate-matrix.json or checks per-receipt gate coverage or promotion eligibility; gates.py checks static parity/blocker consistency only. Missing, stale, unaudited or mismatching evidence supplies no current proof and cannot justify eligible: true, and stale evidence never rewrites live gate behavior."
    assert plan_truth in plan_current

    plan_r12_required = (
        "Revision 14 is the controlling Round-12 truth reconciliation. Round 12 corrects tracked runtime-witness root-identity verification, termination status reporting and diagnostics plus owned runtime-supervision tests; it does not patch or replace the externally supplied installed 0.3.0-rc.4 host.",
        "Receipt cleanup is unchanged and scoped to the fresh owned process group only.",
        "The Round-11 official generation and all earlier generations are superseded historical evidence and cannot retain current eligibility.",
        "Only the final official Round-12 generation emitted and audited on the exact frozen Round-12 source tree supplies current proof. No prospective commit, fingerprint or mutable receipt hash is asserted here.",
        "Receipt commands run in a fresh owned process group, and cleanup terminates and reaps that owned group with bounded TERM then KILL and confirms its members are gone before scratch removal; a descendant that calls setsid or start_new_session leaves that owned group and is not observed or guaranteed killed by that receipt cleanup alone.",
        "Receipts disclose processGroupSupervised: true and processGroupScope for the fresh owned group only, with no broader processTreeSupervised claim.",
        "Root identity is recorded only from a successful snapshot while proc.poll() is None positively confirms the original unreaped Popen root is live and a row has pid==pgid==root_pid with a ps-start; a poll status or exception skips all new root, descendant and anchor discovery for that sample while retaining earlier verified identities, anchors and accounting.",
        "rootAnchorState: never_verified (rootAnchorCaptured: false, rootIdentityVerified: false), anchored and verified_empty (captured and not revoked, rootIdentityVerified: true, including a verified-empty clear on normal exit), and revoked (captured but a visible root leader identity mismatch, rootIdentityVerified: false).",
        "rootUnverifiedReason is transientSnapshotOrFastExit when never captured and rootIdentityMismatchRevoked when revoked; any residual observationError is preserved.",
        "A normal exit whose root was never verified or was revoked is non-ok root_group_unverified with groupGone: false even when observed residual targets disappear; a final probe failure is observation_failed.",
        "Each observed detached group leader with pid==pgid, excluding our own and root groups, anchors its numeric PGID to that leader's ps-start; an observed non-leader member contributes only its exact pid+start identity, never blanket PGID ownership.",
        "Every snapshot revalidates an anchor: a visible leader PID with a different start revokes it immediately, a successful complete snapshot with no live member clears it so a known later reuse is not targeted, and PGID expansion occurs only under an anchor that still matches identity evidence. Numeric membership alone never grants ownership or adds a target.",
        "Verified anchored PGIDs are intentionally cleaned with killpg, including a surviving same-group member after its observed detached leader exits even if that member was never sampled itself, because the kernel reserves the PGID while live members remain.",
        "Only verified anchors authorize that numeric-group targeting; unverified numeric PGIDs are never signalled as targets.",
        "termination.treeSnapshot.groups is a candidate inventory of numeric groups from the pre-signal snapshot, not a list of verified anchors or proof that every entry was signalled.",
        "During forced termination for inactivity, hard ceiling or output limit overflow only, while proc.poll() is still None and the root anchor was not visibly mismatched/revoked, the supervisor directly signals the live owned root's individual PID when verified targets are unavailable or omit it.",
        "That PID is this supervisor's own unreaped child and cannot yet have been reused; this fallback never signals a numeric PGID.",
        "It is not used after root exit or reap, when poll returns a status or raises, after visible mismatch or revocation, or during normal-exit residual cleanup.",
        "A forced run whose probes never verify the root remains non-ok with groupGone false even if the direct individual signal killed and reaped the owned root: it reports root_group_unverified when disappearance and reaping are confirmed, or termination_failed when probes cannot confirm them.",
        "A normal exit that never established a live root anchor, or whose anchor was revoked, sends no PID fallback and no numeric PGID signal.",
        "An early exit or transient first-sample probe failure can leave a quiet same-root-group survivor unreported; the non-ok root_group_unverified status is fail-closed reporting, not proof of cleanup.",
        "Diagnostics include termination.rootIdentityVerified, termination.rootAnchorCaptured, termination.rootAnchorState, termination.rootUnverifiedReason, termination.descendantObservation, termination.residualObservedTargets and termination.observationError.",
        "This is not universal containment or absolute PID/PGID-reuse immunity. Three explicit limits remain.",
        "A descendant that detaches and is orphaned wholly between samples can survive with status ok.",
        "An early exit or transient first-sample failure before root capture can leave a quiet same-root-group survivor, reported non-ok root_group_unverified rather than as verified cleanup or a containment proof.",
        "The same bounded kernel TOCTOU residual applies to both the anchored root group and observed detached-leader anchors. ps lstart is a textual one-second-granularity portable start marker, not pidfd or cgroup ownership.",
        "The supervisor still resets inactivity only on actual captured forward progress (stdout/stderr, including structured PACT_RUNTIME_PROGRESS lines), enforces a fixed absolute hard ceiling, preserves raw partial stdout plus a progress/watchdog diagnostic on timeout, and confines scratch to the canonical /tmp root while rejecting a false root-mutation claim.",
        "including the four added Round-12 tests bringing that module to 43 tests",
        "The excluded claims sidecar is only a supplementary witness/provenance snapshot, never evidence, an oracle or truth; when rebound after explicit authorization it names Round 12 under plan revision 14 with audit run final-round12- plus the first eight characters of the live source fingerprint.",
        "Live-fingerprint tests remain dynamic and fail closed on stale binding; no freshness check is suppressed. Frozen verdicts and oracle hashes remain unchanged and unupgraded.",
    )
    assert _missing(plan_current, plan_r12_required) == []
    assert "without claiming a fresh pass result" not in plan_current or "no fresh complete Round-12 passing count is claimed here" in plan_current
    assert "no fresh complete Round-12 passing count is claimed here and neither observation is official evidence or eligibility." in plan_current
    assert "Final official Round-11" not in plan_current and "final-round11-" not in plan_current

    readme_required = (
        "Round-12 explicit root-anchor verification state and truthful root_group_unverified reporting corrections, " + r11_invalidation + ", " + r10_invalidation,
        "Current proof is the final official Round-12 EV-RUNTIME-F01-ARMS receipt only when emitted and audited on the exact frozen Round-12 source tree: schemaVersion 2, comparison.result: match, all 801 emitted predicates true and its full arm matrix of 27 unique arms matched pinned-hook expectations, bound to that source. Missing, stale, unaudited or mismatching evidence supplies no current proof.",
        "The Round-11 official, the Round-10 official, the Round-9 official, the Round-8 official, the Round-7 official, the Round-6 official, the Round-5 staged (never official), Round-4 official, Round-3 official, Round-2, Round-1 rc.3 and flat-only receipts are superseded historical evidence and cannot retain eligibility.",
        "Round-12 explicit root-anchor verification state and truthful root_group_unverified reporting corrections and retained Round-11 identity-anchored runtime ownership corrections have owned runtime-supervisor unit and real-worker-handshake witnesses",
        "Together they add no dedicated task-result/pwsh/custom-answer arm and no new runtime-witness F01 arm to that measured 27-arm/801-predicate list.",
        "the runtime-witness owner previously reported the Round-11 owned runtime test module at 39 passed in 36.66 seconds with one third-party warning; the Round-12 candidate source adds four owned runtime-supervisor tests, collected as 43 in that module, without claiming a fresh pass result.",
        "Those dated, scoped owner observations are neither official evidence nor receipt predicates.",
        eligibility, audit_limit, gates_limit, audit_success,
        "The matrix row keeps its actual enforced/proven mode. Its human-maintained static eligible: true declaration is justified only when the final official emitted and audited Round-12 EV-RUNTIME-F01-ARMS receipt establishes schemaVersion 2, comparison.result: match, all 801 emitted predicates true, its full arm matrix of 27 unique arms matched and binding to the exact frozen Round-12 source tree.",
        "Round-9 added two hook-facing projections, retained through Round-12, while leaving native/model-facing values untouched.",
        "The nested structures actually consumed by this projection are snapshotted descriptor-only and read once: questions, each question's optional options array and each option record, answers, each raw answer record and each optional raw selected array.",
        "Each raw answer must also be a strict plain record with an own nonempty string id; any malformed answer record, missing, blank, non-string, duplicate or unknown answer id fails the whole bundle closed to the raw {value}, never a partial mapping or fallback to the first duplicate.",
        "That scoped descriptor-only guarantee is not a universal deep clone of every tool argument or nested metadata; it applies only to these consumed AskUserQuestion structures.",
        "normalizeTaskArguments still passes nested blocked_by and write_scopes arrays by reference, and shallow snapshots retain other nested references.",
        "Process cleanup claims are scoped to what is actually owned or observed.",
        "a descendant that calls setsid or start_new_session leaves that owned group and is not observed or guaranteed killed by that receipt cleanup alone.",
        "Receipts disclose processGroupSupervised: true and processGroupScope for the fresh owned group only, with no broader processTreeSupervised claim.",
        "Root identity is recorded only from a successful snapshot while proc.poll() is None positively confirms the original unreaped Popen root is live and a row has pid==pgid==root_pid with a ps-start",
        "The structured diagnostics distinguish rootAnchorState: never_verified (rootAnchorCaptured: false, rootIdentityVerified: false), anchored and verified_empty (captured and not revoked, rootIdentityVerified: true, including a verified-empty clear on normal exit), and revoked (captured but a visible root leader identity mismatch, rootIdentityVerified: false).",
        "rootUnverifiedReason is transientSnapshotOrFastExit when never captured and rootIdentityMismatchRevoked when revoked; any residual observationError is preserved.",
        "A normal exit whose root was never verified or was revoked is non-ok root_group_unverified with groupGone: false even when observed residual targets disappear; a final probe failure is observation_failed.",
        "Verified anchored PGIDs are intentionally cleaned with killpg, including a surviving same-group member after its observed detached leader exits even if that member was never sampled itself, because the kernel reserves the PGID while live members remain.",
        "Only verified anchors authorize that numeric-group targeting; unverified numeric PGIDs are never signalled as targets.",
        "termination.treeSnapshot.groups is a candidate inventory of numeric groups from the pre-signal snapshot, not a list of verified anchors or proof that every entry was signalled.",
        "During forced termination for inactivity, hard ceiling or output limit overflow only, while proc.poll() is still None and the root anchor was not visibly mismatched/revoked, the supervisor directly signals the live owned root's individual PID when verified targets are unavailable or omit it.",
        "It is not used after root exit or reap, when poll returns a status or raises, after visible mismatch or revocation, or during normal-exit residual cleanup.",
        "A forced run whose probes never verify the root remains non-ok with groupGone false even if the direct individual signal killed and reaped the owned root: it reports root_group_unverified when disappearance and reaping are confirmed, or termination_failed when probes cannot confirm them.",
        "An early exit or transient first-sample probe failure can leave a quiet same-root-group survivor unreported; the non-ok root_group_unverified status is fail-closed reporting, not proof of cleanup.",
        "Diagnostics include termination.rootIdentityVerified, termination.rootAnchorCaptured, termination.rootAnchorState, termination.rootUnverifiedReason, termination.descendantObservation, termination.residualObservedTargets and termination.observationError.",
        "This is not universal containment or absolute PID/PGID-reuse immunity. Three explicit limits remain.",
        "Also, if a verified group becomes completely empty and its numeric PGID is recycled to an unrelated group whose visible leader also exits entirely between snapshots, only unrelated surviving same-PGID members remain visible; with portable ps/lstart and killpg they are indistinguishable from our unsampled same-group members and may be attributed to the anchored group or signalled by group until a successful snapshot observes an empty group or a differing leader.",
        "The same bounded kernel TOCTOU residual applies to both the anchored root group and observed detached-leader anchors. ps lstart is a textual one-second-granularity portable start marker, not pidfd or cgroup ownership.",
    )
    assert _missing(readme, readme_required) == []

    dsh_required = (
        "**Round-12 final evidence status.** Current official evidence is the final Round-12 evidence generation only when emitted and audited on the exact frozen Round-12 source tree. The installed DSH host was externally re-baselined from rc.3 to rc.4 during verification without a patch from this worktree.",
        r12_invalidation + ", " + r11_invalidation + ", " + r10_invalidation,
        "The Round-11 official, the Round-10 official, the Round-9 official, the Round-8 official, the Round-7 official, the Round-6 official, the Round-5 staged (never official), the Round-4 official and older receipts, manifests, audits, dispositions, provenance and sidecar bindings are superseded historical evidence and cannot retain current eligibility.",
        "Round-12 root-anchor verification and fail-closed reporting corrections and retained Round-11 identity-anchored supervision and timeout live-root fallback corrections have owned runtime-supervisor unit and real-worker-handshake witnesses",
        "none adds a dedicated task-result/pwsh/custom-answer arm or a runtime-witness arm.",
        "the runtime-witness owner reported the Round-11 owned runtime test module at 39 passed in 36.66s with one third-party warning, while the Round-12 candidate adds four owned runtime-supervision tests for 43 in that module; no fresh complete Round-12 passing count is claimed here and neither observation is official evidence.",
        "Actual measured results are only those in the final emitted and audited Round-12 receipts, never anticipated counts or Round-10 or earlier values.",
        "Its human-maintained static eligible: true declaration is justified only when the final official emitted-and-audited Round-12 EV-RUNTIME-F01-ARMS schemaVersion 2 receipt establishes comparison.result: match, all emitted predicates true, the full 27-arm matrix matched pinned-hook expectations and binding to the exact frozen Round-12 source tree.",
        "The declaration is static governance metadata, never a dynamically computed result; stale evidence leaves it unjustified without rewriting it.",
        eligibility, audit_limit, gates_limit,
        "The excluded claims sidecar is a supplementary Round-12 witness/provenance snapshot bound to the final official emitted-and-audited Round-12 generation when current, under plan revision 14 and audit run “final-round12-” plus the first eight hexadecimal characters of the current source fingerprint; it is never evidence, an oracle or a source of truth for the tracked matrices.",
        "**Round-5 hardening and process boundaries (scoped through Round 12).**",
        "Process cleanup claims are scoped to what is actually owned or observed.",
        "Receipts disclose processGroupSupervised: true and processGroupScope for the fresh owned group only, with no broader processTreeSupervised claim.",
        "Root identity is recorded only from a successful snapshot while proc.poll() is None positively confirms the original unreaped Popen root is live and a row has pid==pgid==root_pid with a ps-start; a poll status or exception skips all new root, descendant and anchor discovery for that sample while retaining earlier verified identities, anchors and accounting.",
        "The structured diagnostics distinguish rootAnchorState: never_verified (rootAnchorCaptured: false, rootIdentityVerified: false), anchored and verified_empty (captured and not revoked, rootIdentityVerified: true, including a verified-empty clear on normal exit), and revoked (captured but a visible root leader identity mismatch, rootIdentityVerified: false).",
        "rootUnverifiedReason is transientSnapshotOrFastExit when never captured and rootIdentityMismatchRevoked when revoked; any residual observationError is preserved.",
        "A normal exit whose root was never verified or was revoked is non-ok root_group_unverified with groupGone: false even when observed residual targets disappear; a final probe failure is observation_failed.",
        "Verified anchored PGIDs are intentionally cleaned with killpg, including a surviving same-group member after its observed detached leader exits even if that member was never sampled itself, because the kernel reserves the PGID while live members remain.",
        "Only verified anchors authorize that numeric-group targeting; unverified numeric PGIDs are never signalled as targets.",
        "termination.treeSnapshot.groups is a candidate inventory of numeric groups from the pre-signal snapshot, not a list of verified anchors or proof that every entry was signalled.",
        "During forced termination for inactivity, hard ceiling or output limit overflow only, while proc.poll() is still None and the root anchor was not visibly mismatched/revoked, the supervisor directly signals the live owned root's individual PID when verified targets are unavailable or omit it.",
        "That PID is this supervisor's own unreaped child and cannot yet have been reused; this fallback never signals a numeric PGID.",
        "A forced run whose probes never verify the root remains non-ok with groupGone false even if the direct individual signal killed and reaped the owned root: it reports root_group_unverified when disappearance and reaping are confirmed, or termination_failed when probes cannot confirm them.",
        "An early exit or transient first-sample probe failure can leave a quiet same-root-group survivor unreported; the non-ok root_group_unverified status is fail-closed reporting, not proof of cleanup.",
        "Diagnostics include termination.rootIdentityVerified, termination.rootAnchorCaptured, termination.rootAnchorState, termination.rootUnverifiedReason, termination.descendantObservation, termination.residualObservedTargets and termination.observationError.",
        "This is not universal containment or absolute PID/PGID-reuse immunity. Three explicit limits remain.",
        "The same bounded kernel TOCTOU residual applies to both the anchored root group and observed detached-leader anchors. ps lstart is a textual one-second-granularity portable start marker, not pidfd or cgroup ownership.",
        "Round-10 snapshots descriptor-only and reads once the nested structures actually consumed by this projection: questions, each question's optional options array and each option record, answers, each raw answer record and each optional raw selected array.",
    )
    assert _missing(dsh, dsh_required) == []
    assert "**Round-11 final evidence status.**" not in dsh
    assert "final official Round-11 EV-" not in dsh

    matrix_root_rule = "Round-12 makes root-group verification explicit in runtime-witness termination diagnostics: root identity is captured only while proc.poll() is None from a successful snapshot with pid==pgid==root_pid and a ps-start; rootAnchorState is never_verified, anchored, verified_empty or revoked, rootIdentityVerified and rootAnchorCaptured report the condition, and rootUnverifiedReason is transientSnapshotOrFastExit or rootIdentityMismatchRevoked."
    matrix_gone = "A normal exit whose root was never verified or was revoked is non-ok root_group_unverified with groupGone:false even if observed residual targets disappear."
    matrix_anchor = "Verified anchored PGIDs are intentionally cleaned with killpg, including unsampled surviving same-group members after an observed detached leader exits; only verified anchors authorize numeric-group targeting and unverified numeric PGIDs are never signalled."
    matrix_inventory = "termination.treeSnapshot.groups is candidate pre-signal inventory, not verified anchors or proof of signalling."
    matrix_forced = "Forced inactivity, hard-ceiling or output-limit fallback directly signals only the live unreaped root's individual PID; a forced run that never verifies root remains non-ok, root_group_unverified when gone and reaped is confirmed and otherwise termination_failed."
    matrix_limits = "External limits remain, including transient first-sample or early-exit quiet same-root-group survivors and bounded PGID-reuse TOCTOU."
    merge_w_required = (
        "The Round-12 runtime contract and promotion condition records the row's actual enforced/proven mode.",
        "Its human-maintained static eligible:true declaration is justified only when the final official runtime receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/runtime-witnesses/receipts/EV-RUNTIME-F01-ARMS.json is emitted and audited on the exact frozen Round-12 source tree: schemaVersion 2, comparison.result: match, all 801 emitted predicates true and its full arm matrix of 27 unique arms matched pinned-hook expectations, bound to that final source.",
        eligibility, audit_limit, gates_limit,
        "Audit success therefore says nothing about whether eligible:true is justified; missing, stale, unaudited or mismatching evidence supplies no current proof and cannot justify eligible:true, and stale evidence never rewrites live gate behavior.",
        matrix_root_rule, matrix_gone, matrix_anchor, matrix_inventory, matrix_forced, matrix_limits,
        r12_invalidation + ", " + r11_invalidation + ", " + r10_invalidation + ", Round-9 task lifecycle result/recipient projection corrections, whole-bundle AskUserQuestion duplicate/malformed identity fail-closed handling and global offered-label collision boundary, and Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 parser, native pwsh normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch, and Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts.",
        "The Round-11 official generation, the Round-10 official generation, the Round-9 official generation, the Round-8 official generation, the Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official, Round-2 final, flat-only and Round-1 rc.3 receipts are superseded historical evidence and cannot retain eligibility.",
        "The row keeps its actual enforced/proven mode, and its human-maintained static eligible:true declaration is justified only when the final official emitted-and-audited Round-12 EV-RUNTIME-F01-ARMS receipt establishes that condition: schemaVersion 2, comparison.result: match, every emitted predicate true, the full arm matrix of 27 unique arms matched, and binding to the exact frozen Round-12 source tree.",
        "The declaration is static governance metadata, never a dynamically computed result; stale evidence leaves it unjustified without rewriting it.",
        "Runtime-witness arms use deterministic real pinned hooks through the real worker, not a live GitHub merge or an installed-host/model run.",
        "The nested structures actually consumed by this projection are snapshotted descriptor-only and read once: the questions array, each question's optional options array and each option record, the answers array, each raw answer record and each optional raw selected array.",
    )
    assert _missing(merge_w, merge_w_required) == []

    merge_s_required = (
        "retire-after-merge lifecycle:",
        "Native pwsh is accepted only through the same strict descriptor-only closed foreground-success contract and projects to that flat shape, so an affirmative pwsh success retires the token; its sandbox whitelist is narrower and excludes remote, unknown keys and mistyped optionals",
        "Round-12 root-anchor verification, root_group_unverified fail-closed reporting and candidate-inventory corrections, " + r11_invalidation + ", " + r10_invalidation + ", Round-9 task lifecycle result/recipient projection corrections, whole-bundle AskUserQuestion duplicate/malformed identity fail-closed handling and global offered-label collision boundary, and Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 parser, native pwsh normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch, and Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts.",
        "Only the final official emitted-and-audited Round-12 EV-RUNTIME-F01-ARMS receipt on the exact frozen Round-12 source tree with schemaVersion 2, comparison.result: match, all 801 emitted predicates true and all 27 unique arms matched and bound to that final source supplies current proof; missing, stale, unaudited or mismatching evidence supplies no current proof and cannot support eligible:true.",
        "Round-11 official, Round-10 official, Round-9 official, Round-8 official, Round-7 official, Round-6 official, Round-5 staged (never official), Round-4 official, Round-3 official, Round-2 matched, flat-only and Round-1 rc.3 generations are superseded historical evidence and cannot retain eligibility.",
        "The row keeps its actual enforced/proven mode; its human-maintained static eligible:true declaration is justified only when the final official emitted-and-audited Round-12 receipt establishes schemaVersion 2, comparison.result: match, every emitted predicate true, the full 27-arm matrix matched and exact-source binding.",
        "Promotion eligibility is not dynamically computed and stale evidence does not rewrite the stored static declaration.",
        "That promotion field is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts; the generic evidence audit validates receipt, schema, manifest, inventory, archive and closure structure only and never reads gate-matrix.json or checks per-receipt gate coverage or promotion eligibility, gates.py checks static parity/blocker consistency only, and stale evidence never rewrites live gate behavior.",
        "the model-facing result stays untouched.",
        "These are real pinned-hook and real pinned-worker test facts, not live UI claims.",
    )
    assert _missing(merge_s, merge_s_required) == []

    token_rules_by_surface = {
        "merge witness": (
            "The nested structures actually consumed by this projection are snapshotted descriptor-only and read once: the questions array, each question's optional options array and each option record, the answers array, each raw answer record and each optional raw selected array.",
            "Each raw answer must also be a strict plain record with an own nonempty string id; any malformed answer record, malformed, missing, blank or non-string answer id, duplicate answer id, or unknown answer id fails the whole bundle closed to the raw {value}, never a partial mapping or fallback to the first duplicate.",
            "This guarantee is limited to those consumed AskUserQuestion structures; it is not a universal deep clone, and normalizeTaskArguments still passes nested blocked_by and write_scopes arrays by reference while its shallow snapshots retain other nested references.",
            "An ordinary proven single-select click on an exact offered label, or unambiguous Recommended restoration to the original offered label, can mint, and a successful guarded Bash merge consumes the token; multi-select, duplicate-label, ambiguous or custom-bearing answers cannot mint.",
            "These are real pinned-hook and pinned-worker test facts, not live UI claims.",
        ),
        "merge side effects": (
            "Whole-bundle identity preflight fails closed on any malformed, nonplain or empty question identity or any duplicate id or duplicate exact question text, returning raw with no mint or consumption; Round-10 also requires each raw answer record to be strict plain with an own nonempty string id",
            "AskUserQuestion ordinary proven single-select click on an exact offered label, or unambiguous installed Recommended-suffix restoration to the offered label, can mint and a successful guarded Bash merge consumes it.",
            "tagged outputs never equal any offered label and cannot mint or consume; the model-facing result stays untouched.",
            "These are real pinned-hook and real pinned-worker test facts, not live UI claims.",
        ),
        "veto honestLimit": (
            "Round-10 snapshots descriptor-only, once, every nested structure consumed by this projection: questions array, each question's optional options array and option records, answers array, each raw answer record and optional selected array.",
            "Each raw answer must be a strict plain record with an own nonempty string id; any malformed answer record, missing, blank, non-string, duplicate or unknown answer id fails the whole bundle closed to raw {value}, with no partial mapping, mint or consumption.",
            "This scoped guarantee is not a universal deep clone; normalizeTaskArguments still passes nested blocked_by and write_scopes arrays by reference and shallow snapshots retain other nested references.",
            "that ordinary click can mint and a successful guarded Bash merge consumes it.",
            "tagged outputs never equal an offered label and such answers cannot mint or consume.",
            "These are real pinned-hook and pinned-worker test facts, not live UI claims.",
        ),
    }
    for label, text in (("merge witness", merge_w), ("merge side effects", merge_s), ("veto honestLimit", veto)):
        assert _missing(text, token_rules_by_surface[label]) == [], label

    assert "Round-12 F07 adapter fail-closed boundary (conservative canonical recognizer with repeated-EOF refusal; installed-ASAR differential coverage is test-only; the final official Round-12 boundary receipt is the only current receipt proof), not pinned hook-side multi-file tracking" in worktree
    for phrase in (
        "repeated-EOF refusal",
        "returns limited with reason malformed_patch, bounded targetCount and no file_path, never a second anchor or a guessed target.",
        "Real-oracle repeated-EOF agreement controls record that both the adapter recognizer and installed rc.4 parser reject plain, spaced and blank-line repeated-EOF forms, while valid single-EOF controls remain admitted.",
        "This proves adapter fail-closed behavior only on controlled synthetic tool.pre events, not a live installed-host invocation or filesystem edit, and worktree_guard remains shadow, blocked and ineligible for its separate unproven hook-side promotion facts regardless of matching evidence.",
    ):
        assert _missing(worktree, (phrase,)) == [], phrase
    assert "The Round-11 official generation, the Round-10 official generation" in worktree
    assert "final official Round-11 EV-BOUND-F07" not in worktree and "repeated-EOF repair" not in worktree

    assert d08_w.startswith("The current boundary proof condition is the final official Round-12 boundary receipt")
    assert "emitted and audited on the exact frozen Round-12 source tree: schemaVersion 2, comparison.result: match, all 11 emitted predicates true and bound to that final source, with its identical mirror boundaries/ext-d08.json regenerated from the same evidence." in d08_w
    assert "Missing, stale, unaudited or mismatching evidence proves no current boundary." in d08_w
    assert "This external product-scope limit remains shadow, blocked and ineligible regardless of matching evidence." in d08_w
    assert d08_b.startswith("P4 product-scope external limit: current boundary evidence is the final official Round-12 EV-BOUND-D08")
    assert "this external limit remains ineligible regardless." in d08_b
    assert "frozen verdict remains scoped UNSUPPORTED_VERIFIED" in d08_b
    for label, text in (("D8 witness", d08_w), ("D8 blockedBy", d08_b)):
        assert r12_invalidation in text and "the Round-11 official generation, the Round-10 official generation" in text, label
        assert "final official Round-11" not in text, label

    assert d7_w.startswith("Current deterministic evidence is the final official Round-12 runtime receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/runtime-witnesses/receipts/EV-RUNTIME-D7-CALLS.json only when emitted and audited on the exact frozen Round-12 source tree: schemaVersion 2, comparison.result: match, all 209 emitted predicates true and bound to that final source; missing, stale, unaudited or mismatching evidence supplies no current proof.")
    assert "This gate stays shadow, parity blocked and ineligible even when the receipt matches, because the external host limit below is independent of evidence freshness." in d7_w
    assert "calls 1–2 return next (allowed warm-up); calls 3–4 pinned deny without turn_stop in envelope v1; calls 5–6 pinned deny plus validated envelope v2 with exactly one turn_stop" in d7_w
    assert "The final official emitted and audited Round-12 receipt meeting that condition confirms the real-bridge + pinned-launcher behavior on the exact frozen Round-12 source tree; it is never a live installed-host/model turn." in d7_w
    assert d7_f05.startswith("Current boundary evidence is the final official Round-12 boundary receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/receipts/EV-BOUND-F05.json for EXT-F05 only when emitted and audited on the exact frozen Round-12 source tree: schemaVersion 2, comparison.result: match, all 16 emitted predicates true and bound to that final source, with its identical mirror boundaries/ext-f05.json regenerated from the same evidence.")
    assert "there is no graceful forced turn-end channel from a denied pre-execute." in d7_f05
    assert "this is an honest diagnostic, not host-managed graceful turn end." in d7_f05
    assert d7_b0.startswith("P4 / EXT-F05 external host limit: current boundary evidence is the final official Round-12 EV-BOUND-F05")
    assert "this external limit remains ineligible regardless." in d7_b0
    assert d7_b1.startswith("Current deterministic runtime evidence is the final official Round-12 EV-RUNTIME-D7-CALLS only when emitted and audited on the exact frozen Round-12 source tree: schemaVersion 2, comparison.result: match, all 209 emitted predicates true and bound to that final source; missing, stale, unaudited or mismatching evidence supplies no current proof.")
    assert "Even a deterministic receipt cannot witness an installed live host/model turn actually ending after guidance, so the external host limit keeps the gate shadow, parity blocked and ineligible." in d7_b1
    for label, text in (("D7 witness", d7_w), ("D7 blockedBy", d7_b1)):
        assert r12_invalidation in text and "the Round-11 official generation, the Round-10 official generation" in text, label
    for label, text in (("D7 witness", d7_w), ("F05 witness", d7_f05), ("F05 blockedBy", d7_b0), ("D7 blockedBy", d7_b1)):
        assert "final official Round-11" not in text and "final-round11-" not in text, label
        assert r12_invalidation in text and r11_invalidation in text, label

    veto_required = (
        "The figure '2 of 14' was the position at the dated 2026-12-02 profile capture (14 gate/policy rows then), not a present-tense count: the current matrix has 15 rows (13 gates + 2 policies) and records each row's own mode, parity and promotion eligibility.",
        "Only the final official emitted-and-audited Round-12 EV-RUNTIME-F01-ARMS receipt on the exact frozen Round-12 source tree establishes the current condition: schemaVersion 2, comparison.result: match, all 801 emitted predicates true and its full arm matrix of 27 unique arms matched pinned-hook expectations, bound to that final source.",
        eligibility, audit_limit, gates_limit,
        matrix_root_rule, matrix_gone, matrix_anchor, matrix_inventory, matrix_forced, matrix_limits,
        "Round-10 does not claim universal deep cloning",
        "Round-10 does not claim universal deep cloning, and normalizeTaskArguments passes nested blocked_by and write_scopes arrays by reference while shallow snapshots retain other nested references.",
        "Round-10 snapshots descriptor-only, once, every nested structure consumed by this projection: questions array, each question's optional options array and option records, answers array, each raw answer record and optional selected array.",
        "Native pwsh foreground success, landed in Round 7 and retained through Round 12, follows the same strict closed descriptor-only contract and retires the pinned token; malformed, uncertain or disallowed results, including pwsh remote sandbox fields, remain wrapped and active, and the legacy synthetic flat fixture is native-bash-only.",
        r12_invalidation + ", " + r11_invalidation + ", " + r10_invalidation + ", Round-9 task lifecycle result/recipient projection corrections, whole-bundle AskUserQuestion duplicate/malformed identity fail-closed handling and global offered-label collision boundary, and Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 parser, native pwsh normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch, and Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts",
        "the Round-11 official generation, the Round-10 official generation, the Round-9 official generation, the Round-8 official generation, the Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official, Round-2 final, flat-only and Round-1 rc.3 receipts are superseded historical evidence and cannot retain eligibility.",
        "merge_guard_pre keeps its actual enforced/proven mode, and its human-maintained static eligible:true declaration is justified only when the final official emitted-and-audited Round-12 EV-RUNTIME-F01-ARMS receipt establishes schemaVersion 2, comparison.result: match, every emitted predicate true, the full 27-arm matrix matched and binding to the exact frozen Round-12 source tree.",
        "It is static governance metadata, not a dynamically computed result, and stale evidence leaves it unjustified without rewriting it; missing, stale, unaudited or mismatching evidence, any schema, predicate or missing-arm mismatch supplies no current proof and cannot support or justify eligible:true.",
    )
    assert _missing(veto, veto_required) == []

    assert turn.startswith("validate_handoff cannot enforce on DSH (no control channel at 'subagent/end'); block feedback is text, not a turn-level veto for every path.")
    for phrase in (
        "authored stop_reason validation accepts up to 2000 Unicode code points in both runtimes",
        "up to 1952 code points unchanged and longer reasons cut to 1952 plus the marker at exactly 2000 code points without splitting astral characters",
        "A matching deterministic receipt cannot witness a live installed host/model turn actually ending after guidance; that external host limit keeps the gate shadow, blocked and ineligible regardless.",
        "The EXT-F05 external limit remains closed_documented_external_limit; current boundary evidence is the final official Round-12 EV-BOUND-F05 only when emitted and audited on the exact frozen Round-12 source tree (schemaVersion 2, comparison.result: match, all 16 emitted predicates true and bound to that final source), and missing, stale or mismatching evidence leaves that limit in force.",
        r12_invalidation + ", " + r11_invalidation + ", " + r10_invalidation,
        "the Round-11 official generation, the Round-10 official generation, the Round-9 official generation, the Round-8 official generation, the Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official, Round-2 final and Round-1 rc.3 receipts are superseded historical evidence and cannot retain eligibility.",
        "That gate stays shadow, parity blocked and ineligible; no installed live host/model turn-end claim is made, and deterministic guidance cannot remove the external host limit.",
    ):
        assert _missing(turn, (phrase,)) == [], phrase
    assert "final official Round-11" not in turn and "final-round11-" not in turn

    assert stop.startswith("DSH has no SubagentStop control channel; subagent/end discards transcript, last_assistant_message, background_tasks and stop_hook_active before validate_handoff.")
    for phrase in (
        "Current boundary evidence for the separate product-scope external limit is the final official Round-12 EV-BOUND-D08 only when emitted and audited on the exact frozen Round-12 source tree (docs/review/dsh-parity-remediation-2026-12-17/evidence/receipts/EV-BOUND-D08.json: schemaVersion 2, comparison.result: match, all 11 emitted predicates true and bound to that final source); missing, stale, unaudited or mismatching evidence supplies no current boundary and this external limit persists regardless; it stays shadow, blocked and ineligible and is not promoted by evidence.",
        r12_invalidation + ", " + r11_invalidation + ", " + r10_invalidation,
        "the Round-11 official generation, the Round-10 official generation, the Round-9 official generation, the Round-8 official generation, the Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official, Round-2 final and Round-1 rc.3 boundary receipts are superseded historical evidence and cannot retain eligibility.",
        "This row claims only the event.agent.stop lifecycle emission; the validation surface is product-scope unsupported (docs/platforms/dsh.md, docs/platforms/unsupported.md), and the frozen verdict remains the scoped UNSUPPORTED_VERIFIED.",
    ):
        assert _missing(stop, (phrase,)) == [], phrase
    assert "final official Round-11" not in stop and "final-round11-" not in stop

    # Negative controls: static eligibility cannot be misdescribed as enforced or verified by the audit, and each R12 scope guarantee is load-bearing.
    assert plan_truth in plan_current
    for label, text in (("README", readme), ("DSH page", dsh), ("merge witness", merge_w), ("veto", veto)):
        assert eligibility in text, label
        assert audit_limit in text, label
        assert "rolled back by evidence" not in text and "verified by the evidence audit and tests" not in text, label
    overclaims = ("verified by the evidence audit and tests", "verified by the audit and tests", "checked by gates.py and verified by the evidence audit and tests", "verifies eligibility declarations against actual measured evidence", "declarative evidence-audit")
    for label, text in (("plan", plan_current), ("README", readme), ("DSH page", dsh), ("merge witness", merge_w), ("veto", veto)):
        for overclaim in overclaims:
            assert overclaim not in text, (label, overclaim)
    assert _missing(plan_current.replace("human-maintained static declaration", "verified by the evidence audit and tests"), (plan_truth,)) == [plan_truth]
    assert _missing(readme.replace("bound by owned governance docs and tests rather than enforced or verified by audit_receipts", "verified by the audit and tests"), (eligibility,)) == [eligibility]
    assert _missing(merge_w.replace("it never reads gate-matrix.json or checks per-receipt gate coverage or promotion eligibility", "it verifies eligibility declarations against actual measured evidence"), (audit_limit,)) == [audit_limit]
    assert _missing(veto.replace("never reads gate-matrix.json or checks per-receipt gate coverage or promotion eligibility", "reads gate-matrix.json and verifies eligibility"), (audit_limit,)) == [audit_limit]
    assert _missing(plan_current.replace("A normal exit whose root was never verified or was revoked is non-ok root_group_unverified with groupGone: false", "A normal exit whose root was never verified is ok with groupGone: true"), ("A normal exit whose root was never verified or was revoked is non-ok root_group_unverified with groupGone: false",)) == ["A normal exit whose root was never verified or was revoked is non-ok root_group_unverified with groupGone: false"]
    assert _missing(readme.replace("unverified numeric PGIDs are never signalled as targets", "all numeric PGIDs are signalled as targets"), ("unverified numeric PGIDs are never signalled as targets",)) == ["unverified numeric PGIDs are never signalled as targets"]
    assert _missing(merge_s.replace("the model-facing result stays untouched", "the model-facing result is also rewritten"), ("the model-facing result stays untouched",)) == ["the model-facing result stays untouched"]
    assert _missing(dsh.replace("not a list of verified anchors or proof that every entry was signalled", "a list of verified anchors and proof every entry was signalled"), ("not a list of verified anchors or proof that every entry was signalled",)) == ["not a list of verified anchors or proof that every entry was signalled"]
    assert _missing(worktree.replace("bounded targetCount and no file_path", "repaired target"), ("bounded targetCount and no file_path",)) == ["bounded targetCount and no file_path"]

    # Historical provenance is retained only as superseded; current surfaces do not advertise Round-11 proofs or unqualified containment.
    for label, text in (("README", readme), ("DSH page", dsh), ("merge witness", merge_w), ("merge side effects", merge_s), ("veto", veto), ("turn", turn), ("stop", stop)):
        assert "final-round11-" not in text, label
        assert "repeated-EOF repair" not in text, label
        assert "processTreeSupervised: true" not in text, label
        assert "guarantees absolute PID/PGID-reuse immunity" not in text, label
    for label, text in (("README", readme), ("DSH page", dsh), ("merge witness", merge_w), ("merge side effects", merge_s), ("veto", veto), ("turn", turn), ("stop", stop)):
        assert "final official Round-11" not in text, label
        assert "Timeout cleanup only" not in text, label
        assert "stale mismatched start identities and unrelated groups are not signalled" not in text, label
    assert "rolls eligibility back" not in plan_current and "rolls eligibility back" not in readme and "rolls eligibility back" not in dsh
