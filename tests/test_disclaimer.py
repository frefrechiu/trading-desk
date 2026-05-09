"""Pin the spec-mandated bilingual disclaimer with SHA-256.

If this test fails, the disclaimer text was edited. Either revert or — if the
edit was intentional — update DISCLAIMER_SHA256 in trading_cli/disclaimer.py.
"""

from __future__ import annotations

import hashlib

from trading_cli.disclaimer import (
    DISCLAIMER_EN,
    DISCLAIMER_SHA256,
    DISCLAIMER_TEXT,
    DISCLAIMER_ZH,
)


def test_disclaimer_hash_pinned() -> None:
    actual = hashlib.sha256(DISCLAIMER_TEXT.encode("utf-8")).hexdigest()
    assert actual == DISCLAIMER_SHA256, (
        "DISCLAIMER_TEXT was modified. If intentional, update DISCLAIMER_SHA256. "
        f"Live hash: {actual}"
    )


def test_disclaimer_contains_required_phrases_en() -> None:
    assert "Research only" in DISCLAIMER_EN
    assert "not financial advice" in DISCLAIMER_EN
    assert "no liability" in DISCLAIMER_EN


def test_disclaimer_contains_required_phrases_zh() -> None:
    assert "僅供研究參考" in DISCLAIMER_ZH
    assert "並非投資建議" in DISCLAIMER_ZH
    assert "概不負責" in DISCLAIMER_ZH


def test_disclaimer_combined_text_has_both() -> None:
    assert DISCLAIMER_EN in DISCLAIMER_TEXT
    assert DISCLAIMER_ZH in DISCLAIMER_TEXT
    # English block comes first per the spec presentation
    assert DISCLAIMER_TEXT.index(DISCLAIMER_EN) < DISCLAIMER_TEXT.index(DISCLAIMER_ZH)
