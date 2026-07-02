"""Tests for the Click entrypoint commands."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from trading_cli.main import cli


class TestValidate:
    def test_bad_ticker(self) -> None:
        runner = CliRunner()
        result = runner.invoke(cli, ["analyze", "TOOLONG_TICKER!", "--date", "2026-05-06"])
        assert result.exit_code != 0
        assert "ticker" in result.output.lower()

    def test_bad_date(self) -> None:
        runner = CliRunner()
        result = runner.invoke(cli, ["analyze", "TSM", "--date", "not-a-date"])
        assert result.exit_code != 0
        assert "yyyy-mm-dd" in result.output.lower() or "date" in result.output.lower()

    def test_invalid_depth(self) -> None:
        runner = CliRunner()
        result = runner.invoke(
            cli, ["analyze", "TSM", "--date", "2026-05-06", "--depth", "ultra"]
        )
        assert result.exit_code != 0

    @pytest.mark.parametrize(
        "ticker",
        [
            # Every example named in _validate_ticker's BadParameter message
            # must actually pass — drift here is the C1 review finding.
            "TSM", "NVDA", "BRK.A", "2330.TW",
            # Hong Kong digit-leading tickers (Tencent etc.).
            "0700.HK",
            # Lowercase input is normalized to uppercase in the return value.
            "tsm",
        ],
    )
    def test_validator_accepts_documented_examples(self, ticker: str) -> None:
        from trading_cli.main import _validate_ticker
        assert _validate_ticker(None, None, ticker) == ticker.upper()  # type: ignore[arg-type]

    @pytest.mark.parametrize(
        "ticker",
        [
            "1",              # single char — must reject after N3 ({1,9})
            "T",              # single letter — same
            "",               # empty
            "@TSM",           # special-char prefix
            "TSM!",           # special-char suffix
            "TOOLONGTICKER",  # 13 chars > max 10
            "T S M",          # whitespace
        ],
    )
    def test_ticker_regex_rejects_invalid(self, ticker: str) -> None:
        # Review finding N4: pin rejection boundaries so an accidental future
        # widening of _TICKER_RE is caught immediately.
        from trading_cli.main import _TICKER_RE
        assert _TICKER_RE.match(ticker) is None, f"{ticker!r} should be rejected"


class TestConfigShow:
    def test_emits_json(self) -> None:
        runner = CliRunner()
        result = runner.invoke(cli, ["config", "show"])
        assert result.exit_code == 0
        assert "agent_cli_mapping" in result.output
        assert "llm_provider" in result.output


class TestDoctor:
    def test_runs_and_prints_table(self) -> None:
        runner = CliRunner()
        with patch("trading_cli.main.run_doctor") as mock_run:
            from trading_cli.doctor import CheckRow, HealthResult
            mock_run.return_value = (
                [CheckRow("claude", HealthResult.OK, "/path/claude")],
                [CheckRow("logs", HealthResult.OK, "writable")],
            )
            result = runner.invoke(cli, ["doctor"])
        assert result.exit_code == 0
        assert "claude" in result.output


class TestAnalyzeWithFakeGraph:
    def test_writes_report_with_disclaimer_and_validation_banner(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        runner = CliRunner()
        from trading_cli.disclaimer import DISCLAIMER_TEXT

        # Stub _run_graph to avoid yfinance/network — return a fake state
        def fake_run_graph(config, ticker, trade_date, progress, ctx):
            from trading_cli.reporting import AgentSection
            ctx.add(AgentSection(title="Fundamentals", cli="claude",
                                  content="TSM strong revenue."))
            return (
                {"final_trade_decision": f"HOLD — moderate confidence on {ticker}.",
                 "fundamentals_report": "TSM strong revenue.",
                 "trader_investment_plan": "stand pat"},
                None,
            )

        monkeypatch.setattr("trading_cli.main._run_graph", fake_run_graph)
        # Preflight is on by default; stub it so no real provider CLI runs.
        from trading_cli.doctor import CheckRow, HealthResult
        monkeypatch.setattr(
            "trading_cli.main.run_canary",
            lambda names, timeout_s=60.0: [
                CheckRow(n, HealthResult.OK, "stub") for n in sorted(set(names))
            ],
        )
        out = tmp_path / "report.md"
        result = runner.invoke(
            cli,
            ["analyze", "TSM", "--date", "2026-05-06", "--depth", "quick",
             "--output", str(out)],
        )
        assert result.exit_code == 0, result.output
        assert out.exists()
        body = out.read_text(encoding="utf-8")
        assert "TSM" in body
        assert DISCLAIMER_TEXT in body
        assert "HOLD" in body
