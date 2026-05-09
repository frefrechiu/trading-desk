"""Tests for runner-pane liveness signals.

After /octo:embrace iteration on "user can't tell if it's running":
- subprocess buffering fix (PYTHONUNBUFFERED=1)
- heartbeat timer ticks every 1s during a run
- per-agent ETA computation
- last-activity stall detection
"""

from __future__ import annotations

import os
from unittest.mock import patch, MagicMock

import pytest

pytest.importorskip("textual")

from textual.widgets import Static, ProgressBar

from trading_desk.app import TradingDeskApp
from trading_desk.widgets.runner_pane import (
    AGENT_ORDER,
    RunnerPane,
    TOTAL_AGENTS,
    _format_eta,
    _format_secs,
)


def _static_text(static: Static) -> str:
    """Read the current text content of a Static widget across Textual versions."""
    # Textual 8.x stores the content in `_renderable` (private). Fall back to
    # render() and string-cast for forward-compat.
    if hasattr(static, "_renderable"):
        return str(static._renderable)
    return str(static.render())


# ---------------------------------------------------------------------------
# Format helpers
# ---------------------------------------------------------------------------


class TestFormatSecs:
    def test_under_minute(self) -> None:
        assert _format_secs(7) == "7s"
        assert _format_secs(0) == "0s"

    def test_minutes(self) -> None:
        assert _format_secs(65) == "1m05s"
        assert _format_secs(3599) == "59m59s"

    def test_hours(self) -> None:
        assert _format_secs(3661) == "1h01m"

    def test_negative_clamped(self) -> None:
        assert _format_secs(-5) == "0s"


class TestFormatEta:
    def test_none_renders_dash(self) -> None:
        assert _format_eta(None) == "—"

    def test_zero_renders_dash(self) -> None:
        assert _format_eta(0) == "—"

    def test_positive(self) -> None:
        assert _format_eta(60) == "1m00s"


# ---------------------------------------------------------------------------
# Subprocess buffering fix
# ---------------------------------------------------------------------------


class TestSubprocessUnbuffered:
    def test_pythonunbuffered_in_env(self, monkeypatch) -> None:
        """Verify run_analysis sets PYTHONUNBUFFERED=1 in the spawn env.

        Without this, trading-cli's stdout would be block-buffered when
        connected to our pipe — the user sees nothing for ~minute.
        """
        from trading_desk.workers import runner

        captured: dict = {}

        class FakePopen:
            def __init__(self, args, **kwargs):
                captured.update(kwargs)
                self.pid = 12345
                self.stdout = MagicMock()
                self.stdout.readline = lambda: ""

            def poll(self):
                return 0

            def wait(self, timeout=None):
                return 0

            def communicate(self, input=None, timeout=None):
                return ("", "")

        # Stub out everything except env capture
        monkeypatch.setattr(runner.subprocess, "Popen", FakePopen)
        monkeypatch.setattr(runner, "_resolve_trading_cli", lambda: ["fake"])

        app = MagicMock()
        runner.run_analysis(
            app, ticker="TSM", trade_date="2026-05-07", depth="quick",
            is_cancelled=lambda: True,  # cancel immediately so the readline loop exits
        )
        assert "env" in captured
        assert captured["env"].get("PYTHONUNBUFFERED") == "1"
        assert captured["env"].get("PYTHONIOENCODING") == "utf-8"


# ---------------------------------------------------------------------------
# ETA estimation
# ---------------------------------------------------------------------------


