"""Discover and metadata-extract markdown reports under ``outputs/``."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from trading_desk.paths import outputs_dir

# outputs/{TICKER}_{YYYY-MM-DD}.md
_REPORT_RE = re.compile(r"^([A-Z][A-Z0-9.-]{0,9})_(\d{4}-\d{2}-\d{2})\.md$")
_DECISION_RE = re.compile(
    r"FINAL TRADING DECISION:\s*\*?\*?(BUY|HOLD|SELL|OVERWEIGHT|UNDERWEIGHT)",
    re.IGNORECASE,
)
_DECISION_RE_FALLBACK = re.compile(
    r"\*?\*?(BUY|HOLD|SELL|OVERWEIGHT|UNDERWEIGHT)\*?\*?", re.IGNORECASE
)


@dataclass(frozen=True)
class ReportMeta:
    path: Path
    ticker: str
    trade_date: date
    decision: str | None  # extracted from body if found
    size_bytes: int
    mtime: datetime


def _extract_decision(body: str) -> str | None:
    m = _DECISION_RE.search(body)
    if m:
        return m.group(1).upper()
    # Fallback: pick the LAST occurrence of any decision word in the file
    # (most reports state the final decision near the bottom).
    matches = list(_DECISION_RE_FALLBACK.finditer(body))
    if matches:
        return matches[-1].group(1).upper()
    return None


def parse_report(path: Path) -> ReportMeta | None:
    m = _REPORT_RE.match(path.name)
    if not m:
        return None
    ticker, date_str = m.group(1), m.group(2)
    try:
        trade_date = datetime.strptime(date_str, "%Y-%m-%d").date()
    except ValueError:
        return None
    try:
        body = path.read_text(encoding="utf-8", errors="replace")
        decision = _extract_decision(body)
    except OSError:
        decision = None
    try:
        stat = path.stat()
    except OSError:
        return None
    return ReportMeta(
        path=path,
        ticker=ticker,
        trade_date=trade_date,
        decision=decision,
        size_bytes=stat.st_size,
        mtime=datetime.fromtimestamp(stat.st_mtime),
    )


def discover_reports(out_dir: Path | None = None) -> list[ReportMeta]:
    """List all parseable ``outputs/{TICKER}_{DATE}.md`` files, newest first."""
    out = out_dir or outputs_dir()
    if not out.exists():
        return []
    metas: list[ReportMeta] = []
    for entry in out.iterdir():
        if not entry.is_file():
            continue
        meta = parse_report(entry)
        if meta is not None:
            metas.append(meta)
    metas.sort(key=lambda m: m.mtime, reverse=True)
    return metas


def reports_for_ticker(ticker: str, out_dir: Path | None = None) -> list[ReportMeta]:
    ticker = ticker.upper()
    return [m for m in discover_reports(out_dir) if m.ticker == ticker]
