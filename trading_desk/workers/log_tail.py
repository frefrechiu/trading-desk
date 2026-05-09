"""Robust JSONL log tail.

Per Discover Risk #2: the trading-cli writes ``logs/cli_calls.<pid>.jsonl``
records as each LLM call completes. The tailer must handle:

- File-not-exists gap (analysis hasn't written first record yet)
- Partial JSON record (writer is mid-write when reader poll fires)
- UTF-8 multibyte boundaries (already handled by line-based reading + utf-8 codec)
- Missing fields (use ``.get`` everywhere)

Pattern: poll every 0.5s, ``f.seek(0, 2)`` to start at EOF, retry on
``json.JSONDecodeError`` (the partial record is usually completed by the
next poll). Cancellable via the ``is_cancelled`` callable.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Callable

logger = logging.getLogger(__name__)


def tail_jsonl(
    path: Path,
    *,
    is_cancelled: Callable[[], bool],
    on_record: Callable[[dict], None],
    poll_interval: float = 0.5,
    file_wait_timeout: float = 60.0,
    on_error: Callable[[str], None] | None = None,
) -> None:
    """Tail a JSONL file and call ``on_record(dict)`` for each record.

    Returns when ``is_cancelled()`` is True or the EOF condition (in caller-
    determined sense) is met (in practice: when the analysis subprocess exits
    and the caller stops the worker). This function never raises on parse
    errors — it logs and continues.
    """
    path = Path(path)

    # Wait for the file to appear (analysis may take seconds before first write).
    waited = 0.0
    while not path.exists():
        if is_cancelled():
            return
        if waited >= file_wait_timeout:
            msg = f"log file did not appear within {file_wait_timeout}s: {path}"
            logger.warning(msg)
            if on_error is not None:
                on_error(msg)
            return
        time.sleep(0.25)
        waited += 0.25

    pending = ""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as f:
            f.seek(0, 2)  # tail -f semantics: start at EOF
            while not is_cancelled():
                chunk = f.readline()
                if not chunk:
                    time.sleep(poll_interval)
                    continue
                # Per code-review fix: only RESET `pending` after a successful
                # JSON parse. The previous logic unconditionally cleared
                # `pending` before parsing, so two consecutive partial reads
                # could lose the first read's content.
                combined = pending + chunk
                line = combined.rstrip("\n")
                if not line:
                    pending = ""
                    continue
                try:
                    record = json.loads(line)
                    pending = ""
                except json.JSONDecodeError:
                    # Partial write — keep the buffered content (newline preserved
                    # so we can detect the line break when the writer flushes).
                    pending = combined
                    continue
                try:
                    on_record(record)
                except Exception as exc:  # pragma: no cover
                    logger.exception("on_record handler raised: %s", exc)
    except OSError as exc:
        msg = f"log tail failed: {exc}"
        logger.warning(msg)
        if on_error is not None:
            on_error(msg)
