#!/usr/bin/env python3
"""W-B1 fixture stub: record the tool_name of every PreToolUse frame it receives.

Location: python/tests/fixtures/anchored-tree/hooks/marker_writer.py
Used by: test_matcher_bridge_witness.py, through the real registry and run_event.
It proves a registration selected by an anchored matcher actually executes; the
recorded tool names are the observable.
"""

import json
import os
import sys


def main() -> int:
    try:
        frame = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        frame = {}
    name = frame.get("tool_name", "unknown")
    directory = os.environ.get("CLAUDE_CONFIG_DIR", ".")
    os.makedirs(directory, exist_ok=True)
    with open(os.path.join(directory, "marker.txt"), "a", encoding="utf-8") as handle:
        handle.write(f"{name}\n")
    print("{}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
