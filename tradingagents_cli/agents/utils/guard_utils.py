"""Evidence Quality Guard — detect degraded analyst outputs and gate trading signals.

The trading-agents pipeline can produce reports that LOOK complete but
contain scaffolding ("I'm ready", "Tools are not wired"), tool-failure
messages, codebase summaries, or text about the wrong ticker. Without a
guard, those degraded inputs propagate into trustworthy-looking BUY/SELL
decisions — the worst possible failure mode for a research tool.

Public API (per /octo:embrace spec):

    - looks_like_scaffolding(text)
    - is_ticker_specific_report(text, ticker)
    - evidence_quality_score(text, ticker)
    - classify_report_direction(text)
    - classify_report_strength(text)
    - summarize_evidence_quality(reports, ticker)
    - calculate_signal_confidence(evidence_summary)
    - determine_allowed_signal(evidence_summary)
    - should_block_directional_signal(reports, ticker, min_valid_reports=2)
    - build_no_actionable_signal_response(ticker, degraded_summary)

Plus legacy backward-compat:

    - should_abstain_from_research(reports, threshold=2)  # used by bull/bear researchers
    - SCAFFOLDING_PHRASES (legacy plain-string list)
    - MIN_REPORT_LENGTH (legacy length floor)

Signal scale:

    STRONG_BUY > BUY > HOLD > SELL > STRONG_SELL
    INSUFFICIENT_EVIDENCE  ← the escape hatch when evidence is weak

Threshold defaults (Discover/Define/Debate iterations):

    confidence < 45 OR valid_reports < 2 OR overall_quality < 0.45
                                    → INSUFFICIENT_EVIDENCE
    45 ≤ confidence < 60 + dir      → HOLD (with directional hint)
    60 ≤ confidence < 80 + dir      → BUY / SELL
    confidence ≥ 80 + dir           → STRONG_BUY / STRONG_SELL
    direction in {neutral, split, unknown} → HOLD (any confidence)
    wrong-ticker-risk + directional → BLOCK (force INSUFFICIENT_EVIDENCE)

Hysteresis: promotion requires +2 over the demote line (47 / 62 / 82) so
identical reruns don't flip-flop.

V2 backlog (deferred):
    - Agent-type-specific score profiles (sentiment vs fundamentals)
    - Asset-class-aware financial vocabulary (crypto/REITs/commodities)
    - Hot-reload of pattern lists from config
"""

from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass
from typing import Iterable, Literal

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Public types
# ---------------------------------------------------------------------------

Direction = Literal["bullish", "bearish", "neutral", "unknown"]
Strength = Literal["strong", "moderate", "weak", "unknown"]
AllowedSignal = Literal[
    "STRONG_BUY", "BUY", "HOLD", "SELL", "STRONG_SELL", "INSUFFICIENT_EVIDENCE"
]


# ---------------------------------------------------------------------------
# Pattern banks
# ---------------------------------------------------------------------------

# Legacy plain-string list (kept for API compatibility with prior callers).
SCAFFOLDING_PHRASES: list[str] = [
    "interactive prompt didn't render",
    "wait for your direction",
    "how would you like me to proceed",
    "i'm ready",
    "what would you like me to work on",
    "completed my initial research",
    "thorough understanding of the project",
    "thorough understanding of the multi-agent",
    "bind_tools is a no-op",
    "please provide the ticker",
    "how would you like to proceed",
]

# Legacy length floor.
MIN_REPORT_LENGTH = 150

# Modern position-aware scaffolding regex bank (case-insensitive).
SCAFFOLDING_PATTERNS: list[str] = [
    r"\bi'?m ready\b",
    r"\bready[.,!?]?\s*what would you like me to work on\b",
    r"\bwhat would you like me to work on\b",
    r"\bhow can i (?:assist|help)\b",
    r"\bwhat can i help (?:you )?with\b",
    r"\bhow would you like me to proceed\b",
    r"\bhow would you like to proceed\b",
    r"\binteractive prompt didn'?t render\b",
    r"\bwait for your direction\b",
    r"\btools? (?:are|is) not wired into this environment\b",
    r"\btoolsearch returns no matches\b",
    r"\bbind_tools\b.*\bno-?op\b",
    r"\bprovider does not support with_structured_output\b",
    r"\bwebsearch permission denied\b",
    r"\bno data retrieved\b",
    r"\bno relevant data retrieved\b",
    r"\bdata needs verification\b",
    r"\busing stale model knowledge\b",
    r"\bi do not have access to (?:current|live)\b",
    r"\bi can(?:not|'t) access (?:current|live|real-time)\b",
    r"\bnetwork access is restricted\b",
    r"\btooling is unavailable\b",
    r"\bno tools available\b",
    r"\bsearch tool unavailable\b",
    r"\bbrowser tool unavailable\b",
    r"\btool call failed\b",
    r"\bfailed to retrieve\b",
    r"\bunable to retrieve\b",
    r"\bunable to browse\b",
    r"\bplease provide more context\b",
    r"\bi need more information\b",
    r"\bi need the ticker\b",
    r"\bi cannot verify current market data\b",
    r"\bas an ai (?:assistant|language model)\b",
    r"\blanggraph (?:topology|graph|state)\b",
    r"\bcli wrappers?\b",
    r"\bcodebase summar(?:y|ies)\b",
    r"\bpython imports?\b",
    r"\bcompleted my initial research\b",
    r"\bthorough understanding of the (?:project|multi-?agent)\b",
    r"\bplease provide the ticker\b",
]

