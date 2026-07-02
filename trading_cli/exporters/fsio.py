"""Atomic file writes and collision-safe run IDs.

Atomicity: content is written to a temp file in the *same directory* as the
destination, then moved into place with ``os.replace`` (atomic on POSIX and
on Windows same-volume). A crash mid-write leaves at worst a ``*.tmp`` file,
never a truncated artifact.
"""

from __future__ import annotations

import os
import secrets
import tempfile
from datetime import datetime, timezone
from pathlib import Path

_MAX_RUN_ID_TRIES = 32


def atomic_write_text(path: Path, text: str) -> None:
    """Write ``text`` (UTF-8) to ``path`` atomically."""
    atomic_write_bytes(path, text.encode("utf-8"))


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Write ``data`` to ``path`` atomically."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=path.name + ".", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _candidate_run_id(now: datetime | None = None) -> str:
    ts = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%S")
    return f"{ts}-{secrets.token_hex(2)}"


def allocate_run_id(
    ticker: str,
    as_of: str,
    reports_dir: Path,
    outputs_dir: Path,
) -> str:
    """Return a run ID whose report path and artifact dir don't exist yet.

    The random suffix makes same-second reruns collision-safe; the existence
    check guarantees a rerun can never silently overwrite a previous run's
    artifacts even if the clock or entropy misbehaves.
    """
    for _ in range(_MAX_RUN_ID_TRIES):
        run_id = _candidate_run_id()
        stem = f"{ticker}_{as_of}_{run_id}"
        if (reports_dir / f"{stem}.md").exists():
            continue
        if (outputs_dir / stem).exists():
            continue
        return run_id
    raise RuntimeError(
        f"could not allocate a unique run ID for {ticker}_{as_of} after "
        f"{_MAX_RUN_ID_TRIES} attempts"
    )
