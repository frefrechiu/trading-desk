"""Prompt loader: frontmatter parsing, sections, and placeholder validation."""

from __future__ import annotations

import pytest

from tradingagents_cli.prompts import PromptError, load_prompt, parse_prompt


def _raw(body: str, *, id: str = "test_prompt", version: str = "1",
         extra: str = "") -> str:
    return f"---\nid: {id}\nversion: {version}\n{extra}---\n{body}\n"


class TestParsePrompt:
    def test_minimal_prompt_parses(self) -> None:
        t = parse_prompt(_raw("Hello world."))
        assert t.id == "test_prompt"
        assert t.version == 1
        assert t.output_schema is None
        assert t.body == "Hello world."

    def test_output_schema_parsed(self) -> None:
        t = parse_prompt(_raw("x", extra="output_schema: ResearchPlan\n"))
        assert t.output_schema == "ResearchPlan"

    def test_comment_lines_ignored(self) -> None:
        t = parse_prompt(_raw("x", extra="# just a comment\n"))
        assert t.body == "x"

    def test_missing_frontmatter_block(self) -> None:
        with pytest.raises(PromptError, match="frontmatter"):
            parse_prompt("no frontmatter here")

    def test_unterminated_frontmatter(self) -> None:
        with pytest.raises(PromptError, match="unterminated"):
            parse_prompt("---\nid: x\nversion: 1\nbody without close")

    def test_missing_id_rejected(self) -> None:
        with pytest.raises(PromptError, match="'id'"):
            parse_prompt("---\nversion: 1\n---\nbody")

    def test_missing_version_rejected(self) -> None:
        with pytest.raises(PromptError, match="'version'"):
            parse_prompt("---\nid: x\n---\nbody")

    def test_non_integer_version_rejected(self) -> None:
        with pytest.raises(PromptError, match="integer"):
            parse_prompt(_raw("body", version="one"))

    def test_unknown_frontmatter_key_rejected(self) -> None:
        with pytest.raises(PromptError, match="unexpected frontmatter"):
            parse_prompt(_raw("body", extra="model: gpt\n"))

    def test_declared_placeholder_missing_from_body(self) -> None:
        with pytest.raises(PromptError, match="do not match"):
            parse_prompt(_raw("no holes here", extra="placeholders: ticker\n"))

    def test_undeclared_placeholder_in_body(self) -> None:
        with pytest.raises(PromptError, match="do not match"):
            parse_prompt(_raw("hello {ticker}"))

    def test_declared_matching_placeholders_accepted(self) -> None:
        t = parse_prompt(_raw("hi {a} and {b}", extra="placeholders: a, b\n"))
        assert t.placeholders == {"a", "b"}

    def test_positional_placeholder_rejected(self) -> None:
        with pytest.raises(PromptError, match="named identifier"):
            parse_prompt(_raw("value: {}", extra="placeholders: x\n"))

    def test_invalid_format_string_rejected(self) -> None:
        with pytest.raises(PromptError, match="invalid format string"):
            parse_prompt(_raw("unmatched { brace"))


class TestSections:
    RAW = (
        "---\nid: multi\nversion: 2\nplaceholders: name\n---\n"
        "<!-- section: system -->\nSystem text.\n"
        "<!-- section: user -->\nHello {name}!\n"
    )

    def test_multi_section_parse(self) -> None:
        t = parse_prompt(self.RAW)
        assert set(t.sections) == {"system", "user"}
        assert t.section("system") == "System text."

    def test_unknown_section_access(self) -> None:
        t = parse_prompt(self.RAW)
        with pytest.raises(PromptError, match="no section"):
            t.section("footer")

    def test_default_body_missing_for_sectioned_prompt(self) -> None:
        t = parse_prompt(self.RAW)
        with pytest.raises(PromptError, match="no section"):
            _ = t.body

    def test_duplicate_section_rejected(self) -> None:
        raw = (
            "---\nid: d\nversion: 1\n---\n"
            "<!-- section: a -->\nx\n<!-- section: a -->\ny\n"
        )
        with pytest.raises(PromptError, match="duplicate section"):
            parse_prompt(raw)

    def test_text_before_first_marker_rejected(self) -> None:
        raw = "---\nid: d\nversion: 1\n---\nstray\n<!-- section: a -->\nx\n"
        with pytest.raises(PromptError, match="before the first section"):
            parse_prompt(raw)


class TestRender:
    def test_render_success(self) -> None:
        t = parse_prompt(_raw("Hi {who}", extra="placeholders: who\n"))
        assert t.render(who="team") == "Hi team"

    def test_render_missing_placeholder_rejected(self) -> None:
        t = parse_prompt(_raw("Hi {who}", extra="placeholders: who\n"))
        with pytest.raises(PromptError, match="missing placeholder"):
            t.render()

    def test_render_unexpected_value_rejected(self) -> None:
        t = parse_prompt(_raw("Hi {who}", extra="placeholders: who\n"))
        with pytest.raises(PromptError, match="unexpected"):
            t.render(who="x", extra="y")

    def test_render_section_scoped_placeholders(self) -> None:
        t = parse_prompt(TestSections.RAW)
        assert t.render(section="user", name="desk") == "Hello desk!"
        # The system section has no holes: no values accepted.
        assert t.render(section="system") == "System text."
        with pytest.raises(PromptError, match="unexpected"):
            t.render(section="system", name="x")

    def test_values_containing_braces_stay_literal(self) -> None:
        # Report bodies routinely contain "{...}" (e.g. JSON snippets); they
        # must be inserted verbatim, never re-formatted.
        t = parse_prompt(_raw("Report: {report}", extra="placeholders: report\n"))
        assert t.render(report='{"a": 1}') == 'Report: {"a": 1}'


class TestLoadPrompt:
    def test_not_found_raises_prompt_error(self) -> None:
        with pytest.raises(PromptError, match="not found"):
            load_prompt("analysts/does-not-exist.md")

    def test_cached_instance_returned(self) -> None:
        assert load_prompt("trader.md") is load_prompt("trader.md")
