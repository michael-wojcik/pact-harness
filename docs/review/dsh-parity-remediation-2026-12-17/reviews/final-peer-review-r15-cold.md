## What the diff claims to do

Derived from the diff and the files at `8148c037506dbd892247945851dd95745ce23f4f` only:

- Harden the DSH bridge’s private state handling: confined state-path reads/writes, owner/mode checks, private worker sockets and identity records, bounded worker framing, and ownership-preserving project-memory startup.
- Negotiate worker protocol v2 and represent `turn_stop` through the Python contract, decoder, engine, directives and DSH adapter, with a single-continuation guard on `agent/turn-stopping`.
- Normalize truthfully between installed DSH tools and the hooks’ expectations: derive aliases only from installed native fields, limit `apply_patch` target extraction, project hosted task schemas, flatten terminal and question results, and normalize background jobs and wake visibility.
- Add a doctor-visible forge-readiness record at lead activation, alias/catalog conformance checks, frozen parity evidence and closure verification, plus extensive Node/Python tests and documentation updates.

I did not read PR text, comments, commit-message text, avoided documentation/task/memory paths, or use task/messaging tools.

## Findings

### Blocking

None found. No reproduced failure showed a gate bypass, lost task state, incorrect parity verdict, or attributable test failure.

### Suggestion

