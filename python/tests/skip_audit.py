"""Run-measured skip audit (G-68).

The AST census proves which skip sites exist; it cannot prove which ones FIRE.
A converted guard (an if that used to be an environment guard, now if True)
keeps the site's inventory identity, so the census stays green while the run
skips tests it should run. This module compares the run's own report outcomes
against the counted registry at session finish: any skipped nodeid outside the
registry, any xfail report, or a counted registry entry that ran instead of
skipping is a problem named by nodeid.
"""

from __future__ import annotations

from typing import Iterable, Mapping


def audit_run_skips(
    *,
    reported: Iterable[str],
    skipped: Mapping[str, str],
    xfailed: Iterable[str],
    expected: Mapping[str, str],
) -> tuple[str, ...]:
    """Return one problem string per disagreement between the run and the registry.

    The reported set is every nodeid the run produced a report for; skipped maps
    a skipped nodeid to its reason; expected maps a counted registry nodeid to
    its opt-in variable. An expected entry is checked only when its test was
    actually reported in this run, so a focused subset run and a run interrupted
    with -x are not false positives.
    """
    reported_set = set(reported)
    skipped_set = set(skipped)
    problems: list[str] = []
    for nodeid in sorted(skipped_set - set(expected)):
        problems.append(f"unexpected_skip: {nodeid}")
    for nodeid in sorted(set(xfailed)):
        problems.append(f"xfail_forbidden: {nodeid}")
    for nodeid in sorted(expected):
        if nodeid in reported_set and nodeid not in skipped_set:
            problems.append(f"expected_skip_missing: {nodeid}")
    return tuple(problems)