class TestEtaEstimation:
    def test_no_completed_agents_returns_none(self) -> None:
        rp = RunnerPane()
        assert rp._estimate_eta_seconds(elapsed_s=10.0, completed=0) is None

    def test_uses_median_of_last_five_latencies(self) -> None:
        rp = RunnerPane()
        # Five latencies in ms: median (sorted middle) = 60000ms = 60s
        rp._completed_latencies_ms = [40_000, 50_000, 60_000, 70_000, 80_000]
        # 12-5 = 7 remaining. ETA = 60s * 7 = 420s.
        eta = rp._estimate_eta_seconds(elapsed_s=300.0, completed=5)
        assert eta is not None
        assert abs(eta - 420.0) < 0.001

    def test_outlier_dampened_by_median(self) -> None:
        rp = RunnerPane()
        # One huge outlier should NOT pull the ETA up because median ignores it.
        rp._completed_latencies_ms = [50_000, 50_000, 50_000, 50_000, 600_000]
        # Sorted: [50, 50, 50, 50, 600]. Median = 50s. ETA = 50 * 7 = 350s.
        eta = rp._estimate_eta_seconds(elapsed_s=900.0, completed=5)
        assert eta is not None
        assert abs(eta - 350.0) < 0.001

    def test_fallback_to_elapsed_when_no_latencies(self) -> None:
        rp = RunnerPane()
        # No latencies tracked but completed > 0 — fallback to wall-clock avg.
        # 100s for 2 agents = 50s/agent. 12-2 = 10 remaining. ETA = 500s.
        eta = rp._estimate_eta_seconds(elapsed_s=100.0, completed=2)
        assert eta is not None
        assert abs(eta - 500.0) < 0.001

    def test_uses_wallclock_when_below_min_latencies(self) -> None:
        """Per code-review fix: with fewer than MIN_LATENCIES_FOR_ETA samples
        the median is misleadingly precise; fall back to wall-clock avg."""
        rp = RunnerPane()
        # Only 2 latency samples — should NOT use median path.
        rp._completed_latencies_ms = [60_000, 60_000]
        # Wall-clock fallback: 100s elapsed / 2 completed = 50s × 10 remaining = 500s
        eta = rp._estimate_eta_seconds(elapsed_s=100.0, completed=2)
        assert eta is not None
        assert abs(eta - 500.0) < 0.001  # NOT 600 (median × remaining)

    def test_zero_remaining_returns_zero(self) -> None:
        rp = RunnerPane()
        rp._completed_latencies_ms = [60_000]
        eta = rp._estimate_eta_seconds(elapsed_s=720.0, completed=TOTAL_AGENTS)
        assert eta == 0.0


# ---------------------------------------------------------------------------
# Heartbeat lifecycle
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_heartbeat_starts_and_stops_around_run():
    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        runner = app.query_one(RunnerPane)
        assert runner._tick_timer is None  # idle

        runner.on_analysis_started("TSM", "2026-05-07", 12345)
        await pilot.pause()
        assert runner._tick_timer is not None  # running

        runner.on_analysis_finished("TSM", returncode=0)
        await pilot.pause()
        assert runner._tick_timer is None  # cleaned up


@pytest.mark.asyncio
async def test_live_status_updates_with_each_agent_event():
    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        runner = app.query_one(RunnerPane)
        runner.on_analysis_started("TSM", "2026-05-07", 1)
        await pilot.pause()
        live = app.query_one("#runner-livestatus", Static)
        text0 = _static_text(live)
        # Initial line should mention "agent 0/12" and an ETA placeholder.
        assert "agent 0/12" in text0
        assert "ETA —" in text0  # no completion yet
        # Add THREE events so the median-based ETA path activates (per the
        # MIN_LATENCIES_FOR_ETA threshold from the code-review fix).
        runner.on_agent_event("claude", "market_analyst", "ok", 60_000, 1000)
        runner.on_agent_event("claude", "news_analyst", "ok", 60_000, 1000)
        runner.on_agent_event("claude", "fundamentals_analyst", "ok", 60_000, 1000)
        await pilot.pause()
        text1 = _static_text(live)
        # After 3 completions, agent count and ETA must update.
        assert "agent 3/12" in text1
        # ETA: median 60s × 9 remaining = 540s = 9m00s
        assert "ETA 9m00s" in text1


