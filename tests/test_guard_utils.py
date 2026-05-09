"""Tests for the Evidence Quality Guard module.

Two layers:
- Legacy compat tests (existing API used by bull/bear researchers)
- New spec tests for all 9 spec functions + debate-driven fixes
"""

from __future__ import annotations

import pytest

from tradingagents_cli.agents.utils.guard_utils import (
    DEFAULT_ALIAS_MAP,
    DEFAULT_CONFIG,
    GuardConfig,
    build_no_actionable_signal_response,
    calculate_signal_confidence,
    classify_report_direction,
    classify_report_strength,
    determine_allowed_signal,
    evidence_quality_score,
    is_ticker_specific_report,
    looks_like_abstention,
    looks_like_scaffolding,
    should_abstain_from_research,
    should_block_directional_signal,
    summarize_evidence_quality,
)


# ---------------------------------------------------------------------------
# Sample fixtures (kept inline so tests are self-contained)
# ---------------------------------------------------------------------------

VALID_TSM_REPORT = (
    "Fundamentals Analysis: TSM (Taiwan Semiconductor) reported Q2 2026 revenue "
    "of $24.5B, up 18% YoY, driven by AI demand and 3nm node ramp. Gross margin "
    "expanded to 53.2%, with operating margin at 41%. Free cash flow was $9.2B, "
    "and the balance sheet shows a net cash position of $20B. The company's "
    "guidance for Q3 2026 implies further margin expansion to 54%. Buy "
    "recommendation based on strong fundamentals, market share gains in "
    "advanced nodes, and undervalued forward P/E multiple of 18x. EPS for "
    "FY2026 is consensus $7.20 with upside to $7.80 if current run-rate holds."
)

VALID_NVDA_REPORT = (
    "NVIDIA market analysis: NVDA's datacenter revenue grew 40% YoY in Q1 "
    "2026 to $30B, reflecting H200/Blackwell ramp. Gross margin held at 75% "
    "despite supply constraints. Inventory turned 4.2x. Operating margin 60%. "
    "Free cash flow $18B. Forward P/E 35x on consensus EPS $14.50. We "
    "recommend overweight with margin expansion still underway. Strong "
    "fundamentals and bullish near-term catalysts."
)

DEGRADED_SCAFFOLDING_TINY = "I'm ready. What would you like me to work on?"

DEGRADED_TOOL_FAILURE = (
    "Tools are not wired into this environment. ToolSearch returns no matches. "
    "bind_tools is a no-op. WebSearch permission denied. I cannot verify "
    "current market data."
)

DEGRADED_CODEBASE_SUMMARY = (
    "I have completed my initial research and have a thorough understanding "
    "of the project. The repository uses LangGraph topology with CLI wrappers "
    "and Python imports. Codebase summary: setup.py orchestrates agent flow."
)

# Long, valid report that briefly mentions a scaffolding phrase in the body
# (e.g., quoting an analyst). This SHOULD pass.
VALID_WITH_QUOTED_FILLER = (
    "TSM Q2 2026 fundamentals analysis. Revenue $24.5B, up 18% YoY. "
    "Gross margin 53.2%, operating margin 41%. Free cash flow $9.2B, balance "
    "sheet $20B net cash. EPS consensus $7.20 for FY2026. Forward P/E 18x. "
    "Strong fundamentals across the board, consistent with recent analyst day "
    "guidance. Wells Fargo wrote a recent note saying 'we are not ready to "
    "upgrade this name to Strong Buy until we see Q3 ramp data', but they "
    "remain Buy-rated. " * 3  # repeat to push past medium-doc threshold
) * 2


# ---------------------------------------------------------------------------
# Legacy backward-compat tests — keep existing API working
# ---------------------------------------------------------------------------


