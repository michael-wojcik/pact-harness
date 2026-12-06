# P6 design — claim evidence, catalog truth, native-ask defer, co-existence witness

> Architect phase deliverable for milestone P6 (branch `p6-dsh-integration`, worktree `/Users/mj/Sites/pact-harness/.worktrees/p6-dsh-integration`).
> Status: **design complete, for CODE**. Design only — this file adds no product edit.
> Inputs: `docs/plans/p6-dsh-integration-plan.md` (IN_PROGRESS), `docs/preparation/p6-probes.md`, `docs/preparation/p6-lane-design.md`, `docs/preparation/p6-claim-inventory.md`.
> Host under design: DSH **0.2.2-rc.5** (all host citations are line references into the installed asar, not API contracts).
> Evidence classes (plan §Architecture): **A** harness-side CI unit/fake · **B** host-side but CI-reproducible through the real headless DSH runtime (scripted model, throwaway profile) · **C** host-internal, recorded real-app/manual run **with an artifact path**. A class-C claim is not proof until its artifact exists.

This document decides the exact shapes CODE implements. It does **not** restate the plan. Where a plan or PREPARE assumption is contradicted by the evidence, §8 records the correction; CODE implements this file, not the stale wording.

---

## 0. Decision record (binding on this design)

Three rulings from the orchestrator, 2026-12-05, supersede anything in the plan or the claim inventory that conflicts:

| # | Ruling | Consequence for this design |
|---|---|---|
| R1 | **Status vocabulary is exactly three values, one matrix, no parallel map**: `claimed` = adapter claims it AND a witness was actually run (class A or B) at the recorded rung; `unproven` = adapter claims it BUT no witness run/artifact exists (class C pending, or path-only witness); `declared-unsupported` = adapter does NOT claim it, documented in `unsupported.md`. The 7 non-claimed enum members are rows in the same matrix with that status. Drop `unsupported` and drop bare `declared` as statuses. | §1.2, §1.4, §1.5 |
| R2 | **CP6 is reserved for future NEW claims in P6.** The 23 existing rows record their evidence rung CP1–CP5 and are never stamped CP6. The doctor *prints* the rows (visibility), but CP6 stays defined-and-unused until the first new claim lands. The alternative (flip-after-render) is called out and rejected. | §1.3, §1.6 |
| R3 | **CP3–CP5 is the honest ceiling for the 23 rows**, per the claim inventory's rung readings. | §1.5 |

---

## 1. Claim-matrix SSOT (`docs/conformance/claim-matrix.json` + `conformance/claims.py`)

### 1.1 Why a new file and a new module

The matrix is the *capability-claim* record; it is **not** a second gate matrix. The rule is enforced structurally, not by convention:

- `docs/conformance/gate-matrix.json` keeps gate rows, promotion policy P1–P6, parity and witnesses (§`rows[].witness`, e.g. `:57-59`). It is the SSOT for **gates**.
- `claim-matrix.json` records **capabilities**: one row per `Capability` enum member (30 of them, `capabilities.py:27-66`), with the witness that exists today and the honest limit.
- No row key in the claim matrix may name a gate, a parity value, a promotion policy, or a gate mode. The evaluator rejects unknown row keys (§1.8), so duplicating gate semantics fails loudly rather than drifting.

A dedicated module `python/src/pact_harness/conformance/claims.py` mirrors the catalog module's architecture (`conformance/catalog.py`): read → evaluate → summarize; `cli.py` only wires and renders. This keeps the doctor and the test bound to one evaluator.

### 1.2 File schema (exact)

```json
{
  "schemaVersion": 1,
  "adapter": "dsh",
  "evidenceProfile": {
    "dshVersion": "0.2.2-rc.5",
    "profile": "pact",
    "agentPreset": null,
    "captureScope": "sdk-bindings",
    "at": "2026-12-02"
  },
  "capabilities": {
    "event.tool.pre": {
      "declaredBy": "python/src/pact_harness/adapters/dsh.py:70",
      "rung": "CP5",
      "evidenceClass": "A",
      "witnesses": [
        "adapters/dsh/test/worker.test.js (real vendored hook denies a real force-push through the DSH frame)",
        "adapters/dsh/test/approval.test.js (W-APR-1 gate modes; W-APR-2 ask round-trip)",
        "docs/conformance/gate-matrix.json (per-gate parity rows for this capability)"
      ],
      "honestLimit": "Only canonical-mapped tools are classified; an unmapped name passes through (tools.js:66-69) and a matcher keyed on an unknown canonical silently never fires.",
      "status": "claimed"
    }
  }
}
```

Fixed top-level keys — `schemaVersion`, `adapter`, `evidenceProfile`, `capabilities` — nothing else. The capability value **is** the map key (so the row carries 6 keys, not 7; the matrix is complete over the enum).

`evidenceProfile` is the **reference composition** the claims hold in: it mirrors the catalog's `observed` block (`tool-catalog.json:3-7`) and is the "profile condition" the doctor prints. A row whose evidence is only valid in a different composition (for example a class-B lane in a throwaway profile) must say so in its `honestLimit`; the evaluator cannot infer composition per row and does not pretend to.

- `profile` / `dshVersion` / `at`: required non-empty strings.
- `captureScope`: required, one of `sdk-bindings` · `global` · `agent` (same enum as the catalog `observed` block, §2.5).
- `agentPreset`: optional string; `null` (or absent) means the composition mounts tools at deployment scope.

Row schema — exactly these six keys:

| Key | Type | Rule |
|---|---|---|
| `declaredBy` | string | `<repo-relative path>:<line>` (or `<path> (section)` for docs-declared rows). Path must exist; the line must be a positive integer when present; and for a line-bearing row the cited line must carry the capability's content token `Capability.<NAME>` — path existence alone is not a traceable declaration (`claim_matrix_declared_by_mismatch`, §1.8). |
| `rung` | string | one of `CP1`…`CP6`; CP6 rejected while reserved (§1.6). |
| `evidenceClass` | string | one of `A`, `B`, `C`. |
| `witnesses` | array of strings | each entry `"<repo-relative path> (<what it proves>)"`; the path must exist. May be empty only for `unproven`. |
| `honestLimit` | string | required, non-empty. States what the claim does **not** cover, or exactly what artifact is missing. |
| `status` | string | `claimed` · `unproven` · `declared-unsupported` (R1). |

### 1.3 Rung semantics (CP1–CP6)

```
CP1 surface declared        the capability (or its non-claim) is named in a committed declaration
CP2 bridge consumption      the bridge registers/consumes the host surface that backs the claim
CP3 behavior witness        a test exercises the PACT behavior on the host-facing surface
CP4 degradation witness     a test exercises the failure/refusal direction (shadow, unreachable, unanswered)
CP5 declaration binding     a test binds the declaration/prose/code that asserts the claim
CP6 doctor visibility       the claim's row prints in `pact doctor` with rung, evidence class and profile condition
```

The rung is the **highest tier whose witness exists**, not a score. CP2 is currently unused (every claim reaches CP3); CP6 is reserved (R2). The ladder is capability-level: a CP5 row presupposes the behavior and degradation witnesses named in its own `witnesses`; where a claim has no degradation direction, `honestLimit` says so instead of the row claiming CP4 evidence it does not have. Rows at CP3 are exactly the five whose inventory entry carries an outstanding parity/degradation gap (R3):

| Rung | Rows | Why |
|---|---|---|
| CP5 | 18 | behavior + degradation + declaration binding all witnessed |
| CP3 | 5 | `control.tool.veto` (parity proven for 2 of 14 gate/policy rows only), `control.tool.ask` (ask can resolve unavailable→deny; no deliverable prompt guarantee), `control.turn.block` (`validate_handoff` has no control channel at `subagent/end`), `ui.notify` (in-context message, no host notification channel), `native.commands` (command body is prose; no host dispatch witness) |
| CP1 | 7 | the `declared-unsupported` non-claims (§1.5.2) |

### 1.4 Status semantics and invariants (R1)

| Status | Adapter claims it? | Required rung | Required evidenceClass | Required witnesses | Additional invariant |
|---|---|---|---|---|---|
| `claimed` | yes | CP3–CP5 | `A` or `B` | ≥ 1, at least one entry is a runnable test file (`python/tests/test_*.py` or `adapters/dsh/test/*.test.js`) or a lane script under `tools/` + an artifact under `docs/review/` | rung ≤ CP5 while CP6 is reserved |
| `unproven` | yes | CP1–CP5 | `C` | may be empty or path-only | `honestLimit` must contain the word `artifact` and name what is missing |
| `declared-unsupported` | **no** | CP1 | `A` | ≥ 1 (the docs binding test) | the capability text form `Capability.<NAME>` must appear in `docs/platforms/unsupported.md` |

`declared-unsupported` rows are class **A** on purpose: the thing being asserted is the *declaration* ("DSH does not claim this"), and `python/tests/test_docs_unsupported.py` binds that declaration to the enum and to the adapters' claims (`:92-110`, `:126-132`). That is a run CI assertion, not a manual artifact. This supersedes the inventory's illustrative `evidenceClass: "C"` sketch for `native.transcript` (inventory §6).

**Why `unproven` and `CP6` are both empty of rows:** the backfill must be honest before it is complete. Every one of the 23 claimed rows has a class-A or class-B witness run today; none has a class-C artifact. The empty status and the empty rung are *defined and enforced*, not decorative — the evaluator's invariants make both reachable only with real evidence (§1.8), and a future class-C claim lands as `unproven` on day one.

### 1.5 The backfill (30 rows)

#### 1.5.1 The 23 `claimed` rows

Values are the inventory's rows (`docs/preparation/p6-claim-inventory.md` §3), re-expressed in the exact schema. `declaredBy` is the adapter declaration line in `python/src/pact_harness/adapters/dsh.py:67-89`; witnesses are the families the inventory names, each written as `path (what it proves)`.

