"""Tests for the JSONL log tailer.

These verify the three failure modes claude flagged in Discover:
- File-not-exists gap (analysis hasn't started writing yet)
- Partial JSON record (writer mid-write)
- Multibyte UTF-8 (reading does not corrupt)
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

from trading_desk.workers.log_tail import tail_jsonl


def _run_tail(path: Path, duration_s: float = 1.0) -> list[dict]:
    """Run the tailer in a thread for ``duration_s`` and collect records."""
    received: list[dict] = []
    stop = threading.Event()

    def body():
        tail_jsonl(
            path,
            is_cancelled=lambda: stop.is_set(),
            on_record=received.append,
            poll_interval=0.05,
            file_wait_timeout=2.0,
        )

    t = threading.Thread(target=body, daemon=True)
    t.start()
    time.sleep(duration_s)
    stop.set()
    t.join(timeout=2)
    return received


class TestLogTail:
    def test_collects_complete_records(self, tmp_path: Path) -> None:
        path = tmp_path / "cli_calls.123.jsonl"
        path.write_text("", encoding="utf-8")
        # Start tailer; it should pick up records appended after the seek-to-end.
        received: list[dict] = []
        stop = threading.Event()

        def body():
            tail_jsonl(
                path,
                is_cancelled=lambda: stop.is_set(),
                on_record=received.append,
                poll_interval=0.05,
            )

        t = threading.Thread(target=body, daemon=True)
        t.start()
        time.sleep(0.2)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"cli": "claude", "agent": "trader", "status": "ok"}) + "\n")
            f.write(json.dumps({"cli": "gemini", "agent": "news_analyst", "status": "ok"}) + "\n")
            f.flush()
        time.sleep(0.5)
        stop.set()
        t.join(timeout=2)

        assert len(received) == 2
        assert received[0]["cli"] == "claude"
        assert received[1]["agent"] == "news_analyst"

    def test_partial_write_is_buffered_then_completed(self, tmp_path: Path) -> None:
        path = tmp_path / "cli_calls.456.jsonl"
        path.write_text("", encoding="utf-8")
        received: list[dict] = []
        stop = threading.Event()

        def body():
            tail_jsonl(path, is_cancelled=lambda: stop.is_set(),
                       on_record=received.append, poll_interval=0.05)

        t = threading.Thread(target=body, daemon=True)
        t.start()
        time.sleep(0.2)
        # Write half the JSON record without the closing brace + newline.
        with path.open("a", encoding="utf-8") as f:
            f.write('{"cli": "claude", "agent": "trader", "status": "ok"')
            f.flush()
            time.sleep(0.3)
            f.write("}\n")
            f.flush()
        time.sleep(0.5)
        stop.set()
        t.join(timeout=2)

        assert len(received) == 1
        assert received[0]["agent"] == "trader"

    def test_file_not_exists_waits(self, tmp_path: Path) -> None:
        path = tmp_path / "cli_calls.789.jsonl"  # does not exist yet
        received: list[dict] = []
        stop = threading.Event()

        def body():
            tail_jsonl(
                path,
                is_cancelled=lambda: stop.is_set(),
                on_record=received.append,
                poll_interval=0.05,
                file_wait_timeout=5.0,
            )

        t = threading.Thread(target=body, daemon=True)
        t.start()
        time.sleep(0.3)
        # File appears with content
        path.write_text(json.dumps({"cli": "x", "status": "ok"}) + "\n", encoding="utf-8")
        # The tailer seek-to-end runs after the file is opened, but our
        # write happened BEFORE the open — so the seek-to-end skips it.
        # Verify by appending another record after the tailer is established.
        time.sleep(0.3)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"cli": "y", "status": "ok"}) + "\n")
        time.sleep(0.5)
        stop.set()
        t.join(timeout=2)

        # We should have at least one record — the post-open append.
        assert any(r.get("cli") == "y" for r in received)

    def test_file_wait_timeout_invokes_on_error(self, tmp_path: Path) -> None:
        nonexistent = tmp_path / "never.jsonl"
        errors: list[str] = []
        stop = threading.Event()
        tail_jsonl(
            nonexistent,
            is_cancelled=lambda: stop.is_set(),
            on_record=lambda r: None,
            poll_interval=0.05,
            file_wait_timeout=0.5,
            on_error=errors.append,
        )
        assert len(errors) == 1
        assert "did not appear" in errors[0]

    def test_cancelled_before_file_exists(self, tmp_path: Path) -> None:
        nonexistent = tmp_path / "never.jsonl"
        stop = threading.Event()
        stop.set()
        # Should return immediately without raising.
        tail_jsonl(
            nonexistent,
            is_cancelled=lambda: stop.is_set(),
            on_record=lambda r: None,
            poll_interval=0.05,
            file_wait_timeout=10.0,
        )

    def test_multibyte_utf8(self, tmp_path: Path) -> None:
        path = tmp_path / "cli_calls.bom.jsonl"
        path.write_text("", encoding="utf-8")
        received: list[dict] = []
        stop = threading.Event()

        def body():
            tail_jsonl(path, is_cancelled=lambda: stop.is_set(),
                       on_record=received.append, poll_interval=0.05)

        t = threading.Thread(target=body, daemon=True)
        t.start()
        time.sleep(0.2)
        # Chinese chars + emoji
        rec = {"cli": "claude", "agent": "fundamentals_analyst", "status": "ok",
               "notes": "TSM 台積電 ⚠️ overweight"}
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        time.sleep(0.4)
        stop.set()
        t.join(timeout=2)

        assert len(received) == 1
        assert received[0]["notes"] == "TSM 台積電 ⚠️ overweight"
