"""Cross-platform paths for trading-desk state.

We use ``platformdirs`` so user data lives in the OS-conventional location:

- Windows: ``%LOCALAPPDATA%\\trading-desk``
- macOS:   ``~/Library/Application Support/trading-desk``
- Linux:   ``~/.local/share/trading-desk`` (or ``$XDG_DATA_HOME/trading-desk``)

The ``project_root()`` helper finds the directory containing the
``trading-cli`` install (so we know where to point reports/logs at when
the user invokes trading-desk from elsewhere on disk).
"""

from __future__ import annotations

import os
from pathlib import Path

from platformdirs import user_data_path

APP_NAME = "trading-desk"


def data_dir() -> Path:
    """Root for user-writable trading-desk state (watchlist, settings)."""
    p = user_data_path(APP_NAME, appauthor=False)
    p.mkdir(parents=True, exist_ok=True)
    return p


def watchlist_path() -> Path:
    return data_dir() / "watchlist.json"


def settings_path() -> Path:
    return data_dir() / "settings.json"


def project_root(override: str | None = None) -> Path:
    """Return where the trading-cli project lives.

    Resolution order:
    1. ``override`` argument (explicit caller)
    2. ``TRADING_DESK_PROJECT`` env var (per-shell override)
    3. The trading_desk package's grandparent dir, which is the repo root
       when running from an editable install.

    The returned path will contain ``outputs/``, ``logs/``, and the
    ``trading-cli`` script (or be invokable to find them).
    """
    if override:
        return Path(override).expanduser().resolve()
    env = os.environ.get("TRADING_DESK_PROJECT")
    if env:
        return Path(env).expanduser().resolve()
    # trading_desk/paths.py -> trading_desk/ -> project root
    return Path(__file__).resolve().parent.parent


def outputs_dir(project: Path | None = None) -> Path:
    return (project or project_root()) / "outputs"


def reports_dir(project: Path | None = None) -> Path:
    """Markdown reports for the multi-format layout (reports/{T}_{D}_{RUN}.md)."""
    return (project or project_root()) / "reports"


def logs_dir(project: Path | None = None) -> Path:
    return (project or project_root()) / "logs"
