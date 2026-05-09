"""Tests for the watchlist store: schema, atomic write, corruption recovery, locking."""

from __future__ import annotations

import json
import threading
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from trading_desk.store.watchlist import (
    WatchItem,
    WatchlistFile,
    WatchlistStore,
    try_load_watchlist,
)


@pytest.fixture
def store(tmp_path: Path) -> WatchlistStore:
    return WatchlistStore(path=tmp_path / "wl.json")


class TestRoundTrip:
    def test_empty_load_returns_empty(self, store: WatchlistStore) -> None:
        wf = store.load()
        assert wf.schema_version == 1
        assert wf.items == []

    def test_add_then_load(self, store: WatchlistStore) -> None:
        store.add("tsm", tags=["semi"], notes="watch CoWoS")
        wf = store.load()
        assert len(wf.items) == 1
        item = wf.items[0]
        assert item.ticker == "TSM"  # uppercase normalized
        assert item.tags == ["semi"]
        assert item.notes == "watch CoWoS"

    def test_add_existing_merges_tags(self, store: WatchlistStore) -> None:
        store.add("TSM", tags=["semi"])
        store.add("tsm", tags=["asia"])
        wf = store.load()
        assert len(wf.items) == 1
        assert set(wf.items[0].tags) == {"semi", "asia"}

    def test_remove(self, store: WatchlistStore) -> None:
        store.add("TSM")
        store.add("NVDA")
        assert store.remove("tsm") is True
        wf = store.load()
        assert [i.ticker for i in wf.items] == ["NVDA"]

    def test_remove_unknown_returns_false(self, store: WatchlistStore) -> None:
        assert store.remove("FAKE") is False

    def test_update_after_run(self, store: WatchlistStore) -> None:
        store.add("TSM")
        store.update_after_run("TSM", date(2026, 5, 6), "OVERWEIGHT")
        wf = store.load()
        item = wf.items[0]
        assert item.last_run_date == date(2026, 5, 6)
        assert item.last_decision == "OVERWEIGHT"

    def test_update_creates_if_missing(self, store: WatchlistStore) -> None:
        store.update_after_run("NEW", date(2026, 5, 6), "BUY")
        wf = store.load()
        assert any(i.ticker == "NEW" and i.last_decision == "BUY" for i in wf.items)


class TestCorruptionHandling:
    def test_unprotected_load_does_not_quarantine(self, tmp_path: Path) -> None:
        """Per code-review fix: bare load() must NOT quarantine — that
        would race with another process's mid-save. It returns empty."""
        path = tmp_path / "wl.json"
        path.write_text("not json {", encoding="utf-8")
        store = WatchlistStore(path=path)
        wf = store.load()
        assert wf.items == []
        # Original file is NOT moved aside by the unprotected load.
        assert not any(p.name.startswith("wl.corrupt.") for p in tmp_path.iterdir())
        # And the original corrupt content is still on disk.
        assert path.read_text(encoding="utf-8") == "not json {"

    def test_mutator_call_quarantines_corrupt_file(self, tmp_path: Path) -> None:
        """A real mutation path (add/update/remove) holds the lock, sees
        corruption, quarantines, and writes a fresh valid file."""
        path = tmp_path / "wl.json"
        path.write_text("not json {", encoding="utf-8")
        store = WatchlistStore(path=path)
        store.add("TSM")  # mutator triggers locked load(_allow_quarantine=True)
        wf = store.load()  # unprotected load now reads the fresh file
        assert [it.ticker for it in wf.items] == ["TSM"]
        # The corrupt original was moved aside.
        assert any(p.name.startswith("wl.corrupt.") for p in tmp_path.iterdir())

    def test_invalid_schema_treated_as_corrupt(self, tmp_path: Path) -> None:
        path = tmp_path / "wl.json"
        path.write_text(json.dumps({"items": [{"ticker": 12345}]}), encoding="utf-8")
        store = WatchlistStore(path=path)
        wf = store.load()  # unprotected — returns empty without quarantine
        assert wf.items == []
        store.add("NVDA")  # mutator quarantines + creates fresh
        wf2 = store.load()
        assert [it.ticker for it in wf2.items] == ["NVDA"]


class TestEmptyTicker:
    def test_empty_raises(self, store: WatchlistStore) -> None:
        with pytest.raises(ValueError):
            store.add("   ")


class TestConcurrentAddSerialization:
    def test_two_threads_no_lost_writes(self, tmp_path: Path) -> None:
        path = tmp_path / "wl.json"
        # Use TWO independent stores (different processes would similarly contend).
        s1 = WatchlistStore(path=path)
        s2 = WatchlistStore(path=path)

        def add_many(store, tickers):
            for t in tickers:
                store.add(t)

        t1 = threading.Thread(target=add_many, args=(s1, [f"AAA{i}" for i in range(10)]))
        t2 = threading.Thread(target=add_many, args=(s2, [f"BBB{i}" for i in range(10)]))
        t1.start(); t2.start(); t1.join(); t2.join()

        wf = WatchlistStore(path=path).load()
        tickers = {i.ticker for i in wf.items}
        # We don't require ALL 20 to land — concurrent updates can re-merge — but at
        # minimum we should have substantial counts from both threads (no total wipeout).
        from_a = sum(1 for t in tickers if t.startswith("AAA"))
        from_b = sum(1 for t in tickers if t.startswith("BBB"))
        # File-locking + load-modify-save should preserve ALL writes since each
        # critical section is atomic.
        assert from_a == 10, f"only {from_a}/10 AAA tickers persisted"
        assert from_b == 10, f"only {from_b}/10 BBB tickers persisted"


class TestTryLoadHelper:
    def test_returns_empty_when_missing(self, tmp_path: Path) -> None:
        wf = try_load_watchlist(tmp_path / "missing.json")
        assert wf.items == []
