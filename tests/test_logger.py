"""Tests for JsonlLogger — per-PID files, schema, no full prompt logged."""

from __future__ import annotations

import json
import os
from pathlib import Path

from tradingagents_cli.llm.logger import JsonlLogger


class TestJsonlLogger:
    def test_per_pid_filename(self, tmp_path: Path) -> None:
        logger = JsonlLogger(log_dir=tmp_path)
        assert logger.path.name == f"cli_calls.{os.getpid()}.jsonl"

    def test_record_schema(self, tmp_path: Path) -> None:
        logger = JsonlLogger(log_dir=tmp_path)
        logger.write(
            cli="claude",
            agent="trader",
            prompt="my secret prompt",
            output_len=100,
            latency_ms=42,
            status="ok",
            model="claude-opus-4-7",
        )
        logger.close()
        line = logger.path.read_text(encoding="utf-8").strip()
        rec = json.loads(line)
        assert rec["cli"] == "claude"
        assert rec["agent"] == "trader"
        assert rec["model"] == "claude-opus-4-7"
        assert rec["status"] == "ok"
        assert rec["output_len"] == 100
        assert rec["latency_ms"] == 42
        assert rec["prompt_len"] == len("my secret prompt")
        assert "prompt_sha256" in rec
        assert len(rec["prompt_sha256"]) == 64

    def test_full_prompt_never_in_log(self, tmp_path: Path) -> None:
        logger = JsonlLogger(log_dir=tmp_path)
        secret = "EXTREMELY-SENSITIVE-TICKER-DATA"
        logger.write(
            cli="codex",
            agent="bull_researcher",
            prompt=secret,
            output_len=50,
            latency_ms=10,
            status="ok",
        )
        logger.close()
        text = logger.path.read_text(encoding="utf-8")
        assert secret not in text

    def test_appends_jsonl(self, tmp_path: Path) -> None:
        logger = JsonlLogger(log_dir=tmp_path)
        for i in range(3):
            logger.write(cli="x", agent=None, prompt=str(i), output_len=1,
                         latency_ms=1, status="ok")
        logger.close()
        lines = logger.path.read_text(encoding="utf-8").strip().splitlines()
        assert len(lines) == 3
        assert all(json.loads(l) for l in lines)

    def test_stderr_tail_only_on_error_status(self, tmp_path: Path) -> None:
        logger = JsonlLogger(log_dir=tmp_path)
        logger.write(cli="x", agent=None, prompt="p", output_len=0, latency_ms=1,
                     status="ok", stderr_tail="don't log this")
        logger.write(cli="x", agent=None, prompt="p", output_len=0, latency_ms=1,
                     status="exit_error", stderr_tail="log this")
        logger.close()
        lines = [json.loads(l) for l in logger.path.read_text(encoding="utf-8").splitlines()]
        assert "stderr_tail" not in lines[0]
        assert lines[1]["stderr_tail"] == "log this"

    def test_directory_created(self, tmp_path: Path) -> None:
        nested = tmp_path / "deep" / "nest"
        logger = JsonlLogger(log_dir=nested)
        logger.write(cli="x", agent=None, prompt="p", output_len=0, latency_ms=1, status="ok")
        logger.close()
        assert logger.path.exists()
