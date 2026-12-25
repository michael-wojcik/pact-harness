"""Evidence-ledger binding: the P7 released record plus the P8 current-tree tier.

Two tiers, deliberately separate. Tier 1 binds the v0.9.0 released record
(docs/review/p7-evidence-ledger.md, CHANGELOG.md and the v0.9.0 roadmap rows)
to the P7 delivered tuple; it is immutable and never re-measures the current
tree. Tier 2 measures the current tree (the P8 collected pin) so a test this
slice adds is re-pinned in the same commit instead of rewriting a released
document. The split is frozen in docs/architecture/p8-residual-closeout.md
section 3.2.

W-DOCS-3 (G-55): bind the P7 evidence ledger to the artifacts it claims.

The P6 review's "Unproven" section was a prose list of class-C debts and nothing
read it: a row could lose its artifact, its date or its status and every test
would stay green. Two review rounds shaped the binding:

* round 1 showed substring checks accept "NOT CLOSED" and a swapped run id/headSha;
* round 2 showed a row's artifact cell could be replaced by an unrelated existing
  file+date while the test only asserted GLOBAL files existed.

This module therefore binds, per U-row (U1-U7):

* one EXACT status cell - a legitimate re-word is a deliberate test edit;
* the row's own artifact tokens, its identity date tokens, and the row's allowed
  path set - a path that is not one of the row's artifacts is a finding even when
  the file exists, and a missing one is a phantom;
* per-rule problem prefixes so a bite test asserts WHICH rule fired, not merely
  that something failed;
* every file-like repo-relative artifact path named by a U-row exists (a dotted
  final segment or an explicit trailing-slash directory path; ./ forms, any
  top-level prefix and bare root files included). Extensionless tokens and `../`
  traversal are not treated as artifact paths;
* the re-pinned baselines agree across the ledger, the P6 test report and the P6
  integration review; the ledger and CHANGELOG carry the measured delivered tuple
  (pre-slice 821 / +K collected / collected / passed / 1 skipped / release line
  v0.9.0, never a commit sha); the U2 sha256 appears exactly once and the catalog keeps
  `exit_plan_mode` at `availability: packaged` (a recorded decision, no flip).

The capture artifact is machine-local and is rewritten on every activation: this
module never reads it, only the literal identity recorded in the ledger.
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

from pact_harness import paths

LEDGER = "docs/review/p7-evidence-ledger.md"
P8_LEDGER = "docs/review/p8-evidence-ledger.md"
CAPTURE_RECORD = "docs/review/p7-catalog-capture.md"
P6_TEST_REPORT = "docs/review/p6-test-report.md"
P6_INTEGRATION_REVIEW = "docs/review/p6-integration-review.md"
CATALOG = "adapters/dsh/lib/tool-catalog.json"
HOST_LANE_SCRIPT = "tools/p6-host-lane.sh"
HOST_LANE_DESIGN = "docs/architecture/p6-design.md"
WITNESS_BINDINGS = "docs/conformance/witness-bindings.json"
CLAIM_EVALUATOR = "python/src/pact_harness/conformance/claims.py"
CLAIM_TESTS = "python/tests/test_claim_matrix.py"

CAPTURE_SHA256 = (
    "ba90840d17e100b7fecd48891317ede5326eb732880bdc2e687f8f864debdc65"
)
CAPTURE_ACTIVATED_AT = "2026-12-08T18:20:06.708Z"

#: Tier 1 -- the P7 released record, immutable. The v0.9.0 delivered tuple: the
#: pre-slice pin, the slice's own test delta, the measured final count and the
#: release line. A commit sha is deliberately absent: the tree measured is the
#: commit PLUS that change set, so a pre-commit sha would be stale by
#: construction. A later drift is a deliberate edit here and in the pages,
#: never a silent pass. These literals are never re-measured against the
#: current tree; the current-tree pin is tier 2 below.
P7_DELIVERED_PRE_SLICE_BASELINE = 821
P7_DELIVERED_SLICE_DELTA = 45  # 866 - 821, pinned after collecting the final tree
P7_DELIVERED_COLLECTED = 866  # collected by default at the measured tree (one env-gated skip)
P7_DELIVERED_PASSED = 865  # default run; the skip is the opt-in live-journal leg
P7_DELIVERED_SKIPPED = 1
P7_DELIVERED_RELEASE_LINE = "v0.9.0"

#: Tier 2 -- the current tree. P8_PRE_SLICE_BASELINE is the P7 delivered
#: collected count as a frozen literal; P8_COLLECTED is the current-tree pin and
#: moves in every commit that adds or removes a collected test, so no commit
#: leaves a stale pin. The skip registry and its derived counts land with G-64.
#:
#: The v0.10.0 DELIVERED record is historical and must not move with later work:
#: its numbers are frozen, while P8_COLLECTED is the current-tree pin. Conflating
#: the two would rewrite a released evidence record on every post-release test
#: edit.
P8_PRE_SLICE_BASELINE = 866
P8_DELIVERED_COLLECTED = 914
P8_DELIVERED_PASSED = 913
P8_DELIVERED_SKIPPED = 1
P8_DELIVERED_TEST_DELTA = P8_DELIVERED_COLLECTED - P8_PRE_SLICE_BASELINE
P8_COLLECTED = 2441  # freshly re-measured after remediation cycle 1 added 29 readiness/recapture tests on the v0.12.2 standalone DSH fix branch (the declared skip inventory is unchanged): pytest --collect-only -q python/tests -p no:cacheprovider reported 2441 tests collected

#: G-64: one counted default-firing skip (the opt-in live-store leg). The
#: registry is resolved against the tree by the tests below; the counted set is
#: exactly the skips that fire on the pinned default environment.
@dataclass(frozen=True, slots=True)
class SkipEntry:
    """One counted default-firing skip: its nodeid, gate and measured reason."""

    nodeid: str
    env_var: str
    reason: str


P8_SKIP_REGISTRY: tuple[SkipEntry, ...] = (
    SkipEntry(
        nodeid=(
            "python/tests/test_session_journal_invariants.py::"
            "test_live_store_opt_in_names_the_known_anomaly"
        ),
        env_var="PACT_JOURNAL_LIVE_STORE",
        reason="opt-in leg: set PACT_JOURNAL_LIVE_STORE=1 to scan the local journal store",
    ),
)

P8_SKIPPED = len(P8_SKIP_REGISTRY)
P8_PASSED = P8_COLLECTED - P8_SKIPPED

#: G-68 review: a declared skip is one the audit must not treat as a conversion.
#: An allowance is classified by test file AND a reason prefix, so a different
#: reason on the same file is still a hard failure. The set covers the platform
#: skipif on the warm transport and the opt-in live-store leg's store/session
#: fallbacks; the binding test ties each entry to a census site and source literal.
@dataclass(frozen=True, slots=True)
class DeclaredSkipAllowance:
    """One declared skip: its census site, file and reason prefix."""

    site: str
    path: str
    reason: str


DECLARED_SKIP_ALLOWANCES: tuple[DeclaredSkipAllowance, ...] = (
    DeclaredSkipAllowance(
        site="python/tests/test_warm.py::pytestmark[pytestmark#0]",
        path="python/tests/test_warm.py",
        reason="the warm transport requires os.fork",
    ),
    # The opt-in live-store leg skips on a machine with no local store, and
    # again when the known session is absent from it; both are legitimate
    # fallbacks for an explicitly opt-in read of a machine-local store. The
    # reason text carries the store path, so the declaration is a prefix.
    DeclaredSkipAllowance(
        site=(
            "python/tests/test_session_journal_invariants.py::"
            "test_live_store_opt_in_names_the_known_anomaly[skip_call#1]"
        ),
        path="python/tests/test_session_journal_invariants.py",
        reason="no PACT session journal store under ",
    ),
    DeclaredSkipAllowance(
        site=(
            "python/tests/test_session_journal_invariants.py::"
            "test_live_store_opt_in_names_the_known_anomaly[skip_call#2]"
        ),
        path="python/tests/test_session_journal_invariants.py",
        reason="known anomalous session ",
    ),
    # Real-host boundary witnesses need the installed mac host, pinned
    # runtimes and frozen oracle. Only absence skips; present-but-invalid
    # prerequisites still run and fail closed. Controlled fixtures run anywhere.
    DeclaredSkipAllowance(
        site="python/tests/test_parity_boundaries.py::_require_real_host_prerequisites[skip_call#0]",
        path="python/tests/test_parity_boundaries.py",
        reason="real installed-host parity prerequisites unavailable: ",
    ),
)


def skip_allowance_map() -> dict[str, tuple[str, ...]]:
    """The declared allowances as {repo-relative test file: reason prefixes}."""
    grouped: dict[str, list[str]] = {}
    for entry in DECLARED_SKIP_ALLOWANCES:
        grouped.setdefault(entry.path, []).append(entry.reason)
    return {path: tuple(reasons) for path, reasons in grouped.items()}


#: G-68 review N1: the shapes the AST census deliberately does not resolve.
#: Naming them keeps the honest limit visible instead of letting the census
#: read as exhaustive; a witness proves the miss is real.
DECLARED_UNRESOLVED_SKIP_SHAPES: dict[str, str] = {
    "assignment alias": (
        "a mark assigned to a local name (mark = pytest.mark; @mark.skip) is "
        "not resolved: the census has no data-flow analysis"
    ),
    "variable marks": (
        "a marks value that is a variable (marks=MY_MARK) is not resolved: "
        "only literal marker expressions are read"
    ),
    "callable assignment alias": (
        "a skip re-bound to a local name (skip = pytest.skip; skip(...)) is not "
        "resolved: the census has no data-flow analysis"
    ),
    "import after use": (
        "a pytest import that appears later in the module than the site it "
        "resolves is not seen: the census makes one forward pass"
    ),
}


#: The P8 release line: the next minor after the v0.9.0 release; the prepare
#: commit bumps the manifests and the tag follows merge (the release protocol).
P8_RELEASE_LINE = "v0.10.0"

#: The P8 delivered tuple, phrased identically on the P8 ledger, the CHANGELOG
#: and the roadmap P8 row. Written exactly once, at the release record (step 9).
P8_DELIVERED_TUPLE = (
    f"pre-slice {P8_PRE_SLICE_BASELINE}; slice +{P8_DELIVERED_TEST_DELTA} collected tests; "
    f"{P8_DELIVERED_COLLECTED} collected / {P8_DELIVERED_PASSED} passed + "
    f"{P8_DELIVERED_SKIPPED} skipped by default; "
    f"opt-in live journal leg `PACT_JOURNAL_LIVE_STORE=1` → {P8_DELIVERED_COLLECTED} passed; "
    f"release line `{P8_RELEASE_LINE}`"
)

#: G-64: the frozen completeness inventory, generated from the final tree by the
#: one shared AST scan below. Identity format (line-number-free):
#: <repo-relative path>::<qualname>[<kind>#<n>]. Regenerating or re-identifying a
#: site is a deliberate reviewed edit, never a silent count change.
P8_SKIP_INVENTORY: tuple[str, ...] = (
    "python/tests/conftest.py::pin[skip_call#0]",
    "python/tests/contract/test_abi_alias.py::plugin_root[skip_call#0]",
    "python/tests/contract/test_abi_alias.py::plugin_root[skip_call#1]",
    "python/tests/contract/test_abi_contract.py::plugin_root[skip_call#0]",
    "python/tests/contract/test_abi_contract.py::plugin_root[skip_call#1]",
    "python/tests/contract/test_abi_frame_equivalence.py::plugin_root[skip_call#0]",
    "python/tests/contract/test_abi_frame_equivalence.py::plugin_root[skip_call#1]",
    "python/tests/contract/test_abi_negative_control.py::plugin_root[skip_call#0]",
    "python/tests/contract/test_abi_negative_control.py::plugin_root[skip_call#1]",
    "python/tests/test_abi.py::plugin_root[skip_call#0]",
    "python/tests/test_abi.py::plugin_root[skip_call#1]",
    "python/tests/test_abi.py::test_force_push_is_refused_by_the_real_gate[skip_call#0]",
    "python/tests/test_applicability.py::pin_plugin_root[skip_call#0]",
    "python/tests/test_applicability.py::pin_plugin_root[skip_call#1]",
    "python/tests/test_claim_matrix.py::harness_root[skip_call#0]",
    "python/tests/test_claim_matrix.py::test_a_symlinked_sidecar_cannot_escape_the_checkout[skip_call#0]",
    "python/tests/test_claude_code_bridged.py::pin_plugin_root[skip_call#0]",
    "python/tests/test_claude_code_bridged.py::pin_plugin_root[skip_call#1]",
    "python/tests/test_cli.py::test_doctor_reports_the_live_hook_registry[skip_call#0]",
    "python/tests/test_cli.py::test_a_shipped_adapter_can_meet_its_tier_requirement[skip_call#0]",
    "python/tests/test_cli.py::test_event_command_prints_an_envelope[skip_call#0]",
    "python/tests/test_cli.py::test_event_command_works_as_a_process[skip_call#0]",
    "python/tests/test_cli.py::_playbook_plugin_root[skip_call#0]",
    "python/tests/test_cli.py::_playbook_plugin_root[skip_call#1]",
    "python/tests/test_cli_extra.py::pin_plugin_root[skip_call#0]",
    "python/tests/test_cli_extra.py::pin_plugin_root[skip_call#1]",
    "python/tests/test_conformance.py::plugin_root[skip_call#0]",
    "python/tests/test_conformance.py::plugin_root[skip_call#1]",
    "python/tests/test_dev.py::plugin_root[skip_call#0]",
    "python/tests/test_dev.py::plugin_root[skip_call#1]",
    "python/tests/test_docs_claims.py::harness_root[skip_call#0]",
    "python/tests/test_docs_evidence_ledger.py::harness_root[skip_call#0]",
    "python/tests/test_dsh_team_mirror.py::plugin_root[skip_call#0]",
    "python/tests/test_dsh_team_mirror.py::plugin_root[skip_call#1]",
    "python/tests/test_engine.py::test_engine_evaluates_a_real_event[skip_call#0]",
    "python/tests/test_engine.py::test_engine_evaluates_a_real_event[skip_call#1]",
    "python/tests/test_engine.py::test_dsh_adapter_evaluates_a_normalised_event[skip_call#0]",
    "python/tests/test_engine.py::test_dsh_adapter_evaluates_a_normalised_event[skip_call#1]",
    "python/tests/test_event_coverage.py::harness_root[skip_call#0]",
    "python/tests/test_event_coverage.py::plugin_root[skip_call#0]",
    "python/tests/test_gate_matrix.py::harness_root[skip_call#0]",
    "python/tests/test_gate_matrix.py::plugin_root[skip_call#0]",
    "python/tests/test_gate_matrix.py::test_emitter_kinds_are_declared_by_the_bridge[skip_call#0]",
    "python/tests/test_harvest.py::plugin_root[skip_call#0]",
    "python/tests/test_harvest.py::plugin_root[skip_call#1]",
    "python/tests/test_install_dsh.py::_matrix_enforce_rows[skip_call#0]",
    "python/tests/test_install_dsh.py::test_w_prose_2_the_install_path_emits_no_playbook_warning[skip_call#0]",
    "python/tests/test_install_generic.py::plugin_root[skip_call#0]",
    "python/tests/test_install_generic.py::plugin_root[skip_call#1]",
    "python/tests/test_journal.py::plugin_root[skip_call#0]",
    "python/tests/test_journal.py::plugin_root[skip_call#1]",
    "python/tests/test_kimi_code_conformance.py::harness_root[skip_call#0]",
    "python/tests/test_kimi_code_conformance.py::plugin_root[skip_call#0]",
    "python/tests/test_matcher_bridge_witness.py::test_the_real_stall_gate_receives_agent_and_write[skip_call#0]",
    "python/tests/test_matchers.py::plugin_root[skip_call#0]",
    "python/tests/test_matchers.py::plugin_root[skip_call#1]",
    "python/tests/test_mcp.py::plugin_root[skip_call#0]",
    "python/tests/test_mcp.py::plugin_root[skip_call#1]",
    "python/tests/test_memory.py::plugin_root[skip_call#0]",
    "python/tests/test_memory.py::plugin_root[skip_call#1]",
    "python/tests/test_mode_cli.py::adapter_dir[skip_call#0]",
    "python/tests/test_parity_boundaries.py::_require_real_host_prerequisites[skip_call#0]",
    "python/tests/test_parity_runtime_witnesses.py::traces[skip_call#0]",
    "python/tests/test_parity_runtime_witnesses.py::test_ask_user_question_projection_is_hook_facing_and_leaves_raw_native_untouched[skip_call#0]",
    "python/tests/test_parity_runtime_witnesses.py::test_runner_archives_and_audits_fresh_receipts_end_to_end[skip_call#0]",
    "python/tests/test_parity_runtime_witnesses.py::test_run_driver_timeout_preserves_raw_partial_and_watchdog_diagnostic[skip_call#0]",
    "python/tests/test_playbook.py::plugin_root[skip_call#0]",
    "python/tests/test_playbook.py::plugin_root[skip_call#1]",
    "python/tests/test_playbook_dsh_notes.py::plugin_root[skip_call#0]",
    "python/tests/test_playbook_dsh_notes.py::plugin_root[skip_call#1]",
    "python/tests/test_project_memory_resolver.py::test_resolves_enclosing_checkout[skip_call#0]",
    "python/tests/test_prose_declarations.py::plugin_root[skip_call#0]",
    "python/tests/test_prose_declarations.py::plugin_root[skip_call#1]",
    "python/tests/test_registry.py::plugin_root[skip_call#0]",
    "python/tests/test_registry.py::plugin_root[skip_call#1]",
    "python/tests/test_secretary_host_retrieval.py::plugin_root[skip_call#0]",
    "python/tests/test_secretary_host_retrieval.py::plugin_root[skip_call#1]",
    "python/tests/test_session_journal_invariants.py::test_live_store_opt_in_names_the_known_anomaly[skip_call#0]",
    "python/tests/test_session_journal_invariants.py::test_live_store_opt_in_names_the_known_anomaly[skip_call#1]",
    "python/tests/test_session_journal_invariants.py::test_live_store_opt_in_names_the_known_anomaly[skip_call#2]",
    "python/tests/test_state_contract.py::test_vendored_filler_state_is_pact_home_owned_and_host_hermetic[skip_call#0]",
    "python/tests/test_sync_upstream.py::harness_root[skip_call#0]",
    "python/tests/test_sync_upstream.py::plugin_root[skip_call#0]",
    "python/tests/test_task_gate_vocabulary.py::harness_root[skip_call#0]",
    "python/tests/test_task_gate_vocabulary.py::plugin_root[skip_call#0]",
    "python/tests/test_task_mirror_emit.py::plugin_root[skip_call#0]",
    "python/tests/test_task_mirror_emit.py::plugin_root[skip_call#1]",
    "python/tests/test_task_mirror_emit.py::writer_path[skip_call#0]",
    "python/tests/test_tier_declarations.py::harness_root[skip_call#0]",
    "python/tests/test_tool_catalog.py::harness_root[skip_call#0]",
    "python/tests/test_tool_catalog.py::test_the_real_catalog_covers_every_mutating_channel[skip_call#0]",
    "python/tests/test_upstream.py::plugin_root[skip_call#0]",
    "python/tests/test_upstream.py::plugin_root[skip_call#1]",
    "python/tests/test_upstream_corpus.py::harness_root[skip_call#0]",
    "python/tests/test_upstream_corpus.py::test_the_committed_upstream_corpus_loads[skip_call#0]",
    "python/tests/test_upstream_corpus.py::test_the_committed_upstream_corpus_loads[skip_call#1]",
    "python/tests/test_upstream_e2e.py::plugin_root[skip_call#0]",
    "python/tests/test_upstream_e2e.py::plugin_root[skip_call#1]",
    "python/tests/test_vendor.py::repo_root[skip_call#0]",
    "python/tests/test_vendor.py::test_vendor_is_at_the_pin[skip_call#0]",
    "python/tests/test_vendor.py::test_mismatched_pin_is_reported[skip_call#0]",
    "python/tests/test_version.py::harness_root[skip_call#0]",
    "python/tests/test_warm.py::pytestmark[pytestmark#0]",
    "python/tests/test_warm.py::plugin_root[skip_call#0]",
    "python/tests/test_warm.py::plugin_root[skip_call#1]",
    "python/tests/test_warm_request_bounds.py::pytestmark[pytestmark#0]",
    "python/tests/test_warm_request_bounds.py::_plugin_root[skip_call#0]",
    "python/tests/test_warm_request_bounds.py::_plugin_root[skip_call#1]",
    "python/tests/test_worker_identity.py::test_the_doctor_reports_a_stale_worker[skip_call#0]",
    "python/tests/test_worker_identity.py::test_the_doctor_reports_a_stale_worker[skip_call#1]",
    "python/tests/test_worker_identity.py::test_the_doctor_reports_an_unreadable_tree_instead_of_crashing[skip_call#0]",
    "python/tests/test_worker_identity.py::test_the_doctor_reports_an_unreadable_tree_instead_of_crashing[skip_call#1]",
    "python/tests/test_worker_identity.py::test_a_huge_pid_record_does_not_crash_the_doctor[skip_call#0]",
    "python/tests/test_worker_identity.py::test_a_huge_pid_record_does_not_crash_the_doctor[skip_call#1]",
    "python/tests/test_worker_private_state.py::plugin_root[skip_call#0]",
    "python/tests/test_worker_private_state.py::plugin_root[skip_call#1]",
    "python/tests/test_worker_private_state.py::test_r22_existing_root_owned_foreign_root_and_foreign_missing_ancestor_refused[skip_call#0]",
    "python/tests/test_worker_private_state.py::test_r22_missing_root_under_root_owned_platform_prefix_is_created_0700[skip_call#0]",
    "python/tests/test_worker_private_state.py::test_r22_warm_serve_initial_adapter_validation_refuses_before_import_or_unlink[skip_call#0]",
    "python/tests/test_worker_private_state.py::test_r22_warm_serve_revalidation_blocks_unlink_bind_and_identity_after_parent_changes[skip_call#0]",
)

#: The P7 delivered tuple, phrased identically on the ledger and CHANGELOG pages.
P7_DELIVERED_TUPLE = (
    f"pre-slice {P7_DELIVERED_PRE_SLICE_BASELINE}; slice +{P7_DELIVERED_SLICE_DELTA} collected tests; "
    f"{P7_DELIVERED_COLLECTED} collected / {P7_DELIVERED_PASSED} passed + {P7_DELIVERED_SKIPPED} skipped by default; "
    f"opt-in live journal leg `PACT_JOURNAL_LIVE_STORE=1` → {P7_DELIVERED_COLLECTED} passed; "
    f"release line `{P7_DELIVERED_RELEASE_LINE}`"
)

EXPECTED_IDS = tuple(f"U{index}" for index in range(1, 8))

#: One exact status cell per row. The binding is deliberately a single literal:
#: re-wording a verdict must be a deliberate change to this map (and to the page),
#: so an upgraded or reversed verdict cannot pass as a formatting change.
EXPECTED_STATUS: dict[str, str] = {
    "U1": "class C (not claimed)",
    "U2": "record-level CLOSED; catalog flip DEFERRED",
    "U3": "class C (not claimed)",
    "U4": "CLOSED",
    "U5": "pinned + gate (class C after a bump)",
    "U6": "OUT OF SCOPE (class C)",
    "U7": "CLOSED by G-54 in this slice",
}

#: Tokens each row's OWN artifact cell must carry. A row re-pointed at an
#: unrelated (even existing) file no longer satisfies this map. U2's capture path
#: is machine-local, so its row token is the trailing file name plus the decision
#: pointer; U5 also carries the pin literal it is evidence for.
EXPECTED_ROW_ARTIFACTS: dict[str, tuple[str, ...]] = {
    "U1": (P6_TEST_REPORT,),
    "U2": ("dsh-activation.json", CAPTURE_RECORD),
    "U3": (P6_TEST_REPORT,),
    "U4": (P6_TEST_REPORT,),
    "U5": (HOST_LANE_SCRIPT, HOST_LANE_DESIGN, "0.2.2-rc.5"),
    "U6": ("docs/plans/p7-post-p6-heads-plan.md",),
    "U7": (WITNESS_BINDINGS, CLAIM_EVALUATOR, CLAIM_TESTS),
}

#: The only repo-relative paths a row may name. An artifact cell that points at
#: anything else is a finding even when that file exists (the round-2 escape:
#: replacing the cell with an unrelated existing file+date). A legitimate future
#: auxiliary pointer is added here deliberately, never by weakening the rule.
ALLOWED_ROW_PATHS: dict[str, frozenset[str]] = {
    "U1": frozenset({P6_TEST_REPORT}),
    "U2": frozenset({CAPTURE_RECORD}),
    "U3": frozenset({P6_TEST_REPORT}),
    "U4": frozenset({P6_TEST_REPORT}),
    "U5": frozenset({HOST_LANE_SCRIPT, HOST_LANE_DESIGN}),
    "U6": frozenset({"docs/plans/p7-post-p6-heads-plan.md"}),
    "U7": frozenset({WITNESS_BINDINGS, CLAIM_EVALUATOR, CLAIM_TESTS}),
}

#: Identity date/timestamp tokens per row. An unrelated standalone date must not
#: stand in for the row's own dates (round-2 nitpick), so the token is exact.
EXPECTED_ROW_DATES: dict[str, tuple[str, ...]] = {
    "U1": ("2026-12-08",),
    "U2": (CAPTURE_ACTIVATED_AT,),
    "U3": ("2026-12-08",),
    "U4": ("2026-12-08T17:54:57Z", "2026-12-08T17:19:31Z"),
    "U5": ("2026-12-08",),
    "U6": ("2026-12-08",),
    "U7": ("2026-12-08",),
}

#: Run id -> the headSha it certifies. Each pair is matched inside the U4 row so a
#: swap reds, but the two pairs may appear in any order (not order-brittle).
U4_RUN_SHA_PAIRS: tuple[tuple[str, str], ...] = (
    ("48123952830", "922e89e"),
    ("48116878465", "f3cea0b"),
)

#: Slash-bearing path-shaped tokens in two bounded forms - a token whose final
#: segment is file-like (contains a dot, any extension) OR an explicit
#: repo-relative directory path written with a trailing slash - plus a bare-root
#: file alternative for names like CHANGELOG.md or p7.png. The extension allowlist
#: is NOT the detection rule: a phantom captures/p7.png, docs/plans/ghost.html,
#: docs/.hidden/ghost.md or docs/plans/ghost/ must be tokenised and fail the
#: existence/allowed-set checks. Dot-prefixed directory components are supported;
#: a bare root file needs a >=2-char name and a >=2-char alphabetic-led extension
#: (so prose like "e.g" and version tokens are not paths). Extensionless
#: non-trailing-slash tokens and "../" traversal are not artifact paths. Tokens
#: starting with a digit (versions, timestamps), preceded by '/', '~' or a word
#: character (machine-local absolute paths), are excluded.
_PATH_TOKEN = re.compile(
    r"(?<![A-Za-z0-9_./~-])"
    r"((?:\./)?(?!\d)(?:"
    r"(?:\.?[A-Za-z0-9_-][A-Za-z0-9_.-]*/)+[A-Za-z0-9_-][A-Za-z0-9_.-]*\.[A-Za-z0-9][A-Za-z0-9_.-]*"
    r"|(?:\.?[A-Za-z0-9_-][A-Za-z0-9_.-]*/){2,}"
    r"|[A-Za-z_-][A-Za-z0-9_.-]{1,}\.[A-Za-z][A-Za-z0-9]{1,}"
    r"))"
)
_RUN_ARTIFACT = re.compile(r"run\s+`?\d{6,}")
_PID = re.compile(r"pid\s+`?57493`?")
_SCOPE = re.compile(r"scope\s+`?agent`?")


def harness_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    return root


def _page(root: Path, relative: str) -> str:
    return (root / relative).read_text(encoding="utf-8")


def _rows(text: str) -> list[tuple[str, list[str]]]:
    """The ledger's U-row table, in file order."""
    rows: list[tuple[str, list[str]]] = []
    for line in text.splitlines():
        if not line.startswith("| U"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if cells and cells[0] in EXPECTED_IDS:
            rows.append((cells[0], cells))
    return rows


def _normalise_path(token: str) -> str:
    """Drop a leading ./ so both forms name the same repo path."""
    return token[2:] if token.startswith("./") else token


def _artifact_path_problems(
    row_id: str,
    relative: str,
    root: Path,
    allowed: frozenset[str] | None = None,
) -> list[str]:
    """One parsed artifact path: allowed-path membership first, then presence.

    Directory artifacts are the explicit trailing-slash form, so they test
    `.exists()`; file artifacts keep `.is_file()`. The optional `allowed` set lets
    the bite test exercise the directory form without mutating module state.
    """
    allowed_paths = ALLOWED_ROW_PATHS[row_id] if allowed is None else allowed
    problems: list[str] = []
    if relative not in allowed_paths:
        problems.append(f"unexpected_artifact:{row_id} {relative}")
    target = root / relative
    present = target.exists() if relative.endswith("/") else target.is_file()
    if not present:
        problems.append(f"phantom:{row_id} {relative}")
    return problems


def _row_problems(row_id: str, artifact: str, root: Path) -> list[str]:
    """The row-local bindings: own artifacts, own dates, allowed paths, phantoms."""
    problems: list[str] = []
    for token in EXPECTED_ROW_ARTIFACTS[row_id]:
        if token not in artifact:
            problems.append(f"row_artifact:{row_id} {token}")
    for token in EXPECTED_ROW_DATES[row_id]:
        if token not in artifact:
            problems.append(f"row_date:{row_id} {token}")
    named = {_normalise_path(token) for token in _PATH_TOKEN.findall(artifact)}
    if not named and not _RUN_ARTIFACT.search(artifact):
        problems.append(f"artifact_ref:{row_id} no repo path or run id")
    for relative in sorted(named):
        problems.extend(_artifact_path_problems(row_id, relative, root))
    return problems


def _identity_problems(row_id: str, artifact: str, root: Path) -> list[str]:
    """The per-row identity checks that read the row or the artifacts it cites."""
    problems: list[str] = []
    if row_id == "U2":
        if CAPTURE_ACTIVATED_AT not in artifact:
            problems.append("u2_identity:activatedAt")
        if not _PID.search(artifact):
            problems.append("u2_identity:pid")
        if not _SCOPE.search(artifact):
            problems.append("u2_identity:scope")
        if "60 names" not in artifact:
            problems.append("u2_identity:names")
    elif row_id == "U4":
        for run_id, head_sha in U4_RUN_SHA_PAIRS:
            pair = re.compile(
                re.escape(run_id) + r"[^|]{0,200}?" + re.escape(head_sha)
            )
            if not pair.search(artifact):
                problems.append(f"u4_pair:{run_id}->{head_sha}")
    elif row_id == "U5":
        for relative in (HOST_LANE_SCRIPT, HOST_LANE_DESIGN):
            if not (root / relative).is_file():
                problems.append(f"u5_file:{relative}")
        if (root / HOST_LANE_SCRIPT).is_file() and 'HOST_PIN="0.2.2-rc.5"' not in _page(
            root, HOST_LANE_SCRIPT
        ):
            problems.append("u5_pin:HOST_PIN=0.2.2-rc.5")
    elif row_id == "U7":
        for relative in (WITNESS_BINDINGS, CLAIM_EVALUATOR, CLAIM_TESTS):
            if not (root / relative).is_file():
                problems.append(f"u7_file:{relative}")
        if (root / CLAIM_EVALUATOR).is_file() and "claim_matrix_bound_witness_missing" not in _page(
            root, CLAIM_EVALUATOR
        ):
            problems.append("u7_token:claim_matrix_bound_witness_missing")
    return problems


def _delivered_problems(ledger: str, changelog: str, roadmap: str) -> list[str]:
    """The delivered tuple: 821 / +K collected / collected / passed / 1 skipped /
    v0.9.0, identical on the ledger and CHANGELOG pages, and no stale claim."""
    problems: list[str] = []
    expected_delta = P7_DELIVERED_COLLECTED - P7_DELIVERED_PRE_SLICE_BASELINE
    if P7_DELIVERED_SLICE_DELTA != expected_delta:
        problems.append(
            f"delivered_constant:delta {P7_DELIVERED_SLICE_DELTA} != collected - baseline {expected_delta}"
        )
    if P7_DELIVERED_COLLECTED - P7_DELIVERED_PASSED != P7_DELIVERED_SKIPPED:
        problems.append(
            f"delivered_constant:skip {P7_DELIVERED_COLLECTED - P7_DELIVERED_PASSED} != {P7_DELIVERED_SKIPPED}"
        )
    for label, page in (("ledger", ledger), ("changelog", changelog)):
        if P7_DELIVERED_TUPLE not in page:
            problems.append(f"delivered_{label}:tuple")
        if f"pre-slice {P7_DELIVERED_PRE_SLICE_BASELINE}" not in page:
            problems.append(f"delivered_{label}:pre_slice")
        if f"slice +{P7_DELIVERED_SLICE_DELTA} collected tests" not in page:
            problems.append(f"delivered_{label}:delta")
        if f"{P7_DELIVERED_COLLECTED} collected" not in page:
            problems.append(f"delivered_{label}:collected")
        if f"{P7_DELIVERED_PASSED} passed" not in page:
            problems.append(f"delivered_{label}:passed")
        if f"+ {P7_DELIVERED_SKIPPED} skipped by default" not in page:
            problems.append(f"delivered_{label}:skip")
        if f"release line `{P7_DELIVERED_RELEASE_LINE}`" not in page:
            problems.append(f"delivered_{label}:release")
        for stale in ("837", "841", "843"):
            if stale in page:
                problems.append(f"stale_token:{label}:{stale}")
    if "841 at `1adeb30`" in roadmap:
        problems.append("stale_token:roadmap:841 at 1adeb30")
    # Narrowed to the P7 released record (P8 step 1): only v0.9.0 roadmap rows
    # and the "P7 release state" line are P7's to bind. P8 appends its own rows,
    # and the P7 binding must not veto legitimately new P8 rows.
    for line in roadmap.splitlines():
        lowered = line.lower()
        is_p7_row = (line.startswith("|") and "v0.9.0" in line) or (
            "P7 release state" in line
        )
        if not is_p7_row or not any(
            token in lowered
            for token in ("delivered", "prepare", "preparation")
        ):
            continue
        historical = "dispatch-time" in lowered or "superseded" in lowered
        stale = [token for token in ("843", "+22") if token in line]
        if stale and not historical:
            problems.append(f"stale_roadmap_claim:{','.join(stale)}")
        if (
            "delivered tuple" in lowered
            and not historical
            and f"+{P7_DELIVERED_SLICE_DELTA} collected" not in line
        ):
            problems.append("roadmap_delivered_row:delta")
    return problems


def _ledger_problems(text: str, root: Path) -> list[str]:
    """Every way the ledger fails its binding (empty list = the ledger holds)."""
    problems: list[str] = []
    rows = _rows(text)
    ids = [row_id for row_id, _ in rows]
    if ids != list(EXPECTED_IDS):
        problems.append(f"ids:{ids}")
    for line in text.splitlines():
        if not line.startswith("| U"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if cells and cells[0] not in EXPECTED_IDS:
            problems.append(f"unexpected_row:{cells[0]}")
    for row_id, cells in rows:
        if len(cells) < 4:
            problems.append(f"columns:{row_id} {len(cells)}")
            continue
        status = cells[2]
        artifact = " | ".join(cells[3:])
        if status != EXPECTED_STATUS[row_id]:
            problems.append(f"status:{row_id} {status!r}")
        problems.extend(_row_problems(row_id, artifact, root))
        problems.extend(_identity_problems(row_id, artifact, root))
    for claim in ("Python 821", "Node 247", "48/0", "16/16"):
        if claim not in text:
            problems.append(f"baseline:{claim}")
    count = text.count(CAPTURE_SHA256)
    if count != 1:
        problems.append(f"sha_count:{count}")
    return problems


def _mutate_row(text: str, row_id: str, change) -> str:
    """Apply one targeted change to a single U-row line."""
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if line.startswith(f"| {row_id} "):
            lines[index] = change(line)
            break
    return "\n".join(lines)


def _replace_artifact_cell(text: str, row_id: str, new_cell: str) -> str:
    """Replace a row's artifact cell (the round-2 blocking mutation)."""
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if line.startswith(f"| {row_id} "):
            parts = line.split("|")
            lines[index] = "|".join(parts[:4] + [f" {new_cell} ", ""])
            break
    return "\n".join(lines)


def _append_to_artifact(text: str, row_id: str, addition: str) -> str:
    """Append a token to a row's artifact cell (the path-escape mutation)."""
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if line.startswith(f"| {row_id} "):
            assert line.endswith(" |"), f"unexpected {row_id} row shape"
            lines[index] = line[:-2] + addition + " |"
            break
    return "\n".join(lines)


def _assert_problem(problems: list[str], prefix: str) -> None:
    assert any(problem.startswith(prefix) for problem in problems), (
        f"expected a problem starting {prefix!r}; got {problems!r}"
    )


def test_the_ledger_binds_every_u_row_to_a_status_artifact_and_date() -> None:
    problems = _ledger_problems(_page(harness_root(), LEDGER), harness_root())
    assert problems == [], "P7 evidence ledger no longer binds its U-rows: " + "; ".join(problems)


def test_every_reported_baseline_agrees_across_the_pages() -> None:
    root = harness_root()
    ledger = _page(root, LEDGER)
    report = _page(root, P6_TEST_REPORT)
    review = _page(root, P6_INTEGRATION_REVIEW)

    report_row = next(
        (line for line in report.splitlines() if line.startswith("| 2 | Python suite")),
        None,
    )
    review_row = next(
        (
            line
            for line in review.splitlines()
            if line.startswith("Final measured numbers at this round:")
        ),
        None,
    )
    assert report_row is not None, "p6-test-report.md lost its Python-suite verdict row"
    assert review_row is not None, "p6-integration-review.md lost its final-numbers row"

    report_python = re.search(r"\*\*(\d+) passed\*\*", report_row)
    review_python = re.search(r"Python (\d+)", review_row)
    ledger_python = re.search(r"Python (\d+)", ledger)
    assert report_python and review_python and ledger_python, (
        "one of the pages no longer states the Python baseline"
    )
    measured = {
        ledger_python.group(1),
        report_python.group(1),
        review_python.group(1),
    }
    assert measured == {"821"}, f"Python baseline disagrees across the pages: {sorted(measured)}"

    # The stale P6 pages must say the number was re-pinned, not silently rewritten.
    assert "re-pinned" in report_row, "p6-test-report.md no longer marks the re-pin"
    assert "re-pinned" in review_row, "p6-integration-review.md no longer marks the re-pin"

    # The other three baselines are ledger claims today; keep them explicit.
    for baseline in ("Node 247", "48/0", "16/16"):
        assert baseline in ledger, f"P7 evidence ledger lost {baseline!r}"


def test_the_delivered_baseline_is_the_measured_evidence_line() -> None:
    root = harness_root()
    problems = _delivered_problems(
        _page(root, LEDGER),
        _page(root, "CHANGELOG.md"),
        _page(root, "docs/roadmap.md"),
    )
    assert problems == [], (
        "the delivered evidence line is stale: " + "; ".join(problems)
    )


def test_the_capture_identity_is_recorded_once_and_not_recomputed() -> None:
    ledger = _page(harness_root(), LEDGER)
    assert ledger.count(CAPTURE_SHA256) == 1
    assert "point-in-time" in ledger, "the capture is no longer declared point-in-time"
    # The machine-local capture is rewritten on every activation. This test must
    # never read it: only the literal identity recorded in the ledger is bound.
    source = Path(__file__).read_text(encoding="utf-8")
    machine_local = "pact-harness/" + "dsh-" + "activation.json"
    assert machine_local not in source, (
        "the binding test must not read or recompute the machine-local capture"
    )


def test_the_catalog_keeps_exit_plan_mode_packaged() -> None:
    root = harness_root()
    catalog = json.loads((root / CATALOG).read_text(encoding="utf-8"))
    rows = catalog["tools"] if isinstance(catalog, dict) and "tools" in catalog else catalog
    if isinstance(rows, dict):
        rows = list(rows.values())
    row = next(row for row in rows if row.get("native") == "exit_plan_mode")
    assert row["availability"] == "packaged", (
        "exit_plan_mode is no longer packaged; a flip requires the authorized "
        "four-row slice recorded in docs/review/p7-catalog-capture.md"
    )
    record = _page(root, CAPTURE_RECORD)
    assert "KEEP" in record, "the capture record no longer states the decision"
    assert "No catalog value is edited" in record, (
        "the capture record no longer states that no catalog value changed"
    )


def test_the_checker_bites() -> None:
    root = harness_root()
    text = _page(root, LEDGER)
    assert _ledger_problems(text, root) == []
    # Row presence: removing a row is an ids:finding.
    without_u4 = "\n".join(
        line for line in text.splitlines() if not line.startswith("| U4 ")
    )
    _assert_problem(_ledger_problems(without_u4, root), "ids:")
    # Date binding: dropping one row's identity date is a row_date: finding.
    _assert_problem(
        _ledger_problems(text.replace("(2026-12-08)", "", 1), root), "row_date:U6 "
    )
    # The capture identity must appear exactly once.
    _assert_problem(
        _ledger_problems(text + "\n" + CAPTURE_SHA256, root), "sha_count:"
    )
    # U4: swapping the two run ids must break the headSha pairing, not just presence.
    swapped = (
        text.replace("48123952830", "@@RUN@@")
        .replace("48116878465", "48123952830")
        .replace("@@RUN@@", "48116878465")
    )
    _assert_problem(_ledger_problems(swapped, root), "u4_pair:48123952830->922e89e")
    # U4: deleting both run ids must be caught.
    _assert_problem(
        _ledger_problems(text.replace("48123952830", "").replace("48116878465", ""), root),
        "u4_pair:",
    )
    # U4: a reversed verdict must fire the exact-status rule.
    _assert_problem(
        _ledger_problems(
            _mutate_row(
                text,
                "U4",
                lambda line: line.replace(
                    "| CLOSED |", "| NOT CLOSED — Linux CI red as of 2026-12-09 |", 1
                ),
            ),
            root,
        ),
        "status:U4",
    )
    # U1: appending an upgrade must fire the exact-status rule.
    _assert_problem(
        _ledger_problems(
            _mutate_row(
                text,
                "U1",
                lambda line: line.replace(
                    "| class C (not claimed) |",
                    "| class C (not claimed) — upgraded CLOSED |",
                    1,
                ),
            ),
            root,
        ),
        "status:U1",
    )
    # U2: a changed pid must fire the identity rule.
    _assert_problem(
        _ledger_problems(text.replace("pid 57493", "pid 99999"), root),
        "u2_identity:pid",
    )
    # U2: a changed activation date must fire the row date rule.
    _assert_problem(
        _ledger_problems(
            text.replace(CAPTURE_ACTIVATED_AT, "2026-12-09T18:20:06.708Z"), root
        ),
        "row_date:U2 ",
    )
    # U5/U7 (round-2 blocking case): replacing the artifact cell with an unrelated
    # existing file+date must fire the ROW-ARTIFACT rule first, not pass green.
    for row_id, first_token in (
        ("U5", HOST_LANE_SCRIPT),
        ("U7", WITNESS_BINDINGS),
    ):
        problems = _ledger_problems(
            _replace_artifact_cell(text, row_id, "docs/roadmap.md (2026-12-08)"), root
        )
        assert problems[0].startswith(f"row_artifact:{row_id} {first_token}"), (
            f"{row_id}: the row-artifact rule must fire first; got {problems!r}"
        )
        _assert_problem(problems, f"unexpected_artifact:{row_id} docs/roadmap.md")
    # U7: a ghost replacement path must fire the U7-specific row-artifact rule.
    problems = _ledger_problems(
        _mutate_row(
            text,
            "U7",
            lambda line: line.replace(
                CLAIM_TESTS, "python/tests/test_claim_matrix_ghost.py"
            ),
        ),
        root,
    )
    assert problems[0].startswith(f"row_artifact:U7 {CLAIM_TESTS}"), (
        f"U7 ghost must fire the U7-specific binding, not phantom; got {problems!r}"
    )
    # Path detection is broad: a vendor/ path, a ./ path and a bare root file.
    for addition, prefix in (
        (" vendor/ghost.md", "phantom:U1 vendor/ghost.md"),
        (" ./docs/review/ghost.md", "phantom:U1 docs/review/ghost.md"),
        (" CHANGELOG.md", "unexpected_artifact:U1 CHANGELOG.md"),
        (" pact-plugin/ghost.md", "phantom:U1 pact-plugin/ghost.md"),
    ):
        _assert_problem(
            _ledger_problems(_append_to_artifact(text, "U1", addition), root), prefix
        )
    # S1: detection is not extension-limited - a phantom non-listed file reds.
    for row_id, addition, prefix in (
        ("U2", " captures/p7.png", "phantom:U2 captures/p7.png"),
        ("U1", " docs/plans/ghost.html", "phantom:U1 docs/plans/ghost.html"),
    ):
        _assert_problem(
            _ledger_problems(_append_to_artifact(text, row_id, addition), root), prefix
        )
    # Cold-8: dot-prefixed directory components and bare-root any-extension
    # artifacts are both caught.
    for addition, prefix in (
        (" docs/.hidden/ghost.md", "phantom:U1 docs/.hidden/ghost.md"),
        (" p7.png", "phantom:U1 p7.png"),
        (" docs/plans/ghost/", "phantom:U1 docs/plans/ghost/"),
    ):
        _assert_problem(
            _ledger_problems(_append_to_artifact(text, "U1", addition), root), prefix
        )
    # Cold-11: the advertised trailing-slash directory form passes when it is
    # allowed and exists; a missing directory is still a phantom, and the
    # allowed-path membership rule still reds an existing but unlisted directory.
    assert _artifact_path_problems(
        "U1", "docs/plans/", root, allowed=frozenset({"docs/plans/"})
    ) == []
    _assert_problem(
        _artifact_path_problems(
            "U1", "docs/ghost/", root, allowed=frozenset({"docs/ghost/"})
        ),
        "phantom:U1 docs/ghost/",
    )
    _assert_problem(
        _artifact_path_problems("U1", "docs/plans/", root, allowed=frozenset()),
        "unexpected_artifact:U1 docs/plans/",
    )
    # Round-12: an ADDED U-row outside U1-U7 must red, not escape the binding.
    u8_row = (
        "| U8 | Added claim | class C (not claimed) | docs/roadmap.md (2026-12-08) |"
    )
    _assert_problem(
        _ledger_problems(text + "\n" + u8_row, root), "unexpected_row:U8"
    )
    assert _ledger_problems(text, root) == []  # remove it -> green
    # Delivered evidence line: changing the pinned measured count must red.
    changelog = _page(root, "CHANGELOG.md")
    roadmap = _page(root, "docs/roadmap.md")
    assert _delivered_problems(text, changelog, roadmap) == []
    broken = text.replace(f"{P7_DELIVERED_PASSED} passed", "999999 passed")
    _assert_problem(
        _delivered_problems(broken, changelog, roadmap), "delivered_ledger:passed"
    )
    # A stale old count in the ledger must red.
    stale = text.replace(f"{P7_DELIVERED_COLLECTED} collected", "843 collected")
    _assert_problem(
        _delivered_problems(stale, changelog, roadmap), "stale_token:ledger:843"
    )
    # The skip statement must be present, not just the right numbers.
    no_skip = text.replace(f" + {P7_DELIVERED_SKIPPED} skipped by default", "")
    _assert_problem(
        _delivered_problems(no_skip, changelog, roadmap), "delivered_ledger:skip"
    )
    # B2: a stale 843 in the roadmap DELIVERED row must red (no marker there).
    stale_roadmap = roadmap.replace(
        "the delivered tuple (pre-slice 821",
        "the delivered tuple 843 (pre-slice 821",
        1,
    )
    _assert_problem(
        _delivered_problems(text, changelog, stale_roadmap), "stale_roadmap_claim:"
    )
    # B2 tolerance: the historical prepare row may keep 843/+22 when it is
    # explicitly labelled dispatch-time and superseded - and the control is green.
    prepare_line = next(
        line
        for line in roadmap.splitlines()
        if line.startswith("| 2026-12-08 | v0.9.0 (prepared)")
    )
    assert "843" in prepare_line and "+22" in prepare_line
    assert "dispatch-time" in prepare_line.lower()
    assert "superseded" in prepare_line.lower()
    assert _delivered_problems(text, changelog, roadmap) == []
    # The delivered row must carry the CURRENT collected delta, not an old one.
    stale_delta_row = roadmap.replace(
        f"+{P7_DELIVERED_SLICE_DELTA} collected", "+22 collected", 1
    )
    _assert_problem(
        _delivered_problems(text, changelog, stale_delta_row),
        "stale_roadmap_claim:",
    )
    # Cold-9: 'in preparation' rows are scanned too - a stale 843 there reds.
    preparation_row = next(
        line
        for line in roadmap.splitlines()
        if line.startswith("| 2026-12-08 | v0.9.0 (in preparation)")
    )
    stale_preparation = roadmap.replace(
        preparation_row,
        preparation_row.replace("P7 evidence integrity", "843 P7 evidence integrity", 1),
        1,
    )
    _assert_problem(
        _delivered_problems(text, changelog, stale_preparation),
        "stale_roadmap_claim:843",
    )


def _current_tree_census_problems(text: str, collected: int) -> list[str]:
    """Bind the active section-7 census prose to the current collected count."""
    marker = "## 7. Current-tree census"
    if marker not in text:
        return ["current_tree_census:missing_section"]
    section = text.split(marker, 1)[1].split("\n## ", 1)[0]
    patterns = {
        "measured": (
            r"`pytest --collect-only -q python/tests -p no:cacheprovider`"
            r"\s+measured\s+(\d+)\s+collected\s+tests"
        ),
        "pin": (
            r"`P8_COLLECTED`\s+pin\s+in\s+"
            r"`python/tests/test_docs_evidence_ledger\.py`\s+records\s+(\d+),"
        ),
    }
    problems: list[str] = []
    for label, pattern in patterns.items():
        found = re.findall(pattern, section)
        if len(found) != 1:
            problems.append(f"current_tree_census:{label}:occurrences={len(found)}")
        elif int(found[0]) != collected:
            problems.append(f"current_tree_census:{label}:{found[0]}!={collected}")
    return problems


def test_the_p8_collected_count_is_self_measured() -> None:
    """The P8 current-tree pin is re-measured, not hand-maintained.

    This test is itself collected, so P8_COLLECTED must be the count measured
    AFTER this function exists. It measures the current tree only: the P7
    delivered record is frozen in tier 1 and is never re-measured (the two-tier
    rule in docs/architecture/p8-residual-closeout.md section 3.2). The
    subprocess runs with the worktree as cwd and the worktree package first on
    PYTHONPATH, so a stale installed checkout cannot supply the count.
    """
    root = harness_root()
    env = dict(os.environ)
    package_root = str(root / "python" / "src")
    inherited = env.get("PYTHONPATH")
    env["PYTHONPATH"] = (
        package_root + os.pathsep + inherited if inherited else package_root
    )

    resolved = subprocess.run(
        [sys.executable, "-c", "import pact_harness; print(pact_harness.__file__)"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert resolved.returncode == 0, resolved.stdout + resolved.stderr
    assert package_root in resolved.stdout, (
        "the measurement subprocess resolved a non-worktree pact_harness: "
        f"{resolved.stdout.strip()!r}"
    )

    collected = subprocess.run(
        [sys.executable, "-m", "pytest", "python/tests", "-q", "--collect-only"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )
    output = collected.stdout + collected.stderr
    assert collected.returncode == 0, output
    match = re.search(r"(\d+) tests collected", output)
    assert match is not None, (
        "could not parse the collected count from: " + output[-500:]
    )
    measured = int(match.group(1))
    assert measured == P8_COLLECTED, (
        f"the P8 current-tree pin is stale: pinned {P8_COLLECTED}, measured {measured}; "
        "re-measure and update P8_COLLECTED and the P8 ledger together"
    )
    ledger = _page(root, P8_LEDGER)
    assert _current_tree_census_problems(ledger, measured) == [], (
        "the active section-7 census prose is stale; re-measure and update the "
        "ledger census together with P8_COLLECTED"
    )
    # Negative controls: either prose occurrence drifting reds, and removing
    # the active section cannot silently disable the binding.
    stale_measured = ledger.replace(
        f"measured {measured} collected", f"measured {measured - 1} collected", 1
    )
    assert stale_measured != ledger
    assert _current_tree_census_problems(stale_measured, measured) == [
        f"current_tree_census:measured:{measured - 1}!={measured}"
    ]
    stale_pin = ledger.replace(f"records {measured},", f"records {measured - 1},", 1)
    assert stale_pin != ledger
    assert _current_tree_census_problems(stale_pin, measured) == [
        f"current_tree_census:pin:{measured - 1}!={measured}"
    ]
    assert _current_tree_census_problems(
        ledger.replace("## 7. Current-tree census", "## 7. Withdrawn census", 1), measured
    ) == ["current_tree_census:missing_section"]


def test_the_p8_ledger_pre_slice_baseline_is_bound() -> None:
    """The P8 ledger's pre-slice record is bound to the P7 released tuple.

    The delivered-tuple section (section 3) is written only at release close;
    this binds the pre-slice baseline the slice starts from, so the ledger
    cannot drift from the P7 record before the release is measured.
    """
    root = harness_root()
    text = _page(root, P8_LEDGER)
    expected = (
        f"{P8_PRE_SLICE_BASELINE} collected / {P7_DELIVERED_PASSED} passed + "
        f"{P7_DELIVERED_SKIPPED} skipped"
    )
    assert expected in text, (
        f"{P8_LEDGER} must record the pre-slice baseline {expected!r}"
    )
    assert f"P7 release line {P7_DELIVERED_RELEASE_LINE}" in text, (
        f"{P8_LEDGER} must name the P7 release line {P7_DELIVERED_RELEASE_LINE}"
    )


_SKIP_TESTS_ROOT = "python/tests"

_SKIP_CALL_KINDS = {
    "skip": "skip_call",
    "skipif": "skipif_call",
    "importorskip": "importorskip_call",
}
_SKIP_MARKER_KINDS = {"skip": "skip_decorator", "skipif": "skipif_decorator"}
_XFAIL_NAME = "xfail"


class _SkipScanner(ast.NodeVisitor):
    """Collect skip/xfail call, decorator and pytestmark sites in source order.

    G-68: the census resolves pytest's import spellings before it classifies a
    node. A bare name is only a skip name when it was imported FROM pytest;
    an aliased module (import pytest as pt), a from-import name
    (from pytest import skip) and an aliased mark (from pytest import mark as m)
    all resolve, and a local function that happens to be called skip is not a
    site. A pytest.param(..., marks=...) is a skip site, the shape the G-64
    census missed. A marks value passed through a variable is not resolved:
    the census admits literal marker expressions only.
    """

    def __init__(self, relative: str) -> None:
        self.relative = relative
        self.stack: list[str] = []
        self.sites: list[tuple[str, str, str, int, int]] = []
        self.xfail_sites: list[tuple[str, str, int, int]] = []
        self.pytest_aliases: set[str] = set()
        self.imported: dict[str, str] = {}

    def _qualname(self) -> str:
        return ".".join(self.stack) if self.stack else "pytestmark"

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            if alias.name == "pytest":
                self.pytest_aliases.add(alias.asname or "pytest")
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.module == "pytest":
            for alias in node.names:
                self.imported[alias.asname or alias.name] = alias.name
        self.generic_visit(node)

    def _is_pytest_module(self, name: str) -> bool:
        return name in self.pytest_aliases

    def _classify_marker(self, attr: str) -> tuple[str | None, bool]:
        if attr in _SKIP_MARKER_KINDS:
            return _SKIP_MARKER_KINDS[attr], False
        if attr == _XFAIL_NAME:
            return None, True
        return None, False

    def _marker_kind(self, node: ast.expr) -> tuple[str | None, bool]:
        if isinstance(node, ast.Call):
            return self._marker_kind(node.func)
        if isinstance(node, ast.Attribute):
            if (
                isinstance(node.value, ast.Attribute)
                and node.value.attr == "mark"
                and isinstance(node.value.value, ast.Name)
                and self._is_pytest_module(node.value.value.id)
            ):
                return self._classify_marker(node.attr)
            if (
                isinstance(node.value, ast.Name)
                and self.imported.get(node.value.id) == "mark"
            ):
                return self._classify_marker(node.attr)
            return None, False
        if isinstance(node, ast.Name):
            imported = self.imported.get(node.id)
            if imported in _SKIP_MARKER_KINDS:
                return _SKIP_MARKER_KINDS[imported], False
            if imported == _XFAIL_NAME:
                return None, True
        return None, False

    def _call_kind(self, node: ast.Call) -> tuple[str | None, bool]:
        func = node.func
        if isinstance(func, ast.Attribute):
            if isinstance(func.value, ast.Name) and self._is_pytest_module(
                func.value.id
            ):
                if func.attr in _SKIP_CALL_KINDS:
                    return _SKIP_CALL_KINDS[func.attr], False
                if func.attr == _XFAIL_NAME:
                    return None, True
            return None, False
        if isinstance(func, ast.Name):
            imported = self.imported.get(func.id)
            if imported in _SKIP_CALL_KINDS:
                return _SKIP_CALL_KINDS[imported], False
            if imported == _XFAIL_NAME:
                return None, True
        return None, False

    def _is_param_call(self, func: ast.expr) -> bool:
        if isinstance(func, ast.Attribute):
            return (
                isinstance(func.value, ast.Name)
                and self._is_pytest_module(func.value.id)
                and func.attr == "param"
            )
        if isinstance(func, ast.Name):
            return self.imported.get(func.id) == "param"
        return False

    def _record(self, node: ast.AST, kind: str | None, is_xfail: bool = False) -> None:
        lineno = getattr(node, "lineno", 0)
        col = getattr(node, "col_offset", 0)
        if is_xfail:
            self.xfail_sites.append((self.relative, self._qualname(), lineno, col))
        else:
            self.sites.append((self.relative, self._qualname(), str(kind), lineno, col))

    def _record_param_marks(self, node: ast.Call) -> None:
        for keyword in node.keywords:
            if keyword.arg != "marks":
                continue
            marks = keyword.value
            items = (
                marks.elts
                if isinstance(marks, (ast.List, ast.Tuple, ast.Set))
                else [marks]
            )
            for item in items:
                kind, is_xfail = self._marker_kind(item)
                if is_xfail:
                    self._record(item, None, True)
                elif kind is not None:
                    self._record(item, "param_mark")

    def _visit_scope(self, node: ast.AST, name: str) -> None:
        self.stack.append(name)
        for decorator in getattr(node, "decorator_list", []):
            kind, is_xfail = self._marker_kind(decorator)
            if is_xfail:
                self._record(decorator, None, True)
            elif kind is not None:
                self._record(decorator, kind)
        self.generic_visit(node)
        self.stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_scope(node, node.name)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_scope(node, node.name)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._visit_scope(node, node.name)

    def visit_Call(self, node: ast.Call) -> None:
        kind, is_xfail = self._call_kind(node)
        if is_xfail:
            self._record(node, None, True)
        elif kind is not None:
            self._record(node, kind)
        if self._is_param_call(node.func):
            self._record_param_marks(node)
        self.generic_visit(node)

    def _visit_pytestmark(self, value: ast.expr) -> None:
        items = value.elts if isinstance(value, (ast.List, ast.Tuple, ast.Set)) else [value]
        for item in items:
            kind, is_xfail = self._marker_kind(item)
            if is_xfail:
                self._record(item, None, True)
            elif kind is not None:
                self._record(item, "pytestmark")

    def visit_Assign(self, node: ast.Assign) -> None:
        if any(
            isinstance(target, ast.Name) and target.id == "pytestmark"
            for target in node.targets
        ):
            self._visit_pytestmark(node.value)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if isinstance(node.target, ast.Name) and node.target.id == "pytestmark":
            self._visit_pytestmark(node.value)
        self.generic_visit(node)


def _scan_skip_sites(root: Path) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """AST-scan python/tests; return (skip identities, xfail identities).

    The one shared scan: the frozen inventory is generated with this function and
    the assertions compare against it. xfail sites are returned separately
    because they are forbidden outright (0 today), not silently registered.
    """
    tests_root = Path(root) / _SKIP_TESTS_ROOT
    collected: list[tuple[str, str, str, int, int]] = []
    xfail_collected: list[tuple[str, str, int, int]] = []
    for path in sorted(tests_root.rglob("*.py")):
        relative = path.relative_to(root).as_posix()
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (OSError, UnicodeDecodeError, SyntaxError) as exc:
            raise RuntimeError(
                f"cannot scan skip sites in {relative}: {exc!r}"
            ) from exc
        scanner = _SkipScanner(relative)
        scanner.visit(tree)
        collected.extend(scanner.sites)
        xfail_collected.extend(scanner.xfail_sites)
    collected.sort(key=lambda item: (item[0], item[3], item[4]))
    identities: list[str] = []
    counters: dict[tuple[str, str, str], int] = {}
    for path, qualname, kind, _lineno, _col in collected:
        key = (path, qualname, kind)
        index = counters.get(key, 0)
        counters[key] = index + 1
        identities.append(f"{path}::{qualname}[{kind}#{index}]")
    xfail_sorted = sorted(xfail_collected, key=lambda item: (item[0], item[2], item[3]))
    xfail_identities = [
        f"{path}::{qualname}[xfail#{index}]"
        for index, (path, qualname, _lineno, _col) in enumerate(xfail_sorted)
    ]
    return tuple(identities), tuple(xfail_identities)


#: The truthiness set the live-store leg uses (test_session_journal_invariants.py):
#: an opt-in variable runs the leg; any other value (including "0") keeps the
#: default skip. The registry follows the same rule so its derived skip set can
#: never disagree with the run it models.
_REGISTRY_ENV_TRUTHY = frozenset({"1", "true", "yes", "on"})


def _registry_env_enabled(entry: SkipEntry) -> bool:
    """Whether this entry's opt-in variable is set to the live leg's truthy set."""
    return (os.environ.get(entry.env_var) or "").strip().lower() in _REGISTRY_ENV_TRUTHY


def _expected_skip_entries() -> tuple[SkipEntry, ...]:
    """The counted skip set this environment should produce.

    The registry describes the DEFAULT environment (one entry whose depending
    test skips while its opt-in variable is unset or non-truthy). When the
    variable is truthy the leg runs instead, so the expected counted set is
    empty. Deriving this from the actual environment is what lets the opt-in
    whole-suite run stay green without weakening the default guard.
    """
    return tuple(entry for entry in P8_SKIP_REGISTRY if not _registry_env_enabled(entry))


def _skip_registry_problems(
    root: Path,
    registry: tuple[SkipEntry, ...],
    *,
    require_env_unset: bool = True,
) -> list[str]:
    """Resolve every counted registry entry against the tree, or name the problem.

    The env check is truthiness-aware (the live leg's set) and can be disabled
    for the completeness direction: every entry must resolve whether or not its
    opt-in variable is set, and only an enabled variable still counted as a skip
    is an inconsistency.
    """
    problems: list[str] = []
    for entry in registry:
        path_text, _, nodeid = entry.nodeid.partition("::")
        target = Path(root) / path_text
        if not path_text or not nodeid:
            problems.append(f"nodeid:{entry.nodeid}")
            continue
        if not target.is_file():
            problems.append(f"missing_file:{entry.nodeid}")
            continue
        source = target.read_text(encoding="utf-8")
        if f"def {nodeid}(" not in source:
            problems.append(f"missing_test:{entry.nodeid}")
        if not entry.env_var:
            problems.append(f"missing_env:{entry.nodeid}")
        elif require_env_unset and _registry_env_enabled(entry):
            problems.append(f"env_set:{entry.env_var}")
        if not entry.reason.strip():
            problems.append(f"missing_reason:{entry.nodeid}")
    return problems


def test_the_skip_inventory_is_complete(tmp_path: Path) -> None:
    """G-64: the frozen inventory is the census of this tree, site by site."""
    root = harness_root()
    scanned, xfail_sites = _scan_skip_sites(root)
    assert xfail_sites == (), xfail_sites
    inventory = set(P8_SKIP_INVENTORY)
    tree = set(scanned)
    assert len(P8_SKIP_INVENTORY) == len(inventory), "inventory identities are not unique"
    assert len(inventory) == 120, (
        "the frozen inventory must hold the tree census: 118 skip calls + 2 "
        "module-level pytestmarks = 120 (PR64 portability adds the declared "
        "absent-real-host-prerequisite gate to the measured tree census)"
    )
    assert tree == inventory, (
        "skip inventory drift: "
        f"inventory_only={sorted(inventory - tree)} "
        f"tree_only={sorted(tree - inventory)}"
    )
    # Negative control: a synthetic skip in a temp tree is detected by the same
    # shared scan (temp trees sit outside python/tests and never enter the
    # inventory).
    synthetic_root = tmp_path / "repo"
    synthetic = synthetic_root / "python" / "tests" / "test_synthetic.py"
    synthetic.parent.mkdir(parents=True)
    synthetic.write_text(
        "import pytest\n\n"
        "def test_synthetic() -> None:\n"
        "    pytest.skip('synthetic')\n",
        encoding="utf-8",
    )
    synthetic_scanned, _ = _scan_skip_sites(synthetic_root)
    assert (
        "python/tests/test_synthetic.py::test_synthetic[skip_call#0]"
        in synthetic_scanned
    ), synthetic_scanned


def test_the_default_skip_registry_is_counted_and_resolvable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """G-64: the counted registry is the environment's skip set and resolves.

    Both directions are asserted. The DEFAULT environment must still produce
    exactly the pinned 1 entry (and the collected-minus-one / 1 split); an OPT-IN environment
    produces 0 counted entries while the pin still describes the default run.
    Only an inconsistency between the environment, the registry and the pin
    fails -- "whatever the environment says" is not a pass.
    """
    root = harness_root()
    active = _expected_skip_entries()
    opted_in = tuple(
        entry for entry in P8_SKIP_REGISTRY if _registry_env_enabled(entry)
    )
    assert len(active) + len(opted_in) == len(P8_SKIP_REGISTRY)
    # A truthy-enabled entry must never be counted as a skip.
    assert not any(_registry_env_enabled(entry) for entry in active)
    if not opted_in:
        # Default environment: the pinned model is the measured one.
        assert len(active) == P8_SKIPPED == len(P8_SKIP_REGISTRY) == 1
    else:
        # Opt-in environment: the depending test runs, so no counted skip fires.
        assert len(active) == 0
    # The pin always describes the DEFAULT run, in either environment.
    assert P8_SKIPPED == len(P8_SKIP_REGISTRY) == 1
    assert P8_PASSED == P8_COLLECTED - P8_SKIPPED
    assert _skip_registry_problems(root, active) == []
    # Every entry resolves even when its variable is deliberately set: the
    # registry's completeness must not depend on the current environment.
    assert _skip_registry_problems(root, P8_SKIP_REGISTRY, require_env_unset=False) == []

    entry = P8_SKIP_REGISTRY[0]
    # Truthiness rule (the live leg's set), not "variable present": "0" keeps
    # the default skip ...
    monkeypatch.setenv(entry.env_var, "0")
    assert _registry_env_enabled(entry) is False
    assert _expected_skip_entries() == P8_SKIP_REGISTRY
    # ... while a truthy value removes it, and counting it anyway is the
    # inconsistency the guard reports.
    monkeypatch.setenv(entry.env_var, "1")
    assert _registry_env_enabled(entry) is True
    assert _expected_skip_entries() == ()
    assert _skip_registry_problems(root, (entry,)) == [
        f"env_set:{entry.env_var}"
    ]
    # Negative control: an entry whose env declaration is absent reds.
    broken = SkipEntry(nodeid=P8_SKIP_REGISTRY[0].nodeid, env_var="", reason="x")
    assert _skip_registry_problems(root, (broken,)) == [
        f"missing_env:{broken.nodeid}"
    ]


def test_xfail_is_forbidden_under_python_tests(tmp_path: Path) -> None:
    """G-64: xfail would break the derived count, so it is forbidden outright."""
    _identities, xfail_sites = _scan_skip_sites(harness_root())
    assert xfail_sites == (), xfail_sites
    synthetic_root = tmp_path / "repo"
    synthetic = synthetic_root / "python" / "tests" / "test_synthetic.py"
    synthetic.parent.mkdir(parents=True)
    synthetic.write_text(
        "import pytest\n\n"
        "@pytest.mark.xfail\n"
        "def test_one() -> None:\n"
        "    pass\n",
        encoding="utf-8",
    )
    _identities, synthetic_xfail = _scan_skip_sites(synthetic_root)
    assert synthetic_xfail, "the scan must detect a synthetic xfail site"


def test_the_p8_delivered_baseline_is_the_measured_evidence_line() -> None:
    """P8: the delivered tuple is bound once, across the record pages."""
    root = harness_root()
    ledger = _page(root, P8_LEDGER)
    changelog = _page(root, "CHANGELOG.md")
    roadmap = _page(root, "docs/roadmap.md")
    for label, page in (
        ("p8_ledger", ledger),
        ("changelog", changelog),
        ("roadmap", roadmap),
    ):
        assert P8_DELIVERED_TUPLE in page, (
            f"the P8 delivered tuple is missing from {label}: {P8_DELIVERED_TUPLE!r}"
        )
    assert f"{P8_DELIVERED_COLLECTED} collected" in ledger
    assert P8_RELEASE_LINE in ledger
    # The P8 rows must not claim the P7 delivered counts as their own.
    p8_row = next(
        line for line in roadmap.splitlines() if P8_DELIVERED_TUPLE in line
    )
    assert f"{P7_DELIVERED_COLLECTED} collected" not in p8_row, p8_row



def _synthetic_skip_tree(tmp_path: Path, source: str) -> Path:
    """One synthetic repo whose only test file carries the probe source."""
    root = tmp_path / "repo"
    synthetic = root / "python" / "tests" / "test_synthetic.py"
    synthetic.parent.mkdir(parents=True)
    synthetic.write_text(source, encoding="utf-8")
    return root


def test_an_aliased_pytest_module_is_detected(tmp_path: Path) -> None:
    """G-68: an aliased pytest module import must not blind the census."""
    root = _synthetic_skip_tree(
        tmp_path,
        """import pytest as pt

def test_one() -> None:
    pt.skip('aliased module')

def test_two() -> None:
    pt.importorskip('missing_dependency')
""",
    )
    identities, xfail_sites = _scan_skip_sites(root)
    assert identities == (
        "python/tests/test_synthetic.py::test_one[skip_call#0]",
        "python/tests/test_synthetic.py::test_two[importorskip_call#0]",
    )
    assert xfail_sites == ()


def test_a_from_import_skip_and_decorator_are_detected(tmp_path: Path) -> None:
    """G-68: a from-import skip call and an aliased mark decorator are sites."""
    root = _synthetic_skip_tree(
        tmp_path,
        """from pytest import mark as m
from pytest import skip

def test_one() -> None:
    skip('from-import call')

@m.skip
def test_two() -> None:
    pass
""",
    )
    identities, xfail_sites = _scan_skip_sites(root)
    assert identities == (
        "python/tests/test_synthetic.py::test_one[skip_call#0]",
        "python/tests/test_synthetic.py::test_two[skip_decorator#0]",
    )
    assert xfail_sites == ()


def test_a_param_mark_is_detected(tmp_path: Path) -> None:
    """G-68: a pytest.param marks= skip is a skip site."""
    root = _synthetic_skip_tree(
        tmp_path,
        """import pytest

@pytest.mark.parametrize(
    'flag',
    [pytest.param(True, marks=pytest.mark.skip), pytest.param(False)],
)
def test_one(flag) -> None:
    assert flag
""",
    )
    identities, xfail_sites = _scan_skip_sites(root)
    assert identities == (
        "python/tests/test_synthetic.py::test_one[param_mark#0]",
    )
    assert xfail_sites == ()


def test_an_aliased_xfail_is_detected_as_a_skip_class_marker(tmp_path: Path) -> None:
    """G-68: an aliased xfail is forbidden, not silently ignored."""
    root = _synthetic_skip_tree(
        tmp_path,
        """from pytest import mark as m

@m.xfail
def test_one() -> None:
    pass
""",
    )
    identities, xfail_sites = _scan_skip_sites(root)
    assert identities == ()
    assert xfail_sites == (
        "python/tests/test_synthetic.py::test_one[xfail#0]",
    )


def test_a_local_skip_name_is_not_a_false_positive(tmp_path: Path) -> None:
    """G-68 negative control: only pytest's own skip names are sites."""
    root = _synthetic_skip_tree(
        tmp_path,
        """from helpers import skip as local_skip

def skip(reason):
    return reason

@skip
def test_one() -> None:
    pass

@local_skip
def test_two() -> None:
    pass
""",
    )
    identities, xfail_sites = _scan_skip_sites(root)
    assert identities == (), identities
    assert xfail_sites == (), xfail_sites


def test_the_run_audit_flags_a_converted_site() -> None:
    """G-68: an unexpected skip is named by nodeid (the conversion witness)."""
    from skip_audit import audit_run_skips

    problems = audit_run_skips(
        reported={"t.py::test_one", "t.py::test_two"},
        skipped={"t.py::test_two": "not running inside the harness checkout"},
        xfailed=(),
        expected={"t.py::test_live": "PACT_JOURNAL_LIVE_STORE"},
    )
    assert problems == (
        "unexpected_skip: t.py::test_two (reason: not running inside the harness checkout)",
    )


def test_the_run_audit_is_subset_safe_and_notices_a_missing_expected_skip() -> None:
    """G-68: focused and interrupted runs stay green; a converted counted skip reds."""
    from skip_audit import audit_run_skips

    # Focused subset: the counted entry was not collected, so it is not checked.
    assert (
        audit_run_skips(
            reported={"t.py::test_other"},
            skipped={},
            xfailed=(),
            expected={"t.py::test_live": "X"},
        )
        == ()
    )
    # Interrupted run (-x): collected but never reported, so it is not checked.
    assert (
        audit_run_skips(
            reported=set(),
            skipped={},
            xfailed=(),
            expected={"t.py::test_live": "X"},
        )
        == ()
    )
    # The counted entry ran instead of skipping: reverse conversion is named.
    assert audit_run_skips(
        reported={"t.py::test_live"},
        skipped={},
        xfailed=(),
        expected={"t.py::test_live": "X"},
    ) == ("expected_skip_missing: t.py::test_live",)
    # The counted entry skipped as the registry says: clean.
    assert (
        audit_run_skips(
            reported={"t.py::test_live"},
            skipped={"t.py::test_live": "opt-in leg"},
            xfailed=(),
            expected={"t.py::test_live": "X"},
        )
        == ()
    )


def test_the_run_audit_forbids_xfail_reports() -> None:
    """G-68: an xfail report is a skip-class marker and is named."""
    from skip_audit import audit_run_skips

    problems = audit_run_skips(
        reported={"t.py::test_one"},
        skipped={},
        xfailed={"t.py::test_one"},
        expected={},
    )
    assert problems == ("xfail_forbidden: t.py::test_one",)


def test_a_declared_skip_allowance_is_classified_not_red() -> None:
    """G-68 S2: a declared skip allowance is allowed by file AND reason prefix."""
    from skip_audit import audit_run_skips

    allowed = skip_allowance_map()
    assert audit_run_skips(
        reported={"python/tests/test_warm.py::test_one"},
        skipped={
            "python/tests/test_warm.py::test_one": "the warm transport requires os.fork"
        },
        xfailed=(),
        expected={},
        allowed_skips=allowed,
    ) == ()
    # A conversion in the same file carries a different reason and is still red.
    assert audit_run_skips(
        reported={"python/tests/test_warm.py::test_one"},
        skipped={"python/tests/test_warm.py::test_one": "converted site"},
        xfailed=(),
        expected={},
        allowed_skips=allowed,
    ) == (
        "unexpected_skip: python/tests/test_warm.py::test_one (reason: converted site)",
    )


def test_every_declared_skip_allowance_names_a_real_census_site_and_reason() -> None:
    """G-68 S2: a declared skip cannot point at a site the census does not hold."""
    root = harness_root()
    inventory = set(P8_SKIP_INVENTORY)
    assert DECLARED_SKIP_ALLOWANCES, "the declared skip allowances must stay declared"
    for entry in DECLARED_SKIP_ALLOWANCES:
        assert entry.site in inventory, entry.site
        assert entry.path in entry.site
        source = (root / entry.path).read_text(encoding="utf-8")
        assert entry.reason in source, entry.reason


def test_the_unresolved_skip_shapes_are_declared_and_still_missed(tmp_path: Path) -> None:
    """G-68 N1: assignment aliases are named unresolved, not silently covered."""
    root = _synthetic_skip_tree(
        tmp_path,
        """import pytest

mark = pytest.mark

@mark.skip
def test_one() -> None:
    pass
""",
    )
    identities, xfail_sites = _scan_skip_sites(root)
    assert identities == (), identities
    assert xfail_sites == (), xfail_sites
    for shape in (
        "assignment alias",
        "variable marks",
        "callable assignment alias",
        "import after use",
    ):
        assert shape in DECLARED_UNRESOLVED_SKIP_SHAPES, shape
        assert DECLARED_UNRESOLVED_SKIP_SHAPES[shape].strip(), shape

    # The two newly named shapes are proven misses by the same shared scan.
    callable_alias = _synthetic_skip_tree(
        tmp_path / "callable",
        """import pytest

skip = pytest.skip

def test_one() -> None:
    skip("callable alias")
""",
    )
    assert _scan_skip_sites(callable_alias) == ((), ())

    late_import = _synthetic_skip_tree(
        tmp_path / "late",
        """def test_one() -> None:
    pytest.skip("import appears later")

import pytest
""",
    )
    assert _scan_skip_sites(late_import) == ((), ())


def test_a_param_mark_collection_is_detected(tmp_path: Path) -> None:
    """G-68 N2: list, tuple and set marks values are all witnessed."""
    root = _synthetic_skip_tree(
        tmp_path,
        """import pytest

@pytest.mark.parametrize(
    'flag',
    [
        pytest.param(True, marks=[pytest.mark.skip, pytest.mark.skipif(True, reason='x')]),
        pytest.param(False, marks=(pytest.mark.skip,)),
        pytest.param(None, marks={pytest.mark.skip}),
    ],
)
def test_one(flag) -> None:
    assert flag is not False
""",
    )
    identities, xfail_sites = _scan_skip_sites(root)
    assert identities == (
        "python/tests/test_synthetic.py::test_one[param_mark#0]",
        "python/tests/test_synthetic.py::test_one[param_mark#1]",
        "python/tests/test_synthetic.py::test_one[param_mark#2]",
        "python/tests/test_synthetic.py::test_one[param_mark#3]",
    )
    assert xfail_sites == ()


def test_a_store_less_opt_in_leg_skip_is_declared_allowed() -> None:
    """S1: the opt-in leg's store fallback is allowed; a conversion still reds."""
    from skip_audit import audit_run_skips

    allowed = skip_allowance_map()
    nodeid = (
        "python/tests/test_session_journal_invariants.py::"
        "test_live_store_opt_in_names_the_known_anomaly"
    )
    assert audit_run_skips(
        reported={nodeid},
        skipped={nodeid: "no PACT session journal store under /tmp/empty"},
        xfailed=(),
        expected={},
        allowed_skips=allowed,
    ) == ()
    assert audit_run_skips(
        reported={nodeid},
        skipped={nodeid: "known anomalous session abc absent from the local store"},
        xfailed=(),
        expected={},
        allowed_skips=allowed,
    ) == ()
    assert audit_run_skips(
        reported={nodeid},
        skipped={nodeid: "converted site"},
        xfailed=(),
        expected={},
        allowed_skips=allowed,
    ) == ("unexpected_skip: " + nodeid + " (reason: converted site)",)
