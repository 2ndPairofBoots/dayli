"""Shared fixtures. Nothing here touches the network: Manifold, news and the LLM are all faked."""
from __future__ import annotations

import json
import math
import time
from typing import Any

import httpx
import pytest

from manabot.bot import Bot
from manabot.config import LIVE_ARM_PHRASE, AppConfig, load_config
from manabot.db.store import Store
from manabot.manifold.cpmm import Pool, simulate_buy, simulate_sell
from manabot.research.llm import LLMResponse

NOW = time.time()


def pool_for(prob: float, liquidity: float, p: float = 0.5) -> dict[str, float]:
    ratio = prob * (1 - p) / (p * (1 - prob))  # NO / YES
    yes = liquidity * ratio ** (p - 1)
    return {"YES": yes, "NO": yes * ratio}


class FakeManifold:
    """In-memory stand-in for the Manifold API, served through httpx.MockTransport."""

    def __init__(self) -> None:
        self.user = {"id": "user-1", "username": "tester", "name": "Tester", "balance": 10_000.0, "totalDeposits": 10_000.0}
        self.markets: dict[str, dict[str, Any]] = {}
        self.metrics: dict[str, dict[str, Any]] = {}
        self.bets: list[dict[str, Any]] = []
        self.comments: dict[str, list[dict[str, Any]]] = {}
        self.requests: list[tuple[str, str]] = []
        self.post_failure: str | None = None  # "timeout" | "500" | "400"
        self.apply_failed_posts = False  # when True a failed POST still places the bet (the ambiguous case)
        self.get_failures = 0
        self._bet_seq = 0

    # ---- setup helpers ----
    def add_market(self, market_id: str, question: str, prob: float = 0.5, liquidity: float = 1000.0, **overrides: Any) -> dict[str, Any]:
        market = {
            "id": market_id, "question": question, "url": f"https://manifold.markets/x/{market_id}", "slug": market_id,
            "creatorId": "creator-1", "creatorUsername": "creator", "outcomeType": "BINARY", "mechanism": "cpmm-1", "token": "MANA",
            "createdTime": int((NOW - 20 * 86400) * 1000), "closeTime": int((NOW + 30 * 86400) * 1000), "isResolved": False,
            "probability": prob, "pool": pool_for(prob, liquidity), "p": 0.5, "totalLiquidity": liquidity, "volume": 5000.0,
            "volume24Hours": 200.0, "uniqueBettorCount": 40, "lastBetTime": int((NOW - 3600) * 1000), "lastUpdatedTime": int((NOW - 3600) * 1000),
            "groupSlugs": ["technology"], "textDescription": "Resolves YES if the event happens before the close date, per official announcement.",
        }
        market.update(overrides)
        self.markets[market_id] = market
        return market

    def set_prob(self, market_id: str, prob: float) -> None:
        m = self.markets[market_id]
        m["probability"] = prob
        m["pool"] = pool_for(prob, m["totalLiquidity"], m["p"])

    def resolve(self, market_id: str, resolution: str) -> None:
        self.markets[market_id].update(isResolved=True, resolution=resolution, resolutionTime=int(time.time() * 1000))

    def add_position(self, market_id: str, side: str, shares: float, invested: float) -> None:
        m = self.markets[market_id]
        price = m["probability"] if side == "YES" else 1 - m["probability"]
        self.metrics[market_id] = {
            "contractId": market_id, "answerId": None, "hasShares": True, "invested": invested, "loan": 0, "marginLoan": 0,
            "payout": shares * price, "profit": shares * price - invested, "totalShares": {side: shares}, "maxSharesOutcome": side,
        }

    @property
    def posts(self) -> list[str]:
        return [path for method, path in self.requests if method == "POST"]

    # ---- request handling ----
    def _pool(self, m: dict[str, Any]) -> Pool:
        return Pool(yes=m["pool"]["YES"], no=m["pool"]["NO"], p=m["p"])

    def _store_pool(self, m: dict[str, Any], pool: Pool) -> None:
        m["pool"] = {"YES": pool.yes, "NO": pool.no}
        m["probability"] = pool.prob

    def _place(self, body: dict[str, Any]) -> dict[str, Any]:
        m = self.markets[body["contractId"]]
        pool = self._pool(m)
        execution, new_pool = simulate_buy(pool, body["outcome"], body["amount"], limit_prob=body.get("limitProb"))
        self._store_pool(m, new_pool)
        self.user["balance"] -= execution.spent
        self._bet_seq += 1
        bet = {
            "betId": f"bet-{self._bet_seq}", "id": f"bet-{self._bet_seq}", "contractId": m["id"], "userId": self.user["id"], "outcome": body["outcome"],
            "amount": execution.spent, "shares": execution.shares, "orderAmount": body["amount"], "limitProb": body.get("limitProb"),
            "probBefore": execution.prob_before, "probAfter": execution.prob_after, "isFilled": execution.unfilled < 1e-6, "isCancelled": False,
            "isApi": True, "createdTime": int(time.time() * 1000), "fees": {}, "fills": [],
        }
        self.bets.append(bet)
        return bet

    def _sell(self, market_id: str, body: dict[str, Any]) -> dict[str, Any]:
        m = self.markets[market_id]
        proceeds, execution, new_pool = simulate_sell(self._pool(m), body["outcome"], body["shares"])
        self._store_pool(m, new_pool)
        self.user["balance"] += proceeds
        self._bet_seq += 1
        bet = {
            "betId": f"bet-{self._bet_seq}", "id": f"bet-{self._bet_seq}", "contractId": market_id, "userId": self.user["id"], "outcome": body["outcome"],
            "amount": -proceeds, "shares": -body["shares"], "probBefore": execution.prob_before, "probAfter": execution.prob_after,
            "isFilled": True, "isApi": True, "createdTime": int(time.time() * 1000), "fees": {},
        }
        self.bets.append(bet)
        return bet

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.requests.append((request.method, path))
        params = request.url.params

        if request.method == "POST":
            body = json.loads(request.content or b"{}")
            failure = self.post_failure
            if failure and self.apply_failed_posts and path == "/v0/bet":
                self._place(body)
            if failure == "timeout":
                raise httpx.ReadTimeout("simulated timeout", request=request)
            if failure == "500":
                return httpx.Response(500, text="server error")
            if failure == "400":
                return httpx.Response(400, json={"message": "rejected"})
            if request.headers.get("Authorization") != "Key test-key":
                return httpx.Response(401, json={"message": "unauthorized"})
            if path == "/v0/bet":
                return httpx.Response(200, json=self._place(body))
            if path.startswith("/v0/bet/cancel/"):
                bet_id = path.rsplit("/", 1)[-1]
                for bet in self.bets:
                    if bet["id"] == bet_id:
                        bet["isCancelled"] = True
                return httpx.Response(200, json={})
            if path.startswith("/v0/market/") and path.endswith("/sell"):
                return httpx.Response(200, json=self._sell(path.split("/")[3], body))
            return httpx.Response(404, json={"message": "unknown"})

        if self.get_failures > 0:
            self.get_failures -= 1
            return httpx.Response(503, text="unavailable")
        if path == "/v0/me":
            return httpx.Response(200, json=self.user)
        if path == "/v0/get-user-portfolio":
            invested = sum(x["payout"] for x in self.metrics.values())
            return httpx.Response(200, json={"userId": self.user["id"], "balance": self.user["balance"], "investmentValue": invested, "loanTotal": 0, "totalDeposits": self.user["totalDeposits"]})
        if path == "/v0/get-user-contract-metrics-with-contracts":
            return httpx.Response(200, json={
                "metricsByContract": {mid: [metric] for mid, metric in self.metrics.items()},
                "contracts": [self.markets[mid] for mid in self.metrics],
            })
        if path == "/v0/search-markets":
            term = (params.get("term") or "").lower()
            rows = [m for m in self.markets.values() if not m["isResolved"] and term in m["question"].lower()]
            lite = [{k: v for k, v in m.items() if k not in ("groupSlugs", "textDescription")} for m in rows]
            return httpx.Response(200, json=lite[: int(params.get("limit", 100))])
        if path == "/v0/market-probs":
            return httpx.Response(200, json={mid: {"prob": self.markets[mid]["probability"]} for mid in params.get_list("ids") if mid in self.markets})
        if path.startswith("/v0/market/"):
            market = self.markets.get(path.split("/")[3])
            return httpx.Response(200, json=market) if market else httpx.Response(404, json={"message": "not found"})
        if path == "/v0/bets":
            if params.get("kinds") == "open-limit":
                return httpx.Response(200, json=[])
            rows = [b for b in self.bets if (not params.get("contractId") or b["contractId"] == params["contractId"]) and (not params.get("userId") or b["userId"] == params["userId"])]
            return httpx.Response(200, json=list(reversed(rows)))
        if path == "/v0/comments":
            return httpx.Response(200, json=self.comments.get(params.get("contractId", ""), []))
        return httpx.Response(404, json={"message": "unknown"})

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)


