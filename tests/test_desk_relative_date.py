"""Tests for the relative-date helper used in the watchlist pane."""

from __future__ import annotations

from datetime import date

from trading_desk.widgets.watchlist_pane import _relative_date


class TestRelativeDate:
    def test_today(self) -> None:
        d = date(2026, 5, 7)
        assert _relative_date(d, today=d) == "today"

    def test_one_day(self) -> None:
        today = date(2026, 5, 7)
        assert _relative_date(date(2026, 5, 6), today) == "1d ago"

    def test_under_two_weeks(self) -> None:
        today = date(2026, 5, 7)
        assert _relative_date(date(2026, 5, 1), today) == "6d ago"
        assert _relative_date(date(2026, 4, 25), today) == "12d ago"

    def test_under_ten_weeks(self) -> None:
        today = date(2026, 5, 7)
        # 21 days ago = 3 weeks
        assert _relative_date(date(2026, 4, 16), today) == "3w ago"

    def test_under_year(self) -> None:
        today = date(2026, 5, 7)
        # ~3 months ago
        assert _relative_date(date(2026, 2, 7), today) == "2mo ago"

    def test_over_year(self) -> None:
        today = date(2026, 5, 7)
        old = date(2024, 1, 15)
        assert _relative_date(old, today) == "2024-01-15"
