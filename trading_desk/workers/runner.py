"""Orchestrates a ``trading-cli analyze`` subprocess + JSONL tail.

Designed to be invoked from inside a Textual thread worker:

    self.run_worker(
        lambda: run_analysis(self, ticker=..., trade_date=..., depth=...),
        thread=True, exclusive=True, group="analysis",
    )

The worker:
1. Spawns ``trading-cli analyze ...`` with ``stdout=PIPE, stderr=STDOUT``.
2. Posts ``AnalysisStarted(pid, log_path)`` once Popen returns.
3. Spawns a sibling thread tailing ``logs/cli_calls.<pid>.jsonl``; each
   parsed record becomes an ``AgentEvent`` Message.
4. Reads stdout line-by-line, posting ``RunnerLine`` for each.
5. On exit (or cancellation): posts ``AnalysisFinished`` (or kills tree
   via :func:`kill_process_tree` if cancelled mid-run).
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import threading
from datetime import date as date_cls
from pathlib import Path
from typing import TYPE_CHECKING

from trading_desk.messages import (
    AgentEvent,
    AnalysisFailed,
    AnalysisFinished,
    AnalysisStarted,
    RunnerLine,
)
from trading_desk.paths import logs_dir, project_root
from trading_desk.store.reports import latest_run_report
from trading_desk.workers.log_tail import tail_jsonl
from trading_desk.workers.process_tree import kill_process_tree

if TYPE_CHECKING:  # pragma: no cover
    from textual.app import App

logger = logging.getLogger(__name__)


def _resolve_trading_cli() -> list[str]:
    """Find a way to invoke trading-cli — prefer the installed entry point.

    When falling back to ``python -m trading_cli.main``, we add ``-u`` so the
    child process is unbuffered from interpreter startup. With the entry-point
    binary we rely on ``PYTHONUNBUFFERED=1`` in the env (set in
    :func:`run_analysis`), which is officially documented as equivalent to ``-u``.
    """
    exe = shutil.which("trading-cli")
    if exe:
        return [exe]
    # Fallback: same Python interpreter, with -u for unbuffered stdio.
    return [sys.executable, "-u", "-m", "trading_cli.main"]


def _windows_creationflags() -> int:
    if sys.platform != "win32":
        return 0
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0
    )


def run_analysis(
    app: "App",
    *,
    ticker: str,
    trade_date: str,
    depth: str = "quick",
    config_path: str | None = None,
    output_path: Path | None = None,
    is_cancelled,  # Callable[[], bool] — typically `worker.is_cancelled` (note: it's a property)
    project: Path | None = None,
) -> None:
    """Run a single ticker analysis. Designed to be the body of a thread worker.

    ``is_cancelled`` is a zero-arg callable returning bool. From a Textual
    thread worker, pass ``lambda: get_current_worker().is_cancelled``.
    """
    project = project or project_root()
    args = _resolve_trading_cli() + ["analyze", ticker, "--date", trade_date, "--depth", depth]
    if config_path:
        args.extend(["--config", str(config_path)])
    if output_path:
        args.extend(["--output", str(output_path)])

    # Make the trading-cli always write outputs/logs into the project tree
    # regardless of caller's cwd, so we know where to find them.
    cwd = str(project)

    # Defeat Python subprocess output buffering. When a child Python process
    # writes to a pipe (not a TTY), Python defaults to BLOCK-buffered stdout,
    # so print()s don't reach our reader until ~8KB accumulates or the
    # process exits. PYTHONUNBUFFERED=1 forces line-buffered behaviour, so
    # the user sees the trading-cli dispatch banner + per-agent progress
    # lines as they happen — not all at once at the end.
    env = {
        **os.environ,
        "PYTHONUNBUFFERED": "1",
        "PYTHONIOENCODING": "utf-8",
    }

    try:
        proc = subprocess.Popen(
            args,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            errors="replace",
            text=True,
            bufsize=1,
            env=env,
            creationflags=_windows_creationflags(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        app.post_message(AnalysisFailed(ticker=ticker, error=f"failed to spawn trading-cli: {exc}"))
        return

    log_path = logs_dir(project) / f"cli_calls.{proc.pid}.jsonl"
    app.post_message(
        AnalysisStarted(
            ticker=ticker, trade_date=trade_date, pid=proc.pid, log_path=log_path
        )
    )

    # Sibling thread: tail the JSONL log and post AgentEvent for each record.
    tail_stop = threading.Event()

    def _on_record(rec: dict) -> None:
        app.post_message(
            AgentEvent(
                cli=str(rec.get("cli", "?")),
                agent=rec.get("agent"),
                status=str(rec.get("status", "?")),
                latency_ms=int(rec.get("latency_ms") or 0),
                output_len=int(rec.get("output_len") or 0),
                pid=proc.pid,  # tag event with this run's PID for stale-event filtering
                model=rec.get("model"),
                stderr_tail=rec.get("stderr_tail"),
                output_excerpt=rec.get("output_excerpt"),
            )
        )

    tail_thread = threading.Thread(
        target=tail_jsonl,
        kwargs=dict(
            path=log_path,
            is_cancelled=lambda: tail_stop.is_set(),
            on_record=_on_record,
            poll_interval=0.5,
            file_wait_timeout=120.0,
        ),
        daemon=True,
        name=f"jsonl-tail-{proc.pid}",
    )
    tail_thread.start()

    # Read stdout line-by-line. This is the loop that detects cancellation.
    try:
        assert proc.stdout is not None
        for line in iter(proc.stdout.readline, ""):
            if is_cancelled():
                break
            app.post_message(RunnerLine(text=line.rstrip("\n")))
    except OSError as exc:  # pragma: no cover
        logger.warning("stdout read failed: %s", exc)

    if is_cancelled():
        # User asked to abort: kill the entire process tree.
        killed = kill_process_tree(proc.pid, timeout_s=5.0)
        logger.info("Cancelled — killed %d processes (tree of pid=%d)", len(killed), proc.pid)
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:  # pragma: no cover
            pass

    returncode = proc.poll()
    if returncode is None:
        try:
            returncode = proc.wait(timeout=10)
        except subprocess.TimeoutExpired:  # pragma: no cover
            kill_process_tree(proc.pid)
            returncode = proc.wait()

    tail_stop.set()
    tail_thread.join(timeout=2)

    # Locate the produced report. With an explicit --output we know the
    # path; otherwise prefer manifest-based discovery of the new
    # multi-format layout, falling back to the legacy outputs/*.md file.
    if output_path is not None:
        found = output_path if output_path.exists() else None
    else:
        found = latest_run_report(ticker, trade_date, project)

    app.post_message(AnalysisFinished(ticker=ticker, returncode=returncode, report_path=found))


def parse_decision_from_state(returncode: int) -> str | None:
    """Tiny helper: map exit codes to a human label for the watchlist."""
    return {0: "OK", 1: "PARTIAL", 2: "FAILED"}.get(returncode)


def today_iso() -> str:
    """``YYYY-MM-DD`` for use as the default ``--date`` argument."""
    return date_cls.today().isoformat()
