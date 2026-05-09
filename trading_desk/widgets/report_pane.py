"""Report pane — view a markdown report under outputs/."""

from __future__ import annotations

from pathlib import Path

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container, Vertical
from textual.widgets import MarkdownViewer, Static

from trading_desk.store.reports import ReportMeta, discover_reports


class ReportPane(Container):
    DEFAULT_CSS = """
    ReportPane { height: 1fr; padding: 1 2; }
    ReportPane > Static#report-status { text-style: bold; color: $accent; }
    ReportPane MarkdownViewer { height: 1fr; }
    """

    BINDINGS = [
        Binding("n", "next_report", "Next"),
        Binding("p", "prev_report", "Prev"),
    ]

    def __init__(self, **kw):
        super().__init__(**kw)
        self._metas: list[ReportMeta] = []
        self._index: int = 0

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static("(no report selected)", id="report-status")
            yield MarkdownViewer("", show_table_of_contents=True, id="report-viewer")

    def on_mount(self) -> None:
        self._metas = discover_reports()

    def show_report(self, meta_or_path: ReportMeta | Path) -> None:
        path = meta_or_path.path if isinstance(meta_or_path, ReportMeta) else meta_or_path
        try:
            body = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            self.query_one("#report-status", Static).update(f"[red]Error reading {path}: {exc}[/red]")
            return
        viewer = self.query_one("#report-viewer", MarkdownViewer)
        # textual MarkdownViewer exposes the inner Markdown via .document
        try:
            viewer.document.update(body)
        except Exception:  # pragma: no cover  # version skew
            try:
                viewer.markdown = body  # type: ignore[attr-defined]
            except Exception:
                pass
        size_kb = len(body) // 1024
        self.query_one("#report-status", Static).update(
            f"Report: [bold]{Path(path).name}[/bold]  ({size_kb} KB)"
        )

    def action_next_report(self) -> None:
        if not self._metas:
            return
        self._index = (self._index + 1) % len(self._metas)
        self.show_report(self._metas[self._index])

    def action_prev_report(self) -> None:
        if not self._metas:
            return
        self._index = (self._index - 1) % len(self._metas)
        self.show_report(self._metas[self._index])
