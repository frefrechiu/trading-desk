"""Markdown report assembly and PM-output validation.

Per debate-gate §R2: a clean-looking PM report from degraded inputs is
the most likely silent failure. ``validate_pm_output`` turns this into a
machine-checkable post-process.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Iterable

from trading_cli.disclaimer import DISCLAIMER_TEXT


class ValidationIssue(str, Enum):
    TICKER_NOT_MENTIONED = "ticker_not_mentioned"
    ACTIONABLE_LANGUAGE = "actionable_language"
    EMPTY_OUTPUT = "empty_output"
    NO_DECISION = "no_decision"
    # Note: there is intentionally no DISCLAIMER_MISSING here. Disclaimer
    # presence is a build_markdown_report contract (it always inserts the
    # disclaimer at top + bottom), validated by integration tests, not a
    # property of PM-controlled text.


# Heuristic: pattern for actionable trade language we should NOT see in a
# research-only context.
_ACTIONABLE_RE = re.compile(
    r"\b(buy|sell|acquire|divest|short|long)\s+\d+\s+shares?\b",
    re.IGNORECASE,
)
# Decision marker: the report should declare BUY / HOLD / SELL somewhere.
_DECISION_RE = re.compile(r"\b(BUY|HOLD|SELL)\b")


def validate_pm_output(ticker: str, pm_text: str) -> list[ValidationIssue]:
    """Validate the Portfolio Manager's decision text.

    Pass the raw PM-controlled text (e.g. ``rep_ctx.final_decision``), NOT the
    wrapped markdown report. Two reasons:

    1. The wrapped report contains analyst sections that legitimately discuss
       buy/sell scenarios — running the actionable-language regex over them
       produces false positives.
    2. Disclaimer presence is a contract of ``build_markdown_report`` and is
       covered by ``tests/test_main_cli.py`` integration; it is not a property
       of the PM's output.
    """
    issues: list[ValidationIssue] = []
    if not pm_text or not pm_text.strip():
        issues.append(ValidationIssue.EMPTY_OUTPUT)
        return issues
    if ticker.upper() not in pm_text.upper():
        issues.append(ValidationIssue.TICKER_NOT_MENTIONED)
    if _ACTIONABLE_RE.search(pm_text):
        issues.append(ValidationIssue.ACTIONABLE_LANGUAGE)
    if not _DECISION_RE.search(pm_text):
        issues.append(ValidationIssue.NO_DECISION)
    return issues


# ---------------------------------------------------------------------------
# Report assembly
# ---------------------------------------------------------------------------


@dataclass
class AgentSection:
    """One section of the markdown report (analyst / researcher / etc.)."""

    title: str
    cli: str | None = None
    content: str = ""
    error: str | None = None  # set if the agent failed; content empty


@dataclass
class ReportContext:
    ticker: str
    trade_date: str
    depth: str = "standard"
    cli_mapping: dict[str, str] = field(default_factory=dict)
    sections: list[AgentSection] = field(default_factory=list)
    final_decision: str = ""
    # Raw per-agent report texts (agent key → text), captured at graph
    # translation for tearsheet stance/TLDR extraction. Sections above hold
    # the *stripped* presentation text; these keep the contract lines.
    agent_texts: dict[str, str] = field(default_factory=dict)

    def add(self, section: AgentSection) -> None:
        self.sections.append(section)


def _format_metadata(ctx: ReportContext) -> str:
    lines = [
        "## Run metadata",
        "",
        f"- **Ticker**: `{ctx.ticker}`",
        f"- **Trade date**: {ctx.trade_date}",
        f"- **Depth**: {ctx.depth}",
        f"- **Generated**: {datetime.now().isoformat(timespec='seconds')}",
        "",
        "### Per-agent CLI dispatch",
        "",
        "| Agent | CLI |",
        "| --- | --- |",
    ]
    for agent, cli in sorted(ctx.cli_mapping.items()):
        lines.append(f"| `{agent}` | `{cli}` |")
    lines.append("")
    return "\n".join(lines)


def _format_section(section: AgentSection) -> str:
    head = f"## {section.title}"
    if section.cli:
        head += f"  *(via `{section.cli}` CLI)*"
    body: str
    if section.error is not None:
        body = f"> ⚠️ `[unavailable: {section.error}]`"
    else:
        body = section.content.strip() or "*(no content)*"
    return f"{head}\n\n{body}\n"


def build_markdown_report(ctx: ReportContext) -> str:
    """Assemble the final markdown report. Disclaimer goes at top AND bottom."""
    parts: list[str] = []
    parts.append(f"# Trading Research Report — {ctx.ticker} ({ctx.trade_date})\n")
    # Disclaimer at the top — visible before any analysis.
    parts.append(DISCLAIMER_TEXT)
    parts.append("\n")
    parts.append(_format_metadata(ctx))
    section_blob = ""
    for section in ctx.sections:
        formatted = _format_section(section)
        parts.append(formatted)
        section_blob += formatted
    # Only render the final-decision footer when it ISN'T already contained
    # in a section body. This avoids the "5 decision-flavoured headers"
    # duplication when the PM emits its full markdown (which already has
    # its own "## Final decision" / "FINAL TRADING DECISION:" headers).
    # When the trader/research-manager wrote a SHORT one-line decision,
    # though, this footer is the only place it surfaces — so we keep it.
    if ctx.final_decision:
        decision_stripped = ctx.final_decision.strip()
        if decision_stripped and decision_stripped not in section_blob:
            parts.append("## Final decision\n")
            parts.append(decision_stripped + "\n")
    parts.append("\n---\n")
    parts.append(DISCLAIMER_TEXT)
    parts.append("\n")
    return "\n".join(parts)


def annotate_validation(report: str, issues: Iterable[ValidationIssue]) -> str:
    """Prepend a banner to the report when validation issues are present."""
    issues = list(issues)
    if not issues:
        return report
    banner_lines = ["> ⚠️ **VALIDATION** — automated post-process flagged issues:"]
    for issue in issues:
        banner_lines.append(f"> - `{issue.value}`")
    banner_lines.append(">")
    banner = "\n".join(banner_lines)
    return banner + "\n\n" + report