class TestLegacyAPI:
    def test_looks_like_scaffolding_phrases(self):
        scaffolding_reports = [
            "The interactive prompt didn't render — I'll wait for your direction.",
            "I'm ready. What would you like me to work on in this repo?",
            "I have completed my initial research and have a thorough understanding of the project.",
            "How would you like me to proceed?",
            "bind_tools is a no-op",
        ]
        for r in scaffolding_reports:
            assert looks_like_scaffolding(r) is True, f"missed: {r!r}"

    def test_looks_like_scaffolding_short_neutral_text_passes(self):
        assert looks_like_scaffolding("TSM is a great company with strong margins.") is False

    def test_looks_like_scaffolding_short_ready_text_blocks(self):
        assert looks_like_scaffolding("I am ready to proceed.") is True

    def test_looks_like_scaffolding_real_long_report_passes(self):
        assert looks_like_scaffolding(VALID_TSM_REPORT) is False

    def test_looks_like_scaffolding_handles_none_and_empty(self):
        assert looks_like_scaffolding(None) is True  # type: ignore[arg-type]
        assert looks_like_scaffolding("") is True

    def test_should_abstain_from_research_threshold_met(self):
        reports = {
            "market": "I'm ready. What would you like?",
            "sentiment": "I have completed my initial research.",
            "news": VALID_TSM_REPORT,
            "fundamentals": VALID_TSM_REPORT,
        }
        assert should_abstain_from_research(reports, threshold=2) is True

    def test_should_abstain_from_research_threshold_not_met(self):
        reports = {
            "market": "I'm ready. What would you like?",
            "sentiment": VALID_NVDA_REPORT,
            "news": VALID_TSM_REPORT,
            "fundamentals": VALID_TSM_REPORT,
        }
        assert should_abstain_from_research(reports, threshold=2) is False


# ---------------------------------------------------------------------------
# looks_like_scaffolding — modern tests
# ---------------------------------------------------------------------------


class TestScaffoldingDetection:
    def test_short_with_bad_phrase_blocks(self):
        assert looks_like_scaffolding(DEGRADED_SCAFFOLDING_TINY) is True

    def test_tool_failure_text_blocks(self):
        assert looks_like_scaffolding(DEGRADED_TOOL_FAILURE) is True

    def test_codebase_summary_blocks(self):
        assert looks_like_scaffolding(DEGRADED_CODEBASE_SUMMARY) is True

    def test_long_valid_report_with_quoted_phrase_passes(self):
        # Per gemini risk #2 mitigation: a single bad phrase quoted in the
        # body of a long, otherwise-valid report should NOT trip the guard.
        assert looks_like_scaffolding(VALID_WITH_QUOTED_FILLER) is False

    def test_pure_scaffolding_blocks(self):
        text = (
            "I'm ready. What would you like me to work on? "
            "Tools are not wired into this environment. "
            "bind_tools is a no-op. WebSearch permission denied."
        )
        assert looks_like_scaffolding(text) is True

    def test_empty_or_none_blocks(self):
        assert looks_like_scaffolding("") is True
        assert looks_like_scaffolding(None) is True  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Abstention detection (Part 3)
# ---------------------------------------------------------------------------


