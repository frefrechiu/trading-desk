"""Packaged prompt files: package-resource loading and per-agent contracts."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import zipfile
from importlib import resources
from pathlib import Path

import pytest

from tradingagents_cli.prompts import ALL_PROMPT_FILES, load_prompt


@pytest.mark.parametrize("relpath", ALL_PROMPT_FILES)
def test_prompt_loads_from_package_resources(relpath: str) -> None:
    template = load_prompt(relpath)
    assert template.id
    assert template.version >= 1
    assert any(text.strip() for text in template.sections.values())


def test_prompt_ids_are_unique() -> None:
    ids = [load_prompt(rel).id for rel in ALL_PROMPT_FILES]
    assert len(ids) == len(set(ids))


def test_output_schemas_stay_in_python() -> None:
    """Frontmatter may *name* a schema, but the definition lives in Python."""
    import tradingagents_cli.agents.schemas as schemas

    for rel in ALL_PROMPT_FILES:
        template = load_prompt(rel)
        if template.output_schema is not None:
            assert hasattr(schemas, template.output_schema), (
                f"{rel}: output_schema {template.output_schema!r} has no "
                "matching Pydantic model in agents/schemas.py"
            )


# Placeholder contracts: exactly the keyword arguments each agent factory
# passes to render(). A drift on either side fails here, not mid-run.
_REPORT_KEYS = {
    "market_research_report", "sentiment_report", "news_report",
    "fundamentals_report", "history",
}
EXPECTED_PLACEHOLDERS = {
    "analysts/collaboration.md": {
        "tool_names", "system_message", "current_date", "instrument_context",
    },
    "analysts/market.md": set(),
    "analysts/fundamentals.md": set(),
    "analysts/news.md": set(),
    "analysts/social.md": set(),
    "researchers/bull.md": _REPORT_KEYS | {"current_response"},
    "researchers/bear.md": _REPORT_KEYS | {"current_response"},
    "risk/aggressive.md": _REPORT_KEYS | {
        "trader_decision", "current_conservative_response", "current_neutral_response",
    },
    "risk/conservative.md": _REPORT_KEYS | {
        "trader_decision", "current_aggressive_response", "current_neutral_response",
    },
    "risk/neutral.md": _REPORT_KEYS | {
        "trader_decision", "current_aggressive_response", "current_conservative_response",
    },
    "managers/research.md": {"instrument_context", "history"},
    "managers/portfolio.md": {
        "instrument_context", "research_plan", "trader_plan", "lessons_line",
        "history", "language_instruction",
    },
    "trader.md": {"company_name", "instrument_context", "investment_plan"},
}


@pytest.mark.parametrize("relpath", ALL_PROMPT_FILES)
def test_placeholder_contract(relpath: str) -> None:
    assert set(load_prompt(relpath).placeholders) == EXPECTED_PLACEHOLDERS[relpath]


def test_all_files_enumerable_via_importlib_resources() -> None:
    pkg = resources.files("tradingagents_cli.prompts")
    for rel in ALL_PROMPT_FILES:
        assert pkg.joinpath(rel).is_file(), f"{rel} missing from package data"


def test_trader_prompt_has_system_and_user_sections() -> None:
    template = load_prompt("trader.md")
    assert set(template.sections) == {"system", "user"}


@pytest.mark.skipif(
    importlib.util.find_spec("build") is None
    and importlib.util.find_spec("hatchling") is None,
    reason="wheel build tooling (build/hatchling) not installed",
)
@pytest.mark.integration
def test_built_wheel_contains_prompt_markdown(tmp_path: Path) -> None:
    """Building the wheel must package every prompt .md file."""
    project_dir = Path(__file__).resolve().parent.parent
    subprocess.run(
        [sys.executable, "-m", "build", "--wheel", "--outdir", str(tmp_path),
         str(project_dir)],
        check=True,
        capture_output=True,
    )
    wheels = list(tmp_path.glob("*.whl"))
    assert wheels, "no wheel produced"
    with zipfile.ZipFile(wheels[0]) as whl:
        names = set(whl.namelist())
    for rel in ALL_PROMPT_FILES:
        assert f"tradingagents_cli/prompts/{rel}" in names