1. **Forge-readiness writes follow predictable temporary symlinks.** [`forge_readiness.js:358–370`](/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/adapters/dsh/lib/forge_readiness.js#L358-L370)

   `writeForgeReadinessRecord` builds `.forge-readiness.<pid>.<Date.now()>.tmp`, writes it with `writeFileSync` and only afterward chmods and renames it. It does not validate the `pact-harness` directory, use a random name, or open with `O_EXCL | O_NOFOLLOW`. If another local principal can write a pre-existing or permissively created `pact-harness` directory, they can pre-create that temporary path as a symlink to another file. The write clobbers the target, chmods it to `0600`, and the rename publishes the symlink itself as `forge-readiness.json`.

   I reproduced this in scratch: with `Date.now` fixed and a planted temporary symlink, the victim’s content was replaced with `{\n  "probe": true\n}\n`, its mode became `0600`, and the final record path was a symlink to the victim. The usual per-user `~/.pact` setup limits exposure, so I rank this as hardening rather than blocking.

2. **Valid, case-variant Git configuration is reported as repository-unknown.** [`forge_readiness.js:163–169`](/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/adapters/dsh/lib/forge_readiness.js#L163-L170)

   The parser requires exactly lowercase `remote` section names and `url` keys. Git’s configuration syntax treats both case-insensitively. In a scratch repository containing:

   ```gitconfig
   [Remote "origin"]
       URL = https://github.com/example/project.git
   ```

   isolated `git remote get-url origin` returned `https://github.com/example/project.git`, while `repositoryFromCwd` returned `null`. The resulting record says `not-applicable` / `repository-unknown`, and the doctor sees a bogus degradation instead of probing forge readiness. Making the section/key recognition case-insensitive would avoid this uncommon but valid input.

### Nitpick

1. **Task-id trimming is applied to the checked path but not consistently to the actual leaf.** [`tasks.js:250`](/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/adapters/dsh/lib/tasks.js#L250), [`tasks.js:279`](/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/adapters/dsh/lib/tasks.js#L279), [`tasks.js:105`](/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/adapters/dsh/lib/tasks.js#L105)

   `taskFilePath` accepts and trims an id such as `" 3 "`, returning `.../3.json`, but `writeTaskFile` passes raw `task.id + '.json'` to the confined writer and `readTaskFile` also reads the raw filename. In a scratch probe, such an id produced `STATE_PATH_UNSAFE_NAME` on write and `{}` on read even though `taskFilePath` reported the valid path. Normal host-minted ids are unpadded, so this only affects direct/alternate callers; trim once and use the normalized id throughout.

## Merge-block sentence

I would not block this merge for these findings: the two readiness issues affect uncommon input/environmental hardening, and the task-id issue needs a programmatic caller supplying padded ids. What would block a merge is a normal-operation data-clobber path, a reachable hook bypass, an unsupported evidence claim, or a diff-attributable failing test; none was reproduced.

## Open questions

No unresolved questions about the code’s behavior.

Supplemental baseline note: the reported worktree runs had no failures. A separate merge-base control run at `1719b9cd75961d24376b44a4d0e7833355baa6be`, in a local clone with its remote removed and the worktree’s vendored plugin tree copied in, produced four failures absent from the `8148…` run: `test_memory.py::test_the_d2_guard_honours_an_explicit_state_root`, `test_memory.py::test_the_d2_guard_refuses_the_test_override_outside_a_temp_root`, `test_cli.py::test_paths_json_reports_separate_memory`, and `test_doctor_github.py::test_a_post_auth_timeout_is_unreachable`. These are pre-existing baseline/clone-environment mismatches, not failures introduced by the diff. The control ran the same Python command below; its status was clean before and after.

## Coverage boundary and receipt

### Commands and status

All reported runs began at HEAD `8148c037506dbd892247945851dd95745ce23f4f`; HEAD remained unchanged throughout. `git diff --check origin/main...8148c037506dbd892247945851dd95745ce23f4f` exited 0 with no status change.

| Run | Status before | Status after | Result |
|---|---|---|---|
| Node: `/Users/mj/n/bin/node --test adapters/dsh/test/*.test.js` | Only untracked `docs/` | Only untracked `docs/` | Exit 0; 489 passed |
| Python: `python3 -B -m pytest -q -p no:cacheprovider --tb=short python/tests` | Only untracked `docs/` | Only untracked `docs/`, plus external `docs/review/dsh-parity-remediation-2026-12-17/reviews/final-peer-review-r15-architect.md` | Exit 0; 1382 passed, 1 skipped, 1 warning in 318.13s |
| Supplemental merge-base control | Clean | Clean | Exit 1; 4 failed, 1109 passed, 1 skipped in 129.82s |

Tests used the prescribed hermetic environment, with scratch-local home/tmp/PACT_HOME/DSH_HOME/XDG directories and `TMPDIR=/private/tmp/pact-review-db331ca4/r15/tmp`; `CLAUDE_CONFIG_DIR` was not set. No `--basetemp` was passed. The Python run was not repeated because it began before the external untracked file appeared; that file was not written by a diff path. Final status was 278 untracked paths, all under `docs/`, and no tracked modification. Mutation probes were confined to `/private/tmp/pact-review-db331ca4/r15/probes`; they did not touch the worktree.

### Paths examined

- **Bridge:** `adapters/dsh/index.js` changed/new helper and event-wiring sections; `lib/decisions.js`, `lib/forge_readiness.js`, `lib/state_paths.js`, `lib/tasks.js`, `lib/team.js`, `lib/worker.js`; `lib/tools.js:103–957`; diffs of `lib/events.js`, `lib/tool-catalog.json`, and `fixtures/fake_worker.mjs`.
- **Project-memory guard:** `lib/project-memory-guard.js` was substantially reviewed in chunks; I do not claim a line-by-line reading of the small intervening ranges lost between chunks.
- **Python:** changed production code in `adapters/dsh.py`, `cli.py`, `conformance/catalog.py`, `contract/{__init__,codec,directives}.py`, `engine.py`, `runtime/{decode,project_memory,warm,worker_identity}.py`.
- **Evidence tooling:** `tools/parity_evidence/verify_closure.py` was the only large closure-generator module examined in depth.

### Changed paths not examined, with reasons

- **Barred by assignment:** `docs/plans/dsh-behavioral-parity-remediation.md`, `docs/architecture/abi.md`, all `docs/review/…` Markdown and tarballs. I did not inspect them.
- **Not line-reviewed; review focused on executable behavior and I relied on the executed suites rather than individual test reading:** every changed/added `adapters/dsh/test/*.test.js`; every added/changed `python/tests/test_*.py`; `python/tests/contract/{spec_only_host.py,test_abi_frame_equivalence.py}`. None was unreadable.
- **Not line-reviewed; parity witness/closure generators and probe harnesses were treated as supporting machinery rather than independently audited production logic:** `tools/parity_evidence/{__init__,archive,boundaries,cli,dispositions,frozen_fixture,host_contract_probe.mjs,probe_fork,receipts}.py` (including the `.mjs` member), and `tools/parity_witnesses/{__init__.py,runtime_witness_driver.mjs,runtime_witness_runner.py}`. `boundaries.py`, `dispositions.py`, and `frozen_fixture.py` were only outline-scanned; `receipts.py` was exercised indirectly through `verify_closure.py`.
- **Not reviewed line-by-line; documentation and generated conformance data were not used as evidence of executable behavior:** `README.md`, `docs/latency.md`, `docs/platforms/{dsh,unsupported}.md`, `docs/roadmap.md`, `docs/conformance/{claim-matrix,gate-matrix,witness-bindings}.json`.
- **Not examined individually; frozen binary/archive fixtures were exercised by tests rather than opened for review:** `python/tests/fixtures/dsh-parity-frozen-audit-98959a6.manifest.json`, `python/tests/fixtures/dsh-parity-frozen-audit-98959a6.tar.gz`, `python/tests/fixtures/frozen-baseline-98959a6.tar.gz`, plus the two `docs/review/.../phase1-evidence/*.tgz` files (also barred review artifacts).
- **Trivial package metadata not reviewed:** `adapters/dsh/package.json`, `tools/parity_evidence/__init__.py`, `tools/parity_witnesses/__init__.py` (the latter two are single-line package markers).
- **No separate lint suite was run:** the assignment states none exists; only `git diff --check` was used.
