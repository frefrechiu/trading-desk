"""Cross-platform process tree termination.

Per Discover Risk #1 (Windows process orphaning): ``Popen.terminate()`` does
NOT cascade to children on Windows. We must walk the tree explicitly via
``psutil`` and kill each descendant. Without this, a cancelled
``trading-cli analyze`` leaves orphaned ``node.exe`` processes from the
``claude``/``codex``/``gemini`` CLI subprocesses, holding log file handles
and burning API quota.
"""

from __future__ import annotations

import logging
import time
from typing import Iterable

import psutil

logger = logging.getLogger(__name__)


def kill_process_tree(
    pid: int,
    *,
    timeout_s: float = 5.0,
    include_parent: bool = True,
) -> list[int]:
    """Kill ``pid`` and all descendant processes; return list of pids that were killed.

    Strategy:
    1. Look up the parent process. If it's already gone, return empty list.
    2. Collect all descendants (depth-first) via psutil.
    3. ``terminate()`` each (graceful). Wait up to ``timeout_s/2``.
    4. ``kill()`` any survivors. Wait up to ``timeout_s/2`` more.

    Safe to call on a pid that's already dead.
    """
    try:
        parent = psutil.Process(pid)
    except psutil.NoSuchProcess:
        return []

    targets: list[psutil.Process] = list(parent.children(recursive=True))
    if include_parent:
        targets.append(parent)

    killed: list[int] = []
    if not targets:
        return killed

    # Per code-review fix: capture each target's create_time NOW, then verify
    # the same create_time before sending terminate(). On Windows, PIDs are
    # recycled aggressively; without this check we could terminate an
    # unrelated process that happened to inherit the recycled PID.
    create_times: dict[int, float] = {}
    for proc in targets:
        try:
            create_times[proc.pid] = proc.create_time()
        except psutil.NoSuchProcess:
            pass

    logger.debug("Terminating %d processes in tree of pid=%d", len(targets), pid)
    for proc in targets:
        try:
            expected_ct = create_times.get(proc.pid)
            if expected_ct is None:
                continue
            if proc.create_time() != expected_ct:
                logger.debug("pid %d recycled — skipping", proc.pid)
                continue
            proc.terminate()
        except psutil.NoSuchProcess:
            pass
        except Exception as exc:  # pragma: no cover  # platform/permission edge
            logger.warning("terminate(%d) failed: %s", proc.pid, exc)

    gone, alive = psutil.wait_procs(targets, timeout=timeout_s / 2)
    for proc in gone:
        killed.append(proc.pid)

    if alive:
        logger.debug("Force-killing %d survivors", len(alive))
        for proc in alive:
            try:
                proc.kill()
            except psutil.NoSuchProcess:
                pass
            except Exception as exc:  # pragma: no cover
                logger.warning("kill(%d) failed: %s", proc.pid, exc)
        gone2, _ = psutil.wait_procs(alive, timeout=timeout_s / 2)
        for proc in gone2:
            killed.append(proc.pid)

    return killed


def descendants_of(pid: int) -> list[psutil.Process]:
    """Return descendants for inspection (e.g. test assertions). Safe on dead pid."""
    try:
        return list(psutil.Process(pid).children(recursive=True))
    except psutil.NoSuchProcess:
        return []


def wait_for_tree_exit(pid: int, *, timeout_s: float = 30.0) -> bool:
    """Block until pid + descendants have all exited, or timeout. Returns success bool."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            parent = psutil.Process(pid)
        except psutil.NoSuchProcess:
            return True
        descendants = parent.children(recursive=True)
        if not parent.is_running() and not descendants:
            return True
        time.sleep(0.2)
    return False
