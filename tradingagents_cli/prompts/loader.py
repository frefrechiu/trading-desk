"""Package-resource prompt loader with explicit placeholder validation.

Agent prompt *text* lives in Markdown files next to this module (packaged
into wheels by hatchling); tools, graph state transitions, routing, and
Pydantic schemas stay in Python. Each file carries YAML-style frontmatter:

    ---
    id: market_analyst
    version: 1
    output_schema: MarketAnalysis      # optional
    placeholders: history, ticker      # required iff the body has {holes}
    ---
    ...prompt text with {history} etc...

Validation is strict and load-time:

- frontmatter must declare ``id`` and ``version``;
- the declared ``placeholders`` set must exactly match the ``{name}`` fields
  found in the body (catches typos in either place);
- :meth:`PromptTemplate.render` rejects missing *and* unexpected variables.

Multi-message prompts (e.g. the trader's system + user pair) mark sections
with ``<!-- section: name -->`` comment lines; single-section files expose
their text under the default section ``body``.
"""

from __future__ import annotations

import re
import string
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
from types import MappingProxyType
from typing import Mapping

__all__ = ["PromptError", "PromptTemplate", "load_prompt", "parse_prompt"]

_FRONTMATTER_KEYS = {"id", "version", "output_schema", "placeholders"}
_SECTION_RE = re.compile(r"^<!--\s*section:\s*([a-z_][a-z0-9_]*)\s*-->\s*$", re.MULTILINE)
DEFAULT_SECTION = "body"


class PromptError(ValueError):
    """Raised for malformed prompt files or bad render() arguments."""


@dataclass(frozen=True)
class PromptTemplate:
    """One parsed prompt file."""

    id: str
    version: int
    output_schema: str | None
    placeholders: frozenset[str]
    sections: Mapping[str, str]

    @property
    def body(self) -> str:
        """Text of the default section (single-section files)."""
        return self.section(DEFAULT_SECTION)

    def section(self, name: str) -> str:
        if name not in self.sections:
            raise PromptError(
                f"prompt {self.id!r} has no section {name!r} "
                f"(available: {', '.join(sorted(self.sections))})"
            )
        return self.sections[name]

    def render(self, section: str = DEFAULT_SECTION, **values: object) -> str:
        """Format one section, rejecting missing or unexpected variables."""
        text = self.section(section)
        needed = _extract_placeholders(text, self.id)
        missing = needed - values.keys()
        if missing:
            raise PromptError(
                f"prompt {self.id!r} section {section!r} missing placeholder "
                f"value(s): {', '.join(sorted(missing))}"
            )
        extra = values.keys() - needed
        if extra:
            raise PromptError(
                f"prompt {self.id!r} section {section!r} got unexpected "
                f"value(s): {', '.join(sorted(extra))}"
            )
        return text.format(**values)


def _extract_placeholders(text: str, prompt_id: str) -> frozenset[str]:
    """Collect ``{name}`` fields; reject positional or non-identifier holes."""
    try:
        fields = {
            field for _, field, _, _ in string.Formatter().parse(text)
            if field is not None
        }
    except ValueError as exc:
        raise PromptError(f"prompt {prompt_id!r}: invalid format string: {exc}") from exc
    for field in fields:
        if not field.isidentifier():
            raise PromptError(
                f"prompt {prompt_id!r}: placeholder {{{field or ''}}} must be a "
                "named identifier (positional/attribute holes are not allowed)"
            )
    return frozenset(fields)


def _parse_frontmatter(raw: str, relpath: str) -> tuple[dict[str, str], str]:
    if not raw.startswith("---\n"):
        raise PromptError(f"{relpath}: missing '---' frontmatter block")
    end = raw.find("\n---", 4)
    if end == -1:
        raise PromptError(f"{relpath}: unterminated frontmatter block")
    header, rest = raw[4:end], raw[end + 4 :]
    meta: dict[str, str] = {}
    for line in header.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition(":")
        key = key.strip()
        if not sep or key not in _FRONTMATTER_KEYS:
            raise PromptError(f"{relpath}: unexpected frontmatter line {line!r}")
        meta[key] = value.strip()
    # Body: drop the newline that terminates the closing '---' and at most
    # one trailing newline (POSIX EOF); interior whitespace is preserved.
    body = rest[1:] if rest.startswith("\n") else rest
    if body.endswith("\n"):
        body = body[:-1]
    return meta, body


def _split_sections(body: str, relpath: str) -> dict[str, str]:
    matches = list(_SECTION_RE.finditer(body))
    if not matches:
        return {DEFAULT_SECTION: body}
    if body[: matches[0].start()].strip():
        raise PromptError(f"{relpath}: text before the first section marker")
    sections: dict[str, str] = {}
    for i, m in enumerate(matches):
        start = m.end() + 1  # skip the marker's trailing newline
        end = matches[i + 1].start() if i + 1 < len(matches) else len(body)
        name = m.group(1)
        if name in sections:
            raise PromptError(f"{relpath}: duplicate section {name!r}")
        sections[name] = body[start:end].strip("\n")
    return sections


@lru_cache(maxsize=None)
def load_prompt(relpath: str) -> PromptTemplate:
    """Load and validate a prompt file from this package (e.g. ``analysts/market.md``)."""
    try:
        raw = (
            resources.files(__package__)
            .joinpath(relpath)
            .read_text(encoding="utf-8")
        )
    except (FileNotFoundError, ModuleNotFoundError) as exc:
        raise PromptError(f"prompt file not found: {relpath}") from exc
    return parse_prompt(raw, relpath)


def parse_prompt(raw: str, relpath: str = "<inline>") -> PromptTemplate:
    """Parse and validate raw prompt-file text (frontmatter + body)."""
    meta, body = _parse_frontmatter(raw, relpath)
    for required in ("id", "version"):
        if not meta.get(required):
            raise PromptError(f"{relpath}: frontmatter is missing {required!r}")
    try:
        version = int(meta["version"])
    except ValueError as exc:
        raise PromptError(f"{relpath}: version must be an integer") from exc

    sections = _split_sections(body, relpath)
    found: set[str] = set()
    for text in sections.values():
        found |= _extract_placeholders(text, meta["id"])
    declared = frozenset(
        p.strip() for p in meta.get("placeholders", "").split(",") if p.strip()
    )
    if declared != found:
        raise PromptError(
            f"{relpath}: declared placeholders {sorted(declared)} do not match "
            f"the body's placeholders {sorted(found)}"
        )

    return PromptTemplate(
        id=meta["id"],
        version=version,
        output_schema=meta.get("output_schema") or None,
        placeholders=declared,
        sections=MappingProxyType(sections),
    )
