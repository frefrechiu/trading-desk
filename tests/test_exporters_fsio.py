"""Atomic writes and collision-safe run-ID allocation."""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from trading_cli.exporters import fsio
from trading_cli.exporters.fsio import (
    allocate_run_id,
    atomic_write_bytes,
    atomic_write_text,
)


class TestAtomicWrite:
    def test_writes_utf8_and_creates_parents(self, tmp_path: Path) -> None:
        dest = tmp_path / "deep" / "nested" / "report.md"
        atomic_write_text(dest, "⚠️ 僅供研究參考 — research only")
        assert dest.read_text(encoding="utf-8") == "⚠️ 僅供研究參考 — research only"

    def test_overwrites_existing_file(self, tmp_path: Path) -> None:
        dest = tmp_path / "f.json"
        atomic_write_text(dest, "old")
        atomic_write_text(dest, "new")
        assert dest.read_text(encoding="utf-8") == "new"

    def test_no_tmp_files_left_on_success(self, tmp_path: Path) -> None:
        atomic_write_text(tmp_path / "a.md", "content")
        leftovers = [p for p in tmp_path.iterdir() if p.suffix == ".tmp"]
        assert leftovers == []

    def test_tmp_cleaned_up_when_replace_fails(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def boom(src: str, dst: str) -> None:
            raise OSError("simulated replace failure")

        monkeypatch.setattr(fsio.os, "replace", boom)
        dest = tmp_path / "fail.md"
        with pytest.raises(OSError, match="simulated"):
            atomic_write_text(dest, "x")
        assert not dest.exists()
        assert [p for p in tmp_path.iterdir()] == []

    def test_unicode_windows_path(self, tmp_path: Path) -> None:
        # Windows + Unicode directory components (zh-TW install layout).
        dest = tmp_path / "輸出 目錄" / "2330.TW_2026-07-02_20260702T000000-abcd.md"
        atomic_write_bytes(dest, "台積電研究報告".encode("utf-8"))
        assert dest.read_bytes().decode("utf-8") == "台積電研究報告"


class TestAllocateRunId:
    def test_run_id_format(self, tmp_path: Path) -> None:
        run_id = allocate_run_id("TSM", "2026-07-02", tmp_path / "r", tmp_path / "o")
        assert re.fullmatch(r"\d{8}T\d{6}-[0-9a-f]{4}", run_id)

    def test_skips_id_with_existing_report_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        reports, outputs = tmp_path / "reports", tmp_path / "outputs"
        reports.mkdir()
        (reports / "TSM_2026-07-02_TAKEN-1111.md").write_text("x", encoding="utf-8")
        ids = iter(["TAKEN-1111", "FREE-2222"])
        monkeypatch.setattr(fsio, "_candidate_run_id", lambda: next(ids))
        assert allocate_run_id("TSM", "2026-07-02", reports, outputs) == "FREE-2222"

    def test_skips_id_with_existing_outputs_dir(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        reports, outputs = tmp_path / "reports", tmp_path / "outputs"
        (outputs / "TSM_2026-07-02_TAKEN-1111").mkdir(parents=True)
        ids = iter(["TAKEN-1111", "FREE-2222"])
        monkeypatch.setattr(fsio, "_candidate_run_id", lambda: next(ids))
        assert allocate_run_id("TSM", "2026-07-02", reports, outputs) == "FREE-2222"

    def test_exhaustion_raises(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        reports, outputs = tmp_path / "reports", tmp_path / "outputs"
        reports.mkdir()
        (reports / "TSM_2026-07-02_STUCK-9999.md").write_text("x", encoding="utf-8")
        monkeypatch.setattr(fsio, "_candidate_run_id", lambda: "STUCK-9999")
        with pytest.raises(RuntimeError, match="unique run ID"):
            allocate_run_id("TSM", "2026-07-02", reports, outputs)

    def test_two_allocations_can_coexist(self, tmp_path: Path) -> None:
        """Reruns get distinct IDs, so nothing is silently overwritten."""
        reports, outputs = tmp_path / "reports", tmp_path / "outputs"
        first = allocate_run_id("TSM", "2026-07-02", reports, outputs)
        reports.mkdir(parents=True, exist_ok=True)
        (reports / f"TSM_2026-07-02_{first}.md").write_text("run 1", encoding="utf-8")
        second = allocate_run_id("TSM", "2026-07-02", reports, outputs)
        assert first != second
        assert os.path.exists(reports / f"TSM_2026-07-02_{first}.md")
