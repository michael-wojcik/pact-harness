# Architecture: P8 residual close-out — frozen contracts

Status: ARCHITECT-phase design artifact for feature `p8-residual-closeout`.
Branch: `p8-residual-closeout`. Worktree: `/Users/mj/Sites/pact-harness/.worktrees/p8-residual-closeout`.
Head at design time: `da9af02` (docs-only delta on `7da6736`: the approved plan + PREPARE research).
Vendored PACT: v4.9.1 (`664a0e33`). Product code is unchanged by this phase.

Inputs: `docs/plans/p8-residual-closeout-plan.md` (rulings D1=A, D4=B, D6=include, D7=registration-only, D8=new P8 ledger) and
`docs/preparation/p8-residual-closeout.md` (committed `da9af02`; measured evidence base). Where the plan and the
research disagree, the research wins: the plan's 2,000-char anchor is unsafe (legitimate deny 2,135 / context 2,211
already exceed it) and the plan's G-67 hypothesis is wrong (the peer-review command DID run in P7; the emit was skipped).

Scope rule: this document freezes implementable contracts. It changes no product code and adds no tests. Every contract
names its witness. Values marked **POLICY** are not measured maxima; a TEST-phase measurement above a POLICY bound raises
that bound with the measurement recorded (lead confirmation #3), never silently truncates legitimate text.

---

## 0. Executive summary and contract map

Six contracts, five gaps plus one registration. The governing constraint remains the P6/P7 lesson: an evidence claim binds
to a runnable witness, never to prose. The architecture's job is to make each witness mechanical and each boundary explicit,
so CODE can implement without further design decisions.

| # | Contract | Gap | Primary files | Witness |
|---|---|---|---|---|
| 1 | Level binding (v2 committed claim identity) | G-60 | `docs/conformance/witness-bindings.json`, `conformance/claims.py`, `python/tests/test_claim_matrix.py` | RED controls + committed-pair exactness + v1 loud failure |
| 2A | Journal lifecycle consumer | G-61 | new `journal_lifecycle.py`, `cli.py`, `tools/lifecycle-lane.sh`, `test_doctor_lifecycle.py` | doctor fixture block + strict exit + lane `doctor-journal-lifecycle` |
| 2B | Skip registry + two-tier measurement | G-64 | `python/tests/test_docs_evidence_ledger.py`, `docs/review/p8-evidence-ledger.md` | registry/inventory static scan + derived counts + P8 self-measurement |
| 3 | Payload sanitizer boundary | G-66 | `runtime/decode.py`, `test_decode.py`, `test_hook_diagnostics.py` | per-channel policy tests + extraction manifest boundary test + 11 G-62 witnesses unchanged |
| 4 | Diagnostic format-control scanner | G-63 | `runtime/decode.py`, `test_hook_diagnostics.py` | guarantee/fixture tests + ZWNJ/ZWJ preservation control |
| 5 | G-67 registration criteria | G-67 | `docs/roadmap.md`, `docs/review/p7-evidence-ledger.md` | corrected criteria naming the skipped-emit witness; no invented event type |
| 6 | Sequencing and serialization | all | commit plan | ten-step order with per-step pins and the release-record freeze |

Three cross-cutting decisions are frozen up front, because every contract inherits them:

1. **Committed snapshot vs runtime evaluator, kept as two directions.** The committed pair stays COMPLETE (full projection:
   witness multiset **and** level stamps). The runtime evaluator stays deliberately ONE-DIRECTIONAL on witnesses (an added
   witness is green; a removed one is red). Level stamps are scalar equality in both places; a scalar has no direction.
2. **One sanitizer mechanism, two channel policies.** `sanitize_stream_text` (stderr-derived, tail bound, untrusted label)
   is preserved byte-for-byte at step 6. `sanitize_directive_text` (payload-derived, head bound, no label) is new. Both
   call one `_strip_format_controls` primitive, upgraded once by G-63.
3. **Doctor reports, strict/lane enforces.** Default `pact doctor` aggregates journal findings as warnings and exits 0 on
   the live store; `--strict-journal` promotes them to errors; the lane proves both legs on fixtures and on its own store.
   There is no ignore-list anywhere: a local allow-list is a bypass surface.

---

## 1. Contract 1 — G-60: bind the claim level into the committed evidence identity (D1=A, D2=equality)

### 1.1 Premise, measured (PREPARE section 7, reproduced at this head)

The evaluator validates `rung` and `evidenceClass` as enums and applies status-shaped invariants (`conformance/claims.py:72-74`,
`:90-112`, `:327-331`, `:637-722`), but nothing pins their committed value: the witness sidecar is
capability -> array-of-strings only (`claims.py:48-50`, `:524-574`, `:577-614`). Four bypass mutations evaluate with an EMPTY
failure-token set: `control.tool.ask` CP3->CP5, `control.tool.ask` CP3->CP4, `event.agent.idle` CP5->CP3,
`event.agent.idle` A->B. The only existing rung RED bumps to CP6 and trips the CP6 reservation
(`python/tests/test_claim_matrix.py:277-283`; `claims.py:646-650`), so it is not a level witness. Liveness controls
(CP3->CP6, A->C) do go red, proving the evaluator bites where it is wired. **The gap is a committed-snapshot schema change,
not a one-line evaluator check.**

### 1.2 Frozen v2 schema (exact)

File: `docs/conformance/witness-bindings.json`. Committed and review-owned; never auto-derived at runtime.

```json
{
  "schemaVersion": 2,
  "capabilities": {
    "<capability>": {
      "rung": "CP1 | CP2 | CP3 | CP4 | CP5 | CP6",
      "evidenceClass": "A | B | C",
      "status": "claimed | unproven | declared-unsupported",
      "witnesses": ["<repo-relative path> (<what it proves>)", "..."]
    }
  }
}
```

Rules:

- Top-level keys are exactly `schemaVersion` and `capabilities`; any other key is a named failure (exact-key discipline,
  the same rule the claim matrix itself already enforces at `claims.py:196-197`).
- Each capability value is exactly `{rung, evidenceClass, status, witnesses}`; any other key or a missing key is a named failure.
- `witnesses` is an array of strings; every entry keeps the existing "<path> (<what it proves>)" contract enforced by the
  matrix row validator (`claims.py:478-521`). The sidecar does not re-validate path existence; it must agree exactly with the row.
- **`status` is REQUIRED** (the plan's draft wrote `status?` optional). All 30 rows carry a status, and an optional stamp
  would be a silent binding gap of exactly the class G-60 closes. Deviation from the plan's "`?`" is deliberate and recorded here.
- The committed file binds every row that carries witnesses. Today that is all 30 rows (7 declared-unsupported CP1 rows carry
  the docs-binding witness; 23 claimed rows carry runnable witnesses; `unproven` is 0). The completeness rule is symmetric:
  `set(sidecar capabilities) == set(witnessed matrix rows)`.
- Capability key order is pinned sorted (the existing determinism rule, `test_claim_matrix.py:467`). Top-level key order is not
  pinned; access is by key.
- `witnesses` entries are copied byte-for-byte from the committed matrix at migration time; no re-wording.

### 1.3 The 30-entry migration rule

One atomic commit (plan step 5; unsplittable with the evaluator and tests):

1. Move all 30 v1 entries from array-of-strings to the v2 object in a single edit; values are copied from
   `docs/conformance/claim-matrix.json` at that HEAD, never re-derived at runtime.
2. Land the reader/checker change in `conformance/claims.py` in the same commit.
3. Land the updated imports/assertions in `python/tests/test_claim_matrix.py` in the same commit.
4. No dual-format window: after this commit a v1 sidecar is a loud named failure forever (section 1.5).
5. The migration diff is reviewed as the review act; the committed-pair test then makes any later stamp change a two-file edit.

### 1.4 Reader vs checker split (where the rule sits)

`claims.py` keeps two surfaces with different jobs. Freeze the signatures:

```python
@dataclass(frozen=True, slots=True)
class WitnessBinding:
    rung: str
    evidence_class: str
    status: str
    witnesses: tuple[str, ...]

def _read_witness_bindings(repo_root: Path, failures: list[str]) -> Mapping[str, WitnessBinding] | None: ...
def _check_witness_bindings(rows: list[ClaimRow], bindings: Mapping[str, WitnessBinding] | None,
                            known: Collection[str], failures: list[str]) -> None: ...
```

**Reader (`_read_witness_bindings`) owns decoding and shape**: containment gate before read (unchanged,
`claims.py:538-545`), JSON read, schemaVersion gate, exact-key and enum checks per entry, witnesses array type. It returns
`None` only after recording exactly ONE structural failure (missing, unreadable, non-object, wrong schemaVersion), preserving
the existing noise-control rule that one missing sidecar reports once, not once per row (`claims.py:530-536`). A single
malformed capability entry is reported by name and that binding is skipped; the other 29 are still checked.

**Checker (`_check_witness_bindings`) owns matrix-relative semantics**: unknown capability keys, rows that carry witnesses but
have no binding, bound-witness membership, and the three level equality rules. This keeps the reader testable without a matrix
and the checker testable without files (both are already called directly by `test_claim_matrix.py:307-337`).

### 1.5 Failure tokens (exact strings) and the no-silent-fallback rule

All sidecar failures carry one token family so the doctor and logs can filter them. This renames two existing tokens; the
two assertions that name them (`test_claim_matrix.py:309-311`, `:331-334`) change in the same commit.

| Condition | Token |
|---|---|
| sidecar file missing | `claim_matrix_bound_missing: docs/conformance/witness-bindings.json` |
| sidecar unreadable / bad JSON / non-UTF-8 / recursion | `claim_matrix_bound_unreadable: <rel>: <exc>` |
| not a JSON object; wrong/absent schemaVersion; unknown top-level field; malformed entry shape | `claim_matrix_bound_schema_invalid: <detail>` |
| a v1 array-of-strings sidecar (or any `schemaVersion != 2`) | `claim_matrix_bound_schema_invalid: schemaVersion must be 2 (got <repr>); the v1 array shape is retired` |
| sidecar names an unknown capability | `claim_matrix_bound_unknown_capability: <cap>` |
| a witnessed row has no binding | `claim_matrix_bound_schema_invalid: <cap>.witnesses has no binding in docs/conformance/witness-bindings.json` |
| bound witness entry absent from the row | `claim_matrix_bound_witness_missing: <cap> <entry>` (name preserved: the P7 ledger U7 binding pins it) |
| rung stamp differs | `claim_matrix_bound_rung_mismatch: <cap> bound <rung> row <rung>` |
| class stamp differs | `claim_matrix_bound_class_mismatch: <cap> bound <class> row <class>` |
| status stamp differs | `claim_matrix_bound_status_mismatch: <cap> bound <status> row <status>` |

**No-silent-fallback rule.** A missing, invalid, or partial level stamp is always a failure. The evaluator never interprets
"no level binding" as "skip the level check". The only `None` return is the single-failure structural path above, and that
path is red. A malformed entry never degrades to an empty witness list or a default stamp.

Deterministic order: unknown capabilities sorted; rows in matrix order for the presence rule; bindings in sorted-key order for
witness membership and stamps. The report dedupes with `dict.fromkeys` as today (`claims.py:280-284`).

### 1.6 What the committed-pair test asserts (stamps vs the witness multiset)

`_assert_committed_snapshot` (`test_claim_matrix.py:420-450`) is extended, not replaced:

- Top-level `schemaVersion == 2`; key set exactly `{schemaVersion, capabilities}`; `capabilities` keys sorted; key set equals the
  matrix's witnessed rows.
- **Witnesses: multiset equality per capability** (`Counter`, order free), exactly as today.
- **Stamps: scalar equality per capability** — `rung`, `evidenceClass`, `status`. This is the new projection.
- Runtime directionality control stays (`test_claim_matrix.py:470-476`): an added witness evaluates green at runtime.
- Counter-case: the same unsynced addition, a stamp change, or a removed witness reds the committed-pair assertion; the same
  edit **with** the sidecar edit is green.

**Equality, not inflation-only** (D2): a deflation silently drops a claim below its evidence; both directions are the same
silent-claim-change class, so both require the two-file review act.

### 1.7 RED controls (the PREPARE baseline table must flip)

| Control | Mutation | Expected token set |
|---|---|---|
| R1 rung inflation | `control.tool.ask` CP3->CP5 | exactly `{claim_matrix_bound_rung_mismatch: control.tool.ask bound CP3 row CP5}` |
| R2 rung inflation (adjacent) | `control.tool.ask` CP3->CP4 | exactly `{claim_matrix_bound_rung_mismatch: control.tool.ask bound CP3 row CP4}` |
| R3 demotion | `event.agent.idle` CP5->CP3 | exactly `{claim_matrix_bound_rung_mismatch: event.agent.idle bound CP5 row CP3}` |
| R4 class inflation | `event.agent.idle` A->B | exactly `{claim_matrix_bound_class_mismatch: event.agent.idle bound A row B}` |
| R5 status stamp | `control.tool.ask` claimed->unproven | contains `claim_matrix_bound_status_mismatch: control.tool.ask bound claimed row unproven` (class invariant co-fires; assert token presence, not set equality) |
| R6 unsynced sidecar | witness added to the matrix only | committed-pair assertion reds; synced edit greens |
| R7 added witness | witness added to the matrix | runtime `evaluate` stays green (one-directional control preserved) |
| R8 v1 shape | sidecar restored to arrays | exactly one `claim_matrix_bound_schema_invalid: schemaVersion ...`; no silent pass |
| L1 liveness | CP3->CP6 | existing `claim_matrix_invariant: ... rung CP6 is reserved` unchanged |
| L2 liveness | A->C | existing `claim_matrix_invariant: ... needs class A or B` unchanged |

A synthetic class-B binding is not needed (no committed claimed class-B row): R4 changes a committed row's class mutation,
which is enough to exercise the binding. The class RED is labelled synthetic-of-the-committed-data, not committed-data evidence.

### 1.8 Interaction with the doctor

No CLI change. `_cmd_doctor` already renders `claim_matrix` failures (`cli.py:792-829`); the new tokens flow through
unchanged. The P7 ledger U7 binding requires the string `claim_matrix_bound_witness_missing` to remain in `claims.py`
(`test_docs_evidence_ledger.py:264-271`); the token is preserved.

### 1.9 Residual (registered, not widened)

Same unbound-claim class, explicitly out of G-60: `honestLimit` content (any non-empty string passes,
`claims.py:333-338`), `evidenceProfile` provenance (strings/enums only, `:216-245`), and `declaredBy` line identity
(the token check at `:451-454` accepts any cited line carrying `Capability.<NAME>`). Register as residual rows; do not bind here.

### 1.10 Honest limit

A coordinated two-file edit (matrix + sidecar) still passes review; the binding makes tampering a deliberate two-file act and
moves the decision to review. It is a commitment, not proof.
---

## 2. Contract 2A — G-61: give the journal lifecycle invariant a production consumer

### 2.1 Production module (extraction plus three named production changes)

New file `python/src/pact_harness/journal_lifecycle.py`. Move, byte-for-byte where the code allows, from
`python/tests/test_session_journal_invariants.py`: the model docstring (`:1-98`), `Finding` (`:144-152`),
`MalformedLine` (`:154-159`), `read_journal` (`:162-198`), `check_lifecycle` (`:201-311`),
`has_lifecycle_anchor` (`:347-349`), `scan_journals` (`:352-385`), and the constants `WRAP_UP`, `TRAILING`,
`LIFECYCLE`, `RECOVERY_SOURCES`, `BOOKKEEPING`, `LIFECYCLE_ANCHORS` (`:119-141`, `:341-344`). The extraction rule:
**no rule, constant, or docstring sentence changes meaning.** The four rules stay source-aware and any-close-terminal (the
branch-C model); nothing is re-derived from interval containment; the G-65 allowance is not widened.
The extraction is not behavior-free: it adds three production behaviors -- a non-string `source` is
reported as a finding (not a TypeError), a per-file `OSError` is recorded in `unreadable` (not
raised), and `default_pact_sessions_root()` follows the detected adapter default via `detect_adapter`
(not `adapter=None`).

Frozen public API:

```python
@dataclass(frozen=True, slots=True)
class Finding:
    rule: str; index: int; ts: str | None; detail: str

@dataclass(frozen=True, slots=True)
class MalformedLine:
    lineno: int; preview: str

@dataclass(frozen=True, slots=True)
class JournalScan:
    findings: Mapping[str, tuple[Finding, ...]]   # keyed by relative parent path under base
    unanchored: tuple[str, ...]
    malformed_lines: int
    unreadable: tuple[str, ...]
    scan_error: str | None   # failure-path only: bounded message when the store scan raised
    journals: int
    anchored: int

def read_journal(path: Path) -> tuple[list[dict[str, Any]], list[MalformedLine]]
def check_lifecycle(events: Iterable[Mapping[str, Any]]) -> list[Finding]
def has_lifecycle_anchor(events: Iterable[Mapping[str, Any]]) -> bool
def session_journals(pact_sessions_root: Path) -> list[Path]
def scan_journals(journals: Iterable[Path], *, base: Path) -> JournalScan
def default_pact_sessions_root() -> Path   # paths.resolve_state_root(adapter=detect_adapter()).path / "pact-sessions"
```

Changes forced by production use (three of them behavior changes, listed with the shape changes):

- `session_journals(root)` takes the `pact-sessions` root as a parameter (the doctor passes `state.path / "pact-sessions"`);
  the union of the shallow glob and the bounded recursive fallback is unchanged (`:314-338`). The convenience
  `default_pact_sessions_root()` exists only for the test module's opt-in live leg.
- `scan_journals` returns the `JournalScan` dataclass instead of a 3-tuple: production needs `journals`, `anchored`, and
  `unreadable` counts. Per-file read errors are caught and recorded in `unreadable` (absolute path strings), never raised.
  Malformed lines stay counted, never raised; blank lines stay silently skipped.
- `check_lifecycle` guards the recovery membership with `isinstance(source, str)`: a non-string `source` is reported as a
  `session_start_while_open` finding instead of raising TypeError (the same class as the decoder's non-string decision guard).
- `default_pact_sessions_root()` resolves through `detect_adapter()`, so it follows the detected adapter default
  (Claude Code's `CLAUDE_CONFIG_DIR`/`~/.claude`, otherwise `~/.pact`), not the old `adapter=None` `~/.pact` path.
- Module imports: stdlib plus `from . import paths` (lazy inside `default_pact_sessions_root()` is acceptable). No concrete
  adapter import (the ABI import-graph test, `python/tests/contract/test_abi_import_graph.py`, forbids it under `runtime/` and
  `contract/`; this module is outside those trees and stays dependency-light regardless).

The test module `python/tests/test_session_journal_invariants.py` keeps its fixtures and the opt-in live leg and imports the
model from the production module. Its test names and count do not change; `pytest python/tests/test_session_journal_invariants.py -q`
must produce the same pass count before and after step 3 (test-count-neutral).

### 2.2 Doctor journal block (shape frozen)

`pact doctor` gains a `journal` block in the JSON payload, populated for **every** adapter: the PACT session journal store is
PACT-generic state, not DSH-specific. Placement: payload key `journal` next to `wake_ledger` (`cli.py:914-955`); text mode
prints one line in the block after `lifecycle` (`cli.py:1012-1024`) and before the summary.

```json
"journal": {
  "root": "<absolute pact-sessions path>",
  "journals": 10,
  "anchored": 10,
  "unanchored": ["<session id>", "..."],
  "findings": {
    "<relative parent path, e.g. project-slug/session-id>": [
      {"rule": "session_start_while_open|work_outside_session|duplicate_session_end|session_end_without_start",
       "index": 12, "ts": "2026-12-07T00:00:00Z", "detail": "<the model's sentence>"}
    ]
  },
  "findings_total": 3,
  "malformed_lines": 0,
  "unreadable": ["<absolute path>", "..."],
  "scanned": true
}
```

- `findings` is machine data and carries every finding; text mode prints the summary plus at most three example sessions,
  so the live store's G-65-class volume cannot flood doctor output.
- `unanchored` lists child/teammate journals the model excludes from rule findings (lead-only anchor write); they are
  named, never silently dropped, and are not warnings.
- A missing `pact-sessions` root is `{"journals": 0, "anchored": 0, "findings": {}, "findings_total": 0, ...}`, not an error
  (fresh install); a read failure of one journal lands in `unreadable` and the rest still scan.

### 2.3 Per-rule severity, strict-flag semantics, no-ignore-list

| Rule | Default | `--strict-journal` |
|---|---|---|
| `session_start_while_open` | warning | error |
| `work_outside_session` | warning (aggregated warning carries the G-65 note) | error |
| `duplicate_session_end` | warning | error |
| `session_end_without_start` | warning | error |
| malformed line | warning (counted) | warning (never an error: data quality, not a lifecycle violation) |
| unreadable journal | warning | error (the check could not run) |

- Default: `errors` is untouched by findings; exit stays `EXIT_OK`. Exactly ONE aggregated entry is appended to `warnings`:
  `journal lifecycle: <N> finding(s) across <M> anchored journal(s); run --strict-journal to fail`, with
  `; work_outside_session findings can include the G-65 allowance gap` appended when any `work_outside_session` finding exists.
  No per-finding warning entries.
- `--strict-journal` (new flag on the doctor parser, `cli.py:2470-2478`): if `findings_total > 0` or `unreadable` is non-empty,
  the same aggregated entry is appended to `errors` and the command exits `EXIT_PROBLEM` (1). Clean store: exit 0.
- **No-ignore-list rule** (frozen): no session id, rule name, date cutoff, or machine-local allow-list suppresses a finding in
  either mode. The recorded 8d763b06 anomaly is precisely why the default is warnings; it is never special-cased. The strict
  gate runs on fixture stores in CI and on the live store when a human asks for it.

### 2.4 Lane check (witness that a production consumer reports the defects)

`tools/lifecycle-lane.sh` gains a `doctor-journal-lifecycle` check in the existing `doctor` phase group (header inventory
35 -> 36; the `doctor` line at `:44` gains the check name). Contract:

1. Against the lane's own throwaway real store (`PACT_HOME`): run the doctor default and read the `journal` block from
   `$DOCTOR_JSON` (`:1121-1130` already captures it under the sandbox HOME). Assert: `journal` key present, `scanned is true`,
   `journals >= 1`, and the doctor default exit is 0.
2. Run `--strict-journal` against the same store and assert the exit code equals
   `1 if (findings_total > 0 or unreadable) else 0`, and that the strict run's `findings_total` equals the default block's.
   This asserts the flag semantics, not the lane store's cleanliness (the lane deliberately drives pause/resume shapes).
3. The seeded **defect** fixture (mid-activity start + double end) is a Python integration test, not a lane fixture (section 2.5);
   the lane proves the real store consumer, the Python test proves the reporting.
4. If the branch under test lacks the `journal` key, the check reports NOT RUN naming the interface gap, per the lane's
   NOT RUN policy. It never fabricates a pass.

Additionally the plan's acceptance "doctor exits 0 on the live store" is verified on the developer store at implementation time and
the exact result is recorded in `docs/review/p8-evidence-ledger.md` (a machine-local observation, labelled as such), while the
lane assertion is the repeatable witness.

### 2.5 Python tests (extend `test_doctor_lifecycle.py`; no new skip sites)

Fixture: `state/pact-sessions/<slug>/<session-id>/session-journal.jsonl` under the existing `prepare()` PACT_HOME sandbox
(`test_doctor_lifecycle.py:14-38`). Cases:

| Case | Assertion |
|---|---|
| defect fixture (startup start while open; second bare end) | block lists `session_start_while_open` and `duplicate_session_end` by rule; default exit 0; `--strict-journal` exit 1 |
| clean fixture (one start, one end) | `findings_total == 0`, block present, strict exit 0 |
| child journal with no anchor | named in `unanchored`, zero findings, not a warning |
| malformed physical line | `malformed_lines == 1`, no raise, still a warning under strict |
| `work_outside_session` present | aggregated warning carries the G-65 note |
| known session id reused on a defect fixture | still reported under strict (proves no ignore-list) |

---

## 3. Contract 2B — G-64: skip registry and the two-tier measurement contract (D4=B, lead confirmation #1 and #2)

### 3.1 Why a naive registry cannot satisfy the ruling

Measured: exactly 1 skip fires by default (the `PACT_JOURNAL_LIVE_STORE` opt-in leg) against **93 site identities in 43 files**
(92 skip calls = 20 test-attributable sites across 17 test entries plus 72 helper/fixture sites across 46 helpers in 41 files;
1 module-level `pytestmark` site in `python/tests/test_warm.py`; 0 xfail). A 1-entry registry cannot assert "every skip site is
registered". Therefore the ruling's split is frozen: **a counted default-firing registry PLUS a frozen completeness
inventory**, with a static scan asserting SET equality.

**Erratum (lead-flagged, step 8).** PREPARE §6.3 recorded 92 = 20 + 72 skip calls and omitted the module-level
`test_warm.py::pytestmark` site, which the same scan definition (§3.3) includes; the tree census is 93 = 92 calls + 1
pytestmark. The frozen inventory is 93. PREPARE is a measurement record and is not rewritten.

### 3.2 Two-tier measurement contract (the freeze split)

The plan's motivation is real: the v0.9.0 delivered tuple is bound into three pages (`docs/review/p7-evidence-ledger.md`,
`CHANGELOG.md`, `docs/roadmap.md`), and every test P8 adds mutates COLLECTED. The split is frozen as follows — this is the
lead-confirmed reading of contingency (a).

**Tier 1 — released record (immutable).** In `python/tests/test_docs_evidence_ledger.py`, the P7 numbers become explicitly
P7-scoped literals: `P7_DELIVERED_PRE_SLICE_BASELINE = 821`, `P7_DELIVERED_SLICE_DELTA = 45`, `P7_DELIVERED_COLLECTED = 866`,
`P7_DELIVERED_PASSED = 865`, `P7_DELIVERED_SKIPPED = 1`, `P7_DELIVERED_RELEASE_LINE = "v0.9.0"`,
`P7_DELIVERED_TUPLE` (built from them), and the existing `EXPECTED_STATUS` map. Changes to this file:

1. Rename the constants and every reference (the byte-level page text assertions do not change: the P7 ledger and CHANGELOG keep
   the exact P7 sentence, so `DELIVERED_TUPLE in page` keeps holding).
2. Remove `test_the_pinned_collected_count_is_self_measured` (`:702-750`) from this file — the released record must not
   re-measure the current tree. Its mechanism moves to Tier 2.
3. Narrow `_delivered_problems` (`:275-328`) roadmap scanning to the P7 release record: only roadmap lines that begin with `|`
   and contain `v0.9.0` (the 2026-12-08 prepared row and the 2026-12-09 released row) plus the line containing "P7 release
   state" are scanned; the global `841 at 1adeb30` check stays. Rationale: P8 legitimately appends rows that mention
   "delivered"/"prepared"; the P7 binding must not veto them, and the stale-token protection (843, +22) is retained on the P7 rows.
   This narrowing is itself a deliberate reviewable edit, recorded in the P8 ledger.
4. The file's title/docstring updates to "evidence-ledger binding (P7 released record + P8 current-tree measurement)".

**Tier 2 — current tree (per-step pin).** In the same file (no new test module — see 3.5), add:

- `P8_PRE_SLICE_BASELINE = 866` — the P7 delivered collected count, a frozen literal tied to the P7 record.
- `P8_COLLECTED` — the current-tree pin. **Updated in every commit that adds tests**; the step-2 commit sets it to its own
  measured value, steps 4-8 bump it, and no commit leaves a stale pin.
- `P8_SKIP_REGISTRY` (section 3.3), `P8_SKIPPED = len(P8_SKIP_REGISTRY)`, `P8_PASSED = P8_COLLECTED - P8_SKIPPED`,
  `P8_DELIVERED_TEST_DELTA = P8_COLLECTED - P8_PRE_SLICE_BASELINE`.
- `P8_SKIP_INVENTORY` (section 3.3), frozen at step 8 against the final tree.
- Self-measurement test (moved): run `python -m pytest python/tests -q --collect-only` in a subprocess with the worktree package
  first on PYTHONPATH (the existing mechanism, `:702-750`) and assert `measured == P8_COLLECTED` with the message
  "re-measure and update P8_COLLECTED and the P8 ledger together". This test is itself collected, so the pin is measured after
  the test exists, exactly as today.

**P8 evidence record.** `docs/review/p8-evidence-ledger.md` is created at step 2 with: section 1 pre-slice baseline
(866 collected / 865 passed + 1 skipped, P7 release line `v0.9.0`) and the two-tier rule; the gap-to-witness table (section 2);
the honest limits (section 4); the environment/anchor (section 5). **The delivered tuple section (section 3) is written only at
step 9**, together with its binding test. Step 2's tests bind only the pre-slice section; every intermediate commit stays green.

**Correction to the plan's "one single re-pin".** The one-re-pin rule applies to the P8 **release record**, not to the
current-tree pin: `P8_COLLECTED` moves in each test-adding commit (a stale pin would make the suite red, which is the mechanism
working). Step 9 writes the P8 delivered tuple once, after the last test/suite change.

### 3.3 Registry and inventory representation (frozen)

```python
@dataclass(frozen=True, slots=True)
class SkipEntry:
    nodeid: str      # e.g. python/tests/test_session_journal_invariants.py::test_live_store_opt_in_names_the_known_anomaly
    env_var: str     # e.g. PACT_JOURNAL_LIVE_STORE
    reason: str      # the measured reason string

P8_SKIP_REGISTRY: tuple[SkipEntry, ...] = (
    SkipEntry(nodeid=..., env_var="PACT_JOURNAL_LIVE_STORE", reason="opt-in leg: ..."),
)  # COUNTS: P8_SKIPPED == len(P8_SKIP_REGISTRY) == 1 on the pinned env
```

The counted registry holds **default-firing** skips only. Data-dependent skip calls inside the same test (`:762` "no store",
`:786` "known anomaly absent") are sites of the same nodeid in the inventory, not separate counted entries.

`P8_SKIP_INVENTORY` is a frozen tuple of **93 site identities** (the §3.1 erratum records the +1 pytestmark). Identity
format (line-number-free, refactor-deliberate):

`<repo-relative path>::<qualname>[<kind>#<n>]`

- `qualname` is the module-level function or `Class.method`. For a test function this is exactly the nodeid component; for a
  helper it is the module plus the helper symbol — which is precisely the lead's "test sites by nodeid, helper sites by
  module+symbol" ruling in one format.
- `kind` is one of `skip_call`, `skipif_call`, `importorskip_call`, `skip_decorator`, `skipif_decorator`,
  `skip_marker`, `pytestmark`.
- `n` is the 0-based index among sites with the same (path, qualname, kind), so two skips in one helper do not collide.
- Example: `python/tests/test_docs_evidence_ledger.py::harness_root[skip_call#0]`.

**Scan definition (single shared function; the inventory generator and the assertion test call the same code):** walk every
`*.py` under `python/tests` recursively; parse with `ast`; collect (a) `pytest.skip(...)`, `pytest.skipif(...)`,
`pytest.importorskip(...)`, `pytest.xfail(...)` calls; (b) `pytest.mark.skip` / `pytest.mark.skipif` / `pytest.mark.xfail`
decorators (including the directly imported `skip`/`skipif` names); (c) module-level `pytestmark` assignments carrying those
markers. Derive the identity above. **xfail must be zero** under `python/tests` (0 today): the scan asserts it, and a future
xfail is either forbidden or registered explicitly — never silently allowed (it would break `P8_PASSED = P8_COLLECTED - P8_SKIPPED`).

### 3.4 Tests (all in `test_docs_evidence_ledger.py` unless noted)

| Test | Assertion |
|---|---|
| `test_the_skip_inventory_is_complete` | scanned identities == `P8_SKIP_INVENTORY` (SET equality); failure names `inventory_only` / `tree_only`; `len == 93` with the §3.1 erratum recorded; a rename is a deliberate inventory edit |
| `test_the_default_skip_registry_is_counted_and_resolvable` | each entry resolves to an existing test function; env var unset/empty by default; reason non-empty; `P8_SKIPPED == len(registry)`; `P8_PASSED == P8_COLLECTED - P8_SKIPPED` |
| `test_xfail_is_forbidden_under_python_tests` | scan yields 0 xfail sites |
| `test_the_p8_collected_count_is_self_measured` | nested `--collect-only` measured == `P8_COLLECTED` |
| `test_the_p8_ledger_pre_slice_baseline_is_bound` | the P8 ledger records 866 / 865 / 1 and the P7 release line exactly |
| `test_the_p8_delivered_baseline_is_the_measured_evidence_line` (added at step 9) | P8 delivered tuple literal on the P8 ledger + CHANGELOG + roadmap P8 rows; no stale P7 numbers on P8 rows |

Negative controls: a synthetic skip added in a temp tree is detected by the scan; an inventory entry without a tree site is
reported; removing the registry's env-var declaration reds the resolvability test.

### 3.5 File placement rule (keeps the 93-site inventory exact)

**P8 adds tests only by extending existing test modules** — `test_docs_evidence_ledger.py`, `test_decode.py`,
`test_hook_diagnostics.py`, `test_claim_matrix.py`, `test_doctor_lifecycle.py`. No new `test_*.py` module is created, so the
frozen 93-site inventory stays exact (the one new production module, `journal_lifecycle.py`, adds no test file). A new skip
site is a flag to the lead, not a silent inventory edit. The scan test may build synthetic temp trees for its controls
(under `tmp_path`, outside `python/tests`), which do not affect the inventory.

### 3.6 Honest limits (to record in the P8 ledger)

- The registry does not observe runtime skip counts; it counts declared default-firing skips. The static inventory covers site
  completeness, not behavior. A guard flip on an existing site (skips instead of runs, no new site) is caught only by the CI
  run summary — the P8 ledger records the measured baseline run as the observation.
- `P8_PASSED` is derived, not independently measured (D4-B's recorded trade-off; the test-engineer's D4-A dissent stays on
  the record). The suite exit code is the observation that non-skipped tests pass.
- Data-dependent skips can carry a different reason on another machine; identity is by site, not by runtime reason.
- The inventory is a review artifact: absorbing a rename requires a deliberate inventory edit, which is the point.
---

## 4. Contract 3 — G-66: sanitize payload-supplied directive text (D3: extend + sanitize, no untrusted label)

### 4.1 Premise, measured

Five payload sites reach model-visible directives through `_string()` only — no sanitization, no bound
(`runtime/decode.py:258` `permissionDecisionReason`, `:285` top-level `reason`, `:293` `additionalContext`,
`:299` `systemMessage`, `:303` `custom_instructions`), and a sixth exists through the transport: `launch_error`
(`:191-203`) becomes both the `hook_error` message and `DecodedHook.problem`. Legitimate producer output already exceeds
the 2,000-char stderr anchor (deny 2,135; context 2,211), so the stderr constant is not reusable. Channel authorship is trusted
(vendored hooks); content provenance is not.

### 4.2 Frozen functions and policies (same module: `runtime/decode.py`)

```python
STDERR_TAIL_CHARS = 2000                     # unchanged
STDERR_TRUNCATION_MARKER = f"[stderr truncated; showing last {STDERR_TAIL_CHARS} characters]"  # unchanged
STDERR_UNTRUSTED_MARKER = "[untrusted hook stderr]"  # unchanged

DENY_REASON_MAX_CHARS = 4000         # deny + ask share; measured legitimate max 2,135 (1.87x headroom)
BLOCK_REASON_MAX_CHARS = 4000        # POLICY-ONLY (unmeasured; see 4.6)
CONTEXT_MAX_CHARS = 8000             # measured legitimate max 2,211; multi-source join that grows with project/team/task count
SYSTEM_MESSAGE_MAX_CHARS = 2000      # measured 734
COMPACT_INSTRUCTIONS_MAX_CHARS = 2000  # measured 150
LAUNCH_ERROR_MAX_CHARS = 2000        # transport-generated text
DIRECTIVE_TRUNCATION_MARKER = "[text truncated; showing first {bound} characters]"  # head-preserving, derived from the bound

def sanitize_stream_text(text: str) -> str: ...                       # EXACT current _stderr_tail behavior
def sanitize_directive_text(text: str, *, bound: int) -> str: ...     # head-preserving, no label
def _strip_format_controls(text: str) -> str: ...                     # shared primitive (G-63 upgrades it in place)
```

- `sanitize_stream_text` is a pure rename of `_stderr_tail` (`:143-167`): strip -> if empty return "" -> if len <=
  `STDERR_TAIL_CHARS` return `[untrusted hook stderr]\n{text}` -> else `[untrusted hook stderr]\n{STDERR_TRUNCATION_MARKER}\n{text[-STDERR_TAIL_CHARS:]}`.
  Output must be byte-identical at step 6; the 11 G-62 witness tests (`test_hook_diagnostics.py:78,99,108,149,189,225,245,257,284,311,342`)
  are run before and after the commit with no edits.
- `sanitize_directive_text`: strip -> if empty return "" -> if len <= bound return it unchanged -> else
  `text[:bound] + "\n" + DIRECTIVE_TRUNCATION_MARKER.format(bound=bound)`. Sanitize first, then measure, then cut (same order
  as the stderr path: the budget measures surviving diagnostic text, not raw control bytes). No untrusted label: payload text is
  instructional (the gate's own instruction), and labelling it untrusted would tell the model to discount it (D3).
- A payload string that sanitizes to empty is treated as ABSENT: each site keeps its existing fallback (deny falls back to
  "PACT gate denied the call", ask/defer/notify/inject/block omit the text as today). No empty directive text is emitted.
- `_strip_format_controls` at step 6 is exactly today's composition `_CONTROL_CHARS.sub("", _ANSI_ESCAPE.sub("", text))`
  (`:77-84`); step 7 replaces its internals with the scanner (section 5) without changing the functions' signatures.

### 4.3 Per-channel bounds and the extraction-site manifest

| Channel | Source | Directive | Bound |
|---|---|---|---|
| `permissionDecisionReason` | `hookSpecificOutput` | deny/ask reason (and defer notify) | `DENY_REASON_MAX_CHARS` |
| `reason` | top-level, with `decision="block"` | block reason | `BLOCK_REASON_MAX_CHARS` |
| `additionalContext` | `hookSpecificOutput` or top-level | inject text | `CONTEXT_MAX_CHARS` |
| `systemMessage` | top-level | notify text | `SYSTEM_MESSAGE_MAX_CHARS` |
| `custom_instructions` | top-level | compact_instructions text | `COMPACT_INSTRUCTIONS_MAX_CHARS` |
| `launch_error` | transport parameter | `hook_error` message | `LAUNCH_ERROR_MAX_CHARS` |

Manifest: `PAYLOAD_EXTRACTION_SITES: tuple[PayloadSite, ...]` with `PayloadSite = (channel, source, directive_kind, bound)`,
one entry per row above, living next to the sites in `decode.py`.

**Boundary-assertion test** (`test_decode.py::test_every_payload_channel_is_manifested`): AST-scan `decode.py` for every
extraction expression that feeds a model-visible directive — the five `_string(...)` payload reads and the `launch_error`
parameter — derive the channel set, and assert SET equality with the manifest; a new site absent from the manifest fails the test.
Honest limit: an extraction introduced through a different helper is not caught automatically; the manifest is the reviewed
inventory of channels, and review is the last line.

### 4.4 `DecodedHook.problem` and the launch_error split (security discovery, in scope)

`problem` stays the BARE outcome sentence everywhere: `engine.evaluate()` substring-matches `problem` for
`"no file_path"` to classify a gate skip (`engine.py:230-235`, `:262`), so diagnostic text in that field could fake a skip.
The launch branch is the one place today where arbitrary transport text becomes `problem`; split it:

- `problem = "hook launch failed"` (fixed sentence; cannot contain `no file_path`).
- `message = "hook launch failed: " + sanitize_directive_text(launch_error, bound=LAUNCH_ERROR_MAX_CHARS)`;
  when the sanitized text is empty, `message = "hook launch failed"`.
- `stage="launch"` and `fatal=True` are unchanged.
- `test_decode.py::test_launch_failure_is_fatal` (`:191-196`) is updated: `problem == "hook launch failed"` and the message
  contains "python3 not found". A regression test asserts a hook_error whose stderr tail contains `no file_path` produces the
  diagnostic but NO `GateSkip` (the classifier stays keyed to the bare problem only).

`DecodedHook.payload` stays RAW: conformance reads it (`:315`), and sanitization applies only to directive text.

### 4.5 Docstring and ledger notes

`decode.py`'s rules docstring (`:16-47`) gains the layered boundary: stream-derived text is strip/tail-bound/labelled;
payload-derived text is strip/head-bound and unlabelled; the host renders directives structurally, not as a terminal; content
distrust (prompt injection, homoglyphs) remains. `docs/review/p7-evidence-ledger.md` section 6 (`:244-249`) is updated at
contract close: payload channels are sanitized and bounded per policy, content distrust remains, bounds are policy.

### 4.6 Tests (extend `test_decode.py`; extend `test_hook_diagnostics.py` for the shared primitive)

| Case | Assertion |
|---|---|
| deny/ask reason | ANSI/OSC/bidi stripped, then a value just over `DENY_REASON_MAX_CHARS` gets head-cut + marker; a value under it is unchanged |
| block reason | same policy at `BLOCK_REASON_MAX_CHARS` (labelled policy-only in the ledger) |
| additionalContext | 8,000 policy; a 2,211-char corpus-shaped context passes unchanged |
| systemMessage / custom_instructions | 2,000 policy; clean values unchanged |
| empty-after-sanitize | the directive falls back, never empties (deny fallback text; others omit) |
| launch error | `problem` fixed bare sentence; message carries the sanitized text; empty text message is bare |
| payload stored raw | `DecodedHook.payload` still carries the original strings |
| gate-skip | a message containing `no file_path` creates no `GateSkip` |
| G-62 regression | the 11 diagnostics witnesses pass with no edits; stream output byte-identical |
| manifest boundary | a synthetic unmanifested extraction is reported (control on the AST helper) |

---

## 5. Contract 4 — G-63: diagnostic format-control scanner (D6: targeted set, not all Cf)

### 5.1 Scanner states (frozen behavior)

`_strip_format_controls` becomes a single-pass state scanner. It replaces the regex composition at `decode.py:77-84`;
the constants remain only as named byte-class definitions if the implementation wants them. Behavior:

| State | Input | Action |
|---|---|---|
| TEXT | printable (including `\n`, `\t`) | emit |
| TEXT | `\x1b` (ESC) | -> ESC |
| TEXT | C0 except `\n`/`\t`; C1 (U+0080-U+009F) | drop |
| TEXT | targeted bidi/zero-width set (5.2) | drop |
| ESC | `[``` | -> CSI |
| ESC | `]` | -> OSC |
| ESC | `P`, `X`, `^`, `_` | -> DCS (DCS/SOS/PM/APC: ST-terminated) |
| ESC | other 0x40-0x5F (other Fe) | drop both bytes -> TEXT |
| ESC | anything else | drop both bytes -> TEXT |
| CSI | 0x20-0x3F parameter/intermediate | consume |
| CSI | 0x40-0x7E final | consume -> TEXT |
| CSI | end of input | unterminated: drop remainder, append marker, end |
| OSC | bytes until BEL (`\x07`) or ST (`\x1b\\`) | terminated: drop whole sequence -> TEXT |
| OSC | end of input | unterminated: drop remainder, append marker, end |
| DCS | bytes until ST (`\x1b\\`) | terminated: drop whole sequence -> TEXT |
| DCS | end of input | unterminated: drop remainder, append marker, end |

`UNTERMINATED_CONTROL_MARKER = "[unterminated control sequence dropped]"` is appended once at the cut point; it is part of the
sanitized string (so the reader knows text was dropped), and the bound is applied after it. Dropping an unterminated remainder
is the correct terminal-state-machine reading (the rest of the stream is inside the control string); it is declared here, not
discovered in review, and covered by a fixture.

### 5.2 Targeted control set (exact; NOT all category Cf)

Strip: U+202A LRE, U+202B RLE, U+202C PDF, U+202D LRO, U+202E RLO, U+2066 LRI, U+2067 RLI, U+2068 FSI, U+2069 PDI,
U+200B ZWSP, U+2060 WJ, U+FEFF BOM/ZWNBSP. **Preserve: U+200C ZWNJ and U+200D ZWJ** (required for correct Arabic/Indic shaping and
emoji sequences). All other category-Cf characters survive; that is the recorded residual, not a guarantee (homoglyphs,
combining marks and content spoofing also survive: the guarantee is a set, not "safe text").

### 5.3 Guarantee the tests assert

For every fixture, the sanitized output contains: no U+001B; no C0 control except `\n` and `\t`; no C1 control (U+0080-U+009F);
none of the 5.2 targeted set; ZWNJ and ZWJ preserved where the fixture carried them; a terminated OSC/DCS leaves no residue
(the whole sequence is dropped); an unterminated OSC/DCS leaves no residue plus exactly one marker. A traceback's legitimate
`\n`/`\t` structure survives. Escape-only padding longer than 2,000 sanitizes to nothing, so the stderr bound is not crowded
out (the existing sanitize-then-bound witness stays green).

Fixtures (`test_hook_diagnostics.py`): terminated OSC (title set), unterminated OSC, terminated DCS, unterminated DCS, bidi
RLO inside a path-like string, zero-width inside a word, nested ESC+CSI, escape-only padding > 2,000, a real traceback with
newlines/tabs, ZWNJ/ZWJ preservation control. Step 7 must keep all 11 G-62 witnesses green (their fixtures use terminated CSI/OSC
only and do not carry the targeted set).

### 5.4 Interaction and ordering

The scanner is shared by both sanitizers (G-66's channel policies are unaffected: the classes are dropped before the bound).
Step 6 lands the function split on the current regex composition; step 7 upgrades the composition in place. This ordering keeps
each commit independently verifiable and avoids rewriting the decode tests twice.

---

## 6. Contract 5 — G-67: corrected registration criteria (D7: registration only)

### 6.1 Settled causation (PREPARE section 5; recorded here because the plan's hypothesis was wrong)

The peer-review command's dispatch block DID run in P7: 12 `review_dispatch` events, all PR #37, every round listing the cold
reviewer; the `review_dispatch` schema is written by the command's own dispatch block, and no harness code emits it, so its
presence proves the command workflow executed. The command's `artifact_paths` emit instruction
(`vendor/.../commands/peer-review.md:378-387`) was therefore in force and **was skipped**. The P7 journal contains exactly ONE
`artifact_paths` event in 829: `workflow="plan-mode"`, `feature="p7-post-p6-heads"`, paths
`["docs/plans/p7-post-p6-heads-plan.md"]` (`2026-12-08T18:36:11Z`); zero `peer-review` events. `workflow_trace` occurs 0 times
anywhere in the tree; it is not a registered event type and must not be invented. Incidental doc-path mentions in 24
`agent_handoff`, 12 `dispatch_decision` and 11 `task_metadata_snapshot` events are not path-only recovery pointers and never
satisfy the criterion.

### 6.2 Registration sites and row contract

1. `docs/roadmap.md`: a new row after G-66 (`:143`). Frozen row content (wording may be tightened, criteria may not):
   - Area: Journal / Lifecycle.
   - Fact: the P7 peer-review workflow ran (12 `review_dispatch` rounds, cold reviewer listed) and its `artifact_paths` emit was
     skipped; the P7 journal carries one plan-mode pointer in 829 events and no review pointer; incidental mentions are not pointers.
   - Acceptance: "execution compliance and observability of the existing emit instruction — a peer-review-shaped completion writes
     at least one `artifact_paths` event (`workflow="peer-review"`, `feature=<feature-slug>`, `paths` = existing absolute review-doc
     paths enumerated independently of any HANDOFF) before the workflow's completion boundary; a consumer surfaces a missing pointer
     instead of silence; no new event type is introduced."
   - Status: REGISTERED / OPEN (not DONE in P8; no implementation test in P8).
2. `docs/roadmap.md` P7 out-of-scope paragraph (`:163`): append G-67 as a post-release finding.
3. `docs/review/p7-evidence-ledger.md` section 6: a new bullet after the payload bullet (`:244-249`) recording the journal
   counts, the skipped-emit causation, and that incidental mentions are not recovery pointers.
4. `docs/review/p8-evidence-ledger.md`: the registration entry (what P8 did and did not claim).

Do not edit the released P7 history row (`:253`) or the P7 ledger's frozen U-rows.

### 6.3 Explicit non-goals

- No vendor edit (the emit block lives in the vendored command; the playbook already carries it — `D7`).
- No harness-side emit-site invention and no new event type; the registered `artifact_paths` schema
  (`vendor/.../hooks/shared/session_journal.py:406`) is the only contract.
- No P8 test that "proves" G-67: the gap is execution compliance, not a mechanism; a synthetic emit test would witness the
  instruction shape, which is not the missing evidence. The row stays REGISTERED until a real workflow run supplies the witness.

---

## 7. Contract 6 — sequencing, shared files, serialization points

### 7.1 Corrected ten-step order

The plan's order is confirmed with two corrections: (a) the freeze split moves before criteria registration; (b) the
"one re-pin" applies to the P8 release record, not the current-tree pin (section 3.2). Corrected order:

| Step | Commit content | Test-count effect | Pin |
|---|---|---|---|
| 1 | **Freeze split**: P7 tier renames/scope narrowing, remove P7 self-measurement, add P8 tier constants + pre-slice binding + `docs/review/p8-evidence-ledger.md` sections 1/2/4/5 | adds P8 tests | set `P8_COLLECTED` in this commit |
| 2 | **Registration-first docs**: rewrite the five gap rows to witnessable criteria; add G-67; P7 out-of-scope paragraph; P7 ledger G-67 bullet | none (docs only) | unchanged |
| 3 | **G-61 extraction**: `journal_lifecycle.py` + test-module imports | neutral (same named tests) | unchanged |
| 4 | **G-61 consumer**: doctor block + `--strict-journal` + warning aggregation + doctor tests; lane check + header 35->36 | adds tests | bump |
| 5 | **G-60 atomic**: sidecar v2 + reader/checker + migration + RED controls | adds tests | bump |
| 6 | **G-66**: sanitizer split + six sites + manifest/boundary test + launch split; prove 11 G-62 witnesses first | adds tests | bump |
| 7 | **G-63**: scanner upgrade + guarantee fixtures + ZWNJ/ZWJ control | adds tests | bump |
| 8 | **G-64**: registry + frozen 93-site inventory (generated from the final tree, incl. all prior edits; see the §3.1 erratum) + static scan + derived counts | adds tests | bump (final tree) |
| 9 | **P8 release record**: `docs/review/p8-evidence-ledger.md` section 3 delivered tuple + its binding test; CHANGELOG/roadmap P8 rows; record the measured run (collected/passed/skipped, doctor, conformance, node) | adds one binding test | pin unchanged (record only) |
| 10 | **Close the record**: flip the five rows to DONE with their witnesses; G-67 stays REGISTERED/OPEN; honest limits | none | none |

### 7.2 Why the corrections

- **Freeze split first**: step 2 rewrites roadmap rows; the P7 binding test scans roadmap lines. Narrowing that scan to the P7
  release record must happen before the roadmap is rewritten, or a legitimate P8 row can red the P7 binding (and editing the P7
  released record to carry P8 counts is the one dishonest failure mode — lead confirmation #2).
- **Per-step pin**: a stale `P8_COLLECTED` would leave the Python suite red between steps, which breaks "each step independently
  verifiable". The P8 ledger's delivered tuple is the release record and is written exactly once, at step 9.

### 7.3 Shared files and no two steps collide

`test_docs_evidence_ledger.py`: steps 1, 8, 9 (sequential by design). `cli.py`: step 4 only. `runtime/decode.py`: steps 6, 7
(sequential by design). `claims.py` + sidecar + `test_claim_matrix.py`: step 5 only. `tools/lifecycle-lane.sh`: step 4 only.
Docs: steps 2, 9, 10. `journal_lifecycle.py`: steps 3, 4. No step needs a file another step holds.

### 7.4 Verification commands (pinned environment)

```bash
PATH=/Users/mj/.pyenv/versions/3.14.6/bin:<DSH bundled node>/bin:$PATH
PYTHONPATH=$PWD/python/src python3 -m pytest python/tests -q                 # collected/passed/skipped
PYTHONPATH=$PWD/python/src python3 -m pact_harness.cli conformance           # 48/0 expected until P8 changes it (it should not)
env -u CLAUDE_CONFIG_DIR node --test adapters/dsh/test/*.test.js            # 247/247
PYTHONPATH=$PWD/python/src python3 -m pact_harness.cli doctor               # exit 0, 0 errors
```

Step 6 additionally runs `python -m pytest python/tests/test_hook_diagnostics.py -q` before and after the commit (11/11 both
times). Step 3 runs `python -m pytest python/tests/test_session_journal_invariants.py -q` before and after (same count).
Step 4 records the developer-store doctor result (machine-local observation) in the P8 ledger.

---

## 8. Witness map (contract -> test)

| Contract | Primary witness tests |
|---|---|
| 1 G-60 | `test_claim_matrix.py`: R1-R8 controls (new), `test_the_committed_sidecar_is_a_complete_witness_snapshot`, `test_the_m1b_replay_reds_on_the_row_the_record_names`, `test_a_deleted_witness_entry_is_red` (updated) |
| 2A G-61 | `test_doctor_lifecycle.py`: six journal cases (new); `tools/lifecycle-lane.sh`: `doctor-journal-lifecycle`; existing `test_session_journal_invariants.py` unchanged |
| 2B G-64 | `test_docs_evidence_ledger.py`: inventory/registry/xfail/self-measure/pre-slice tests (new); delivered-tuple test at step 9 |
| 3 G-66 | `test_decode.py`: per-channel policy + manifest + launch split + raw payload + gate-skip (new); `test_hook_diagnostics.py`: 11 G-62 witnesses unchanged |
| 4 G-63 | `test_hook_diagnostics.py`: scanner fixtures + guarantee + ZWNJ/ZWJ control (new); 11 G-62 witnesses unchanged |
| 5 G-67 | docs binding only: the P7 ledger/p8 ledger text + roadmap row; no P8 mechanism test |
| 6 sequencing | the P8 self-measurement pin + the lane/Python suite runs recorded in the P8 ledger |

---

## 9. No-touch list and pin census (3-step sweep, per the architect discipline)

In-scope files, the pins that touch them, and the decision for each. Pin categories: **presence-marker**, **AST-shape**,
**text/literal**, **payload-key**, **script-string**.

| In-scope file | Pinning tests / surfaces | Category | Decision |
|---|---|---|---|
| `conformance/claims.py` | `test_claim_matrix.py` (imports `_read_witness_bindings`, `_check_witness_bindings`, `_is_runnable_witness`, `_split_witness`, `ClaimRow`, constants); `test_docs_evidence_ledger.py` U7 (requires `claim_matrix_bound_witness_missing` in claims.py) | AST-shape, presence-marker | preserve the U7 token; update the private-import surface and the two token assertions in step 5; no other module imports the private reader |
| `runtime/decode.py` | `test_decode.py` (directives, launch test); `test_hook_diagnostics.py` (markers, bound); `test_engine.py` (hook_error stage/fatal, GateSkip); `test_conformance.py` (launch detail comes from suite.py, not decode) | text/literal, presence-marker | keep directive kinds/stages; stream output byte-identical at step 6; only the launch `problem` sentence changes and its test is updated |
| `cli.py` | `test_cli.py`, `test_cli_extra.py`, `test_doctor_lifecycle.py`, `test_state_contract.py`, `test_tier_declarations.py`, `test_applicability.py`, `test_event_coverage.py`, `test_dev.py`; `tools/lifecycle-lane.sh` doctor substrings | payload-key, script-string | additive `journal` key + one flag; no existing key semantics change; the doctor tests are re-run; the lane's lifecycle/wake/agent_memory substrings are untouched |
| `test_docs_evidence_ledger.py` | itself; no other module imports it; pins the P7 ledger text, claims token, roadmap/CHANGELOG pages | text/literal | the P7 page text is byte-identical after the split; only constant names and scan scope change |
| `docs/conformance/witness-bindings.json` | `conformance/claims.py` + the two tests above | text/literal | v2 migration atomic in step 5; no other consumer |
| `tools/lifecycle-lane.sh` | `.github/workflows/lifecycle-lane.yml`; `docs/platforms/dsh.md` and plan/roadmap prose (no test pin on the header count) | script-string | header 35->36 and one check name; no test pins the header |
| `journal_lifecycle.py` (new) | `python/tests/contract/test_abi_import_graph.py` (AST import discipline) | AST-shape | stdlib + `from . import paths` only; no concrete adapter import; the test passes unchanged |
| `docs/roadmap.md`, `CHANGELOG.md`, `docs/review/p7-evidence-ledger.md` | `test_docs_evidence_ledger.py` (P7 tuple/status/rows), `test_docs_claims.py` prose declarations | text/literal | P7 released text byte-identical; P8 appends new rows/sections only; the P7 roadmap scan is narrowed to v0.9.0 rows in step 1 |

Not touched: vendored tree (no vendor edits, D7), `python/src/pact_harness/engine.py`, `contract/*`, adapters, memory/journal
backends, the P7 U-rows.

---

## 10. Risks, honest limits, and open items

### 10.1 Risks and mitigations

| Risk | Mitigation frozen here |
|---|---|
| A v1 sidecar silently degrades to "no level binding" | loud named failure; no silent fallback (1.5) |
| Rung check lands only in the committed-pair test, runtime stays blind | both surfaces tested: runtime stamp equality + committed-pair exactness (1.4, 1.6) |
| P8 rows red the P7 released-record binding | freeze split narrows the P7 roadmap scan before the roadmap is rewritten (3.2, 7.2) |
| Every test addition forces a P7 doc rewrite | two-tier measurement; P7 record immutable; per-step P8 pin; one release-record write (3.2) |
| Doctor defaults red on the live store | warnings by default; strict flag/lane carries the gate; no ignore-list (2.3) |
| Incidental refactor changes G-62 output | step 6 rename is byte-identical; 11 witnesses run before and after (4.2) |
| Payload bound truncates legitimate text | bounds are policy with measured headroom; over-bound TEST capture raises the bound with the measurement (4.3, 4.6) |
| Registry cannot express "every skip site" | counted registry + frozen 93-site inventory with SET-equality scan (3.3) |
| Inventory drifts on a rename | set equality makes a rename a deliberate inventory edit (3.3, 3.6) |
| New P8 test files change the 93-site count | P8 adds tests only to existing modules (3.5) |
| launch_error poisons gate-skip classification | fixed bare problem sentence; text stays in the message (4.4) |

### 10.2 Honest limits (record in `docs/review/p8-evidence-ledger.md`)

- G-60: a coordinated two-file forge still passes review; the binding is a commitment, not proof. The class RED is synthetic
  against committed data (no committed claimed class-B row).
- G-61: default doctor reports, strict enforces. The live store carries the recorded 8d763b06 anomaly and G-65-class findings;
  "doctor exit 0 on the live store" is a recorded machine-local observation plus the lane's real-store witness, not a committed
  fixture.
- G-63: the guarantee is a set, not "safe text" (homoglyphs, combining marks, other Cf survive).
- G-64: the registry counts declared default-firing skips; PASSED is derived; a behavior flip on an existing site is observed by
  the CI run summary, not by a test. The nested full-suite run is excluded by ruling.
- G-66: payload content remains distrusted after sanitization (prompt injection/homoglyphs); bounds are policy; the block bound
  is POLICY-ONLY until a real refusing-stop fixture is captured.
- G-67: registration only; no P8 evidence of an executed emit exists yet.
- G-65 stays excluded (evidence-blocked on vendor write-order); no allowance widening.
- Residual same-class unbound fields: `honestLimit` content, `evidenceProfile` provenance, `declaredBy` line identity.

### 10.3 Open items for the lead / CODE

1. **Block bound**: policy-only 4,000; TEST must capture a real refusing-stop emission before the bound is described as measured.
   If the captured emission exceeds 4,000, raise the bound with the measurement recorded (lead confirmation #3).
2. **P8 release line**: the P8 delivered tuple's release line is decided at the release close (step 9/10); the P8 ledger binds
   it then.
3. **Inventory count**: the frozen list must reproduce 92 from the 6.2 scan definition; a mismatch is a lead-flagged edit, never a
   silent count change.
4. **Doctor block for non-DSH adapters**: frozen as populated for every adapter (PACT-generic state); if the lead prefers
   DSH-only, that is a one-line change, but the journal invariant is not DSH-specific.
5. **New extraction channels**: any future channel must enter `PAYLOAD_EXTRACTION_SITES` and the policy table in the same change.

---

Frozen contract count: 6. No product code was changed by this phase.