| # | Capability | Rung | Class | Witness families (paths) |
|---|---|---|---|---|
| 1 | `event.session.start` | CP5 | A+B | `adapters/dsh/test/event_coverage.test.js`; `adapters/dsh/test/lifecycle.test.js`; `tools/lifecycle-lane.sh` (adoption SessionStart) |
| 2 | `event.session.end` | CP5 | A+B | `adapters/dsh/test/adoption_reconcile.test.js` (G-51 at-most-once); `tools/lifecycle-lane.sh` |
| 3 | `event.prompt.submit` | CP5 | A | `adapters/dsh/test/event_coverage.test.js`; `adapters/dsh/test/wire.test.js` (pre-step injection ordering) |
| 4 | `event.tool.pre` | CP5 | A | `adapters/dsh/test/worker.test.js`; `adapters/dsh/test/approval.test.js`; `docs/conformance/gate-matrix.json` |
| 5 | `event.tool.post` | CP5 | A | `adapters/dsh/test/handoff_verify.test.js`; `adapters/dsh/test/tasks.test.js` |
| 6 | `event.tool.fail` | CP5 | A | `adapters/dsh/test/event_coverage.test.js`; `adapters/dsh/test/approval.test.js` |
| 7 | `event.agent.spawn.pre` | CP5 | A | `adapters/dsh/test/wire.test.js` (native_dispatch allow/deny matrix) |
| 8 | `event.agent.start` | CP5 | A+B | `adapters/dsh/test/event_coverage.test.js`; `tools/lifecycle-lane.sh`; `tools/orchestration-lane.sh` |
| 9 | `event.agent.stop` | CP5 | A+B | `adapters/dsh/test/event_coverage.test.js`; `adapters/dsh/test/lifecycle.test.js`; `tools/lifecycle-lane.sh`; `docs/conformance/gate-matrix.json` (validate_handoff parity blocked — honest limit) |
| 10 | `event.agent.idle` | CP5 | A+B | `adapters/dsh/test/event_coverage.test.js`; `tools/lifecycle-lane.sh` |
| 11 | `event.task.completed` | CP5 | A+B | `adapters/dsh/test/tasks.test.js`; `tools/lifecycle-lane.sh` (G-41 transitions) |
| 12 | `event.compact.post` | CP5 | A | `adapters/dsh/test/event_coverage.test.js`; `tools/lifecycle-lane.sh` |
| 13 | `event.turn.stop` | CP5 | A+B | `adapters/dsh/test/approval.test.js` (W-APR-1); `tools/lifecycle-lane.sh` |
| 14 | `control.tool.veto` | CP3 | A | `adapters/dsh/test/worker.test.js`; `adapters/dsh/test/approval.test.js`; `docs/conformance/gate-matrix.json` |
| 15 | `control.tool.ask` | CP3 | A | `adapters/dsh/test/approval.test.js` (W-APR-2) |
| 16 | `control.turn.block` | CP3 | A | `adapters/dsh/test/approval.test.js`; `docs/conformance/gate-matrix.json` |
| 17 | `ui.context.inject` | CP5 | A+B | `adapters/dsh/test/wire.test.js`; `tools/lifecycle-lane.sh` (agent-memory visible) |
| 18 | `ui.notify` | CP3 | A | `adapters/dsh/test/approval.test.js` (additive directive rows); `adapters/dsh/test/wire.test.js` |
| 19 | `native.task.board` | CP5 | A+B | `adapters/dsh/test/tasks.test.js`; `tools/lifecycle-lane.sh` |
| 20 | `native.messaging` | CP5 | A+B | `adapters/dsh/test/lifecycle.test.js`; `tools/lifecycle-lane.sh` (stop-send refusal, wake ledger) |
| 21 | `native.skills` | CP5 | A+B | `adapters/dsh/test/wire.test.js`; `tools/orchestration-lane.sh` |
| 22 | `native.commands` | CP3 | A | `adapters/dsh/test/wire.test.js` |
| 23 | `native.subagents.named` | CP5 | A+B | `adapters/dsh/test/wire.test.js`; `tools/orchestration-lane.sh` |

`honestLimit` is copied from the inventory's "Honest limit" column verbatim in substance, with the three inventory §7 corrections applied: `ui.notify` states it is an in-context message (no host notification channel); `control.tool.ask` states the fail-closed fallback (no answerer ⇒ `unavailable` ⇒ deny; `approval-policy never` ⇒ rejected); `event.session.end` states at-most-once (G-51).

**Evidence-class convention (reconciliation after CODE).** The table's `Class` column records the *witness families present*: `A+B` means the row has a harness-side witness and a class-B lane witness. The row schema carries exactly one `evidenceClass` (§1.2), so every backfilled `claimed` row is stamped **A** — the conservative class, because every one of the 23 rows has a harness-side CI witness — and the class-B family remains named in the row's `witnesses` (the `tools/*-lane.sh` entries). No schema change: one class per row is the contract; the plural-family fact lives in the witness list and in this convention.

#### 1.5.2 The 7 `declared-unsupported` rows

Each row carries `rung: "CP1"`, `evidenceClass: "A"`, `declaredBy: "docs/platforms/unsupported.md (capability row)"`, witnesses `python/tests/test_docs_unsupported.py (capability row bound to the enum and to adapter claims)` + `docs/platforms/unsupported.md (canonical declaration)`, and an `honestLimit` naming the consequence the docs row states.

`event.compact.pre`, `ui.compact.instructions`, `native.transcript`, `native.instruction_file`, `control.tool.cancel`, `control.turn.steer`, `control.spawn.inject`.

Test-enforced completeness: the matrix key set **equals** the set of all `Capability` values (30); `claimed` and `unproven` are both **subsets of** `get_adapter("dsh").capabilities.capabilities`, they are disjoint, and their union **equals** the adapter's declared set — a declared capability may be `unproven` while its class-C artifact is pending, and it may not be `declared-unsupported` (§1.10).

### 1.6 CP6 reserved (R2) — the rejected alternative

**Decision:** the 23 rows record CP1–CP5; `rung: "CP6"` is rejected by the evaluator while `CP6_RESERVED = True` in `claims.py`. The doctor render (§1.9) is the CP6 *mechanism*, landed and exercised, but no claim is stamped CP6 in P6.

**Why:** CP6 is the top of the ladder and the plan reserves it for the first *new* capability claim — the rung a claim must reach before it may be claimed at all ("a member may exist unclaimed; it is claimed only at CP6", plan §Design Approach). Backfilling CP6 onto existing claims would convert an evidence statement into a mechanical upgrade: once the doctor prints a row, every row would flip, which says nothing about the claim's evidence and would make the rung non-falsifiable.

**Rejected alternative — "flip after render":** stamp CP6 on every row in the same commit that lands the doctor render, because CP6's requirement ("the row prints") is then satisfied. Rejected because (a) it collapses CP6 into a rendering fact, not an evidence fact; (b) it would make the ladder non-monotonic in meaning (CP5 evidence + a render line ⇒ CP6, regardless of whether the render ever ran in CI); (c) the plan's own risk row wants the backfill to *expose* claims without witnesses, not to promote them.

**Reversibility:** when the first new claim lands, CODE flips `CP6_RESERVED = False`, adds that claim's row at CP6 only after the doctor render is exercised in CI, and the test's CP5 ceiling becomes conditional on the constant. No schema change is needed.

### 1.7 Evidence-class rules

- **A** — harness-side test (fake host, real harness code) or a real vendored-hook invocation through the DSH frame. Always runnable in CI.
- **B** — real headless DSH runtime, throwaway profile, scripted model (the `tools/lifecycle-lane.sh` precedent). CI-reproducible; the *scripted parts* are disclosed (model, user answers, reviewer verdict) and everything asserted is a real platform reaction.
- **C** — real app/GUI or an authenticated external service, recorded with an artifact path (`docs/review/p6-*.md`). A class-C row may only be `unproven` until the artifact exists. This is why no row claims C in the backfill and why `unproven` exists at all.

The evaluator enforces the status↔class invariants (§1.4) — a `claimed` row must be class A or B, an `unproven` row class C, a `declared-unsupported` row class A — and refuses `evidenceClass: "C"` on a `claimed` row, which keeps a class-C claim `unproven` until its artifact lands. It does **not** infer a row's class from the shape of its witness paths: the class is a declared, review-audited field, and only the witness *path existence* (plus the runnable-witness rule for `claimed`, §1.8) is machine-checked.

### 1.8 `conformance/claims.py` — module contract

```python
"""Capability-claim SSOT: one row per Capability, evidence-bound."""
CLAIM_MATRIX_RELATIVE = Path("docs") / "conformance" / "claim-matrix.json"
CP6_RESERVED = True  # flip with the first NEW claim; see docs/architecture/p6-design.md §1.6
STATUSES = frozenset({"claimed", "unproven", "declared-unsupported"})
RUNGS = ("CP1", "CP2", "CP3", "CP4", "CP5", "CP6")
EVIDENCE_CLASSES = frozenset({"A", "B", "C"})
SCOPES = frozenset({"sdk-bindings", "global", "agent"})
_ROW_KEYS = frozenset({"declaredBy", "rung", "evidenceClass", "witnesses", "honestLimit", "status"})

class ClaimMatrixError(PactHarnessError): ...          # unreadable / not an object (mirrors ToolCatalogError)

@dataclass(frozen=True, slots=True)
class ClaimRow:   # capability, declared_by, rung, evidence_class, witnesses, honest_limit, status
    def to_dict(self) -> dict[str, object]: ...

@dataclass(frozen=True, slots=True)
class ClaimReport:
    rows: tuple[ClaimRow, ...]
    failures: tuple[str, ...]
    warnings: tuple[str, ...]
    summary: dict[str, object]      # see below

def evaluate_claim_matrix(
    payload: Mapping[str, Any],
    *,
    declared: Collection[str],        # the adapter's claimed capability values
    repo_root: Path,
    unsupported_doc: str,             # docs/platforms/unsupported.md text
    adapter_id: str,                  # the adapter this matrix is evaluated for
) -> ClaimReport: ...

def summarize(report: ClaimReport) -> dict[str, object]: ...
```

