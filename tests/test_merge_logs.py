"""Tests for the per-PID JSONL log merger."""

from __future__ import annotations

import json
from pathlib import Path

from tradingagents_cli.llm.merge_logs import MergeStats, main, merge_log_files


def _write(p: Path, lines: list[dict]) -> None:
    p.write_text("\n".join(json.dumps(l) for l in lines), encoding="utf-8")


def test_merge_sorts_by_timestamp(tmp_path: Path) -> None:
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    _write(log_dir / "cli_calls.111.jsonl", [
        {"ts": "2026-05-06T10:00:00.000+00:00", "cli": "claude", "agent": "x"},
        {"ts": "2026-05-06T10:00:02.000+00:00", "cli": "claude", "agent": "y"},
    ])
    _write(log_dir / "cli_calls.222.jsonl", [
        {"ts": "2026-05-06T10:00:01.000+00:00", "cli": "gemini", "agent": "z"},
    ])

    out = tmp_path / "combined.jsonl"
    stats = merge_log_files(log_dir, out)
    assert stats == MergeStats(written=3, skipped_lines=0, unreadable_files=0)
    lines = [json.loads(l) for l in out.read_text(encoding="utf-8").splitlines()]
    assert [l["agent"] for l in lines] == ["x", "z", "y"]


def test_merge_skips_malformed_lines(tmp_path: Path) -> None:
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    bad = log_dir / "cli_calls.333.jsonl"
    bad.write_text(
        '{"ts": "2026-05-06T10:00:00.000+00:00", "cli": "x"}\n'
        "this is not json\n"
        '{"ts": "2026-05-06T10:00:01.000+00:00", "cli": "y"}\n',
        encoding="utf-8",
    )

    out = tmp_path / "out.jsonl"
    stats = merge_log_files(log_dir, out)
    # Malformed line is dropped from the output AND counted — review I4
    # turned the silent skip into a reported skip.
    assert stats.written == 2
    assert stats.skipped_lines == 1
    assert stats.unreadable_files == 0


def test_main_cli(tmp_path: Path, capsys) -> None:
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    _write(log_dir / "cli_calls.444.jsonl", [{"ts": "2026-05-06T10:00:00", "cli": "x"}])
    out = tmp_path / "merged.jsonl"

    rc = main(["--log-dir", str(log_dir), "--out", str(out)])
    assert rc == 0
    captured = capsys.readouterr()
    assert "merged 1 records" in captured.out
    # Clean run → no warning on stderr.
    assert captured.err == ""
    assert out.exists()


def test_main_warns_on_skipped(tmp_path: Path, capsys) -> None:
    """Skip-count must surface on stderr so operators see partial merges."""
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    bad = log_dir / "cli_calls.555.jsonl"
    bad.write_text(
        '{"ts": "2026-05-06T10:00:00", "cli": "x"}\n'
        "garbage\n"
        '{"ts": "2026-05-06T10:00:01", "cli": "y"}\n',
        encoding="utf-8",
    )
    out = tmp_path / "merged.jsonl"

    rc = main(["--log-dir", str(log_dir), "--out", str(out)])
    assert rc == 0
    captured = capsys.readouterr()
    assert "merged 2 records" in captured.out
    assert "1 malformed line" in captured.err


def test_merge_empty_dir(tmp_path: Path) -> None:
    log_dir = tmp_path / "empty"
    log_dir.mkdir()
    out = tmp_path / "out.jsonl"
    stats = merge_log_files(log_dir, out)
    assert stats.written == 0
    assert out.read_text(encoding="utf-8") == ""


def test_merge_counts_invalid_utf8_as_unreadable(tmp_path: Path) -> None:
    """Review finding N1: a log file with invalid UTF-8 used to raise
    UnicodeDecodeError and abort the whole merge — now it's counted as
    unreadable and the merge proceeds.
    """
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    # Bytes 0xC0 0x28 are an invalid UTF-8 sequence (overlong encoding).
    bad = log_dir / "cli_calls.999.jsonl"
    bad.write_bytes(b'{"ts": "2026-05-08T10:00:00", "cli": "x"}\n\xc0\x28\n')
    # A valid file alongside it so we can prove the merge didn't abort.
    good = log_dir / "cli_calls.998.jsonl"
    good.write_text(
        '{"ts": "2026-05-08T10:00:01", "cli": "y"}\n', encoding="utf-8"
    )
    out = tmp_path / "out.jsonl"
    stats = merge_log_files(log_dir, out)
    assert stats.unreadable_files == 1
    assert stats.written == 1  # the good file's record made it through
