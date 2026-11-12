"""Only one process may trade on a database at a time."""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import pytest

from manabot.bot import Bot
from manabot.instance import BUSY_MESSAGE, InstanceLock

HOLDER = (
    "import sys\n"
    "from manabot.instance import InstanceLock\n"
    "lock = InstanceLock(sys.argv[1])\n"
    "print(lock.acquire(), flush=True)\n"
    "sys.stdin.read()\n"  # hold the lock until the parent closes stdin or kills us
)


@pytest.fixture
def other_process(bot: Bot):
    """A second OS process holding the trading lock for the bot's database."""
    proc = subprocess.Popen([sys.executable, "-c", HOLDER, bot.store.path], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert proc.stdout.readline().strip() == "True"
        yield proc
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)
        proc.stdout.close()
        proc.stdin.close()


async def test_a_second_process_cannot_trade_on_the_same_database(bot: Bot, manifold, other_process) -> None:
    summary = await bot.run_cycle()

    assert bot.instance.held_elsewhere()
    assert summary["error"] == BUSY_MESSAGE
    assert summary["executed"] == 0
    assert bot.store.one("SELECT COUNT(*) AS n FROM orders")["n"] == 0
    assert manifold.requests == []  # it did not even load the portfolio
    assert bot.store.kv_get("bot.last_cycle") is None  # the other process owns that record

    result = await bot.approve(1, "tester")
    assert result.status == "blocked" and result.reason == BUSY_MESSAGE

    with pytest.raises(RuntimeError):
        await bot.run_forever()


async def test_the_lock_is_freed_when_the_holder_dies(bot: Bot, other_process) -> None:
    assert (await bot.run_cycle())["error"] == BUSY_MESSAGE

    other_process.kill()  # a crash, not a clean shutdown
    other_process.wait(timeout=10)
    # In a Windows virtualenv ``python.exe`` is a launcher whose child is the real
    # interpreter; the child is torn down a moment after the launcher is killed.
    deadline = time.monotonic() + 15
    while bot.instance.held_elsewhere() and time.monotonic() < deadline:
        time.sleep(0.1)

    summary = await bot.run_cycle()
    assert summary.get("error") is None
    assert bot.store.kv_get("bot.last_cycle")["cycle_id"] == summary["cycle_id"]


def test_holders_in_one_process_share_the_lock(tmp_path: Path) -> None:
    db = tmp_path / "x.sqlite3"
    first, second = InstanceLock(db), InstanceLock(db)
    assert first.acquire() and first.acquire() and second.acquire()
    assert not first.held_elsewhere()

    first.release()
    probe = subprocess.run([sys.executable, "-c", HOLDER, str(db)], input="", capture_output=True, text=True, timeout=30)
    assert probe.stdout.strip() == "False"  # still held through the second holder

    second.release()
    probe = subprocess.run([sys.executable, "-c", HOLDER, str(db)], input="", capture_output=True, text=True, timeout=30)
    assert probe.stdout.strip() == "True"


def test_an_in_memory_database_needs_no_lock() -> None:
    lock = InstanceLock(":memory:")
    assert lock.acquire()
    lock.release()
