"""Async client for the official Manifold API (https://docs.manifold.markets/api).

Safety properties enforced here rather than left to callers:

* **Writes are off by default.** ``place_bet``/``sell_shares``/``cancel_bet`` raise
  ``WritesDisabledError`` unless the client was built with ``allow_writes=True``.
  Only the live broker ever does that, and only after both live-trading keys are set.
* **Writes are never retried.** ``POST /v0/bet`` is not idempotent. If the response
  is lost the outcome is unknown, so the call raises ``AmbiguousWriteError`` and the
  execution engine reconciles against the account's bet history instead of re-sending.
* **Reads are rate limited and retried** with jittered backoff on 429/5xx/timeouts,
  staying under the documented 500 requests/minute.
* The API key is only ever sent in the ``Authorization`` header and is never logged.
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
from typing import Any

import httpx
from pydantic import ValidationError

from .models import Bet, ContractMetric, LimitOrder, Market, PortfolioMetrics, User

log = logging.getLogger(__name__)


class ManifoldAPIError(Exception):
    def __init__(self, status: int, message: str, path: str = ""):
        super().__init__(f"{path} -> HTTP {status}: {message}")
        self.status = status
        self.message = message
        self.path = path


class WritesDisabledError(RuntimeError):
    """A trading call was attempted on a read-only client."""


class AmbiguousWriteError(RuntimeError):
    """A write was sent but no response arrived; it may or may not have been applied."""


class RateLimiter:
    """Token bucket: at most ``per_minute`` requests per minute, with a small burst."""

    def __init__(self, per_minute: int, burst: int = 20):
        self.rate = per_minute / 60.0
        self.capacity = float(max(1, min(burst, per_minute)))
        self.tokens = self.capacity
        self.updated = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self._lock:
            while True:
                now = time.monotonic()
                self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rate)
                self.updated = now
                if self.tokens >= 1:
                    self.tokens -= 1
                    return
                await asyncio.sleep((1 - self.tokens) / self.rate)


class ManifoldClient:
    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str = "https://api.manifold.markets",
        allow_writes: bool = False,
        requests_per_minute: int = 300,
        timeout: float = 20.0,
        max_retries: int = 4,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self._api_key = api_key
        self._allow_writes = allow_writes
        self._max_retries = max_retries
        self._limiter = RateLimiter(requests_per_minute)
        self._http = httpx.AsyncClient(base_url=base_url, timeout=timeout, transport=transport)
        self.consecutive_failures = 0
        self.last_success_ts: float | None = None
        self.last_error: str | None = None
        self.request_count = 0

    # ---- plumbing ----------------------------------------------------------
    @property
    def has_key(self) -> bool:
        return bool(self._api_key)

    @property
    def writes_enabled(self) -> bool:
        return self._allow_writes

    def health(self) -> dict[str, Any]:
        return {
            "consecutive_failures": self.consecutive_failures,
            "last_success_ts": self.last_success_ts,
            "last_error": self.last_error,
            "request_count": self.request_count,
            "writes_enabled": self._allow_writes,
        }

    async def close(self) -> None:
        await self._http.aclose()

    async def __aenter__(self) -> "ManifoldClient":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.close()

    def _headers(self, auth: bool) -> dict[str, str]:
        if not auth:
            return {}
        if not self._api_key:
            raise ManifoldAPIError(401, "no API key configured")
        return {"Authorization": f"Key {self._api_key}"}

    def _ok(self) -> None:
        self.consecutive_failures = 0
        self.last_success_ts = time.time()

    def _fail(self, message: str) -> None:
        self.consecutive_failures += 1
        self.last_error = message[:300]

    async def _get(self, path: str, params: Any = None, *, auth: bool = False) -> Any:
        attempt = 0
        while True:
            await self._limiter.acquire()
            self.request_count += 1
            try:
                resp = await self._http.get(path, params=params, headers=self._headers(auth))
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                self._fail(f"{type(exc).__name__} on GET {path}")
                if attempt >= self._max_retries:
                    raise ManifoldAPIError(0, f"network error: {type(exc).__name__}", path) from exc
            else:
                if resp.status_code == 200:
                    try:
                        data = resp.json()
                    except ValueError as exc:
                        self._fail(f"invalid JSON from GET {path}")
                        raise ManifoldAPIError(200, "response was not valid JSON", path) from exc
                    self._ok()
                    return data
                retryable = resp.status_code == 429 or resp.status_code >= 500
                self._fail(f"HTTP {resp.status_code} on GET {path}")
                if not retryable or attempt >= self._max_retries:
                    raise ManifoldAPIError(resp.status_code, resp.text[:300], path)
            attempt += 1
            await asyncio.sleep(min(30.0, 0.5 * 2**attempt) * (0.5 + random.random()))

    async def _post(self, path: str, body: dict[str, Any]) -> Any:
        """Single-shot authenticated write. Never retried."""
        if not self._allow_writes:
            raise WritesDisabledError(f"refusing POST {path}: this client is read-only")
        await self._limiter.acquire()
        self.request_count += 1
        try:
            resp = await self._http.post(path, json=body, headers=self._headers(True))
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            self._fail(f"{type(exc).__name__} on POST {path}")
            raise AmbiguousWriteError(f"POST {path} got no response ({type(exc).__name__})") from exc
        if resp.status_code >= 500:
            self._fail(f"HTTP {resp.status_code} on POST {path}")
            raise AmbiguousWriteError(f"POST {path} returned HTTP {resp.status_code}")
        if resp.status_code != 200:
            self._fail(f"HTTP {resp.status_code} on POST {path}")
            raise ManifoldAPIError(resp.status_code, resp.text[:300], path)
        try:
            data = resp.json()
        except ValueError as exc:
            raise AmbiguousWriteError(f"POST {path} returned an unreadable body") from exc
        self._ok()
        return data

    @staticmethod
    def _parse_list(model: type, items: Any, what: str) -> list[Any]:
        """Validate a list payload, dropping (and counting) malformed entries."""
        if not isinstance(items, list):
            raise ManifoldAPIError(200, f"expected a list of {what}")
        out, bad = [], 0
        for item in items:
            try:
                out.append(model.model_validate(item))
            except ValidationError:
                bad += 1
        if bad:
            log.warning("dropped %d malformed %s records", bad, what)
        return out

    # ---- account -----------------------------------------------------------
    async def get_me(self) -> User:
        return User.model_validate(await self._get("/v0/me", auth=True))

    async def get_portfolio(self, user_id: str) -> PortfolioMetrics:
        return PortfolioMetrics.model_validate(await self._get("/v0/get-user-portfolio", {"userId": user_id}))

    async def get_portfolio_history(self, user_id: str, period: str = "allTime") -> list[PortfolioMetrics]:
        data = await self._get("/v0/get-user-portfolio-history", {"userId": user_id, "period": period})
        return self._parse_list(PortfolioMetrics, data, "portfolio points")

    async def get_positions(self, user_id: str, *, page: int = 500, max_pages: int = 20) -> list[tuple[ContractMetric, Market]]:
        """All of a user's per-market metrics with their contracts (paginated)."""
        out: list[tuple[ContractMetric, Market]] = []
        for i in range(max_pages):
            data = await self._get(
                "/v0/get-user-contract-metrics-with-contracts",
                {"userId": user_id, "limit": page, "offset": i * page, "order": "lastBetTime", "perAnswer": "false"},
                auth=self.has_key,
            )
            if not isinstance(data, dict):
                raise ManifoldAPIError(200, "unexpected contract-metrics payload")
            by_contract = data.get("metricsByContract") or {}
            contracts: dict[str, Market] = {}
            for raw in data.get("contracts") or []:
                try:
                    market = Market.model_validate(raw)
                    contracts[market.id] = market
                except ValidationError:
                    continue
            for contract_id, metrics in by_contract.items():
                market = contracts.get(contract_id)
                if not market or not isinstance(metrics, list):
                    continue
                for raw in metrics:
                    try:
                        metric = ContractMetric.model_validate(raw)
                    except ValidationError:
                        continue
                    # Binary contract metrics (no answer) and multi-answer metrics both count.
                    out.append((metric, market))
            if len(by_contract) < page:
                break
        return out

    async def sports_schedule(
        self,
        *,
        sport: str = "all",
        days_ahead: int = 1,
        limit: int = 100,
        include_related: bool = True,
        league: str | None = None,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """Manifold /sports feed: live + upcoming games with market ids (undocumented public API)."""
        params: dict[str, Any] = {
            "sport": sport,
            "daysAhead": max(1, min(60, int(days_ahead))),
            "limit": max(1, min(400, int(limit))),
        }
        if include_related:
            params["includeRelated"] = "true"
        if league:
            params["league"] = league
        if cursor:
            params["cursor"] = cursor
        data = await self._get("/sports-schedule", params)
        return data if isinstance(data, dict) else {}

    # ---- markets -----------------------------------------------------------
    async def search_markets(
        self,
        term: str = "",
        *,
        sort: str = "score",
        filter: str = "open",
        contract_type: str = "BINARY",
        topic_slug: str | None = None,
        limit: int = 100,
        offset: int = 0,
        before_time_ms: int | None = None,
        liquidity: float | None = None,
    ) -> list[Market]:
        params: dict[str, Any] = {
            "term": term,
            "sort": sort,
            "filter": filter,
            "contractType": contract_type,
            "limit": max(1, min(1000, limit)),
        }
        if offset:
            params["offset"] = min(1000, offset)
        if topic_slug:
            params["topicSlug"] = topic_slug
        if before_time_ms:
            params["beforeTime"] = int(before_time_ms)
        if liquidity:
            params["liquidity"] = liquidity
        return self._parse_list(Market, await self._get("/v0/search-markets", params), "markets")

    async def get_market(self, market_id: str) -> Market:
        return Market.model_validate(await self._get(f"/v0/market/{market_id}"))

    async def get_probs(self, market_ids: list[str]) -> dict[str, float]:
        """Current probabilities for binary markets, batched 100 per request."""
        out: dict[str, float] = {}
        for i in range(0, len(market_ids), 100):
            chunk = market_ids[i : i + 100]
            data = await self._get("/v0/market-probs", [("ids", mid) for mid in chunk])
            if not isinstance(data, dict):
                continue
            for mid, row in data.items():
                prob = row.get("prob") if isinstance(row, dict) else None
                if isinstance(prob, (int, float)) and 0 <= prob <= 1:
                    out[mid] = float(prob)
        return out

    async def get_bets(
        self,
        *,
        contract_id: str | None = None,
        user_id: str | None = None,
        limit: int = 1000,
        before: str | None = None,
        after_time_ms: int | None = None,
        before_time_ms: int | None = None,
        order: str = "desc",
        kinds: str | None = None,
    ) -> list[Bet]:
        params: dict[str, Any] = {"limit": max(1, min(1000, limit)), "order": order}
        if contract_id:
            params["contractId"] = contract_id
        if user_id:
            params["userId"] = user_id
        if before:
            params["before"] = before
        if after_time_ms:
            params["afterTime"] = int(after_time_ms)
        if before_time_ms:
            params["beforeTime"] = int(before_time_ms)
        if kinds:
            params["kinds"] = kinds
        return self._parse_list(Bet, await self._get("/v0/bets", params), "bets")

    async def get_bets_raw(self, **params: Any) -> list[dict[str, Any]]:
        """Unvalidated bet dicts, for the bulk history downloader."""
        data = await self._get("/v0/bets", params)
        return data if isinstance(data, list) else []

    async def get_order_book(self, market_id: str) -> list[LimitOrder]:
        """Open, unexpired resting limit orders on a market (or one multi-choice answer)."""
        from .sports import split_answer_market_id

        contract_id, answer_id = split_answer_market_id(market_id)
        data = await self._get("/v0/bets", {"contractId": contract_id, "kinds": "open-limit", "limit": 1000})
        now = time.time()
        out: list[LimitOrder] = []
        for o in self._parse_list(LimitOrder, data, "limit orders"):
            if o.is_filled or o.is_cancelled:
                continue
            if o.expires_at is not None and o.expires_at <= now:
                continue
            if answer_id is None:
                if o.answer_id is None:
                    out.append(o)
            elif o.answer_id == answer_id:
                out.append(o)
        return out

    async def get_comments(self, market_id: str, limit: int = 30) -> list[dict[str, Any]]:
        data = await self._get("/v0/comments", {"contractId": market_id, "limit": limit, "order": "newest"})
        return [c for c in data if isinstance(c, dict)] if isinstance(data, list) else []

    # ---- trading (live only) ----------------------------------------------
    async def place_bet(
        self,
        market_id: str,
        outcome: str,
        amount: float,
        *,
        limit_prob: float | None = None,
        expires_millis_after: int | None = None,
        answer_id: str | None = None,
    ) -> Bet:
        from .sports import split_answer_market_id

        if outcome not in ("YES", "NO"):
            raise ValueError("outcome must be YES or NO")
        if not amount >= 1:
            raise ValueError("amount must be at least 1 mana")
        contract_id, embedded_answer = split_answer_market_id(market_id)
        answer = answer_id or embedded_answer
        body: dict[str, Any] = {"contractId": contract_id, "outcome": outcome, "amount": round(float(amount), 2)}
        if answer:
            body["answerId"] = answer
        if limit_prob is not None:
            # The API only accepts whole-percent limit prices in [0.01, 0.99].
            cents = round(limit_prob * 100)
            if not 1 <= cents <= 99:
                raise ValueError("limit_prob must be between 0.01 and 0.99")
            body["limitProb"] = cents / 100
            if expires_millis_after is not None:
                body["expiresMillisAfter"] = int(expires_millis_after)
        return Bet.model_validate(await self._post("/v0/bet", body))

    async def cancel_bet(self, bet_id: str) -> None:
        await self._post(f"/v0/bet/cancel/{bet_id}", {})

    async def sell_shares(
        self,
        market_id: str,
        outcome: str,
        shares: float | None = None,
        *,
        answer_id: str | None = None,
    ) -> Bet:
        from .sports import split_answer_market_id

        contract_id, embedded_answer = split_answer_market_id(market_id)
        answer = answer_id or embedded_answer
        body: dict[str, Any] = {"outcome": outcome}
        if shares is not None:
            body["shares"] = float(shares)
        if answer:
            body["answerId"] = answer
        return Bet.model_validate(await self._post(f"/v0/market/{contract_id}/sell", body))
