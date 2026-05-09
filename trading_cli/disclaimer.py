"""Bilingual disclaimer text — verbatim from the implementation spec §5.

The text is pinned by SHA-256 hash in tests/test_disclaimer.py. If the
disclaimer is intentionally edited, update DISCLAIMER_SHA256 to the new
hash. Computing the hash from a Python string literal (rather than from
a file on disk) makes this immune to CRLF/LF normalization differences
across checkouts.
"""

from __future__ import annotations

import hashlib

DISCLAIMER_EN = (
    "⚠️  **Research only — not financial advice.**\n"
    "This tool generates trading research using LLM agents. LLM analyses can be "
    "confidently wrong, miss key information, or hallucinate citations. Verify "
    "every claim against primary sources before any real-money decision. The "
    "authors accept no liability for losses."
)

DISCLAIMER_ZH = (
    "⚠️ **僅供研究參考,並非投資"
    "建議。**\n"
    "本工具由多個 LLM 代理人產生交"
    "易研究內容,LLM 分析可能信心十"
    "足卻完全錯誤、"
    "遺漏關鍵資訊,或捏造引用來源"
    "。在做任何真實資金決策前,請"
    "務必透過原始資料"
    "來源驗證每一項論點。作者對"
    "任何損失概不負責。"
)

DISCLAIMER_TEXT = f"{DISCLAIMER_EN}\n\n{DISCLAIMER_ZH}"


def _compute_hash() -> str:
    return hashlib.sha256(DISCLAIMER_TEXT.encode("utf-8")).hexdigest()


# Computed at import time; the test pins this against the recorded hash below.
DISCLAIMER_SHA256_LIVE = _compute_hash()

# Recorded hash. If the disclaimer text is intentionally changed, run
#   python -c "from trading_cli.disclaimer import _compute_hash; print(_compute_hash())"
# and paste the new hash here. The unit test will fail if these diverge.
DISCLAIMER_SHA256 = "ce5e2e0a8fcc497594ebfa092d35e67171aea45e5ecdcf87e182300a85125a3e"


__all__ = [
    "DISCLAIMER_EN",
    "DISCLAIMER_ZH",
    "DISCLAIMER_TEXT",
    "DISCLAIMER_SHA256",
    "DISCLAIMER_SHA256_LIVE",
]
