"""Markdown artifact export.

``build_markdown_report`` (trading_cli.reporting) remains the single
human-readable source of truth; this module only persists its output
atomically. HTML and PDF are derived from this same markdown text — never
regenerated independently from the run state.
"""

from __future__ import annotations

from pathlib import Path

from trading_cli.exporters.fsio import atomic_write_text


def export_markdown(report_markdown: str, dest: Path) -> Path:
    """Write the assembled markdown report to ``dest`` atomically."""
    atomic_write_text(dest, report_markdown)
    return dest
