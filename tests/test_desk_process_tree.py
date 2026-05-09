"""Tests for process tree termination — the highest-severity Discover risk.

We spawn a small Python helper that itself spawns a child process; then call
``kill_process_tree`` on the parent and verify both are gone.
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest

from trading_desk.workers.process_tree import (
    descendants_of,
    kill_process_tree,
    wait_for_tree_exit,
)


PARENT_SCRIPT = """
import subprocess, sys, time
p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
# Tell our parent the grandchild's PID so the test can verify the tree.
print(p.pid, flush=True)
time.sleep(60)
"""


@pytest.fixture
def spawned_tree():
    """Spawn parent + one child; yield (parent_proc, child_pid). Cleans up on exit."""
    proc = subprocess.Popen(
        [sys.executable, "-c", PARENT_SCRIPT],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        encoding="utf-8",
    )
    # Read the child PID line.
    line = proc.stdout.readline()
    child_pid = int(line.strip())
    yield proc, child_pid
    # Cleanup if test didn't kill it.
    try:
        kill_process_tree(proc.pid, timeout_s=2.0)
    except Exception:
        pass


class TestKillProcessTree:
    def test_returns_empty_on_dead_pid(self) -> None:
        # PID 0 is invalid on Windows; we use a clearly-not-ours PID.
        # On any OS, an extremely high PID won't exist.
        result = kill_process_tree(99999999)
        assert result == []

    def test_kills_parent_and_descendants(self, spawned_tree) -> None:
        parent_proc, child_pid = spawned_tree
        # Confirm both alive
        assert psutil.pid_exists(parent_proc.pid)
        assert psutil.pid_exists(child_pid)

        killed = kill_process_tree(parent_proc.pid, timeout_s=5.0)
        assert parent_proc.pid in killed
        assert child_pid in killed

        # Wait for cleanup.
        time.sleep(0.5)
        assert not psutil.pid_exists(parent_proc.pid)
        assert not psutil.pid_exists(child_pid)

    def test_descendants_of_dead_pid_returns_empty(self) -> None:
        assert descendants_of(99999999) == []

    def test_wait_for_tree_exit_immediately_for_dead_pid(self) -> None:
        assert wait_for_tree_exit(99999999, timeout_s=1.0) is True
