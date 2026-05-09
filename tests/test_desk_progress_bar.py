"""Regression tests for the runner-pane progress bar.

The progress bar advances 0/12 → 12/12 as each known agent emits an
AgentEvent. Unknown agents do not advance it. Duplicates are deduped.
A new analysis resets to 0.
"""

from __future__ import annotations

import pytest

pytest.importorskip("textual")

from textual.widgets import ProgressBar

from trading_desk.app import TradingDeskApp
from trading_desk.widgets.runner_pane import AGENT_ORDER, TOTAL_AGENTS, RunnerPane


@pytest.mark.asyncio
async def test_progress_starts_at_zero():
    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        bar = app.query_one("#runner-progress", ProgressBar)
        assert bar.total == TOTAL_AGENTS
        assert bar.progress == 0


@pytest.mark.asyncio
async def test_progress_advances_with_each_known_agent():
    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        runner = app.query_one(RunnerPane)
        runner.on_analysis_started("TSM", "2026-05-06", 12345)
        await pilot.pause()
        bar = app.query_one("#runner-progress", ProgressBar)
        assert bar.progress == 0

        # Two known agents → progress = 2
        runner.on_agent_event("claude", "market_analyst", "ok", 1000, 100)
        runner.on_agent_event("claude", "news_analyst", "ok", 900, 90)
        await pilot.pause()
        assert bar.progress == 2
        assert bar.total == TOTAL_AGENTS


@pytest.mark.asyncio
async def test_progress_dedupes_repeated_agent():
    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        runner = app.query_one(RunnerPane)
        runner.on_analysis_started("TSM", "2026-05-06", 12345)
        await pilot.pause()
        bar = app.query_one("#runner-progress", ProgressBar)

        # Same agent emits twice (e.g. retry): progress stays at 1
        runner.on_agent_event("claude", "market_analyst", "ok", 1000, 100)
        runner.on_agent_event("claude", "market_analyst", "ok", 1100, 110)
        await pilot.pause()
        assert bar.progress == 1


@pytest.mark.asyncio
async def test_progress_unknown_agent_does_not_advance():
    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        runner = app.query_one(RunnerPane)
        runner.on_analysis_started("TSM", "2026-05-06", 12345)
        await pilot.pause()
        bar = app.query_one("#runner-progress", ProgressBar)

        runner.on_agent_event("claude", "definitely_not_a_real_agent", "ok", 1000, 100)
        await pilot.pause()
        assert bar.progress == 0


@pytest.mark.asyncio
async def test_progress_resets_on_new_analysis():
    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        runner = app.query_one(RunnerPane)
        runner.on_analysis_started("TSM", "2026-05-06", 1)
        for agent in AGENT_ORDER[:5]:
            runner.on_agent_event("claude", agent, "ok", 1000, 100)
        await pilot.pause()
        bar = app.query_one("#runner-progress", ProgressBar)
        assert bar.progress == 5

        # New analysis — should reset
        runner.on_analysis_started("NVDA", "2026-05-06", 2)
        await pilot.pause()
        assert bar.progress == 0


@pytest.mark.asyncio
async def test_progress_caps_at_total():
    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        runner = app.query_one(RunnerPane)
        runner.on_analysis_started("TSM", "2026-05-06", 1)
        for agent in AGENT_ORDER:
            runner.on_agent_event("claude", agent, "ok", 1000, 100)
        # An additional event for the same agents — progress should not exceed TOTAL_AGENTS
        runner.on_agent_event("claude", AGENT_ORDER[0], "ok", 1000, 100)
        await pilot.pause()
        bar = app.query_one("#runner-progress", ProgressBar)
        assert bar.progress == TOTAL_AGENTS
        assert bar.percentage == 1.0


