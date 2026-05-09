"""Watchlist pane — shows tickers with last-run metadata, supports add/remove."""

from __future__ import annotations

from datetime import date as date_cls

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container, Vertical
from textual.message import Message
from textual.widgets import DataTable, Static

from trading_desk.store.watchlist import WatchlistStore


def _relative_date(d: date_cls, today: date_cls | None = None) -> str:
    """Compact relative date for the watchlist (saves horizontal pixels):
    'today' / '1d ago' / '3d ago' / '2w ago' / 'YYYY-MM-DD' for >1y."""
    today = today or date_cls.today()
    delta = (today - d).days
    if delta == 0:
        return "today"
    if delta == 1:
        return "1d ago"
    if delta < 14:
        return f"{delta}d ago"
    if delta < 70:
        return f"{delta // 7}w ago"
    if delta < 365:
        return f"{delta // 30}mo ago"
    return d.isoformat()


class TickerSelected(Message):
    def __init__(self, ticker: str) -> None:
        self.ticker = ticker
        super().__init__()


class WatchlistPane(Container):
    DEFAULT_CSS = """
    WatchlistPane { height: 1fr; padding: 1 2; }
    WatchlistPane > Static#watchlist-title { text-style: bold; color: $accent; }
    WatchlistPane DataTable { height: 1fr; }
    """

    # Note: do NOT bind "enter" here — Textual's DataTable already binds Enter
    # to its built-in `select_cursor` action, which would shadow ours. We
    # listen for DataTable's RowSelected event below instead.
    # We bind both `delete` and `x` because many laptops lack a Delete key.
    BINDINGS = [
        Binding("delete", "remove_ticker", "Remove"),
        Binding("x", "remove_ticker", "Remove", show=False),
    ]

    def __init__(self, store: WatchlistStore | None = None, **kw):
        super().__init__(**kw)
        self.store = store or WatchlistStore()

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static("Watchlist", id="watchlist-title")
            yield Static("(press 'a' to add, Enter to select, Delete to remove)", id="watchlist-help")
            yield DataTable(id="watchlist-table", cursor_type="row", zebra_stripes=True)

    def on_mount(self) -> None:
        table = self.query_one("#watchlist-table", DataTable)
        # 3 columns sized for the now-40-col sidebar. "Last" uses a relative
        # format ("today" / "3d ago") to stay short even with long dates.
        table.add_columns("Ticker", "Last", "Decision")
        self.refresh_rows()

    def refresh_rows(self) -> None:
        from datetime import date as date_cls

        table = self.query_one("#watchlist-table", DataTable)
        table.clear()
        wf = self.store.load()
        today = date_cls.today()
        for it in sorted(wf.items, key=lambda x: x.ticker):
            last = _relative_date(it.last_run_date, today) if it.last_run_date else "—"
            decision = (it.last_decision or "—")[:10]
            table.add_row(it.ticker, last, decision, key=it.ticker)

    def add_ticker(self, ticker: str, *, tags: list[str] | None = None, notes: str = "") -> None:
        self.store.add(ticker, tags=tags, notes=notes)
        self.refresh_rows()

    def action_remove_ticker(self) -> None:
        table = self.query_one("#watchlist-table", DataTable)
        if table.row_count == 0:
            self.app.notify("Watchlist is empty.", severity="warning")
            return
        row_key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key
        ticker = str(row_key.value) if row_key.value else None
        if ticker:
            self.store.remove(ticker)
            self.refresh_rows()
            self.app.notify(f"Removed {ticker}")

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        """Triggered when the user presses Enter on a watchlist row.

        Bound through DataTable's built-in select_cursor action rather than a
        sibling Binding because DataTable consumes Enter at the widget layer.
        """
        if event.data_table.id != "watchlist-table":
            return
        ticker = str(event.row_key.value) if event.row_key.value else None
        if ticker:
            self.post_message(TickerSelected(ticker))

    def update_run(self, ticker: str, run_date: date_cls, decision: str | None) -> None:
        """Called from the app after an analysis completes for ``ticker``."""
        self.store.update_after_run(ticker, run_date, decision)
        self.refresh_rows()