Failure tokens (stable; the doctor prints them and the test asserts them):

| Token | Condition |
|---|---|
| `claim_matrix_schema_invalid: <detail>` | wrong `schemaVersion`, missing/typed `adapter` or `evidenceProfile` field, `capabilities` not an object |
| `claim_matrix_unknown_capability: <key>` | key is not a `Capability` value |
| `claim_matrix_missing_capability: <key>` | a `Capability` value has no row |
| `claim_matrix_adapter_mismatch: <key>` | `claimed`/`unproven` for a capability the adapter does not claim; or `declared-unsupported` for one it does |
| `claim_matrix_adapter_id_mismatch: <declared> != <evaluated>` | the matrix's `adapter` field does not name the adapter it is evaluated for (N5) |
| `claim_matrix_unknown_field: <key>.<field>` | a row carries a key outside `_ROW_KEYS` (this is also the anti-gate-matrix-duplication guard) |
| `claim_matrix_bad_enum: <key>.<field>=<value>` | status/rung/class/scope outside its enum |
| `claim_matrix_invariant: <key> <detail>` | R1/R2 cross-field rules (§1.4, §1.6) |
| `claim_matrix_witness_missing: <key> <path>` | a witness path does not resolve inside the repo |
| `claim_matrix_declared_by_mismatch: <key> <path>:<line>` | the cited declaration line does not carry the capability's content token `Capability.<NAME>` — the pointer resolves but names a different declaration |
| `claim_matrix_declared_unsupported_unbound: <key>` | the capability text form is not in `unsupported.md` |

Warnings (never errors): `claim_matrix_unproven: <key>` (honest state, not a defect), `claim_matrix_class_c_pending: <key>` (a row whose honestLimit names a missing artifact).

Summary shape: `{"rows": int, "claimed": int, "unproven": int, "declared_unsupported": int, "rungs": {"CP1": int, ...}, "evidence_profile": {...}}`.

**Witness resolution:** an entry is `"<path> (<what>)"`; the evaluator splits at the first `" ("`, asserts the path exists relative to the repo root, and asserts the parenthetical is non-empty. Runnable-test detection for `claimed`: path matches `python/tests/test_*.py` or `adapters/dsh/test/*.test.js`, **or** (`tools/*.sh` **and** at least one other witness under `docs/review/`). This proves the witness *exists and is collectable*, not that CI ran it — CI is the enforcement (honest limit stated here).

### 1.9 Doctor render spec

Wiring in `cli.py`, mirroring the catalog block exactly (`cli.py:747-773`):

- Gate: `if adapter == "dsh" and root is not None and implemented:` (same condition as the catalog).
- Declaration: `DshAdapter.claim_matrix = "docs/conformance/claim-matrix.json"` (new class attribute next to `tool_catalog` at `dsh.py:57`). A wheel without the docs tree gets a **warning** `claim matrix unavailable: <path>` (`ClaimMatrixError` → warning, mirroring `ToolCatalogError` at `cli.py:768-769`), never a crash.
- Report → `failures` become doctor **errors**, `warnings` become doctor **warnings**; payload key `"claim_matrix": summarize(...) | None`.

Text block, printed after the gate-matrix rows and before `activation` (i.e. alongside `tool catalog` at `cli.py:972`):

```text
claim matrix : 30 rows (23 claimed, 0 unproven, 7 declared-unsupported); rungs CP3 5 / CP5 18; evidence profile pact @ 0.2.2-rc.5, sdk-bindings capture
  event.session.start          CP5  A  claimed
  event.session.end            CP5  A  claimed
  ...
  control.tool.veto            CP3  A  claimed
  ...
  native.transcript            CP1  A  declared-unsupported
```

- One row line per matrix row, 30 lines, format `  <capability padded to 28> <rung> <class> <status>`. This is the CP6 *mechanism* exercised end-to-end (R2: no row is stamped CP6 by it).
- The header line prints the **profile condition** from `evidenceProfile`; that is the "profile condition" the plan's observability story requires, and it is the one field that stops a claim from silently describing a different composition.
- `pact doctor --json` carries the full rows anyway; the text block is not the machine surface.

### 1.10 Test binding — `python/tests/test_claim_matrix.py`

The plan's requirement, made exact:

1. `test_every_dsh_claim_has_a_row_with_witness_class_and_limit` — evaluate the committed file with `declared = {c.value for c in DshAdapter.capabilities.capabilities}`: zero failures; every `claimed` row has ≥1 runnable witness, a non-empty `honestLimit`, and class A/B.
2. `test_the_matrix_is_complete_over_the_enum` — key set == `{c.value for c in Capability}` (30); no unknown keys.
3. `test_claimed_rows_carry_a_run_witness` — per-row: at least one runnable-test witness exists on disk.
4. `test_no_backfilled_row_exceeds_cp5` — every rung ≤ CP5 while `CP6_RESERVED`; mutating a row to CP6 yields `claim_matrix_invariant`.
5. `test_declared_unsupported_rows_are_not_claimed_and_are_documented` — `declared-unsupported` ⟺ not in adapter claims; `Capability.<NAME>` present in `unsupported.md`; plus the partition of the declared set: `claimed ⊆ declared`, `unproven ⊆ declared`, `claimed ∩ unproven = ∅`, `claimed ∪ unproven = declared`. A declared capability may be `unproven` while its class-C artifact is pending; it must not be dropped or re-labelled `declared-unsupported` to preserve a claimed-equals-declared equality.
6. `test_status_vocabulary_is_exactly_three` — the enum and the file's values agree (R1); a row with `status: "unsupported"` or `"declared"` fails `claim_matrix_bad_enum`.
7. `test_the_adapter_declares_the_matrix_it_ships` — `DshAdapter.claim_matrix` path exists in the checkout (mirrors `test_dsh_adapter.py:135-147`).
8. `test_a_deleted_witness_or_upgraded_rung_is_red` — mutation control on a `deepcopy` of the real payload: deleting one witness path and upgrading one row to CP6 each surface their token. Deterministic proof that the binding bites (the `test_docs_claims.py:214-222` precedent).

Doctor-render binding: `python/tests/test_cli_extra.py` gains `test_doctor_reports_the_claim_matrix` (payload: `claim_matrix["summary"]["claimed"] == 23`, `declared_unsupported == 7`, `failures == []`; text: `"claim matrix : "` present and one known row line present), using the existing doctor harness in that file (`:225-270`).

### 1.11 Honest limits of the claim matrix itself

- It records evidence **as declared**; the evaluator proves paths exist and tests are collectable, never that a given witness actually proves the claim. The mutation controls and code review are the guard.
- Rung assignment for the 23 rows is the inventory's adjudication (R3); the matrix does not re-derive it. Re-adjudication is a review act, not a test act.
- The profile condition is one header, not per row; a row that depends on a different composition must say so in `honestLimit` (enforced only by review, not by the evaluator).

---

## 2. Catalog: the `exit_plan_mode` row, `nativeAsk`, the observed block, and the capture repair (P6-0)

### 2.1 `exit_plan_mode` row (exact)

Insert into `adapters/dsh/lib/tool-catalog.json` `tools[]` (alphabetical position is not enforced; keep native-name grouping):

```json
{
  "native": "exit_plan_mode",
  "canonical": "ExitPlanMode",
  "mutating": false,
  "channel": "tool",
  "policy": "exempt",
  "gate": null,
  "appliesTo": ["dsh"],
  "availability": "packaged",
  "evidence": "source",
  "nativeAsk": true,
  "reason": "native plan review: the host asks the human for approval and owns the interaction, so PACT must not render a second ask (G-16); the tool is registered unconditionally but admitted only while host plan mode is active (dsh-plan-mode/src/index.ts:280, :375)"
}
```

- `packaged`, never `live`: the committed snapshot is the PTC SDK-binding list (`tool-catalog.json:8-65`, 52 names) and an `exit_plan_mode` name is not in it; `catalog.py:293-295` fails any `live` row absent from the snapshot. The truthful observed metadata (§2.5) is what makes this structural, not an apology: an SDK-binding snapshot cannot witness a preset-scoped host tool.
- No `declaredOnly` flag: `declaredOnly` means "a snapshot name whose observation could not be taken" (`catalog.py:80-82`, `:286-290`); `exit_plan_mode` is not a snapshot name, so the flag would misstate the reason. The reason is scope, stated in `reason`.
- **The canonical binding arrives for free:** `adapters/dsh/test/tool_catalog.test.js:255-274` binds `canonicalize(row.native) === row.canonical` for every non-dispatch, non-declaredOnly row. `tools.js:52` already maps `exit_plan_mode → ExitPlanMode`, so the row joins the existing B1 bind. **No new canonical test is written**; the plan's "no test binds that mapping" is corrected in §8-C2.
- Row count 63 → 64; the row-count pin (`tool_catalog.test.js:299`) and the docs count (`docs/platforms/dsh.md:334`) are updated in the same commit (§9).

### 2.2 `nativeAsk` schema

