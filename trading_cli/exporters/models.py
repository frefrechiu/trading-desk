"""Typed artifact models for multi-format report exports.

``result.json`` and ``manifest.json`` are validated with these Pydantic
models both when written (``trading-cli analyze``) and when read back
(``trading-desk`` manifest discovery and the test suite). The manifest is
written last, so its presence signals that a run's artifacts are final.
"""

from __future__ import annotations

import re
from enum import Enum
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, Field

SCHEMA_VERSION = "1.1"

#: Formats the ``--formats`` CLI option accepts.
KNOWN_FORMATS = ("md", "html", "pdf", "json")

#: Default formats for new-layout runs. PDF ships by default (spec §5.5):
#: export_pdf degrades gracefully (failure warning) when no backend exists.
DEFAULT_FORMATS = ("md", "html", "pdf", "json")


class RunStatus(str, Enum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    FAILED = "failed"


class ExportState(str, Enum):
    OK = "ok"
    FAILED = "failed"
    SKIPPED = "skipped"


class AgentResult(BaseModel):
    """Per-agent outcome recorded in result.json and the manifest."""

    name: str
    cli: Optional[str] = None
    status: str = "ok"  # ok | empty | error (happy) / completed | failed | skipped (aborted)
    error: Optional[str] = None
    # Tearsheet fields (schema 1.1), parsed best-effort from the agent's
    # report text. None on legacy 1.0 artifacts and when extraction fails.
    stance: Optional[str] = None  # Bullish | Bearish | Neutral
    tldr: Optional[str] = None


class Decision(BaseModel):
    rating: Optional[str] = None  # BUY / OVERWEIGHT / HOLD / UNDERWEIGHT / SELL
    text: str = ""


class SourceRef(BaseModel):
    """Provenance of one report section: which agent produced it via which CLI."""

    agent: str
    cli: Optional[str] = None
    kind: str = "llm-cli"


class RunResult(BaseModel):
    """Schema for ``result.json``."""

    schema_version: str = SCHEMA_VERSION
    run_id: str
    ticker: str
    as_of: str  # YYYY-MM-DD
    status: RunStatus
    decision: Decision = Field(default_factory=Decision)
    agents: list[AgentResult] = Field(default_factory=list)
    sources: list[SourceRef] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    # Provider transparency: what the config asked for vs. what actually ran
    # (differs only when an explicit --fallback-cli remap was applied).
    requested_providers: dict[str, str] = Field(default_factory=dict)
    effective_providers: dict[str, str] = Field(default_factory=dict)
    # Tearsheet rows (schema 1.1): one entry per pipeline agent with parsed
    # stance/tldr — distinct from ``agents``, which holds report *sections*.
    # Empty on legacy 1.0 artifacts.
    tearsheet: list[AgentResult] = Field(default_factory=list)


class ArtifactPaths(BaseModel):
    """Artifact locations recorded in the manifest.

    Paths are stored POSIX-style relative to the project root (the parent of
    the outputs directory) when possible, absolute otherwise (e.g. custom
    ``--reports-dir`` on another drive). ``None`` means the artifact was not
    produced.
    """

    markdown: Optional[str] = None
    html: Optional[str] = None
    pdf: Optional[str] = None
    result_json: Optional[str] = None
    manifest: Optional[str] = None


class RunManifest(BaseModel):
    """Schema for ``manifest.json``."""

    schema_version: str = SCHEMA_VERSION
    run_id: str
    ticker: str
    as_of: str
    status: RunStatus
    created_at: str  # ISO-8601 UTC
    completed_at: str
    duration_seconds: float
    config: dict = Field(default_factory=dict)
    model_assignments: dict[str, str] = Field(default_factory=dict)
    # Pre-fallback mapping as configured; equals model_assignments unless an
    # explicit --fallback-cli remap was applied.
    requested_model_assignments: dict[str, str] = Field(default_factory=dict)
    artifacts: ArtifactPaths = Field(default_factory=ArtifactPaths)
    agent_statuses: list[AgentResult] = Field(default_factory=list)
    validation_issues: list[str] = Field(default_factory=list)
    export_status: dict[str, ExportState] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    provenance: dict = Field(default_factory=dict)


class ReportArtifacts(BaseModel):
    """Resolved on-disk locations of a run's artifacts (absolute paths)."""

    run_id: str
    markdown_path: Optional[Path] = None
    html_path: Optional[Path] = None
    pdf_path: Optional[Path] = None
    result_path: Optional[Path] = None
    manifest_path: Optional[Path] = None


# ---------------------------------------------------------------------------
# Decision-rating extraction
# ---------------------------------------------------------------------------

_RATING_HEADER_RE = re.compile(
    r"\*\*Rating\*\*:\s*(Buy|Overweight|Hold|Underweight|Sell)", re.IGNORECASE
)
_FINAL_DECISION_RE = re.compile(
    r"FINAL TRADING DECISION:\s*\*?\*?(BUY|HOLD|SELL|OVERWEIGHT|UNDERWEIGHT)",
    re.IGNORECASE,
)
_BARE_RATING_RE = re.compile(
    r"\b(BUY|HOLD|SELL|OVERWEIGHT|UNDERWEIGHT)\b", re.IGNORECASE
)


def extract_rating(decision_text: str) -> str | None:
    """Best-effort rating extraction from the PM's decision markdown.

    Tries the structured ``**Rating**:`` header first, then the legacy
    ``FINAL TRADING DECISION:`` marker, then the last bare rating word.
    """
    if not decision_text:
        return None
    m = _RATING_HEADER_RE.search(decision_text)
    if m:
        return m.group(1).upper()
    m = _FINAL_DECISION_RE.search(decision_text)
    if m:
        return m.group(1).upper()
    matches = list(_BARE_RATING_RE.finditer(decision_text))
    if matches:
        return matches[-1].group(1).upper()
    return None


def relativize(path: Path, root: Path) -> str:
    """Render ``path`` relative to ``root`` (POSIX separators) when possible.

    Falls back to the absolute path when ``path`` is outside ``root`` —
    e.g. a custom ``--reports-dir`` on a different drive.
    """
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path.resolve())


def resolve_artifact(recorded: str | None, root: Path) -> Path | None:
    """Inverse of :func:`relativize`: resolve a manifest-recorded path."""
    if not recorded:
        return None
    p = Path(recorded)
    return p if p.is_absolute() else root / p
