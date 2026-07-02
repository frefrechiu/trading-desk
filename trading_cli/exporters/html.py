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
@media print {{
  body {{ background: #ffffff; padding: 0; font-size: 11pt; }}
  main.report {{ border: 0; border-radius: 0; padding: 0; max-width: none; }}
  h2 {{ break-after: avoid; }}
  table, blockquote {{ break-inside: avoid; }}
  a {{ color: inherit; text-decoration: none; }}
}}
</style>
</head>
<body>
<main class="report">
{body}
</main>
</body>
</html>
"""


def render_html(report_markdown: str, title: str) -> str:
    """Render untrusted report markdown into a standalone HTML document."""
    body = _MD.render(report_markdown)
    return _TEMPLATE.format(title=html_mod.escape(title), body=body)


def export_html(report_markdown: str, title: str, dest: Path) -> Path:
    """Render and atomically write the HTML artifact."""
    atomic_write_text(dest, render_html(report_markdown, title))
    return dest
