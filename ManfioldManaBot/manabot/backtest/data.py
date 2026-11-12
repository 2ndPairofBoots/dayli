"""Historical dataset for backtesting: resolved binary markets with full bet histories.

Download uses only public, unauthenticated read endpoints. Each market is stored as
one JSON line (gzip) with its bets compacted to
``[time_s, prob_before, prob_after, amount, user_index]``; the file is append-only so
an interrupted download resumes where it stopped.

Known limits of the data, which the backtester inherits:

* Pool depth is not recorded per bet. Historical pools are rebuilt from the price
  path and the market's final invariant ``k`` (exact unless liquidity was added or
  removed mid-life).
* Resting limit orders are not reconstructed, so simulated fills use the AMM only.
  That overstates slippage slightly, which is the conservative direction.
* Markets are selected on their *final* unique-bettor count. Strategies must still
  apply their own as-of filters at each decision time.
"""
from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import logging
import random
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from ..discovery.categorize import categorize
from ..estimation.features import PriceHistory
from ..manifold.client import ManifoldAPIError, ManifoldClient

log = logging.getLogger(__name__)

DEFAULT_PATH = Path("data") / "history" / "markets.jsonl.gz"
MAX_BET_PAGES = 8


@dataclass
class HistoricalMarket:
    id: str
    question: str
    created_time: float
    close_time: float | None
    resolution_time: float
    resolution: str
    total_liquidity: float
    p: float
    k: float
    final_volume: float
    final_bettors: int
    creator_id: str
    category: str
    history: PriceHistory = field(repr=False)

    @property
    def outcome(self) -> int:
        return 1 if self.resolution == "YES" else 0

    @property
    def tradeable_until(self) -> float:
        """Last moment a bet could have been placed.

        ``closeTime`` is min(creator's date, resolution time), so this is known to be
        a real trading cutoff, but it must not be used as a *feature*.
        """
        close = self.close_time if self.close_time else self.resolution_time
        return min(close, self.resolution_time)


def _ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


