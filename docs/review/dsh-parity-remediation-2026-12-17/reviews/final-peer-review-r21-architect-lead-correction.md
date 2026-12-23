# Lead correction to the Round-21 architectural review: F-ARCH-R21-01 verified not a defect

Status: excluded supplementary review record for Round 22. This addendum records a lead ruling on the immutable Round-21 architectural review. It is not official parity evidence, a closure decision, or a change to any frozen verdict. The original report remains untouched at `docs/review/dsh-parity-remediation-2026-12-17/reviews/final-peer-review-r21-architect.md` (12,947 bytes; SHA-256 `265ef897bb4aa6a3bba6cc7d22d3145a154c898024e48a2b1a9590303b753432`).

## Original observation

The Round-21 architectural review raised F-ARCH-R21-01 as LOW/P3 non-blocking: it read the Round-21 claim that a cyclic pinned session leaf receives the dedicated session-directory diagnostic as unconditional, and suggested the sanitized session name could equal the baseline filename `claude-md-baseline.json`. In its Python 3.14.6 scratch reproduction, a self-loop at `sess-loop-control` returned the session-directory message, while a raw session id `claude-md-baseline.json` with a self-loop at that dotted filename returned the baseline message. Both were typed pathless mismatches without mutation. The review suggested documenting precedence or checking equality.

## Pinned derivation evidence

- The pinned PACT v4.9.5 source at `vendor/pact-plugin/pact-plugin/hooks/shared/pact_context.py` defines `_UNSAFE_SLUG_CHARS_RE = re.compile(r"[^A-Za-z0-9_-]+")` at line 52.
- `reconstruct_session_dir` (lines 1839–1877) states that it reproduces the writer's path sanitization. At line 1875 it computes `safe_id = _UNSAFE_SLUG_CHARS_RE.sub("_", str(session_id))` and line 1877 returns `str(_build_session_path(slug, safe_id))`. The docstring explicitly notes that a dot or space would otherwise reconstruct a different directory.
- `python/src/pact_harness/runtime/project_memory.py` mirrors that substitution in `_pinned_session_candidate` (lines 287–297): `safe_session = context._UNSAFE_SLUG_CHARS_RE.sub("_", str(session_id))`.

A path segment that can name a public session leaf therefore contains only ASCII letters, digits, underscore and hyphen. It cannot contain a dot. The baseline leaf is the dotted constant `claude-md-baseline.json`, whereas a raw public session id `claude-md-baseline.json` sanitizes to the distinct underscore leaf `claude-md-baseline_json`. The raw-input reproduction planted a cycle at the dotted baseline while passing a raw id whose actual sanitized leaf was elsewhere. The baseline diagnostic there describes a real baseline/parent loop, not a session-leaf loop.

The Round-22 regression tests cover both directions without changing production resolver code: a cyclic dotted baseline with a reserved-looking raw id truthfully reports the baseline loop; a cycle at the sanitized underscore session leaf reports the dedicated session-directory loop even when the raw id contains dots; and a valid baseline resolves independently of the distinct sanitized session leaf.

## Lead ruling and retained limits

Lead ruling: F-ARCH-R21-01 is rejected as a code defect and recorded as verified not a defect. The speculative equality guard proposed by the review would concern an unreachable collision and is not added. The pinned source and actual resolver behavior establish that valid sanitized public session ids cannot name the dotted baseline leaf; the dedicated session-directory diagnostic applies to a cycle at that actual sanitized session leaf, and genuine baseline/parent cycles retain the baseline diagnostic. Product code for the resolver remains unchanged in Round 22; the added tests document and verify this behavior.

R21's socket-parent ownership wording is refined by Round 22 against actual source and tests: JS `ensurePrivateDir` and `resolveStateRoot` allow existing non-final ancestors owned by the current uid or root during strict validation, while the final existing root must be owned by the current uid; missing private components are created by the current user at mode 0700. Python `_canonical_adapter_root` refuses the filesystem root, requires an existing physical canonical root to be owned by the current effective uid, and permits a missing root beneath an existing ancestor owned by the current effective uid or root; foreign ancestors are refused before creation. These are point-in-time cooperating same-UID pathname checks, without privilege separation, pinned-directory-handle or TOCTOU immunity.

No official Round-22 evidence count, predicate total, completion status or frozen verdict is claimed by this addendum. Official proof authority for the earlier Round-21 generation remains historical upon final Round-22 source changes.
