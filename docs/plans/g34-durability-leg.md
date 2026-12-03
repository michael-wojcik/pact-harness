# G-34 durability leg — lane specification (follow-up)

Status: specified by the architect in the P1 review round (2026-11-30), not implemented in P1. Owner when scheduled: the acceptance-lane owner (test-engineer). Basis: PR #5 design §4.7; all line references are to the P1 head 3efbe7d.

## Goal

One lane run proves end to end that (1) a `TaskCompleted` dispatch lost between the mirror claim and the emit is recovered by lead-activation reconciliation at the next session adoption, and (2) a second adoption cannot duplicate the HANDOFF or the snapshot.

## Mechanism — three DSH runs, same throwaway state root, same lead Session

1. **Run 1 (injection).** Install as today, but make the profile's worker interpreter a wrapper that exits 1 while `$WORK/fail-worker` exists. The installer writes `python: <interpreter>` into the throwaway profile config (`install/dsh.py:191`), so install the wrapper as that interpreter for all three runs and use a flag file to switch failure on/off. `ask()` fails open in shadow mode (`index.js:768-778`), so the run and the teammate flow still complete; the JS mirror still lands completed-with-handoff; the dispatch fails in the catch at `index.js:898/900/619-621`. Expected state after run 1: completed mirror, zero `agent_handoff` rows, no marker.
2. **Run 2 (recovery).** Remove the flag, re-run the headless profile adopting the same session: `dsh --profile $PROFILE --session-id <lead session id from run 1> --json "<resume prompt>"` (`dsh headless --help`: `--session-id <id>` adopts the persisted Session with this id). Same lead id → same `session-<id8>` team dir → the bridge's lead `agent/created` branch runs `backfillTaskMirror` and re-dispatches completed-with-handoff tasks (`index.js:720-741`). Working worker → exactly one `agent_handoff` row, marker created.
3. **Run 3 (duplicate proof).** Adopt the same session again. Reconciliation dispatches again; the vendor content-keyed marker (`agent_handoff_marker.py:441`) suppresses → row count and marker count unchanged.

Provider work: add a resume branch to `tools/memory_lane_provider.py` for the two resume prompts that makes zero tool calls, so runs 2-3 differ from run 1 only by the adoption.

## New checks (each FAILs, never NOT RUN, unless the stated prerequisite is absent)

- `g34-injection-observed`: after run 1, mirror exists / status completed / `metadata.handoff` non-empty; `agent_handoff` rows for the task == 0; `.agent_handoff_emitted` empty for the task; run1 stderr/jsonl shows the bridge dispatch-failure warn or the worker failure. If a row appears, FAIL — the injection did not take and the rest of the leg would be vacuous.
- `g34-recovered-on-adoption`: after run 2, exactly one `agent_handoff` row in the same lead session dir, handoff content equals the mirror's, exactly one marker file, and the mirror's status/revision/sha256 is unchanged from after run 1 (proves recovery needed no new board transition; the tool path and the revision-repair path were not used, so activation reconciliation is the only possible source).
- `g34-replay-suppressed`: after run 3, still exactly one row and one marker; existing `journal-snapshot-behaviour` stays exactly one `task_metadata_snapshot` (the snapshot has its own content-keyed namespace, `task_metadata_snapshot.py:474` — do not loosen it). Open question to settle in this leg: whether a second lead activation re-dispatch also produces a duplicate `task_metadata_snapshot` through the snapshot's own marker namespace (the cold re-check could not verify it from a single-activation lane).
- `g34-adoption-trigger`: the leg's own pre-flight — if run 2 emits nothing, FAIL with the diagnostic `adoption did not reconcile: agent/created may not fire on --session-id adoption (dsh-agent/src/index.ts:564)`. Honest NOT RUN is allowed only when the pinned DSH lacks `--session-id` (it exists in 0.2.2-rc.5) or the lead session id cannot be parsed from the context file; the lane's NOT RUN policy already counts that as failure.

## Budget, cleanup, constraints

- Two extra DSH runs (~20-30 s), 420 s timeout unchanged; keep run1/2/3 jsonl+err, marker listing, mirror sha256 before/after each run; live-state snapshot unchanged; profile uninstalled in cleanup as today.
- No vendor edits. No product change — this must prove the shipped code. If the leg shows adoption does NOT fire `agent/created`, that is a product finding: file the trigger change (e.g. reconcile on session adoption/load) as a separate task; do not paper over it in the lane.
- On close: roadmap G-34 → DONE with an evidence line naming the four checks; design §4.7 gets one sentence pointing at the leg; CHANGELOG bullet; refresh the lane check count and the suite counts in the same commit.
## Implementation findings (lane built 2026-12-03; product defect proven)

- **Lane implemented** as `tools/durability-lane.sh` + a provider resume branch + `.github/workflows/durability.yml`: three DSH runs on one throwaway state root/profile/session, 12 checks, deterministic at ~43 s per run pair.
- **First-adoption defect (G-34 stays OPEN).** After the injected dispatch failure, the FIRST adoption of the persisted lead session rewrites the mirror (`backfillTaskMirror`, ledger rewrite observed) but emits **zero** `agent_handoff` rows/markers/snapshots even after a 25.2 s settle; the NEXT adoption emits exactly one of each. A 5 s extended-liveness probe ruled out a process-exit race. Product finding filed (task-122) and the fix is in progress; the lane is the acceptance witness and is RED until the fix lands.
- **Spec open question settled.** On a later activation with the marker present, the re-dispatch is attempted (mirror rewritten) while `agent_handoff` rows, markers and `task_metadata_snapshot` stay exactly 1/1/1 — a second activation does NOT duplicate the snapshot through its own namespace.
- **Timing baked in.** A bounded 25 s settle after run 2 and a 10 s grace after run 3, because the dispatch is fire-and-forget; both values are asserted by the lane and must not be shortened without a fresh proof.
- **Spec staleness adapted (recorded in the lane header).** The worker-interpreter pin lives in the profile's `cordis.patch.yml` (installed through `install_dsh(interpreter=)`), not at the P1 line; `ask()` fail-open needs a pure-shadow throwaway profile (a default install enforces gates that would deny run 1); the lead session id comes from DSH's `--json` session event because no context file exists after an injected run; bridge warnings are not on headless stderr, so the wrapper's invocation log is the injection evidence; the dispatch is fire-and-forget, hence the settle/grace.
- **Isolation.** The lane's own isolation snapshot passes; earlier local failures were an external concurrent live memory-DB writer, not the lane (CI is isolated).