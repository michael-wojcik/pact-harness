"""One shared constant for the PR A witnesses (upstream matcher coupling).

The anchored matcher ships in upstream v4.9.4 (25030f8). W-A, W-C and W-D all
reason about it, so it lives here: a pin bump that reshapes the matcher must not
be able to desynchronise copies of it across test modules.

This module is deliberately not named test_* so pytest does not collect it.
"""

from __future__ import annotations

#: The anchored PreToolUse matcher at upstream 25030f8 (v4.9.4). Twenty-one
#: tokens, no regex residue; the pinned v4.9.1 tree does not carry it yet.
ANCHORED_V494 = (
    "^(Agent|Bash|CronCreate|CronDelete|Edit|EnterWorktree|ExitWorktree|KillShell|"
    "MultiEdit|NotebookEdit|Poll|PushNotification|REPL|RemoteTrigger|SendMessage|"
    "Task|TaskCreate|TaskStop|TaskUpdate|Workflow|Write)$"
)


def anchored(matcher: str) -> str:
    """The anchored form of a matcher, without re-wrapping an anchored one.

    Upstream v4.9.4 ships a matcher that already starts with '^' and ends with
    '$'. Wrapping it again would produce '^(^(...)$)$', which the grammar
    rejects, so an already-anchored matcher is its own anchored form.
    """
    if matcher.startswith("^") and matcher.endswith("$"):
        return matcher
    return f"^({matcher})$"
