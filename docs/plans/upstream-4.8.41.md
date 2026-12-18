# PACT 4.8.39 → 4.8.41 — upstream delta assessment and sync plan

Status: read-only assessment, 2026-12-03, branch `upstream-4.8.41` cut from main `aee07c4`. **Docs-only**: no vendor edit, no pin move, no product code. The sync itself runs later on a branch cut from main after P3b/P4 merge. Every claim below was produced by commands recorded in §11 against a throwaway `/tmp` clone.
Inputs: `.github/workflows/upstream.yml` (release-radar), `tools/bump-radar.py`, `tools/sync-upstream.sh`, `harness/pact-pin.json`, `harness/upstream-surface.v1.json`, `harness/corpus/`, `python/src/pact_harness/upstream/*`, `python/tests/test_upstream.py`, `docs/plan.md` §288-300, `docs/progress.md` M5.

## 1. Summary and verdict

The release **reproduces the radar's L2 grade exactly**, and the L2 is caused by one hashed-module change plus two artifact-text changes — **none of which is a runtime behavior change in the plugin's executable code**:

| # | Surface difference | Kind | Level | Semantic read |
|---|---|---|---|---|
| 1 | `hooks/agent_handoff_emitter.py` | module-changed | **L2** | Docstring/comment only: one deleted line under "NOT responsible for:". No executable statement changed. |
| 2 | `reference/unattended-runs.md` | artifact-changed | L1 | Replaces `~/.claude/settings.json` with `{config_dir}/settings.json` and explains the config root. |
| 3 | `skills/pact-agent-teams/SKILL.md` | artifact-changed | L1 | Retires the "Confirm Memory Saved" step (`TaskUpdate(metadata={"memory_saved": true})`) and de-indents the surrounding list. |

Registrations, events, matcher tokens, tool sets, environment reads and decision tokens are **unchanged** (34/13/28/14/73), `pact upstream verify` on the 4.8.41 tree returns `ok: true` with no warnings and no unclassified env reads, conformance passes with no uncovered registration, and the committed 4.8.39 verdict corpus replays with 48/48 cells unchanged. The L2 therefore needs **review**, not mapping work: no vocabulary, applicability, gate-matrix or adapter change is implied.

The sync is **mechanical and low-risk**, but the script as written leaves two consistency gaps that the plan must close: the regenerated manifest keeps the **old pin fields** (inspect runs before the pin rewrite), and the script does **not harvest the corpus baselines** its own next run needs. Both are explicit post-steps below.

## 2. Method (read-only, reproducible)

The local vendored clone's `origin` points at `/Users/mj/Sites/pact-harness/vendor/pact-plugin` (which has tags only through v4.8.40), so a GitHub remote is added explicitly and the tag is fetched into `/tmp` — the vendored tree is never fetched into, checked out, or edited:

1. `git clone /Users/mj/Sites/pact-harness/vendor/pact-plugin /tmp/pact-upstream-4.8.41` (baseline v4.8.39 at `2b3c668`).
2. `git -C /tmp/pact-upstream-4.8.41 remote add github git@github.com:Synaptic-Labs-AI/PACT-Plugin.git`.
3. `git -C /tmp/pact-upstream-4.8.41 fetch github refs/tags/v4.8.41:refs/tags/v4.8.41` then `checkout v4.8.41`.
4. File diff: `git -C /tmp/pact-upstream-4.8.41 diff v4.8.39 v4.8.41` (full file-level review, which the manifest grade alone never licenses).
5. Surface work with the harness itself: `upstream inspect --portable` on the tree, `upstream diff harness/upstream-surface.v1.json <new>`, `upstream verify --plugin-root`, `conformance --plugin-root`, `corpus replay harness/corpus/pact-4.8.39.json --plugin-root`, `playbook build --plugin-root`.
6. Coupling greps in the harness for `memory_saved` and `unattended-runs`: **zero references outside `vendor/`**.

## 3. Delta inventory (two tagged commits, 151 files, +26,713/−279)

| Commit | Tag | Content | Product relevance |
|---|---|---|---|
| `ee954898` | v4.8.40 | Track B PTY outcome baseline (n=3): `bench/` fixtures, report/scorecard JSONs, bench tests; plugin.json/README version bump; `pyproject.toml` adds a ruff `extend-exclude` for `bench/tasks/*/fixture`; `scripts/fast_suite_exclusions.json` hash refresh | None at runtime; (the vendored tree grows ~24k lines of fixtures/tests) |
| `683212d4` | v4.8.41 | "Retire the memory_saved flag": skill text, reference doc, emitter docstring, version bump, test updates | The three surface differences above; no executable change |

