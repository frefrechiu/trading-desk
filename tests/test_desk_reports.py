"""Tests for outputs/ report discovery and metadata extraction."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from trading_desk.store.reports import (
    discover_reports,
    parse_report,
    reports_for_ticker,
)


def _make_report(out_dir: Path, name: str, body: str = "") -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / name
    p.write_text(body, encoding="utf-8")
    return p


class TestParseReport:
    def test_valid_filename(self, tmp_path: Path) -> None:
        p = _make_report(tmp_path, "TSM_2026-05-06.md", "FINAL TRADING DECISION: **Overweight**")
        meta = parse_report(p)
        assert meta is not None
        assert meta.ticker == "TSM"
        assert meta.trade_date == date(2026, 5, 6)
        assert meta.decision == "OVERWEIGHT"

    def test_extracts_buy(self, tmp_path: Path) -> None:
        p = _make_report(tmp_path, "NVDA_2026-05-06.md",
                         "## Recommendation\nBUY with strong conviction.")
        meta = parse_report(p)
        assert meta is not None
        assert meta.decision == "BUY"

    def test_no_decision_returns_none(self, tmp_path: Path) -> None:
        p = _make_report(tmp_path, "TSM_2026-05-06.md", "no clear conclusion")
        meta = parse_report(p)
        assert meta is not None
        assert meta.decision is None

    def test_invalid_filename_returns_none(self, tmp_path: Path) -> None:
        p = _make_report(tmp_path, "garbage.md", "")
        assert parse_report(p) is None

    def test_invalid_date_returns_none(self, tmp_path: Path) -> None:
        p = _make_report(tmp_path, "TSM_2026-13-99.md", "")
        assert parse_report(p) is None


class TestDiscoverReports:
    def test_sorted_newest_first(self, tmp_path: Path) -> None:
        out = tmp_path / "outputs"
        a = _make_report(out, "AAA_2026-05-01.md", "BUY")
        b = _make_report(out, "BBB_2026-05-02.md", "HOLD")
        # Touch B more recently
        import os
        import time

        time.sleep(0.05)
        os.utime(b, None)
        metas = discover_reports(out)
        assert [m.ticker for m in metas][:2] == ["BBB", "AAA"]

    def test_skips_non_md(self, tmp_path: Path) -> None:
        out = tmp_path / "outputs"
        out.mkdir()
        (out / "ignore.txt").write_text("nope", encoding="utf-8")
        _make_report(out, "AAPL_2026-05-06.md", "SELL")
        metas = discover_reports(out)
        assert len(metas) == 1
        assert metas[0].ticker == "AAPL"

    def test_empty_dir(self, tmp_path: Path) -> None:
        assert discover_reports(tmp_path / "missing") == []


class TestReportsForTicker:
    def test_filters_by_ticker(self, tmp_path: Path) -> None:
        out = tmp_path / "outputs"
        _make_report(out, "TSM_2026-05-06.md", "BUY")
        _make_report(out, "NVDA_2026-05-06.md", "HOLD")
        _make_report(out, "TSM_2026-04-01.md", "HOLD")
        metas = reports_for_ticker("tsm", out)
        assert len(metas) == 2
        assert all(m.ticker == "TSM" for m in metas)
