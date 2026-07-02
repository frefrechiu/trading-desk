"""End-to-end: graph state → stripped sections + tearsheet rows (spec §5.2)."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from trading_cli.doctor import CheckRow, HealthResult
from trading_cli.exporters.models import RunResult
from trading_cli.main import _apply_final_state, cli
from trading_cli.reporting import ReportContext


def _full_state(ticker: str) -> dict:
    return {
        "market_report": "Uptrend on volume.\n\nSTANCE: Bullish\nTLDR: Golden cross held.",
        "fundamentals_report": "Margins inflect.\n\nSTANCE: Bullish\nTLDR: FCF turned positive.",
        "news_report": "Mixed reads.\n\nSTANCE: Neutral\nTLDR: HBM wins offset export noise.",
        "sentiment_report": "Buzz elevated.\n\nSTANCE: Neutral\nTLDR: Mentions up, tone even.",
        "investment_debate_state": {
            "history": ("Bull spoke.\nSTANCE: Bullish\nTLDR: Early cycle.\n"
                        "Bear spoke.\nSTANCE: Bearish\nTLDR: Peak priced in."),
            "bull_history": "Bull case.\n\nSTANCE: Bullish\nTLDR: AI memory supercycle is early.",
            "bear_history": "Bear case.\n\nSTANCE: Bearish\nTLDR: Cycle peak already priced in.",
            "current_response": "",
            "judge_decision": "",
        },
        "investment_plan": ("**Recommendation**: Buy\n\n**Rationale**: Bull case "
                            "better evidenced. Extra detail here.\n\n"
                            "**Strategic Actions**: Stage entries."),
        "trader_investment_plan": ("**Action**: Buy\n\n**Reasoning**: Enter in "
                                   "three tranches on pullbacks.\n\n"
                                   "FINAL TRANSACTION PROPOSAL: **BUY**"),
        "risk_debate_state": {
            "history": "Risk debate.\nSTANCE: Add\nTLDR: Momentum supports size-up.",
            "aggressive_history": "Push size.\n\nSTANCE: Add\nTLDR: Momentum supports sizing up.",
            "conservative_history": "Cap it.\n\nSTANCE: Trim\nTLDR: Cap at 4 percent and hedge earnings.",
            "neutral_history": "Balance.\n\nSTANCE: Hold\nTLDR: Balanced sizing appropriate.",
            "judge_decision": "",
        },
        "final_trade_decision": (
            "**Rating**: Buy\n\n**Executive Summary**: Enter staged over 4-6 "
            "weeks; cap at 4%.\n\n**Investment Thesis**: HBM demand.\n\n"
            f"**Conviction**: 7/10\n\nBUY {ticker}"
        ),
    }


class TestApplyFinalState:
    def test_sections_stripped_and_texts_captured(self) -> None:
        ctx = ReportContext(ticker="MU", trade_date="2026-07-02",
                            cli_mapping={"market_analyst": "codex"})
        config = {"agent_cli_mapping": {"market_analyst": "codex"}}
        _apply_final_state(ctx, _full_state("MU"), config)

        market = next(s for s in ctx.sections if s.title == "Market analysis")
        assert "STANCE:" not in market.content
        assert "Uptrend on volume." in market.content
        debate = next(s for s in ctx.sections if s.title == "Bull vs. bear debate")
        assert "STANCE:" not in debate.content
        assert ctx.agent_texts["bull_researcher"].endswith(
            "TLDR: AI memory supercycle is early.")
        assert ctx.agent_texts["research_manager"].startswith("**Recommendation**")
        assert len(ctx.agent_texts) == 12


@pytest.fixture
def workdir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _read_result(workdir: Path) -> RunResult:
    files = list((workdir / "outputs").glob("*/result.json"))
    assert len(files) == 1
    return RunResult.model_validate_json(files[0].read_text(encoding="utf-8"))


class TestTearsheetEndToEnd:
    def test_result_json_carries_tearsheet_rows(self, workdir: Path) -> None:
        def graph_with_state(config, ticker, trade_date, progress, ctx):
            state = _full_state(ticker)
            _apply_final_state(ctx, state, config)  # exercise the real translation
            return (state, None)

        runner = CliRunner()
        with patch("trading_cli.main._run_graph", graph_with_state), \
             patch("trading_cli.main.run_canary",
                   lambda names, timeout_s=60.0: [
                       CheckRow(n, HealthResult.OK, "stub")
                       for n in sorted(set(names))]):
            result = runner.invoke(cli, ["analyze", "MU", "--date", "2026-07-02"])
        assert result.exit_code == 0, result.output

        parsed = _read_result(workdir)
        rows = {r.name: r for r in parsed.tearsheet}
        assert len(parsed.tearsheet) == 12
        assert rows["Market analyst"].stance == "Bullish"
        assert rows["Market analyst"].tldr == "Golden cross held."
        assert rows["Bear researcher"].stance == "Bearish"
        assert rows["Conservative risk"].stance == "Bearish"  # Trim alias
        assert rows["Research manager"].stance == "Bullish"   # from Recommendation
        assert rows["Portfolio manager"].stance == "Bullish"  # from Rating
        assert parsed.decision.rating == "BUY"

        md_files = list((workdir / "reports").glob("MU_*.md"))
        body = md_files[0].read_text(encoding="utf-8")
        assert "STANCE:" not in body  # stripped from every section
