"""PortfolioDecision.conviction feeds the tearsheet verdict strip (spec §5.1)."""

import pytest
from pydantic import ValidationError

from tradingagents_cli.agents.schemas import (
    PortfolioDecision,
    PortfolioRating,
    render_pm_decision,
)


def _decision(**kwargs) -> PortfolioDecision:
    return PortfolioDecision(
        rating=PortfolioRating.BUY,
        executive_summary="Enter staged over 4-6 weeks; cap at 4%.",
        investment_thesis="HBM demand cycle is early.",
        **kwargs,
    )


def test_render_includes_conviction() -> None:
    out = render_pm_decision(_decision(conviction=7))
    assert "**Conviction**: 7/10" in out


def test_render_omits_missing_conviction() -> None:
    assert "Conviction" not in render_pm_decision(_decision())


def test_conviction_bounds_validated() -> None:
    with pytest.raises(ValidationError):
        _decision(conviction=11)
    with pytest.raises(ValidationError):
        _decision(conviction=0)
