"""One trading process per database.

Order idempotency inside a process comes from the write-ahead ``orders`` table. That
does not help if two processes trade on the same database at once (a scheduler that
restarts the bot while the old one is still alive, or ``manabot cycle`` typed while
the server is running): each would size against a portfolio the other is changing.

The guard is an operating-system file lock next to the database. The OS drops it when
the process exits for any reason, so a crash cannot leave a stale lock behind.
"""
from __future__ import annotations

import sys
import threading
from pathlib import Path
from typing import IO

BUSY_MESSAGE = "another ManaBot process is already trading on this database; this process placed no orders"

# Locks held by this process: path -> [open file, number of holders]. Several Bot
# objects in one process (tests, or a restart inside one interpreter) share one lock.
_held: dict[str, list] = {}
_guard = threading.Lock()


def _try_os_lock(handle: IO[bytes]) -> bool:
    try:
        if sys.platform == "win32":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


class InstanceLock:
    def __init__(self, db_path: str | Path):
        self.path: Path | None = None if str(db_path) == ":memory:" else Path(str(db_path) + ".lock")
        self._holding = False

    def acquire(self) -> bool:
        """Take the lock if it is free. Safe to call repeatedly; never blocks."""
        if self._holding or self.path is None:
            return True
        key = str(self.path.resolve())
        with _guard:
            entry = _held.get(key)
            if entry is not None:
                entry[1] += 1
                self._holding = True
                return True
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle = open(self.path, "a+b")  # noqa: SIM115 - kept open for as long as the lock is held
            if not _try_os_lock(handle):
                handle.close()
                return False
            _held[key] = [handle, 1]
            self._holding = True
        return True

    def held_elsewhere(self) -> bool:
        """True if a different process holds the lock right now."""
        if self._holding or self.path is None:
            return False
        if not self.acquire():
            return True
        self.release()
        return False

    def release(self) -> None:
        if not self._holding or self.path is None:
            return
        key = str(self.path.resolve())
        with _guard:
            self._holding = False
            entry = _held.get(key)
            if entry is None:
                return
            entry[1] -= 1
            if entry[1] > 0:
                return
            del _held[key]
            entry[0].close()  # closing the handle releases the OS lock
