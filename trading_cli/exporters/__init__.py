"""Multi-format report export orchestration.

One entry point, :func:`export_run`, derives every artifact from the same
markdown report text (single source of truth) and finishes by writing
``manifest.json`` — always last, so discovery can trust that a manifest's
presence means the run's artifacts are final.

Failure policy: HTML/PDF are best-effort. A failed optional export degrades
the run to ``partial`` (recorded in both result.json and the manifest) but
never discards markdown or JSON artifacts, and never raises.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Collection

from trading_cli.exporters.fsio import allocate_run_id, atomic_write_text
from trading_cli.exporters.html import export_html
from trading_cli.exporters.markdown import export_markdown
from trading_cli.exporters.models import (
    DEFAULT_FORMATS,
    KNOWN_FORMATS,
    ArtifactPaths,
    ExportState,
    ReportArtifacts,
    RunManifest,
    RunResult,
    RunStatus,
    relativize,
)
from trading_cli.exporters.pdf import export_pdf, find_chromium, weasyprint_available

__all__ = [
    "DEFAULT_FORMATS",
    "KNOWN_FORMATS",
    "allocate_run_id",
    "export_run",
    "parse_formats",
]

logger = logging.getLogger(__name__)


def parse_formats(spec: str) -> set[str]:
    """Parse a ``--formats`` value like ``"md,html,pdf"``; raise on unknowns."""
    formats = {part.strip().lower() for part in spec.split(",") if part.strip()}
    unknown = formats - set(KNOWN_FORMATS)
    if unknown:
        raise ValueError(
            f"unknown format(s): {', '.join(sorted(unknown))} "
            f"(choose from {', '.join(KNOWN_FORMATS)})"
        )
    if not formats:
        raise ValueError("at least one format is required")
    return formats


def export_run(
    *,
    report_markdown: str,
    result: RunResult,
    run_config: dict,
    model_assignments: dict[str, str],
    validation_issues: list[str],
    formats: Collection[str],
    requested_model_assignments: dict[str, str] | None = None,
    reports_dir: Path,
    outputs_dir: Path,
    project_root: Path,
    started_at: datetime,
    markdown_override: Path | None = None,
    pdf_backend: str = "auto",
    provenance: dict | None = None,
) -> tuple[ReportArtifacts, RunManifest]:
    """Write all requested artifacts for one analysis run.

    ``markdown_override`` preserves the legacy ``--output PATH`` contract:
    when set, the markdown goes to that exact path instead of
    ``reports/{TICKER}_{DATE}_{RUN_ID}.md``.
    """
    formats = set(formats)
    ticker, as_of, run_id = result.ticker, result.as_of, result.run_id
    stem = f"{ticker}_{as_of}_{run_id}"
    run_dir = outputs_dir / stem
    run_dir.mkdir(parents=True, exist_ok=True)

    export_status: dict[str, ExportState] = {}
    warnings: list[str] = []
    artifacts = ReportArtifacts(run_id=run_id)

    # --- markdown: the human-readable source of truth -----------------------
    if "md" in formats:
        md_path = markdown_override or (reports_dir / f"{stem}.md")
        export_markdown(report_markdown, md_path)
        artifacts.markdown_path = md_path
        export_status["md"] = ExportState.OK
    else:
        export_status["md"] = ExportState.SKIPPED

    # --- html: rendered from the same markdown text -------------------------
    title = f"Trading Research Report — {ticker} ({as_of})"
    want_html = "html" in formats
    want_pdf = "pdf" in formats
    html_path: Path | None = None
    if want_html or want_pdf:
        try:
            html_path = export_html(report_markdown, title,
                                    run_dir / "report.html", result=result)
            artifacts.html_path = html_path
            export_status["html"] = ExportState.OK
        except Exception as exc:  # markdown/template edge cases must not kill md+json
            logger.warning("HTML export failed: %s", exc)
            warnings.append(f"html export failed: {type(exc).__name__}: {exc}")
            export_status["html"] = ExportState.FAILED
    else:
        export_status["html"] = ExportState.SKIPPED

    # --- pdf: derived from the HTML artifact (optional backend) -------------
    if want_pdf:
        if html_path is None:
            warnings.append("pdf export skipped: html generation failed")
            export_status["pdf"] = ExportState.FAILED
        elif weasyprint_available() is None and find_chromium() is None:
            # No backend on this machine: a *default-formats* run must not
            # fail over an optional artifact. Recorded as skipped (not
            # failed) and kept out of `warnings`, which drive exit codes.
            export_status["pdf"] = ExportState.SKIPPED
        else:
            outcome = export_pdf(html_path, run_dir / "report.pdf", backend=pdf_backend)
            if outcome.ok:
                artifacts.pdf_path = run_dir / "report.pdf"
                export_status["pdf"] = ExportState.OK
            else:
                warnings.append(f"pdf export failed: {outcome.detail}")
                export_status["pdf"] = ExportState.FAILED
    else:
        export_status["pdf"] = ExportState.SKIPPED

    # --- result.json ---------------------------------------------------------
    requested_failed = any(
        export_status.get(fmt) == ExportState.FAILED for fmt in formats
    )
    result.warnings = [*result.warnings, *warnings]
    if requested_failed and result.status == RunStatus.COMPLETE:
        result.status = RunStatus.PARTIAL
    if "json" in formats:
        result_path = run_dir / "result.json"
        atomic_write_text(result_path, result.model_dump_json(indent=2))
        artifacts.result_path = result_path
        export_status["json"] = ExportState.OK
    else:
        export_status["json"] = ExportState.SKIPPED

    # --- manifest.json: always written, always last --------------------------
    manifest_path = run_dir / "manifest.json"
    completed_at = datetime.now(timezone.utc)
    manifest = RunManifest(
        run_id=run_id,
        ticker=ticker,
        as_of=as_of,
        status=result.status,
        created_at=started_at.isoformat(timespec="seconds"),
        completed_at=completed_at.isoformat(timespec="seconds"),
        duration_seconds=round((completed_at - started_at).total_seconds(), 3),
        config=run_config,
        model_assignments=model_assignments,
        requested_model_assignments=(
            requested_model_assignments
            if requested_model_assignments is not None
            else dict(model_assignments)
        ),
        artifacts=ArtifactPaths(
            markdown=relativize(artifacts.markdown_path, project_root)
            if artifacts.markdown_path else None,
            html=relativize(artifacts.html_path, project_root)
            if artifacts.html_path else None,
            pdf=relativize(artifacts.pdf_path, project_root)
            if artifacts.pdf_path else None,
            result_json=relativize(artifacts.result_path, project_root)
            if artifacts.result_path else None,
            manifest=relativize(manifest_path, project_root),
        ),
        agent_statuses=result.agents,
        validation_issues=validation_issues,
        export_status=export_status,
        warnings=warnings,
        provenance=provenance or {},
    )
    atomic_write_text(manifest_path, manifest.model_dump_json(indent=2))
    artifacts.manifest_path = manifest_path
    return artifacts, manifest
