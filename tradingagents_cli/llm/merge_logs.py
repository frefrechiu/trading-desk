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
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class MergeStats:
    """Result of :func:`merge_log_files`.

    ``written`` is the count of records emitted to ``out_path``. The other
    fields surface silent-failure modes the merger used to swallow:
    malformed JSONL lines (``skipped_lines``) and unreadable input files
    (``unreadable_files``). Review finding I4.
    """

    written: int
    skipped_lines: int
    unreadable_files: int


def merge_log_files(log_dir: Path, out_path: Path) -> MergeStats:
    """Merge all ``cli_calls.*.jsonl`` files in ``log_dir`` into ``out_path``.

    Malformed JSONL lines and unreadable input files do NOT abort the merge —
    log corruption shouldn't stop a postmortem — but they are counted in the
    returned :class:`MergeStats` so callers can surface "the output is partial"
    instead of pretending success.
    """
    log_dir = Path(log_dir)
    out_path = Path(out_path)

    files = sorted(log_dir.glob("cli_calls.*.jsonl"))
    records: list[tuple[str, str]] = []
    skipped_lines = 0
    unreadable_files = 0
    for f in files:
        try:
            text = f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            # UnicodeDecodeError is a kind of "unreadable" — a log file with
            # invalid UTF-8 bytes (rare but possible after a crash mid-write)
            # was previously aborting the whole merge. Counted in stats so the
            # operator sees a partial-merge warning. Review finding N1.
            unreadable_files += 1
            continue
        for line in text.splitlines():
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                skipped_lines += 1
                continue
            ts = str(obj.get("ts", ""))
            records.append((ts, line))

    records.sort(key=lambda r: r[0])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        for _, line in records:
            fh.write(line + "\n")
    return MergeStats(
        written=len(records),
        skipped_lines=skipped_lines,
        unreadable_files=unreadable_files,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Merge per-PID JSONL logs.")
    parser.add_argument("--log-dir", type=Path, default=Path("logs"))
    parser.add_argument("--out", type=Path, default=Path("logs/combined.jsonl"))
    args = parser.parse_args(argv)
    stats = merge_log_files(args.log_dir, args.out)
    # Surface skipped-item warnings to stderr so they're visible to operators
    # without polluting the stdout summary that downstream tooling may grep.
    if stats.skipped_lines or stats.unreadable_files:
        print(
            f"warning: {stats.skipped_lines} malformed line(s) skipped, "
            f"{stats.unreadable_files} unreadable file(s)",
            file=sys.stderr,
        )
    print(f"merged {stats.written} records -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