@pytest.mark.asyncio
async def test_failed_handler_stops_heartbeat():
    """Per code-review fix: AnalysisFailed must stop the heartbeat timer
    and render a failure summary, not leak the timer forever."""
    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        runner = app.query_one(RunnerPane)
        runner.on_analysis_started("TSM", "2026-05-07", 1)
        await pilot.pause()
        assert runner._tick_timer is not None  # heartbeat running

        runner.on_analysis_failed("TSM", error="failed to spawn trading-cli: not found")
        await pilot.pause()
        # Heartbeat must have stopped
        assert runner._tick_timer is None
        # Live status shows the failure
        live = app.query_one("#runner-livestatus", Static)
        text = _static_text(live)
        assert "failed" in text.lower()
        assert "not found" in text
        # ProgressBar gets the failed CSS class
        bar = app.query_one("#runner-progress", ProgressBar)
        assert "failed" in bar.classes


@pytest.mark.asyncio
async def test_stall_class_added_after_threshold(monkeypatch):
    """If no event arrives within STALL_WARN_SECONDS, the live-status line
    flips to the 'stalled' CSS class as a yellow warning."""
    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        runner = app.query_one(RunnerPane)
        runner.on_analysis_started("TSM", "2026-05-07", 1)
        await pilot.pause()
        live = app.query_one("#runner-livestatus", Static)
        assert "stalled" not in live.classes

        # Pretend a long time passed without any activity by rewinding the
        # stored timestamps.
        import time as time_mod
        old_now = time_mod.monotonic()
        # Force last_activity_at to "long ago"
        runner._last_activity_at = old_now - (runner.STALL_WARN_SECONDS + 5)
        runner._refresh_live_status()
        await pilot.pause()
        assert "stalled" in live.classes

        # An event arrives — class clears.
        runner.on_agent_event("claude", "market_analyst", "ok", 60_000, 1000)
        await pilot.pause()
        assert "stalled" not in live.classes


@pytest.mark.asyncio
async def test_finish_clears_heartbeat_and_renders_summary():
    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        runner = app.query_one(RunnerPane)
        runner.on_analysis_started("TSM", "2026-05-07", 1)
        runner.on_agent_event("claude", "market_analyst", "ok", 60_000, 1000)
        runner.on_analysis_finished("TSM", returncode=0)
        await pilot.pause()

        live = app.query_one("#runner-livestatus", Static)
        text = _static_text(live)
        assert "finished OK" in text
        assert "1/12 agents completed" in text
        # Summary line should NOT have stalled or idle classes
        assert "stalled" not in live.classes


@pytest.mark.asyncio
async def test_first_row_marked_running_at_start():
    """User feedback: agent table sits all-pending until first JSONL record.
    Fix: mark next-pending row as 'running…' immediately on start."""
    from textual.widgets import DataTable

    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        runner = app.query_one(RunnerPane)
        runner.on_analysis_started("TSM", "2026-05-07", 1)
        await pilot.pause()

        table = app.query_one("#agent-table", DataTable)
        # The FIRST row in AGENT_ORDER should now show "running…", not "pending"
        first_agent = AGENT_ORDER[0]
        cell = table.get_cell(first_agent, "status")
        assert "running" in str(cell).lower()
        # Later rows still pending
        last_agent = AGENT_ORDER[-1]
        cell_last = table.get_cell(last_agent, "status")
        assert "pending" in str(cell_last).lower()


@pytest.mark.asyncio
async def test_running_indicator_advances_after_completion():
    """After agent X completes, the next not-completed agent should be marked
    running."""
    from textual.widgets import DataTable

    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        runner = app.query_one(RunnerPane)
        runner.on_analysis_started("TSM", "2026-05-07", 1)
        await pilot.pause()
        # Complete the first agent
        runner.on_agent_event("claude", AGENT_ORDER[0], "ok", 60_000, 1000)
        # Force a tick so _mark_next_pending_running runs
        runner._tick()
        await pilot.pause()

        table = app.query_one("#agent-table", DataTable)
        # First agent now "ok"; second should be "running"
        cell0 = table.get_cell(AGENT_ORDER[0], "status")
        assert "ok" in str(cell0).lower()
        cell1 = table.get_cell(AGENT_ORDER[1], "status")
        assert "running" in str(cell1).lower()