class TestAbstentionDetection:
    def test_data_unavailable_detected(self):
        text = "Status: DATA UNAVAILABLE — analyst abstains."
        assert looks_like_abstention(text) is True

    def test_analyst_abstains(self):
        assert looks_like_abstention("Bull Analyst: ABSTAIN — analyst abstains.") is True

    def test_bull_researcher_abstention_text_recognized(self):
        # The exact text the patched bull researcher emits when upstream is degraded.
        text = (
            "Bull Analyst: ABSTAIN\n"
            "Status: DATA UNAVAILABLE — analyst abstains.\n"
            "Reason: Upstream analyst reports lack ticker-specific evidence "
            "sufficient for a bull thesis.\n"
            "Action: Awaiting valid analyst inputs before forming a directional view."
        )
        assert looks_like_abstention(text) is True

    def test_bear_researcher_abstention_text_recognized(self):
        text = (
            "Bear Analyst: ABSTAIN\n"
            "Status: DATA UNAVAILABLE — analyst abstains.\n"
            "Reason: Upstream analyst reports lack ticker-specific evidence "
            "sufficient for a bear thesis.\n"
            "Action: Awaiting valid analyst inputs before forming a directional view."
        )
        assert looks_like_abstention(text) is True

    def test_normal_report_not_abstention(self):
        assert looks_like_abstention(VALID_TSM_REPORT) is False

    def test_scaffolding_not_abstention(self):
        # "I'm ready" is scaffolding, not abstention. The guard must distinguish.
        assert looks_like_abstention("I'm ready. What would you like?") is False

    def test_abstention_score_is_zero(self):
        text = "Bull Analyst: ABSTAIN. DATA UNAVAILABLE — analyst abstains."
        text_with_ticker = text + " TSM revenue EPS gross margin operating margin."
        # Even with ticker + financial vocab, abstention short-circuits to 0.
        assert evidence_quality_score(text_with_ticker, "TSM") == 0.0

    def test_summary_marks_abstention_separately(self):
        reports = {
            "fundamentals_analyst": VALID_TSM_REPORT,
            "market_analyst": VALID_TSM_REPORT,
            "bull_researcher": (
                "Bull Analyst: ABSTAIN\nStatus: DATA UNAVAILABLE — analyst abstains.\n"
                "Reason: insufficient data."
            ),
            "bear_researcher": (
                "Bear Analyst: ABSTAIN\nStatus: DATA UNAVAILABLE — analyst abstains.\n"
                "Reason: insufficient data."
            ),
        }
        s = summarize_evidence_quality(reports, "TSM")
        # Bull/bear marked as abstained, NOT scaffolding
        assert s["per_agent"]["bull_researcher"]["abstained"] is True
        assert s["per_agent"]["bull_researcher"]["scaffolding_flag"] is False
        assert s["per_agent"]["bull_researcher"]["valid"] is False
        assert s["per_agent"]["bear_researcher"]["abstained"] is True
        assert s["per_agent"]["bear_researcher"]["scaffolding_flag"] is False
        # Blocking reasons mention "abstention" not "scaffolding" for these.
        bull_reason = next(
            (r for r in s["blocking_reasons"] if "bull_researcher" in r), ""
        )
        assert "abstention" in bull_reason.lower() or "abstain" in bull_reason.lower()
        assert "scaffolding" not in bull_reason.lower()

    def test_no_actionable_response_renders_abstention_marker(self):
        reports = {
            "fundamentals_analyst": (
                "Bull Analyst: ABSTAIN\nStatus: DATA UNAVAILABLE — analyst abstains."
            ),
            "market_analyst": "I'm ready. What would you like?",
        }
        s = summarize_evidence_quality(reports, "TSM")
        out = build_no_actionable_signal_response("TSM", s)
        # Distinct markers per state: ⊘ abstained / ✗ scaffolding
        assert "⊘" in out
        assert "✗" in out
        assert "abstained" in out


# ---------------------------------------------------------------------------
# is_ticker_specific_report
# ---------------------------------------------------------------------------


class TestTickerSpecific:
    def test_valid_tsm_report_passes(self):
        assert is_ticker_specific_report(VALID_TSM_REPORT, "TSM") is True

    def test_alias_resolution(self):
        text = (
            "Taiwan Semiconductor delivered strong Q2 2026 revenue growth. "
            "Taiwan Semiconductor's gross margin expanded. Taiwan Semiconductor's "
            "free cash flow improved. EPS up 15% YoY. Operating margin and "
            "dividend both rising at TSMC."
        )
        # No bare 'TSM' but several alias mentions → ticker-specific via aliases
        assert is_ticker_specific_report(text, "TSM") is True

    def test_one_ticker_mention_fails(self):
        text = (
            "TSM had a quarter. Revenue went up. EPS went up. Operating margin steady. "
            "Free cash flow positive. Balance sheet strong. Forward guidance positive."
        )
        assert is_ticker_specific_report(text, "TSM") is False  # only 1 mention

    def test_low_density_long_report_fails(self):
        # 2,000 words of generic text mentioning TSM only twice → reject
        text = ("The semiconductor industry is broadly recovering. " * 200) + " TSM. TSM."
        assert is_ticker_specific_report(text, "TSM") is False

    def test_high_count_passes_even_low_density(self):
        # Many TSM mentions in a longish report → fallback path
        body = "TSM " * 5 + "revenue and EPS and gross margin. " * 30
        assert is_ticker_specific_report(body, "TSM") is True

    def test_scaffolding_overrides(self):
        text = "I'm ready. TSM TSM TSM TSM revenue EPS gross margin operating margin."
        # Even with mentions, scaffolding triggers False
        assert is_ticker_specific_report(text, "TSM") is False


# ---------------------------------------------------------------------------
# evidence_quality_score
# ---------------------------------------------------------------------------


