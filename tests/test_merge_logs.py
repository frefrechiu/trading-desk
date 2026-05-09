"""Tests for the per-PID JSONL log merger."""

from __future__ import annotations

import json
from pathlib import Path

from tradingagents_cli.llm.merge_logs import main, merge_log_files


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
    n = merge_log_files(log_dir, out)
    assert n == 3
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
    n = merge_log_files(log_dir, out)
    assert n == 2  # malformed line dropped


def test_main_cli(tmp_path: Path, capsys) -> None:
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    _write(log_dir / "cli_calls.444.jsonl", [{"ts": "2026-05-06T10:00:00", "cli": "x"}])
    out = tmp_path / "merged.jsonl"

    rc = main(["--log-dir", str(log_dir), "--out", str(out)])
    assert rc == 0
    captured = capsys.readouterr()
    assert "merged 1 records" in captured.out
    assert out.exists()


def test_merge_empty_dir(tmp_path: Path) -> None:
    log_dir = tmp_path / "empty"
    log_dir.mkdir()
    out = tmp_path / "out.jsonl"
    n = merge_log_files(log_dir, out)
    assert n == 0
    assert out.read_text(encoding="utf-8") == ""