- **Catalog field:** `nativeAsk: true` on the row. It is a *documentation/binding artifact*, not a runtime input: the bridge never reads `tool-catalog.json` (design A8, restated at `catalog.py:15-18`).
- **Python validator** (`conformance/catalog.py`):
  - `_ROW_KEYS` (`:42-56`) gains `"nativeAsk"`; otherwise `_row_from_dict` reports `catalog_schema_invalid: tools[exit_plan_mode] has unknown field(s) nativeAsk` (`:363-368`).
  - `CatalogRow` (`:66-98`) gains `native_ask: bool = False`; `to_dict()` includes `"nativeAsk": True` **only when true** (the `declaredOnly` precedent, `:97`).
  - `_row_from_dict` validates the type exactly like `declaredOnly` (`:393-396`): non-boolean ⇒ `catalog_schema_invalid: tools[<native>].nativeAsk must be a boolean`.
  - Invariant: `nativeAsk == true` requires `channel == "tool"`, `policy == "exempt"` and a null `gate` ⇒ else `catalog_schema_invalid: tools[<native>].nativeAsk requires channel "tool"` / `requires policy "exempt"` / `requires a null gate`. A dispatch channel or the PTC transport cannot be a native-ask surface, and a gated row would silently drop the gate's ask: the host owns the interaction, so a native-ask row is exempt and gateless. The JS binding test asserts both properties next to the two-way set bind.
- **JS binding:** `NATIVE_ASK_TOOLS` in `adapters/dsh/lib/decisions.js` is the runtime source of truth; `adapters/dsh/test/tool_catalog.test.js` binds it to the catalog in **both directions**, exactly as `DISPATCH_CHANNELS` is bound (`:130-136`, constant at `decisions.js:31-37`):

```js
export const NATIVE_ASK_TOOLS = Object.freeze(['exit_plan_mode']);
```

```js
test('the runtime native-ask set is exactly the catalog nativeAsk rows (G-16)', () => {
  const declared = rows.filter((row) => row.nativeAsk === true).map((row) => row.native).sort();
  assert.deepEqual(declared, [...NATIVE_ASK_TOOLS].sort());       // no row without runtime rule
  for (const name of declared) {
    assert.equal(rowsByNative.get(name)?.channel, 'tool');
    assert.equal(rowsByNative.get(name)?.canonical !== null, true); // the ask rule keys on native, but the mapping must exist
  }
});
```

**Commit placement:** the constant and the row land together in commit 1 (the row is meaningless without the binding test, and the binding test imports the constant). The defer *rule* (§4) lands in commit 2.

### 2.3 Capture repair (`adapters/dsh/index.js`)

Two defects, one root cause (probes §3.2): the capture inspects the deployment-global view, and the record writer re-captures globally and clobbers a richer capture.

**2.3.1 `captureToolCatalog(ctx, agent = null)`** (replaces `:220-233`):

```js
export function captureToolCatalog(ctx, agent = null) {
  const tools = safeService(ctx, 'tools');
  if (!tools || typeof tools.definitions !== 'function') return null;
  try {
    const definitions = agent ? tools.definitions(agent) : tools.definitions();
    const names = (Array.isArray(definitions) ? definitions : [])
      .map((definition) => definition?.name)
      .filter((name) => typeof name === 'string' && name !== '')
      .sort();
    return { capturedAt: new Date().toISOString(), scope: agent ? 'agent' : 'global', names };
  } catch {
    return null;
  }
}
```

The scope travels with the capture so the doctor can qualify drift (§2.6). No behaviour change when `agent` is null (init-time fallback).

**2.3.2 `agent/created` (`:1848-1868`) — lead-only capture:**

```js
const isLead = payload?.agent && events.roleOf(ctx, payload.agent) === 'lead';
if (isLead) {
  const capturedTools = captureToolCatalog(ctx, payload.agent);
  if (capturedTools) { deps.activation = { ...(deps.activation ?? {}), tools: capturedTools }; deps.recordActivation?.(); }
}
```

- **Lead-only by design** (probes §3.4 step 2): the record is a single shared file; a subagent's preset can differ, so letting it write would make the doctor's live set depend on which agent was created last. Crucially, a subagent creation must **not** call the unscoped capture either — calling `captureToolCatalog(ctx)` there would *downgrade* the record to the global subset. When the agent is not the lead, the handler does not capture at all.
- Init-time `record()` (`:2184`) still captures the global view; the file is therefore always written (the documented no-model proof, `docs/platforms/dsh.md:80-94`).
- Optional (P6-0-O1, deferrable): re-record on `tools/change` for the lead agent — `ctx.on('tools/change', ...)` → recapture + `record()`, debounced to one write per tick. Acceptance: a `wire.test.js` case that emits `tools/change` after the agent/created capture and asserts the record's names follow the new definition set. If it slips, the design's guarantees still hold; only preset switches mid-session can leave a stale record.

**2.3.3 Precedence fix in `buildActivationExtras` (`:269-286`):**

```js
export function buildActivationExtras(ctx, settings = {}, options = {}) {
  const capturedTools = captureToolCatalog(ctx);           // init-time global fallback only
  return {
    ...,
    tools: options.tools ?? capturedTools ?? null,         // was: capturedTools ?? options.tools ?? null
    ...
  };
}
```

This matches the existing doc comment's stated intent (`:261-268`): "`apply()` passes the previous capture as `options.tools` so an unmounted service at plugin load cannot erase a later, richer capture." Without the flip, the `agent/created` capture is clobbered by the next `record()` (`activationExtra` at `:2165-2172` passes `deps.activation?.tools`; the writer at `:2174-2184` re-runs from late-init callbacks `:2218-2254`).

**2.3.4 Record shape.** `tools` becomes `{capturedAt, scope, names}` (scope added). Older records without `scope` must be tolerated everywhere (doctor + catalog): a missing scope is "unknown", not "global" (§2.6).

### 2.4 What the repair must NOT change

- `names` stay the same shape (array of strings) — `cli.py:759-763` reads `activation["tools"]["names"]` verbatim; keep that read working, then pass the scope.
- The activation record's documented keyless-proof recipe (`docs/platforms/dsh.md:80-94`) is unchanged: the file is still written at `apply()` and still contains mode/pid/activatedAt.
- No ABI change, no new event kind, no capability member.

### 2.5 Observed block (truthful composition metadata)

`tool-catalog.json:3-7` becomes:

```json
"observed": {
  "dshVersion": "0.2.2-rc.5",
  "profile": "pact",
  "agentPreset": null,
  "captureScope": "sdk-bindings",
  "at": "2026-12-02"
}
```

Semantics (the design decision): `observed` describes **the composition the committed snapshot was observed in**, not "the last time the doctor ran".

- `captureScope` enum: `sdk-bindings` (the PTC SDK tool-binding list, the current snapshot source — `tool-catalog.json:10`) · `global` (`tools.definitions()` unscoped) · `agent` (`tools.definitions(agent)` at a preset-bound agent).
- `agentPreset`: optional string/`null`; `null` means deployment-scoped mounting.
- **Validator** (`catalog.py:192-220`): required non-empty `dshVersion`, `profile`, `at`, `captureScope`; `captureScope` validated against the enum via a new `OBSERVED_SCOPES` frozenset; `agentPreset`, when present, must be a string or null.
- **Why this is load-bearing:** an `sdk-bindings` observation can never witness a preset-scoped host tool. That is the structural reason `exit_plan_mode` is `packaged` and not `live`, and it is now recorded in the catalog rather than argued in prose. A live flip requires a *snapshot regeneration* from an `agent`-scope capture with a recorded artifact — explicitly **out of P6 scope** (§2.8).
- **Doctor cross-check:** when both the catalog `observed.captureScope` and the activation record's `tools.scope` are known and are `global`/`agent` (not `sdk-bindings`), a mismatch emits warning `catalog_observed_scope_mismatch: catalog=<x> activation=<y>`. Today this cannot fire (catalog is `sdk-bindings`); it exists so a future re-stamp cannot silently describe a different composition.

### 2.6 Live-drift qualification (one structural warning, not 30)

`catalog.py`'s drift check (`:297-303`) gains an optional `live_scope`:

```python
def evaluate_catalog(payload, *, matrix=None, live_tools=None, live_scope=None) -> CatalogReport
```

- `live_scope == "agent"` → per-row `catalog_tool_not_live: <native>` warnings exactly as today (the drift signal is meaningful for the first time).
- `live_scope == "global"` → **one** warning naming the missing rows: `catalog_capture_global_scope: the activation record captured the deployment-global view; {N} catalog row(s) marked live are absent from the deployment-global capture (agent-scoped in a preset-based profile is the expected cause, not a determined per-row cause): {comma-separated native names}` — the per-row flood is suppressed, and the cause is stated as expected rather than determined.
- `live_scope is None` (legacy record) → today's per-row behaviour plus note `catalog_capture_scope_unknown: the activation record predates the scope field`.
- `live_tool_not_in_catalog` (unknown tools) is unaffected in every branch.

`cli.py` passes `live_scope=activation["tools"].get("scope")` at `:759-767`. `evaluate_catalog_path` gains the same keyword-only parameter and forwards it.

### 2.7 Tests and pins for §2

