"""HTML exporter: template shape and untrusted-markdown sanitization."""

from __future__ import annotations

from pathlib import Path

from trading_cli.exporters.html import export_html, render_html
from trading_cli.exporters.models import AgentResult, Decision, RunResult, RunStatus


class TestTemplate:
    def test_document_skeleton(self) -> None:
        html = render_html("# Hello", "NVDA report")
        assert html.startswith("<!DOCTYPE html>")
        assert '<meta charset="utf-8">' in html
        assert "<title>NVDA report</title>" in html
        assert "<h1>Hello</h1>" in html
        assert "</html>" in html

    def test_title_is_escaped(self) -> None:
        html = render_html("body", 'X < & > "Y" report')
        assert "<title>X &lt; &amp; &gt; &quot;Y&quot; report</title>" in html

    def test_print_stylesheet_present(self) -> None:
        assert "@media print" in render_html("x", "t")

    def test_no_scripts_in_template(self) -> None:
        assert "<script" not in render_html("plain text", "t")

    def test_markdown_table_renders(self) -> None:
        md = "| Key | Value |\n| --- | --- |\n| RSI | 71 |\n"
        html = render_html(md, "t")
        assert "<table>" in html
        assert "<td>RSI</td>" in html

    def test_unicode_content_preserved(self) -> None:
        html = render_html("僅供研究參考，並非投資建議。", "報告")
        assert "僅供研究參考" in html
        assert "<title>報告</title>" in html


class TestSanitization:
    def test_script_tag_escaped(self) -> None:
        html = render_html("hello <script>alert(1)</script> world", "t")
        assert "<script>" not in html
        assert "&lt;script&gt;" in html

    def test_html_block_escaped(self) -> None:
        html = render_html("<div onclick=alert(1)>\nclick me\n</div>", "t")
        assert "<div onclick" not in html
        assert "&lt;div onclick" in html

    def test_event_handler_attribute_escaped(self) -> None:
        html = render_html('inline <img src="x" onerror="alert(1)"> image', "t")
        assert "<img" not in html
        assert "&lt;img" in html

    def test_javascript_link_not_rendered_as_href(self) -> None:
        html = render_html("[click](javascript:alert(1))", "t")
        assert 'href="javascript:' not in html

    def test_regular_link_still_renders(self) -> None:
        html = render_html("[docs](https://example.com/x)", "t")
        assert '<a href="https://example.com/x">docs</a>' in html


def test_export_html_writes_file(tmp_path: Path) -> None:
    dest = tmp_path / "run" / "report.html"
    result = export_html("# Report\n\ncontent", "TSM (2026-07-02)", dest)
    assert result == dest
    body = dest.read_text(encoding="utf-8")
    assert body.startswith("<!DOCTYPE html>")
    assert "<h1>Report</h1>" in body


def _tearsheet_result(status=RunStatus.COMPLETE, rating="BUY", rows=None,
                      requested=None, effective=None, warnings=None) -> RunResult:
    if rows is None:
        rows = [
            AgentResult(name="Market analyst", cli="codex", stance="Bullish",
                        tldr="Golden cross held."),
            AgentResult(name="Bear researcher", cli="claude", stance="Bearish",
                        tldr="Cycle peak priced in."),
            AgentResult(name="Bull researcher", cli="claude", stance="Bullish",
                        tldr="AI memory supercycle is early."),
        ]
    return RunResult(
        run_id="20260702T000000-cafe", ticker="MU", as_of="2026-07-02",
        status=status,
        decision=Decision(rating=rating, text=(
            "**Rating**: Buy\n\n**Executive Summary**: Enter staged; cap at "
            "4%.\n\n**Conviction**: 7/10\n")),
        tearsheet=rows,
        requested_providers=requested or {},
        effective_providers=effective or {},
        warnings=warnings or [],
    )


class TestTearsheetBlock:
    def test_complete_run_renders_tearsheet(self) -> None:
        html = render_html("# Report", "MU", result=_tearsheet_result())
        assert 'class="tearsheet"' in html
        assert "MU" in html and "BUY" in html
        assert "Enter staged; cap at 4%." in html
        assert "7/10" in html
        assert "Golden cross held." in html
        assert "Bear researcher" in html

    def test_gauge_needle_position_rendered(self) -> None:
        # 2 bullish, 1 bearish, 0 neutral → 50 + 50*(1/3) = 66.7
        html = render_html("# R", "t", result=_tearsheet_result())
        assert "left:66.7%" in html

    def test_llm_text_is_escaped(self) -> None:
        rows = [AgentResult(name="Market analyst", stance="Bullish",
                            tldr='<script>alert(1)</script>')]
        html = render_html("# R", "t", result=_tearsheet_result(rows=rows))
        assert "<script>" not in html
        assert "&lt;script&gt;" in html

    def test_placeholder_row_renders_dashes(self) -> None:
        rows = [AgentResult(name="News analyst", stance=None, tldr=None)]
        html = render_html("# R", "t", result=_tearsheet_result(rows=rows))
        assert "—" in html

    def test_no_result_no_tearsheet(self) -> None:
        assert 'class="tearsheet"' not in render_html("# R", "t")

    def test_page_css_present(self) -> None:
        assert "@page" in render_html("# R", "t")


class TestTearsheetBanners:
    def test_failed_run_shows_failure_notice_not_table(self) -> None:
        html = render_html("# R", "t", result=_tearsheet_result(
            status=RunStatus.FAILED, rating=None,
            warnings=["provider preflight failed: gemini: exit 1"]))
        assert "banner-failed" in html
        assert "doctor --canary" in html
        assert '<table class="tearsheet-table"' not in html

    def test_partial_run_names_failed_agents(self) -> None:
        rows = [AgentResult(name="News analyst", status="failed"),
                AgentResult(name="Market analyst", stance="Bullish", tldr="x.")]
        html = render_html("# R", "t", result=_tearsheet_result(rows=rows))
        assert "banner-warn" in html
        assert "News analyst" in html

    def test_degraded_run_lists_substitutions(self) -> None:
        html = render_html("# R", "t", result=_tearsheet_result(
            requested={"news_analyst": "gemini"},
            effective={"news_analyst": "claude"}))
        assert "banner-warn" in html
        assert "gemini" in html and "claude" in html

    def test_healthy_run_has_no_banner(self) -> None:
        html = render_html("# R", "t", result=_tearsheet_result())
        assert 'class="banner' not in html

    def test_mixed_empty_and_ok_rows_names_empty_agent(self) -> None:
        rows = [AgentResult(name="Social media analyst", status="empty"),
                AgentResult(name="Market analyst", status="ok",
                            stance="Bullish", tldr="x.")]
        html = render_html("# R", "t", result=_tearsheet_result(rows=rows))
        assert "banner-warn" in html
        assert "Social media analyst" in html

    def test_all_empty_rows_have_no_banner(self) -> None:
        rows = [AgentResult(name="Social media analyst", status="empty"),
                AgentResult(name="Market analyst", status="empty")]
        html = render_html("# R", "t", result=_tearsheet_result(rows=rows))
        assert 'class="banner' not in html