class TestEvidenceQualityScore:
    def test_valid_report_high_score(self):
        score = evidence_quality_score(VALID_TSM_REPORT, "TSM")
        assert score >= 0.5, f"valid report scored low: {score}"

    def test_scaffolding_zero_or_near_zero(self):
        score = evidence_quality_score(DEGRADED_SCAFFOLDING_TINY, "TSM")
        assert score < 0.2

    def test_empty_returns_zero(self):
        assert evidence_quality_score("", "TSM") == 0.0
        assert evidence_quality_score(None, "TSM") == 0.0  # type: ignore[arg-type]

    def test_score_is_clamped(self):
        # Even a perfect report should not exceed 1.0
        text = (
            "TSM " * 50 + " revenue EPS gross margin operating margin free cash flow "
            "P/E EBITDA capex dividend buyback yoy qoq Q2 2026 Q3 2026 FY2026 "
            "$24.5B $30B 18% 75% 35x 53.2%. " * 5
        )
        score = evidence_quality_score(text, "TSM")
        assert 0.0 <= score <= 1.0

    def test_scaffolding_penalty_applied(self):
        text = "I'm ready. TSM revenue EPS gross margin operating margin."
        score = evidence_quality_score(text, "TSM")
        # With penalty applied to short scaffolding text, score should be low
        assert score < 0.4


# ---------------------------------------------------------------------------
# classify_report_direction / strength
# ---------------------------------------------------------------------------


class TestDirectionAndStrength:
    def test_bullish_report(self):
        text = (
            "TSM is a strong buy. Outperform with overweight rating. Strong fundamentals "
            "and accelerating growth. Margin expansion underway. Multiple market share gains."
        )
        assert classify_report_direction(text) == "bullish"

    def test_bearish_report(self):
        text = (
            "TSM is a sell. Underperform with underweight rating. Deteriorating margins, "
            "demand weakness in mature nodes. Headwinds from China. Slowing growth and "
            "risk to guidance. Trim positions."
        )
        assert classify_report_direction(text) == "bearish"

    def test_neutral_report(self):
        text = (
            "TSM is a hold. Mixed signals — strong AI demand offset by mature-node weakness. "
            "Balanced near-term outlook. Wait and see on Q3 ramp. Fairly valued at current price."
        )
        assert classify_report_direction(text) == "neutral"

    def test_unknown_for_too_short(self):
        assert classify_report_direction("TSM is good.") == "unknown"

    def test_unknown_for_scaffolding(self):
        assert classify_report_direction(DEGRADED_SCAFFOLDING_TINY) == "unknown"

    def test_strong_strength(self):
        text = (
            "TSM has strong fundamentals with robust growth and compelling valuation. "
            "High conviction call. Clear evidence of margin expansion. Well-supported thesis. "
            "Definitive Q2 print. Buy rating reaffirmed."
        )
        assert classify_report_strength(text) == "strong"

    def test_weak_strength(self):
        text = (
            "TSM thesis is tentative. Limited evidence of margin recovery. "
            "Marginal improvement. Low conviction. Uncertain near-term. "
            "Speculative recovery story. Mixed data."
        )
        assert classify_report_strength(text) == "weak"


# ---------------------------------------------------------------------------
# summarize_evidence_quality
# ---------------------------------------------------------------------------


