"""Tearsheet data layer: STANCE/TLDR contract parsing and gauge math.

Free-text agents end their reports with two contract lines (spec §5.1)::

    STANCE: <Bullish | Bearish | Neutral>     (risk desk: Add | Trim | Hold)
    TLDR: <one sentence>

Structured-output agents (research manager, trader, portfolio manager) need
no contract: their stances derive from the rating lines their renderers
already emit (``**Recommendation**:`` / ``**Action**:`` / ``**Rating**:``).
Everything here is best-effort and never raises — a non-compliant report
degrades to ``None`` fields that render as placeholders.
"""

from __future__ import annotations

import re

from trading_cli.exporters.models import AgentResult

BULLISH = "Bullish"
BEARISH = "Bearish"
NEUTRAL = "Neutral"

#: Contract-line vocabulary → canonical stance. Risk debators answer in
#: position language (Add/Trim/Hold); 5-tier ratings map through the same
#: table so structured agents reuse it.
STANCE_ALIASES = {
    "bullish": BULLISH, "bearish": BEARISH, "neutral": NEUTRAL,
    "add": BULLISH, "trim": BEARISH, "hold": NEUTRAL,
    "buy": BULLISH, "overweight": BULLISH,
    "underweight": BEARISH, "sell": BEARISH,
}

_TLDR_MAX = 200
_THESIS_MAX = 400

_STANCE_RE = re.compile(
    r"^\s*\**STANCE\**\s*:\s*\**([A-Za-z]+)\**\s*$", re.IGNORECASE | re.MULTILINE
)
_TLDR_RE = re.compile(
    r"^\s*\**TLDR\**\s*:\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE
)
_CONTRACT_LINE_RE = re.compile(
    r"^[ \t]*\**(?:STANCE|TLDR)\**\s*:.*(?:\n|$)", re.IGNORECASE | re.MULTILINE
)
_CONVICTION_RE = re.compile(r"\*\*Conviction\*\*:\s*(\d{1,2})\s*/\s*10", re.IGNORECASE)
_EXEC_SUMMARY_RE = re.compile(
    r"\*\*Executive Summary\*\*:\s*(.+?)(?:\n\s*\n|\Z)", re.IGNORECASE | re.DOTALL
)
_SENTENCE_RE = re.compile(r"(.+?[.!?])(?:\s|$)")

#: Pipeline display order for the tearsheet table (agent key, display label).
TEARSHEET_AGENTS = (
    ("market_analyst", "Market analyst"),
    ("fundamentals_analyst", "Fundamentals analyst"),
    ("news_analyst", "News analyst"),
    ("social_media_analyst", "Social media analyst"),
    ("bull_researcher", "Bull researcher"),
    ("bear_researcher", "Bear researcher"),
    ("research_manager", "Research manager"),
    ("trader", "Trader"),
    ("aggressive_debator", "Aggressive risk"),
    ("conservative_debator", "Conservative risk"),
    ("neutral_debator", "Neutral risk"),
    ("portfolio_manager", "Portfolio manager"),
)

#: Structured agents: stance/TLDR sources in their rendered markdown.
_RATING_LINE_RES = {
    "research_manager": re.compile(r"\*\*Recommendation\*\*:\s*([A-Za-z]+)", re.IGNORECASE),
    "trader": re.compile(r"\*\*Action\*\*:\s*([A-Za-z]+)", re.IGNORECASE),
    "portfolio_manager": re.compile(r"\*\*Rating\*\*:\s*([A-Za-z]+)", re.IGNORECASE),
}
_RATIONALE_RES = {
    "research_manager": re.compile(
        r"\*\*Rationale\*\*:\s*(.+?)(?:\n\s*\n|\Z)", re.IGNORECASE | re.DOTALL
    ),
    "trader": re.compile(
        r"\*\*Reasoning\*\*:\s*(.+?)(?:\n\s*\n|\Z)", re.IGNORECASE | re.DOTALL
    ),
    "portfolio_manager": _EXEC_SUMMARY_RE,
}


