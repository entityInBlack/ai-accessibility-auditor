"""Stops a page that needs more memory than the server has.

A service that runs over its memory limit is killed and restarted by the host, so
the page being scanned is crashed just before that happens.
"""

import logging
import os
import signal
import threading
from pathlib import Path
from typing import Self

logger = logging.getLogger("accesspilot")

_CGROUP = Path("/sys/fs/cgroup")
_PROC = Path("/proc")
# How far below the limit the page is crashed. Measured in a 512 MB container:
# ordinary heavy pages peak near 480 MB, the kernel has killed from 494 MB.
_HEADROOM_MB = 22
_POLL_S = 0.02
# This far below the limit a page may not download any more. On yahoo.com late
# adverts and scripts took 300 MB to over 512 MB before the audit could start.
_SPARE_MB = 212


def limit_mb() -> int | None:
    """MEMORY_LIMIT_MB if set, else the container's own limit, else None."""
    try:
        if "MEMORY_LIMIT_MB" in os.environ:
            return int(os.environ["MEMORY_LIMIT_MB"]) or None
        return int((_CGROUP / "memory.max").read_text()) // 2**20
    except (OSError, ValueError):  # no cgroup here, or it says "max"
        return None


def used_mb() -> float:
    """Memory in use that the kernel cannot take back."""
    lines = (_CGROUP / "memory.stat").read_text().splitlines()
    stat = dict(line.split() for line in lines)
    return sum(int(stat.get(k, 0)) for k in ("anon", "shmem", "kernel")) / 2**20


def _page_processes() -> list[int]:
    """The Chromium renderer processes that descend from this program."""
    children: dict[int, list[int]] = {}
    for entry in _PROC.iterdir():
        if not entry.name.isdigit():
            continue
        try:  # "pid (name) state parent ...", and the name may hold spaces
            parent = int((entry / "stat").read_text().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            continue
        children.setdefault(parent, []).append(int(entry.name))

    found, waiting = [], [os.getpid()]
    while waiting:
        for pid in children.get(waiting.pop(), []):
            waiting.append(pid)
            try:
                command = (_PROC / str(pid) / "cmdline").read_bytes()
            except OSError:
                continue
            if b"--type=renderer" in command:
                found.append(pid)
    return found


class MemoryGuard:
    """While the block runs, crash the page if memory gets close to the limit.

    `tripped` says afterwards that this happened. Where no limit is known the
    guard does nothing.
    """

    def __init__(self) -> None:
        self.tripped = False
        self._save_above: int | None = None
        self._done = threading.Event()
        self._thread: threading.Thread | None = None

    def __enter__(self) -> Self:
        limit = limit_mb()
        try:
            used_mb()
        except (OSError, ValueError):
            limit = None
        if limit is None:
            logger.warning("Memory guard is off: no memory limit found")
            return self
        self._save_above = limit - _SPARE_MB
        self._thread = threading.Thread(
            target=self._watch, args=(limit - _HEADROOM_MB,), daemon=True
        )
        self._thread.start()
        return self

    def tight(self) -> bool:
        """True when so much memory is in use that the page should get no more."""
        return self._save_above is not None and used_mb() > self._save_above

    def __exit__(self, *exc) -> None:
        self._done.set()
        if self._thread is not None:
            self._thread.join()

    def _watch(self, ceiling: float) -> None:
        while not self._done.wait(_POLL_S):
            used = used_mb()
            if used < ceiling:
                continue
            for pid in _page_processes():
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:  # it ended by itself
                    continue
                self.tripped = True
                logger.warning("Page stopped at %.0f MB of memory", used)