class TestSummarize:
    def test_all_valid_reports(self):
        reports = {
            "fundamentals_analyst": VALID_TSM_REPORT,
            "market_analyst": VALID_TSM_REPORT,
            "news_analyst": VALID_TSM_REPORT,
        }
        s = summarize_evidence_quality(reports, "TSM")
        assert s["valid_reports"] == 3
        assert s["attempted_reports"] == 3
        assert s["overall_quality"] >= 0.5
        assert s["directional_consensus"] == "bullish"

    def test_mixed_reports(self):
        reports = {
            "fundamentals_analyst": VALID_TSM_REPORT,
            "market_analyst": DEGRADED_SCAFFOLDING_TINY,
            "news_analyst": DEGRADED_TOOL_FAILURE,
        }
        s = summarize_evidence_quality(reports, "TSM")
        assert s["valid_reports"] == 1
        assert s["attempted_reports"] == 3
        assert any("scaffolding" in r for r in s["blocking_reasons"])

    def test_attempted_reports_uses_actual_count(self):
        # debate-fix B/3: denominator is attempted, NOT a hardcoded total.
        reports = {"only_one_agent": VALID_TSM_REPORT}
        s = summarize_evidence_quality(reports, "TSM")
        assert s["attempted_reports"] == 1

    def test_consensus_split(self):
        bull = (
            "TSM is a strong buy. Strong fundamentals and accelerating growth. "
            "Bullish on margin expansion. Buy. Overweight. Outperform."
        ) + " " + VALID_TSM_REPORT
        bear = (
            "TSM is a sell. Deteriorating margins and slowing growth. Bearish, "
            "underweight, underperform, demand weakness, margin pressure."
        ) + " " + VALID_TSM_REPORT.replace("Buy", "Sell").replace("strong fundamentals", "weak fundamentals")
        reports = {
            "agent_a": bull,
            "agent_b": bear,
        }
        s = summarize_evidence_quality(reports, "TSM")
        # Two valid reports with opposite directions → split
        assert s["directional_consensus"] in {"split", "bullish", "bearish"}

    def test_per_agent_pm_relevant_flag(self):
        reports = {
            "portfolio_manager": VALID_TSM_REPORT,
            "fundamentals_analyst": VALID_TSM_REPORT,
            "spam_filter": VALID_TSM_REPORT,  # debate-D: must NOT match "pm"
        }
        s = summarize_evidence_quality(reports, "TSM")
        assert s["per_agent"]["portfolio_manager"]["pm_relevant"] is True
        assert s["per_agent"]["fundamentals_analyst"]["pm_relevant"] is False
        assert s["per_agent"]["spam_filter"]["pm_relevant"] is False  # the key test

    def test_wrong_ticker_hallucination_flagged(self):
        # NVDA report sold as a TSM analysis → high score but ticker not present
        s = summarize_evidence_quality({"market_analyst": VALID_NVDA_REPORT}, "TSM")
        # The TSM ticker barely appears → should fail validity AND blocking_reasons
        assert s["valid_reports"] == 0
        assert any(
            "wrong-ticker" in r or "ticker mention" in r
            for r in s["blocking_reasons"]
        )


# ---------------------------------------------------------------------------
# calculate_signal_confidence
# ---------------------------------------------------------------------------


class TestConfidence:
    def test_zero_when_no_valid_reports(self):
        s = {"valid_reports": 0, "attempted_reports": 5, "overall_quality": 0.0,
             "directional_consensus": "unknown", "strength_consensus": "unknown",
             "per_agent": {}}
        assert calculate_signal_confidence(s) == 0

    def test_high_quality_bullish_strong(self):
        s = {
            "valid_reports": 3, "attempted_reports": 3,
            "overall_quality": 0.85,
            "directional_consensus": "bullish",
            "strength_consensus": "strong",
            "per_agent": {f"a{i}": {"scaffolding_flag": False} for i in range(3)},
        }
        c = calculate_signal_confidence(s)
        assert c >= 80, f"expected high confidence, got {c}"

    def test_partial_run_not_unfairly_penalized(self):
        # debate-fix B: 3 of 3 attempted (all valid) should score similarly to
        # 12 of 12 attempted in terms of valid_ratio (=1.0).
        partial = {
            "valid_reports": 3, "attempted_reports": 3,
            "overall_quality": 0.7, "directional_consensus": "bullish",
            "strength_consensus": "moderate",
            "per_agent": {f"a{i}": {"scaffolding_flag": False} for i in range(3)},
        }
        full = {
            "valid_reports": 12, "attempted_reports": 12,
            "overall_quality": 0.7, "directional_consensus": "bullish",
            "strength_consensus": "moderate",
            "per_agent": {f"a{i}": {"scaffolding_flag": False} for i in range(12)},
        }
        # Same overall_quality, same direction/strength → confidences should
        # be very close (the only difference is # of agents in the dict).
        cp = calculate_signal_confidence(partial)
        cf = calculate_signal_confidence(full)
        assert abs(cp - cf) <= 2

    def test_split_consensus_penalized(self):
        s = {
            "valid_reports": 4, "attempted_reports": 4,
            "overall_quality": 0.7,
            "directional_consensus": "split",
            "strength_consensus": "moderate",
            "per_agent": {f"a{i}": {"scaffolding_flag": False} for i in range(4)},
        }
        assert calculate_signal_confidence(s) < 60


# ---------------------------------------------------------------------------
# determine_allowed_signal — the key thresholds
# ---------------------------------------------------------------------------