def normalize_stance(word: str | None) -> str | None:
    """Map a stance/rating word to Bullish/Bearish/Neutral (None if unknown)."""
    if not word:
        return None
    return STANCE_ALIASES.get(word.strip().lower())


def extract_stance_tldr(text: str) -> tuple[str | None, str | None]:
    """Parse the LAST STANCE/TLDR contract lines in ``text``.

    Last-match-wins because debate histories concatenate multiple rounds,
    each ending with its own contract lines — the latest round is the
    agent's current position.
    """
    if not text:
        return None, None
    stances = _STANCE_RE.findall(text)
    tldrs = _TLDR_RE.findall(text)
    stance = normalize_stance(stances[-1]) if stances else None
    tldr = tldrs[-1].strip()[:_TLDR_MAX] if tldrs else None
    return stance, tldr


def strip_contract_lines(text: str) -> str:
    """Remove STANCE/TLDR lines so appendix prose doesn't repeat them."""
    if not text:
        return text
    return _CONTRACT_LINE_RE.sub("", text).rstrip()


def first_sentence(text: str, max_len: int = _TLDR_MAX) -> str | None:
    """Heuristic TLDR fallback: first sentence of the first real paragraph."""
    if not text:
        return None
    for para in text.split("\n\n"):
        clean = re.sub(r"[#*>`\[\]|]", "", para).strip()
        if len(clean) < 20:  # skip headings, table rows, noise
            continue
        m = _SENTENCE_RE.match(clean)
        return (m.group(1) if m else clean)[:max_len]
    return None


def extract_conviction(text: str) -> int | None:
    """Parse ``**Conviction**: n/10`` (1-10) from the PM's decision text."""
    if not text:
        return None
    m = _CONVICTION_RE.search(text)
    if not m:
        return None
    value = int(m.group(1))
    return value if 1 <= value <= 10 else None


def extract_thesis(text: str) -> str | None:
    """Tearsheet thesis: the PM's Executive Summary, else the first paragraph."""
    if not text:
        return None
    m = _EXEC_SUMMARY_RE.search(text)
    if m:
        return " ".join(m.group(1).split())[:_THESIS_MAX]
    return first_sentence(text, max_len=_THESIS_MAX)


def gauge_position(rows: list[AgentResult]) -> float:
    """Needle position 0..100 (0 = bearish, 100 = bullish); 50 with no data."""
    bulls = sum(1 for r in rows if r.stance == BULLISH)
    bears = sum(1 for r in rows if r.stance == BEARISH)
    total = sum(1 for r in rows if r.stance is not None)
    if total == 0:
        return 50.0
    return round(50.0 + 50.0 * (bulls - bears) / total, 1)


def build_tearsheet_rows(
    agent_texts: dict[str, str],
    cli_mapping: dict[str, str],
    statuses: dict[str, str] | None = None,
) -> list[AgentResult]:
    """One tearsheet row per pipeline agent, parsed best-effort from its text.

    ``statuses`` (agent key → completed/failed/skipped) comes from the
    aborted-run path; without it, status derives from text presence.
    """
    rows: list[AgentResult] = []
    for key, label in TEARSHEET_AGENTS:
        text = (agent_texts or {}).get(key) or ""
        status = (statuses or {}).get(key) or ("ok" if text.strip() else "empty")
        stance, tldr = extract_stance_tldr(text)
        if stance is None:
            rating_re = _RATING_LINE_RES.get(key)
            m = rating_re.search(text) if rating_re else None
            if m:
                stance = normalize_stance(m.group(1))
        if tldr is None:
            rationale_re = _RATIONALE_RES.get(key)
            m = rationale_re.search(text) if rationale_re else None
            if m:
                tldr = first_sentence(m.group(1))
        if tldr is None:
            tldr = first_sentence(text)
        rows.append(AgentResult(
            name=label, cli=cli_mapping.get(key), status=status,
            stance=stance, tldr=tldr,
        ))
    return rows
