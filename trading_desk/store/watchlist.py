"""Persistent watchlist with cross-process safety.

Per Discover Risk #4: two trading-desk instances must not corrupt each other's
state, hand-edited corrupted files must be recoverable, and schema must be
forward-versioned.

Design:

- File location: ``platformdirs.user_data_path("trading-desk") / "watchlist.json"``
- Schema: ``WatchlistFile{schema_version, items: [WatchItem]}``  — pydantic v2
- Cross-process: ``filelock.FileLock`` on a sibling ``watchlist.lock``
- Atomic write: write to temp file in same dir, then ``os.replace`` (atomic on
  same volume on NTFS, atomic everywhere on POSIX)
- Corruption: rename to ``watchlist.corrupt.<timestamp>.json`` and start fresh
"""

from __future__ import annotations

import logging
import os
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path

from filelock import FileLock, Timeout
from pydantic import BaseModel, Field, ValidationError

from trading_desk.paths import watchlist_path

logger = logging.getLogger(__name__)


class WatchItem(BaseModel):
    ticker: str
    last_run_date: date | None = None
    last_decision: str | None = None
    tags: list[str] = []
    notes: str = ""
    added_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class WatchlistFile(BaseModel):
    schema_version: int = 1
    items: list[WatchItem] = []


_LOCK_TIMEOUT_S = 5.0


class WatchlistStore:
    """Cross-process-safe persistent watchlist."""

    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path is not None else watchlist_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = FileLock(str(self.path) + ".lock", timeout=_LOCK_TIMEOUT_S)

    # -- read --------------------------------------------------------------

    def load(self, *, _allow_quarantine: bool = False) -> WatchlistFile:
        """Load and validate. If corrupt, quarantine ONLY when called from
        inside the lock (mutators set ``_allow_quarantine=True``).

        Quarantine is gated behind the lock to prevent racing with another
        process's atomic save: an unlocked load that quarantines while another
        process is mid-``os.replace`` would silently lose the new save.
        """
        if not self.path.exists():
            return WatchlistFile()
        try:
            return WatchlistFile.model_validate_json(
                self.path.read_text(encoding="utf-8")
            )
        except (OSError, ValidationError, ValueError) as exc:
            logger.warning("watchlist corrupt: %s", exc)
            if _allow_quarantine:
                self._quarantine_corrupt()
            return WatchlistFile()

    # -- mutators (acquire lock; load -> mutate -> save) ------------------

    def add(self, ticker: str, *, tags: list[str] | None = None, notes: str = "") -> WatchItem:
        ticker = ticker.strip().upper()
        if not ticker:
            raise ValueError("ticker may not be empty")
        with self._lock:
            wf = self.load(_allow_quarantine=True)
            for it in wf.items:
                if it.ticker == ticker:
                    if tags:
                        it.tags = list({*it.tags, *tags})
                    if notes:
                        it.notes = notes
                    self._save_locked(wf)
                    return it
            item = WatchItem(ticker=ticker, tags=list(tags or []), notes=notes)
            wf.items.append(item)
            self._save_locked(wf)
            return item

    def remove(self, ticker: str) -> bool:
        ticker = ticker.strip().upper()
        with self._lock:
            wf = self.load(_allow_quarantine=True)
            n = len(wf.items)
            wf.items = [it for it in wf.items if it.ticker != ticker]
            removed = len(wf.items) != n
            if removed:
                self._save_locked(wf)
            return removed

    def update_after_run(self, ticker: str, run_date: date, decision: str | None) -> None:
        ticker = ticker.strip().upper()
        with self._lock:
            wf = self.load(_allow_quarantine=True)
            for it in wf.items:
                if it.ticker == ticker:
                    it.last_run_date = run_date
                    it.last_decision = decision
                    break
            else:
                wf.items.append(
                    WatchItem(
                        ticker=ticker, last_run_date=run_date, last_decision=decision
                    )
                )
            self._save_locked(wf)

    # -- internals ---------------------------------------------------------

    def _save_locked(self, data: WatchlistFile) -> None:
        """Caller must hold the lock."""
        payload = data.model_dump_json(indent=2)
        # Write to temp file in same directory, then os.replace for atomicity.
        fd, tmp_path = tempfile.mkstemp(
            prefix=self.path.name + ".",
            suffix=".tmp",
            dir=self.path.parent,
            text=True,
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, self.path)
        except Exception:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
            raise

    def _quarantine_corrupt(self) -> None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target = self.path.with_suffix(f".corrupt.{stamp}.json")
        try:
            self.path.replace(target)
        except OSError:
            pass


def try_load_watchlist(path: Path | None = None) -> WatchlistFile:
    """Convenience wrapper for one-shot reads (no lock)."""
    return WatchlistStore(path).load()