- `adapters/dsh/test/tool_catalog.test.js`: rows 63 → **64** (`:299`); snapshot **52 unchanged** (`:301`); observed assertions (`:45-58`) gain `captureScope` ∈ enum and `agentPreset` null-or-string; new nativeAsk binding test (§2.2).
- `adapters/dsh/test/wire.test.js`: two new cases — (a) fake tools service where `definitions()` returns the global subset and `definitions(agent)` returns global+preset; assert the `agent/created` record contains `exit_plan_mode` and a core tool **and** `scope: "agent"`; (b) after a subsequent `record()`, the agent-scoped set survives (guards the precedence regression). RED-before-GREEN: both fail against today's code.
- `python/tests/test_tool_catalog.py`: fixture `observed` (`:144`) gains `captureScope`; new cases — `nativeAsk` non-boolean failure, `nativeAsk` on a dispatch channel failure, unknown-key failure; drift-scope cases (agent → per-row; global → one structural warning; unknown → legacy).
- `python/tests/test_cli_extra.py`: catalog summary assertions (`:247-248`) stay valid (`declared >= 50`, `unverified == 2`; the new row is `evidence: source`); the fake-activation drift test (`:437-439`) keeps working because its record has no scope (legacy branch) — assert the legacy note alongside it.
- `docs/platforms/dsh.md:334-336`: "60 rows at the P5 close (62 once …)" → "64 rows (51 live, 9 packaged, 4 bridge) over the 52-name PTC bindings snapshot", plus `nativeAsk`/observed-scope prose. Note the gate-matrix block in that file is machine-rendered (`test_gate_matrix.py:168-173`) and must not be edited by hand.

### 2.8 Fallback if the repair slips (declared-only, exact)

If CODE cannot land §2.3 in P6-0, the fallback is **not** "row it live anyway":

1. Keep the `exit_plan_mode` row `availability: "packaged"` and add to `reason`/`docs/platforms/dsh.md`: "the activation capture inspects the deployment-global view; in a preset-based profile every model-facing tool is agent-scoped, so the observed set is a structural subset".
2. Do **not** add `captureScope` semantics that imply an agent observation; stamp `captureScope: "sdk-bindings"` (unchanged truth) and state the 30 `catalog_tool_not_live` warnings are one known false-positive class.
3. The claim matrix is unaffected (no capability claim depends on the capture); `exit_plan_mode`'s CP rung decision is §2.1's, independent of the repair.

The fallback is honest but loses the live-drift signal for 30 rows, which is why §2.3 is the recommendation and the plan's preferred path.

---

## 3. DSH-only availability state (`test_docs_unsupported.py`)

### 3.1 Why a third state, and why it is not a new claim

`unsupported.md` is today the canonical statement of what PACT does not claim (`test_docs_unsupported.py:1-18`). Its availability vocabulary has exactly two enforced branches (`:96-110`): "No adapter claims it" (absent everywhere) and "Claude Code only…" (claimed by Claude, not DSH). There is **no** branch for "DSH claims it, Claude Code does not". That branch is required *before* the first DSH-only claim can be documented honestly, but **P6 lands no such claim**: the adapter's 23 claims are a subset of Claude's 27 (verified: `dsh ⊆ claude`, difference empty today), so the state ships as validator infrastructure plus the docs structure it binds.

Design rule: the state is **bidirectional and general**, not a special case for a hypothetical row.

### 3.2 Parser design

Replace the string sniffing in `_assert_availability` with a pure classifier + one enforced table:

```python
AVAILABILITY_DIRECTIONS = {
    "No adapter claims it": "absent",          # absent from every adapter
    "Claude Code only": "claude-only",         # claimed by claude, not dsh
    "DSH only": "dsh-only",                    # claimed by dsh, not claude
}

def _availability_direction(availability: str) -> str:
    """Map an availability phrase to its enforcement direction.

    The phrase may carry a qualifier after the first ';' (e.g. "Claude Code
    only; DSH declared unsupported"); the leading family decides, and an
    unknown leading family is a test failure, never a silent pass.
    """
```

`_assert_availability(capability, availability)` then dispatches on the direction:

| Direction | Assertions (both directions, always) |
|---|---|
| `absent` | capability not claimed by any adapter |
| `claude-only` | capability in Claude claims **and** not in DSH claims |
| `dsh-only` | capability in DSH claims **and** not in Claude claims |

Unknown leading phrase ⇒ `AssertionError` naming the row. The two existing branches keep their current semantics; `dsh-only` is new.

### 3.3 Docs rows

- `docs/platforms/unsupported.md:12-13` ("Enumeration basis …") gains one sentence: the availability column supports three directions, and a row whose surface is claimed on DSH but not Claude Code is written `DSH only` and bound by the test. The enum basis ("30 values", `:13`) is unchanged — no capability is added.
- **No DSH-only row is added in P6** (there is no such capability). The row template is specified for the first one:

  ```text
  | <Surface> | capability | `Capability.<NAME>` | DSH only | <what Claude Code does instead / why it is absent there> |
  ```

- `docs/platforms/claude-code.md:85-87` currently ends "claims the most surfaces, not all of them. Everything PACT does not claim on any host is declared canonically in unsupported.md". Append the host-direction statement the validator needs:

  ```text
  Claude Code does not claim every surface the harness supports. A surface that is
  claimed on DSH but not here is stated as **DSH only** in
  [unsupported.md](unsupported.md), and that statement is bound by
  `python/tests/test_docs_unsupported.py`. There are no such surfaces today.
  ```

### 3.4 Tests

- `test_every_row_has_a_known_kind` and the capability-row binding stay (`:113-132`).
- New `test_availability_directions_are_exhaustive`: the classifier returns one of the three directions for every row; an unknown phrase is an error (mutation control: inject a row with `"Windows only"` into a parsed copy and assert the failure).
- New `test_dsh_only_rows_are_bound_both_ways`: for each `DSH only` row (empty today), assert DSH claims it and Claude Code does not. The test is *non-vacuous today* because the parser unit test below covers the direction with an in-memory fixture.
- New `test_the_dsh_only_direction_is_enforced`: call the direction predicate with a synthetic capability/adapter mapping (pure function on `_assert_availability` via a small fake claims map injected by monkeypatch) and assert both the positive and the negative branch. This is what proves the new state bites without inventing a capability.
- Mutation control: a `Claude Code only` row whose capability DSH claims must fail (already the current behaviour) and a `DSH only` row whose capability Claude claims must fail (new).

### 3.5 Honest limit

The third state is infrastructure with an empty row set in P6. That is deliberate: the plan's Q1 decided no new capability claim lands. The alternative — inventing a DSH-only surface to exercise the state — would be a false claim; the plan's evidence-first posture forbids it. What is proven today is the *mechanism* (classifier + direction + mutation control), and the docs sentence that makes the convention discoverable.

---

## 4. G-16 native-ask defer rule (P6-1)

### 4.1 Runtime contract

```js
// lib/decisions.js — the runtime source of truth (the catalog is evidence, not config)
export const NATIVE_ASK_TOOLS = Object.freeze(['exit_plan_mode']);

/** True when the host owns the ask for this tool (G-16). */
export function isNativeAskTool(native) {
  return typeof native === 'string' && NATIVE_ASK_TOOLS.includes(native);
}

/**
 * Defer a PACT ask on a native-ask tool: return the "continue to next listener"
 * outcome (decision: null) and a marker for the caller to log.
 * A deny is NOT a defer and must never be turned into one.
 */
export function deferNativeAsk(decision, native) {
  if (decision?.kind !== 'ask') return null;
  if (!isNativeAskTool(native)) return null;
  return { decision: null, shadowed: null, deferred: { tool: native, reason: 'native-ask' } };
}
```

`deferNativeAsk` is pure (no settings, no host) so W-APR-3 is a plain unit test.

### 4.2 Call site (`index.js` `tools/pre-execute`, after `:1777-1783`)

```js
const envelope = await ask(deps, settings, event);
const { decision, shadowed } = decisions.decidePre(
  decisions.visibleDirectives(envelope.directives ?? [], settings),
  settings,
);
if (shadowed) deps.logger?.warn?.(`pact-dsh: ${shadowed}`);
const deferred = decisions.deferNativeAsk(decision, event?.tool?.native);
if (deferred) {
  deps.logger?.info?.(`pact-dsh: deferred PACT ask on ${deferred.deferred.tool} (native ask)`);
  return next();
}
return decision ?? next();
```

Ordering is load-bearing: `decidePre` runs first, so an enforced deny has already returned and can never be seen by the defer. The defer only rewrites an existing `ask` into "no pre-execute decision", which lets the tool body run and render the host's own plan review. The log is `info` (a defer is the designed behaviour, not a warning); a deny stays a deny with its existing warn/deny path.

### 4.3 Why not inside `decidePre`, and why not a gate

- `decidePre` is a pure directives→decision function ("the bridge never invents a verdict", `decisions.js:1-8`); it does not know the tool. Making it take the tool would blur the rendering boundary and change the signature every approval fixture calls (`approval.test.js` W-APR-1/2 call it with two arguments).
- The defer is **not** a gate: no gate declares, enforces, or witnesses it; it is a property of a tool row (`nativeAsk`) whose runtime copy is a constant. Adding a gate would put it in the gate matrix and imply a mode, a parity and a doctor row — all false.

### 4.4 Deny precedence proof table (W-APR-3 cases)

| Case | Envelope | Tool | `decidePre` | `deferNativeAsk` | Final |
|---|---|---|---|---|---|
| 1 | ask from any gate | `exit_plan_mode` | `{kind: ask}` | `{decision: null, deferred}` | `next()` — host ask renders |
| 2 | ask from any gate | `web_fetch` | `{kind: ask}` | `null` | `{kind: ask}` — unchanged |
| 3 | enforced deny | `exit_plan_mode` | `{kind: deny}` | `null` (not an ask) | **deny** |
| 4 | enforced deny + ask (synthetic both, not host-reachable today) | `exit_plan_mode` | `{kind: deny}` (G-47 ordering, `decisions.js:184-190`) | `null` | **deny** |
| 5 | ask whose gate is `off` (dropped by `visibleDirectives`, `:130-134`) | `exit_plan_mode` | `null` | `null` | `next()` — no ask, no defer marker |
| 6 | unenforced (shadow) deny only | `exit_plan_mode` | `{decision: null, shadowed}` | `null` | allow + shadow log — unchanged |
| 7 | no directives | any | `null` | `null` | `next()` |

