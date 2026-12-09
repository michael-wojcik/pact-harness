# P7 catalog capture record — decision to keep `exit_plan_mode` packaged

Status: evidence and decision record (docs only; no product change). Written
2026-12-08 in milestone **P7 — evidence integrity** (gap G-56).

## 1. Capture identity

The desktop profile produced a real agent-scope capture on 2026-12-08. It is
recorded here as a **point-in-time identity**, not as a committed artifact: the
bridge rewrites the activation record on every activation.

| Field | Value |
|---|---|
| Path | `/Users/mj/.pact/pact-harness/dsh-activation.json` (machine-local) |
| `activatedAt` | `2026-12-08T18:20:06.708Z` |
| `pid` | 57493 |
| Mode / `enforceGates` | mode `shadow`; `enforceGates` `["merge_guard_pre", "git_commit_check"]` (`gates` is empty in the record) |
| `tools.scope` | `agent` |
| `tools.names` | 60 names, including `exit_plan_mode` |
| Playbook | `/Users/mj/.dsh/profiles/desktop/pact-playbook.json` |
| `pluginRoot` | null (the profile composes the installed bundle) |
| Registrations | persona true, commands 13, skills 34 |
| sha256 | `ba90840d17e100b7fecd48891317ede5326eb732880bdc2e687f8f864debdc65` |

Authenticity checks done when reading it (2026-12-08): the `activatedAt` matches
the record's own tool-capture timestamp, the pid was the live GUI process, the
playbook path names the desktop profile, and the sha256 was recomputed over the
file. None of that makes the file reproducible on another machine or in CI.

## 2. Drift measurement

Definition: with a committed catalog of `live`, `packaged` and `bridge` rows
and one recorded capture:

- **live-row absence** = catalog `live` rows whose `native` name is absent from
  the capture, over the number of live catalog rows;
- **packaged-present** = `packaged` rows present in the capture, over packaged rows;
- **bridge-present** = `bridge` rows present in the capture, over bridge rows;
- **capture-not-catalog** = capture names with no catalog row, over capture names.

Catalog at this head: 64 rows = 51 `live` + 9 `packaged` + 4 `bridge`. Capture:
60 names. Measured 2026-12-08:

- **live-row absence: 1/51 = 1.96%** — `cua`.
- **packaged-present: 4/9** — `exit_plan_mode` and `office_render`,
  `office_convert`, `office_recalculate`.
- **bridge-present: 4/4** — `pact_agent`, `pact_agent_memory_append`,
  `pact_task_metadata`, `stop_agent`.
- **capture-not-catalog: 2/60** — `propose_action`, `pua_reference`.

The capture is **not a superset** of the committed live claims: one live row is
absent and two live names have no catalog row. A snapshot regeneration enforces
consistency in both directions (`catalog.py`: `snapshot_tool_unmapped`,
`snapshot_name_not_live`, `live_row_not_observed`), so a one-value edit is not a
legal change.

## 3. Decision

**KEEP `exit_plan_mode` at `availability: packaged`.** No catalog value is edited: the row keeps `canonical: ExitPlanMode`, `mutating: false`,
`channel: tool`, `policy: exempt`, `nativeAsk: true`, `evidence: source`;
the `observed` block keeps `captureScope: "sdk-bindings"` and is not re-stamped.

Reasons:

1. **Composition differs from the committed observed block.** The committed block
   describes the `pact` profile with `captureScope: "sdk-bindings"` and
   `agentPreset: null`; this capture describes the desktop profile under an
   `agent` scope. Re-stamping `observed` from it would replace one composition
   claim with a different, unstated one.
2. **The capture is not a superset.** `cua` is catalogued live but absent, and two
   capture names (`propose_action`, `pua_reference`) have no catalog row. Flipping
   `exit_plan_mode` alone would contradict the snapshot checks.
3. **It is machine-local and not CI-reproducible.** The path is under
   `/Users/mj/.pact`, is rewritten each activation, and cannot be committed as
   stable evidence. A class-A flip needs an artifact that a reviewer on another
   machine can check.

What the record does close: U2 at the **record level** — the desktop app did
capture an agent-scope set containing `exit_plan_mode` (G-16's capture repair
works on the real desktop composition). That is a composition observation, not a
claim that `exit_plan_mode` is live in the catalog.

## 4. Flip path (only if ever authorized)

A flip is a separate, authorized slice. It must move together:

1. **All four packaged-present rows** — `exit_plan_mode` plus the three
   `office_*` rows — never one row alone.
2. **The `observed` block** — re-stamped with the composition that actually
   produced the capture (profile, `agentPreset`, `captureScope: "agent"`, `at`),
   replacing the `sdk-bindings` statement.
3. **The snapshot** — regenerated only after `cua` is resolved: either it appears
   in the new observed capture (the capture composition must include it), or a
   decision re-classifies it out of `live` with its own record. Regeneration
   cannot pass while `cua` stays catalog-live and capture-absent — `catalog.py:324-325`
   fails `live_row_not_observed` — and the two unmapped names are either
   catalogued or declared.
4. **The bindings** — `adapters/dsh/test/tool_catalog.test.js` and
   `python/tests/test_tool_catalog.py` need RED-before-GREEN controls for the
   four-row move, the observed re-stamp and the snapshot regeneration.

Until then, the doctor keeps reporting the packaged row as declared, and the
catalog's live set is unchanged.

## 5. Honest limits

- One machine, one activation, one composition. It proves that composition only.
- The sha256 is not a content contract for future activations: the file is
  rewritten. `docs/review/p7-evidence-ledger.md` records it as point-in-time.
- No catalog or runtime behavior changes with this record.
