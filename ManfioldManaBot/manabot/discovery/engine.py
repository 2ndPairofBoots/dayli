"""Market discovery: find, filter, categorise, cluster, and prioritise markets.

Everything here is deterministic and cheap. Its job is to turn "every open market
on Manifold" into a short, ranked queue that is worth spending research on, and to
record *why* each rejected market was rejected.
"""
from __future__ import annotations

import json
import logging
import math
import re
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Iterable

from ..config import AppConfig
from ..db.store import Store, loads
from ..manifold.client import ManifoldAPIError, ManifoldClient
from ..manifold.models import Market
from .categorize import PRIORITY_CATEGORIES, categorize, content_tokens

log = logging.getLogger(__name__)

DAY = 86400.0

SELF_REFERENTIAL_RE = re.compile(
    r"\b(this market|this question|will this|resolves? (?:to )?(?:yes|no|prob|mkt) if (?:this|the) market|"
    r"coin ?flip|random(?:ly)? resolve|free mana|daily coinflip|lottery)\b",
    re.IGNORECASE,
)
SUBJECTIVE_RE = re.compile(
    r"\b(at my (?:sole )?discretion|in my (?:sole |subjective )?(?:judg[e]?ment|opinion)|i will (?:decide|resolve (?:based on|according to) (?:my|vibes))|"
    r"resolves? (?:based on|according to) (?:my|vibes)|subjective(?:ly)? resol|my (?:own )?(?:judg[e]?ment|feelings?|vibes)|"
    r"i reserve the right to resolve)\b",
    re.IGNORECASE,
)


@dataclass
class ScanResult:
    fetched: int = 0
    new: int = 0
    eligible: int = 0
    hydrated: int = 0
    reasons: dict[str, int] = field(default_factory=dict)
    flagged: int = 0
    api_calls: int = 0
    seconds: float = 0.0


def eligibility(market: dict[str, Any], config: AppConfig, now: float, own_user_id: str | None = None) -> str | None:
    """Return None if the market is tradeable, else the reason it is not.

    Checks are ordered from structural (can we model the payoff at all?) to
    qualitative (is it worth researching?).
    """
    disc, strat = config.discovery, config.strategy
    if market["outcome_type"] != "BINARY" or market["mechanism"] != "cpmm-1":
        return "unsupported_mechanism"
    if market.get("token", "MANA") != "MANA":
        return "not_mana"
    if market["is_resolved"]:
        return "resolved"
    close = market.get("close_time")
    if not close or close <= now:
        return "closed"
    horizon = close - now
    category = market.get("category") or "other"
    # Discovery uses a wide window; evaluate_entry tightens further (esp. without data).
    min_h = strat.sports_min_horizon_hours if category == "sports" else strat.min_horizon_hours
    max_d = strat.sports_max_horizon_days if category == "sports" else max(strat.max_horizon_days, strat.data_max_horizon_days)
    if horizon < min_h * 3600:
        return "closing_too_soon"
    if horizon > max_d * DAY:
        return "too_far_out"
    prob = market.get("prob")
    if prob is None or not (market.get("pool_yes") and market.get("pool_no") and market.get("p")):
        return "no_pool_data"
    if prob < strat.min_price or prob > strat.max_price:
        return "extreme_price"
    if (market.get("total_liquidity") or 0) < disc.min_liquidity:
        return "low_liquidity"
    if (market.get("unique_bettors") or 0) < disc.min_unique_bettors:
        return "few_traders"
    if (market.get("volume") or 0) < disc.min_volume:
        return "low_volume"
    if own_user_id and market.get("creator_id") == own_user_id:
        return "own_market"
    if market.get("creator_username") in disc.excluded_creators:
        return "excluded_creator"
    if market.get("category") == "personal":
        return "personal_market"
    if SELF_REFERENTIAL_RE.search(market.get("question") or ""):
        return "self_referential"
    slugs = set(loads(market.get("group_slugs"), []) or [])
    if any(s == e or s.startswith(e + "-") for s in slugs for e in disc.excluded_group_slugs):
        return "excluded_topic"
    if SUBJECTIVE_RE.search(market.get("description") or ""):
        return "subjective_resolution"
    return None