Case 4 is the invariant the plan cares about: "a PACT deny must never become a defer". It is not host-reachable today (the Python fold drops an ask when a refusal is present, `decisions.js:191-195`), which is exactly why the fixture synthesises it.

### 4.5 Interaction with the existing approval fixtures

- W-APR-1 (gate modes: deny rendered only when enforced) and W-APR-2 (`bootstrap_gate` ask round-trip) are **unchanged**: they exercise non-native tools, so `deferNativeAsk` returns `null`. The rule is additive and its blast radius is the single catalogue member.
- A real PACT ask on `exit_plan_mode` cannot be produced end-to-end today: no gate's matcher covers `ExitPlanMode`, and the degraded `bootstrap_gate` allowlist *allows* it (`bootstrap_gate.py:145-150`). So the deny leg and the ask leg are both class-A fixtures on `decidePre`+`deferNativeAsk` (the ask leg is also exercised at the sink by `wire.test.js`'s W-APR-3 sink case). The class-B lane's zero `approval/asked` result is **not** evidence of the defer — no PACT ask is producible on that path, so there is nothing it could observe being deferred. What the lane witnesses is the *premise*: one real host-native plan-review ask fires and is answered, and PACT renders no ask of its own there.

### 4.6 W-APR-3 fixture (`adapters/dsh/test/native_ask.test.js`)

Structure: import `decidePre`, `deferNativeAsk`, `visibleDirectives`, `NATIVE_ASK_TOOLS`; build envelopes as `{directives: [...]}`; run each row of §4.4 through the real pipeline (`visibleDirectives` → `decidePre` → `deferNativeAsk`); assert the final outcome and, for case 1, that the deferred marker names the tool.

RED-before-GREEN controls (documented in the file header, executed by TEST/QA):
- Return `{decision: null}` for every ask (drop the tool check) ⇒ case 2 fails (ask disappears).
- Make `deferNativeAsk` fire on denies ⇒ case 3 fails.
- Remove `exit_plan_mode` from `NATIVE_ASK_TOOLS` ⇒ case 1 fails **and** the catalog binding test fails.

### 4.7 Honest limits

- Class A proves the bridge's rendering, not the user's experience: the native ask exists only in the host. The class-B lane proves one scripted-answerer user-questions-request with `intent.kind=plan-review` and zero `approval/asked`; the GUI rendering is class C (§5.4 artifact).
- The no-swallow promise is scoped to PACT-originated asks on branches where PACT runs. Under `approval-policy never`, auto-review can deny before the bridge (`p6-lane-design.md` §7 P6) — declared, not a defect.
- A future native-ask tool needs both a catalog row and a `NATIVE_ASK_TOOLS` entry; the binding test makes a one-sided edit red.

---

## 5. C9 co-existence witness (W-C9-1, P6-2)

### 5.1 Host semantics being modelled

- auto-review registers `tools/pre-execute` with `{prepend: true}` (`dsh-experimental-auto-review/src/index.ts:741, :781`): it is the first listener; PACT runs inside its `next()`.
- Reviewer deny + approval `never` ⇒ `denied()` **without calling `next()`** (`:769-771`) — PACT's gates never run.
- Otherwise `const downstream = await next()`; if the reviewer allows **or** downstream is not an allow ⇒ `return downstream` (`:773-776`) — a PACT deny is returned verbatim.
- Root `run_code` exemption: auto-review calls `next()` immediately for `exec.parent === undefined && exec.name === 'run_code'` (`:743`), so PACT's `run_code_capability` policy still sees it.

### 5.2 Fixture architecture (`adapters/dsh/test/c9_coexistence.test.js`)

A miniature of the documented waterfall, not of the host itself:

```js
// Two listeners over one exec. The reviewer mirrors auto-review's flow
// (prepend, deny-short-circuit under 'never', downstream-deny passthrough);
// the PACT listener is the bridge's real path: decidePre over an enforced
// merge_guard_pre deny envelope.
function makeReviewer({ verdict, approvalPolicy, seen }) { /* ... */ }
function makePactListener({ deny }) { /* ... decidePre(directives, settings) ... */ }
async function runPipeline(exec, { reviewer, pact, terminal }) { ... } // reviewer(exec, () => pact(exec, terminal))
```

The PACT side uses `decisions.decidePre` + `visibleDirectives` with a real-shaped `merge_guard_pre` directive (`{kind: 'deny', rule: 'merge_guard_pre', reason: <the enforced text>}`) and `settings = {mode: 'enforce'}`, so the assertion is about the *rendered* decision, not a stub.

### 5.3 Assertions (class A; IDs match the lane design §6.2)

| ID | Assertion |
|---|---|
| C9-A1a | the reviewer **saw** the pending call (name + arguments recorded before the downstream call) |
| C9-A1b | a PACT deny **survives** a reviewer allow: pipeline result is PACT's deny text, not the reviewer's |
| C9-A1c | `approval=never` + reviewer deny ⇒ reviewer's denial shape (`{name:'AutoReviewDeniedError', code:'AUTO_REVIEW_DENIED'}`) and the PACT listener **was never invoked** (call counter === 0) |
| C9-A1d | reviewer allow + PACT allow under `never` returns the **downstream allow verbatim**; the approval policy is never consulted on this branch. Observed class B (DSH 0.2.2-rc.5): that branch EXECUTES with zero approval/asked events; a PACT deny still returns verbatim. The lane found no trigger that emits a host ask in the allow/allow branch. |

The PACT allow leg in C9-A1d passes no directives, so `decidePre` returns `null`; the reviewer returns the downstream allow verbatim and never consults the approval policy. The class-B lane (c9-b4) observes the same branch executing with zero approval/asked events. `APPROVAL_REJECTED` is not reachable on this host build.

### 5.4 What stays class B / class C

- **Class B (lane)**: the real ordering, real listener registration, real reviewer prompt (`tools/p6-host-lane.sh --leg c9`, §7). The fixture is synthetic ordering; the lane is the host's.
- **Class C**: the reviewer's *risk judgment* is non-deterministic; the recorded real-Auto run names the rubric version and scenario, not a pass/fail (`docs/review/p6-plan-mode-lane.md` §6).

### 5.5 Claim-matrix binding

The C9 waterfall is a test-local replica, not class-A evidence, and the matrix records that limitation in the two rows' honestLimit (no rung change). The matrix is the SSOT for the witness strings; the pre-round-3 spec text quoted here earlier is superseded (round 3's evidence split rewrote both rows and added the sink and lane entries). In substance:

- `control.tool.veto`'s class-A witnesses are `worker.test.js`, `approval.test.js` and the gate matrix; its honestLimit names the c9 replica — the documented waterfall is modelled by a test-local replica (not the sink itself): a PACT deny survives a reviewer allow, approval=never short-circuits before the bridge, and the real listener ordering is the class-B lane (c9-b1..b3).
- `control.tool.ask` carries the W-APR-3/W-C9-1d entries split by mechanism: the unit case (`native_ask.test.js`), the class-A sink defer (`wire.test.js`), the gate-less decoded ask (`approval.test.js`), and the class-B lane executes-half (`tools/p6-host-lane.sh`, c9-b4); the c9 replica is named in the honestLimit, not listed as a class-A witness (its downstream allow is returned verbatim and the approval policy is not consulted).

Both rows stay at their recorded rungs (CP3): C9 is co-existence evidence, not the missing parity/degradation evidence their honest limits name. No gate-matrix row is added or changed (§9).

### 5.6 Honest limits

The fixture proves the *host's documented waterfall semantics* as of 0.2.2-rc.5; a host change could invalidate it silently, which is why the lane asserts the same ordering against the real runtime and the design pins the host version. PACT's gates do not run for a call auto-review denies under `never` — declared in `docs/platforms/dsh.md`, not a defect.

---

## 6. C2 doctor bundle row (P6-5)

### 6.1 Services probe

`buildActivationExtras`'s `services` block (`:274-281`) gains two booleans next to the existing four:

```js
services: {
  agentTeams: Boolean(safeService(ctx, 'agentTeams')),
  subagents: Boolean(safeService(ctx, 'subagents')),
  tools: Boolean(safeService(ctx, 'tools')),
  sandboxPolicy: Boolean(safeService(ctx, 'sandboxPolicy')),
  pluginMarket: Boolean(safeService(ctx, 'pluginMarket')),
  pluginManager: Boolean(safeService(ctx, 'pluginManager')),
},
```

No registration, no invocation, no capability change. The catalog rows for `plugin_market`/`plugin_manager` already exist (`tool-catalog.json`, packaged, exempt with reasons).

### 6.2 Doctor render

In the doctor text block (next to `activation`, `cli.py:1010-1018`):

```text
bundles      : plugin market <mounted | not mounted (probed) | not probed by this record>; plugin manager <mounted | not mounted (probed) | not probed by this record> (PACT never invokes it)
```

Derivation (JSON payload gains `"bundles": {"plugin_market": bool | null, "plugin_manager": bool | null, "source": "services" | "legacy"}`):

- `mounted` — the corresponding service is present in the activation record's `services`.
- `not mounted (probed)` — the record probed the service and it is absent (expected in a base-only profile). This is a **note**, not a warning: the host's absence is normal, and the declaration already says PACT does not gate these.
- `not probed by this record` — the activation record predates the bundle probe (no `pluginMarket`/`pluginManager` booleans, or no `services` block at all). Both flags are `null` and `source` is `"legacy"`: the doctor reports ignorance instead of asserting a non-mounting the record never observed.
- Neither mounted nor declared cannot happen (the rows are committed); if the catalog is unreadable, the existing catalog warning covers it.

The probed-not-mounted note is the honest state the plan asks for: the catalog declares the host surface exempt and the record shows it is not mounted here.

### 6.3 Static no-invocation test

