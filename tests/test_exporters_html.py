"""HTML exporter: template shape and untrusted-markdown sanitization."""

from __future__ import annotations

from pathlib import Path

from trading_cli.exporters.html import export_html, render_html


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
