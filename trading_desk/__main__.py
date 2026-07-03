"""Entry point: ``python -m trading_desk`` and the ``trading-desk`` console script."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from trading_desk import __version__
from trading_desk.app import TradingDeskApp, _force_utf8_stdout


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="trading-desk",
        description="Rich TUI dashboard for multi-agent ticker research.",
    )
    parser.add_argument("-V", "--version", action="version", version=f"trading-desk {__version__}")
    parser.add_argument(
        "--project",
        type=Path,
        default=None,
        help="Path to the trading-cli project root (defaults to the install location).",
    )
    parser.add_argument(
        "--depth",
        choices=["quick", "standard", "deep"],
        default="quick",
        help="Default depth passed to trading-cli analyze (default: quick).",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Optional --config JSON path passed to trading-cli analyze.",
    )
    args = parser.parse_args(argv)

    # Wizard-stored credentials reach API-mode child runs via inherited env.
    from trading_cli.setup.store import load_env_file

    load_env_file()

    _force_utf8_stdout()
    app = TradingDeskApp(project=args.project, depth=args.depth, config_path=args.config)
    app.run()
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
