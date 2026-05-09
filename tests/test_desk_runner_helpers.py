"""Unit tests for runner helpers that DON'T spawn real subprocesses.

The actual ``run_analysis`` orchestration is integration code and is exercised
by the app smoke tests; these tests cover the pure-function helpers.
"""

from __future__ import annotations

import sys
from datetime import date

import pytest

from trading_desk.workers.runner import (
    _resolve_trading_cli,
    _windows_creationflags,
    parse_decision_from_state,
    today_iso,
)


class TestResolveTradingCli:
    def test_uses_which_when_available(self, monkeypatch) -> None:
        monkeypatch.setattr("trading_desk.workers.runner.shutil.which",
                            lambda name: "/fake/trading-cli")
        assert _resolve_trading_cli() == ["/fake/trading-cli"]

    def test_falls_back_to_python_dash_m(self, monkeypatch) -> None:
        monkeypatch.setattr("trading_desk.workers.runner.shutil.which", lambda name: None)
        result = _resolve_trading_cli()
        assert result[0] == sys.executable
        # `-u` ensures the child Python interpreter is unbuffered from startup
        # so its stdout reaches our pipe immediately (no 8KB block buffer).
        assert result[1:] == ["-u", "-m", "trading_cli.main"]


class TestWindowsCreationflags:
    def test_zero_on_non_win32(self, monkeypatch) -> None:
        monkeypatch.setattr("trading_desk.workers.runner.sys.platform", "linux")
        assert _windows_creationflags() == 0

    def test_nonzero_on_win32(self, monkeypatch) -> None:
        if sys.platform != "win32":
            pytest.skip("Windows-specific")
        flags = _windows_creationflags()
        # Should include CREATE_NO_WINDOW (0x08000000) when on win32
        import subprocess
        assert flags & getattr(subprocess, "CREATE_NO_WINDOW", 0)


class TestParseDecisionFromState:
    def test_zero_is_ok(self) -> None:
        assert parse_decision_from_state(0) == "OK"

    def test_one_is_partial(self) -> None:
        assert parse_decision_from_state(1) == "PARTIAL"

    def test_two_is_failed(self) -> None:
        assert parse_decision_from_state(2) == "FAILED"

    def test_unknown_returncode_is_none(self) -> None:
        assert parse_decision_from_state(99) is None
        assert parse_decision_from_state(-1) is None


class TestTodayIso:
    def test_format(self) -> None:
        result = today_iso()
        # Roundtrip parse to verify it's a valid YYYY-MM-DD
        parsed = date.fromisoformat(result)
        assert parsed == date.today()
        assert len(result) == 10
