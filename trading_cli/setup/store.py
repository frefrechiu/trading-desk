"""User-level setup persistence: config.json + credentials.env.

Both live under ``$TRADINGAGENTS_HOME`` (default ``~/.tradingagents``, the
same home dir the engine already uses for logs/cache/memory). The config
holds only non-secret keys; secrets go in ``credentials.env``, which fills
``os.environ`` gaps at startup — a variable already set in the real
environment always wins.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from trading_cli.exporters.fsio import atomic_write_text


def tradingagents_home() -> Path:
    """Resolve the settings home, honoring the TRADINGAGENTS_HOME override."""
    override = os.environ.get("TRADINGAGENTS_HOME")
    return Path(override) if override else Path.home() / ".tradingagents"


def user_config_path() -> Path:
    return tradingagents_home() / "config.json"


def env_file_path() -> Path:
    return tradingagents_home() / "credentials.env"


def load_user_config() -> dict | None:
    """Read the user config, or None when no setup has been saved.

    Raises json.JSONDecodeError on a corrupt file — callers decide whether
    to fail fast (analyze) or offer a fresh start (setup wizard).
    """
    path = user_config_path()
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def write_user_config(cfg: dict) -> Path:
    """Merge ``cfg`` over any existing user config and write atomically.

    Merging (not replacing) preserves keys the wizard doesn't manage —
    hand-added power-user settings survive a re-run.
    """
    path = user_config_path()
    try:
        existing = load_user_config() or {}
    except json.JSONDecodeError:
        # Corrupt file: keep the evidence, start fresh (spec §6.6).
        backup = path.with_suffix(".json.bak")
        backup.write_bytes(path.read_bytes())
        existing = {}
    merged = {**existing, **cfg}
    atomic_write_text(path, json.dumps(merged, indent=2) + "\n")
    return path


def parse_env_file(text: str) -> dict[str, str]:
    """Parse KEY=VALUE lines; '#' comments, blanks, and CRLF tolerated."""
    entries: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        var, _, value = line.partition("=")
        var = var.strip()
        if var and " " not in var:
            entries[var] = value.strip()
    return entries


def load_env_file() -> int:
    """Apply credentials.env to os.environ (gaps only). Returns count applied."""
    path = env_file_path()
    if not path.exists():
        return 0
    applied = 0
    for var, value in parse_env_file(path.read_text(encoding="utf-8")).items():
        if var not in os.environ:
            os.environ[var] = value
            applied += 1
    return applied


def write_env_entry(var: str, value: str) -> Path:
    """Set ``var`` in credentials.env (replace existing line or append)."""
    path = env_file_path()
    entries: dict[str, str] = {}
    if path.exists():
        entries = parse_env_file(path.read_text(encoding="utf-8"))
    entries[var] = value
    body = "\n".join(f"{k}={v}" for k, v in entries.items()) + "\n"
    atomic_write_text(path, body)
    try:
        os.chmod(path, 0o600)  # best-effort; not enforced by Windows ACLs
    except OSError:
        pass
    return path