# Explicit abstention phrases — process-quality HIGH but evidence-quality
# ZERO. An agent saying "DATA UNAVAILABLE — analyst abstains" did the
# right thing (refused to fabricate) but provides no evidence to drive a
# directional signal. Distinct from scaffolding (which is "I'm ready" /
# "tools not wired" — the agent didn't even try).
ABSTENTION_PATTERNS: list[str] = [
    r"\bdata unavailable\b",
    r"\bdata (?:is|was) unavailable\b",
    r"\banalyst abstains?\b",
    r"\bi am abstaining\b",
    r"\bi'?m abstaining\b",
    r"\babstaining from (?:this round|this debate|forming)\b",
    r"\bi am unable to (?:provide|verify|confirm|retrieve)\b",
    r"\bunable to retrieve data\b",
    r"\bcannot retrieve (?:data|the data|relevant)\b",
    r"\btools (?:are|is) unavailable\b",
    r"\binsufficient (?:or degraded )?data\b",
    r"\bno reliable data\b",
    r"\bunable to access (?:data|tools|sources)\b",
    r"\bevidence is insufficient\b",
    r"\bawaiting valid (?:analyst|data|inputs?)\b",
]


# Financial vocabulary used by the ticker-specific check.
FINANCIAL_VOCAB: list[str] = [
    "revenue", "net income", "operating income", "ebit", "ebitda", "eps",
    "diluted eps", "gross margin", "operating margin", "free cash flow",
    "cash flow", "fcf", "capex", "opex", "guidance", "valuation", "multiple",
    "p/e", "ev/ebitda", "price target", "backlog", "bookings", "gross profit",
    "balance sheet", "cash position", "debt", "buyback", "dividend",
    "market share", "datacenter", "foundry", "wafer", "ai demand", "inventory",
    "pricing", "utilization", "orders", "unit growth", "margin expansion",
    "yoy", "qoq", "consensus estimate", "analyst day", "earnings call",
]

BULLISH_PATTERNS: list[str] = [
    r"\bbuy\b", r"\bstrong buy\b", r"\boutperform\b", r"\boverweight\b",
    r"\bpositive catalyst\b", r"\bupside\b", r"\bbeats? (?:expectations|consensus)\b",
    r"\bmargin expansion\b", r"\bstrong fundamentals\b", r"\bundervalued\b",
    r"\baccelerating growth\b", r"\bmarket share gains?\b", r"\bconstructive\b",
    r"\baccumulate\b", r"\bbullish\b",
]

BEARISH_PATTERNS: list[str] = [
    r"\bsell\b", r"\bstrong sell\b", r"\bunderperform\b", r"\bunderweight\b",
    r"\bwarning signs?\b", r"\bheadwinds?\b", r"\bdeteriorating\b",
    r"\bdownside\b", r"\bovervalued\b", r"\bmargin pressure\b",
    r"\bslowing growth\b", r"\bdemand weakness\b", r"\brisk to guidance\b",
    r"\btrim\b", r"\bbearish\b",
]

NEUTRAL_PATTERNS: list[str] = [
    r"\bhold\b", r"\bneutral\b", r"\bmixed\b", r"\bbalanced\b",
    r"\bwait and see\b", r"\brange-?bound\b", r"\bfairly valued\b",
    r"\bstable outlook\b",
]

STRONG_PATTERNS: list[str] = [
    r"\bstrong\b", r"\brobust\b", r"\bcompelling\b", r"\bhigh conviction\b",
    r"\bclear evidence\b", r"\bwell-supported\b", r"\bdefinitive\b",
]

MODERATE_PATTERNS: list[str] = [
    r"\bmoderate\b", r"\bmodest\b", r"\breasonable\b", r"\bbase case\b",
    r"\bmixed evidence\b",
]

WEAK_PATTERNS: list[str] = [
    r"\bweak\b", r"\btentative\b", r"\blimited evidence\b", r"\bmarginal\b",
    r"\blow conviction\b", r"\buncertain\b", r"\bspeculative\b",
]

DATE_PATTERNS: list[str] = [
    r"\bQ[1-4]\s+20\d{2}\b",
    r"\bFY\s?20\d{2}\b",
    r"\b(?:fiscal\s+)?20\d{2}\b",
    r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\s+\d{1,2}(?:,\s+\d{4})?\b",
    r"\b\d{4}-\d{2}-\d{2}\b",
]

NUMBER_PATTERN = re.compile(
    r"(?ix)"
    r"(?:\$ ?\d[\d,]*(?:\.\d+)?(?:[mbtk]|bn|mn)?)|"
    r"(?:\b\d+(?:\.\d+)?%\b)|"
    r"(?:\b\d+(?:\.\d+)?x\b)|"
    r"(?:\b\d[\d,]*(?:\.\d+)?\s*(?:million|billion|trillion)\b)"
)