def discovery_score(market: dict[str, Any], flags: list[str], now: float, held: bool = False) -> float:
    """Research priority, roughly 0-100. Not a trading signal."""
    liquidity = market.get("total_liquidity") or 0
    volume_24h = market.get("volume_24h") or 0
    bettors = market.get("unique_bettors") or 0
    prob = market.get("prob") or 0.5
    days = max(0.0, ((market.get("close_time") or now) - now) / DAY)

    score = 20 * min(1.0, math.log10(1 + liquidity) / 4)
    score += 15 * min(1.0, math.log10(1 + volume_24h) / 3)
    score += 10 * min(1.0, bettors / 50)
    if days < 2:
        horizon = 0.5
    elif days <= 60:
        horizon = 1.0
    else:
        horizon = max(0.3, 1.0 - (days - 60) / 450)
    score += 15 * horizon
    score += 10 if market.get("category") in PRIORITY_CATEGORIES else 0
    score += min(20, 8 * len([f for f in flags if f != "new"]))
    score += 5 * (1 - 2 * abs(prob - 0.5))
    score += 5 if held else 0
    return round(score, 2)


def cluster_markets(questions: dict[str, str], threshold: float = 0.5) -> dict[str, str]:
    """Group markets about the same underlying event.

    Similarity is IDF-weighted Jaccard over distinctive question tokens, so sharing a
    rare name ("Nectome") counts for far more than sharing a common word. Markets
    above ``threshold`` are merged transitively. Returns ``market_id -> cluster_id``.
    """
    tokens = {mid: content_tokens(q) for mid, q in questions.items()}
    n = max(1, len(tokens))
    df: dict[str, int] = defaultdict(int)
    for toks in tokens.values():
        for tok in toks:
            df[tok] += 1
    idf = {tok: math.log(1 + n / count) for tok, count in df.items()}

    index: dict[str, list[str]] = defaultdict(list)
    max_df = max(25, n // 20)
    for mid, toks in tokens.items():
        for tok in toks:
            if df[tok] <= max_df:
                index[tok].append(mid)

    parent = {mid: mid for mid in tokens}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    seen: set[tuple[str, str]] = set()
    for mids in index.values():
        if len(mids) < 2:
            continue
        for i, a in enumerate(mids):
            for b in mids[i + 1 :]:
                pair = (a, b) if a < b else (b, a)
                if pair in seen:
                    continue
                seen.add(pair)
                ta, tb = tokens[a], tokens[b]
                shared = sum(idf[t] for t in ta & tb)
                union = sum(idf[t] for t in ta | tb)
                if union > 0 and shared / union >= threshold:
                    ra, rb = find(a), find(b)
                    if ra != rb:
                        parent[max(ra, rb)] = min(ra, rb)
    return {mid: find(mid) for mid in tokens}


def question_similarity(a: str, b: str) -> float:
    ta, tb = content_tokens(a), content_tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


class DiscoveryEngine:
    def __init__(self, store: Store, client: ManifoldClient, config: AppConfig):
        self.store = store
        self.client = client
        self.config = config
        self.own_user_id: str | None = None

    # ---- persistence -------------------------------------------------------
    def upsert_market(self, m: Market, now: float, *, detailed: bool = False) -> bool:
        """Insert or refresh a market row. Returns True if the market is new."""
        pool = m.pool or {}
        row = {
            "id": m.id,
            "question": m.question[:500],
            "url": m.url,
            "slug": m.slug,
            "creator_id": m.creator_id,
            "creator_username": m.creator_username,
            "outcome_type": m.outcome_type,
            "mechanism": m.mechanism,
            "token": m.token or "MANA",
            "created_time": m.created_time,
            "close_time": m.close_time,
            "is_resolved": int(m.is_resolved),
            "resolution": m.resolution,
            "resolution_prob": m.resolution_probability,
            "resolution_time": m.resolution_time,
            "prob": m.probability,
            "pool_yes": pool.get("YES"),
            "pool_no": pool.get("NO"),
            "p": m.p,
            "total_liquidity": m.total_liquidity,
            "volume": m.volume,
            "volume_24h": m.volume_24h,
            "unique_bettors": m.unique_bettor_count,
            "last_bet_time": m.last_bet_time,
            "last_updated_time": m.last_updated_time,
            "now": now,
        }
        existing = self.store.one("SELECT id, has_details, group_slugs, description FROM markets WHERE id = ?", (m.id,))
        if detailed:
            row["group_slugs"] = json.dumps(m.group_slugs)
            row["description"] = m.text_description[:6000]
            row["has_details"] = 1
        else:
            row["group_slugs"] = existing["group_slugs"] if existing else "[]"
            row["description"] = existing["description"] if existing else ""
            row["has_details"] = existing["has_details"] if existing else 0
        row["category"] = categorize(m.question, loads(row["group_slugs"], []), row["description"])
        self.store.execute(
            """
            INSERT INTO markets (id, question, url, slug, creator_id, creator_username, outcome_type, mechanism, token,
                created_time, close_time, is_resolved, resolution, resolution_prob, resolution_time, prob, pool_yes,
                pool_no, p, total_liquidity, volume, volume_24h, unique_bettors, last_bet_time, last_updated_time,
                group_slugs, description, has_details, category, first_seen_ts, last_seen_ts, price_ts)
            VALUES (:id, :question, :url, :slug, :creator_id, :creator_username, :outcome_type, :mechanism, :token,
                :created_time, :close_time, :is_resolved, :resolution, :resolution_prob, :resolution_time, :prob,
                :pool_yes, :pool_no, :p, :total_liquidity, :volume, :volume_24h, :unique_bettors, :last_bet_time,
                :last_updated_time, :group_slugs, :description, :has_details, :category, :now, :now, :now)
            ON CONFLICT(id) DO UPDATE SET
                question = excluded.question, url = excluded.url, slug = excluded.slug,
                close_time = excluded.close_time, is_resolved = excluded.is_resolved, resolution = excluded.resolution,
                resolution_prob = excluded.resolution_prob, resolution_time = excluded.resolution_time,
                prob = COALESCE(excluded.prob, markets.prob),
                pool_yes = COALESCE(excluded.pool_yes, markets.pool_yes),
                pool_no = COALESCE(excluded.pool_no, markets.pool_no),
                p = COALESCE(excluded.p, markets.p),
                total_liquidity = COALESCE(excluded.total_liquidity, markets.total_liquidity),
                volume = excluded.volume, volume_24h = excluded.volume_24h, unique_bettors = excluded.unique_bettors,
                last_bet_time = excluded.last_bet_time, last_updated_time = excluded.last_updated_time,
                group_slugs = excluded.group_slugs, description = excluded.description,
                has_details = excluded.has_details, category = excluded.category,
                last_seen_ts = excluded.last_seen_ts,
                price_ts = CASE WHEN excluded.prob IS NULL THEN markets.price_ts ELSE excluded.price_ts END
            """,
            row,
        )
        return existing is None

    def get_market(self, market_id: str) -> dict[str, Any] | None:
        return self.store.one("SELECT * FROM markets WHERE id = ?", (market_id,))

    # ---- scanning ----------------------------------------------------------
    async def scan(self, held_market_ids: Iterable[str] = ()) -> ScanResult:
        started = time.time()
        calls_before = self.client.request_count
        now = time.time()
        disc = self.config.discovery
        result = ScanResult()
        found: dict[str, Market] = {}

        async def collect(**kwargs: Any) -> None:
            try:
                for market in await self.client.search_markets(**kwargs):
                    found.setdefault(market.id, market)
            except ManifoldAPIError as exc:
                log.warning("discovery query %s failed: %s", kwargs, exc)
                self.store.event("warning", "discovery", f"search failed: {exc}", query=kwargs)

        for sort in disc.sorts:
            await collect(sort=sort, filter="open", limit=disc.page_size)
        for closing in disc.closing_filters:
            await collect(sort="liquidity", filter=closing, limit=disc.page_size)
        # Rotate through priority search terms so each scan stays cheap.
        terms = disc.priority_terms
        if terms:
            cursor = int(self.store.kv_get("discovery.term_cursor", 0))
            for i in range(min(5, len(terms))):
                await collect(term=terms[(cursor + i) % len(terms)], sort="score", filter="open", limit=60)
            self.store.kv_set("discovery.term_cursor", (cursor + 5) % len(terms))

        result.fetched = len(found)
        with self.store.tx():
            for market in found.values():
                if self.upsert_market(market, now):
                    result.new += 1
                if market.probability is not None:
                    self.store.execute(
                        "INSERT OR REPLACE INTO market_snapshots (market_id, ts, prob, volume, liquidity, unique_bettors) VALUES (?, ?, ?, ?, ?, ?)",
                        (market.id, round(now), market.probability, market.volume, market.total_liquidity, market.unique_bettor_count),
                    )

        held = set(held_market_ids)
        self._classify(now, held, result)
        result.hydrated = await self._hydrate_top(now, held)
        if result.hydrated:
            self._classify(now, held, result)

        result.api_calls = self.client.request_count - calls_before
        result.seconds = round(time.time() - started, 2)
        self.store.kv_set("discovery.last_scan", {"ts": now, **result.__dict__})
        log.info("scan: fetched=%d new=%d eligible=%d flagged=%d calls=%d", result.fetched, result.new, result.eligible, result.flagged, result.api_calls)
        return result

    def _classify(self, now: float, held: set[str], result: ScanResult) -> None:
        """Recompute eligibility, anomaly flags, clusters and scores for recently seen markets."""
        horizon = now - 3 * DAY
        rows = self.store.query("SELECT * FROM markets WHERE last_seen_ts >= ? OR id IN (SELECT market_id FROM positions WHERE status = 'open')", (horizon,))
        reasons: dict[str, int] = defaultdict(int)
        eligible_rows: list[dict[str, Any]] = []
        for row in rows:
            reason = eligibility(row, self.config, now, self.own_user_id)
            row["_reason"] = reason
            if reason is None:
                eligible_rows.append(row)
            else:
                reasons[reason] += 1

        cluster_input = {r["id"]: r["question"] for r in rows if r["_reason"] is None or r["id"] in held}
        clusters = cluster_markets(cluster_input)
        members: dict[str, list[dict[str, Any]]] = defaultdict(list)
        by_id = {r["id"]: r for r in rows}
        for mid, cid in clusters.items():
            members[cid].append(by_id[mid])

        flagged = 0
        with self.store.tx():
            for row in rows:
                reason = row["_reason"]
                flags = self._flags(row, now, members.get(clusters.get(row["id"], ""), [])) if reason is None else []
                flagged += 1 if any(f != "new" for f in flags) else 0
                score = discovery_score(row, flags, now, row["id"] in held) if reason is None else 0.0
                self.store.execute(
                    "UPDATE markets SET eligible = ?, ineligible_reason = ?, flags = ?, discovery_score = ?, cluster_id = ? WHERE id = ?",
                    (int(reason is None), reason, json.dumps(flags), score, clusters.get(row["id"], row["id"]), row["id"]),
                )
        result.eligible = len(eligible_rows)
        result.reasons = dict(sorted(reasons.items(), key=lambda kv: -kv[1]))
        result.flagged = flagged

    def _flags(self, row: dict[str, Any], now: float, cluster_members: list[dict[str, Any]]) -> list[str]:
        """Cheap anomaly detectors over our own snapshot history."""
        flags: list[str] = []
        prob = row.get("prob")
        if prob is None:
            return flags
        mid = row["id"]

        def prob_ago(seconds: float) -> float | None:
            snap = self.store.one(
                "SELECT prob, ts FROM market_snapshots WHERE market_id = ? AND ts <= ? ORDER BY ts DESC LIMIT 1",
                (mid, now - seconds),
            )
            # Only trust a snapshot reasonably close to the requested lookback.
            return snap["prob"] if snap and (now - seconds) - snap["ts"] <= seconds else None

        hour_ago, day_ago = prob_ago(3600), prob_ago(DAY)
        if hour_ago is not None and abs(prob - hour_ago) >= 0.07:
            flags.append("move_1h")
        if day_ago is not None and abs(prob - day_ago) >= 0.10:
            flags.append("move_24h")

        age_days = max(1.0, (now - (row.get("created_time") or now)) / DAY)
        volume, volume_24h = row.get("volume") or 0, row.get("volume_24h") or 0
        if volume_24h >= 200 and volume_24h >= 3 * (volume / age_days):
            flags.append("volume_spike")
        if age_days <= 2:
            flags.append("new")
        last_bet = row.get("last_bet_time")
        if last_bet and now - last_bet > 14 * DAY:
            flags.append("stale_14d")
        for other in cluster_members:
            if other["id"] == mid or other.get("prob") is None:
                continue
            if question_similarity(row["question"], other["question"]) >= 0.8 and abs(prob - other["prob"]) >= 0.15:
                flags.append("linked_divergence")
                break
        return flags

    async def _hydrate_top(self, now: float, held: set[str], limit: int = 40) -> int:
        """Fetch full details (description, topics) for the best-scoring markets that lack them."""
        rows = self.store.query(
            "SELECT id FROM markets WHERE eligible = 1 AND has_details = 0 ORDER BY discovery_score DESC LIMIT ?", (limit,)
        )
        ids = [r["id"] for r in rows] + [mid for mid in held if not (self.get_market(mid) or {}).get("has_details")]
        count = 0
        for mid in ids[: limit + 20]:
            if await self.hydrate(mid):
                count += 1
        return count

    def upsert_sports_answer_row(self, row: dict[str, Any]) -> None:
        """Persist a synthetic BINARY row for one ManifoldSports multi-choice answer."""
        now = float(row.get("price_ts") or row.get("last_seen_ts") or time.time())
        payload = {
            "id": row["id"],
            "question": (row.get("question") or "")[:500],
            "url": row.get("url") or "",
            "slug": row.get("slug") or "",
            "creator_id": row.get("creator_id") or "",
            "creator_username": row.get("creator_username") or "ManifoldSports",
            "outcome_type": "BINARY",
            "mechanism": "cpmm-1",
            "token": row.get("token") or "MANA",
            "created_time": row.get("created_time"),
            "close_time": row.get("close_time"),
            "is_resolved": int(bool(row.get("is_resolved"))),
            "resolution": row.get("resolution"),
            "resolution_prob": row.get("resolution_prob"),
            "resolution_time": row.get("resolution_time"),
            "prob": row.get("prob"),
            "pool_yes": row.get("pool_yes"),
            "pool_no": row.get("pool_no"),
            "p": row.get("p") if row.get("p") is not None else 0.5,
            "total_liquidity": row.get("total_liquidity"),
            "volume": float(row.get("volume") or 0),
            "volume_24h": float(row.get("volume_24h") or 0),
            "unique_bettors": int(row.get("unique_bettors") or 0),
            "last_bet_time": row.get("last_bet_time"),
            "last_updated_time": row.get("last_updated_time"),
            "group_slugs": row.get("group_slugs") if isinstance(row.get("group_slugs"), str) else "[]",
            "description": row.get("description") or "",
            "has_details": 1,
            "category": "sports",
            "now": now,
        }
        self.store.execute(
            """
            INSERT INTO markets (id, question, url, slug, creator_id, creator_username, outcome_type, mechanism, token,
                created_time, close_time, is_resolved, resolution, resolution_prob, resolution_time, prob, pool_yes,
                pool_no, p, total_liquidity, volume, volume_24h, unique_bettors, last_bet_time, last_updated_time,
                group_slugs, description, has_details, category, cluster_id, eligible, flags, first_seen_ts, last_seen_ts, price_ts)
            VALUES (:id, :question, :url, :slug, :creator_id, :creator_username, :outcome_type, :mechanism, :token,
                :created_time, :close_time, :is_resolved, :resolution, :resolution_prob, :resolution_time, :prob,
                :pool_yes, :pool_no, :p, :total_liquidity, :volume, :volume_24h, :unique_bettors, :last_bet_time,
                :last_updated_time, :group_slugs, :description, :has_details, :category, :id, 1, '["manifold_sports","sports_answer"]',
                :now, :now, :now)
            ON CONFLICT(id) DO UPDATE SET
                question = excluded.question, url = excluded.url, slug = excluded.slug,
                close_time = excluded.close_time, is_resolved = excluded.is_resolved,
                prob = COALESCE(excluded.prob, markets.prob),
                pool_yes = COALESCE(excluded.pool_yes, markets.pool_yes),
                pool_no = COALESCE(excluded.pool_no, markets.pool_no),
                p = COALESCE(excluded.p, markets.p),
                total_liquidity = COALESCE(excluded.total_liquidity, markets.total_liquidity),
                volume = excluded.volume, unique_bettors = excluded.unique_bettors,
                category = 'sports', eligible = 1, has_details = 1,
                last_seen_ts = excluded.last_seen_ts,
                price_ts = CASE WHEN excluded.prob IS NULL THEN markets.price_ts ELSE excluded.price_ts END
            """,
            payload,
        )
        # Keep cluster_id = parent contract for concentration limits.
        parent = row.get("parent_contract_id") or row.get("cluster_id")
        if parent:
            self.store.execute("UPDATE markets SET cluster_id = ? WHERE id = ?", (parent, row["id"]))

    async def hydrate(self, market_id: str) -> dict[str, Any] | None:
        """Refresh one market with full details and a fresh price. Returns the stored row."""
        from ..manifold.sports import answer_row_from_game, is_answer_market_id, split_answer_market_id

        if is_answer_market_id(market_id):
            contract_id, answer_id = split_answer_market_id(market_id)
            if not contract_id or not answer_id:
                return None
            try:
                raw = await self.client._get(f"/v0/market/{contract_id}")
            except ManifoldAPIError as exc:
                log.warning("hydrate sports answer %s failed: %s", market_id, exc)
                return None
            if not isinstance(raw, dict):
                return None
            answers_list = raw.get("answers") if isinstance(raw.get("answers"), list) else []
            detail = next((a for a in answers_list if isinstance(a, dict) and str(a.get("id")) == answer_id), None)
            if not detail:
                return None
            team = str(detail.get("text") or detail.get("shortText") or "").strip()
            others = [
                str(a.get("text") or "").strip()
                for a in answers_list
                if isinstance(a, dict) and str(a.get("id")) != answer_id and not a.get("isOther")
                and str(a.get("text") or "").strip().lower() not in ("draw", "tie")
            ]
            opponent = others[0] if others else "Opponent"
            game = {
                "id": contract_id,
                "slug": raw.get("slug") or contract_id,
                "creatorUsername": raw.get("creatorUsername") or "ManifoldSports",
                "question": raw.get("question") or "",
                "closeTime": raw.get("closeTime"),
                "startTime": raw.get("sportsStartTimestamp") or raw.get("closeTime"),
                "status": "live",
                "isResolved": bool(raw.get("isResolved")),
                "volume": raw.get("volume") or 0,
                "uniqueBettorCount": raw.get("uniqueBettorCount") or 0,
                "sportsEventId": raw.get("sportsEventId") or "",
                "league": raw.get("sportsLeague") or "",
                "home": {"name": team, "answerId": answer_id, "prob": detail.get("probability")},
                "away": {"name": opponent, "answerId": "", "prob": None},
            }
            row = answer_row_from_game(game, "home", answer_detail=detail)
            if not row:
                return None
            self.upsert_sports_answer_row(row)
            stored = self.get_market(market_id)
            if stored:
                stored["parent_contract_id"] = contract_id
                stored["answer_id"] = answer_id
                stored["sports_team"] = team
                stored["sports_opponent"] = opponent
            return stored

        try:
            market = await self.client.get_market(market_id)
        except ManifoldAPIError as exc:
            log.warning("hydrate %s failed: %s", market_id, exc)
            return None
        self.upsert_market(market, time.time(), detailed=True)
        return self.get_market(market_id)

    async def refresh_prices(self, market_ids: list[str]) -> dict[str, float]:
        """Batch-refresh probabilities (used for held positions and pending approvals)."""
        if not market_ids:
            return {}
        probs = await self.client.get_probs(market_ids)
        now = time.time()
        with self.store.tx():
            for mid, prob in probs.items():
                self.store.execute("UPDATE markets SET prob = ?, price_ts = ? WHERE id = ?", (prob, now, mid))
        return probs

    def research_queue(self, limit: int = 50) -> list[dict[str, Any]]:
        return self.store.query(
            "SELECT * FROM markets WHERE eligible = 1 ORDER BY discovery_score DESC LIMIT ?", (limit,)
        )