**Normalized file-level read (product files only):**
- `pact-plugin/hooks/agent_handoff_emitter.py`: the single hunk deletes the comment line "- memory_saved enforcement (no hook enforces `memory_saved` today)." — confirmed by reading the full hunk; no code path changed.
- `pact-plugin/skills/pact-agent-teams/SKILL.md`: removes step 2 "Confirm Memory Saved" (the `TaskUpdate(metadata={"memory_saved": true})` instruction) and de-indents; **agent-facing behavior text changes** (agents stop setting that metadata), but nothing in the harness reads or writes it.
- `pact-plugin/reference/unattended-runs.md`: config-root wording; the harness keeps no copy and P4's `docs/platforms/dsh.md` already carries the DSH-specific correction.
- `pact-plugin/.claude-plugin/plugin.json`, READMEs: version stamps.
- `pyproject.toml`, `scripts/fast_suite_exclusions.json`, `bench/`, `pact-plugin/tests/`: repo/test infrastructure, not shipped runtime behavior; `run-upstream-tests.sh` clones the whole repo, so the new suite runs as-is.

## 4. Surface classification and harness mapping

| Surface item | Harness impact | Action |
|---|---|---|
| Module hash `hooks/agent_handoff_emitter.py` (L2) | None semantically (comment-only); the manifest hash must move | Regenerate `harness/upstream-surface.v1.json`; review the quoted hunk |
| `skills/pact-agent-teams/SKILL.md` (L1) | Skill bodies are **zero-copy**: `SkillSummary` records path+description, the bridge reads the file from the recorded path (`playbook/model.py` `SkillSummary`; `adapters/dsh/index.js:540-645`) | Nothing to regenerate for content; the DSH profile's skill path already points at `vendor/pact-plugin/pact-plugin/skills/…` |
| `reference/unattended-runs.md` (L1) | `references` is a list of **paths**, not bodies (`playbook/model.py` `Playbook.references`) | Nothing to regenerate |
| `personas/commands/protocols` | **No change** — the compiled playbook JSON is identical between the two trees once the plugin-root prefix is normalized (same 13 personas / 13 commands / 21 skills / 22 protocols / 3 references) | Optional profile reinstall only refreshes the `pact` version stamp |
| Registry / matchers / tool sets / env reads / decision tokens | **No change**; `upstream verify` ok, conformance ok | No adapter, vocabulary, applicability or gate-matrix edits |

## 5. What `tools/sync-upstream.sh v4.8.41` will do — exact effects and required post-steps

The script has **no dry-run**; it mutates the vendored submodule and the pin in the current checkout and never commits. In order:

1. `git -C vendor/pact-plugin fetch --tags --force --quiet origin` then `checkout v4.8.41` (gitlink and submodule HEAD move to `683212d4`).
2. Regenerate `harness/upstream-surface.v1.json` via `upstream inspect --portable`.
3. `upstream diff` against the saved manifest → **expect L2** with the three differences; L0-L2 is accepted, L3+ exits 3.
4. `upstream verify` → expect ok; `conformance` → expect ok; `corpus replay harness/corpus/pact-4.8.39.json` → expect 48/48 unchanged.
5. Rewrite `harness/pact-pin.json` to `{pactVersion 4.8.41, commit 683212d4…, tag v4.8.41}`.
6. Exit 0 if every check was green, else 3 (nothing committed either way).

**Post-step A — re-inspect the manifest after the pin rewrite (REQUIRED).** `inspect` fills the `pact` block from the **pin** (`cli.py:1442-1448` and `_load_surface_document` `cli.py:1517-1531`), and step 2 runs before step 5, so the regenerated manifest would carry `version 4.8.39 / commit 2b3c668` while the pin says 4.8.41. `python/tests/test_upstream.py:170-191` (`test_the_committed_manifest_matches_the_vendored_tree`) compares committed vs a fresh surface built from the pin and **fails on the `pact` key**. Simulation of the post-sync state shows exactly one differing key: `pact`. Fix: after the script, run `PYTHONPATH=python/src python -m pact_harness upstream inspect --portable --out harness/upstream-surface.v1.json` again (now pin=4.8.41), then confirm `upstream diff <manifest> <same tree>` is L0.