`python/tests/test_dsh_adapter.py::test_the_bridge_never_invokes_plugin_management`
asserts the bridge never invokes plugin management. Two corrections to the
sketch below were made in CODE and are shipped in that test:

- **Scan scope is the non-test tree.** `adapters/dsh/test/tool_catalog.test.js`
  legitimately names the catalog's plugin rows, so a whole-tree glob would fail
  without any bridge change; "bridge source" excludes `test/` parts.
- **The occurrence count is 2, not 1, per service.** The natural probe names each
  service twice — the `services` property key and the
  `safeService(ctx, '<service>')` argument — so the allowlist is exactly one
  *probe* each plus the total occurrence count 2; a new invocation path moves
  either and fails with the file list in the message.

```python
def test_the_bridge_never_invokes_plugin_management() -> None:
    sources = {
        str(path.relative_to(root)): path.read_text(encoding="utf-8")
        for path in (root / "adapters" / "dsh").rglob("*.js")
        if "test" not in path.relative_to(root).parts
    }
    joined = "\n".join(sources.values())
    assert "plugin_manager" not in joined and "plugin_market" not in joined  # no invocation by name
    assert joined.count("safeService(ctx, 'pluginMarket')") == 1
    assert joined.count("safeService(ctx, 'pluginManager')") == 1
    assert joined.count("pluginManager") == 2 and joined.count("pluginMarket") == 2
```

The counts are the allowlist: if CODE adds an invocation path they move, and the
test fails with the file list in the message.

---

## 7. Ordering: files, dependencies, commits

### 7.1 File-level change list

| Phase | File | Change |
|---|---|---|
| P6-0 | `adapters/dsh/lib/tool-catalog.json` | `exit_plan_mode` row (§2.1); `nativeAsk`; `observed` fields (§2.5) |
| P6-0 | `adapters/dsh/lib/decisions.js` | `NATIVE_ASK_TOOLS` constant (§2.2; rule lands P6-1) |
| P6-0 | `adapters/dsh/index.js` | capture repair + `scope` in the record + precedence (§2.3) |
| P6-0 | `adapters/dsh/test/tool_catalog.test.js` | row count 64, observed fields, nativeAsk binding |
| P6-0 | `adapters/dsh/test/wire.test.js` | capture-repair cases (§2.7) |
| P6-0 | `python/src/pact_harness/conformance/catalog.py` | `nativeAsk`, observed scope enum, `live_scope` (§2.2, §2.5, §2.6) |
| P6-0 | `python/tests/test_tool_catalog.py` | fixture + new nativeAsk/scope cases |
| P6-0b | `docs/conformance/claim-matrix.json` | **new** — 30 rows (§1) |
| P6-0b | `python/src/pact_harness/conformance/claims.py` | **new** — evaluator (§1.8) |
| P6-0b | `python/src/pact_harness/adapters/dsh.py` | `claim_matrix` class attribute (§1.9) |
| P6-0b | `python/src/pact_harness/cli.py` | claim-matrix wiring + render; catalog `live_scope`; `bundles` render (P6-5 wires the flags) |
| P6-0b | `python/tests/test_claim_matrix.py` | **new** — §1.10 |
| P6-0 | `python/tests/test_docs_unsupported.py` | three-state availability (§3.2) |
| P6-0 | `docs/platforms/unsupported.md`, `docs/platforms/claude-code.md` | vocabulary sentence + DSH-only statement (§3.3) |
| P6-0 | `docs/platforms/dsh.md` | row count 64, `nativeAsk`, capture scope, claim matrix render |
| P6-1 | `adapters/dsh/lib/decisions.js`, `adapters/dsh/index.js` | `deferNativeAsk` + call site (§4.1-§4.2) |
| P6-1 | `adapters/dsh/test/native_ask.test.js` | **new** — W-APR-3 (§4.6) |
| P6-2 | `adapters/dsh/test/c9_coexistence.test.js` | **new** — W-C9-1 (§5) |
| P6-2 | `docs/conformance/claim-matrix.json` | witness additions only (§5.5) |
| P6-2 | `docs/platforms/dsh.md` | Auto-preset cost / approval=never / root `run_code` exemption |
| P6-3 | `tools/p6-host-lane.sh`, `tools/plan_mode_lane_provider.py`, `tools/p6_lane_harness/`, `.github/workflows/p6-host-lane.yml` | **new** — one lane, 16 checks: legs `g16` (9, incl. `g16-b5` activation-record `scope: agent` + `exit_plan_mode`) and `c9` (10) (§7.3) |
| P6-3 | `docs/review/p6-plan-mode-lane.md` | **new** — one class-B/C evidence record for both legs (§6 carries the C9 correction) |
| P6-3 | `python/src/pact_harness/playbook/compile.py` | DSH platform notes: plan-review no-second-ask, Auto-preset caveat |
| P6-4 | `vendor/pact-plugin` (submodule) + upstream PACT-Plugin agent file | C3 prose + pin bump + conformance (cross-repo; conditional) |
| P6-5 | `adapters/dsh/index.js`, `python/src/pact_harness/cli.py`, `python/tests/test_dsh_adapter.py`, `docs/platforms/dsh.md` | C2 services + bundles row + static test |
| P6-6 | `docs/review/p6-forge-probe.md` | probe record only; **no code** |

`docs/conformance/gate-matrix.json` is **not modified**: G-16 and C9 add no gate, no policy row, no parity value (§9).

### 7.2 Dependency graph

```
P6-0 (catalog row + nativeAsk + capture repair + DSH-only validator + docs/pins)
  ├─ P6-0b (claim matrix + evaluator + doctor render + test)   [needs P6-0's observed block]
  ├─ P6-1 (deferNativeAsk + W-APR-3)                            [needs P6-0's constant/row and binding test]
  │    └─ P6-3 (lane leg g16 + plan-mode evidence + playbook note)
  ├─ P6-2 (C9 fixture; lane generated in P6-3, leg c9)          [independent of P6-1; touches claim matrix rows]
  ├─ P6-4 (C3 upstream prose + pin bump)                        [independent; cross-repo gate]
  ├─ P6-5 (C2 services + bundles row)                           [needs P6-0's index.js edit to avoid hunk conflict]
  └─ P6-6 (forge probe record)                                  [independent, no code]
```

### 7.3 Commit sequence

| # | Commit | Contents | Gate before commit |
|---|---|---|---|
| 1 | `docs: P6-0 evidence base + claim-evidence SSOT` | P6-0 + P6-0b (§7.1 rows 1-15) | `pytest python/tests -q`, `node --test adapters/dsh/test`, `pact doctor` clean of new errors |
| 2 | `feat(bridge): G-16 native-ask defer rule + W-APR-3` | `deferNativeAsk`, call site, `native_ask.test.js`, dsh.md note | Node suite + `pact doctor` (no new warnings) |
| 3 | `test(bridge): C9 co-existence witness + docs` | `c9_coexistence.test.js`, claim-matrix witness additions, dsh.md Auto-preset note | Node suite; claim-matrix test still green |
| 4 | `docs: plan-mode evidence package + host lane` | lane script/provider/harness/workflow, `docs/review/p6-*.md`, `compile.py` notes | Lane NOT RUN when the host primitive is unavailable ⇒ named NOT RUN, exit non-zero (never a fabricated pass) |
| 5 | `feat(upstream): C3 prose + chore: pin bump` | submodule bump + conformance + binding test **only after upstream acceptance** | `pytest python/tests/test_upstream.py`, conformance suite |
| 6 | `feat(cli): C2 doctor bundle row` | services flags, bundles render, static test, docs | Doctor text/JSON tests |
| 7 | `docs: C1 forge probe record` | `docs/review/p6-forge-probe.md`, throwaway-repo deletion note | none (docs only) |

**As landed (reconciliation after CODE).** The table above is the intended split;
the shipped history bundles it: `38b3b82` carries rows 1, 2, 3 and 6 (P6-0 +
P6-0b + P6-1 + P6-2 + P6-5), and `eb3e562` carries rows 4 and 7 (the host lane,
its evidence record and the C1 probe record). Row 5 (P6-4/C3) is not in this
tree: it is upstream-gated on PACT-Plugin acceptance (§7.1; plan Q4). Per-row
gate evidence is therefore not recorded per commit; the landed tree is verified
as a whole by `docs/review/p6-test-report.md`.

### 7.4 Parallelization and write scopes

Commit 1 is the serial bottleneck (touches `index.js`, `catalog.py`, `cli.py`, the catalog, the docs). After it, 2, 3, 4, 6 are parallelizable by disjoint files: 2 = `decisions.js`+`index.js` (call site) + new test; 3 = new test + claim-matrix JSON + docs; 4 = `tools/` + `docs/review/` + `compile.py`; 6 = `index.js` (services block — same file as 2, sequence 2→6) + `cli.py` + `test_dsh_adapter.py`. 5 is cross-repo and gated on upstream. 7 is docs-only.

---

## 8. Contradictions between this design and the plan / PREPARE findings (flag list)

