# Round-6 cold peer review — historical, superseded by Round-7 remediation

Reviewed tracked source HEAD 5b6f7ef80771f262ea1085c3b223728a21c441cc. Verdict: B-01 blocking. Report delivered by anonymous cold reviewer agent-7 on 2026-12-17.

## Full cold report (formatting condensed; findings and receipts retained)

Cold review report — diff origin/main...5b6f7ef80771f262ea1085c3b223728a21c441cc

### Blocking

**B-01 — pwsh → Bash is declared, but installed pwsh results are never normalized to the Bash response shape.**
Locations: adapters/dsh/lib/tools.js:64–65, adapters/dsh/lib/tools.js:664–668; event path adapters/dsh/lib/events.js:172–175,219.

The new alias table maps native pwsh to canonical Bash, so events reach pinned hooks with tool.canonical === "Bash". But normalizeToolResult only admits the installed nested foreground DTO when native === "bash"; native pwsh falls through to return { value }.

That branch is wrong for the installed host under review. Source extracted read-only from /Applications/DeepSeek Harness.app/Contents/Resources/app.asar, dsh/node_modules/@deepseek-ai/dsh-tool-pwsh/src/index.ts, declares PwshForegroundResult with the same nested shape as Bash — kind:"foreground", cwd, exitCode, signal, timedOut, aborted, timeoutMs, stdout:{text,truncated,...} and stderr:{...} — and canonicalPwshResult emits it. The tests actually preserve the bug: adapters/dsh/test/tool_normalization.test.js:153–157,296–299,776–778 explicitly expect native pwsh to remain wrapped, including when given a valid installed foreground DTO. They therefore test an incomplete replica of the producer contract, not the installed pwsh producer.

Concrete failure: an operator approves a destructive pwsh command such as git branch -D feature. merge_guard_pre runs because the call is canonical Bash, consuming one use of a token with MAX_USES = 2. The command succeeds. The installed host returns the nested foreground DTO, and the bridge sends tool_response = { value: { kind: "foreground", stdout: { text: "Deleted branch …" }, … } }. The pinned hooks/merge_guard_post.py expects top-level string stdout/stderr and interrupted: false (around lines 1510–1525, 2102–2227); it therefore does not recognise the operation as successful. For branch deletion there is no independent PR-state confirmation to rescue it, so the token is not retired and its remaining approval use can authorise a second destructive invocation without a fresh user approval. That defeats the pinned success-retires-token invariant documented in shared/merge_guard_common.py:154–158,227 and merge_guard_pre.py:462–467. Other post-hooks expecting the flattened Bash response also receive an opaque wrapper.

Fix: admit native pwsh through the same strict installed-foreground normalizer as native bash (the DTO is identical for the fields relevant here), and replace the tests that assert the wrapped result with installed pwsh producer witnesses. If pwsh is deliberately unsupported, claiming it as a Bash alias without the Bash response contract is still inconsistent.

### Suggestion

**S-02 — AskUserQuestion normalization discards installed free-form custom answers.**
Locations: adapters/dsh/lib/tools.js:790–815 (especially line 808), adapters/dsh/lib/tools.js:640–642.

Installed rc.4 dsh-tool-ask-user/src/index.ts emits answers: [{ id, selected: string[], custom?: string }]. Its schema states that selected may be empty with no custom for an explicit skip, and custom is an optional free-form answer. answersByQuestion never reads custom; an answer with selected: [] and nonblank custom is skipped, returns undefined, and becomes the raw { value: … } wrapper. An answer with both selected labels and typed caveat text silently drops the caveat.

Concrete failure: for a destructive command-bearing approval question, the operator types a custom answer rather than clicking a listed label. Pinned merge_guard_post.py:2251–2305 reads tool_response.answers as a dict and, for this command-bearing bundle, emits its deliberate refusal advisory when an answer is present but does not match an allowed label. With the adapter's dropped answer it receives no mapping, so neither approval nor the intended mismatch/refusal advisory occurs. This does not bypass approval — pinned hooks refuse free text by design — but it loses installed user input and degrades the promised hook-facing parity. Preserve custom in a hook-interpretable form, with tests for custom-only and selected-plus-custom answers.

### Nitpick

Nothing found.

### Coverage boundary and receipt

Tree receipt: reviewed worktree /Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16. Before, between and after reported runs, git rev-parse HEAD was 5b6f7ef80771f262ea1085c3b223728a21c441cc, and git status --porcelain --untracked-files=all showed only untracked docs/ paths (229 entries). No tracked file was changed. Review probes read-only; scratch under /private/tmp/pact-review-db331ca4/r05.

Node suite — 451 passed, 0 failed, 0 skipped: from adapters/dsh, TMPDIR=/private/tmp/pact-review-db331ca4/r05/tmp env -u CLAUDE_CONFIG_DIR GIT_CONFIG_GLOBAL=/dev/null /Users/mj/n/bin/node --test test/*.test.js (~17.2 s).

Python suite — 1339 passed, 1 skipped, 1 warning: from worktree with PYTHONPATH=<worktree>/python/src, PACT_PLUGIN_ROOT=<worktree>/vendor/pact-plugin/pact-plugin, PYTHONDONTWRITEBYTECODE=1, TMPDIR=/private/tmp/pact-review-db331ca4/r05/tmp, PATH including pyenv 3.14.6 and /Users/mj/n/bin, python3 -B -m pytest -q -p no:cacheprovider --tb=short python/tests (221.75 s, exit 0).

Commands not run: no separate lint gate identified; no live interactive DSH/pwsh session or individually targeted opt-in runtime-witness command launched beyond full pytest. B-01 rests on installed rc.4 producer source, adapter deterministic branch and pinned hook explicit acceptance checks, not live destructive command.

Merge-block statement: B-01 blocks merge; cold verdict reproduced verbatim above.
