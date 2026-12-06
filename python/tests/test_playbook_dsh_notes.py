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
