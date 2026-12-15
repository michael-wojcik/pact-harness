"""The generated DSH platform note carries the P4 lifecycle corrections (R4/R5/R6)."""

from __future__ import annotations

from pathlib import Path

import pytest

from pact_harness import paths
from pact_harness.playbook.compile import compile_playbook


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


def test_stop_means_stop_agent_and_is_cooperative(dsh_notes: str) -> None:
    assert 'TaskStop("<name>") is stop_agent({agent: "<name>"})' in dsh_notes
    assert "cooperative" in dsh_notes
    assert "tombstone" in dsh_notes
    assert "persists until the session ends" in dsh_notes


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
    # v4.9.5 prose references `{team_config_path}`; the lead-only platform note
    # tells the orchestrator how to derive and substitute it, without assuming
    # a fixed roster or a ~/.claude default.
    assert "`<state-root>/teams/<team_name>/config.json`" in dsh_notes
    assert "`stateRoot` config when set" in dsh_notes
    assert "non-empty `PACT_HOME`" in dsh_notes
    assert "`$HOME/.pact`" in dsh_notes
    assert "exports it as `CLAUDE_CONFIG_DIR` when that variable is unset" in dsh_notes
    assert "leaves an operator-set value alone" in dsh_notes
    assert "never hardcode `~/.claude`" in dsh_notes
    assert "omit the `Team config: ...` sentence" in dsh_notes
    assert "never assume a fixed member list or count" in dsh_notes
    assert "`members[]` is a snapshot" in dsh_notes
    assert "platform notes reach only your orchestrator persona" in dsh_notes
    assert "teammates receive their persona body, not this note" in dsh_notes
    assert "`Team config: <path>` line" in dsh_notes
    assert "`Your peers: ...` line from your live roster" in dsh_notes
    assert "task text (the Task B description)" in dsh_notes
    assert (
        "keep the bootstrap secretary spawn's `Team config: <path>` substituted too"
        in dsh_notes
    )


def test_v495_boundary_drain_mirrored_inbox_is_only_a_witness(dsh_notes: str) -> None:
    # G-70: the mirrored inbox is a static existence witness, never populated
    # from native DSH messages; the note declares the vendored fail-safe form
    # and forbids reporting the readable stub as an empty drain.
    assert "`inboxes/<name>.json`" in dsh_notes
    assert "existence witnesses only" in dsh_notes
    assert "no bridge code ever populates them from DSH's native messages" in dsh_notes
    assert "treat the mirrored inbox as unavailable, never empty" in dsh_notes
    assert (
        "`boundary-drain: unavailable — mirrored inbox is an existence witness only, "
        "not populated from native DSH messages`"
    ) in dsh_notes
    assert "do not report `boundary-drain: inbox empty`" in dsh_notes
    assert "`unavailable — <reason>` form" in dsh_notes
    assert "fail-safe" in dsh_notes
    assert "backstop" in dsh_notes
    assert "never mark directives reconciled from the stub" in dsh_notes


def test_v495_peer_wait_alarm_timing_is_stated_honestly(dsh_notes: str) -> None:
    # F3/G-71: the vendored missed_wake_scan alarm reaches the lead at the next
    # prompt or at startup/resume, not at the compaction instant. On DSH a
    # teammate's spawn-time session_init runs under the child session id and
    # injects no peer roster, so the lead's dispatch task text is the only channel.
    assert "`missed_wake_scan` hook surfaces a stale `awaiting_peer_response` wait" in dsh_notes
    assert "`UserPromptSubmit` and `SessionStart`" in dsh_notes
    assert "at its next prompt and at startup/resume" in dsh_notes
    assert "does not deliver hook directives at the compaction instant" in dsh_notes
    assert "PostCompact directives" in dsh_notes
    assert "`peer_inject` `SubagentStart` output are discarded" in dsh_notes
    assert "never promise a compaction-time alarm or roster refresh" in dsh_notes
    assert "does not arrive through spawn-time `session_init` on DSH" in dsh_notes
    assert "hook runs under the child session id" in dsh_notes
    assert "resolves no lead-derived mirrored team config" in dsh_notes
    assert "only roster channel" in dsh_notes
    assert "must be repeated in every Task B description" in dsh_notes
    assert "task-text `Your peers:` line" in dsh_notes
    # Negative control: the false pre-F3 roster claim must be absent.
    assert "a teammate's roster arrives through `session_init` at spawn" not in dsh_notes
    # F4: the active DSH doc also carries the corrected roster contract, and
    # only once. The pre-F3 bullet's first line survived a botched F3 patch as
    # an orphan above the corrected bullet; pin both the single heading and
    # the absence of that truncated remnant.
    root = paths.find_harness_root()
    assert root is not None
    dsh_doc = (root / "docs" / "platforms" / "dsh.md").read_text(encoding="utf-8")
    doc_lines = dsh_doc.splitlines()
    alarm_bullets = [
        line for line in doc_lines if line.startswith("- **Peer-wait alarm timing")
    ]
    assert len(alarm_bullets) == 1
    assert alarm_bullets[0].startswith(
        "- **Peer-wait alarm timing and teammate roster (G-71).**"
    )
    orphan = (
        "- **Peer-wait alarm timing (G-71).** The vendored `missed_wake_scan` hook runs"
    )
    assert not any(line.startswith(orphan) for line in doc_lines)
    normalized_doc = " ".join(dsh_doc.split())
    assert "does not arrive through spawn-time `session_init` on DSH" in normalized_doc
    assert "resolves no lead-derived mirrored team config" in normalized_doc
    assert "only roster channel" in normalized_doc


def test_compiled_playbook_keeps_team_config_placeholder_and_publishes_v495_notes(pin) -> None:
    # Compiled output publishes the three v4.9.5 notes in the JSON payload while
    # the v4.9.5 template placeholder survives literally: DSH has no template
    # engine, so substitution is the lead's manual step.
    playbook = compile_playbook(
        plugin_root(), pact_version=pin.pact_version, commit=pin.commit
    )
    notes = playbook.to_dict()["platform_notes"]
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
    assert "Team config: {team_config_path}." in bootstrap.body
    assert "Team config: /" not in bootstrap.body
    assert "Team config: ~" not in bootstrap.body
    assert "Team config: <" not in bootstrap.body
    assert "Team config: {" in bootstrap.body
