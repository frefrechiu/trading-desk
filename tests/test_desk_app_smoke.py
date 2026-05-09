"""Headless smoke tests for the Textual app — boot, navigate, quit."""

from __future__ import annotations

import pytest

pytest.importorskip("textual")

from trading_desk.app import TradingDeskApp


@pytest.mark.asyncio
async def test_app_boots_and_quits():
    app = TradingDeskApp()
    async with app.run_test() as pilot:
        # Tab navigation should be available.
        await pilot.pause()
        # Press '?' for help (just exercises the action).
        await pilot.press("?")
        await pilot.pause()
        # Press 'q' to quit (action_quit is bound).
        await pilot.press("q")
    assert True  # If we got here, no crash on boot/quit.


@pytest.mark.asyncio
async def test_app_can_open_add_ticker_screen():
    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("a")  # Open AddTickerScreen
        await pilot.pause()
        await pilot.press("escape")  # Cancel
        await pilot.pause()


@pytest.mark.asyncio
async def test_app_run_with_empty_watchlist_warns(tmp_path, monkeypatch):
    # Isolate the watchlist to a tmp file. Without this, the user's real
    # %LOCALAPPDATA%/trading-desk/watchlist.json (which may contain real
    # tickers from prior usage) leaks into the test and the empty-watchlist
    # branch is never exercised — instead 'r' kicks off a real analysis and
    # the test crashes downstream. Mirrors test_x_alias_for_remove_ticker.
    import trading_desk.paths as paths_mod
    import trading_desk.store.watchlist as wl_mod

    wl = tmp_path / "wl.json"
    # Patch BOTH the module-level definition AND the import site, since
    # watchlist.py does `from trading_desk.paths import watchlist_path`
    # which binds the symbol at import time.
    monkeypatch.setattr(paths_mod, "watchlist_path", lambda: wl)
    monkeypatch.setattr(wl_mod, "watchlist_path", lambda: wl)

    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        # 'r' tries to run analysis — should warn (not crash) on empty watchlist.
        await pilot.press("r")
        await pilot.pause()


@pytest.mark.asyncio
async def test_enter_on_watchlist_row_opens_report(tmp_path, monkeypatch):
    """Regression: DataTable's built-in Enter handler used to shadow the
    WatchlistPane's Enter binding, so pressing Enter on a row did nothing
    visible. The fix routes through DataTable.RowSelected. This test
    verifies that flow."""
    # Isolate watchlist + outputs to tmp.
    import trading_desk.paths as paths_mod
    import trading_desk.store.watchlist as wl_mod

    wl = tmp_path / "wl.json"
    # Patch BOTH the module-level definition AND the import site, since
    # `watchlist.py` does `from trading_desk.paths import watchlist_path`
    # which binds the symbol at import time.
    monkeypatch.setattr(paths_mod, "watchlist_path", lambda: wl)
    monkeypatch.setattr(wl_mod, "watchlist_path", lambda: wl)
    out_dir = tmp_path / "outputs"
    out_dir.mkdir()
    # Pre-place a TSM report so on_ticker_selected has a report to switch to.
    (out_dir / "TSM_2026-05-06.md").write_text(
        "# TSM\n\nFINAL TRADING DECISION: **Overweight**", encoding="utf-8"
    )
    monkeypatch.setattr(paths_mod, "outputs_dir",
                         lambda project=None: out_dir)

    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        # Add TSM via the modal flow.
        await pilot.press("a")
        await pilot.pause()
        await pilot.press("t", "s", "m")
        await pilot.press("enter")
        await pilot.pause()

        # Focus the watchlist DataTable then press Enter.
        from trading_desk.widgets.watchlist_pane import WatchlistPane
        from textual.widgets import DataTable, TabbedContent
        wp = app.query_one(WatchlistPane)
        table = wp.query_one("#watchlist-table", DataTable)
        table.focus()
        await pilot.pause()
        assert table.row_count == 1, "TSM should be in watchlist"

        await pilot.press("enter")
        await pilot.pause()

        # Active tab should now be report-tab (the regression: it stayed
        # on runner-tab because Enter was consumed by DataTable).
        tabs = app.query_one("#tabs", TabbedContent)
        assert tabs.active == "report-tab", (
            f"Enter should have switched to report-tab, got {tabs.active!r}"
        )


@pytest.mark.asyncio
async def test_x_alias_for_remove_ticker(tmp_path, monkeypatch):
    """Regression: 'x' must remove a ticker just like Delete (some laptops
    don't have a Delete key)."""
    import trading_desk.paths as paths_mod
    import trading_desk.store.watchlist as wl_mod

    wl = tmp_path / "wl.json"
    # Patch BOTH the module-level definition AND the import site, since
    # `watchlist.py` does `from trading_desk.paths import watchlist_path`
    # which binds the symbol at import time.
    monkeypatch.setattr(paths_mod, "watchlist_path", lambda: wl)
    monkeypatch.setattr(wl_mod, "watchlist_path", lambda: wl)

    app = TradingDeskApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("a")
        await pilot.pause()
        await pilot.press("n", "v", "d", "a")
        await pilot.press("enter")
        await pilot.pause()

        from trading_desk.widgets.watchlist_pane import WatchlistPane
        from textual.widgets import DataTable
        wp = app.query_one(WatchlistPane)
        table = wp.query_one("#watchlist-table", DataTable)
        table.focus()
        await pilot.pause()
        assert table.row_count == 1

        await pilot.press("x")
        await pilot.pause()
        assert table.row_count == 0
