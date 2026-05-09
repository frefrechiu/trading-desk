"""Merge per-PID JSONL log files into a single chronologically sorted file.

Used for postmortem analysis. Writing to per-PID files avoids Windows file-lock
contention but fragments the audit trail — this helper restores a single timeline.

Usage:
    python -m tradingagents_cli.llm.merge_logs --log-dir logs --out logs/combined.jsonl
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def merge_log_files(log_dir: Path, out_path: Path) -> int:
    """Merge all ``cli_calls.*.jsonl`` files in ``log_dir`` into ``out_path``.

    Returns the count of records written.
    """
    log_dir = Path(log_dir)
    out_path = Path(out_path)

    files = sorted(log_dir.glob("cli_calls.*.jsonl"))
    records: list[tuple[str, str]] = []
    for f in files:
        try:
            for line in f.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    obj = json.loads(line)
                    ts = str(obj.get("ts", ""))
                    records.append((ts, line))
                except json.JSONDecodeError:
                    # Drop malformed lines but don't crash — log corruption shouldn't
                    # stop a postmortem.
                    continue
        except OSError:
            continue

    records.sort(key=lambda r: r[0])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        for _, line in records:
            fh.write(line + "\n")
    return len(records)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Merge per-PID JSONL logs.")
    parser.add_argument("--log-dir", type=Path, default=Path("logs"))
    parser.add_argument("--out", type=Path, default=Path("logs/combined.jsonl"))
    args = parser.parse_args(argv)
    n = merge_log_files(args.log_dir, args.out)
    print(f"merged {n} records -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
