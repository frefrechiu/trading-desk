"""Tests for runner-pane runtime metadata display.

Per the user spec: the agent table must show real CLI / Status / Latency
/ Output / Model values for each agent — pending, running, completed,
failed, abstained, blocked. No more "—" placeholder when metadata exists.
"""

from __future__ import annotations

import pytest

pytest.importorskip("textual")

from textual.widgets import DataTable

from trading_desk.app import TradingDeskApp
from trading_desk.widgets.runner_pane import (
    RunnerPane,
    format_latency,
    summarize_agent_output,
)


# ---------------------------------------------------------------------------
# format_latency helper
# ---------------------------------------------------------------------------


class TestFormatLatency:
    def test_none_returns_dash(self):
        assert format_latency(None) == "—"

    def test_zero_returns_dash(self):
        assert format_latency(0) == "—"

    def test_negative_returns_dash(self):
        assert format_latency(-5) == "—"

    def test_subsecond(self):
        assert format_latency(0.5) == "0.5s"

    def test_under_minute(self):
        assert format_latency(3.2) == "3.2s"
        assert format_latency(18.5) == "18.5s"

    def test_one_minute_plus(self):
        assert format_latency(64) == "1m04s"
        assert format_latency(125.5) == "2m05s"

    def test_hours(self):
        assert format_latency(3661) == "1h01m"


# ---------------------------------------------------------------------------
# summarize_agent_output
# ---------------------------------------------------------------------------


class TestSummarizeAgentOutput:
    def test_status_ok_with_output_len(self):
        assert summarize_agent_output("ok", output_len=500) == "ok (500 chars)"

    def test_status_ok_thousands(self):
        # 5,436 → 5.4k chars
        assert summarize_agent_output("ok", output_len=5436) == "ok (5.4k chars)"

    def test_status_ok_no_len(self):
        assert summarize_agent_output("ok", output_len=0) == "ok"
        assert summarize_agent_output("ok", output_len=None) == "ok"

    def test_status_auth_error(self):
        assert summarize_agent_output("auth_error") == "error: auth failed"

    def test_status_rate_limited(self):
        assert summarize_agent_output("rate_limited") == "error: rate limited"

    def test_status_timeout(self):
        assert summarize_agent_output("timeout") == "error: timed out"

    def test_status_empty(self):
        assert summarize_agent_output("empty") == "error: empty output"

    def test_status_exit_error_with_stderr(self):
        out = summarize_agent_output("exit_error", stderr_tail="Connection refused")
        assert out.startswith("error:")
        assert "Connection refused" in out

    def test_status_exit_error_no_stderr(self):
        assert summarize_agent_output("exit_error") == "error: exit nonzero"

    def test_explicit_error_overrides_ok(self):
        out = summarize_agent_output("ok", error="something blew up")
        assert out.startswith("error:")
        assert "something blew up" in out

    def test_excerpt_detects_abstention(self):
        excerpt = (
            "Bull Analyst: ABSTAIN\n"
            "Status: DATA UNAVAILABLE — analyst abstains.\n"
            "Reason: insufficient data."
        )
        assert summarize_agent_output("ok", output_len=200, output_excerpt=excerpt) == "abstained"

    def test_excerpt_detects_scaffolding(self):
        excerpt = "I'm ready. What would you like me to work on?"
        assert summarize_agent_output("ok", output_len=200, output_excerpt=excerpt) == "scaffolding"

    def test_clean_excerpt_returns_ok(self):
        excerpt = "TSM Q2 2026 revenue $24.5B up 18% YoY. Strong fundamentals."
        result = summarize_agent_output("ok", output_len=200, output_excerpt=excerpt)
        assert result.startswith("ok")


# ---------------------------------------------------------------------------
# Runner pane — table cell content end-to-end
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_table_shows_cli_at_start_when_mapping_set():
    """Per spec #3: pending agent shows CLI/model if configured."""
    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        runner = app.query_one(RunnerPane)
        runner.set_cli_mapping({
            "market_analyst": "codex",
            "fundamentals_analyst": "claude",
            "news_analyst": "gemini",
        })
        runner.on_analysis_started("TSM", "2026-05-07", 1)
        await pilot.pause()
        table = app.query_one("#agent-table", DataTable)
        # CLI column populated from mapping
        assert "codex" in str(table.get_cell("market_analyst", "cli")).lower()
        assert "claude" in str(table.get_cell("fundamentals_analyst", "cli")).lower()
        assert "gemini" in str(table.get_cell("news_analyst", "cli")).lower()


