"""Create a real, hermetic memory database with the vendored schema code."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

VENDOR = Path(__file__).resolve().parents[2] / "vendor" / "pact-plugin" / "pact-plugin"
SCRIPTS_PARENT = VENDOR / "skills" / "pact-memory"


def make_memory_db(path: Path) -> Path:
    """Create a database with the vendored init_schema; no network, no harness SQL."""
    path.parent.mkdir(parents=True, exist_ok=True)
    code = "\n".join(
        (
            "import sys, sqlite3",
            "sys.path.insert(0, sys.argv[1])",
            "import scripts.database as database",
            "conn = database.sqlite3.connect(sys.argv[2])",
            "database.init_schema(conn)",
            "conn.commit()",
            "conn.close()",
        )
    )
    completed = subprocess.run(
        [sys.executable, "-I", "-c", code, str(SCRIPTS_PARENT), str(path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    return path
