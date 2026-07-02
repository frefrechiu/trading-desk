"""Report pane — view a markdown report and open its sibling artifacts.

Manifest-backed reports (multi-format layout) carry HTML/PDF artifact
paths; the ``o`` / ``v`` / ``f`` bindings hand those to the OS default
application (browser, PDF viewer, editor).
"""

from __future__ import annotations

import sys
import webbrowser
from pathlib import Path

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container, Vertical
from textual.widgets import MarkdownViewer, Static

from trading_desk.store.reports import ReportMeta, discover_reports, meta_for_path


class ReportPane(Container):
    DEFAULT_CSS = """
    ReportPane { height: 1fr; padding: 1 2; }
    ReportPane > Static#report-status { text-style: bold; color: $accent; }
    ReportPane MarkdownViewer { height: 1fr; }
    """

    BINDINGS = [
        Binding("n", "next_report", "Next"),
        Binding("p", "prev_report", "Prev"),
        Binding("o", "open_markdown", "Open md"),
        Binding("v", "open_html", "Open html"),
        Binding("f", "open_pdf", "Open pdf"),
    ]

    def __init__(self, **kw):
        super().__init__(**kw)
        self._metas: list[ReportMeta] = []
        self._index: int = 0
        self._current: ReportMeta | None = None

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static("(no report selected)", id="report-status")
            yield MarkdownViewer("", show_table_of_contents=True, id="report-viewer")

    def on_mount(self) -> None:
        self._metas = discover_reports()

    def show_report(self, meta_or_path: ReportMeta | Path) -> None:
        if isinstance(meta_or_path, ReportMeta):
            meta, path = meta_or_path, meta_or_path.path
        else:
            # Enrich a bare path (e.g. from AnalysisFinished) with manifest
            # metadata so artifact-opening bindings work for it too.
            meta, path = meta_for_path(meta_or_path), meta_or_path
        try:
            body = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            self.query_one("#report-status", Static).update(f"[red]Error reading {path}: {exc}[/red]")
            return
        self._current = meta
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
        extras = [
            label
            for label, available in (
                ("html", meta is not None and meta.html_path is not None),
                ("pdf", meta is not None and meta.pdf_path is not None),
            )
            if available
        ]
        extra_note = f"  [dim](+{', '.join(extras)})[/dim]" if extras else ""
        status_note = ""
        if meta is not None and meta.status and meta.status != "complete":
            status_note = f"  [red]{meta.status.upper()}[/red]"
        self.query_one("#report-status", Static).update(
            f"Report: [bold]{Path(path).name}[/bold]  ({size_kb} KB){extra_note}{status_note}"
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

    # ------------------------------------------------------------- artifacts

    def action_open_markdown(self) -> None:
        self._open_external(self._current.path if self._current else None, "Markdown")

    def action_open_html(self) -> None:
        self._open_external(self._current.html_path if self._current else None, "HTML")

    def action_open_pdf(self) -> None:
        self._open_external(self._current.pdf_path if self._current else None, "PDF")

    # Only these artifact types may be handed to the OS default app. Guards
    # against a tampered manifest pointing at an executable.
    _OPENABLE_SUFFIXES = frozenset({".md", ".html", ".pdf"})

    def _open_external(self, path: Path | None, label: str) -> None:
        if path is None or not path.exists():
            self.notify(
                f"No {label} artifact for this report. "
                "Run with --formats to generate it.",
                severity="warning",
            )
            return
        if path.suffix.lower() not in self._OPENABLE_SUFFIXES:
            self.notify(
                f"Refusing to open {path.name}: unexpected artifact type.",
                severity="error",
            )
            return
        try:
            if sys.platform == "win32":
                import os

                os.startfile(str(path))  # noqa: S606 — deliberate OS hand-off
            else:
                webbrowser.open(path.resolve().as_uri())
        except OSError as exc:
            self.notify(f"Could not open {path.name}: {exc}", severity="error")