@pytest.mark.asyncio
async def test_table_shows_completed_metadata():
    """Per spec #4: completed agent shows latency, output summary, model."""
    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        runner = app.query_one(RunnerPane)
        runner.on_analysis_started("TSM", "2026-05-07", 1)
        runner.on_agent_event(
            cli="claude", agent="market_analyst", status="ok",
            latency_ms=12_400, output_len=5436, model="claude-opus-4-7",
            output_excerpt="TSM Q2 2026 revenue $24.5B up 18% YoY. Strong fundamentals.",
        )
        await pilot.pause()
        table = app.query_one("#agent-table", DataTable)
        # Latency formatted
        assert "12.4s" in str(table.get_cell("market_analyst", "latency"))
        # Output summary "ok"
        assert "ok" in str(table.get_cell("market_analyst", "output")).lower()
        # Model populated
        assert "claude-opus-4-7" in str(table.get_cell("market_analyst", "model"))


@pytest.mark.asyncio
async def test_table_shows_abstained_in_output():
    """Per spec: abstention appears as 'abstained' in Output column."""
    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        runner = app.query_one(RunnerPane)
        runner.on_analysis_started("TSM", "2026-05-07", 1)
        runner.on_agent_event(
            cli="claude", agent="bull_researcher", status="ok",
            latency_ms=8_000, output_len=200,
            output_excerpt=(
                "Bull Analyst: ABSTAIN\nStatus: DATA UNAVAILABLE — analyst abstains.\n"
                "Reason: insufficient data."
            ),
        )
        await pilot.pause()
        table = app.query_one("#agent-table", DataTable)
        cell = str(table.get_cell("bull_researcher", "output"))
        assert "abstained" in cell.lower()


@pytest.mark.asyncio
async def test_table_shows_scaffolding_in_output():
    """Per spec: scaffolding detection appears as 'scaffolding' in Output."""
    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        runner = app.query_one(RunnerPane)
        runner.on_analysis_started("TSM", "2026-05-07", 1)
        runner.on_agent_event(
            cli="claude", agent="market_analyst", status="ok",
            latency_ms=3_100, output_len=120,
            output_excerpt="I'm ready. What would you like me to work on?",
        )
        await pilot.pause()
        table = app.query_one("#agent-table", DataTable)
        cell = str(table.get_cell("market_analyst", "output"))
        assert "scaffolding" in cell.lower()


@pytest.mark.asyncio
async def test_table_shows_auth_failed_in_output():
    """Per spec: failed agent shows short error in Output."""
    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        runner = app.query_one(RunnerPane)
        runner.on_analysis_started("TSM", "2026-05-07", 1)
        runner.on_agent_event(
            cli="gemini", agent="news_analyst", status="auth_error",
            latency_ms=3_100, output_len=0,
        )
        await pilot.pause()
        table = app.query_one("#agent-table", DataTable)
        cell = str(table.get_cell("news_analyst", "output"))
        assert "auth" in cell.lower()


@pytest.mark.asyncio
async def test_model_falls_back_to_cli_when_unset():
    """Per spec: model name if available, or CLI/provider name as fallback."""
    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        runner = app.query_one(RunnerPane)
        runner.on_analysis_started("TSM", "2026-05-07", 1)
        runner.on_agent_event(
            cli="codex", agent="market_analyst", status="ok",
            latency_ms=5_000, output_len=1000, model=None,
        )
        await pilot.pause()
        table = app.query_one("#agent-table", DataTable)
        # Model column shows the CLI name as fallback
        assert "codex" in str(table.get_cell("market_analyst", "model")).lower()


@pytest.mark.asyncio
async def test_table_no_dashes_after_completion():
    """Per spec #11: TUI table does not show '—' when metadata exists."""
    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        runner = app.query_one(RunnerPane)
        runner.set_cli_mapping({"market_analyst": "codex"})
        runner.on_analysis_started("TSM", "2026-05-07", 1)
        runner.on_agent_event(
            cli="codex", agent="market_analyst", status="ok",
            latency_ms=5_000, output_len=2000, model="gpt-5.4",
            output_excerpt="TSM revenue strong.",
        )
        await pilot.pause()
        table = app.query_one("#agent-table", DataTable)
        # None of the cells for this agent should be a bare "—"
        for col in ("cli", "status", "latency", "output", "model"):
            value = str(table.get_cell("market_analyst", col)).strip()
            assert value != "—", f"column {col!r} still shows em-dash"
