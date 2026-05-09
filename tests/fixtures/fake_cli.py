"""Cross-platform fake CLI for integration tests.

Reads ``FAKE_CLI_FIXTURE`` env var (path to JSON file) for the response shape:

    {"stdout": "...", "stderr": "...", "exit_code": 0, "sleep_ms": 0}

If ``FAKE_CLI_FIXTURE`` is unset or unreadable, exits 0 with empty stdout —
this lets simple ``--help``-style invocations pass without preconfiguration.
"""

from __future__ import annotations

import json
import os
import sys
import time


def main() -> int:
    fixture_env = os.environ.get("FAKE_CLI_FIXTURE")
    if not fixture_env or not os.path.exists(fixture_env):
        return 0
    try:
        with open(fixture_env, encoding="utf-8") as f:
            fixture = json.load(f)
    except (OSError, json.JSONDecodeError):
        sys.stderr.write("fake_cli: cannot read fixture\n")
        return 2

    sleep_ms = int(fixture.get("sleep_ms", 0))
    if sleep_ms > 0:
        time.sleep(sleep_ms / 1000)

    stdout = fixture.get("stdout", "")
    stderr = fixture.get("stderr", "")
    exit_code = int(fixture.get("exit_code", 0))

    if stdout:
        sys.stdout.write(stdout)
        sys.stdout.flush()
    if stderr:
        sys.stderr.write(stderr)
        sys.stderr.flush()
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
