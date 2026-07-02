"""HTML export: markdown → self-contained HTML document.

Security model: every byte of the markdown is LLM-generated and therefore
untrusted. Raw HTML is *disabled* at the parser level (``html=False`` makes
markdown-it-py escape inline/block HTML instead of passing it through), so
``<script>``, event-handler attributes, and other injection vectors render
as visible text. Defence in depth: the template carries a restrictive CSP
meta tag (no script/frame/object sources) and contains no JavaScript.
"""

from __future__ import annotations

import html as html_mod
from pathlib import Path

from markdown_it import MarkdownIt

from trading_cli.exporters.fsio import atomic_write_text
from trading_cli.exporters.models import RunResult, RunStatus
from trading_cli.exporters.tearsheet import (
    BULLISH,
    BEARISH,
    extract_conviction,
    extract_thesis,
    gauge_position,
)

# html=False is the sanitization switch: raw HTML in the (untrusted) LLM
# markdown is escaped, not emitted. linkify off: bare URLs stay text.
_MD = MarkdownIt("commonmark", {"html": False, "linkify": False}).enable("table")

# Reusable template. Inline stylesheet includes the print rules so the same
# file drives both screen viewing and the PDF backend's print rendering.
_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy"
      content="default-src 'none'; style-src 'unsafe-inline'; img-src data:">
