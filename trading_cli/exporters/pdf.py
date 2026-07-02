"""Optional PDF export: HTML file → PDF.

PDF is an *optional* capability. Two backends:

- ``weasyprint`` — pure-Python-ish, but needs GTK/Pango native libs on
  Windows. Installed via the ``trading-cli[pdf]`` extra.
- ``chromium`` — headless print-to-pdf using an existing Chrome / Edge /
  Chromium install (Edge ships with Windows 11, so this usually works with
  zero extra installs).

``export_pdf`` never raises: it returns a :class:`PdfOutcome` so the caller
can degrade to partial success while keeping markdown + JSON artifacts.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

PDF_BACKENDS = ("auto", "weasyprint", "chromium")

_PDF_MAGIC = b"%PDF-"

# Well-known Windows install locations checked after PATH lookup fails.
# Edge is present on every Windows 11 machine, making it the default
# zero-install backend there.
_WINDOWS_CHROMIUM_PATHS = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
)


@dataclass(frozen=True)
class PdfOutcome:
    ok: bool
    backend: str | None
    detail: str = ""


def pdf_signature_ok(path: Path) -> bool:
    """True when ``path`` starts with the ``%PDF-`` magic bytes."""
    try:
        with open(path, "rb") as f:
            return f.read(len(_PDF_MAGIC)) == _PDF_MAGIC
    except OSError:
        return False


def weasyprint_available() -> str | None:
    """Return the weasyprint version string, or None when unusable."""
    try:
        import weasyprint  # noqa: PLC0415 — optional dependency probe

        return getattr(weasyprint, "__version__", "unknown")
    except Exception:
        # ImportError, or OSError from missing GTK native libs on Windows.
        return None


def find_chromium() -> str | None:
    """Locate a Chrome/Edge/Chromium binary for headless print-to-pdf."""
    override = os.environ.get("TRADING_CLI_CHROMIUM")
    if override and Path(override).exists():
        return override
    for name in ("chrome", "msedge", "chromium", "chromium-browser", "google-chrome"):
        exe = shutil.which(name)
        if exe:
            return exe
    if sys.platform == "win32":
        for candidate in _WINDOWS_CHROMIUM_PATHS:
            if Path(candidate).exists():
                return candidate
    return None


def _export_weasyprint(html_path: Path, dest: Path) -> PdfOutcome:
    try:
        import weasyprint  # noqa: PLC0415 — optional dependency

        weasyprint.HTML(filename=str(html_path)).write_pdf(str(dest))
    except Exception as exc:
        return PdfOutcome(False, "weasyprint", f"{type(exc).__name__}: {exc}")
    if not pdf_signature_ok(dest):
        return PdfOutcome(False, "weasyprint", "output missing %PDF signature")
    return PdfOutcome(True, "weasyprint")


def _export_chromium(exe: str, html_path: Path, dest: Path, timeout_s: float) -> PdfOutcome:
    # A dedicated --user-data-dir is required: without it, launching
    # msedge/chrome while the user's browser is already running just forwards
    # to the existing process, which exits 0 without printing anything.
    # ignore_cleanup_errors: the detached browser process may still hold
    # profile files when we exit; leftover temp files are acceptable.
    with tempfile.TemporaryDirectory(
        prefix="trading-cli-pdf-", ignore_cleanup_errors=True
    ) as profile_dir:
        args = [
            exe,
            "--headless",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            f"--user-data-dir={profile_dir}",
            "--no-pdf-header-footer",
            # Absolute path required: Chromium resolves a relative
            # --print-to-pdf against its own dirs and silently writes nothing.
            f"--print-to-pdf={dest.resolve()}",
            html_path.resolve().as_uri(),
        ]
        try:
            proc = subprocess.run(
                args,
                timeout=timeout_s,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return PdfOutcome(False, "chromium", f"timed out after {timeout_s}s")
        except OSError as exc:
            return PdfOutcome(False, "chromium", f"failed to launch {exe}: {exc}")
        # Edge's launcher process can exit before the detached browser
        # process finishes writing the PDF — poll until the file appears
        # and its size is stable (still inside the profile-dir lifetime).
        deadline = time.monotonic() + min(timeout_s, 30.0)
        last_size = -1
        while time.monotonic() < deadline:
            if dest.exists():
                size = dest.stat().st_size
                if size > 0 and size == last_size:
                    break
                last_size = size
            time.sleep(0.25)
    if not dest.exists() or not pdf_signature_ok(dest):
        return PdfOutcome(
            False, "chromium",
            f"exit {proc.returncode}, no valid PDF produced by {exe}",
        )
    return PdfOutcome(True, "chromium")


def export_pdf(
    html_path: Path,
    dest: Path,
    backend: str = "auto",
    timeout_s: float = 120.0,
) -> PdfOutcome:
    """Render ``html_path`` to ``dest``. Never raises.

    ``backend='auto'`` tries weasyprint first (if importable), then a local
    Chromium/Edge/Chrome. Explicit backends fail cleanly when unavailable.
    """
    if backend not in PDF_BACKENDS:
        return PdfOutcome(False, None, f"unknown pdf backend {backend!r}")
    dest.parent.mkdir(parents=True, exist_ok=True)

    tried: list[str] = []
    if backend in ("auto", "weasyprint"):
        if weasyprint_available() is not None:
            outcome = _export_weasyprint(html_path, dest)
            if outcome.ok or backend == "weasyprint":
                return outcome
            tried.append(f"weasyprint ({outcome.detail})")
        elif backend == "weasyprint":
            return PdfOutcome(
                False, "weasyprint",
                "weasyprint not installed — pip install 'trading-cli[pdf]'",
            )
        else:
            tried.append("weasyprint (not installed)")

    exe = find_chromium()
    if exe is None:
        tried.append("chromium (no Chrome/Edge/Chromium found)")
        return PdfOutcome(
            False, None,
            "no usable PDF backend: " + "; ".join(tried),
        )
    outcome = _export_chromium(exe, html_path, dest, timeout_s)
    if outcome.ok:
        return outcome
    tried.append(f"chromium ({outcome.detail})")
    return PdfOutcome(False, None, "no usable PDF backend: " + "; ".join(tried))