class FakeLLM:
    """Returns a schema-valid analysis. ``answers`` maps a substring of the question to a probability."""

    name = "fake"

    def __init__(self, answers: dict[str, float] | None = None, default: float = 0.5):
        self.answers = answers or {}
        self.default = default
        self.calls: list[dict[str, str]] = []
        self.raw_reply: str | None = None
        self.cite_sources = True

    async def complete(self, *, system: str, user: str, model: str, max_tokens: int) -> LLMResponse:
        self.calls.append({"system": system, "user": user, "model": model})
        if self.raw_reply is not None:
            return LLMResponse(text=self.raw_reply, tokens_in=1000, tokens_out=300)
        prob = next((p for key, p in self.answers.items() if key.lower() in user.lower()), self.default)
        evidence = []
        if self.cite_sources:
            evidence = [
                {"claim": "Officials confirmed the timeline.", "source_ids": ["S1", "S2"], "type": "fact", "direction": "yes", "weight": 3},
                {"claim": "A second outlet reports the same.", "source_ids": ["S2"], "type": "report", "direction": "yes", "weight": 2},
                {"claim": "My own guess about momentum.", "source_ids": [], "type": "speculation", "direction": "yes", "weight": 1},
            ]
        reply = {
            "resolution_criteria": "Resolves YES if it happens.", "yes_conditions": "It happens.", "no_conditions": "It does not.",
            "ambiguity": "low", "key_variables": ["timeline"], "reference_class": "similar announcements", "base_rate": 0.5,
            "evidence": evidence, "contradictions": [], "unknowns": ["exact date"], "arguments_yes": ["confirmed"], "arguments_no": ["delays"],
            "probability": prob, "probability_low": max(0.01, prob - 0.08), "probability_high": min(0.99, prob + 0.08),
            "search_queries": ["event timeline"], "injection_detected": False, "summary": "Likely on track.",
        }
        return LLMResponse(text=json.dumps(reply), tokens_in=1000, tokens_out=300)

    async def close(self) -> None:
        return None


