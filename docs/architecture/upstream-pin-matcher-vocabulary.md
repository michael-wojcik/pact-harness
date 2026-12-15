# Architecture: matcher semantics and declared upstream-only vocabulary — frozen interface contract

Status: ARCHITECT-phase design artifact for feature `upstream-pin-maintenance`, PR A ("matcher semantics + canonical vocabulary", pin unchanged).
Branch: `upstream-pin-maintenance`. Worktree: `/Users/mj/Sites/pact-harness/.worktrees/upstream-pin-maintenance`.
Head at design time: `29e91ee` — the approved plan plus the 2026-12-10 correction that settles the `tools.js` row and the `MUTATING_TOOLS` ruling.
Vendored PACT at this head: v4.9.1 (`664a0e33`). This document changes no product code, adds no tests, and edits no vendored file.

Pin after PR B when this contract was written: v4.9.4 (`25030f89`); that is historical, and the current pin of record is `harness/pact-pin.json`. The §3.4 surface binding is implemented and green (`test_upstream.py::test_the_pinned_surface_is_bound_to_the_gate_vocabulary`) and W-B2 runs against the real launcher; the design-time facts above describe PR A at `29e91ee`.

Inputs: `docs/plans/upstream-pin-maintenance-plan.md` at `29e91ee`; the six plan-mode consultations (handoffs on tasks #3, #5, #7, #9, #11, #13 in the session task mirror); the measured code sites named per contract below. Where plan text and measured code disagree, measured behaviour wins and the disagreement is recorded in §8.3.

Scope rule: this document freezes implementable contracts for PR A only. Every contract names its witness. Every choice the plan leaves open is decided here with the reason recorded (§8.2), so runtime-coder needs no further design decisions. Values marked **FROZEN** are exact strings or signatures that tests assert; changing one is a contract change, not an implementation detail.

---

## 0. Executive summary and contract map

PR A does two things and nothing else: it replaces five ad-hoc matcher readers with one parser, and it separates the gates' language from the adapter's output by adding a declared structure for tool names the absorbed gates reason about but no adapter can emit.

The governing invariant is unchanged from the arc's premise: **a tool name outside the vocabulary is an error, never an unclassified pass.** PR A must therefore be additive to what verify and conformance accept, subtractive in nothing. The pin is untouched in PR A; the v4.9.4 absorb is PR B.

| # | Contract | Primary files | Witness |
|---|---|---|---|
| 1 | Shared matcher module surface and the five readers | new `runtime/matchers.py`; `runtime/registry.py`, `upstream/verify.py`, `upstream/diff.py`, `conformance/coverage.py`, `conformance/catalog.py` | unit negatives + registry fail-closed + selection through the real registry |
| 2 | Accepted grammar, validation bounds, absent/empty rule | `runtime/matchers.py` | accept/reject table tests; mutation control per rejected form |
| 3 | Declared upstream-only structure (12 entries) and the exact-delta invariant | `runtime/vocabulary.py` | structure validation + exact-delta (Python − JS == 14) |
| 4 | Membership contract: verify and coverage read one accepted set | `upstream/verify.py`, `conformance/coverage.py` | drift matrix tests (each consumer red on the wrong set) |
| 5 | Catalog rule and the harness-level / adapter-scoped boundary | `conformance/catalog.py` | boundary negatives (declared name in `MUTATING_TOOLS` or in the catalog is RED) |
| 6 | Test seams: unit fixtures, bridge witness, real-hook witness | `python/tests/` | W-A…W-D in §6.6, each with its control |

Three premises, all measured at `29e91ee`, that the contracts inherit:

1. The pinned registry loads 34 registrations, 8 distinct matcher strings, 0 anchored; the absorbed tree at v4.9.4 loads 35 registrations, 9 matcher strings, 1 anchored. The anchored string is `^(Agent|Bash|CronCreate|CronDelete|Edit|EnterWorktree|ExitWorktree|KillShell|MultiEdit|NotebookEdit|Poll|PushNotification|REPL|RemoteTrigger|SendMessage|Task|TaskCreate|TaskStop|TaskUpdate|Workflow|Write)$` (21 tokens, 9 already canonical, 12 unknown).
2. The five readers today all split the matcher on a literal `"|"`; the anchored string therefore yields `'^(Agent'` and `'Write)$'` as tool names, and the runtime predicate misses `Agent` and `Write` while admitting the clean middle tokens.
3. `conformance/coverage.py` today reads `CANONICAL_TOOL_NAMES` out of `adapters/dsh/lib/tools.js` through a node subprocess and uses it as the matcher membership set. The JS export has 20 distinct canonical values; the Python `CANONICAL_TOOLS` has 22; the delta is `{NotebookEdit, ToolSearch}` today.

---

## 1. Contract 1 — shared matcher module API

### 1.1 Module home and exports (FROZEN)

New module `python/src/pact_harness/runtime/matchers.py`. It owns the grammar and the predicate; it imports nothing from `registry`, `verify`, `coverage` or `catalog` (acyclic: these five import it).

Public surface, exactly these names:

```python
MATCHER_MAX_LENGTH: Final[int] = 256
MAX_MATCHER_TOKENS: Final[int] = 64

class MatcherSyntaxError(PactHarnessError):
    """A matcher string the harness cannot interpret unambiguously."""
    matcher: str | None
    reason: str
    # str(exc) == f"matcher {self.matcher!r}: {self.reason}"

@dataclass(frozen=True, slots=True)
class Matcher:
    raw: str | None                 # exactly what hooks.json carried
    tokens: tuple[str, ...]         # () means "admits every call"
    pattern: re.Pattern[str] | None # compiled body; None iff tokens == ()

    def matches(self, tool_name: str | None) -> bool: ...

def parse_matcher(matcher: str | None) -> Matcher:   # cached; raises MatcherSyntaxError
def matcher_tokens(matcher: str | None) -> tuple[str, ...]:  # raises MatcherSyntaxError
def matcher_matches(matcher: str | None, tool_name: str | None) -> bool:  # raises MatcherSyntaxError
```

Decisions frozen here (reasons §8.2):

- `parse_matcher` is memoised with `functools.lru_cache(maxsize=512)` over the raw string. `Matcher` is frozen, so sharing is safe. There are at most a few dozen distinct matcher strings per tree; the cache exists so dispatch does not re-parse per tool call.
- `matcher_matches` keeps its current signature and current import path. `runtime/registry.py` imports it from `matchers` and re-exports the name, so existing imports (`from ..runtime.registry import matcher_matches` in `conformance/catalog.py:29`, `python/tests/test_registry.py:11`) still resolve. `runtime/__init__.py` additionally exports `Matcher`, `MatcherSyntaxError`, `matcher_tokens` and `parse_matcher`.
- `matches()` semantics, in this order: (a) `pattern is None` → `True` (absent/empty matcher admits every call, §2.3); (b) `tool_name is None` → `True` (preserve `matcher_matches`'s current rule: a matcher on an event that carries no tool is upstream's own choice, and admitting it keeps the harness from silently dropping a registration); (c) otherwise `pattern.fullmatch(tool_name) is not None`.
- `matcher_tokens` returns `()` for the admit-all case, so callers never special-case `None`.

### 1.2 Fail-closed rule at registry load (FROZEN)

`HookRegistry.from_plugin_root` parses every group's matcher during construction. A `MatcherSyntaxError` becomes a `RegistryError`:

```
hooks.json: group {group_index} matcher {matcher!r}: {reason}
```

Rules:

- This is a load failure, not a warning and not a silent non-match. A tree the harness cannot interpret must not run, because a gate that silently never fires is the failure class this arc exists to close.
- The parse happens once per group at load. `HookRegistry.for_event` calls `matcher_matches` (cached) at dispatch, and `runtime/abi.py:114` calls `for_event`; neither re-validates.
- Consequence to accept deliberately: an upstream tree with an unparseable matcher refuses the bridge at boot. That is why `upstream/inspect.py` and `upstream/verify.py` must also report the parse failure (§4.4) — the bump pipeline sees the failure at `sync-upstream.sh` time, not at session start.

### 1.3 The five readers, exact edits

Line numbers are as of `29e91ee`. Every row is a required edit in PR A.

| Reader | Today | After PR A | On `MatcherSyntaxError` |
|---|---|---|---|
| `runtime/registry.py:119-132` | `matcher_matches` definition, exact-name split; docstring claims "never a pattern" | imports `matcher_matches` from `matchers`, re-exports it; docstring corrected to: a matcher is a pipe-separated list of exact tool names, or an anchored alternation of them, and matching is whole-string | — (load already failed in §1.2) |
| `upstream/verify.py:134-139` | inline `split("|")`, membership in `CANONICAL_TOOLS` | `matcher_tokens(...)` per matcher; membership in `gate_vocabulary()` (§4) | append error `matcher {raw!r} is not a valid matcher: {reason}` |
| `upstream/diff.py:105-109` | `_matcher_tokens` split(`"|"`) | `matcher_tokens(...)`; keeps the raw matcher-group identity comparison above it | append `Difference(Level.L3, "matcher-unparseable", raw)` and continue |
| `conformance/coverage.py:261-265` | `_tokens` split(`"|"`); membership against `inventory.canonical_tools` (:319-333) | `matcher_tokens(...)`; membership against `gate_vocabulary()`; an `EMITTED` row's detail notes any matcher token the DSH adapter cannot emit (informational, never a failure) | — (the registry load fails closed first, so coverage never observes a `MatcherSyntaxError`; §1.5) |
| `conformance/catalog.py:294` | `matcher_matches(gate_row.matcher, row.canonical)` | unchanged call, now the shared predicate | — (matrix rows are validated at load, §1.4) |

### 1.4 The sixth call site: gate-matrix load validation (FROZEN)

`conformance/gates.py` validates every row at matrix load and raises `GateMatrixError` for a bad field today (`matcher must be a string or null`, :381-383). PR A adds the parse:

```
{where}: matcher {raw!r}: {reason}
```

Reason: `catalog.py:294` calls `matcher_matches` on a matrix row. If the row's matcher is a string the parser rejects, the doctor would otherwise traceback inside catalog evaluation. Validating at matrix load turns it into a clean matrix error. This is a sixth consumer of the helper, not a sixth reader of the "five sites" the plan names — the plan's five stay as listed; this one guards the input the catalog reader receives.

> PR A measured correction: only `kind == "hook"` rows are parsed. Policy rows
> carry a descriptive `matcher` ("dispatch channels") that never reaches the
> predicate. See §8.3 C-6.

### 1.5 Honest limit

The parser knows the grammar in §2 and nothing else. A future upstream form (globs, brace expansion, negated alternation) is rejected loudly and forces a deliberate code change. That is the intended cost of not letting the matcher language widen by accident.

**What the fail-closed claim means once the failure crosses the bridge.** The parse raises inside the engine's registry load (`python/src/pact_harness/engine.py:182`), the warm worker reports the exception as an evaluation error (`python/src/pact_harness/runtime/warm.py:589-594`), and the bridge's worker client turns that into a thrown evaluation failure (`adapters/dsh/lib/worker.js:132-134`). The pre-execute handler awaits the envelope without a local try/catch (`adapters/dsh/index.js:1797`), but `ask()` catches the failure and converts it into a policy answer (`adapters/dsh/index.js:947-961`): a synthetic deny (`rule: pact-harness`) when **any** gate is effectively enforcing, otherwise a warning directive that pre-execute does not turn into a decision, so the call proceeds. The pseudo-rule is special-cased so that deny is enforced even under a global shadow (`adapters/dsh/lib/decisions.js:103-108,151-155`).

The honest reading is therefore mode-conditional. It is **fail closed on any installation with at least one enforced gate — including the shipped profile, which enforces `merge_guard_pre` and `git_commit_check` (`adapters/dsh/index.js:35`, `adapters/dsh/cordis.patch.yml:18-22`)** — and **fail loud and open on an all-shadow configuration**, where the unparseable tree runs with no gate firing and only a logged warning. The open case is not shadow observation: run every gate and enforce the listed ones is impossible when the registry will not load, so logging and continuing is the absence of gates. Measured by `adapters/dsh/test/wire.test.js:165-191` (allow when nothing enforces; deny in enforce mode; deny when one gate is enforced under a global shadow).

**Preferred outcome: deny in every mode for a load failure.** A malformed matcher is a deterministic defect in the tree, not the transient worker unavailability the mode-conditional P5 path was written for. Shadow mode's value is the recorded would-deny; a gate that cannot evaluate cannot produce one.

**What a future change should do instead.** Classify the failure in the worker (a registry/matcher load error distinct from infrastructure unavailability) and have the bridge return an unconditional enforced deny for the load class regardless of mode - or refuse activation, so the plugin reports "did not activate" rather than running inert. Keep the mode-conditional P5 fallback for transient failures. **Host-external and unverified here:** whether the DSH host denies or continues when a pre-execute listener genuinely throws. The bridge never lets this failure reach the host as a throw, and no repo test makes a listener throw (the bridge tests drive a fake host); that policy is outside this repo's evidence.

---

## 2. Contract 2 — accepted grammar

### 2.1 Grammar (FROZEN)

```
matcher   := ""                       # absent or empty: admits every call
           | list
           | anchored
list      := name ( "|" name )*
anchored  := "^" body "$"
body      := list | "(" list ")"
name      := [A-Za-z][A-Za-z0-9_]*
```

Whitespace around a name or around the whole string is stripped before validation (upstream writes no inner whitespace; tolerating it costs nothing and matches today's `part.strip()` behaviour). There is no other metacharacter: no `.`, `*`, `+`, `?`, `[`, `]`, `{`, `}`, `\\`, no nested group, no empty alternative, no duplicate name.

### 2.2 Accept/reject table (FROZEN, test cases)

| Input | Verdict | Tokens | Note |
|---|---|---|---|
| `None` | accept | `()` | admit-all |
| `""` / `"   "` | accept | `()` | admit-all |
| `Bash` | accept | `("Bash",)` | plain name |
| `Edit\|Write` | accept | `("Edit","Write")` | plain list |
| `TaskCreate\|TaskUpdate` | accept | 2 | plain list |
| `^(Agent\|Bash\|Write)$` | accept | 3 | the v4.9.4 form |
| `^Agent\|Bash$` | accept | 2 | anchored without group is equivalent |
| `^(Agent)$` | accept | 1 | single-name group |
| `Edit \| Write` | accept | `("Edit","Write")` | whitespace stripped |
| `^Agent` | reject | — | `unanchored pattern` (only one anchor) |
| `Agent$` | reject | — | `unanchored pattern` |
| `Agent|bash.*` | reject | — | `token 'bash.*' is not a tool name` |
| `Edit\|\|Write` | reject | — | `empty alternative` |
| `Edit\|Edit` | reject | — | `duplicate tool name 'Edit'` |
| `(Edit\|Write)` (no anchors) | reject | — | `unanchored pattern` (a group without anchors is rejected, not interpreted) |
| `^(Edit\|Write\)$` | reject | — | `token 'Write\)' is not a tool name` |
| `^((A\|B))$` | reject | — | `unbalanced group` (nested group) |
| `^(A\|B` / `A\|B)$` | reject | — | `unbalanced group` |
| `[AB]ash` | reject | — | `token '[AB]ash' is not a tool name` |
| `A{,20}` | reject | — | `token 'A{,20}' is not a tool name` |
| 257+ chars | reject | — | `too long ({n} > 256)` |
| 65+ alternatives | reject | — | `too many alternatives ({n} > 64)` |

**FROZEN reason strings** (the complete vocabulary; every `MatcherSyntaxError.reason` is one of these shapes):

```
too long ({n} > 256)
too many alternatives ({n} > 64)
empty alternative
duplicate tool name {name!r}
token {token!r} is not a tool name
unanchored pattern
unbalanced group
pattern could not be compiled: {exc}
```

The last one is defensive only: because every token is validated as a name before compilation, `re.compile` cannot fail for a legal parse. It exists so a future widening of `name` cannot turn a compile error into a traceback.

### 2.3 The absent/empty rule (FROZEN — do not narrow)

A `None` or empty (`"".strip() == ""`) matcher admits every call and yields `tokens == ()`. 16 of the pinned tree's 30 hook groups carry no matcher; narrowing this case would silently drop registrations. The existing test `test_registry.py::test_matcher_absent_admits_everything` stays green unchanged.

### 2.4 Validation algorithm (FROZEN order)

1. `raw = matcher`; if `raw is None` or `raw.strip() == ""` → `Matcher(raw, (), None)`.
2. `text = raw.strip()`; `len(text) > MATCHER_MAX_LENGTH` → `too long`.
3. If `text` starts with `^` or ends with `$`: require both → strip both to `body`; else `unanchored pattern`.
4. If `body` starts with `(` or ends with `)`: require both and no other parenthesis inside → `inner = body[1:-1]`; else `unbalanced group`. If neither appears, `inner = body`; if either `(` or `)` appears inside `inner` → `unbalanced group`.
5. `parts = [part.strip() for part in inner.split("|")]`; any empty part (including an empty `inner`) → `empty alternative`.
6. Every part must match `[A-Za-z][A-Za-z0-9_]*` → else `token {part!r} is not a tool name`.
7. Duplicate part → `duplicate tool name {name!r}`. More than `MAX_MATCHER_TOKENS` → `too many alternatives`.
8. `pattern = re.compile("|".join(parts))`. Runtime predicate is `pattern.fullmatch(tool_name) is not None`.
9. Return `Matcher(raw, tuple(parts), pattern)`.

> PR A measured correction: a group is legal only as the outer group of an
> anchored matcher, and §2.4's step order otherwise accepts a bare group. See
> §8.3 C-5 for the precedence implemented and tested.

### 2.5 Why `re.fullmatch` and not set membership

Both accepted forms reduce to a token set, but the plan freezes `re.fullmatch`, and it is sound: because every token is validated against `[A-Za-z][A-Za-z0-9_]*`, no token contains a regex metacharacter, so an alternation body under `fullmatch` is exactly set membership for tool names. `fullmatch("Edit|Write", "EditNotebook")` is `None` (the existing pin at `test_registry.py:85`), and `fullmatch("Edit|Write", "Edit")` is truthy. Nothing that compiles can be a prefix or substring match, because `fullmatch` anchors both ends and the grammar admits no other construct. The property test in W-A asserts this equivalence over all 22 canonical names × the 8 pinned matcher strings.

---

## 3. Contract 3 — declared upstream-only vocabulary

### 3.1 Frozen structure

Location: `python/src/pact_harness/runtime/vocabulary.py`, immediately after `MUTATING_TOOLS`. It is part of the vocabulary's public contract, so it lives with it (decision §8.2).

```python
@dataclass(frozen=True, slots=True)
class DeclaredName:
    reason: str      # non-empty; why the gates' language needs this name
    owner: str       # non-empty role accountable for the declaration
    mutating: bool   # True iff upstream's counted-tool set treats it as a mutation/message/dispatch
    source: str      # provenance: "matcher:<event>:<hook>" or "tool_set:<NAME>"

DECLARED_UPSTREAM_ONLY: Mapping[str, DeclaredName]  # 12 entries, §3.2; a frozen dict

def gate_vocabulary() -> frozenset[str]:
    """Every name the absorbed gates may name: CANONICAL_TOOLS plus the declared set."""

def declared_names() -> tuple[str, ...]:
    """The declared names, sorted."""

def declared_mutating_names() -> frozenset[str]:
    """The declared names the gates count as mutating/messaging."""
```

Rules:

- `CANONICAL_TOOLS` is **not** widened. The accepted set is `gate_vocabulary()`; it is computed, never stored as a second frozenset.
- `MUTATING_TOOLS` is **not** changed (plan ruling 2, 2026-12-10): it keeps its documented adapter-completeness meaning, `MUTATING_TOOLS <= CANONICAL_TOOLS` stays true, and the mutating declared names are declared by `DeclaredName.mutating` instead.
- `reason`, `owner` and `source` must be non-empty for every entry; the structure test (§6.4) enforces it. `owner` is a short role identifier (this change: `"architect"`); a future change that maps a name must also move its owner.
- Every declared entry's `mutating` comes from the absorbed tree's own counted-tool set (`acceptance_stall_gate._COUNTED_TOOL_NAMES`, 19 names at `25030f8`); `REPL` and `Poll` are upstream's wrapper tools (`_WRAPPER_TOOLS`) and are therefore `False`.

### 3.2 The twelve entries (FROZEN)

All twelve enter from the one anchored matcher, so every `source` is `matcher:PreToolUse:acceptance_stall_launcher`. `owner` is `"architect"` for all twelve in this change.

| Name | mutating | Reason |
|---|---|---|
| `Task` | true | Claude Code's spelling of the subagent-dispatch tool; upstream counts it with `Agent` in `_COUNTED_TOOL_NAMES`, and the pinned gates classify dispatch under `Agent`. |
| `MultiEdit` | true | Claude Code's multi-file edit tool, counted with `Edit`/`Write` in `_COUNTED_TOOL_NAMES`; its argument shape (`edits[]`) differs from `Edit`, so no alias is created in this change. |
| `REPL` | false | Wrapper tool (`_WRAPPER_TOOLS`): calls made inside it fire their own frames and are judged there; upstream never counts it. |
| `Poll` | false | Wrapper tool (`_WRAPPER_TOOLS`): polls are never counted or denied; DSH has no wrapper of this shape. |
| `KillShell` | true | Kills background work, counted by `_COUNTED_TOOL_NAMES`; DSH's `job_kill` analogue has no canonical mapping in this change. |
| `CronCreate` | true | Creates a scheduled task, counted by `_COUNTED_TOOL_NAMES`; DSH's `schedule_create` has no canonical mapping in this change. |
| `CronDelete` | true | Deletes a scheduled task, counted by `_COUNTED_TOOL_NAMES`; DSH's `schedule_edit` (action=delete) has no canonical mapping in this change. |
| `EnterWorktree` | true | Starts worktree work, counted by `_COUNTED_TOOL_NAMES`; DSH's `create_worktree` has no canonical mapping in this change. |
| `ExitWorktree` | true | Ends worktree work, counted by `_COUNTED_TOOL_NAMES`; DSH has no exit-worktree native. |
| `Workflow` | true | Starts a workflow, counted by `_COUNTED_TOOL_NAMES`; DSH has no workflow native, so the host cannot emit it. |
| `RemoteTrigger` | true | Triggers remote work, counted by `_COUNTED_TOOL_NAMES`; DSH has no remote-trigger native. |
| `PushNotification` | true | Sends a user notification, counted by `_COUNTED_TOOL_NAMES`; DSH has no push native. PACT's own orchestrator prose names it (out of scope here). |

### 3.3 The exact-delta invariant (FROZEN)

```
gate_vocabulary() − JS_CANONICAL_VALUES  ==  set(DECLARED_UPSTREAM_ONLY) | PYTHON_ONLY_BASELINE
set(DECLARED_UPSTREAM_ONLY)             ==  the 12 names in §3.2
PYTHON_ONLY_BASELINE                    ==  {"NotebookEdit", "ToolSearch"}
JS_CANONICAL_VALUES                     ==  20 native-derived values from adapters/dsh/lib/tools.js
```

Therefore the delta is 14. The baseline is not empty today and its two names have documented provenance, which the test asserts rather than hard-codes silently:

- `NotebookEdit`: in `CANONICAL_TOOLS` and declared as `unsupportedCanonical` in `adapters/dsh/lib/tool-catalog.json` ("no DSH native tool"). Its catalog entry is unchanged by PR A.
- `ToolSearch`: in `CANONICAL_TOOLS` and named by `bootstrap_gate._READ_ONLY_TOOLS` (the pinned surface manifest records it at index 8). It enters from a gate **tool-set**, not from a matcher — this is the reason the declared sweep reads both inspect sources.

The exact-delta test lives in `python/tests/test_event_coverage.py` beside the existing bridge subset assertion (§6.4). It fails if any consumer adds a name without a home.

### 3.4 Surface binding (the allowlist's leash)

The declared structure is an allowlist, so it must be bound to the surface rather than left free-floating. Two bindings, sequenced by the pin:

- **PR A (format binding):** every entry has a non-empty `reason` and `owner` and the exact frozen `source` string from §3.2 (`matcher:PreToolUse:acceptance_stall_launcher`); `mutating` is a bool; the 12 names equal the frozen list; every declared name is in `gate_vocabulary()`; declared ∩ JS values = ∅; declared ∩ `MUTATING_TOOLS` = ∅; declared ∩ catalog canonicals = ∅.
- **PR B (surface binding, activates with the absorb):** recompute the candidate set from the pinned surface — `inspect_surface(vendor)` matcher tokens ∪ all tool-set values — and assert every candidate is in `gate_vocabulary()`; assert each declared `source` resolves to a real registration or tool set in that surface; assert no candidate is a declared name the surface does not carry (declared entries become requirements, not permissions). At PR A the pinned surface is v4.9.1 and contains none of the 12, so this binding is vacuous until PR B. **It is written in PR B — not in PR A — and is a named PR B acceptance item (§6.6).** No PR A code asserts it and no declaration-source resolution exists before the absorb.

### 3.5 Forbidden edits (FROZEN)

| Do not | Why |
|---|---|
| Add the 12 names to `CANONICAL_TOOLS` | It erodes "unknown name = error" and destroys `gate_vocabulary()`'s single meaning (ruling C2). |
| Add the 12 names to `MUTATING_TOOLS` | That set means "the adapter can emit it"; these names are the opposite (ruling 2). |
| Export any of the 12 from `adapters/dsh/lib/tools.js` | JS is adapter output; exporting a name the adapter cannot emit is a false emittability claim. |
| Add a native mapping or a catalog row for any of the 12 | Adopt-only ruling (C3): zero mappings in this change. |
| Hand-write a second accepted-name frozenset | `gate_vocabulary()` is the one computation; a stored copy is the next drift. |

---

## 4. Contract 4 — membership contract

### 4.1 The accepted set

`gate_vocabulary()` (§3.1) is the answer to "may a matcher or a gate tool-set name this tool?" It is the only membership set in PR A. `CANONICAL_TOOLS` and `DECLARED_UPSTREAM_ONLY` are the two sources; neither is a membership decision by itself.

### 4.2 Consumer table (FROZEN)

| Consumer | Reads for membership | Grammar use | If it drifts |
|---|---|---|---|
| `upstream/verify.py` | `gate_vocabulary()` for matcher tokens and for every `tool_set` value | `matcher_tokens` | Reads `CANONICAL_TOOLS` alone → the v4.9.4 tree reports the 12 declared names as errors and the compatibility lane stays red after PR B. |
| `conformance/coverage.py` | `gate_vocabulary()` for matcher tokens of the pinned tree | `matcher_tokens` | Keeps reading `inventory.canonical_tools` (JS, 20 values) → after PR B the pinned-tree lane reports 12 `MATCHER_GAP` failures while verify is green: a false red that hides a real one. |
| `conformance/catalog.py` | none (coverage rule, §5) | `matcher_matches` for gate rows | Uses its own split → matrix rows with an anchored matcher silently admit nothing, and `gate_does_not_match_tool` becomes unenforceable. |
| `runtime/registry.py` | none — dispatch must not depend on the vocabulary | `matcher_matches` | A vocabulary gate on dispatch would silently drop a call whose name the vocabulary lacks, turning a classification gap into a dead gate. |
| `upstream/diff.py` | none | `matcher_tokens` | Own split → the pinned→v4.9.4 diff reports `'^(Agent'` and `'Write)$'` as added tool names (2 bogus rows of 17). |
| `conformance/gates.py` | none | `parse_matcher` at matrix load | Unvalidated → `catalog.py:294` tracebacks on a bad matrix row instead of failing the matrix. |

Only `verify` and `coverage` consult membership; the other four consult grammar. That split is the contract.

### 4.3 Drift matrix (each must be RED under its test)

| Verify reads | Coverage reads | Result after PR B |
|---|---|---|
| `gate_vocabulary()` | `gate_vocabulary()` | both lanes green — the contract |
| `CANONICAL_TOOLS` | `gate_vocabulary()` | verify red with 12 errors (lane stays red) |
| `gate_vocabulary()` | JS inventory | coverage red: one `MATCHER_GAP` row per registration, whose detail names every undeclared token (measured: the 12 declared names plus `NotebookEdit` for the anchored matcher) |
| `CANONICAL_TOOLS` | JS inventory | both red — today's pre-fix behaviour |

### 4.4 Bump-time parse (FROZEN)

`upstream/inspect.py` builds the surface through `HookRegistry.from_plugin_root`, whose load validates every matcher; a `MatcherSyntaxError` is translated into `InspectError(f"{hooks.json path}: matcher {raw!r}: {reason}")`, and there is no second re-parse in `inspect` (C-9). `verify_surface` reports the same condition as an error line (§1.3) because it may run on a manifest produced by an older `inspect`. This puts the failure inside `sync-upstream.sh`'s inspect/verify steps — before the pin rewrite — rather than at a later session's registry load.

### 4.5 Direction of the subset (unchanged)

`JS_CANONICAL_VALUES ⊆ CANONICAL_TOOLS` stays true and stays tested (`test_event_coverage.py:440-451`). The reverse does **not** hold and must not be asserted: the 14-name delta is the declared gap, and `NotebookEdit`/`ToolSearch` are the pre-existing part of it.

---

## 5. Contract 5 — catalog rule and the boundary

### 5.1 The boundary (FROZEN)

Two structures, two questions:

- **Harness-level declaration** (`runtime/vocabulary.py`): "the absorbed gates' language contains this name, and here is why, who owns it, and whether the gates count it as mutating." No adapter claim is made.
- **Adapter-scoped catalog** (`adapters/dsh/lib/tool-catalog.json`): "this adapter maps this native to this canonical, or cannot (with a reason)." It is DSH-specific and mutating-only.

A declared name never appears in the catalog, and a catalog canonical never needs a declaration. The one existing name that sits in both worlds conceptually is `NotebookEdit` — it is a canonical the DSH adapter cannot map, and it is declared in the catalog with a reason. PR A leaves that entry untouched. The 12 new names are a different class: no adapter can emit them because no host owns them; they are the gates' language only.

### 5.2 Catalog changes in PR A (FROZEN: none for the 12)

No `unsupportedCanonical` entries and no `tools` rows are added for the 12. Plan item 4 ("unsupportedCanonical entries with reasons for each admitted-but-unmapped mutating name") continues to govern *adapter-emittable* mutating canonicals without a mapping — currently `NotebookEdit` — and is not extended to host-less names. Reason (decision §8.2): one home per fact; a catalog entry for `Workflow` would tell a reader the DSH adapter has an opinion about a tool the host never exposes.

### 5.3 The extended completeness rule (FROZEN)

`conformance/catalog.py`'s completeness loop (`:303-308`) stays, and two declared-name checks are added next to it:

```python
for name in sorted(declared_mutating_names()):   # the MUTATING_TOOLS guard
    if name in MUTATING_TOOLS:
        failures.append(f"declared_name_in_mutating_tools: {name}")
for name in sorted(DECLARED_UPSTREAM_ONLY):      # every declared name
    if name in covered:                          # catalog rows + unsupportedCanonical
        failures.append(f"declared_name_in_catalog: {name}")
    entry = DECLARED_UPSTREAM_ONLY[name]
    if not entry.reason.strip() or not entry.owner.strip():
        failures.append(f"declared_name_without_owner: {name}")
```

Effect: a mutating declared name is *covered by its own declaration* — the completeness question is answered by `reason` + `owner`, not by a synthetic adapter row — and the two boundaries above are mechanically enforced for **every** declared name, not only the mutating subset (a non-mutating declaration such as `REPL` or `Poll` cannot drift into the catalog or lose its owner unguarded). The existing `mutating_tool_unmapped` rule is unchanged for `MUTATING_TOOLS`.

### 5.4 Diagnostics surface

These three tokens join the doctor/catalog failure vocabulary; no other output shape changes. `pact doctor` gains no block and no new warning: the declaration is not an adapter fact, and the doctor reports adapter facts.

---

## 6. Contract 6 — test seams

### 6.1 New and extended test files

| File | Status | Contents |
|---|---|---|
| `python/tests/test_matchers.py` | NEW | grammar accept/reject table, reason strings, caching, fullmatch equivalence (W-A) |
| `python/tests/matcher_fixtures.py` | NEW | shared idempotent `anchored()` helper and the single `ANCHORED_V494` constant, so W-A and the bridge witness cannot desynchronize when the pin moves |
| `python/tests/test_matcher_bridge_witness.py` | NEW | anchored fixture tree + stub script through the real adapter/registry/run_event (W-B1); real vendored gate (W-B2, skip-gated until PR B) |
| `python/tests/fixtures/anchored-tree/hooks/hooks.json` | NEW | one PreToolUse registration, exact anchored matcher, command pointing at `${CLAUDE_PLUGIN_ROOT}/hooks/marker_writer.py` |
| `python/tests/fixtures/anchored-tree/hooks/marker_writer.py` | NEW | small stub: on `PreToolUse`, append the frame's `tool_name` to `$CLAUDE_CONFIG_DIR/marker.txt`, print `{}`, exit 0 |
| `test_registry.py` | extend | anchored matcher selects Agent/Write; invalid matcher raises `RegistryError` at load; absent/empty pins unchanged |
| `test_upstream.py` | extend | unknown anchored token errors; `matcher-unparseable` L3 in diff; injecting `Frobnicate` into the anchored string still errors |
| `test_event_coverage.py` | extend | membership = `gate_vocabulary()`; exact-delta == 14; declared ∩ JS = ∅; declared ∩ catalog = ∅ |
| `test_tool_catalog.py` | extend | `declared_name_in_mutating_tools` / `declared_name_in_catalog` / `declared_name_without_owner` negatives |
| `test_gate_matrix.py` | extend | matrix row with an unparseable matcher raises `GateMatrixError` |
| `test_docs_evidence_ledger.py` | extend | split `P8_COLLECTED` (current-tree pin) from the frozen `P8_DELIVERED_*` tuple; add the two `test_matchers.py` skip sites (95 at PR A; 96 after PR B's W-B2 helper (one in-test skip site replaces the two plugin_root sites)) — see §8.3 C-8 |

No production test constant moves in PR A: the pin is unchanged, so the 34/13/28 registration facts, the 48/0 conformance tuple and the 247 node tests stay as measured. The collected Python count is re-measured, never asserted.

### 6.2 W-A — parser unit witnesses (PR A)

- Every row of §2.2 is a parametrised case, accepted and rejected, asserting the token tuple or the exact reason string.
- Mutation control: each rejected form must fail for the *stated* reason, not by coincidentally failing compile. The test asserts `str(exc)` rather than `pytest.raises(Exception)`.
- Equivalence control: for all 22 canonical names and all 8 pinned matcher strings, `matcher_matches(raw, name)` equals `name in matcher_tokens(raw)` — proves the grammar never became a pattern in the matching sense. A second assertion runs the same matrix with the anchored form of each pinned matcher, produced by the shared idempotent anchored() helper in python/tests/matcher_fixtures.py (never re-wrap an already-anchored matcher) and expects identical results (wrapping an exact alternation does not widen it).
- Cache control: `parse_matcher(x) is parse_matcher(x)`.

### 6.3 W-B1 / W-B2 — bridge witnesses (sequence matters)

W-B1 (PR A, green): build the real adapter frame

```python
frame = {
    "session_id": "sess-matcher",
    "cwd": str(tmp_path),
    "hook_event_name": "PreToolUse",
    "tool_name": tool_name,          # "Agent", then "Write"
    "tool_input": {},
    "agent_type": "pact-orchestrator",
    "tool_use_id": "toolu_matcher",
}
event = ClaudeCodeAdapter().normalize(frame)
ctx = AdapterContext(plugin_root=anchored_fixture_tree, state_root=tmp_path / "state", python=sys.executable)
runs = run_event(registry, "PreToolUse", stdin=adapter.legacy_stdin(event).data, env=env.values, python=sys.executable, tool_name=tool_name, cwd=str(tmp_path))
```

Assert: the registration list for `Agent` and for `Write` contains the fixture hook, the stub's marker file exists and names the tool, and the same is true for a plain pipe-list matcher in a second fixture group (control that the anchored support did not replace the old form). The counter-control is a local, test-only copy of the pre-fix rule (`tool_name in matcher.split("|")`): it must select the fixture hook for `Bash` but NOT for `Agent` or `Write`. That is the plan's "same frames pre-fix" control, reproduced deterministically without a second code path in production.

W-B2 (PR B, required green; skipped in PR A): against the real vendored tree at the pin, if `acceptance_stall_launcher.py` is present, run the same frame shape for `Agent` and for `Write` through `run_event` and assert the launcher ran (`launch_error is None`, `timed_out is False`, `exit == 0`, no `Traceback` in stderr). In PR A the pinned tree is v4.9.1, which contains neither the anchored matcher nor the launcher, so the test skips with the frozen message:

```
the pinned tree predates the anchored matcher (acceptance_stall_launcher enters at v4.9.3); this witness activates with the v4.9.4 absorb
```

PR B's acceptance requires this witness to RUN, not skip; a PR B evidence run that still shows the skip is a red. This split is a correction of plan step 5(b) — see §8.3 C-3.

> PR A measured correction: W-B2 and its frozen skip move to PR B. A
> default-firing skip in PR A would falsify the G-64 skip registry for a gate
> absent from the v4.9.1 pin. See §8.3 C-7.

### 6.4 W-C — vocabulary and catalog negatives (PR A)

- Structure: 12 names exactly; every entry has a non-empty `reason` and `owner` and the exact frozen `source` string `matcher:PreToolUse:acceptance_stall_launcher` (§3.2) — a prefix check is not enough; `mutating` is a bool; the 10-name mutating subset is asserted as the frozen constant (justified in a comment by the v4.9.4 tree and `_COUNTED_TOOL_NAMES`).
- Delta: `gate_vocabulary() − JS_CANONICAL_VALUES == set(DECLARED) | {"NotebookEdit","ToolSearch"}`; the two baseline names carry their provenance assertions (catalog entry exists for NotebookEdit; the pinned surface's `_READ_ONLY_TOOLS` contains ToolSearch).
- Boundaries: declared ∩ `MUTATING_TOOLS` = ∅; declared ∩ JS values = ∅; declared ∩ catalog canonicals (rows + unsupportedCanonical) = ∅.
- Undeclared unknown: a synthetic surface whose matcher carries `Frobnicate` fails verify. Mutation control: deleting one entry from `DECLARED_UPSTREAM_ONLY` in a monkeypatched copy turns the registration to MATCHER-GAP through the coverage consumer (witnessed by `test_removing_a_declaration_breaks_the_delta` driving `evaluate_coverage`); the structure and exact-delta tests also red.

### 6.5 W-D — membership drift negatives (PR A, pin-independent)

Two monkeypatched-consumer tests, one per consumer, each proving the drift matrix row is red:

- `verify_surface` over a synthetic surface carrying the 12 names: green under `gate_vocabulary()`, red under `CANONICAL_TOOLS` (patch the module-level lookup).
- `evaluate_coverage` over the same synthetic registrations: green under `gate_vocabulary()`, red under the JS inventory — one `MATCHER_GAP` row per registration, whose detail names every undeclared token (measured: 1 row listing the 12 declared names plus `NotebookEdit` for the anchored matcher).

These are the tests that make §4.3 mechanical rather than prose.

### 6.6 Witness summary

| Witness | PR A | PR B | What it proves |
|---|---|---|---|
| W-A grammar | green | green | exact grammar, exact reasons, no widening |
| W-B1 fixture bridge | green | green | frame → registration → execution with an anchored matcher |
| W-B2 real gate | declared skip | must run green | the real vendored launcher receives Agent and Write |
| W-C vocabulary | green | green; §3.4 surface binding green (every candidate in `gate_vocabulary()`; every declared `source` resolves) | 12 declarations, delta 14, boundaries |
| W-D drift | green | green | either consumer on the wrong set is red |

**PR B acceptance, named explicitly.** PR B is accepted only when the §3.4 surface binding is implemented and green: the candidate set from `inspect_surface(vendor)` (matcher tokens ∪ all tool-set values) is a subset of `gate_vocabulary()`; every declared `source` resolves to a real registration or tool set in that surface; and no candidate is a declared name the surface does not carry. It does not ship in PR A.

---

## 7. PR A change set

### 7.1 Files (only these)

| File | Change |
|---|---|
| `python/src/pact_harness/runtime/matchers.py` | NEW: §1.1-§2.5 |
| `python/src/pact_harness/runtime/registry.py` | parse at load (fail closed); import/re-export `matcher_matches`; docstring corrected |
| `python/src/pact_harness/runtime/vocabulary.py` | `DeclaredName`, `DECLARED_UPSTREAM_ONLY` (12), `gate_vocabulary`, `declared_names`, `declared_mutating_names` |
| `python/src/pact_harness/runtime/__init__.py` | export the four new public names |
| `python/src/pact_harness/upstream/verify.py` | `matcher_tokens`; membership `gate_vocabulary()`; invalid-matcher error |
| `python/src/pact_harness/upstream/diff.py` | `matcher_tokens`; `matcher-unparseable` L3 |
| `python/src/pact_harness/upstream/inspect.py` | translate a registry `MatcherSyntaxError` into `InspectError` (C-9); no second re-parse at inspect time. Tool-set extraction is **not** extended here (PR B step 11) |
| `python/src/pact_harness/conformance/coverage.py` | `matcher_tokens`; membership `gate_vocabulary()`; adapter-unemittable note in the row detail |
| `python/src/pact_harness/conformance/catalog.py` | declared-name boundary checks (§5.3) |
| `python/src/pact_harness/conformance/gates.py` | parse matrix matchers at load (§1.4) |
| `python/tests/` (9 files + 2 fixtures) | §6.1 |

### 7.2 Not touched by PR A (no-touch list)

`adapters/dsh/lib/tools.js` · `adapters/dsh/lib/tool-catalog.json` · `docs/conformance/gate-matrix.json` · `adapters/dsh/test/**` · `.github/**` · `harness/**` (pin, surface manifest, corpus) · `vendor/**` · `docs/platforms/dsh.md`.

Appendix A lists the sibling pins on the in-scope files and their PR A disposition.

### 7.3 Order of work

1. `matchers.py` + `test_matchers.py` (W-A) — pure, no call sites yet.
2. `registry.py` (load + re-export) + registry tests.
3. `verify.py`, `diff.py`, `inspect.py` + upstream tests.
4. `vocabulary.py` + `runtime/__init__.py` + W-C.
5. `coverage.py`, `catalog.py`, `gates.py` + W-D and catalog tests.
6. Fixtures + W-B1 + skip-gated W-B2; full local run.

---

## 8. Decisions and corrections

### 8.1 Plan rulings applied

- Ruling 1 (2026-12-10): `adapters/dsh/lib/tools.js` is unchanged; C4's exact-delta baseline is 14 (§3.3).
- Ruling 2 (2026-12-10): `MUTATING_TOOLS` stays adapter-only; declared entries carry `mutating`; the catalog completeness rule is extended (§5.3, §1 of the plan at `29e91ee`).

### 8.2 Choices the plan left open, decided here

| # | Choice | Decision | Reason |
|---|---|---|---|
| A1 | Module home | new `runtime/matchers.py` | One responsibility: a grammar. `registry.py` keeps loading and dispatch; a parser inside it would be re-imported by four modules from a loader. |
| A2 | API shape | frozen `Matcher` object + cached `parse_matcher` + three thin functions | Callers need three things: a token list, a predicate, and a parse error. Returning a parsed object avoids re-parsing in dispatch. |
| A3 | Where declared entries live | `runtime/vocabulary.py` | It is the vocabulary's contract; a separate module would split the public surface. |
| A4 | Duplicate alternatives | reject | Fail closed: a duplicate means the matcher text is not what its author thought; deduping hides that. |
| A5 | Group without anchors (`(A|B)`) | reject (`unanchored pattern`) | Rejecting keeps the accepted grammar minimal and every accept case intentional. |
| A6 | `owner` semantics | short role id; not validated against a registry | A registry would be a second list to drift; the structure test requires non-empty and this doc records the convention. |
| A7 | Catalog entries for the 12 | none (refinement of plan item 4) | One home per fact; the catalog is adapter-scoped and mutating-only, and the 12 have no adapter. |
| A8 | `mutating` source | membership in upstream `_COUNTED_TOOL_NAMES` at `25030f8` | The absorbed tree defines what its gates count; REPL/Poll are wrappers and are excluded by that definition. |
| A9 | Class-B witness timing | split W-B1 (PR A) / W-B2 (PR B, skip-gated) | The real gate does not exist at the v4.9.1 pin; see C-3. |
| A10 | Matrix-load validation | add to `conformance/gates.py` | Prevents the catalog reader from tracing back on a bad matrix row (§1.4). |
| A11 | Doc location | `docs/architecture/upstream-pin-matcher-vocabulary.md` | PACT architect deliverable; house style follows `p8-residual-closeout.md`. |

### 8.3 Corrections to the plan (measured behaviour wins)

| # | Plan text | Measured | Resolution |
|---|---|---|---|
| C-1 | Files row: tools.js "export NotebookEdit + ToolSearch" | `tools.js` has 20 distinct canonical values and exports neither; C4 requires the 14-name delta | Ruled and corrected in the plan at `29e91ee`. PR A does not touch tools.js. |
| C-2 | Step 3: "`MUTATING_TOOLS` gains only the names whose counted semantics the gates model" | `vocabulary.py:45` documents the set as adapter completeness; adding host-less names forces 10 synthetic catalog rows | Ruled 2026-12-10 and corrected at `29e91ee`: set unchanged, `mutating` flag on declarations, catalog rule extended. |
| C-3 | Step 5(b): a real-hook witness "must reach the REAL vendored acceptance-stall gate" **in PR A** | PR A's pin is v4.9.1 (`664a0e33`): 0 anchored matchers, no `acceptance_stall_launcher.py`. The real gate exists only from v4.9.3 | Split: W-B1 (fixture bridge, PR A, green) + W-B2 (real gate, skip-gated in PR A, required green in PR B). PR B's acceptance must show the skip gone. |
| C-4 | Step 4: "Catalog: `unsupportedCanonical` entries with reasons for each admitted-but-unmapped mutating name" | Under C-2 the 12 are not in `MUTATING_TOOLS`, so the rule does not reach them | Ruling 2 refinement: no catalog entries for the 12; item 4 continues to govern adapter-emittable mutating canonicals (NotebookEdit today). §5.2. |
| C-5 | §2.4 validation order; §2.2 rows `(Edit\|Write)` and `^(Edit\|Write\)$` | §2.4 as written accepts a bare group (no anchors) and yields token `Write\` for the escaped-close-paren case; the §2.2 table requires `unanchored pattern` and a token naming `Write\)` | Implemented: parentheses are legal only as the outer group of an anchored matcher; a bare balanced group is `unanchored pattern`, any other placement is `unbalanced group`; the escaped-close-paren case reports the measured token `Write\`. Recorded by `test_matchers.py::test_escaped_close_paren_reports_the_measured_token`. |
| C-6 | §1.4 "validates every row at matrix load" | The committed matrix has policy rows whose `matcher` is prose (`dispatch channels`), and `catalog.py` only feeds hook-row matchers to `matcher_matches` | Parse validation applies to `kind == "hook"` rows only; policy prose is not a grammar input. Recorded by `test_gate_matrix.py::test_a_policy_rows_descriptive_matcher_is_not_parsed`. |
| C-7 | §6.3 W-B2 skip-gated in PR A | A default-firing skip in PR A would falsify the G-64 skip registry (P8_SKIPPED models one counted default skip) for a gate the v4.9.1 pin does not contain; task-24's dispatch lists W-A/W-B1/W-C/W-D | W-B2 moves to PR B, where it must run green. W-B1's fixture covers frame → registration → execution in PR A. |
| C-8 | §6.4 evidence-ledger constants | `P8_COLLECTED` was both the current-tree pin and the v0.10.0 delivered record, so the first post-release collected-test change would rewrite a released tuple | Split: `P8_DELIVERED_COLLECTED/PASSED/SKIPPED` frozen at 914/913/1 for the delivered tuple; `P8_COLLECTED` is the current-tree pin (992 after the PR A review remediation; 1001 after PR B (six new tests)). The skip inventory gains the two `test_matchers.py` sites (95 at PR A) and PR B's two `test_matcher_bridge_witness.py::plugin_root` sites (97 at PR B). |
| C-9 | §4.4 inspect raises `InspectError` on a bad matcher | `inspect_surface` builds through `HookRegistry`, whose load now fails closed first, so the failure arrives as `RegistryError` | `inspect_surface` translates a `RegistryError` whose cause is `MatcherSyntaxError` into the §4.4 `InspectError`; other registry failures still propagate. Recorded by `test_upstream.py::test_inspect_rejects_an_unparseable_matcher`. |

### 8.4 Pre-conditions CODE must confirm

- `python3 --version` ≥ 3.12 and `PYTHONPATH=python/src` (the repo's own gate).
- The vendored submodule may be absent in this worktree; tests that need it use the existing `pytest.skip("vendored submodule not checked out")` pattern. W-B1 does not need it; W-B2 does.
- Node 20+ on PATH is needed by `test_event_coverage.py` (it reads the bridge inventory). A run without node shows 11 unrelated reds; those are not PR A regressions.

---

## 9. Risks and honest limits

| Risk | Mitigation |
|---|---|
| The grammar rejects a future upstream form and blocks a bump | Fail-closed is the contract; the rejection is loud at inspect/verify time (§4.4), and the fix is a deliberate grammar change with a new accept case. |
| The declared list becomes a bypass channel | Bound to the surface in PR B (§3.4), per-name reason + owner, boundary negatives in W-C, and the 12 are a frozen list. |
| Two membership consumers drift | W-D makes each drift row red (§6.5); the drift matrix is the spec. |
| The exact-delta test is misread as "JS must equal Python" | §4.5 states the direction; the reverse assertion is forbidden. |
| W-B2 stays skipped after the absorb | PR B acceptance requires it to run; a skip at PR B is a red (§6.3). |
| The doctor shows nothing about the 12 | True by design: the declaration is not an adapter fact. The vocabulary module and this document are its home; a reader looking only at doctor will not see it. |

---

## Appendix A — pin inventory for PR A (no-touch discipline)

The role's no-touch sweep (grep every test that names an in-scope file stem, classify each pin) produced this table. PR A's pin is unchanged, so no count literal moves; the entries below are the pins PR A must keep green and the two behavioural pins it extends.

| In-scope file | Tests that name it | Pin type | PR A disposition |
|---|---|---|---|
| new `runtime/matchers.py` | new `test_matchers.py` | — | introduced with W-A |
| `runtime/registry.py` | `test_registry.py` (matcher semantics :76-86; `len(registry) == 34` :33), `test_abi.py`, `test_gate_matrix.py`, `test_warm.py` | behaviour + count | preserve all; add anchored + fail-closed cases; 34 stays because the pin is unchanged |
| `runtime/vocabulary.py` | `test_event_coverage.py:440-451` (`MUTATING_TOOLS ⊆ CANONICAL_TOOLS`, bridge ⊆ Python), `test_tool_catalog.py` | subset assertions | preserve unchanged; add declared-structure/delta tests |
| `upstream/verify.py` | `test_upstream.py:69-72, :122`, `test_upstream_e2e.py`, `test_sync_upstream.py` | error-string + extraction | preserve; anchored-invalid case added |
| `upstream/diff.py` | `test_upstream.py:304-330`, `test_sync_upstream.py` | kind/level | preserve; `matcher-unparseable` L3 added |
| `upstream/inspect.py` | `test_upstream.py:69-72`, `test_sync_upstream.py`, `test_upstream_e2e.py` | extraction | add parse validation; tool-set extraction untouched (PR B) |
| `conformance/coverage.py` | `test_event_coverage.py` (registrations 34, reachable 33, failures == ()), `test_gate_matrix.py` | count + behaviour | preserve the pinned-tree tuple; membership source changes to `gate_vocabulary()` |
| `conformance/catalog.py` | `test_tool_catalog.py`, `test_cli_extra.py` | fixture behaviour + doctor text | preserve; three new failure tokens |
| `conformance/gates.py` | `test_gate_matrix.py` | matrix behaviour | add matcher parse validation |

**Do not touch in PR A** (`git diff --stat` must show none): `adapters/dsh/lib/**`, `adapters/dsh/test/**`, `docs/conformance/gate-matrix.json`, `harness/pact-pin.json`, `harness/upstream-surface.v1.json`, `harness/corpus/**`, `vendor/**`, `.github/**`.

---

## Appendix B — consumer-by-consumer reading list

If a CODE-phase question is "what does this module need to read?", this is the answer:

- `verify`: `gate_vocabulary()`; `matcher_tokens`; `surface.tool_sets`.
- `coverage`: `gate_vocabulary()`; `matcher_tokens`; `BridgeInventory.canonical_tools` only for the emitted/emittable checks, never for matcher membership.
- `catalog`: `declared_mutating_names()`, `MUTATING_TOOLS`, `matcher_matches` for gate rows.
- `registry`: `parse_matcher` at load; `matcher_matches` at dispatch; no vocabulary.
- `diff`: `matcher_tokens`; raw matcher strings for group identity.
- `gates`: `parse_matcher` at matrix load.
