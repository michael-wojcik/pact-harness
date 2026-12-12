"""The shared record reader: one bounded, type-guarded read for every caller.

The doctor and the bridge both read agent-writable records, so the guard is one
function: open once with O_NONBLOCK, fstat the handle, require a regular file,
and loop the read so a short read cannot silently truncate.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from pact_harness.runtime import record_read


def test_a_short_reading_os_read_is_looped_until_eof(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "record.json"
    payload = b'{"k": "' + b"x" * 200 + b'"}'
    path.write_bytes(payload)
    real_read = record_read.os.read

    def short_read(descriptor: int, count: int) -> bytes:
        return real_read(descriptor, min(count, 3))

    monkeypatch.setattr(record_read.os, "read", short_read)
    opened = record_read.read_regular_file(path, max_bytes=len(payload) + 10)
    assert opened is not None
    data, _ = opened
    assert data == payload


def test_a_non_regular_path_is_refused(tmp_path: Path) -> None:
    directory = tmp_path / "record.json"
    directory.mkdir()
    with pytest.raises(record_read.RecordReadError, match="regular file"):
        record_read.read_regular_file(directory, max_bytes=1024)


def test_an_absent_path_is_none(tmp_path: Path) -> None:
    assert record_read.read_regular_file(tmp_path / "missing.json", max_bytes=1024) is None