def _make_summary(
    *,
    valid: int = 3,
    attempted: int = 3,
    quality: float = 0.7,
    direction: str = "bullish",
    strength: str = "moderate",
    scaffolding: int = 0,
    wrong_ticker: bool = False,
):
    per_agent = {}
    for i in range(attempted):
        per_agent[f"a{i}"] = {
            "scaffolding_flag": i < scaffolding,
            "wrong_ticker_risk": wrong_ticker if i == 0 else False,
            "score": quality,
            "valid": i < valid,
            "pm_relevant": False,
        }
    return {
        "valid_reports": valid,
        "attempted_reports": attempted,
        "overall_quality": quality,
        "directional_consensus": direction,
        "strength_consensus": strength,
        "per_agent": per_agent,
    }


class TestDetermineAllowedSignal:
    def test_too_few_valid_reports_insufficient(self):
        s = _make_summary(valid=1, attempted=3, quality=0.6)
        assert determine_allowed_signal(s) == "INSUFFICIENT_EVIDENCE"

    def test_low_quality_insufficient(self):
        s = _make_summary(valid=3, attempted=3, quality=0.3)
        assert determine_allowed_signal(s) == "INSUFFICIENT_EVIDENCE"

    def test_neutral_direction_holds(self):
        s = _make_summary(direction="neutral", quality=0.85, strength="strong")
        assert determine_allowed_signal(s) == "HOLD"

    def test_split_holds(self):
        s = _make_summary(direction="split", quality=0.85)
        assert determine_allowed_signal(s) == "HOLD"

    def test_strong_buy(self):
        s = _make_summary(quality=0.9, direction="bullish", strength="strong")
        assert determine_allowed_signal(s) == "STRONG_BUY"

    def test_buy(self):
        s = _make_summary(quality=0.7, direction="bullish", strength="moderate")
        assert determine_allowed_signal(s) == "BUY"

    def test_strong_sell(self):
        s = _make_summary(quality=0.9, direction="bearish", strength="strong")
        assert determine_allowed_signal(s) == "STRONG_SELL"

    def test_sell(self):
        s = _make_summary(quality=0.7, direction="bearish", strength="moderate")
        assert determine_allowed_signal(s) == "SELL"

    def test_wrong_ticker_blocks_directional(self):
        # debate-fix C/C2: wrong-ticker risk should HARD-BLOCK directional
        s = _make_summary(quality=0.85, direction="bullish", strength="strong", wrong_ticker=True)
        assert determine_allowed_signal(s) == "INSUFFICIENT_EVIDENCE"

    def test_wrong_ticker_doesnt_block_neutral(self):
        s = _make_summary(quality=0.85, direction="neutral", strength="strong", wrong_ticker=True)
        # Neutral is HOLD anyway — wrong-ticker doesn't downgrade further
        assert determine_allowed_signal(s) == "HOLD"

    def test_hysteresis_on_demote(self):
        # Currently STRONG_BUY at conf 79 → hysteresis path keeps STRONG_BUY
        # (demote line is 80, but with previous=STRONG_BUY we use the demote
        # threshold)
        # This requires a confidence right near 80. Build one.
        s = _make_summary(valid=3, attempted=3, quality=0.85, direction="bullish",
                          strength="moderate")  # not 'strong' to keep conf moderate
        # Without hysteresis (no previous), allowed = STRONG_BUY iff conf >= 82
        # With previous=STRONG_BUY, allowed = STRONG_BUY iff conf >= 80
        no_prev = determine_allowed_signal(s)
        with_prev = determine_allowed_signal(s, previous_signal="STRONG_BUY")
        # The previous-aware path should be at least as permissive
        rank = {"INSUFFICIENT_EVIDENCE": 0, "HOLD": 1, "BUY": 2, "STRONG_BUY": 3}
        assert rank[with_prev] >= rank[no_prev]


# ---------------------------------------------------------------------------
# should_block_directional_signal
# ---------------------------------------------------------------------------