@pytest.mark.asyncio
async def test_progress_force_fills_on_clean_finish():
    """On exit code 0, the bar fills to 12/12 even if not all agents emitted —
    upstream conditional logic may skip nodes (e.g., debate rounds=0)."""
    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        runner = app.query_one(RunnerPane)
        runner.on_analysis_started("TSM", "2026-05-06", 1)
        runner.on_agent_event("claude", "market_analyst", "ok", 1000, 100)
        await pilot.pause()
        bar = app.query_one("#runner-progress", ProgressBar)
        assert bar.progress == 1

        runner.on_analysis_finished("TSM", returncode=0)
        await pilot.pause()
        assert bar.progress == TOTAL_AGENTS


@pytest.mark.asyncio
async def test_progress_marks_partial_on_rc_one():
    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        runner = app.query_one(RunnerPane)
        runner.on_analysis_started("TSM", "2026-05-06", 1)
        runner.on_agent_event("claude", "market_analyst", "ok", 1000, 100)
        runner.on_analysis_finished("TSM", returncode=1)
        await pilot.pause()
        bar = app.query_one("#runner-progress", ProgressBar)
        # Bar stays at 1 (does not force-fill on partial)
        assert bar.progress == 1
        assert "partial" in bar.classes


@pytest.mark.asyncio
async def test_progress_marks_failed_on_rc_two():
    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        runner = app.query_one(RunnerPane)
        runner.on_analysis_started("TSM", "2026-05-06", 1)
        runner.on_analysis_finished("TSM", returncode=2)
        await pilot.pause()
        bar = app.query_one("#runner-progress", ProgressBar)
        assert "failed" in bar.classes


@pytest.mark.asyncio
async def test_progress_clears_classes_on_new_run_after_failure():
    """Per code-review fix: starting a new run after a partial/failed
    finish must clear the semantic CSS classes."""
    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        runner = app.query_one(RunnerPane)

        # Run 1: ends partial → adds 'partial' class
        runner.on_analysis_started("TSM", "2026-05-06", 1)
        runner.on_analysis_finished("TSM", returncode=1)
        await pilot.pause()
        bar = app.query_one("#runner-progress", ProgressBar)
        assert "partial" in bar.classes

        # Run 2 starts → semantic class must be removed
        runner.on_analysis_started("NVDA", "2026-05-06", 2)
        await pilot.pause()
        assert "partial" not in bar.classes
        assert "failed" not in bar.classes
        assert bar.progress == 0

        # And the same on a failed run
        runner.on_analysis_finished("NVDA", returncode=2)
        await pilot.pause()
        assert "failed" in bar.classes
        runner.on_analysis_started("AAPL", "2026-05-06", 3)
        await pilot.pause()
        assert "failed" not in bar.classes


@pytest.mark.asyncio
async def test_stale_agent_event_from_prior_run_is_dropped():
    """Per code-review fix: AgentEvents tagged with the prior run's PID
    must not advance the new run's progress counter."""
    from trading_desk.messages import AgentEvent

    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        # Simulate run 1 with pid=111, advance progress to 3
        app._current_pid = 111
        for agent in ["market_analyst", "news_analyst", "fundamentals_analyst"]:
            app.post_message(
                AgentEvent(
                    cli="claude", agent=agent, status="ok",
                    latency_ms=1000, output_len=100, pid=111,
                )
            )
        await pilot.pause()
        bar = app.query_one("#runner-progress", ProgressBar)
        assert bar.progress == 3

        # Simulate run 2 starting: clear pid + reset
        runner = app.query_one(RunnerPane)
        runner.on_analysis_started("NVDA", "2026-05-06", 222)
        app._current_pid = 222
        await pilot.pause()
        assert bar.progress == 0

        # A LATE event from run 1 (still pid=111) — must be dropped
        app.post_message(
            AgentEvent(
                cli="claude", agent="bull_researcher", status="ok",
                latency_ms=1000, output_len=100, pid=111,
            )
        )
        await pilot.pause()
        assert bar.progress == 0  # stale event ignored

        # A correct event for run 2 — must register
        app.post_message(
            AgentEvent(
                cli="claude", agent="bull_researcher", status="ok",
                latency_ms=1000, output_len=100, pid=222,
            )
        )
        await pilot.pause()
        assert bar.progress == 1
