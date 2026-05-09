"""Tests for report assembly and PM-output validation."""

from __future__ import annotations

import pytest

from trading_cli.disclaimer import DISCLAIMER_TEXT
from trading_cli.reporting import (
    AgentSection,
    ReportContext,
    ValidationIssue,
    annotate_validation,
    build_markdown_report,
    validate_pm_output,
)


@pytest.fixture
def context() -> ReportContext:
    return ReportContext(
        ticker="TSM",
        trade_date="2026-05-06",
        depth="standard",
        cli_mapping={
            "fundamentals_analyst": "claude",
            "news_analyst": "gemini",
            "portfolio_manager": "claude",
        },
    )


class TestBuildReport:
    def test_basic_structure(self, context: ReportContext) -> None:
        context.add(AgentSection(title="Fundamentals", cli="claude",
                                  content="Strong revenue growth..."))
        context.add(AgentSection(title="News", cli="gemini",
                                  content="Recent positive earnings."))
        context.final_decision = "BUY — strong fundamentals across all metrics. (TSM)"
        report = build_markdown_report(context)

        # Header
        assert "TSM" in report
        assert "2026-05-06" in report
        # Both disclaimers (top + bottom)
        assert report.count(DISCLAIMER_TEXT) == 2
        # Sections
        assert "Fundamentals" in report
        assert "Strong revenue growth" in report
        assert "Recent positive earnings" in report
        # Decision (final_decision is short and not already in any section
        # body, so the dedup-aware footer renders it)
        assert "BUY" in report
        assert "## Final decision" in report

    def test_final_decision_not_duplicated_when_in_section(self, context: ReportContext) -> None:
        """Per Part 3 fix: when the PM emits full markdown that already
        contains its own decision text, build_markdown_report should NOT
        ALSO render a "## Final decision" footer with the same content."""
        pm_full_markdown = (
            "## My Final Decision\n\n"
            "After reviewing all evidence, the recommendation is BUY.\n\n"
            "FINAL TRADING DECISION: **BUY**"
        )
        context.add(AgentSection(
            title="Portfolio manager decision", cli="claude",
            content=pm_full_markdown,
        ))
        context.final_decision = pm_full_markdown  # same content
        report = build_markdown_report(context)
        # PM section is rendered ONCE
        assert report.count("FINAL TRADING DECISION: **BUY**") == 1
        # The "## Final decision" footer (duplicate) must NOT appear.
        # The PM section's own header is "## Portfolio manager decision";
        # the dedup logic should not have appended the footer's "## Final decision".
        # (The PM's own "## My Final Decision" inside its body has a different exact text.)
        assert "\n## Final decision\n" not in report

    def test_unavailable_section(self, context: ReportContext) -> None:
        context.add(AgentSection(
            title="Sentiment", cli="gemini", error="auth expired"
        ))
        report = build_markdown_report(context)
        assert "[unavailable: auth expired]" in report

    def test_metadata_lists_cli_mapping(self, context: ReportContext) -> None:
        report = build_markdown_report(context)
        assert "fundamentals_analyst" in report
        assert "claude" in report
        assert "gemini" in report


class TestValidatePmOutput:
    def test_clean_report_no_issues(self) -> None:
        report = (
            f"# TSM analysis\n\n{DISCLAIMER_TEXT}\n\n"
            "TSM shows strong fundamentals. Recommendation: HOLD."
        )
        assert validate_pm_output("TSM", report) == []

    def test_missing_ticker(self) -> None:
        report = f"# Analysis\n\n{DISCLAIMER_TEXT}\n\nDecision: HOLD."
        issues = validate_pm_output("TSM", report)
        assert ValidationIssue.TICKER_NOT_MENTIONED in issues

    def test_raw_pm_text_without_disclaimer_is_clean(self) -> None:
        """The validator runs on PM-controlled text (final_decision), which
        does NOT contain the disclaimer — disclaimer is added by the report
        wrapper. Absence of disclaimer here must NOT raise an issue.
        """
        pm_text = "TSM: HOLD given mixed evidence. Re-evaluate next quarter."
        assert validate_pm_output("TSM", pm_text) == []

    def test_actionable_language_flagged(self) -> None:
        report = (
            f"# TSM analysis\n\n{DISCLAIMER_TEXT}\n\n"
            "Recommendation: buy 500 shares immediately."
        )
        issues = validate_pm_output("TSM", report)
        assert ValidationIssue.ACTIONABLE_LANGUAGE in issues

    def test_no_decision(self) -> None:
        report = f"# TSM analysis\n\n{DISCLAIMER_TEXT}\n\nNo clear conclusion."
        issues = validate_pm_output("TSM", report)
        assert ValidationIssue.NO_DECISION in issues

    def test_empty_report(self) -> None:
        issues = validate_pm_output("TSM", "")
        assert issues == [ValidationIssue.EMPTY_OUTPUT]


class TestAnnotateValidation:
    def test_no_issues_passes_through(self) -> None:
        assert annotate_validation("body", []) == "body"

    def test_with_issues_prepends_banner(self) -> None:
        out = annotate_validation("body", [ValidationIssue.TICKER_NOT_MENTIONED])
        assert "VALIDATION" in out
        assert "ticker_not_mentioned" in out
        assert out.endswith("body")