<title>{title}</title>
<style>
:root {{
  --ink: #1b1f24;
  --muted: #57606a;
  --rule: #d0d7de;
  --accent: #0a3069;
  --warn-bg: #fff8c5;
  --warn-edge: #d4a72c;
}}
* {{ box-sizing: border-box; }}
body {{
  margin: 0;
  padding: 2.5rem 1.5rem;
  color: var(--ink);
  font: 16px/1.6 Georgia, "Times New Roman", "Noto Serif CJK TC", serif;
  background: #f6f8fa;
}}
main.report {{
  max-width: 52rem;
  margin: 0 auto;
  background: #ffffff;
  border: 1px solid var(--rule);
  border-radius: 6px;
  padding: 3rem 3.5rem;
}}
h1, h2, h3 {{
  font-family: "Segoe UI", "Helvetica Neue", "Noto Sans CJK TC", sans-serif;
  line-height: 1.25;
  color: var(--accent);
}}
h1 {{ font-size: 1.7rem; border-bottom: 2px solid var(--rule); padding-bottom: .5rem; }}
h2 {{ font-size: 1.25rem; margin-top: 2.2rem; }}
table {{
  border-collapse: collapse;
  width: 100%;
  margin: 1rem 0;
  font-family: "Segoe UI", "Helvetica Neue", "Noto Sans CJK TC", sans-serif;
  font-size: .9rem;
}}
th, td {{ border: 1px solid var(--rule); padding: .4rem .6rem; text-align: left; }}
th {{ background: #f6f8fa; }}
blockquote {{
  margin: 1rem 0;
  padding: .6rem 1rem;
  background: var(--warn-bg);
  border-left: 4px solid var(--warn-edge);
  color: var(--muted);
}}
code {{
  font-family: Consolas, "Cascadia Mono", monospace;
  font-size: .88em;
  background: #f6f8fa;
  padding: .1em .3em;
  border-radius: 3px;
}}
hr {{ border: 0; border-top: 1px solid var(--rule); margin: 2rem 0; }}
.tearsheet {{
  max-width: 52rem;
  margin: 0 auto 1.5rem auto;
  background: #ffffff;
  border: 1px solid var(--rule);
  border-radius: 8px;
  padding: 1.5rem;
}}
.verdict-strip {{
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 1rem;
  padding: 0.6rem 1rem;
  background: #f4f6f8;
  border-radius: 6px;
}}
.verdict-strip .verdict {{ font-size: 1.5rem; font-weight: bold; }}
.gauge {{
  position: relative;
  width: 140px;
  height: 8px;
  border-radius: 4px;
  background: linear-gradient(90deg, #9d2f2f, #d4a72c, #0a6e3c);
}}
.gauge .needle {{
  position: absolute;
  top: -3px;
  width: 2px;
  height: 14px;
  background: var(--ink);
}}
.tearsheet .thesis {{ margin: 0.9rem 0; }}
table.tearsheet-table {{ width: 100%; border-collapse: collapse; font-size: 0.9rem; }}
table.tearsheet-table th, table.tearsheet-table td {{
  border-bottom: 1px solid var(--rule);
  padding: 0.3rem 0.5rem;
  text-align: left;
}}
.ts-columns {{ display: flex; gap: 0.8rem; margin-top: 0.9rem; }}
.ts-col {{ flex: 1; border: 1px solid var(--rule); border-radius: 6px; padding: 0.6rem; }}
.ts-col.bull {{ background: #f2f9f5; }}
.ts-col.bear {{ background: #faf3f3; }}
.ts-footer {{
  margin-top: 0.9rem;
  padding-top: 0.5rem;
  border-top: 1px solid var(--rule);
  color: var(--muted);
  font-size: 0.8rem;
}}
.banner {{ padding: 0.7rem 1rem; border-radius: 6px; margin-bottom: 0.9rem; }}
.banner-warn {{ background: var(--warn-bg); border-left: 4px solid var(--warn-edge); }}
.banner-failed {{ background: #fdecea; border-left: 4px solid #9d2f2f; }}
@page {{ size: A4; margin: 14mm; }}
@media print {{
  body {{ background: #ffffff; padding: 0; font-size: 11pt; }}
  main.report {{ border: 0; border-radius: 0; padding: 0; max-width: none; }}
  h2 {{ break-after: avoid; }}
  table, blockquote {{ break-inside: avoid; }}
  a {{ color: inherit; text-decoration: none; }}
  .tearsheet {{ border: 0; padding: 0; page-break-after: always; }}
  main.report h2 {{ break-before: page; }}
}}
</style>
</head>
<body>
{tearsheet}
<main class="report">
{body}
</main>
</body>
</html>
"""


_STANCE_COLORS = {"Bullish": "#0a6e3c", "Bearish": "#9d2f2f", "Neutral": "#57606a"}
_PLACEHOLDER = "—"


def _esc(value: object) -> str:
    return html_mod.escape(str(value))


def _banner_html(result: RunResult) -> str:
    """One banner, highest severity wins: failed > partial > degraded."""
    if result.status == RunStatus.FAILED or not result.decision.rating:
        reasons = "; ".join(result.warnings) or "the run produced no decision"
        return (
            '<div class="banner banner-failed"><strong>Run failed — no tearsheet.'
            f"</strong> {_esc(reasons)}<br>"
            "Diagnose with <code>trading-cli doctor --canary</code>, then re-run."
            "</div>"
        )
    failed = [r.name for r in result.tearsheet if r.status in ("failed", "error")]
    empty = [r.name for r in result.tearsheet if r.status == "empty"]
    has_content = any(r.status in ("ok", "completed") for r in result.tearsheet)
    if failed or (empty and has_content):
        parts = []
        if failed:
            parts.append(f"failed agents — {', '.join(failed)}")
        if empty and has_content:
            parts.append(f"no output — {', '.join(empty)}")
        return (
            '<div class="banner banner-warn"><strong>Partial run:</strong> '
            f"{_esc('; '.join(parts))}. Their rows show no stance."
            "</div>"
        )
    subs = [
        f"{agent}: {requested}→{result.effective_providers.get(agent)}"
        for agent, requested in sorted(result.requested_providers.items())
        if result.effective_providers.get(agent) not in (None, requested)
    ]
    if subs:
        return (
            '<div class="banner banner-warn"><strong>Degraded providers:</strong> '
            f"{_esc('; '.join(subs))}.</div>"
        )
    return ""


def _tearsheet_rows_html(result: RunResult) -> str:
    cells = []
    for row in result.tearsheet:
        colour = _STANCE_COLORS.get(row.stance or "", "var(--muted)")
        stance = row.stance or ("failed" if row.status in ("failed", "error")
                                else _PLACEHOLDER)
        cells.append(
            "<tr>"
            f"<td>{_esc(row.name)}</td>"
            f'<td style="color:{colour}">{_esc(stance)}</td>'
            f"<td>{_esc(row.tldr or _PLACEHOLDER)}</td>"
            "</tr>"
        )
    return "".join(cells)


def render_tearsheet(result: RunResult) -> str:
    """Render the page-1 tearsheet block (spec §5.4).

    Failed runs render only the failure banner — no table pretending there
    is content (spec 'honest states')."""
    banner = _banner_html(result)
    if result.status == RunStatus.FAILED or not result.decision.rating:
        return f'<div class="tearsheet">{banner}</div>'

    rating = result.decision.rating or _PLACEHOLDER
    conviction = extract_conviction(result.decision.text)
    conviction_html = (
        f'<span class="conviction">Conviction {conviction}/10</span>'
        if conviction is not None else ""
    )
    pos = gauge_position(result.tearsheet)
    thesis = extract_thesis(result.decision.text)
    thesis_html = (
        f'<p class="thesis"><strong>Thesis.</strong> {_esc(thesis)}</p>'
        if thesis else ""
    )
    bulls = [r for r in result.tearsheet if r.stance == BULLISH and r.tldr]
    bears = [r for r in result.tearsheet if r.stance == BEARISH and r.tldr]

    def _points(rows):
        return "".join(f"<div>• {_esc(r.tldr)}</div>" for r in rows[:3]) or (
            f"<div>{_PLACEHOLDER}</div>")

    providers = sorted({r.cli for r in result.tearsheet if r.cli})
    footer = (
        f"Providers: {_esc(', '.join(providers) or _PLACEHOLDER)} · "
        f"run {_esc(result.run_id)} · full analysis in the appendix pages"
    )
    return (
        f'<div class="tearsheet">{banner}'
        '<div class="verdict-strip">'
        f'<div><span class="verdict">{_esc(result.ticker)} · {_esc(rating)}</span> '
        f"{conviction_html}</div>"
        f'<div class="gauge"><span class="needle" style="left:{pos}%"></span></div>'
        "</div>"
        f"{thesis_html}"
        '<table class="tearsheet-table">'
        "<tr><th>Agent</th><th>Stance</th><th>Key takeaway</th></tr>"
        f"{_tearsheet_rows_html(result)}"
        "</table>"
        '<div class="ts-columns">'
        f'<div class="ts-col bull"><strong>Top bull points</strong>{_points(bulls)}</div>'
        f'<div class="ts-col bear"><strong>Top bear points</strong>{_points(bears)}</div>'
        "</div>"
        f'<div class="ts-footer">{footer}</div>'
        "</div>"
    )


def render_html(report_markdown: str, title: str,
                result: RunResult | None = None) -> str:
    """Render untrusted report markdown into a standalone HTML document."""
    body = _MD.render(report_markdown)
    tearsheet = render_tearsheet(result) if result is not None else ""
    return _TEMPLATE.format(title=html_mod.escape(title), tearsheet=tearsheet,
                            body=body)


def export_html(report_markdown: str, title: str, dest: Path,
                result: RunResult | None = None) -> Path:
    """Render and atomically write the HTML artifact."""
    atomic_write_text(dest, render_html(report_markdown, title, result))
    return dest
