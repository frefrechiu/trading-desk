"""trading-desk — main Textual app."""

from __future__ import annotations

import sys
from datetime import date as date_cls
from pathlib import Path

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Footer, Header, Static, TabbedContent, TabPane
from textual.worker import Worker, get_current_worker

from trading_desk import __version__
from trading_desk.messages import (
    AgentEvent,
    AnalysisFailed,
    AnalysisFinished,
    AnalysisStarted,
    RunnerLine,
)
from trading_desk.paths import data_dir, outputs_dir, project_root
from trading_desk.store.reports import discover_reports
from trading_desk.store.watchlist import WatchlistStore
from trading_desk.widgets.add_ticker_screen import AddTickerScreen
from trading_desk.widgets.history_pane import HistoryPane, ReportSelected
from trading_desk.widgets.report_pane import ReportPane
from trading_desk.widgets.runner_pane import RunnerPane
from trading_desk.widgets.watchlist_pane import TickerSelected, WatchlistPane
from trading_desk.workers.process_tree import kill_process_tree
from trading_desk.workers.runner import run_analysis, today_iso


def _force_utf8_stdout() -> None:
    """Mirror trading-cli's cp950 fix: ensure stdout/err are UTF-8 on Windows.

    Without this, Textual's startup banner can crash on a Traditional Chinese
    Windows install when widget glyphs (spinners, status icons) leak through.
    """
    if sys.platform != "win32":
        return
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


