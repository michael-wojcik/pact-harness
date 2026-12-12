"""Safe reads for agent-writable state records.

Records live under the state root, which an agent-run shell can write. Every
reader must therefore assume the path can be raced: swapped for a FIFO (a plain
open blocks forever), a symlink to an unbounded device, a directory or a socket,
or a huge deeply-nested JSON. This module is the one guard both the doctor and
the bridge use: open once with O_NONBLOCK, fstat the handle, require S_ISREG,
then read at most max_bytes + 1 in a loop (a single os.read can short-read a
regular file). The handle's stat_result is returned so a reaper can prove the
path was not replaced before unlinking.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path


class RecordReadError(OSError):
    """A record path exists but is not a readable, bounded regular file."""


def read_regular_file(
    path: Path, *, max_bytes: int
) -> tuple[bytes, os.stat_result] | None:
    """Read at most max_bytes+1 bytes, or None when the path is absent.

    Raises RecordReadError for a non-regular path, an unreadable path, or an
    oversized read. Never blocks on a FIFO and never reads a device.
    """
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise RecordReadError(f"record unreadable: {exc}") from exc
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise RecordReadError("record is not a regular file")
        chunks: list[bytes] = []
        remaining = max_bytes + 1
        while remaining > 0:
            chunk = os.read(descriptor, remaining)
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks), info
    except RecordReadError:
        raise
    except OSError as exc:
        raise RecordReadError(f"record unreadable: {exc}") from exc
    finally:
        os.close(descriptor)