**Post-step B — harvest the corpus baselines (REQUIRED by the documented pipeline).** The script replays but never harvests, and it **silently skips an absent baseline** (`if [ -f "$BASELINE" ]`). After the bump:
- `PYTHONPATH=python/src python -m pact_harness corpus harvest --out harness/corpus/pact-4.8.41.json --plugin-root vendor/pact-plugin/pact-plugin` — the verdict matrix the next sync replays.
- `python -m pact_harness corpus harvest-upstream --repo /tmp/pact-upstream-4.8.41/pact-plugin --out harness/corpus/upstream/pact-4.8.41.json` (recorder; the qualify workflow does the same and uploads an artifact) — note `harness/corpus/upstream/` currently holds only `pact-4.8.38.json`, so `contract.yml`'s `upstream/pact-<PIN>.json` replay **skips today**; harvesting 4.8.41 closes it for the new pin (and the 4.8.39 gap is historical, not worth backfilling).
- `python -m pact_harness conformance --upstream-corpus harness/corpus/upstream/pact-4.8.41.json --parity` to prove the harvested frames pass.

## 6. Risks

| Risk | Mitigation |
|---|---|
| Stale manifest after the pin move (post-step A forgotten) | Contract suite fails on `pact`; the plan mandates the re-inspect, and a follow-up should fix the script's ordering (R1) |
| Missing corpus baselines (post-step B forgotten) | The next sync skips replay silently; harvest in the same PR and assert the files exist |
| 24k lines of bench fixtures drown the review | Review surface = the three product hunks + pin + manifest + corpus headers; bench/tests are declared non-runtime |
| Agent-facing skill text changes while the installed profile's playbook is from 4.8.39 | Skill bodies are zero-copy from the vendored path, so the new text is live on the next bridge load; the profile's `pact` stamp is stale until reinstall (R2) |
| Merge-order: sync branch must build on the merged P3b/P4 main | Cut the sync branch only after P3b/P4 merge (this docs branch is cut from the current main and docs-only) |
| Fetch/network assumptions | GitHub SSH fetch verified today; the clone's default `origin` is the local vendor path, so the GitHub remote must be added explicitly |

## 7. Acceptance plan (commands, expected)

| Check | Command | Expected |
|---|---|---|
| Pin/gitlink invariant | `tools/check-vendor-pin.sh` | OK 4.8.41 v4.8.41 683212d4 |
| Harness Python suite | `PYTHONPATH=python/src python -m pytest python/tests -q` | green (incl. the manifest-vs-tree test) |
| Bridge Node suite | `node --test adapters/dsh/test/` | green |
| Upstream's own suite | `tools/run-upstream-tests.sh` | green (the 4.8.41 suite, new tests included) |
| Conformance / parity | `python -m pact_harness conformance --parity` | ok, no uncovered registrations |
| Verdict corpus replay | `python -m pact_harness corpus replay harness/corpus/pact-4.8.41.json` | 48 cells unchanged |
| Upstream corpus parity | `conformance --upstream-corpus harness/corpus/upstream/pact-4.8.41.json --parity` | ok |
| Doctor | `python -m pact_harness doctor --require-tier T2` | green, tier unchanged |
| CI | contract-and-pin, state-contract, memory-lane, lifecycle-lane, upstream | green (the state/memory/lifecycle lanes are unaffected but run) |
| Review | L2 requires review: the quoted comment-only module hunk + the two artifact diffs + the pin/manifest/corpus files | lead + architecture approval recorded in the PR |

**Report to attach to the PR:** the L2 diff JSON (3 items), the `verify` ok JSON, the 48/48 replay JSON, the normalized playbook comparison (identical), and the post-step A/B command output.

## 8. Implementation plan — file-level change sets

**Branch/order:** after P3b/P4 merge, cut `upstream-absorb-4.8.41` from the merged main; run the script and steps below there. This docs branch (plan only) can merge before or after; it changes one file.

| Step | Command / edit | Files changed |
|---|---|---|
| 1 | `tools/sync-upstream.sh v4.8.41` (expect L2, exit 0; stop on exit 3) | `vendor/pact-plugin` gitlink 2b3c668 → 683212d4; `harness/upstream-surface.v1.json`; `harness/pact-pin.json` |
| 2 | Re-inspect after the pin rewrite (post-step A) | `harness/upstream-surface.v1.json` (pact fields 4.8.41) |
| 3 | Harvest both corpora (post-step B) + parity run | `harness/corpus/pact-4.8.41.json` (new), `harness/corpus/upstream/pact-4.8.41.json` (new) |
| 4 | Acceptance suite (§7) | — |
| 5 | Docs: `CHANGELOG.md` Unreleased bullet (absorb PACT 4.8.41; L2; memory_saved retirement; no runtime change); `docs/roadmap.md` §10 session-log row + the release-state paragraph; `docs/progress.md` M5 "pin now follows … 4.8.39" → 4.8.41 | those three |
| 6 | Commit the pin, manifest, corpora, docs; open the PR with the report (§7) | — |

