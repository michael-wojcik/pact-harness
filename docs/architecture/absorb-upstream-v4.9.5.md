# Absorb upstream PACT v4.9.5 — architecture and delivery design

**Status:** DESIGN (architect-2, task #118; F3 roster-contract amendment task #125). No application code, bridge runtime, vendored plugin, or docs were edited by the architect; this document fixes the contract for the CODE task.

**Worktree:** `.worktrees/feat/absorb-upstream-v4.9.5` on branch `feat/absorb-upstream-v4.9.5` (base `origin/main` `8ba2224`, `chore(release): v0.11.1 released state`).

**Inputs read:** `docs/preparation/absorb-upstream-v4.9.5.md`; synced tree `harness/pact-pin.json` (`4.9.5` / `edfea49920a29789717c31c856e79e591fe76ab4`), `harness/upstream-surface.v1.json`, `harness/corpus/pact-4.9.5.json`; vendored `commands/bootstrap.md`, `agents/pact-orchestrator.md`, `skills/pact-agent-teams/SKILL.md`, `protocols/pact-protocols.md`, `protocols/pact-completion-authority.md`, `hooks/missed_wake_scan.py`, `hooks/peer_inject.py`; `adapters/dsh/index.js`, `adapters/dsh/lib/forge_readiness.js`; `python/src/pact_harness/playbook/compile.py`, `playbook/model.py`, `install/dsh.py`, `cli.py`; `python/tests/test_playbook_dsh_notes.py`, `test_playbook.py`, `test_docs_claims.py`, `test_docs_evidence_ledger.py`; `docs/platforms/dsh.md`, `docs/progress.md`, `docs/roadmap.md`.

**F3 amendment (2026-12-15, task #125):** TEST's F3 witness disproved the original claim that spawn-time `session_init` injects a teammate peer roster on DSH. The affected contract, tests, G-71 follow-up and wording below are corrected; runtime adapter changes remain out of scope for this pin.

## 1. Verdict

Absorption is **mechanical at the pin boundary and additive at the documentation/playbook boundary**. PACT v4.9.5's substantive change is an upstream prose contract for multi-agent peer consultation; the harness does not need new runtime code to pin it. What the harness owes is an honest, test-pinned DSH adaptation in the compiled orchestrator platform notes, plus accurate live docs and two recorded backlog entries for **pre-existing** DSH adapter gaps that v4.9.5 makes more visible:

1. **Team coordination wording arrives with the pin, but its DSH execution instructions do not exist yet.** The vendored bodies contain the literal `{team_config_path}` placeholder; the DSH compiler has no template engine for it, and the compiled platform notes reach only the orchestrator's system prompt — never a specialist's persona body. The note must therefore be written *to the lead* with the exact concrete path rule, the requirement to put the resolved path / peers / drain instruction in every dispatch's Task B description, and the truthful boundary-drain caveat.
2. **Boundary drain (G-70, pre-existing gap):** DSH mirrors an empty `inboxes/<name>.json` witness under the team directory but never populates it from native DSH messages. The upstream instruction "read the inbox, report `boundary-drain: inbox empty` if empty" would misreport an existence witness as an empty inbox. Until the bridge populates it, the note must direct teammates to report the vendored `boundary-drain: unavailable — <reason>` form with a fixed DSH reason, fail-safe, with the lead's directive-reflection check as backstop.
3. **Alarm timing (G-71, pre-existing gap):** the vendored `missed_wake_scan` peer-wait alarm is a hook directive on `UserPromptSubmit` and `SessionStart`. DSH delivers those at the lead's next prompt and at startup/resume, not at the compaction instant; `PostCompact` directives and `SubagentStart` (`peer_inject`) output are discarded. The note/docs must state this timing, never promise a compaction-time alarm or roster refresh, and must not claim a teammate's roster arrives at spawn (F3: spawn-time `session_init` resolves no lead-derived mirrored team config for the child session, and `SubagentStart` `peer_inject` output is discarded; the lead's dispatch task text is the only roster channel).

No bridge runtime change is in this task. Both gaps are recorded for the lead to add to the roadmap gap register; they were surfaced by this absorption, not caused by it.

## 2. Scope boundary (lead ruling)

**In scope**

- The four synced pin paths already dirty from `sync-upstream`: `harness/pact-pin.json`, `harness/upstream-surface.v1.json`, `vendor/pact-plugin` gitlink, `harness/corpus/pact-4.9.5.json`; commit them as produced, never hand-edit the vendor tree.
- `python/src/pact_harness/playbook/compile.py`: append the three PACT v4.9.5 bullets to `_PLATFORM_NOTES["dsh"]`.
- `python/tests/test_playbook_dsh_notes.py`, `python/tests/test_playbook.py`, and the P8 collected-count constant in `python/tests/test_docs_evidence_ledger.py`.
- `docs/platforms/dsh.md`: truthful state-root contract and a new peer-contract/limits subsection.
- `docs/progress.md`: current pin claims, corpus references, v4.9.5 absorption paragraph; correct the stale v4.9.4 'prepared, not released' sentence to the released history already in the page.
- `docs/roadmap.md` line 4: pinned PACT version claim only. Two new gap rows (G-70, G-71) are specified here for the lead to record; the CODE task edits line 4 only unless the lead assigns the rows.

**Out of scope**

- Any change under `adapters/dsh/` (no routing of compaction directives, no populating the mirrored inbox, no compiler template engine).
- Release work: tag, CHANGELOG, manifests, `RELEASED_PIN_VERSIONS` in `test_docs_claims.py`, or any claim that 4.9.5 is released. v0.11.1 is the current release; the pin absorption is prepared on the branch only.
- Frozen historical records (dated review/plan docs, earlier release claims) and the upstream parity corpus (`harness/corpus/upstream/` stays without `pact-4.9.5.json`; G-53 remains open).
- Kimi/ZCode fork assets on another session branch; untouched.
- New runtime enforcement, new hooks, new DSH task metadata fields, or edits to `vendor/pact-plugin` beyond the synced submodule pointer.

## 3. Upstream delta map (evidence from PREPARE)

| Area | v4.9.4 (`25030f89`) → v4.9.5 (`edfea499`) |
|---|---|
| Sync verdict | `sync-upstream.sh` exit 0; pin is L2 with 15 classified differences |
| Module diffs | 3 hooks changed: `hooks/missed_wake_scan.py` functional (peer-wait alarm); `hooks/peer_inject.py` docstring only; `hooks/shared/session_journal.py` comments / timezone-equivalent session-journal refactor only (no behavioral delta) |
| Prose diffs | 12 artifact texts: peer discovery, split `update:` (capped to 1 per peer per task) vs `question:` (uncapped), who-to-ask table, `awaiting_peer_response` waits, single-waiter missed-wake alarm, dispatch peer/team-config lines, boundary-drain protocol |
| Surface counts | unchanged: 53 conformance checks across 24 frames, 35-of-35 registrations, 0 errors/0 failures, verdicts unchanged; 73 artifacts, 29 hook modules, 14 env reads, 13 events, 35 registry entries |
| Verdict corpus | committed `harness/corpus/pact-4.9.5.json` (53 cells); upstream parity corpus not committed (G-53) |
| Playbook compile | 13 commands, 13 personas, 22 protocols, 3 references, 21 skills; `telegram-setup.md` excluded; warnings `[]`; prose declaration counts still `ToolSearch`=15 and `python3`=135; `{team_config_path}` remains literal |

Upstream contract specifics the DSH note must preserve:

- **Messages:** `update:` progress messages are capped at one per peer per task; `question:` messages are uncapped; use the who-to-ask table in `pact-agent-teams` to pick the peer. Both are advisory traffic — the boundary drain reconciles *directives* delivered since a teammate's last report.
- **Wait flag:** `awaiting_peer_response` names `expected_resolver` `peer` or `lead`, with `since` and `covers_since`; a 30-minute stale single-waiter wait is surfaced by the vendored `missed_wake_scan` hook. The alarm anchors on a valid `covers_since`, else `since`.
- **Dispatch fields:** every dispatch names the specialist's peers and the concrete Team config path; bootstrap's secretary spawn prompt contains `Team config: {team_config_path}.`; the persona requires those fields from the orchestrator's §2 rule and forbids hardcoding them. On DSH the lead's dispatch task text is the only roster channel (F3): spawn-time `session_init` injects no peer list.
- **Boundary drain:** upstream tells a teammate to read `inboxes/<name>.json` in the directory holding the team config path immediately before a protocol-boundary message. Accepted reports are `boundary-drain: inbox empty`, `boundary-drain: reconciled <n> directive(s) — <summary>`, or `boundary-drain: unavailable — <reason>` and proceed fail-safe. No read error / missing file / no path yields the unavailable form; the teammate must never write, truncate, or delete the inbox. The lead's Directive-Reflection Check is the backstop; the marker's absence makes the lead check harder.

## 4. DSH delivery architecture — where the new words can and cannot travel

### 4.1 Compile seam is lead-only

- `compile_playbook()` builds `Playbook.platform_notes` from `_PLATFORM_NOTES[platform]`; `Playbook.to_dict()` publishes it as the top-level `platform_notes` field; DSH install (`python/src/pact_harness/install/dsh.py`) and `pact playbook build` write that dict to `pact-playbook.json`.
- `adapters/dsh/index.js` `registerPersona()` finds the `pact-orchestrator` persona and composes `[orchestrator.body, playbook.platform_notes, DSH_NAMING_NOTES]` into the orchestrator system-prompt section. **Only this path consumes `platform_notes`.**
- On `agent/created`, a specialist receives only `PACT ROLE (<persona.name>):\n\n${persona.body}`; the DSH naming notes are likewise pushed only for the lead. Therefore:
  - a platform note phrased as an automatic rule for teammates would be invisible where it matters;
  - every new bullet must be phrased as a **directive to the lead** to carry the concrete values into each dispatch's task text (Task B description), with the bootstrap secretary spawn prompt's `Team config: <path>` also substituted;
  - the spawn-time roster injection does not exist on DSH: `session_init` runs under the child session id and resolves no lead-derived mirrored team config, and the `SubagentStart` `peer_inject` output is discarded. The lead's dispatch task-text `Your peers: ...` line from the lead's live roster is a teammate's only roster channel at spawn and thereafter; carry it in every Task B description so the teammate never derives peers from a stale file.
- The compiled command and persona bodies are static model instructions. The compiler's `rewrite_text` does not substitute `{team_config_path}`; it stays literal in the compiled `pact-bootstrap` command body. The note must say the lead substitutes it manually — no template engine exists.

### 4.2 Concrete Team config path and roster truth

The bridge's active state root is resolved in `adapters/dsh/lib/forge_readiness.js` `resolveStateRoot()` and used by `adapters/dsh/index.js`:

1. explicit `stateRoot` config when non-empty (and not containing `..`), else
2. non-empty `PACT_HOME` environment value (trimmed; `~`/`~/` expands under the home directory), else
3. `$HOME/.pact`.

The bridge exports that root as `CLAUDE_CONFIG_DIR` into the host process environment only when `CLAUDE_CONFIG_DIR` is unset (`exportHarvestRoot`). An operator-set value is left alone; if it differs from the state root the bridge logs a mismatch warning and does not correct it. `HOME` itself is untouched. So the note must not say `CLAUDE_CONFIG_DIR=PACT_HOME` unconditionally and must never hardcode `~/.claude`.

The team config path is `<state-root>/teams/<team_name>/config.json`. It exists only when a team config exists; when none does, every sentence using it is dropped. `members[]` is a snapshot: a listed member is not proof of a live process, and no fixed member count or member list may be assumed. The lead's live roster (from the session/team context) is the source for the `Your peers: ...` line. `docs/platforms/dsh.md`'s State neutrality section must be corrected to state the precedence/conditional-export rule rather than the current unconditional sentence. On DSH the lead's dispatch task-text `Your peers: ...` line is the only channel that carries that live roster to a teammate (F3); no spawn-time roster injection occurs.

### 4.3 Mirrored inbox witness vs native messages (G-70)

- The DSH bridge creates the session team's mirrored `teams/<team>/inboxes/<name>.json` files as existence witnesses. No bridge code populates them from DSH's native messages: native messages are delivered directly into the agent context, not mirrored to disk. A readable, empty stub is therefore **not evidence of an empty inbox**, and an absent/unreadable stub is not the only unavailability case.
- Upstream's boundary-drain instruction was written for a runtime with a live mailbox. On DSH a literal reading of the stub could make a teammate report `boundary-drain: inbox empty` while native directives are pending. That is a false negative, not a real drain.
- **Interim contract (this pin, via lead note):** the lead instructs every teammate in its dispatch task text not to report `boundary-drain: inbox empty` and to read the native messages delivered in its context; at a protocol boundary it reports the canonical unavailable form:

  `boundary-drain: unavailable — mirrored inbox is an existence witness only, not populated from native DSH messages`

  This is the vendored `unavailable — <reason>` form: proceed fail-safe, do not block, do not omit the drain line, and never claim directives were reconciled from the stub. The lead's Directive-Reflection Check remains the backstop: verify each delegate's boundary report against messages actually delivered in the session. The DSH-specific wording is emitted by the generated platform note; no vendored file is edited.
- **Follow-up G-70:** either populate the mirror from native messages with a real drain path, or give DSH a declared DSH-specific drain contract with machine-visible coverage/doctor witness. This absorption does not implement either.

### 4.4 Peer-wait alarm and roster timing (G-71)

- Upstream registers `missed_wake_scan.py` on `UserPromptSubmit` and `SessionStart`. Its peer-wait surface (`find_stale_peer_waits`, `build_peer_wait_surface`) emits an `awaiting_peer_response` alarm for a stale single-waiter wait whose expected resolver is peer or lead, anchored on valid `covers_since` else `since` (30-minute threshold), via `hookSpecificOutput.additionalContext`.
- DSH delivers `UserPromptSubmit` and `SessionStart` hook context to the lead at its next prompt and at startup/resume respectively. It does **not** deliver hook directives at the compaction instant: `compaction/end` runs `compact.post` fire-and-forget and discards directives (journaling side effects only), and it never synthesizes `SessionStart`/`SubagentStart` for compaction. The `SubagentStart` `peer_inject` output is also discarded. A teammate's roster is **not** injected through `session_init` at spawn: the hook receives the child session id, derives the child team name, finds no mirrored config whose lead session is the child, and returns no peer list. Only the lead's dispatch task-text `Your peers: ...` line carries a peer roster to a DSH teammate.
- **Interim contract:** never promise a compaction-time alarm or roster refresh; an already-stale wait surfaces at the next prompt or startup, and no automatic roster injection at spawn or refresh at compaction occurs today. Teammates find the resolved peer line only in the lead's dispatch task text (`Your peers: ...`), not in spawn-time `session_init`. A stale wait is not lost, only deferred to the next observable boundary.
- **Follow-up G-71:** route `PostCompact` directives to a model-visible sink (or declare compaction-event directive delivery machine-visibly unsupported with a witness); fix teammate roster delivery by either resolving the lead-derived mirrored team config for the child session in spawn-time `session_init` or delivering the discarded `SubagentStart` `peer_inject` output. Acceptance: a bridge/witness test shows a stale peer wait surfacing at next prompt/startup and either the compaction-time directive is injected or the limit is machine-visible, plus a machine-visible witness with a negative control (red on the current child-session/no-peer-list behavior) proving a spawned teammate receives its peer roster through the chosen channel.

## 5. Surface-by-surface design

### 5.1 Synced pin paths

Commit the four paths exactly as `sync-upstream` produced them: `harness/pact-pin.json` (`pactVersion` `4.9.5`, `commit` `edfea49920a29789717c31c856e79e591fe76ab4`, `tag` `v4.9.5`), `harness/upstream-surface.v1.json` (pact commit/tag/version `4.9.5`), `vendor/pact-plugin` gitlink at `edfea49920a29789717c31c856e79e591fe76ab4`, and new `harness/corpus/pact-4.9.5.json` (`pactVersion` `4.9.5`, `pactCommit` above, 53 cells). Do not regenerate or edit them in this task; tests that inspect the gitlink need the commit, so commit on the branch before claiming a clean verification run.

### 5.2 `python/src/pact_harness/playbook/compile.py` — exact addition

Append three bullets to the single `_PLATFORM_NOTES["dsh"]` string after the existing final bullet (the `tmux` bullet). Keep existing bullets byte-for-byte; join each new bullet with `\n`; no trailing newline is required. Use Python adjacent string literals, wrapping only at source line boundaries with a space so the runtime note reads as one paragraph per bullet. The logical text of each bullet must be exactly:

```text
- Team contract (PACT v4.9.5): compiled bodies keep the literal `{team_config_path}` placeholder; there is no template engine, so you substitute it manually. Derive the concrete path from the bridge's active state root — never hardcode `~/.claude`. That root is the `stateRoot` config when set, else non-empty `PACT_HOME`, else `$HOME/.pact`; the bridge exports it as `CLAUDE_CONFIG_DIR` when that variable is unset and leaves an operator-set value alone (a mismatch is warned, not corrected). When a team config exists, its path is `<state-root>/teams/<team_name>/config.json`; use that live path, and never assume a fixed member list or count, because `members[]` is a snapshot and a listed member is not proof of a live process. When no team config exists, omit the `Team config: ...` sentence. These platform notes reach only your orchestrator persona — teammates receive their persona body, not this note — so put the resolved `Team config: <path>` line, the `Your peers: ...` line from your live roster, and the boundary-drain statement below into every dispatch's task text (the Task B description); keep the bootstrap secretary spawn's `Team config: <path>` substituted too.
- Boundary drain (PACT v4.9.5): on DSH the mirrored `inboxes/<name>.json` files under the team directory are existence witnesses only; no bridge code ever populates them from DSH's native messages, so treat the mirrored inbox as unavailable, never empty. In every dispatch tell each teammate: do not report `boundary-drain: inbox empty`; read the native messages delivered to you, and report `boundary-drain: unavailable — mirrored inbox is an existence witness only, not populated from native DSH messages` at the protocol boundary. That is the vendored `unavailable — <reason>` form: proceed fail-safe without blocking or skipping the drain line, and never mark directives reconciled from the stub. You remain the backstop: verify each delegate's boundary report against the messages actually delivered in this session.
- Peer-wait alarms (PACT v4.9.5): the vendored `missed_wake_scan` hook surfaces a stale `awaiting_peer_response` wait on `UserPromptSubmit` and `SessionStart`, which DSH delivers to the lead at its next prompt and at startup/resume. DSH does not deliver hook directives at the compaction instant (PostCompact directives and the `peer_inject` `SubagentStart` output are discarded), so never promise a compaction-time alarm or roster refresh: an already-stale wait surfaces at the next prompt or startup. A teammate's roster does not arrive through spawn-time `session_init` on DSH — the hook runs under the child session id and resolves no lead-derived mirrored team config — so the lead's dispatch task-text `Your peers:` line from your live roster is the only roster channel and must be repeated in every Task B description.
```

**Wording constraints (normative):**

- Address the lead throughout (`you`, `your orchestrator persona`); never phrase a bullet as if teammates automatically read it.
- State the full state-root precedence and conditional export; never imply `CLAUDE_CONFIG_DIR=PACT_HOME` always, and never suggest a default path under `~/.claude`. The only `~/.claude` occurrence is the prohibition `never hardcode ~/.claude`.
- Derive the path from live state (`<state-root>/teams/<team_name>/config.json`); no fixed team member count or member list; `members[]` is a snapshot.
- The unavailable marker is exactly `boundary-drain: unavailable — mirrored inbox is an existence witness only, not populated from native DSH messages` (em dash `—`, lowercase reason, no trailing period inside the backticks), and the note itself must mention `boundary-drain: inbox empty` to forbid it.
- Alarm timing is next prompt / startup-resume, not the compaction instant; name the discarded paths (`PostCompact`, `peer_inject`/`SubagentStart`) and state that spawn-time `session_init` does not deliver a teammate roster on DSH — the lead's dispatch task-text `Your peers:` line is the only roster channel.
- Do not add placeholder syntax beyond `{team_config_path}` already present upstream. Do not change the existing note's ToolSearch, `{arguments}`, `stop_agent`, worktree, `/compact`, wait, goal-loop, or tmux statements; adjacent new topic bullets are additive.
- Because `prose_declarations` checks persona/command **bodies**, not `platform_notes`, the pinned counts `ToolSearch`=15 and `python3`=135 remain unchanged. Do not add either token to compiled bodies or create new commands/personas.

### 5.3 `docs/platforms/dsh.md`

Two coordinated edits, both inside the existing section structure so the gate-matrix fenced block and tier declaration lines are untouched:

1. **State neutrality (~line 446).** Replace the imprecise sentence "In production the bridge exports only `CLAUDE_CONFIG_DIR=PACT_HOME`; the user's `HOME` is untouched." with the verified behavior: the bridge resolves its state root as explicit non-empty `stateRoot` config, else non-empty `PACT_HOME`, else `$HOME/.pact`; it exports that root as `CLAUDE_CONFIG_DIR` only when the variable is unset, leaves an operator-set value alone and logs a mismatch warning without correcting it. Keep "the user's `HOME` is untouched" and the test-only `HOME` redirect note unchanged.
2. **New subsection after the `Team state`/`Session ids` bullets and before the known-prose paragraph in "PACT's Claude Code vocabulary on DSH"** (suggested heading `### Peer consultation, team config and boundary drain (PACT v4.9.5)`), covering:
   - compiled v4.9.5 prose keeps `{team_config_path}` literal because DSH has no template engine; the lead manually substitutes `<state-root>/teams/<team_name>/config.json` when a team config exists, omits the sentence when none exists, never hardcodes `~/.claude`, and never assumes a fixed member count;
   - the generated DSH platform note is appended only to the orchestrator prompt (`registerPersona`); teammates see only their persona body, so the lead carries the concrete `Team config: <path>` line, live-roster `Your peers: ...`, and boundary-drain instruction in every dispatch's task text (Task B description) and keeps the bootstrap secretary spawn's substituted line. That dispatch-text `Your peers: ...` line is the only roster channel on DSH (F3).
   - mirrored `inboxes/<name>.json` under the team directory are existence witnesses only, never populated from native DSH messages; teammates who see a static empty stub must not report `boundary-drain: inbox empty`; they report `boundary-drain: unavailable — mirrored inbox is an existence witness only, not populated from native DSH messages` in the vendored fail-safe form and proceed without blocking, with the lead's Directive-Reflection Check as backstop; link the limit to G-70 and state it is not a real drain;
   - peer-wait alarm timing and teammate roster: vendored `missed_wake_scan` on `UserPromptSubmit`/`SessionStart`; DSH delivers the alarm at the lead's next prompt and startup/resume, not at the compaction instant; `PostCompact` directives and `SubagentStart` `peer_inject` output are discarded; the alarm can arrive deferred at the next prompt/startup. A teammate's roster does not arrive via spawn-time `session_init` (the hook runs under the child session id and resolves no lead-derived mirrored team config), so the lead's dispatch task-text `Your peers: ...` line is the only roster channel; link to G-71. Don't promise compaction-time behavior.
   - Keep prose honest that this is the current adapter contract and the interim mitigation, not bridge enforcement.

Existing tests `test_gate_matrix.py` and `test_tier_declarations.py` still guard the gate block and tier wording; no existing test reads the new prose, so review of these two claims is human-witnessed plus the compile-note tests below.

### 5.4 `docs/progress.md` — exact claim mechanics

The page is claim-checked by `python/tests/test_docs_claims.py`; the CODE edit must satisfy all of it:

- **Line ~81 (M5 history):** update the corpus path to `harness/corpus/pact-4.9.5.json` (still 53 cells, 29 hooks). The regex in `test_every_corpus_baseline_named_in_progress_exists_and_follows_the_pin` scans the whole page; **every** `harness/corpus/pact-<version>.json` mention must name `4.9.5` and the file must exist with matching `pactVersion`/`pactCommit`.
- **Line ~97:** change to the exact claim `the pin now follows upstream's latest, 4.9.5` (or `the pin is now PACT v4.9.5`) as required by `test_the_progress_page_names_the_pin_of_record`.
- **Line ~250:** change to `the pin is now PACT v4.9.5`.
- **v4.9.4 paragraph (~285–301):** reword its corpus-path mention to avoid naming `pact-4.9.4.json` as a current path (e.g., "The 4.9.4 verdict corpus was harvested and committed at that pin (53 cells)"); the page may still describe released history. Correct the stale final sentence "The PACT 4.9.4 absorption is prepared on this branch; it is not released..." so it agrees with the page's release history (v0.10.1 / PR #? where recorded at line ~233): 4.9.4 was released as v0.10.1. Do not change the frozen release claims the milestone test lists.
- **New v4.9.5 paragraph immediately after the v4.9.4 paragraph:** record: pin `4.9.5` / `edfea499` (`edfea49920a29789717c31c856e79e591fe76ab4`); L2 with 15 classified differences; three changed modules — `hooks/missed_wake_scan.py` functional peer-wait alarm, `hooks/peer_inject.py` docstring-only, `hooks/shared/session_journal.py` comments/tz-equivalent refactor (no behavior change) — and 12 prose artifact texts covering peer discovery, split `update:` (1 per peer per task, capped) vs `question:` (uncapped), who-to-ask table, `awaiting_peer_response` waits, single-waiter missed-wake alarm, dispatches naming peers + team-config path; no new registry/matcher/env/event/artifact surface (35 registrations, 73 artifacts, 29 hook modules); conformance 53 checks across 24 frames, 35/35 registrations, 0 errors / 0 failures, verdicts unchanged from 4.9.4; verdict corpus `harness/corpus/pact-4.9.5.json` (53 cells); playbook compile 13 commands / 13 personas / 22 protocols / 3 references / 21 skills, `telegram-setup` excluded, warnings `[]`, prose counts `ToolSearch`=15 / `python3`=135; and end: prepared on this branch, not released; tag and release-close remain a separate user decision.
- **Honest-state sentences required by `test_the_upstream_parity_corpus_state_is_honest`:** include all three exact normalized claims — "upstream parity corpus is a CI/recorder artifact not committed for this pin", "`harness/corpus/upstream/` has no `pact-4.9.5.json`", and "G-53 covering the sync pipeline's corpus-harvest gap". Keep `harness/corpus/upstream/pact-4.9.5.json` absent; the 4.8.38 harvest remains.
- **Release guard:** `RELEASED_PIN_VERSIONS` stays `{4.8.42: v0.6.2, 4.9.1: v0.8.0, 4.9.4: v0.10.1}`; progress plain text must NOT contain `The PACT 4.9.5 absorption is released as`. Say "prepared" / "not released."

### 5.5 `docs/roadmap.md` line 4 and backlog entries

Line 4 currently reads: `Current release: v0.11.1 (PR #60 → `edc9e2b`; tag `v0.11.1`; release workflow on the tag). Pinned PACT plugin: v4.9.4 (`25030f89`).` Change only the pinned claim to `Pinned PACT plugin: v4.9.5 (`edfea499`).` Keep the release claim unchanged.

For the lead to record in the gap register (highest existing ID measured as G-69, so G-70/G-71 are next free), proposed rows:

```markdown
| G-70 | DSH/Peer comms | The mirrored `inboxes/<name>.json` exists only as an empty existence witness and is never populated from DSH native messages; v4.9.5's boundary-drain prose tells teammates to read it, so a readable stub can be misreported as `boundary-drain: inbox empty` while native directives are pending | P1 | Populate the mirror from native DSH messages or give DSH a declared drain path that reconciles them; until then the generated DSH platform note directs every dispatch to report `boundary-drain: unavailable — mirrored inbox is an existence witness only, not populated from native DSH messages` and keeps the lead's Directive-Reflection Check as backstop; acceptance: a bridge test proves a delivered native message is mirrored/reconciled (or a declared unsupported contract with a machine-visible witness), and the note/doc claim is test-pinned | OPEN |
| G-71 | DSH/Lifecycle | PostCompact hook directives are discarded at `compaction/end` and the `peer_inject` SubagentStart envelope is discarded, so v4.9.5's peer-wait alarm does not arrive at the compaction instant on DSH and surfaces only at the lead's next UserPromptSubmit or SessionStart (startup/resume). A teammate's spawn-time `session_init` runs under the child session id and resolves no lead-derived mirrored team config, so no peer roster is injected at spawn or refreshed at compaction; the lead's dispatch task-text `Your peers: ...` line is the only roster channel | P2 | Route PostCompact directives to a model-visible sink or declare the event's directive delivery machine-visibly unsupported with a witness; fix teammate roster delivery by either resolving the lead-derived mirrored team config for the child session in spawn-time `session_init` or delivering the discarded `SubagentStart` `peer_inject` output; acceptance: a bridge/witness test shows a stale `awaiting_peer_response` wait surfaces at the next prompt/startup and either the compaction-time directive is injected or the limit is machine-visible, plus a machine-visible witness with a negative control (red on the current child-session/no-peer-list behavior) proving a spawned teammate receives its peer roster via the chosen channel | OPEN |
```

## 6. Test design, witnesses and count accounting

### 6.1 `python/tests/test_playbook_dsh_notes.py`

Reuse the module's existing `plugin_root()` and `dsh_notes` fixtures (the fixture compiles the playbook with the pin's `pact_version`/`commit`, asserts `platform == "dsh"`, returns `platform_notes`). Do not add `pytest.skip` or `@pytest.mark.skip*` call sites: the P8 skip inventory is an exact-set assertion. Add four plain test functions (recommended names):

1. `test_v495_team_config_path_is_derived_from_the_dsh_state_root(dsh_notes)` — asserts the note contains `<state-root>/teams/<team_name>/config.json`, `stateRoot` config when set, non-empty `PACT_HOME`, `$HOME/.pact`, `CLAUDE_CONFIG_DIR` when unset / operator-set value left alone, `never hardcode `~/.claude``, `omit the `Team config: ...` sentence`, `never assume a fixed member list or count` / `members[]` / `snapshot`, `platform notes reach only your orchestrator persona`, `Team config: <path>`, `Your peers: ...` (use stable exact fragments from section 5.2; do not assert absence of the string `~/.claude`, since the prohibition intentionally names it).
2. `test_v495_boundary_drain_mirrored_inbox_is_only_a_witness(dsh_notes)` — asserts `inboxes/<name>.json`, `existence witnesses only`, `no bridge code ever populates them from DSH's native messages` (or tight equivalent), the exact canonical marker with em dash and reason `mirrored inbox is an existence witness only, not populated from native DSH messages`, presence of the forbidden `boundary-drain: inbox empty`, `fail-safe`, `backstop`, and that the note forbids marking directives reconciled from the stub.
3. `test_v495_peer_wait_alarm_timing_is_stated_honestly(dsh_notes)` — asserts `missed_wake_scan`, `awaiting_peer_response`, `UserPromptSubmit`, `SessionStart`, `next prompt`, `startup/resume`, `compaction instant`, `PostCompact`, `peer_inject`, `SubagentStart` discarded, and never promise a compaction-time alarm/roster refresh; then asserts the F3 truth: a teammate's roster does **not** arrive through spawn-time `session_init` on DSH, the hook runs under the child session id, resolves no lead-derived mirrored team config, and the lead's dispatch task-text `Your peers:` line is the only roster channel and must be repeated in every Task B description; includes the negative-control assertion that the false phrase `a teammate's roster arrives through session_init at spawn` is absent. Edited in place — no new test function, so `P8_COLLECTED` stays 1110.
4. `test_compiled_playbook_keeps_team_config_placeholder_and_publishes_v495_notes(...)` — call `compile_playbook(plugin_root(), pact_version=pin.pact_version, commit=pin.commit)` directly (existing `pin` fixture), inspect `playbook.to_dict()["platform_notes"]` for the three new topic statements including the exact boundary-drain marker; locate the compiled command `pact-bootstrap` in `playbook.commands` and assert its body contains the **literal** `Team config: {team_config_path}.` and was not auto-substituted with a concrete path, while the note itself tells the lead to substitute. This witnesses JSON publication of the notes plus the no-template-engine fact. (No separate JS test is required; `adapters/dsh` wire tests already assert `platform_notes` are appended to the `pact:orchestrator` system-prompt section.)

Extend `python/tests/test_playbook.py::test_platform_notes_explain_the_substitutions` (no new test count) to also assert `{team_config_path}` appears in `playbook.platform_notes` alongside existing `ToolSearch`/`{arguments}` checks.

### 6.2 P8 collected/skip accounting (`python/tests/test_docs_evidence_ledger.py`)

`P8_COLLECTED = 1106` at line 103 is self-measured by a nested collect-only run and must equal the suite's collected count. With the four new test functions above (and no other new test items), remeasure and set it to **1110** in the same commit; if the implementer adds/renames tests or parametrization, update the number to the actual measured count and its comment. Do not touch frozen P7/P8 delivered tuples (`P7 866/865/1`, v0.9.0; `P8 delivered 914/913/1`) or `P8_SKIP_REGISTRY` (one opt-in journal test). No new skip calls/call sites — the exact-set skip inventory includes `test_playbook_dsh_notes.py::plugin_root[skip_call#0]` and `[skip_call#1]` (102 entries on the merged tree) and must stay unchanged.

### 6.3 Verification commands (run in the worktree after committing sync + changes)

- `pytest python/tests/test_playbook_dsh_notes.py python/tests/test_playbook.py python/tests/test_install_dsh.py python/tests/test_docs_claims.py python/tests/test_docs_evidence_ledger.py python/tests/test_gate_matrix.py python/tests/test_tier_declarations.py -q`
- full Python suite (`pytest python/tests -q`) including pin/corpus/submodule tests; JS wire test that checks compiled `platform_notes` inclusion in `pact:orchestrator` (existing `adapters/dsh` suite) if runnable.
- Sanity greps: every `harness/corpus/pact-*.json` mention in `docs/progress.md` names `4.9.5`; compile output contains exactly the three new bullets with the exact marker; no changes under `adapters/dsh/`, `vendor/pact-plugin` files beyond synced gitlink, `RELEASED_PIN_VERSIONS`, or frozen ledger constants.

## 7. Risks and explicit non-goals

- **Lead-only channel risk:** the platform note is visible to the lead only, and its dispatch instruction is honored by model compliance, not runtime enforcement. Mitigated by exact note tests, docs, and the lead backstop. A future bridge change could inject tool-specific notes into teammate prompts, but that is runtime work outside scope.
- **False drain risk (G-70):** even with the note, a teammate could read the static stub and report empty if the lead omits the caveat from a dispatch; the lead's Directive-Reflection Check catches pending directives. Full fix is G-70.
- **Deferred alarm (G-71):** a stale peer wait may wait until the next lead prompt/startup instead of firing at compaction; the wait is not dropped. Full fix is G-71.
- **No release implication:** the pin move and docs say prepared, not released; CHANGELOG/tag/manifests remain for a release-close task. `RELEASED_PIN_VERSIONS` and existing release claims are untouched.
- **Historical docs untouched:** earlier dated plans/reviews mentioning older pins remain history; only live claims and the new paragraph change.

## 8. Acceptance checklist for the CODE task

- [ ] Four synced pin paths committed unchanged; gitlink at `edfea49920a29789717c31c856e79e591fe76ab4`; `harness/corpus/pact-4.9.5.json` present and matching the pin.
- [ ] `_PLATFORM_NOTES["dsh"]` gains exactly the three bullets from §5.2, phrased to the lead; existing bullets untouched; no counts change (`ToolSearch`=15, `python3`=135).
- [ ] Four new tests in `test_playbook_dsh_notes.py` + extension in `test_playbook.py` pass and reuse fixtures with no new skip call sites; compiled-output test verifies literal `{team_config_path}`.
- [ ] `P8_COLLECTED` remeasured/updated (1110 if exactly four new tests); frozen ledger constants untouched; skip inventory unchanged.
- [ ] `docs/platforms/dsh.md` state-root sentence truthful and new v4.9.5 peer-contract subsection covers path rule, placeholder, lead-only delivery, mirrored-inbox witness/G-70 marker/fail-safe/backstop, deferred peer-wait alarm and no spawn-time teammate roster injection (dispatch task-text `Your peers: ...` line only)/G-71; gate-matrix/tier lines preserved.
- [ ] `docs/progress.md` pin claims, all corpus path mentions, v4.9.4 stale sentence, and new v4.9.5 paragraph satisfy `test_docs_claims.py`; honest upstream-corpus state present; no release claim for 4.9.5.
- [ ] `docs/roadmap.md` line 4 names PACT `v4.9.5` (`edfea499`); G-70/G-71 rows handed to lead for recording.
- [ ] Target tests and full Python suite green on committed state; handoff records produced/decisions/reasoning/uncertainty/integration/open_questions.