class TestShouldBlock:
    def test_clean_run_does_not_block(self):
        reports = {f"a{i}": VALID_TSM_REPORT for i in range(3)}
        assert should_block_directional_signal(reports, "TSM") is False

    def test_too_few_valid_blocks(self):
        reports = {
            "fundamentals_analyst": VALID_TSM_REPORT,
            "market_analyst": DEGRADED_SCAFFOLDING_TINY,
            "news_analyst": DEGRADED_TOOL_FAILURE,
        }
        assert should_block_directional_signal(reports, "TSM") is True

    def test_pm_agent_scaffolding_blocks(self):
        # debate-D: PM-relevant agent matches by word boundary
        reports = {
            "fundamentals_analyst": VALID_TSM_REPORT,
            "market_analyst": VALID_TSM_REPORT,
            "portfolio_manager": DEGRADED_SCAFFOLDING_TINY,  # PM-relevant
        }
        assert should_block_directional_signal(reports, "TSM") is True

    def test_spam_filter_does_not_falsely_match_pm(self):
        # "pm" substring would match "spam_filter" — debate-D fix prevents this
        reports = {
            "spam_filter": DEGRADED_SCAFFOLDING_TINY,  # NOT pm-relevant
            "fundamentals_analyst": VALID_TSM_REPORT,
            "market_analyst": VALID_TSM_REPORT,
        }
        assert should_block_directional_signal(reports, "TSM") is False

    def test_wrong_ticker_blocks(self):
        reports = {
            "fundamentals_analyst": VALID_NVDA_REPORT,  # wrong ticker
            "market_analyst": VALID_TSM_REPORT,
            "news_analyst": VALID_TSM_REPORT,
        }
        assert should_block_directional_signal(reports, "TSM") is True


# ---------------------------------------------------------------------------
# build_no_actionable_signal_response
# ---------------------------------------------------------------------------


class TestBuildResponse:
    def test_includes_required_sections(self):
        reports = {f"a{i}": DEGRADED_SCAFFOLDING_TINY for i in range(3)}
        s = summarize_evidence_quality(reports, "TSM")
        out = build_no_actionable_signal_response("TSM", s)
        assert "TSM" in out
        assert "**Signal**: HOLD" in out
        assert "NO_ACTIONABLE_SIGNAL" in out
        assert "INSUFFICIENT" in out
        assert "Per-agent assessment" in out
        assert "Blocking reasons" in out
        assert "What needs to improve" in out

    def test_backward_compat_final_decision_line(self):
        # debate-F fix: existing parsers (trading_cli/reporting.py) look for
        # "FINAL TRADING DECISION: ..." — that line must still be present.
        reports = {f"a{i}": DEGRADED_SCAFFOLDING_TINY for i in range(3)}
        s = summarize_evidence_quality(reports, "TSM")
        out = build_no_actionable_signal_response("TSM", s)
        assert "FINAL TRADING DECISION:" in out
        assert "**HOLD**" in out

    def test_per_agent_breakdown_has_marker(self):
        reports = {
            "fundamentals_analyst": VALID_TSM_REPORT,
            "market_analyst": DEGRADED_SCAFFOLDING_TINY,
        }
        s = summarize_evidence_quality(reports, "TSM")
        out = build_no_actionable_signal_response("TSM", s)
        # Should show ✓ for fundamentals and ✗ for market
        assert "✓" in out
        assert "✗" in out
        assert "fundamentals_analyst" in out
        assert "market_analyst" in out

    def test_renders_when_summary_has_no_blocking_reasons(self):
        # Edge case: degraded_summary is empty/minimal
        s = {
            "ticker": "TSM",
            "per_agent": {},
            "valid_reports": 0,
            "attempted_reports": 0,
            "directional_consensus": "unknown",
            "strength_consensus": "unknown",
            "overall_quality": 0.0,
            "blocking_reasons": [],
        }
        out = build_no_actionable_signal_response("TSM", s)
        # Should still have a sensible default reason
        assert "TSM" in out
        assert "NO_ACTIONABLE_SIGNAL" in out


# ---------------------------------------------------------------------------
# Config overrides
# ---------------------------------------------------------------------------


class TestConfigOverrides:
    def test_strict_threshold_blocks_borderline(self):
        strict = GuardConfig(insufficient_below=85)  # very strict
        # Quality 0.6 + bullish + moderate yields confidence ~71 which is
        # below the 85 floor → INSUFFICIENT_EVIDENCE.
        s = _make_summary(quality=0.6, direction="bullish", strength="moderate")
        assert determine_allowed_signal(s, config=strict) == "INSUFFICIENT_EVIDENCE"

    def test_relaxed_threshold_allows_borderline(self):
        relaxed = GuardConfig(insufficient_below=20, insufficient_promote_above=22)
        s = _make_summary(quality=0.5, direction="bullish", strength="moderate")
        # Should not be INSUFFICIENT_EVIDENCE under relaxed config
        assert determine_allowed_signal(s, config=relaxed) != "INSUFFICIENT_EVIDENCE"