DEFAULT_ALIAS_MAP: dict[str, list[str]] = {
    "TSM": ["Taiwan Semiconductor", "Taiwan Semiconductor Manufacturing", "2330.TW", "TSMC"],
    "NVDA": ["NVIDIA"],
    "AMD": ["Advanced Micro Devices"],
    "GOOGL": ["Alphabet"],
    "GOOG": ["Alphabet"],
    "META": ["Meta", "Meta Platforms"],
    "BRK.B": ["Berkshire Hathaway", "BRK B", "BRK-B"],
    "BRK.A": ["Berkshire Hathaway", "BRK A", "BRK-A"],
    "INTC": ["Intel"],
    "MSFT": ["Microsoft"],
    "AAPL": ["Apple"],
    "TSLA": ["Tesla"],
    "MU": ["Micron"],
}

# Word-boundary regex (debate-D fix): "pm" raw substring would falsely
# match "spam_filter", "equipment_monitor", etc.
#
# NOTE: bull_researcher and bear_researcher are intentionally NOT in this
# set. They self-gate via the legacy ``should_abstain_from_research``
# helper invoked inside their factories — when their inputs are degraded
# they emit an abstention themselves. Including them in this set would
# double-block, since ``should_block_directional_signal`` would also fire.
PM_RELEVANT_AGENT_RE = re.compile(
    r"(?:^|[_\-\s])(pm|portfolio_manager|portfolio|decision|synth|synthesis"
    r"|summary|final|trader|research_manager)(?:$|[_\-\s])",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Tunables (dataclass so tests can override with a frozen instance)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GuardConfig:
    """Tunable thresholds. Defaults chosen via the embrace iterations."""

    short_doc_chars: int = 900
    early_window_chars: int = 600
    high_density_pct: float = 0.03
    medium_doc_chars: int = 1800

    min_ticker_mentions: int = 2
    min_ticker_density: float = 0.002
    fallback_ticker_mentions: int = 4
    min_financial_vocab_hits: int = 3

    hallucination_min_score: float = 0.45
    hallucination_max_density: float = 0.001

    weight_ticker: float = 0.30
    weight_financial: float = 0.25
    weight_numbers: float = 0.15
    weight_dates: float = 0.10
    weight_length: float = 0.10
    weight_specificity_bonus: float = 0.10
    scaffolding_penalty: float = 0.45

    sat_ticker_mentions: float = 3.0
    sat_financial_hits: float = 6.0
    sat_numbers_hits: float = 6.0
    sat_dates_hits: float = 3.0
    sat_length_chars: float = 2500.0

    valid_score_threshold: float = 0.45
    consensus_majority: float = 0.60
    block_min_quality: float = 0.45

    insufficient_below: int = 45
    insufficient_promote_above: int = 47
    buy_sell_below: int = 60
    buy_sell_promote_above: int = 62
    strong_below: int = 80
    strong_promote_above: int = 82


DEFAULT_CONFIG = GuardConfig()


@dataclass
class ReportAssessment:
    score: float
    direction: Direction
    strength: Strength
    scaffolding_flag: bool
    abstained: bool
    ticker_mentions: int
    ticker_density: float
    financial_term_hits: int
    numbers_hits: int
    dates_hits: int
    length_chars: int
    word_count: int
    valid: bool
    wrong_ticker_risk: bool
    pm_relevant: bool


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _count_pattern_matches(patterns: Iterable[str], text: str) -> int:
    return sum(len(re.findall(p, text, flags=re.IGNORECASE)) for p in patterns)


def _unique_term_hits(terms: Iterable[str], text: str) -> int:
    n = 0
    for term in terms:
        if re.search(rf"\b{re.escape(term)}\b", text, flags=re.IGNORECASE):
            n += 1
    return n


def _ticker_aliases(ticker: str) -> list[str]:
    clean = (ticker or "").upper().strip()
    if not clean:
        return []
    aliases = {clean}
    aliases.update(DEFAULT_ALIAS_MAP.get(clean, []))
    return sorted(aliases)


def _ticker_mentions(text: str, ticker: str) -> int:
    n = 0
    for alias in _ticker_aliases(ticker):
        n += len(re.findall(rf"\b{re.escape(alias)}\b", text, flags=re.IGNORECASE))
    return n


def _word_count(text: str) -> int:
    return len(re.findall(r"\w+", text or ""))


def _ticker_density(text: str, ticker: str) -> float:
    wc = _word_count(text)
    if wc <= 0:
        return 0.0
    return _ticker_mentions(text, ticker) / wc


def _is_pm_relevant(agent_name: str) -> bool:
    if not agent_name:
        return False
    return PM_RELEVANT_AGENT_RE.search(agent_name) is not None


# ---------------------------------------------------------------------------
# Core public API
# ---------------------------------------------------------------------------


def looks_like_abstention(text: str) -> bool:
    """Detect a clean abstention message — "DATA UNAVAILABLE / analyst abstains".

    Process-quality is HIGH (the agent refused to fabricate); evidence-
    quality is ZERO (no ticker-specific data to act on). Distinct from
    scaffolding which is "I'm ready" / "tools not wired" — the agent
    never tried.

    The user-facing diagnostic distinguishes the two: rerunning won't
    help if data is genuinely unavailable; rerunning DOES help if the
    agent was just stuck in a "ready" loop.
    """
    if not text or not isinstance(text, str):
        return False

    has_marker = False
    for pattern in ABSTENTION_PATTERNS:
        if re.search(pattern, text, re.IGNORECASE):
            has_marker = True
            break

    if not has_marker:
        return False

    # Option 2: Marker + low number density.
    # An explicit abstention report might describe what WOULD be reported
    # (lots of financial vocab) but won't have actual figures.
    return len(NUMBER_PATTERN.findall(text)) <= 2


def looks_like_scaffolding(
    text: str,
    *,
    config: GuardConfig = DEFAULT_CONFIG,
) -> bool:
    """Detect LLM setup chatter / tool-failure noise.

    Position-aware (per gemini risk #2 mitigation): a SINGLE match in the
    first/last ``early_window_chars`` of a long document is treated as
    conversational filler. Multiple early hits, mid-body hits, OR short
    documents trip the block.
    """
    if text is None or not isinstance(text, str):
        return True
    text = text.strip()
    if not text:
        return True

    # Legacy compatibility: simple substring scan for the tiny legacy phrase
    # list keeps existing tests / callers working even if the modern regex
    # patterns somehow miss something.
    text_lower = text.lower()
    has_legacy_phrase = any(p in text_lower for p in SCAFFOLDING_PHRASES)

    matches = []
    for pattern in SCAFFOLDING_PATTERNS:
        matches.extend(re.finditer(pattern, text, flags=re.IGNORECASE))

    if not matches and not has_legacy_phrase:
        # Brevity heuristic from the legacy implementation.
        if len(text) < MIN_REPORT_LENGTH:
            if any(w in text_lower for w in ("ready", "proceed", "waiting")):
                return True
        return False

    doc_len = len(text)
    matched_chars = sum(m.end() - m.start() for m in matches)
    early_hits = sum(
        1 for m in matches
        if m.start() < config.early_window_chars
        or m.start() > (doc_len - config.early_window_chars)
    )
    density = matched_chars / max(doc_len, 1)
    mid_body_hits = len(matches) - early_hits

    if doc_len < config.short_doc_chars and (matches or has_legacy_phrase):
        return True
    if early_hits >= 2:
        return True
    if density >= config.high_density_pct:
        return True
    if early_hits >= 1 and doc_len < config.medium_doc_chars:
        return True
    if mid_body_hits >= 1 and density >= config.high_density_pct / 3:
        return True
    return False


def is_ticker_specific_report(
    text: str,
    ticker: str,
    *,
    config: GuardConfig = DEFAULT_CONFIG,
) -> bool:
    """Returns True iff the text discusses ``ticker`` substantively."""
    text = (text or "").strip()
    if not text or looks_like_scaffolding(text, config=config):
        return False

    mentions = _ticker_mentions(text, ticker)
    density = _ticker_density(text, ticker)
    financial = _unique_term_hits(FINANCIAL_VOCAB, text)

    by_count_and_density = (
        mentions >= config.min_ticker_mentions
        and density >= config.min_ticker_density
    )
    by_high_count = mentions >= config.fallback_ticker_mentions
    if not (by_count_and_density or by_high_count):
        return False
    return financial >= config.min_financial_vocab_hits


def evidence_quality_score(
    text: str,
    ticker: str,
    *,
    config: GuardConfig = DEFAULT_CONFIG,
) -> float:
    text = (text or "").strip()
    if not text:
        return 0.0

    # Abstention = clean process, zero evidence. Score 0.
    if looks_like_abstention(text):
        return 0.0

    scaffolding = looks_like_scaffolding(text, config=config)
    mentions = _ticker_mentions(text, ticker)
    financial_hits = _unique_term_hits(FINANCIAL_VOCAB, text)
    numbers_hits = len(NUMBER_PATTERN.findall(text))
    dates_hits = _count_pattern_matches(DATE_PATTERNS, text)
    doc_len = len(text)

    if mentions == 0 and financial_hits == 0 and numbers_hits == 0 and dates_hits == 0:
        return 0.0

    ticker_score = min(mentions / config.sat_ticker_mentions, 1.0)
    financial_score = min(financial_hits / config.sat_financial_hits, 1.0)
    numbers_score = min(numbers_hits / config.sat_numbers_hits, 1.0)
    dates_score = min(dates_hits / config.sat_dates_hits, 1.0)
    length_score = min(doc_len / config.sat_length_chars, 1.0)
    specificity_bonus = 1.0 if is_ticker_specific_report(text, ticker, config=config) else 0.0

    raw = (
        config.weight_ticker * ticker_score
        + config.weight_financial * financial_score
        + config.weight_numbers * numbers_score
        + config.weight_dates * dates_score
        + config.weight_length * length_score
        + config.weight_specificity_bonus * specificity_bonus
    )

    if scaffolding:
        raw -= config.scaffolding_penalty

    return round(max(0.0, min(1.0, raw)), 4)


def classify_report_direction(
    text: str,
    *,
    config: GuardConfig = DEFAULT_CONFIG,
) -> Direction:
    text = (text or "").strip()
    if len(text) < 120 or looks_like_scaffolding(text, config=config):
        return "unknown"

    bull = _count_pattern_matches(BULLISH_PATTERNS, text)
    bear = _count_pattern_matches(BEARISH_PATTERNS, text)
    neutral = _count_pattern_matches(NEUTRAL_PATTERNS, text)

    if bull == 0 and bear == 0 and neutral == 0:
        return "unknown"
    if abs(bull - bear) <= 1 and neutral >= 1:
        return "neutral"
    if bull > bear and bull >= neutral + 1:
        return "bullish"
    if bear > bull and bear >= neutral + 1:
        return "bearish"
    if neutral >= max(bull, bear):
        return "neutral"
    if abs(bull - bear) <= 1:
        return "neutral"
    return "bullish" if bull > bear else "bearish"


def classify_report_strength(
    text: str,
    *,
    config: GuardConfig = DEFAULT_CONFIG,
) -> Strength:
    text = (text or "").strip()
    if len(text) < 120 or looks_like_scaffolding(text, config=config):
        return "unknown"

    strong = _count_pattern_matches(STRONG_PATTERNS, text)
    moderate = _count_pattern_matches(MODERATE_PATTERNS, text)
    weak = _count_pattern_matches(WEAK_PATTERNS, text)

    if strong == 0 and moderate == 0 and weak == 0:
        return "unknown"
    if strong > max(moderate, weak):
        return "strong"
    if weak > max(strong, moderate):
        return "weak"
    return "moderate"


def summarize_evidence_quality(
    reports: dict[str, str],
    ticker: str,
    *,
    config: GuardConfig = DEFAULT_CONFIG,
) -> dict:
    per_agent: dict[str, dict] = {}
    blockers: list[str] = []
    valid_directions: list[str] = []
    valid_strengths: list[str] = []
    scores: list[float] = []

    for agent, text in reports.items():
        score = evidence_quality_score(text, ticker, config=config)
        direction = classify_report_direction(text, config=config)
        strength = classify_report_strength(text, config=config)
        abstained = looks_like_abstention(text)
        # An abstention is NOT also tagged as scaffolding — it's a clean
        # intentional refusal, not a degraded one.
        scaffolding_flag = (
            False if abstained else looks_like_scaffolding(text, config=config)
        )
        mentions = _ticker_mentions(text, ticker)
        density = _ticker_density(text, ticker)
        financial_hits = _unique_term_hits(FINANCIAL_VOCAB, text)
        numbers_hits = len(NUMBER_PATTERN.findall(text))
        dates_hits = _count_pattern_matches(DATE_PATTERNS, text)
        # Per code-review fix: tighten the ``mentions`` upper bound to 1.
        # mentions <= 2 + density check would let a 2-mention competitor-
        # heavy report (e.g., 2 ticker mentions in 800-word Intel write-up,
        # density 0.0025 > 0.001) slip through. Only reports with ≤1
        # mention can credibly be "about a different ticker entirely".
        wrong_ticker_risk = (
            not abstained
            and score >= config.hallucination_min_score
            and density < config.hallucination_max_density
            and mentions <= 1
        )

        valid = (
            score >= config.valid_score_threshold
            and not scaffolding_flag
            and not abstained
            and mentions >= config.min_ticker_mentions
            and not wrong_ticker_risk
        )

        assessment = ReportAssessment(
            score=score,
            direction=direction,
            strength=strength,
            scaffolding_flag=scaffolding_flag,
            abstained=abstained,
            ticker_mentions=mentions,
            ticker_density=round(density, 6),
            financial_term_hits=financial_hits,
            numbers_hits=numbers_hits,
            dates_hits=dates_hits,
            length_chars=len(text or ""),
            word_count=_word_count(text),
            valid=valid,
            wrong_ticker_risk=wrong_ticker_risk,
            pm_relevant=_is_pm_relevant(agent),
        )
        per_agent[agent] = asdict(assessment)
        scores.append(score)

        if valid:
            if direction != "unknown":
                valid_directions.append(direction)
            if strength != "unknown":
                valid_strengths.append(strength)

        if abstained:
            blockers.append(
                f"{agent}: clean abstention — DATA UNAVAILABLE (no evidence to evaluate)"
            )
        elif scaffolding_flag:
            blockers.append(f"{agent}: scaffolding/setup chatter detected")
        elif wrong_ticker_risk:
            blockers.append(
                f"{agent}: high score but ticker barely mentioned "
                f"(density={density:.4f}) — likely wrong-ticker hallucination"
            )
        elif mentions < config.min_ticker_mentions:
            blockers.append(
                f"{agent}: only {mentions} ticker mention(s) "
                f"(need >= {config.min_ticker_mentions})"
            )
        elif financial_hits < config.min_financial_vocab_hits:
            blockers.append(
                f"{agent}: weak financial specificity "
                f"({financial_hits} unique terms; need >= {config.min_financial_vocab_hits})"
            )

    def _consensus(values: list[str], split_label: str = "split") -> str:
        if not values:
            return "unknown"
        counts = {v: values.count(v) for v in set(values)}
        winner, winner_count = max(counts.items(), key=lambda kv: kv[1])
        return winner if winner_count / len(values) >= config.consensus_majority else split_label

    overall_quality = round(sum(scores) / max(len(scores), 1), 4)
    valid_reports = sum(1 for x in per_agent.values() if x["valid"])
    attempted_reports = len(per_agent)

    if attempted_reports > 0 and valid_reports == 0:
        blockers.append("No valid ticker-specific reports cleared the quality threshold")
    if attempted_reports > 0 and overall_quality < config.block_min_quality:
        blockers.append(
            f"Average evidence quality ({overall_quality:.2f}) is below the "
            f"directional-signal threshold ({config.block_min_quality:.2f})"
        )

    return {
        "ticker": (ticker or "").upper().strip(),
        "per_agent": per_agent,
        "valid_reports": valid_reports,
        "attempted_reports": attempted_reports,
        "directional_consensus": _consensus(valid_directions, "split"),
        "strength_consensus": _consensus(valid_strengths, "unknown"),
        "overall_quality": overall_quality,
        "blocking_reasons": sorted(set(blockers)),
        "config": {
            "valid_score_threshold": config.valid_score_threshold,
            "block_min_quality": config.block_min_quality,
            "min_ticker_mentions": config.min_ticker_mentions,
        },
    }


def calculate_signal_confidence(
    evidence_summary: dict,
    *,
    config: GuardConfig = DEFAULT_CONFIG,
) -> int:
    """Map summary to a 0-100 integer confidence.

    Per debate-fix B/3: ``valid_ratio`` denominator is ``attempted_reports``
    (the agents that actually ran), not a hardcoded total — so partial
    runs aren't unfairly penalized.
    """
    valid_reports = int(evidence_summary.get("valid_reports", 0))
    attempted = int(evidence_summary.get("attempted_reports", 0))
    overall_quality = float(evidence_summary.get("overall_quality", 0.0))
    direction = evidence_summary.get("directional_consensus", "unknown")
    strength = evidence_summary.get("strength_consensus", "unknown")
    per_agent = evidence_summary.get("per_agent", {})

    if valid_reports == 0 or overall_quality <= 0 or attempted == 0:
        return 0

    valid_ratio = valid_reports / attempted
    scaffolding_count = sum(1 for x in per_agent.values() if x.get("scaffolding_flag"))

    base = 55 * overall_quality + 25 * valid_ratio
    if direction in {"bullish", "bearish"}:
        base += 10
    elif direction == "neutral":
        base += 5
    else:  # unknown
        base -= 15
    if direction == "split":
        base -= 20
    if strength == "strong":
        base += 8
    elif strength == "moderate":
        base += 3
    elif strength == "weak":
        base -= 8
    base -= scaffolding_count * 8

    return max(0, min(100, int(round(base))))


def determine_allowed_signal(
    evidence_summary: dict,
    *,
    config: GuardConfig = DEFAULT_CONFIG,
    previous_signal: AllowedSignal | None = None,
) -> AllowedSignal:
    """Map an evidence summary to a permitted signal.

    Hysteresis: when ``previous_signal`` is provided, demote thresholds are
    used so a previously-promoted signal doesn't bounce on tiny variations.
    Without ``previous_signal`` the conservative promote thresholds are used.
    """
    confidence = calculate_signal_confidence(evidence_summary, config=config)
    direction = evidence_summary.get("directional_consensus", "unknown")
    overall_quality = float(evidence_summary.get("overall_quality", 0.0))
    valid_reports = int(evidence_summary.get("valid_reports", 0))
    per_agent = evidence_summary.get("per_agent", {})

    # Wrong-ticker hallucination → hard block when consensus is directional.
    # (debate C/C2 fix: a confident BUY/SELL on the wrong ticker is the
    # exact failure mode this guard exists to prevent.)
    if direction in {"bullish", "bearish"}:
        for assessment in per_agent.values():
            if assessment.get("wrong_ticker_risk"):
                return "INSUFFICIENT_EVIDENCE"

    # Hard preconditions that ALWAYS block.
    if valid_reports < 2 or overall_quality < config.block_min_quality:
        return "INSUFFICIENT_EVIDENCE"

    # Non-directional consensus → HOLD regardless of confidence. The user
    # spec explicitly says "neutral/split/unknown → HOLD". Putting this
    # check BEFORE the confidence threshold means a low-confidence neutral
    # case still says HOLD (with the diagnostic NO_ACTIONABLE_SIGNAL
    # variant), not INSUFFICIENT — consistent with the user's signal model.
    if direction in {"unknown", "split", "neutral"}:
        return "HOLD"

    # Directional consensus + low confidence → still insufficient.
    if confidence < config.insufficient_below:
        return "INSUFFICIENT_EVIDENCE"

    if direction == "bullish":
        # Per code-review fix: hysteresis applies at BOTH the STRONG and
        # BUY tiers. Without the BUY branch, a previous BUY at confidence=61
        # would fall to HOLD because the fresh-promote threshold (62) wasn't
        # met — even though demote line (60) was clear.
        if previous_signal == "STRONG_BUY":
            if confidence >= config.strong_below:
                return "STRONG_BUY"
            if confidence >= config.buy_sell_below:
                return "BUY"
            return "HOLD"
        if previous_signal == "BUY":
            if confidence >= config.strong_promote_above:
                return "STRONG_BUY"
            if confidence >= config.buy_sell_below:
                return "BUY"
            if confidence >= config.insufficient_promote_above:
                return "HOLD"
            return "INSUFFICIENT_EVIDENCE"
        if confidence >= config.strong_promote_above:
            return "STRONG_BUY"
        if confidence >= config.buy_sell_promote_above:
            return "BUY"
        if confidence >= config.insufficient_promote_above:
            return "HOLD"
        return "INSUFFICIENT_EVIDENCE"

    if direction == "bearish":
        if previous_signal == "STRONG_SELL":
            if confidence >= config.strong_below:
                return "STRONG_SELL"
            if confidence >= config.buy_sell_below:
                return "SELL"
            return "HOLD"
        if previous_signal == "SELL":
            if confidence >= config.strong_promote_above:
                return "STRONG_SELL"
            if confidence >= config.buy_sell_below:
                return "SELL"
            if confidence >= config.insufficient_promote_above:
                return "HOLD"
            return "INSUFFICIENT_EVIDENCE"
        if confidence >= config.strong_promote_above:
            return "STRONG_SELL"
        if confidence >= config.buy_sell_promote_above:
            return "SELL"
        if confidence >= config.insufficient_promote_above:
            return "HOLD"
        return "INSUFFICIENT_EVIDENCE"

    return "INSUFFICIENT_EVIDENCE"  # pragma: no cover  # unreachable


def should_block_directional_signal(
    reports: dict[str, str],
    ticker: str,
    min_valid_reports: int = 2,
    *,
    config: GuardConfig = DEFAULT_CONFIG,
) -> bool:
    """Returns True iff the system should refuse a directional signal."""
    summary = summarize_evidence_quality(reports, ticker, config=config)
    overall_quality = float(summary["overall_quality"])
    valid_reports = int(summary["valid_reports"])
    per_agent = summary["per_agent"]

    if valid_reports < min_valid_reports:
        return True
    if overall_quality < config.block_min_quality:
        return True

    for assessment in per_agent.values():
        if assessment.get("wrong_ticker_risk"):
            return True
        if assessment.get("pm_relevant"):
            if assessment.get("scaffolding_flag") or assessment.get("score", 0.0) < 0.35:
                return True

    return False


def build_no_actionable_signal_response(
    ticker: str,
    degraded_summary: dict,
) -> str:
    """Render a markdown response when the guard has blocked a directional signal.

    Includes a per-agent diagnostic breakdown plus a backward-compat
    ``FINAL TRADING DECISION: HOLD`` line so existing report parsers keep
    extracting cleanly. The two parsers in this codebase are:

    - ``trading_desk/store/reports.py::_DECISION_RE`` (strict, with
      ``FINAL TRADING DECISION:`` prefix)
    - ``trading_cli/reporting.py::_DECISION_RE`` (loose, just ``\\b(BUY|HOLD|SELL)\\b``)

    Both match the emitted line so downstream rendering keeps working.
    """
    quality = float(degraded_summary.get("overall_quality", 0.0))
    confidence = calculate_signal_confidence(degraded_summary)
    reasons = list(degraded_summary.get("blocking_reasons", []))
    valid_reports = int(degraded_summary.get("valid_reports", 0))
    attempted = int(degraded_summary.get("attempted_reports", 0))
    per_agent = degraded_summary.get("per_agent", {})
    direction = degraded_summary.get("directional_consensus", "unknown")
    strength = degraded_summary.get("strength_consensus", "unknown")

    if not reasons:
        reasons = ["Evidence quality below the threshold for a directional call"]

    per_agent_lines: list[str] = []
    for name in sorted(per_agent.keys()):
        a = per_agent[name]
        # 4-state marker: ✓ valid / ⊘ abstained / ⚠ wrong-ticker / ✗ scaffolding
        if a.get("valid"):
            marker = "✓"
        elif a.get("abstained"):
            marker = "⊘"
        elif a.get("wrong_ticker_risk"):
            marker = "⚠"
        else:
            marker = "✗"
        score = a.get("score", 0.0)
        mentions = a.get("ticker_mentions", 0)
        flags: list[str] = []
        if a.get("abstained"):
            flags.append("abstained")
        if a.get("scaffolding_flag"):
            flags.append("scaffolding")
        if a.get("wrong_ticker_risk"):
            flags.append("wrong-ticker-risk")
        if a.get("pm_relevant"):
            flags.append("pm-relevant")
        flag_str = f" [{', '.join(flags)}]" if flags else ""
        per_agent_lines.append(
            f"- {marker} `{name}` — score={score:.2f}, mentions={mentions}{flag_str}"
        )

    return "\n".join([
        f"# {ticker} Evidence Guard — NO_ACTIONABLE_SIGNAL",
        "",
        "## Decision",
        "",
        "- **Signal**: HOLD",
        "- **Variant**: NO_ACTIONABLE_SIGNAL",
        "- **Evidence Quality**: INSUFFICIENT",
        f"- **Confidence**: {confidence}/100",
        f"- **Valid reports**: {valid_reports}/{attempted}",
        f"- **Average quality**: {quality:.2f}",
        f"- **Direction consensus**: {direction}",
        f"- **Strength consensus**: {strength}",
        "",
        "## Per-agent assessment",
        "",
        *per_agent_lines,
        "",
        "## Blocking reasons",
        "",
        *[f"- {reason}" for reason in reasons],
        "",
        "## What needs to improve",
        "",
        f"- Re-run with all 12 agents producing valid output (current: {valid_reports}/{attempted}).",
        f"- Each report must mention `{ticker}` (or its aliases) ≥ 2 times "
        "with concrete financial vocabulary (revenue, EPS, margins, etc.).",
        "- Verify CLI authentication: `trading-cli doctor`. Auth failures "
        "produce scaffolding-flavoured output.",
        "- Try `--config examples/all-claude.json` if specific CLIs are degraded.",
        "- Inspect `logs/cli_calls.<pid>.jsonl` for per-call status detail.",
        "",
        "---",
        "",
        # Backward-compat for trading_cli/reporting.py::_DECISION_RE
        f"FINAL TRADING DECISION: **HOLD** (NO_ACTIONABLE_SIGNAL — INSUFFICIENT EVIDENCE)",
    ])


# ---------------------------------------------------------------------------
# State → reports collectors (Part 2: agent integration helpers)
# ---------------------------------------------------------------------------


def _safe_str(v) -> str:
    """Coerce a state value to a string, treating None as ''."""
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    return str(v)


def collect_reports_for_research_manager(state: dict) -> dict[str, str]:
    """Upstream reports the Research Manager synthesizes — the 4 analyst
    reports plus the bull/bear debate histories."""
    debate = state.get("investment_debate_state") or {}
    return {
        "market_analyst": _safe_str(state.get("market_report")),
        "social_media_analyst": _safe_str(state.get("sentiment_report")),
        "news_analyst": _safe_str(state.get("news_report")),
        "fundamentals_analyst": _safe_str(state.get("fundamentals_report")),
        "bull_researcher": _safe_str(debate.get("bull_history")),
        "bear_researcher": _safe_str(debate.get("bear_history")),
    }


def collect_reports_for_trader(state: dict) -> dict[str, str]:
    """Upstream reports the Trader works from — analysts + research plan."""
    return {
        "market_analyst": _safe_str(state.get("market_report")),
        "social_media_analyst": _safe_str(state.get("sentiment_report")),
        "news_analyst": _safe_str(state.get("news_report")),
        "fundamentals_analyst": _safe_str(state.get("fundamentals_report")),
        "research_manager": _safe_str(state.get("investment_plan")),
    }


def collect_reports_for_portfolio_manager(state: dict) -> dict[str, str]:
    """Upstream reports the PM synthesizes — everything upstream of the
    final trading decision."""
    risk = state.get("risk_debate_state") or {}
    return {
        "market_analyst": _safe_str(state.get("market_report")),
        "social_media_analyst": _safe_str(state.get("sentiment_report")),
        "news_analyst": _safe_str(state.get("news_report")),
        "fundamentals_analyst": _safe_str(state.get("fundamentals_report")),
        "research_manager": _safe_str(state.get("investment_plan")),
        "trader": _safe_str(state.get("trader_investment_plan")),
        "aggressive_debator": _safe_str(risk.get("aggressive_history")),
        "conservative_debator": _safe_str(risk.get("conservative_history")),
        "neutral_debator": _safe_str(risk.get("neutral_history")),
    }


def guard_check(
    reports: dict[str, str],
    ticker: str,
    *,
    config: GuardConfig = DEFAULT_CONFIG,
    min_valid_reports: int = 2,
) -> tuple[bool, str]:
    """One-shot check + response builder for agent wrappers.

    Returns ``(blocked, response_text)``. When ``blocked`` is True,
    ``response_text`` is the rendered NO_ACTIONABLE_SIGNAL markdown the
    agent should return INSTEAD of invoking its LLM. When False, the
    response is empty — the agent proceeds with the normal LLM call.
    """
    if should_block_directional_signal(
        reports, ticker, min_valid_reports=min_valid_reports, config=config
    ):
        summary = summarize_evidence_quality(reports, ticker, config=config)
        return True, build_no_actionable_signal_response(ticker, summary)
    return False, ""


# ---------------------------------------------------------------------------
# Legacy backward-compat (used by bull_researcher.py, bear_researcher.py)
# ---------------------------------------------------------------------------


def should_abstain_from_research(
    reports: dict[str, str],
    threshold: int = 2,
) -> bool:
    """Decide if a researcher should abstain based on a set of analyst reports.

    Legacy function preserved for back-compat with bull/bear researcher
    nodes. Implementation now uses the modern scaffolding detector OR the
    explicit abstention detector.
    """
    degraded_count = sum(
        1 for r in reports.values()
        if looks_like_scaffolding(r) or looks_like_abstention(r)
    )
    return degraded_count >= threshold


__all__ = [
    "Direction",
    "Strength",
    "AllowedSignal",
    "GuardConfig",
    "DEFAULT_CONFIG",
    "ReportAssessment",
    "ABSTENTION_PATTERNS",
    "looks_like_abstention",
    "SCAFFOLDING_PHRASES",
    "MIN_REPORT_LENGTH",
    "SCAFFOLDING_PATTERNS",
    "FINANCIAL_VOCAB",
    "BULLISH_PATTERNS",
    "BEARISH_PATTERNS",
    "NEUTRAL_PATTERNS",
    "STRONG_PATTERNS",
    "MODERATE_PATTERNS",
    "WEAK_PATTERNS",
    "DATE_PATTERNS",
    "NUMBER_PATTERN",
    "DEFAULT_ALIAS_MAP",
    "looks_like_scaffolding",
    "is_ticker_specific_report",
    "evidence_quality_score",
    "classify_report_direction",
    "classify_report_strength",
    "summarize_evidence_quality",
    "calculate_signal_confidence",
    "determine_allowed_signal",
    "should_block_directional_signal",
    "build_no_actionable_signal_response",
    "should_abstain_from_research",
    "collect_reports_for_research_manager",
    "collect_reports_for_trader",
    "collect_reports_for_portfolio_manager",
    "guard_check",
]