**What is NOT in the change set:** no vendor content edit (the submodule bump is upstream's own commits), no adapter/runtime/product change, no new gate or conformance mapping. Reviewers should read the three product hunks from §3 rather than the 151-file submodule diff.

**Rollback:** `git checkout -- harness/pact-pin.json harness/upstream-surface.v1.json` and `git -C vendor/pact-plugin checkout 2b3c6688` (or discard the branch); remove the new corpus files. The vendored tree is a submodule gitlink, so no in-place vendor state can be lost.

## 9. Rulings needed

| # | Question | Recommended |
|---|---|---|
| R1 | The manifest-ordering gap is in `tools/sync-upstream.sh` (harness-owned tool): fix it now (product change, outside this docs-only task) or document the manual re-inspect and file a follow-up? | **Document now + file a follow-up gap** so the next sync does not depend on operator knowledge; fixing the script is a separate small PR (regenerate the manifest after the pin write, or pass the target version). |
| R2 | Refresh the installed DSH profile's playbook after the bump (version stamp 4.8.41)? | **Yes, once after merge** (`pact install dsh --profile …`) for an accurate stamp; behavior is already live zero-copy. |
| R3 | Harvest the 4.8.41 upstream corpus in the sync PR (runs PACT's suite through the recorder, adds runtime) or accept the contract-suite skip? | **Harvest in the sync PR** — it is the documented pipeline step and closes the parity lane for the new pin. |
| R4 | Keep the historical corpora (`pact-4.8.39.json`, `upstream/pact-4.8.38.json`)? | **Keep** — append-only evidence; pruning is not needed. |
| R5 | Review surface for the 151-file bump | **The three product hunks + pin + manifest + corpus headers**; bench fixtures declared non-runtime in the PR body. |

## 10. Open questions / unverified

- The radar's exact CI run id and artifact were not re-read (the task brief supplies its verdict); the local reproduction matches its L2 and its three items, which is the corroboration that matters.
- The upstream release notes (GitHub release bodies) were not fetched; the commit messages and diffs are the evidence used. If notes claim additional intent, they should be quoted in the sync PR.
- Whether any downstream consumer copies `reference/unattended-runs.md` verbatim (e.g., the persona banner string) was checked in this repo: no reference outside `vendor/`.

## 11. Evidence appendix (condensed command output)

- Pin: `pactVersion 4.8.39, commit 2b3c6688…, tag v4.8.39`; superproject gitlink `160000 commit 2b3c6688…`; vendor submodule clean at `v4.8.39`.
- Targets: `v4.8.40 = ee954898`, `v4.8.41 = 683212d4`; `v4.8.39..v4.8.41` = 2 commits, 151 files, +26,713/−279.
- Surface facts: 34 registrations, 13 events, 28 modules, 14 env reads, 73 artifacts; diff level **L2**, automatic false; differences: `module-changed hooks/agent_handoff_emitter.py (L2)`, `artifact-changed reference/unattended-runs.md (L1)`, `artifact-changed skills/pact-agent-teams/SKILL.md (L1)`.
- `upstream verify`: `ok true, errors [], warnings [], env_unclassified []`.
- `conformance --plugin-root` (4.8.41 tree): `ok true, uncovered []`.
- `corpus replay harness/corpus/pact-4.8.39.json` (4.8.41 tree): `ok true, cells 48, changes [], added [], removed []`.
- Playbook: 4.8.39 vs 4.8.41 builds → identical after normalizing the plugin-root prefix (same counts, same `pact` fields); live profile playbook `plugin_root = vendor/pact-plugin/pact-plugin`, so skill/reference reads are zero-copy.
- Post-sync manifest simulation: committed (script order) vs fresh (new pin) differs on `pact` only — the test that would fail.

2026-12-12 note: the recorded directory-form command was valid on Node 20; Node 24 requires the explicit glob (node --test test/*.test.js), which also executed any non-test file under test/ — see PR #56.