@pytest.mark.asyncio
async def test_running_advances_immediately_without_waiting_for_tick():
    """User feedback: 'it only show running in the market_analyst part'.
    After a completion, the next pending agent must light up IMMEDIATELY,
    without waiting for the 1-second heartbeat tick. Otherwise there's a
    one-second window where no row shows running and the user thinks the
    analysis stopped."""
    from textual.widgets import DataTable

    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        runner = app.query_one(RunnerPane)
        runner.on_analysis_started("TSM", "2026-05-07", 1)
        await pilot.pause()

        # Complete agent 0. Do NOT call _tick.
        runner.on_agent_event("claude", AGENT_ORDER[0], "ok", 60_000, 1000)
        await pilot.pause()  # process the message but no tick

        table = app.query_one("#agent-table", DataTable)
        # The NEXT agent should already be marked running (no tick needed).
        cell1 = table.get_cell(AGENT_ORDER[1], "status")
        assert "running" in str(cell1).lower(), (
            f"After agent 0 completion, AGENT_ORDER[1] ({AGENT_ORDER[1]}) "
            f"should be running but got {cell1!r}. "
            "The fix calls _mark_next_pending_running() from on_agent_event "
            "so the indicator advances within the same UI frame."
        )


@pytest.mark.asyncio
async def test_cli_column_prepopulated_from_mapping():
    """User feedback: 'the cli statuss latency output model dont show'.
    The CLI column should be populated from the configured mapping at
    start, not left as '—' until each agent's first event arrives."""
    from textual.widgets import DataTable

    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        runner = app.query_one(RunnerPane)
        runner.set_cli_mapping(
            {
                "market_analyst": "codex",
                "fundamentals_analyst": "claude",
                "news_analyst": "gemini",
                # Intentionally leave others unset to verify graceful fallback
            }
        )
        runner.on_analysis_started("TSM", "2026-05-07", 1)
        await pilot.pause()

        table = app.query_one("#agent-table", DataTable)
        assert "codex" in str(table.get_cell("market_analyst", "cli")).lower()
        assert "claude" in str(table.get_cell("fundamentals_analyst", "cli")).lower()
        assert "gemini" in str(table.get_cell("news_analyst", "cli")).lower()
        # Unmapped agents still show "—"
        unmapped = str(table.get_cell("portfolio_manager", "cli"))
        assert unmapped.strip() in {"—", "-"}


@pytest.mark.asyncio
async def test_cli_mapping_setter_isolates_from_caller_dict():
    """Defensive: set_cli_mapping should COPY the dict so the caller mutating
    it later doesn't accidentally change what the runner sees."""
    runner = RunnerPane()
    src = {"market_analyst": "codex"}
    runner.set_cli_mapping(src)
    src["market_analyst"] = "claude"  # caller mutates after setting
    assert runner._cli_mapping["market_analyst"] == "codex"


@pytest.mark.asyncio
async def test_set_cli_mapping_with_none_clears_safely():
    runner = RunnerPane()
    runner.set_cli_mapping({"market_analyst": "codex"})
    assert runner._cli_mapping == {"market_analyst": "codex"}
    runner.set_cli_mapping(None)  # type: ignore[arg-type]
    assert runner._cli_mapping == {}


@pytest.mark.asyncio
async def test_runner_line_counts_as_activity():
    """Even non-AgentEvent stdout lines bump last_activity, so the stall
    warning doesn't fire while trading-cli is just printing chatty output."""
    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        runner = app.query_one(RunnerPane)
        runner.on_analysis_started("TSM", "2026-05-07", 1)
        await pilot.pause()
        # Force "stalled" by rewinding
        import time as time_mod
        runner._last_activity_at = time_mod.monotonic() - (runner.STALL_WARN_SECONDS + 5)
        runner.on_runner_line("[trading-cli] dispatching agent 1/12...")
        await pilot.pause()
        # Activity bumped → not stalled
        assert (time_mod.monotonic() - runner._last_activity_at) < 1.0
