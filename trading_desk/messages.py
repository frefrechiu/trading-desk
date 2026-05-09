"""Custom Textual ``Message`` classes for cross-thread UI updates.

Workers use ``app.post_message(...)`` to deliver these to the UI thread —
this is the ONLY safe way to update widgets from a background thread.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from textual.message import Message


@dataclass
class AnalysisStarted(Message):
    """Fired when ``trading-cli analyze`` has begun and we know its PID."""

    ticker: str
    trade_date: str
    pid: int
    log_path: Path


@dataclass
class AnalysisFinished(Message):
    ticker: str
    returncode: int
    report_path: Path | None  # None if no report was produced


@dataclass
class AnalysisFailed(Message):
    ticker: str
    error: str


@dataclass
class RunnerLine(Message):
    """One line of trading-cli stdout/stderr — used for the chronological RichLog."""

    text: str


@dataclass
class AgentEvent(Message):
    """One JSONL log record — used for per-agent DataTable rows.

    ``pid`` is the trading-cli subprocess PID. The handler uses it to drop
    stale events from a previous run's still-draining tail thread; without
    this guard, a new run's progress counter could be spuriously inflated
    by a leftover event from the prior run.

    ``output_excerpt`` (≤500 chars) lets the runner pane surface
    "abstained" / "scaffolding" in the Output column by running the guard
    heuristics on a sample of the actual output text.
    """

    cli: str
    agent: str | None
    status: str           # "ok" | "exit_error" | "auth_error" | "rate_limited" | "timeout" | "empty"
    latency_ms: int
    output_len: int
    pid: int = 0          # 0 = unknown/synthetic (tests may construct without a pid)
    model: str | None = None
    stderr_tail: str | None = None
    output_excerpt: str | None = None