NEWS_RSS = """<?xml version="1.0"?><rss><channel>
<item><title>Officials confirm launch timeline - Reuters</title><link>https://www.reuters.com/a</link><pubDate>Mon, 09 Nov 2026 10:00:00 GMT</pubDate><description>Launch stays on schedule.</description><source url="https://www.reuters.com">Reuters</source></item>
<item><title>Launch on track, agency says - AP News</title><link>https://apnews.com/b</link><pubDate>Mon, 09 Nov 2026 12:00:00 GMT</pubDate><description>Agency statement.</description><source url="https://apnews.com">AP News</source></item>
<item><title>Rumours of delay - Some Blog</title><link>https://someblog.example/c</link><pubDate>Sun, 08 Nov 2026 12:00:00 GMT</pubDate><description>Unsourced.</description><source url="https://someblog.example">Some Blog</source></item>
</channel></rss>"""


def news_transport(body: str = NEWS_RSS) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if "news.google.com" in request.url.host:
            return httpx.Response(200, content=body.encode("utf-8"), headers={"content-type": "application/xml"})
        return httpx.Response(200, json={"query": {"pages": {}}})

    return httpx.MockTransport(handler)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("MANIFOLD_API_KEY", "LLM_API_KEY", "ODDS_API_KEY", "MANABOT_LIVE_ARMED", "MANABOT_DASHBOARD_TOKEN", "MANABOT_DATA_DIR"):
        monkeypatch.delenv(name, raising=False)


