"""Discover and metadata-extract analysis reports.

Two sources, in preference order:

1. **Manifest-based** (multi-format layout): every run writes
   ``outputs/{TICKER}_{DATE}_{RUN_ID}/manifest.json`` — validated here with
   the same Pydantic model that wrote it. The manifest names the markdown
   report (usually under ``reports/``) plus any HTML/PDF/JSON artifacts.
2. **Legacy filename parsing**: ``outputs/{TICKER}_{DATE}.md`` files from
   pre-multi-format runs remain discoverable so old reports stay visible.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from pydantic import ValidationError

from trading_cli.exporters.models import RunManifest, resolve_artifact
from trading_desk.paths import outputs_dir, reports_dir

# {TICKER}_{YYYY-MM-DD}.md, with an optional _{RUN_ID} suffix (new layout).
_REPORT_RE = re.compile(
    r"^([A-Z][A-Z0-9.-]{0,9})_(\d{4}-\d{2}-\d{2})(?:_([A-Za-z0-9][A-Za-z0-9-]*))?\.md$"
)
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
    # Multi-format layout extras (None for legacy filename-parsed reports).
    run_id: str | None = None
    html_path: Path | None = None
    pdf_path: Path | None = None
    result_path: Path | None = None
    manifest_path: Path | None = None
    # Manifest run status ("complete" | "partial" | "failed"); None for legacy.
    status: str | None = None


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
    ticker, date_str, run_id = m.group(1), m.group(2), m.group(3)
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
        run_id=run_id,
    )


def _existing(path: Path | None) -> Path | None:
    return path if path is not None and path.exists() else None


def _meta_from_manifest(manifest_path: Path, project: Path) -> ReportMeta | None:
    """Build a ReportMeta from a run manifest; None when invalid/incomplete."""
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest = RunManifest.model_validate(data)
    except (OSError, ValueError, ValidationError):
        return None
    md_path = resolve_artifact(manifest.artifacts.markdown, project)
    if md_path is None or not md_path.exists():
        # Markdown is the TUI's viewable artifact; without it the run is
        # not presentable (result.json-only runs are skipped, not errored).
        return None
    try:
        trade_date = datetime.strptime(manifest.as_of, "%Y-%m-%d").date()
    except ValueError:
        return None
    try:
        body = md_path.read_text(encoding="utf-8", errors="replace")
        decision = _extract_decision(body)
    except OSError:
        decision = None
    try:
        stat = md_path.stat()
    except OSError:
        return None
    return ReportMeta(
        path=md_path,
        ticker=manifest.ticker,
        trade_date=trade_date,
        decision=decision,
        size_bytes=stat.st_size,
        mtime=datetime.fromtimestamp(stat.st_mtime),
        run_id=manifest.run_id,
        html_path=_existing(resolve_artifact(manifest.artifacts.html, project)),
        pdf_path=_existing(resolve_artifact(manifest.artifacts.pdf, project)),
        result_path=_existing(resolve_artifact(manifest.artifacts.result_json, project)),
        manifest_path=manifest_path,
        status=manifest.status.value,
    )


def discover_reports(out_dir: Path | None = None) -> list[ReportMeta]:
    """List all discoverable reports, newest first.

    Scans ``out_dir`` for legacy ``{TICKER}_{DATE}.md`` files AND for run
    directories containing a ``manifest.json`` (multi-format layout).
    """
    out = out_dir or outputs_dir()
    if not out.exists():
        return []
    metas: list[ReportMeta] = []
    seen: set[Path] = set()
    for entry in out.iterdir():
        meta: ReportMeta | None = None
        if entry.is_file():
            meta = parse_report(entry)
        elif entry.is_dir():
            meta = _meta_from_manifest(entry / "manifest.json", out.parent)
        if meta is None:
            continue
        key = meta.path.resolve()
        if key in seen:
            continue
        seen.add(key)
        metas.append(meta)
    metas.sort(key=lambda m: m.mtime, reverse=True)
    return metas


def reports_for_ticker(ticker: str, out_dir: Path | None = None) -> list[ReportMeta]:
    ticker = ticker.upper()
    return [m for m in discover_reports(out_dir) if m.ticker == ticker]


def meta_for_path(path: Path, out_dir: Path | None = None) -> ReportMeta | None:
    """Resolve full metadata for a known report path.

    Prefers the manifest-backed entry (which carries HTML/PDF artifact
    paths); falls back to filename parsing for legacy reports.
    """
    resolved = Path(path).resolve()
    for meta in discover_reports(out_dir):
        if meta.path.resolve() == resolved:
            return meta
    return parse_report(Path(path))


def latest_run_report(
    ticker: str, trade_date: str, project: Path | None = None
) -> Path | None:
    """Newest report markdown for a (ticker, date) run just finished.

    Preference order: manifest-based run dirs, then ``reports/`` filename
    match, then the legacy ``outputs/{TICKER}_{DATE}.md`` single file.
    """
    ticker = ticker.upper()
    out = outputs_dir(project)
    prefix = f"{ticker}_{trade_date}_"
    candidates: list[tuple[datetime, Path]] = []
    if out.exists():
        for entry in out.iterdir():
            if entry.is_dir() and entry.name.startswith(prefix):
                meta = _meta_from_manifest(entry / "manifest.json", out.parent)
                if meta is not None:
                    candidates.append((meta.mtime, meta.path))
    if candidates:
        return max(candidates)[1]
    rep = reports_dir(project)
    if rep.exists():
        md_files = [p for p in rep.glob(f"{prefix}*.md") if p.is_file()]
        if md_files:
            return max(md_files, key=lambda p: p.stat().st_mtime)
    legacy = out / f"{ticker}_{trade_date}.md"
    return legacy if legacy.exists() else None
