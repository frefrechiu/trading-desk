"""Tearsheet extraction: contract parsing, aliases, gauge math (spec §5.1-5.2)."""

from trading_cli.exporters.models import AgentResult
from trading_cli.exporters.tearsheet import (
    BULLISH,
    BEARISH,
    NEUTRAL,
    TEARSHEET_AGENTS,
    build_tearsheet_rows,
    extract_conviction,
    extract_stance_tldr,
    extract_thesis,
    first_sentence,
    gauge_position,
    normalize_stance,
    strip_contract_lines,
)

COMPLIANT = (
    "Detailed market analysis with several paragraphs of prose.\n\n"
    "STANCE: Bullish\nTLDR: Uptrend intact with strong volume support.\n"
)

MULTI_ROUND = (
    "Round 1 argument with detail.\nSTANCE: Bullish\nTLDR: Early cycle.\n\n"
    "Round 2 rebuttal with detail.\nSTANCE: Neutral\nTLDR: Momentum fading after rebuttal.\n"
)


class TestExtractStanceTldr:
    def test_compliant_report(self) -> None:
        stance, tldr = extract_stance_tldr(COMPLIANT)
        assert stance == BULLISH
        assert tldr == "Uptrend intact with strong volume support."

    def test_bold_wrapped_lines(self) -> None:
        stance, tldr = extract_stance_tldr(
            "Body.\n**STANCE**: Bearish\n**TLDR**: Cycle peak priced in."
        )
        assert stance == BEARISH
        assert tldr == "Cycle peak priced in."

    def test_risk_aliases(self) -> None:
        assert extract_stance_tldr("x\nSTANCE: Add\nTLDR: Size up.")[0] == BULLISH
        assert extract_stance_tldr("x\nSTANCE: Trim\nTLDR: Cap it.")[0] == BEARISH
        assert extract_stance_tldr("x\nSTANCE: Hold\nTLDR: Balanced.")[0] == NEUTRAL

    def test_last_match_wins_for_debate_history(self) -> None:
        stance, tldr = extract_stance_tldr(MULTI_ROUND)
        assert stance == NEUTRAL
        assert tldr == "Momentum fading after rebuttal."

    def test_noncompliant_returns_none(self) -> None:
        assert extract_stance_tldr("Just prose, no contract.") == (None, None)

    def test_empty_safe(self) -> None:
        assert extract_stance_tldr("") == (None, None)


class TestStripContractLines:
    def test_removes_contract_keeps_prose(self) -> None:
        out = strip_contract_lines(COMPLIANT)
        assert "STANCE:" not in out
        assert "TLDR:" not in out
        assert "Detailed market analysis" in out

    def test_removes_all_rounds(self) -> None:
        out = strip_contract_lines(MULTI_ROUND)
        assert "STANCE:" not in out
        assert "Round 1 argument" in out
        assert "Round 2 rebuttal" in out

    def test_plain_text_unchanged(self) -> None:
        assert strip_contract_lines("No contract here.") == "No contract here."


class TestStanceHelpers:
    def test_normalize_ratings(self) -> None:
        assert normalize_stance("Buy") == BULLISH
        assert normalize_stance("Overweight") == BULLISH
        assert normalize_stance("Hold") == NEUTRAL
        assert normalize_stance("Underweight") == BEARISH
        assert normalize_stance("Sell") == BEARISH
        assert normalize_stance("nonsense") is None
        assert normalize_stance(None) is None

    def test_first_sentence(self) -> None:
        assert first_sentence("First point is long enough here. Second point.") == \
            "First point is long enough here."
        assert first_sentence("") is None

    def test_conviction(self) -> None:
        assert extract_conviction("**Conviction**: 7/10") == 7
        assert extract_conviction("**Conviction**: 11/10") is None
        assert extract_conviction("no conviction stated") is None

    def test_thesis_from_executive_summary(self) -> None:
        text = ("**Rating**: Buy\n\n**Executive Summary**: Enter staged over "
                "4-6 weeks; cap at 4%.\n\n**Investment Thesis**: HBM demand.")
        assert extract_thesis(text) == "Enter staged over 4-6 weeks; cap at 4%."

    def test_thesis_fallback_first_paragraph(self) -> None:
        assert extract_thesis("Plain decision paragraph, long enough. More.") is not None


class TestEmptyInputGuards:
    """Supplemental coverage: empty-string guards on every public helper."""

    def test_strip_contract_lines_empty(self) -> None:
        assert strip_contract_lines("") == ""

    def test_first_sentence_no_real_paragraph(self) -> None:
        assert first_sentence("### heading\n\n> short") is None

    def test_extract_conviction_empty(self) -> None:
        assert extract_conviction("") is None

    def test_extract_thesis_empty(self) -> None:
        assert extract_thesis("") is None


class TestGauge:
    def _row(self, stance):
        return AgentResult(name="x", stance=stance)

    def test_all_bullish_is_100(self) -> None:
        assert gauge_position([self._row(BULLISH)] * 3) == 100.0

    def test_all_bearish_is_0(self) -> None:
        assert gauge_position([self._row(BEARISH)] * 3) == 0.0

    def test_mixed_counts_neutral_in_denominator(self) -> None:
        rows = [self._row(BULLISH), self._row(BULLISH), self._row(BEARISH),
                self._row(NEUTRAL)]
        # 50 + 50*(2-1)/4 = 62.5
        assert gauge_position(rows) == 62.5

    def test_no_stances_centers(self) -> None:
        assert gauge_position([self._row(None)]) == 50.0
        assert gauge_position([]) == 50.0


class TestBuildRows:
    def test_twelve_rows_in_pipeline_order(self) -> None:
        rows = build_tearsheet_rows({}, {})
        assert len(rows) == 12
        assert [r.name for r in rows] == [label for _, label in TEARSHEET_AGENTS]

    def test_structured_agents_derive_from_rating_lines(self) -> None:
        texts = {
            "research_manager": ("**Recommendation**: Buy\n\n**Rationale**: Bull "
                                 "case better evidenced this round. More words."),
            "trader": "**Action**: Sell\n\n**Reasoning**: Exit into strength now.",
            "portfolio_manager": ("**Rating**: Hold\n\n**Executive Summary**: "
                                  "Stay put this round and reassess."),
        }
        rows = {r.name: r for r in build_tearsheet_rows(texts, {})}
        assert rows["Research manager"].stance == BULLISH
        assert rows["Research manager"].tldr == "Bull case better evidenced this round."
        assert rows["Trader"].stance == BEARISH
        assert rows["Portfolio manager"].stance == NEUTRAL

    def test_contract_agents_and_fallback(self) -> None:
        texts = {
            "market_analyst": COMPLIANT,
            "news_analyst": "Long prose without a contract line. Second sentence.",
        }
        rows = {r.name: r for r in build_tearsheet_rows(
            texts, {"market_analyst": "codex"})}
        assert rows["Market analyst"].stance == BULLISH
        assert rows["Market analyst"].cli == "codex"
        assert rows["News analyst"].stance is None
        assert rows["News analyst"].tldr == "Long prose without a contract line."

    def test_statuses_override_and_empty_text(self) -> None:
        rows = {r.name: r for r in build_tearsheet_rows(
            {}, {}, statuses={"market_analyst": "failed", "trader": "skipped"})}
        assert rows["Market analyst"].status == "failed"
        assert rows["Trader"].status == "skipped"
        assert rows["News analyst"].status == "empty"