def make_config(tmp_path: Any, monkeypatch: pytest.MonkeyPatch, *, armed: bool = False, with_llm: bool = True, **sections: Any) -> AppConfig:
    monkeypatch.setenv("MANIFOLD_API_KEY", "test-key")
    monkeypatch.setenv("MANABOT_DATA_DIR", str(tmp_path))
    if armed:
        monkeypatch.setenv("MANABOT_LIVE_ARMED", LIVE_ARM_PHRASE)
    if with_llm:
        monkeypatch.setenv("LLM_API_KEY", "test-llm-key")
        sections.setdefault("llm", {"provider": "anthropic", "model_fast": "fast-model", "model_deep": "deep-model"})
        sections.setdefault("research", {"enabled": True})
        # Existing research tests exercise the LLM path offline; keep external HTTP off.
        sections.setdefault("data", {"enabled": False})
        sections.setdefault(
            "strategy",
            {
                "require_research": True, "require_data_signal": False, "min_research_tier": 2, "enabled": ["ensemble_edge"],
                # Keep cycle tests focused on approval/research wiring, not the live risk haircuts.
                "contamination_epsilon": 0.0, "no_trade_band": 0.0, "force_exit_policy_violations": False,
                "max_horizon_days": 400.0, "data_max_horizon_days": 400.0,
            },
        )
    else:
        sections.setdefault("research", {"enabled": False})
        sections.setdefault("data", {"enabled": True})
        sections.setdefault(
            "strategy",
            {
                "require_research": False, "require_data_signal": True, "min_research_tier": 0, "enabled": ["data_edge", "ensemble_edge"],
                "contamination_epsilon": 0.0, "no_trade_band": 0.0, "force_exit_policy_violations": False,
                "max_horizon_days": 400.0, "data_max_horizon_days": 400.0, "min_match_for_entry": 0.55,
            },
        )
    return load_config(env_file="", **sections)


@pytest.fixture
def config(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> AppConfig:
    return make_config(tmp_path, monkeypatch)


@pytest.fixture
def store(tmp_path: Any) -> Store:
    s = Store(tmp_path / "test.sqlite3")
    yield s
    s.close()


@pytest.fixture
def manifold() -> FakeManifold:
    fake = FakeManifold()
    fake.add_market("m-launch", "Will the Artemis launch happen before March 2027?", prob=0.40, liquidity=2000)
    fake.add_market("m-ipo", "Will Stripe IPO before July 2027?", prob=0.55, liquidity=1500)
    fake.add_market("m-thin", "Will this tiny market resolve YES?", prob=0.50, liquidity=50, uniqueBettorCount=2, volume=20)
    return fake


@pytest.fixture
def llm() -> FakeLLM:
    return FakeLLM({"Artemis": 0.75, "Stripe": 0.56})


@pytest.fixture
async def bot(config: AppConfig, manifold: FakeManifold, llm: FakeLLM) -> Bot:
    b = Bot(config, manifold_transport=manifold.transport, source_transport=news_transport(), llm_provider=llm)
    yield b
    await b.close()
    b.store.close()


def logit(p: float) -> float:
    return math.log(p / (1 - p))
