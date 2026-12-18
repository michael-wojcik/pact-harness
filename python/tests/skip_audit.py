"""Run-measured skip audit (G-68).

The AST census proves which skip sites exist; it cannot prove which ones FIRE.
A converted guard (an if that used to be an environment guard, now if True)
keeps the site's inventory identity, so the census stays green while the run
skips tests it should run. This module compares the run's own report outcomes
against the counted registry at session finish: any skipped nodeid outside the
registry, any xfail report, or a counted registry entry that ran instead of
skipping is a problem named by nodeid. Collection-level skips (a module-level
pytest.skip(allow_module_level=True) or pytest.importorskip) arrive through the
same channel as run skips and are judged the same way.

A declared skip allowance is classified by test file AND a reason prefix, so a
legitimate declared skip (a platform skipif or an opt-in leg fallback) is not a
hard failure while a conversion in the same file (a different reason) still is. The reported skip
reason is surfaced in the problem line (G-68 review N3). The reason is
normalised and truncated in exactly one place -- normalize_skip_reason -- and
the truncated form carries an ellipsis, so a long reason can never print as a
silent cut.
"""

from __future__ import annotations

from typing import Iterable, Mapping

#: The longest reason rendered in an audit line, before the ellipsis.
SKIP_REASON_MAX = 200

#: pytest's stored skip reason is prefixed with this; the declared allowance and
#: the printed line use the skip's own reason text.
_SKIP_PREFIX = "skipped: "


def normalize_skip_reason(reason: str) -> str:
    """Collapse whitespace, drop pytest's Skipped prefix, cap with an ellipsis.

    The ONE truncation point: the conftest report hooks store the raw reason and
    both the allowance comparison and the printed line read this function. A
    long reason is truncated to SKIP_REASON_MAX characters plus "...", so the
    cap is always visible in the rendered line.
    """
    text = " ".join(reason.split())
    if text.lower().startswith(_SKIP_PREFIX):
        text = text[len(_SKIP_PREFIX):]
    if len(text) > SKIP_REASON_MAX:
        text = text[:SKIP_REASON_MAX] + "..."
    return text


def _reason_suffix(reason: str) -> str:
    # The caller passes an already-normalised (capped) reason: no second truncation.
    return " (reason: " + reason + ")" if reason else ""


def audit_run_skips(
    *,
    reported: Iterable[str],
    skipped: Mapping[str, str],
    xfailed: Iterable[str],
    expected: Mapping[str, str],
    allowed_skips: Mapping[str, Iterable[str]] | None = None,
) -> tuple[str, ...]:
    """Return one problem string per disagreement between the run and the registry.

    The reported set is every nodeid the run produced a report for; skipped maps
    a skipped nodeid to its raw reported reason (run or collection phase);
    expected maps a counted registry nodeid to its opt-in variable;
    allowed_skips maps a repo-relative test file to the reason prefixes a
    declared skip may carry. An expected entry is checked only when its test was
    actually reported in this run, so a focused subset run and a run interrupted
    with -x are not false positives.
    """
    reported_set = set(reported)
    skipped_set = set(skipped)
    allowed = {path: tuple(reasons) for path, reasons in (allowed_skips or {}).items()}
    problems: list[str] = []
    for nodeid in sorted(skipped_set - set(expected)):
        reason = normalize_skip_reason(skipped.get(nodeid) or "")
        declared = allowed.get(nodeid.partition("::")[0], ())
        if any(reason.startswith(prefix) for prefix in declared):
            continue
        problems.append("unexpected_skip: " + nodeid + _reason_suffix(reason))
    for nodeid in sorted(set(xfailed)):
        problems.append("xfail_forbidden: " + nodeid)
    for nodeid in sorted(expected):
        if nodeid in reported_set and nodeid not in skipped_set:
            problems.append("expected_skip_missing: " + nodeid)
    return tuple(problems)
