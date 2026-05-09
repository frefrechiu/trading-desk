"""Per-PID JSONL logger for CLI invocations.

Why per-PID files: Windows mandates exclusive locks on appended-to files,
so two simultaneous ``analyze`` invocations would crash on the second
process opening ``logs/cli_calls.jsonl``. Writing to ``cli_calls.<pid>.jsonl``
sidesteps the entire problem with no third-party dependency. A simple
``cat *.jsonl`` (or :func:`merge_log_files`) reconstructs a single timeline.

This trades observability simplicity for write robustness — see
:mod:`tradingagents_cli.llm.merge_logs` for the postmortem helper.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path


class JsonlLogger:
    """Append CLI-call records to a per-PID JSONL file.

    The file is created lazily on first write to avoid empty-file noise when
    the logger is constructed but never used. Lines are flushed per record.
    """

    def __init__(self, log_dir: Path | str = "logs"):
        self._dir = Path(log_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._path = self._dir / f"cli_calls.{os.getpid()}.jsonl"
        self._lock = threading.Lock()
        self._fh = None  # opened lazily on first write

    @property
    def path(self) -> Path:
        return self._path

    def write(
        self,
        *,
        cli: str,
        agent: str | None,
        prompt: str,
        output_len: int,
        latency_ms: int,
        status: str,
        model: str | None = None,
        stderr_tail: str | None = None,
        error: str | None = None,
        output_excerpt: str | None = None,
    ) -> None:
        rec: dict[str, object] = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "cli": cli,
            "agent": agent,
            "model": model,
            "prompt_sha256": hashlib.sha256((prompt or "").encode("utf-8")).hexdigest(),
            "prompt_len": len(prompt or ""),
            "latency_ms": latency_ms,
            "status": status,
            "output_len": output_len,
        }
        if stderr_tail and status != "ok":
            rec["stderr_tail"] = stderr_tail
        if error:
            rec["error"] = error
        # Output excerpt (first ~500 chars). Used by trading-desk to surface
        # "abstained" / "scaffolding" in the runner UI without exposing full
        # output to logs (the prompt_sha256 / prompt_len pattern preserves
        # privacy for prompts; output excerpt is bounded to 500 chars).
        if output_excerpt:
            rec["output_excerpt"] = output_excerpt[:500]
        line = json.dumps(rec, ensure_ascii=False) + "\n"
        with self._lock:
            if self._fh is None:
                self._fh = open(self._path, "a", encoding="utf-8")
            self._fh.write(line)
            self._fh.flush()

    def close(self) -> None:
        with self._lock:
            if self._fh is not None:
                try:
                    self._fh.close()
                except Exception:  # pragma: no cover
                    pass
                self._fh = None
