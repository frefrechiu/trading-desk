"""History pane — table of all reports under ``outputs/``."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container, Vertical
from textual.message import Message
from textual.widgets import DataTable, Static

from trading_desk.store.reports import ReportMeta, discover_reports


class ReportSelected(Message):
    def __init__(self, meta: ReportMeta) -> None:
        self.meta = meta
        super().__init__()


class HistoryPane(Container):
    DEFAULT_CSS = """
    HistoryPane { height: 1fr; padding: 1 2; }
    HistoryPane > Static#history-title { text-style: bold; color: $accent; }
    HistoryPane DataTable { height: 1fr; }
    """

    # As in WatchlistPane, do NOT bind "enter" — DataTable consumes it.
    # We listen for RowSelected below.
    BINDINGS = [
        Binding("f5", "refresh_history", "Refresh"),
    ]

    def __init__(self, **kw):
        super().__init__(**kw)
        self._metas: list[ReportMeta] = []

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static("Report history", id="history-title")
            yield Static("(Enter to open, F5 to refresh)", id="history-help")
            yield DataTable(id="history-table", cursor_type="row", zebra_stripes=True)

    def on_mount(self) -> None:
        table = self.query_one("#history-table", DataTable)
        table.add_columns("Ticker", "Date", "Decision", "Size", "Modified")
        self.action_refresh_history()

    def action_refresh_history(self) -> None:
        self._metas = discover_reports()
        table = self.query_one("#history-table", DataTable)
        table.clear()
        for i, m in enumerate(self._metas):
            # Failed/partial runs have no decision — surface the run status
            # instead of a blank so the row explains itself.
            if m.decision:
                verdict = m.decision
            elif m.status and m.status != "complete":
                verdict = f"[red]{m.status.upper()}[/red]"
            else:
                verdict = "—"
            table.add_row(
                m.ticker,
                str(m.trade_date),
                verdict,
                f"{m.size_bytes // 1024} KB",
                m.mtime.strftime("%Y-%m-%d %H:%M"),
                key=str(i),
            )

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        """Open the report on the selected row (DataTable consumes Enter)."""
        if event.data_table.id != "history-table":
            return
        if event.row_key.value is None:
            return
        try:
            idx = int(str(event.row_key.value))
            self.post_message(ReportSelected(self._metas[idx]))
        except (ValueError, IndexError):
            return