| # | Source | Wording | Finding | Resolution in this design |
|---|---|---|---|---|
| C1 | `p6-lane-design.md` §9 finding 2 + `p6-probes.md` §2.2 | Lane: "the desktop's 26-tool capture omitted `exit_plan_mode` because plan mode was not active at capture time"; probes: the unscoped capture is *structurally* blind to preset-scoped tools regardless of plan-mode state. | The lane's P3 activation record contains `exit_plan_mode` because the **headless** profile mounts tool plugins at deployment scope, while the **desktop/web** composition mounts them through the agent preset. Two different compositions, one capture function. | The probes' structural explanation stands. **P3 is not evidence the desktop capture is repaired.** §2.3 is still required for the desktop profile; the design's claim-matrix `evidenceProfile` records which composition an observation came from (§1.2, §2.5). Correct the lane-design sentence before CODE cites it. |
| C2 | Plan :53 / risk row :230 | "no test binds that mapping" / "the canonical mapping untested". | The row automatically joins the B1 canonical-binding test (`tool_catalog.test.js:255-274`) once it exists; there is no missing test mechanism. | §2.1: no new canonical test; the row + B1 bind close it. The plan's risk wording should say "catalog-unbound", not "untested". |
| C3 | `p6-claim-inventory.md` §6 sketch vs R1 | status sketch `claimed/declared/unsupported`. | R1 replaces it: three statuses, `declared-unsupported`, no parallel map. | §1.2, §1.4. |
| C4 | Plan decision table "Catalog observed metadata → (a) per-profile observed block" vs the dispatch's "observed block fields (profile/agentPreset/captureScope)". | The plan leans toward a per-profile structure; the dispatch names single-block fields. | A single block with explicit `agentPreset` + `captureScope` is sufficient for one live composition; an array is needed only when two profiles must both carry live claims. | §2.5 chooses the single block; per-profile array deferred. The `sdk-bindings` scope is what makes `exit_plan_mode` structurally `packaged` rather than "not yet observed". |
| C5 | Plan :103 "availability packaged/declared-only" | Suggests `declaredOnly` on the new row. | `declaredOnly` means "a snapshot name whose observation could not be taken" (`catalog.py:80-82`); `exit_plan_mode` is not a snapshot name. | §2.1: `packaged` without `declaredOnly`, reason carries the scope. |
| C6 | Plan :129 / :178 "23-row backfill" | The matrix is 30 rows (23 claimed + 7 non-claims). | R1 requires the 7 non-claims in the matrix. | §1.5; the phrase "23-row backfill" is corrected to "30-row matrix (23 claimed)". |
| C7 | `p6-claim-inventory.md` §6 sketch | `native.transcript` illustrated `evidenceClass: "C"`. | The non-claim is bound by a CI test (`test_docs_unsupported.py`), so its class is A. | §1.4; inventory sketch corrected. |
| C8 | Plan :32 baselines | Python 775 / Node 228. | No test pins these numbers (grep clean); they are context, not gates. | §9; CODE updates prose only if a document states them. |
| C10 | Plan commit 1 bundles P6-0 + P6-0b | Single commit. | Fine, but the internal review order is P6-0 → P6-0b because the matrix's `evidenceProfile` mirrors P6-0's observed block. | §7.3 keeps one commit; ordering inside it is fixed. |

---

## 9. No-touch list and the test-pin sweep (the discipline that prevents mid-CODE surprises)

Every in-scope file was swept for pinning tests by the 3-step method (grep the stem → categorize the pin type → decide preserve/update/flag). The deltas below are pre-authorized; anything else that trips mid-implementation is a flag-and-confirm, not a silent expansion.

| In-scope file | Pinning test | Pin type | Decision |
|---|---|---|---|
| `adapters/dsh/lib/tool-catalog.json` | `adapters/dsh/test/tool_catalog.test.js:299` | phrase-count (63 rows) | **Update to 64** in the same commit, justified by the new row |
| " | `:301-303` | presence + count (snapshot 52, plugin names absent) | **Preserve** — the snapshot is untouched |
| " | `:45-58` | presence/type (observed fields) | **Preserve**; add `captureScope` assertion |
| " | `:255-274` | behavior bind (`canonicalize` per row) | **Preserve** — the new row satisfies it |
| " | `python/tests/test_tool_catalog.py:144` | fixture shape (observed) | **Update** fixture with `captureScope` |
| " | `python/tests/test_cli_extra.py:247-248` | tolerant bounds (`declared >= 50`, `unverified == 2`) | **Preserve** (new row is `source`) |
| `adapters/dsh/lib/decisions.js` | `approval.test.js` W-APR-1/2; `wire.test.js`; `tool_catalog.test.js:130-136` | behavior + binding | **Preserve** (additive); add the nativeAsk binding test |
| `adapters/dsh/index.js` | `adapters/dsh/test/wire.test.js`, `approval.test.js`, `lifecycle.test.js` (bridge behavior through `apply()`); runtime lanes `tools/lifecycle-lane.sh`, `tools/durability-lane.sh` | behavior/lane | **Preserve** — the capture repair and the services flags must not change any existing bridge decision; the two comment-only references (`test_task_gate_vocabulary.py:65`, `durability-lane.sh:604`) are not pins |
| `python/src/pact_harness/conformance/catalog.py` | `python/tests/test_tool_catalog.py` (many) | behavior | **Update** only where the fixture's observed block/schema changes |
| `python/src/pact_harness/cli.py` | `python/tests/test_cli_extra.py` (doctor) | behavior | **Extend**, do not renumber existing assertions |
| `python/tests/test_docs_unsupported.py` | self | behavior | **Extend** with the three-state parser |
| `docs/platforms/dsh.md` | `test_gate_matrix.py:168-173` | byte-equality (rendered gate block) | **Preserve** — never hand-edit the matrix block; re-render if the matrix ever changes |
| " | `test_tier_declarations.py:59` | presence marker (tier phrase) | **Preserve** |
| `docs/platforms/claude-code.md` | `test_tier_declarations.py:60` | presence marker (tier phrase) | **Preserve**; append the DSH-only statement |
| `docs/platforms/unsupported.md` | `python/tests/test_docs_unsupported.py` | table-driven | **Preserve** rows; add the vocabulary sentence (row count stays 12) |
| `docs/conformance/gate-matrix.json` | `test_gate_matrix.py`, `tool_catalog.test.js:24-30`, `approval.test.js` | full matrix parity | **Do not modify** — G-16/C9 add no gate. Any CODE step that feels the need to add a row is a design violation (flag before acting) |
| `docs/conformance/claim-matrix.json` (new) | new `test_claim_matrix.py` | behavior | Owned by this design |
| `python/src/pact_harness/adapters/dsh.py` | `test_dsh_adapter.py:135-147` | presence marker (tool_catalog) | **Preserve**; add the mirrored `claim_matrix` assertion |

Also pre-checked: `test_tool_catalog.py`'s fixture counts (`:173-174`) are on an 8-row synthetic catalog, unaffected; no test pins the 775/228 suite baselines.

---

## 10. Risks and honest limits

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Claim matrix becomes a second gate matrix | Low | High | `_ROW_KEYS` rejection (§1.8) + §9's "do not modify gate-matrix.json" |
| Witness paths exist but do not prove the claim | Medium | High | mutation controls (§1.10, §4.6), review of every `witnesses` parenthetical, honest `honestLimit` |
| CP6 reservation leaks | Low | Medium | `CP6_RESERVED` constant + test `test_no_backfilled_row_exceeds_cp5`; the flip is one named edit |
| Capture repair is profile-dependent and the lane evidence is mis-cited | Medium | High | §8-C1 correction; the wire tests drive `definitions(agent)` directly; no class-C claim is made from the lane |
| Legacy activation records (no `scope`) break the doctor | Low | Medium | `live_scope is None` → legacy per-row behaviour + note (§2.6) |
| `nativeAsk` schema lands one-sided (row without constant) | Low | Medium | both-direction binding test (§2.2) |
| DSH-only state lands as dead code | Certain (today) | Low | parser unit test + mutation control (§3.4); explicit honest limit §3.5 |
| Class-B lane is non-deterministic (reviewer/model) | Medium | Medium | scripted model + scripted reviewer verdict; the class-C run records a rubric, not a pass/fail |
| Host pin drift invalidates line citations | Medium | Medium | pin 0.2.2-rc.5 in the lane header; re-verify citations on any bump |
| C3 blocked by upstream acceptance | Medium | Medium | commit 5 is gated; the harness-playbook fallback (route a) needs no cross-repo change |

---

## 11. CODE acceptance checklist

- [ ] `pact doctor` prints the claim-matrix block and no new errors; `--json` carries `claim_matrix` with `claimed == 23`, `declared_unsupported == 7`, `unproven == 0`, `failures == []`.
- [ ] `python/tests/test_claim_matrix.py` green, including both mutation controls.
- [ ] Catalog: 64 rows; `exit_plan_mode` `packaged`/`source`/`nativeAsk: true`; nativeAsk binding test green both directions; observed block validates with `captureScope`.
- [ ] Capture repair: `wire.test.js` proves the agent-scoped capture survives a later `record()` and records `scope: "agent"`; the global fallback still writes at init.
- [ ] `native_ask.test.js` covers all seven cases of §4.4; RED controls reproduce (documented in the file).
- [ ] `c9_coexistence.test.js` covers C9-A1a..d; the claim matrix rows carry the W-C9-1 witnesses.
- [ ] DSH-only state: classifier + direction test + mutation control; no DSH-only row invented; `claude-code.md` states the convention.
- [ ] C2: services flags recorded; doctor prints the bundles line; the static no-invocation test passes.
- [ ] `gate-matrix.json` untouched; `dsh.md` gate block byte-identical; tier markers intact.
- [ ] `pact conformance` and the pinned suite baselines pass; `pact doctor` on a checkout without a live activation record degrades with a warning, not a crash.

---

## 12. Honest limits of this design

- It decides shapes inside the plan's scope; it does not re-open Q1–Q5. Plan-mode control and C4 remain closed.
- The class-B lanes are designed but **not run** here; their determinism and feasibility are the PREPARE probes' claim, and TEST owns the run.
- The 23 rung/status values inherit the claim inventory's adjudication (R3). If a reviewer disagrees with a rung, that is a matrix edit with a witness argument, not a CODE change.
- The doctor render is specified at line/format level; CODE may adjust spacing as long as the four fields (capability, rung, class, status) and the header's profile condition print and are asserted.