class TradingDeskApp(App[None]):
    TITLE = "trading-desk"
    SUB_TITLE = f"v{__version__} — Multi-agent ticker research dashboard"

    CSS_PATH = "styles.tcss"

    # ``priority=True`` makes these bindings fire BEFORE any widget binding
    # for the same key. Without priority, in theory a widget could consume
    # 'r' or 'a' and the app-level action would never run. With priority, the
    # 5 core navigation keys are guaranteed to work no matter what's focused.
    BINDINGS = [
        Binding("q", "quit", "Quit", priority=True),
        Binding("a", "add_ticker", "Add", priority=True),
        Binding("r", "run_analysis", "Run", priority=True),
        Binding("escape", "cancel_analysis", "Cancel", show=False, priority=True),
        # Bind both `?` (Shift+/, common) and `h` (no modifier, works on every
        # keyboard layout including non-US/Traditional Chinese).
        Binding("question_mark", "show_help", "Help", priority=True),
        Binding("h", "show_help", "Help", show=False, priority=True),
    ]

    def __init__(self, project: Path | None = None, depth: str = "quick", config_path: Path | None = None):
        super().__init__()
        self.project = project or project_root()
        self.depth = depth
        self.config_path = config_path
        self.store = WatchlistStore()
        self._current_ticker: str | None = None
        self._current_pid: int | None = None
        self._analysis_worker: Worker | None = None

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Horizontal(id="main"):
            with Vertical(id="sidebar"):
                yield Static("trading-desk", id="desk-title")
                yield Static(
                    "[dim]a[/dim] add  [dim]r[/dim] run  [dim]?[/dim] help  [dim]q[/dim] quit",
                    id="sidebar-help",
                )
                yield WatchlistPane(self.store, id="watchlist-pane")
            with Vertical(id="content"):
                with TabbedContent(initial="runner-tab", id="tabs"):
                    with TabPane("Runner", id="runner-tab"):
                        yield RunnerPane(id="runner-pane")
                    with TabPane("History", id="history-tab"):
                        yield HistoryPane(id="history-pane")
                    with TabPane("Report", id="report-tab"):
                        yield ReportPane(id="report-pane")
        yield Footer()

    # ---------------------------------------------------------------- actions

    def action_add_ticker(self) -> None:
        def cb(ticker: str | None) -> None:
            if ticker:
                self.query_one(WatchlistPane).add_ticker(ticker)
                self.notify(f"Added {ticker} to watchlist")

        self.push_screen(AddTickerScreen(), cb)

    def action_run_analysis(self) -> None:
        watchlist = self.query_one(WatchlistPane)
        # Defensive: clear stale worker reference. If the previous worker
        # finished/cancelled but the reference wasn't cleaned, ``is_running``
        # returns False — but the reference itself still points to the dead
        # worker, which can confuse the "already running" check.
        if self._analysis_worker is not None and not self._analysis_worker.is_running:
            self._analysis_worker = None
        if self._analysis_worker is not None and self._analysis_worker.is_running:
            self.notify(
                f"Analysis for {self._current_ticker} is already running.\n"
                "Press Esc to cancel it first.",
                severity="warning", timeout=8,
            )
            return
        wf = self.store.load()
        if not wf.items:
            self.notify(
                "Watchlist is empty. Press 'a' to add a ticker first.",
                severity="warning", timeout=8,
            )
            return
        # Default: run for the currently-cursor-focused ticker.
        # Fallback: first ticker.
        ticker = wf.items[0].ticker
        try:
            table = watchlist.query_one("#watchlist-table")
            row_key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key  # type: ignore[attr-defined]
            if row_key.value:
                ticker = str(row_key.value)
        except Exception:
            pass
        self.notify(
            f"Launching analysis for {ticker}…\n"
            f"This typically takes 15-30 minutes. Watch the Runner tab for progress.",
            timeout=10,
        )
        self._launch(ticker)

    def action_cancel_analysis(self) -> None:
        worker = self._analysis_worker
        pid = self._current_pid
        if worker is None or not worker.is_running:
            return
        worker.cancel()
        if pid is not None:
            killed = kill_process_tree(pid, timeout_s=5.0)
            self.notify(f"Cancelled — killed {len(killed)} process(es)", severity="warning")

    def action_quit(self) -> None:
        # Per code-review fix: ``readline()`` blocks on the subprocess pipe so
        # the worker's is_cancelled check never fires when we just call
        # ``worker.cancel()``. Killing the process tree unblocks the worker
        # by closing its stdout, after which it exits the read loop. Without
        # this, ``q`` leaves a zombie ``trading-cli`` (+ claude/codex/gemini
        # children) running on Windows.
        if self._analysis_worker is not None and self._analysis_worker.is_running:
            self.action_cancel_analysis()
        self.exit()

    def action_show_help(self) -> None:
        # Sticky help — 30s timeout so user has time to read on slower terminals.
        self.notify(
            "Keys:\n"
            "  a       add ticker to watchlist\n"
            "  Enter   open latest report for selected ticker\n"
            "  Delete or x   remove selected ticker\n"
            "  r       run analysis on selected ticker\n"
            "  Esc     cancel running analysis\n"
            "  n / p   next / prev report (in Report pane)\n"
            "  o / v / f   open report as Markdown / HTML / PDF (Report pane)\n"
            "  F5      refresh history pane\n"
            "  ? or h  show this help\n"
            "  q       quit",
            timeout=30,
            title="trading-desk help",
        )

    # ---------------------------------------------------------------- helpers

    def _launch(self, ticker: str) -> None:
        self._current_ticker = ticker
        runner = self.query_one(RunnerPane)
        runner.on_runner_line(f"[trading-desk] launching analysis for {ticker}…")
        # Switch tab to runner so the user sees progress.
        self.query_one("#tabs", TabbedContent).active = "runner-tab"
        date_str = today_iso()
        config_path = str(self.config_path) if self.config_path else None
        depth = self.depth
        project = self.project
        # Tell the runner which CLI is configured for each agent so the CLI
        # column is populated from the first frame, not just after each
        # agent completes its 60-100s call.
        try:
            # Verified defect fix: _load_config was never imported here, so
            # this always raised NameError (swallowed below) and the CLI
            # column prefill silently never worked.
            from trading_cli.main import _load_config

            cfg = _load_config(self.config_path)
            runner.set_cli_mapping(cfg.get("agent_cli_mapping", {}))
        except Exception:
            # Config load can fail if the user-supplied JSON is invalid; the
            # actual run will surface the error elsewhere. For the UI prefill,
            # silently fall back to no mapping (CLI column shows "—").
            runner.set_cli_mapping({})

        def _body() -> None:
            run_analysis(
                self,
                ticker=ticker,
                trade_date=date_str,
                depth=depth,
                config_path=config_path,
                is_cancelled=lambda: get_current_worker().is_cancelled,
                project=project,
            )

        self._analysis_worker = self.run_worker(
            _body,
            thread=True,
            exclusive=True,
            group="analysis",
            exit_on_error=False,
            description=f"analyze {ticker}",
        )

    # ---------------------------------------------------------------- messages

    def on_analysis_started(self, message: AnalysisStarted) -> None:
        self._current_pid = message.pid
        self.query_one(RunnerPane).on_analysis_started(
            ticker=message.ticker, trade_date=message.trade_date, pid=message.pid
        )

    def on_runner_line(self, message: RunnerLine) -> None:
        self.query_one(RunnerPane).on_runner_line(message.text)

    def on_agent_event(self, message: AgentEvent) -> None:
        # Per code-review fix: drop events tagged with a non-current PID. A
        # prior run's tail thread may still be in its 0.5s poll sleep when the
        # user kicks off a new run; without this guard, those late events
        # spuriously advance the new run's progress counter. PID==0 means
        # the event was synthesized in tests without a real run.
        if message.pid and self._current_pid and message.pid != self._current_pid:
            return
        self.query_one(RunnerPane).on_agent_event(
            cli=message.cli,
            agent=message.agent,
            status=message.status,
            latency_ms=message.latency_ms,
            output_len=message.output_len,
            model=message.model,
            output_excerpt=message.output_excerpt,
            stderr_tail=message.stderr_tail,
        )

    def on_analysis_finished(self, message: AnalysisFinished) -> None:
        self._current_pid = None
        runner = self.query_one(RunnerPane)
        runner.on_analysis_finished(message.ticker, message.returncode)
        # Update watchlist with run metadata.
        decision = self._extract_report_decision(message.report_path)
        self.query_one(WatchlistPane).update_run(
            ticker=message.ticker, run_date=date_cls.today(), decision=decision
        )
        # Refresh history + auto-load the new report.
        self.query_one(HistoryPane).action_refresh_history()
        if message.report_path is not None:
            self.query_one(ReportPane).show_report(message.report_path)
            self.query_one("#tabs", TabbedContent).active = "report-tab"
            self.notify(f"Done: {message.ticker} ({decision or '?'})")
        else:
            self.notify(f"Finished {message.ticker} but no report file was produced.", severity="warning")

    def on_analysis_failed(self, message: AnalysisFailed) -> None:
        self._current_pid = None
        # Route to the runner pane so it stops its heartbeat + renders an
        # error summary. (Without this, the timer would leak if the failure
        # ever fires post-start in a future refactor.)
        self.query_one(RunnerPane).on_analysis_failed(
            ticker=message.ticker, error=message.error
        )
        self.notify(f"Failed: {message.ticker}: {message.error}", severity="error")

    def on_ticker_selected(self, message: TickerSelected) -> None:
        # When a watchlist item is picked, switch to the latest report for it.
        from trading_desk.store.reports import reports_for_ticker

        metas = reports_for_ticker(message.ticker)
        if metas:
            self.query_one(ReportPane).show_report(metas[0])
            self.query_one("#tabs", TabbedContent).active = "report-tab"
        else:
            self.notify(f"No reports yet for {message.ticker}. Press 'r' to run.")

    def on_report_selected(self, message: ReportSelected) -> None:
        self.query_one(ReportPane).show_report(message.meta)
        self.query_one("#tabs", TabbedContent).active = "report-tab"

    @staticmethod
    def _extract_report_decision(path: Path | None) -> str | None:
        from trading_desk.store.reports import parse_report

        if path is None:
            return None
        meta = parse_report(path)
        return meta.decision if meta is not None else None