async def _list_resolved(client: ManifoldClient, start_ms: int, end_ms: int, min_bettors: int) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Page through resolved binary markets created in [start, end), newest first."""
    kept: list[dict[str, Any]] = []
    stats = {"seen": 0, "not_cpmm": 0, "not_mana": 0, "not_yes_no": 0, "few_bettors": 0, "no_pool": 0, "too_short": 0}
    cursor = end_ms
    while cursor > start_ms:
        page = await client._get(  # noqa: SLF001 - raw dicts keep pool/p/k exactly as served
            "/v0/search-markets",
            {"term": "", "sort": "newest", "filter": "resolved", "contractType": "BINARY", "limit": 1000, "beforeTime": cursor},
        )
        if not isinstance(page, list) or not page:
            break
        for m in page:
            created = m.get("createdTime") or 0
            if created < start_ms:
                continue
            stats["seen"] += 1
            if m.get("mechanism") != "cpmm-1":
                stats["not_cpmm"] += 1
            elif m.get("token", "MANA") != "MANA":
                stats["not_mana"] += 1
            elif m.get("resolution") not in ("YES", "NO"):
                stats["not_yes_no"] += 1
            elif (m.get("uniqueBettorCount") or 0) < min_bettors:
                stats["few_bettors"] += 1
            elif not (isinstance(m.get("pool"), dict) and m["pool"].get("YES", 0) > 0 and m["pool"].get("NO", 0) > 0 and 0 < (m.get("p") or 0) < 1):
                stats["no_pool"] += 1
            elif not m.get("resolutionTime") or m["resolutionTime"] - created < 86_400_000:
                stats["too_short"] += 1
            else:
                kept.append(m)
        oldest = min(m.get("createdTime") or cursor for m in page)
        if oldest >= cursor:
            break
        cursor = oldest
        log.info("listed %d markets, kept %d, cursor %s", stats["seen"], len(kept), datetime.fromtimestamp(cursor / 1000, tz=timezone.utc).date())
    return kept, stats


async def _fetch_bets(client: ManifoldClient, market_id: str) -> list[list[float]] | None:
    """All bets on a market, oldest first, compacted. None if the market is too large."""
    rows: list[list[float]] = []
    users: dict[str, int] = {}
    after: str | None = None
    for _ in range(MAX_BET_PAGES):
        params: dict[str, Any] = {"contractId": market_id, "limit": 1000, "order": "asc"}
        if after:
            params["after"] = after
        page = await client.get_bets_raw(**params)
        for b in page:
            if b.get("isRedemption") or b.get("answerId"):
                continue
            pb, pa, t = b.get("probBefore"), b.get("probAfter"), b.get("createdTime")
            if not isinstance(pb, (int, float)) or not isinstance(pa, (int, float)) or not t:
                continue
            uid = users.setdefault(str(b.get("userId", "")), len(users))
            rows.append([round(t / 1000, 1), round(float(pb), 5), round(float(pa), 5), round(float(b.get("amount") or 0), 2), uid])
        if len(page) < 1000:
            return rows
        after = page[-1]["id"]
    return None


async def download(
    path: Path = DEFAULT_PATH,
    *,
    start: datetime,
    end: datetime,
    min_bettors: int = 8,
    max_markets: int = 5000,
    concurrency: int = 6,
    seed: int = 7,
) -> dict[str, Any]:
    path.parent.mkdir(parents=True, exist_ok=True)
    done: set[str] = set()
    if path.exists():
        with gzip.open(path, "rt", encoding="utf-8") as f:
            for line in f:
                try:
                    done.add(json.loads(line)["id"])
                except (ValueError, KeyError):
                    continue

    async with ManifoldClient(requests_per_minute=420) as client:
        listed, stats = await _list_resolved(client, _ms(start), _ms(end), min_bettors)
        rng = random.Random(seed)
        rng.shuffle(listed)
        todo = [m for m in listed if m["id"] not in done][: max(0, max_markets - len(done))]
        log.info("eligible=%d already=%d to_fetch=%d", len(listed), len(done), len(todo))

        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        for m in todo:
            queue.put_nowait(m)
        written = skipped = 0
        lock = asyncio.Lock()
        started = time.time()

        with gzip.open(path, "at", encoding="utf-8") as out:

            async def worker() -> None:
                nonlocal written, skipped
                while True:
                    try:
                        m = queue.get_nowait()
                    except asyncio.QueueEmpty:
                        return
                    try:
                        bets = await _fetch_bets(client, m["id"])
                    except ManifoldAPIError as exc:
                        log.warning("bets failed for %s: %s", m["id"], exc)
                        bets = None
                    if not bets or len(bets) < 5:
                        skipped += 1
                        continue
                    record = {
                        "id": m["id"],
                        "question": m.get("question", ""),
                        "createdTime": m["createdTime"],
                        "closeTime": m.get("closeTime"),
                        "resolutionTime": m["resolutionTime"],
                        "resolution": m["resolution"],
                        "totalLiquidity": m.get("totalLiquidity") or 0,
                        "p": m["p"],
                        "pool": {"YES": m["pool"]["YES"], "NO": m["pool"]["NO"]},
                        "volume": m.get("volume") or 0,
                        "uniqueBettorCount": m.get("uniqueBettorCount") or 0,
                        "creatorId": m.get("creatorId", ""),
                        "bets": bets,
                    }
                    async with lock:
                        out.write(json.dumps(record, separators=(",", ":")) + "\n")
                        written += 1
                        if written % 250 == 0:
                            out.flush()
                            log.info("fetched %d/%d (%.0fs)", written, len(todo), time.time() - started)

            await asyncio.gather(*(worker() for _ in range(concurrency)))

    summary = {"listing": stats, "eligible": len(listed), "previously_downloaded": len(done), "written": written, "skipped": skipped}
    path.with_suffix(".meta.json").write_text(
        json.dumps({**summary, "start": start.isoformat(), "end": end.isoformat(), "min_bettors": min_bettors, "downloaded_at": time.time()}, indent=1),
        encoding="utf-8",
    )
    return summary


def iter_markets(path: Path = DEFAULT_PATH) -> Iterator[HistoricalMarket]:
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            p = float(r["p"])
            pool = r["pool"]
            k = float(pool["YES"]) ** p * float(pool["NO"]) ** (1 - p)
            question = r.get("question", "")
            yield HistoricalMarket(
                id=r["id"],
                question=question,
                created_time=r["createdTime"] / 1000,
                close_time=(r["closeTime"] / 1000) if r.get("closeTime") else None,
                resolution_time=r["resolutionTime"] / 1000,
                resolution=r["resolution"],
                total_liquidity=float(r.get("totalLiquidity") or 0),
                p=p,
                k=k,
                final_volume=float(r.get("volume") or 0),
                final_bettors=int(r.get("uniqueBettorCount") or 0),
                creator_id=r.get("creatorId", ""),
                category=categorize(question),
                history=PriceHistory.from_rows(r["bets"]),
            )


def load_markets(path: Path = DEFAULT_PATH) -> list[HistoricalMarket]:
    markets = list(iter_markets(path))
    markets.sort(key=lambda m: m.created_time)
    return markets


def _parse_date(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Download resolved Manifold markets for backtesting")
    parser.add_argument("--start", required=True, help="earliest market creation date, YYYY-MM-DD")
    parser.add_argument("--end", required=True, help="latest market creation date, YYYY-MM-DD")
    parser.add_argument("--min-bettors", type=int, default=8)
    parser.add_argument("--max-markets", type=int, default=5000)
    parser.add_argument("--path", type=Path, default=DEFAULT_PATH)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    summary = asyncio.run(
        download(args.path, start=_parse_date(args.start), end=_parse_date(args.end), min_bettors=args.min_bettors, max_markets=args.max_markets)
    )
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
