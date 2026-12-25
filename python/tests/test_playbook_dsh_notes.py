"""The generated DSH platform note carries the P4 lifecycle corrections (R4/R5/R6)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from pact_harness import paths
from pact_harness.playbook.compile import compile_playbook


def _normalise_for_negative_control(text: str) -> str:
    """Collapse reflowed whitespace and case for negative prose controls."""
    return re.sub(r"\s+", " ", text).strip().casefold()


def plugin_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    candidate = paths.resolve_plugin_root(env={}, harness_root=root)
    if candidate is None or not candidate.is_dir():
        pytest.skip("vendored submodule not checked out")
    return candidate


@pytest.fixture(scope="module")
def dsh_notes(pin) -> str:
    playbook = compile_playbook(
        plugin_root(), pact_version=pin.pact_version, commit=pin.commit
    )
    assert playbook.platform == "dsh"
    return playbook.platform_notes


def test_existing_note_contract_is_kept(dsh_notes: str) -> None:
    assert "ToolSearch does not exist" in dsh_notes
    assert "{arguments}" in dsh_notes
    # v4.9.9 (C3/D-15): the opening absolute-path bullet is qualified — the
    # injected plugin root is absolute, `{config_dir}` is resolved by the agent.
    assert (
        "Paths below built from the harness-injected plugin root are absolute and point at "
        "the PACT tree vendored for this installation" in dsh_notes
    )
    assert (
        "`{config_dir}` placeholders stay literal in compiled bodies and are resolved by you to "
        "the bridge's active PACT state root, as the `{config_dir}` bullet below states"
    ) in dsh_notes
    # Negative control: the withdrawn unqualified absolute-path claim.
    assert "Every path below is absolute" not in dsh_notes
    # v4.9.9 (D-10): upstream #1761 rewrote absent-file probes to
    # `Glob(pattern="./<name>", path=...)`, but DSH's native glob treats a
    # leading "./" literally and returns zero matches for an existing file.
    # The generated DSH notes carry the override; vendored text stays untouched.
    assert (
        "File-existence probes on DSH (PACT v4.9.9): probe files that may not exist with "
        "DSH-native glob using a path/cwd-relative pattern WITHOUT a leading \"./\" (e.g. "
        "`compact-summary.txt`, `docs/decision-logs/...`, `{project}/*/session-journal.jsonl`)"
    ) in dsh_notes
    assert (
        "The native glob treats a leading \"./\" literally and returns zero matches even when "
        "the file exists, so a \"./\"-prefixed zero-match is NEVER evidence of absence — "
        "re-probe with the bare pattern or list the directory"
    ) in dsh_notes
    assert (
        "Where upstream prose says `Glob(pattern=\"./X\")` or puts `./<name>` in `pattern`, "
        "this override means `pattern=\"X\"` with the same `path`"
    ) in dsh_notes
    assert (
        "On DSH Grep is `grep(pattern, path, include)`, which has no `output_mode` and returns "
        "matching lines rather than count headers"
    ) in dsh_notes
    assert (
        "where upstream asks for `Grep(output_mode=\"count\")`, count the returned matching "
        "lines for the anchored pattern (or use `rg -c` via Bash) — never report a missing "
        "count as zero matches by itself"
    ) in dsh_notes
    # The v4.9.9 probe override follows the `{config_dir}` bullet and precedes
    # the v4.9.5 sections, so both v4.9.9 DSH corrections read together without
    # weakening the state-root rule.
    assert (
        dsh_notes.index("`{config_dir}` on DSH (PACT v4.9.9)")
        < dsh_notes.index("File-existence probes on DSH (PACT v4.9.9)")
        < dsh_notes.index("Team contract (PACT v4.9.5)")
    )
    assert "`{config_dir}` is the bridge's active PACT state root" in dsh_notes
    # Negative controls: the notes must not carry upstream's unqualified
    # "Zero matches means absent" rule, must not restore a leading "./" as a
    # valid probe prefix, and must not present `output_mode` as available on
    # DSH's native grep.
    folded_notes = _normalise_for_negative_control(dsh_notes)
    withdrawn_claims = [
        "zero matches means absent",
        "a `./`-prefixed zero-match is evidence of absence",
        "`grep(pattern, path, include)` supports `output_mode`",
        "grep `output_mode` `count`",
    ]
    hits = [
        claim
        for claim in withdrawn_claims
        if _normalise_for_negative_control(claim) in folded_notes
    ]
    assert hits == [], f"generated DSH notes carry withdrawn probe claims: {hits}"


def test_stop_means_stop_agent_and_is_cooperative(dsh_notes: str) -> None:
    assert 'TaskStop("<name>") is stop_agent({agent: "<name>"})' in dsh_notes
    assert "cooperative" in dsh_notes
    assert "tombstone" in dsh_notes
    assert "persists until the session ends" in dsh_notes


def test_task_and_messaging_tools_are_host_native_with_no_fallback(dsh_notes: str) -> None:
    # Issue #68: the DSH adapter registers no task-board or messaging fallback,
    # so the generated notes must not claim this harness supplies one.
    for tool in (
        "team_task_create",
        "team_task_get",
        "team_task_list",
        "team_task_update",
        "send_message",
        "list_agents",
        "wait_agent",
    ):
        assert f"`{tool}`" in dsh_notes
    assert "are host-native DSH tools" in dsh_notes
    assert "This harness registers no fallback for them" in dsh_notes
    # F-03: the capture is the host-native registry view, not a claim about
    # every tool the model request receives (on 0.4.0-alpha.1, 70 request
    # tools were observed against 64 captured).
    assert "checks the host-native registry view captured for the lead" in dsh_notes
    assert "the agent-scoped `tools.getAll(agent)` capture" in dsh_notes
    assert "may not list every tool the model receives" in dsh_notes
    assert (
        "`pact doctor` reports that missing host tool by name and readiness is not granted"
    ) in dsh_notes
    # R02-F-04: doctor is an on-demand check run at or after session start.
    # The runtime never invokes it and no dispatch is gated on it; readiness
    # fails closed when the record does not prove an agent-scoped board.
    assert (
        "readiness is an on-demand check you run as `pact doctor` at or after session start"
    ) in dsh_notes
    assert (
        "nothing in the runtime invokes `pact doctor` or gates a dispatch on it" in dsh_notes
    )
    assert (
        "fails closed when the activation record is missing, unreadable or does not prove "
        "an agent-scoped board" in dsh_notes
    )
    # Negative controls: the withdrawn fallback claim and the withdrawn
    # overstatement that the captured view is the model's complete tool list.
    folded = _normalise_for_negative_control(dsh_notes)
    assert "supplied by this harness under the same names otherwise" not in folded
    assert "what the model actually sees" not in folded
    assert "the lead's own tool list" not in folded
    # Negative controls: readiness is never described as automatic or as a
    # precondition enforced by the runtime before dispatch.
    assert "`pact doctor` runs before every dispatch" not in folded
    assert "the runtime invokes `pact doctor` before dispatch" not in folded
    assert "readiness is enforced at dispatch" not in folded
    assert "an unreadable activation record is treated as ready" not in folded


def test_create_worktree_is_forbidden_and_skills_are_canonical(dsh_notes: str) -> None:
    assert "Do not use the host create_worktree tool" in dsh_notes
    assert "split the project slug" in dsh_notes
    assert "worktree-setup" in dsh_notes
    assert "worktree-cleanup" in dsh_notes


def test_compact_is_a_human_step(dsh_notes: str) -> None:
    assert "/compact is a human GUI command" in dsh_notes
    assert "cannot call the compaction service" in dsh_notes
    assert "/PACT:bootstrap" in dsh_notes


def test_bounded_wake_protocol_is_spelled_out(dsh_notes: str) -> None:
    assert "wait_agent({timeout_ms})" in dsh_notes
    assert "600000" in dsh_notes
    assert "list_agents" in dsh_notes
    assert "at most one redundant confirm" in dsh_notes
    assert "Never spin and never poll" in dsh_notes


def test_long_external_jobs_block_in_turn_or_pause_the_goal(dsh_notes: str) -> None:
    # The goal loop re-opens a round right after every turn and DSH has no idle
    # state, so "wait in silence" is not available here: the note must name the
    # cause, the blocking wait, and the pause-the-goal escape whose resume
    # signal is the completion notification.
    assert "Long external jobs under the goal loop" in dsh_notes
    assert "no idle state" in dsh_notes
    assert "no-op rounds" in dsh_notes
    assert "do not poll on a timer" in dsh_notes
    assert "job_output({job_id, wait: true})" in dsh_notes
    assert "bounded foreground watcher" in dsh_notes
    assert "ask the user to pause the goal" in dsh_notes
    assert "resume on the completion notification" in dsh_notes


def test_tmux_advice_is_corrected_for_dsh(dsh_notes: str) -> None:
    assert "--teammate-mode tmux" in dsh_notes
    assert "does not apply" in dsh_notes
    assert "in-process subagents" in dsh_notes

def test_lead_is_addressable_by_the_host_root_name(dsh_notes: str) -> None:
    # G-29: PACT prose and the vendor SessionStart sentence name `team-lead` (or
    # `main` in a cloud session); on DSH the addressable root is the host name
    # `lead`. The compiled note must say so, or a teammate following the documented
    # name cannot reach the lead.
    assert "The lead is addressable as `lead` on this host" in dsh_notes
    assert "(the root agent name)" in dsh_notes
    assert "`team-lead`/`main`" in dsh_notes
    assert "`{lead_address}`" in dsh_notes
    assert "a send to `team-lead` is refused" in dsh_notes
    assert "tell each teammate to send to `lead`" in dsh_notes


def test_plan_review_note_is_conditioned_on_host_plan_mode(dsh_notes: str) -> None:
    # S4 (P6 review): the host owns the plan review, but PACT cannot enter plan
    # mode (docs/plans/p6-plan-mode-control-feasibility.md: no enter tool is
    # registered), so the note must be conditional rather than an unconditional
    # "use the host plan surface".
    assert "while the host is in plan mode" in dsh_notes
    assert "The model cannot enter plan mode itself" in dsh_notes
    assert "never add a second plan-review ask" in dsh_notes


def test_auto_preset_coexistence_caveat_is_stated(dsh_notes: str) -> None:
    # S3 (P6 review; design section 7.1): the Auto-preset caveat is a required
    # generated note, not docs-only. It names the reviewer-before-PACT ordering,
    # the approval=never short-circuit, the unreachable reviewer ask branch and
    # the root run_code exemption.
    assert "Under the Auto preset" in dsh_notes
    assert "PACT's deny still wins over a reviewer allow" in dsh_notes
    assert "approval-policy `never` returns before the bridge" in dsh_notes
    assert "root run_code is exempted from the reviewer" in dsh_notes


def test_v495_team_config_path_is_derived_from_the_dsh_state_root(dsh_notes: str) -> None:
    """Documentation-snapshot guard for the compiled v4.9.5 DSH notes.

    This pins prose in the generated notes, not runtime behavior. The runtime
    state-root and export rules are witnessed by the Node adapter tests
    (forge_readiness.test.js, harvest_root.test.js), and hook-child env override
    by python/tests/test_runtime_env.py. The v4.9.9 (C3/D-15) `{config_dir}`
    authority bullet belongs to the same state-root contract and is pinned here
    too: extending this guard keeps the collected test count unchanged.
    """
    # The notes are static and inherited by teammates too, but hold no resolved
    # path or live roster; the lead carries those in every Task B description.
    assert "`<state-root>/teams/<team_name>/config.json`" in dsh_notes
    assert "`stateRoot` config that is present must be a non-empty string without `..` segments" in dsh_notes
    assert "empty, whitespace or non-string value throws" in dsh_notes
    assert "the bridge does not activate (there is no fallback)" in dsh_notes
    assert "Only an omitted or null `stateRoot` falls back to non-empty `PACT_HOME`" in dsh_notes
    assert "`$HOME/.pact`" in dsh_notes
    assert "exports that root as `CLAUDE_CONFIG_DIR` only in the host process when that variable is unset" in dsh_notes
    assert "leaves an operator-set value alone" in dsh_notes
    assert "hook children are always given the active state root instead" in dsh_notes
    assert "never assume the shell's `CLAUDE_CONFIG_DIR` equals it" in dsh_notes
    assert "never hardcode `~/.claude`" in dsh_notes
    assert "omit the `Team config: ...` sentence" in dsh_notes
    assert "never assume a fixed member list or count" in dsh_notes
    assert "`members[]` is a snapshot" in dsh_notes
    assert "generated platform notes are static" in dsh_notes
    assert "inherited as system prompt by your orchestrator persona and by spawned DSH teammates" in dsh_notes
    assert "they contain no resolved team-config path and no live roster" in dsh_notes
    assert "`Team config: <path>` line" in dsh_notes
    assert "`Your peers: ...` line from your live roster" in dsh_notes
    assert "task text (the Task B description)" in dsh_notes
    assert "keep the bootstrap secretary spawn's `Team config: <path>` substituted too" in dsh_notes
    # Negative controls: the withdrawn claims must not come back.
    assert "platform notes reach only your orchestrator persona" not in dsh_notes
    assert "teammates receive their persona body, not this note" not in dsh_notes
    assert "the `stateRoot` config when set" not in dsh_notes
    assert "`stateRoot` config when set" not in dsh_notes
    # v4.9.9 (C3/D-15): upstream #1765's shell recipe is superseded on DSH.
    # `{config_dir}` is the active state root, resolved from injected paths.
    assert (
        "`{config_dir}` on DSH (PACT v4.9.9): `{config_dir}` is the bridge's active PACT state "
        "root — the configured state root the bridge exports to the host as `CLAUDE_CONFIG_DIR` "
        "when the operator supplied none" in dsh_notes
    )
    assert (
        "Resolve it from the absolute paths the harness already injected into your playbook and "
        "session context, never from a shell expansion or `~`" in dsh_notes
    )
    assert (
        "On DSH `{session_dir}` is `<state-root>/pact-sessions/<project>/<session id>`, so "
        "upstream's first method still holds: dropping its last three path segments yields "
        "`{config_dir}`" in dsh_notes
    )
    assert (
        "Substitute that active state root for every literal `{config_dir}` placeholder in "
        "the compiled bodies below — the state paths `{config_dir}/teams/…`, "
        "`{config_dir}/tasks/…`, and `{config_dir}/pact-sessions/…` resolve under it" in dsh_notes
    )
    # CR-01 truth correction: the plugin root is separately injected and is
    # not a path under the state root; DSH's state root has no plugins dir.
    assert (
        "The plugin root is separate: it is the separately injected absolute path to the PACT "
        "tree vendored for this installation, not a path under the state root" in dsh_notes
    )
    assert "never derive the plugin root from `{config_dir}`" in dsh_notes
    assert "never assume a `plugins/…` directory exists under it" in dsh_notes
    # Negative control: the withdrawn claim that the vendored
    # `{config_dir}/plugins/…` convention resolves under the state root.
    assert "the vendored `{config_dir}/plugins/…` convention all resolve under it" not in dsh_notes
    assert "`{config_dir}/plugins/…`" not in dsh_notes
    assert (
        "Never run the upstream `echo \"${CLAUDE_CONFIG_DIR:-$HOME/.claude}\"` shell recipe to "
        "resolve `{config_dir}`, and never treat its output as authoritative" in dsh_notes
    )
    assert "an operator-provided shell `CLAUDE_CONFIG_DIR` may differ from the active state root" in dsh_notes
    assert "`$HOME/.claude` is not the DSH state root" in dsh_notes
    assert (
        "Where a vendored v4.9.9 command or persona body carries that literal recipe, this "
        "injected-path rule overrides upstream's shell recipe — the recipe never becomes the "
        "primary DSH instruction" in dsh_notes
    )
    # The new bullet sits ahead of the team contract so both state-root rules
    # read together; the three v4.9.5 headings still describe their sections.
    assert dsh_notes.index("`{config_dir}` on DSH (PACT v4.9.9)") < dsh_notes.index(
        "Team contract (PACT v4.9.5)"
    )
    # Negative controls: the shell recipe is named only to be forbidden. No
    # clause may present it, its printed path or `$HOME/.claude` as authority.
    folded = _normalise_for_negative_control(dsh_notes)
    recipe = 'echo "${claude_config_dir:-$home/.claude}"'
    starts = [match.start() for match in re.finditer(re.escape(recipe), folded)]
    assert len(starts) == 1, f"expected the superseded recipe once, found {len(starts)}"
    preface = folded[max(0, starts[0] - 40):starts[0]]
    assert "never run the upstream" in preface
    assert "never treat its output as authoritative" in folded
    assert "the recipe never becomes the primary dsh instruction" in folded
    withdrawn_commands = [
        "and use the path it prints",
        "read it with one `bash` call, `echo",
        "use the path `echo",
        "`$home/.claude` is the dsh state root,",
        "takes the value of `$claude_config_dir`",
    ]
    hits = [claim for claim in withdrawn_commands if claim in folded]
    assert hits == [], f"generated DSH notes teach the shell recipe as authority: {hits}"


def test_v495_boundary_drain_mirrored_inbox_is_only_a_witness(dsh_notes: str) -> None:
    """Documentation-snapshot guard for the compiled v4.9.5 DSH boundary note.

    G-70: the mirrored inbox is a static existence witness, never populated
    from native DSH messages. The marker string is unchanged; the note calls
    its reason a deliberate DSH-specific extension of the vendored template,
    not an enumerated vendored case. The behavioral witness lives in the Node
    team-mirror tests; this test pins the prose and the exact marker.
    """
    assert "`inboxes/<name>.json`" in dsh_notes
    assert "existence witnesses only" in dsh_notes
    assert "no bridge code ever populates them from DSH's native messages" in dsh_notes
    assert "treat the mirrored inbox as unavailable, never empty" in dsh_notes
    assert (
        "`boundary-drain: unavailable — mirrored inbox is an existence witness only, "
        "not populated from native DSH messages`"
    ) in dsh_notes
    assert "do not report `boundary-drain: inbox empty`" in dsh_notes
    assert "deliberate DSH-specific extension of the vendored `unavailable — <reason>` template" in dsh_notes
    assert "not one of the vendored enumeration's listed cases" in dsh_notes
    assert "(no team-config path, missing file, read error)" in dsh_notes
    assert "no hook parses boundary-drain" in dsh_notes
    assert "breaks no runtime parser" in dsh_notes
    assert "fail-safe" in dsh_notes
    assert "backstop" in dsh_notes
    assert "never mark directives reconciled from the stub" in dsh_notes
    # Negative control: the old claim that this is the enumerated vendored form.
    assert "That is the vendored `unavailable — <reason>` form" not in dsh_notes


def test_v495_peer_wait_alarm_timing_is_stated_honestly(dsh_notes: str) -> None:
    """Documentation-snapshot guard for the compiled v4.9.5 DSH alarm note.

    F3/G-71: the generated note states when the alarm arrives, that it does not
    arrive at the compaction instant, that vendored spawn-time session_init
    injects no peer roster on DSH, and that native DSH list_agents remains
    available — the lead's task-text line is a PACT dispatch convention, not
    the only roster channel. This test reads generated notes only; the live
    documentation guard lives in test_docs_claims.py. Negative controls are
    whitespace-normalized and casefolded; positive assertions above remain
    exact prose snapshots.
    """
    assert "`missed_wake_scan` hook surfaces a stale `awaiting_peer_response` wait" in dsh_notes
    assert "`UserPromptSubmit` and `SessionStart`" in dsh_notes
    assert "at its next prompt and at startup/resume" in dsh_notes
    assert "does not deliver hook directives at the compaction instant" in dsh_notes
    assert "PostCompact directives" in dsh_notes
    assert "`peer_inject` `SubagentStart` output are discarded" in dsh_notes
    assert "never promise a compaction-time alarm or roster refresh" in dsh_notes
    assert "PACT's vendored spawn-time `session_init` injects no peer roster on DSH" in dsh_notes
    assert "hook runs under the child session id" in dsh_notes
    assert "resolves no lead-derived mirrored team config" in dsh_notes
    assert "`SubagentStart` `peer_inject` output is discarded" in dsh_notes
    assert "DSH's native `list_agents` tool remains available to a teammate for peer discovery" in dsh_notes
    assert "it is not PACT roster delivery" in dsh_notes
    assert "PACT dispatch convention repeated in every Task B description" in dsh_notes
    assert "task-text `Your peers:` line from the live roster" in dsh_notes
    # Negative controls: withdrawn false claims must be absent even when
    # re-capitalized or rewrapped.
    folded_notes = _normalise_for_negative_control(dsh_notes)
    withdrawn_claims = [
        "a teammate's roster arrives through `session_init` at spawn",
        "only roster channel",
        "the lead's dispatch task-text `Your peers:` line from your live roster is the only",
    ]
    hits = [
        claim
        for claim in withdrawn_claims
        if _normalise_for_negative_control(claim) in folded_notes
    ]
    assert hits == [], f"generated DSH notes carry withdrawn v4.9.5 claims: {hits}"


def test_compiled_playbook_keeps_team_config_placeholder_and_publishes_v495_notes(pin) -> None:
    """Documentation-snapshot guard for the compiled JSON and bootstrap prompt.

    Compiled output publishes the three v4.9.5 notes in the JSON payload while
    the v4.9.5 template placeholder survives literally: DSH has no template
    engine, so substitution is the lead's manual step. The bootstrap assertion
    targets the actual secretary spawn prompt fragment, not the command's own
    placeholder instructions, so substituting a concrete path in the spawn
    prompt fails even though the instruction prose still names the placeholder.
    """
    playbook = compile_playbook(
        plugin_root(), pact_version=pin.pact_version, commit=pin.commit
    )
    notes = playbook.to_dict()["platform_notes"]
    assert "`{config_dir}` on DSH (PACT v4.9.9)" in notes
    assert "`{config_dir}` is the bridge's active PACT state root" in notes
    assert "Every path below is absolute" not in notes
    # v4.9.9 (D-10): the published JSON payload carries the DSH probe override,
    # and the bullet is scoped to DSH only — the native Claude Code compile has
    # no generated platform notes.
    assert "File-existence probes on DSH (PACT v4.9.9)" in notes
    assert "NEVER evidence of absence" in notes
    assert "which has no `output_mode`" in notes
    # CR-01 truth correction: the published payload states the separately
    # injected plugin root and drops the false `{config_dir}/plugins/…` claim.
    assert "The plugin root is separate:" in notes
    assert "`{config_dir}/plugins/…`" not in notes
    native = compile_playbook(
        plugin_root(),
        platform="claude-code",
        pact_version=pin.pact_version,
        commit=pin.commit,
    )
    assert native.platform_notes == ""
    assert "File-existence probes on DSH (PACT v4.9.9)" not in native.platform_notes
    assert "Team contract (PACT v4.9.5)" in notes
    assert "Boundary drain (PACT v4.9.5)" in notes
    assert "Peer-wait alarms (PACT v4.9.5)" in notes
    assert (
        "`boundary-drain: unavailable — mirrored inbox is an existence witness only, "
        "not populated from native DSH messages`"
    ) in notes
    bootstrap = next(
        command for command in playbook.commands if command.name == "pact-bootstrap"
    )
    spawn_lines = [line for line in bootstrap.body.splitlines() if 'Agent(name="secretary"' in line]
    assert len(spawn_lines) == 1
    spawn_line = spawn_lines[0]
    prompt_prefix = (
        'prompt="YOUR PACT ROLE: teammate (secretary).\\n\\n'
        "You are joining team {team_name}. Send messages for your lead to `{lead_address}`. "
        "Team config: {team_config_path}."
    )
    assert prompt_prefix in spawn_line
    assert "Team config: {team_config_path}." in spawn_line
    assert "Team config: /" not in spawn_line
    assert "Team config: ~" not in spawn_line
    assert "Team config: <" not in spawn_line
    assert "Team config: {" in spawn_line
