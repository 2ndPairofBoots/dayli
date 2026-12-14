"""HTTP API and dashboard host.

Security model
--------------
* Binds to 127.0.0.1 unless configured otherwise.
* Every request that changes anything needs the dashboard token in the
  ``X-Manabot-Token`` header. A custom header cannot be sent by another website
  without a CORS preflight, and no CORS is enabled, so a page open in the same
  browser cannot press the buttons.
* When the server is bound to a non-loopback address, reads need the token too.
* The ``Host`` header must be a known name, which blocks DNS-rebinding reads.
* Nothing here returns a secret. Configuration is served through
  ``AppConfig.public_dict`` and only reports whether each secret is set.
* The API is a thin layer: every action goes through the same ``Bot`` methods the
  trading loop uses, so risk checks and live-trading authorisation cannot be
  skipped from here.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Literal

import httpx
import numpy as np
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from ..bot import LIVE_CONFIRM_PHRASE, Bot
from ..config import RUNTIME_EDITABLE, AppConfig
from ..db.store import loads
from ..manifold.client import ManifoldAPIError
from ..portfolio.state import PortfolioState, PositionView
from ..portfolio.stress import stress_report

log = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent.parent / "dashboard" / "static"
TOKEN_HEADER = "x-manabot-token"
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
ACTOR = "dashboard"


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def clean(obj: Any) -> Any:
    """Make a value JSON-safe: numpy scalars to Python, NaN/inf to null."""
    if isinstance(obj, dict):
        return {str(k): clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [clean(v) for v in obj]
    if isinstance(obj, np.generic):
        obj = obj.item()
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, Path):
        return str(obj)
    return obj


class CleanJSONResponse(JSONResponse):
    def render(self, content: Any) -> bytes:
        return json.dumps(clean(content), ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


def resolve_token(config: AppConfig) -> str:
    """The dashboard token: from the environment, else generated once and kept in the data directory."""
    if config.dashboard_token is not None and config.dashboard_token.get_secret_value().strip():
        return config.dashboard_token.get_secret_value().strip()
    path = config.data_dir / "dashboard_token.txt"
    if path.exists():
        token = path.read_text(encoding="utf-8").strip()
        if len(token) >= 20:
            return token
    token = secrets.token_urlsafe(24)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(token + "\n", encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return token


def _decode(rows: list[dict[str, Any]], *columns: str) -> list[dict[str, Any]]:
    for row in rows:
        for col in columns:
            if col in row:
                row[col] = loads(row[col], None)
    return rows


def _position_dict(p: PositionView) -> dict[str, Any]:
    return {
        "market_id": p.market_id, "question": p.question, "side": p.side, "shares": p.shares, "cost_basis": p.cost_basis,
        "value": p.value, "price": p.price, "unrealized_pnl": p.unrealized_pnl, "at_risk": p.at_risk, "exposure": p.exposure,
        "source": p.source, "category": p.category, "cluster_id": p.cluster_id, "strategy": p.strategy, "loan": p.loan,
        "entry_prob": p.entry_prob, "entry_est_prob": p.entry_est_prob, "opened_ts": p.opened_ts, "close_time": p.close_time, "binary": p.binary,
    }


def _field_meta(config: AppConfig) -> dict[str, list[dict[str, Any]]]:
    """Editable settings with their current values and hard bounds, for the config form."""
    base = AppConfig.model_fields
    out: dict[str, list[dict[str, Any]]] = {}
    for section in RUNTIME_EDITABLE:
        model = getattr(config, section)
        default_model = base[section].default_factory() if base[section].default_factory else None  # type: ignore[misc]
        fields = []
        for name, info in type(model).model_fields.items():
            value = getattr(model, name)
            bounds: dict[str, Any] = {}
            for constraint in info.metadata:
                for attr in ("ge", "gt", "le", "lt"):
                    if getattr(constraint, attr, None) is not None:
                        bounds[attr] = getattr(constraint, attr)
            choices = list(getattr(info.annotation, "__args__", ())) if getattr(info.annotation, "__origin__", None) is Literal else None
            kind = "choice" if choices else "boolean" if isinstance(value, bool) else "integer" if isinstance(value, int) else "number" if isinstance(value, float) else "list" if isinstance(value, list) else "number" if value is None else "string"
            fields.append({
                "name": name, "value": value, "default": getattr(default_model, name, None) if default_model else None, "kind": kind,
                "choices": choices, "bounds": bounds, "description": info.description or "", "nullable": value is None or "None" in str(info.annotation),
            })
        out[section] = fields
    return out


# --------------------------------------------------------------------------
# request bodies
# --------------------------------------------------------------------------
class ConfigChange(BaseModel):
    changes: dict[str, dict[str, Any]]


class ModeChange(BaseModel):
    mode: Literal["paper", "live"]
    confirmation: str = ""


class Reason(BaseModel):
    reason: str = Field("", max_length=300)


# --------------------------------------------------------------------------
# app factory
# --------------------------------------------------------------------------
def create_app(bot: Bot, *, run_loop: bool = True, token: str | None = None) -> FastAPI:
    config = bot.base_config
    token = token or resolve_token(config)
    reads_need_token = config.server.host not in LOOPBACK
    state_cache: dict[str, Any] = {"ts": 0.0, "mode": None, "state": None}
    background: set[asyncio.Task[Any]] = set()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        loop_task = asyncio.create_task(bot.run_forever()) if run_loop else None
        try:
            yield
        finally:
            bot.stop()
            for task in [t for t in (loop_task, *background) if t is not None]:
                task.cancel()
            await asyncio.gather(*[t for t in (loop_task, *background) if t is not None], return_exceptions=True)
            await bot.close()

    app = FastAPI(title="ManaBot", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan, default_response_class=CleanJSONResponse)
    allowed_hosts = sorted(LOOPBACK | {config.server.host, "testserver"} - {"0.0.0.0", "::"})
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts if config.server.host in LOOPBACK else ["*"])

    def _token_ok(request: Request) -> bool:
        supplied = request.headers.get(TOKEN_HEADER, "")
        return bool(supplied) and secrets.compare_digest(supplied.encode(), token.encode())

    def need_token(request: Request) -> None:
        if not _token_ok(request):
            raise HTTPException(status_code=401, detail="A valid dashboard token is required for this action.")

    def read_access(request: Request) -> None:
        if reads_need_token and not _token_ok(request):
            raise HTTPException(status_code=401, detail="A valid dashboard token is required.")

    @app.middleware("http")
    async def _headers(request: Request, call_next: Any) -> Response:
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
        return response

    async def portfolio(max_age: float = 20.0) -> PortfolioState:
        """Current portfolio. Live mode hits Manifold, so it is cached briefly."""
        mode = bot.mode()
        if state_cache["state"] is not None and state_cache["mode"] == mode and time.time() - state_cache["ts"] < max_age:
            return state_cache["state"]
        try:
            state = await bot.portfolio.load(mode, observe=True)  # a page view must not change trading state
        except (ManifoldAPIError, httpx.HTTPError, ValueError) as exc:
            raise HTTPException(status_code=503, detail=f"Could not load the portfolio: {exc}") from exc
        state_cache.update(ts=time.time(), mode=mode, state=state)
        return state

    def invalidate() -> None:
        state_cache["state"] = None

    reader = [Depends(read_access)]
    writer = [Depends(need_token)]

    # ---- read endpoints ----------------------------------------------------
    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {"ok": True, "ts": time.time()}

    @app.get("/api/auth", dependencies=reader)
    async def auth(request: Request) -> dict[str, Any]:
        return {"token_valid": _token_ok(request), "reads_need_token": reads_need_token}

    @app.get("/api/status", dependencies=reader)
    async def status() -> dict[str, Any]:
        out = bot.status()
        out["server_time"] = time.time()
        out["cycle_running"] = bot._lock.locked()
        out["live_confirm_phrase"] = LIVE_CONFIRM_PHRASE
        out["pending_approvals"] = bot.store.scalar("SELECT COUNT(*) FROM opportunities WHERE status = 'pending_approval' AND mode = ?", (bot.mode(),), 0)
        out["unresolved_orders"] = bot.store.scalar("SELECT COUNT(*) FROM orders WHERE status IN ('pending', 'submitted', 'unknown')", (), 0)
        out["strategy_requires_data"] = bot.config.strategy.require_data_signal
        out["strategy_requires_research"] = bot.config.strategy.require_research
        return out

    @app.get("/api/overview", dependencies=reader)
    async def overview() -> dict[str, Any]:
        state = await portfolio()
        risk = bot.config.risk
        nw = state.net_worth
        curve = bot.store.query(
            "SELECT ts, net_worth, balance, position_value, realized_pnl, unrealized_pnl, n_positions FROM portfolio_snapshots WHERE mode = ? ORDER BY ts DESC LIMIT 2000",
            (state.mode,),
        )[::-1]
        initial = bot.store.kv_get("paper.initial_balance") if state.mode == "paper" else (curve[0]["net_worth"] if curve else None)
        bot_positions = state.bot_positions

        def usage(value: float, limit: float) -> dict[str, float | None]:
            return {"value": value, "limit": limit, "used": value / limit if limit > 0 else None}

        clusters = state.exposure_by("cluster_id")
        categories = state.exposure_by("category")
        markets = {p.market_id: p.exposure for p in state.positions}
        return {
            "mode": state.mode, "ts": state.ts, "data_ok": state.data_ok, "notes": state.notes,
            "balance": state.balance, "net_worth": nw, "reported_net_worth": state.reported_net_worth,
            "investment_value": state.investment_value, "position_value": state.position_value,
            "invested": state.invested, "loans": state.loans, "available_cash": state.available_cash, "at_risk": state.at_risk,
            "utilization": state.utilization, "unrealized_pnl": state.unrealized_pnl, "realized_pnl": state.realized_pnl,
            "drawdown": state.drawdown, "daily_loss": state.daily_loss, "peak_net_worth": state.peak_net_worth,
            "initial_net_worth": initial, "total_return": (nw / initial - 1) if initial else None,
            "positions": {"total": len(state.positions), "bot": len(bot_positions), "external": len(state.positions) - len(bot_positions)},
            "limits": {
                "utilization": usage(state.utilization, risk.max_utilization_frac),
                "cash_reserve": {"value": state.available_cash, "limit": risk.min_cash_reserve, "ok": state.available_cash >= risk.min_cash_reserve},
                "open_positions": usage(len(bot_positions), risk.max_open_positions),
                "daily_loss": usage(max(0.0, state.daily_loss), risk.max_daily_loss_frac),
                "drawdown": usage(state.drawdown, risk.max_drawdown_frac),
                "largest_market": usage(max(markets.values(), default=0.0) / nw if nw > 0 else 0.0, risk.max_position_frac),
                "largest_event": usage(max(clusters.values(), default=0.0) / nw if nw > 0 else 0.0, risk.max_event_frac),
                "largest_category": usage(max(categories.values(), default=0.0) / nw if nw > 0 else 0.0, risk.max_category_frac),
            },
            "exposure_by_category": sorted(({"name": k, "exposure": v, "frac": v / nw if nw > 0 else None} for k, v in categories.items()), key=lambda r: -r["exposure"]),
            "equity_curve": curve,
            # Report only: a page load must never be what trips (or fails to trip) a safety control.
            "halts": (["kill switch engaged"] if bot.risk.kill_switch().get("active") else [])
            + bot.risk.halts(state, api_failures=bot.client.consecutive_failures, now=state.ts, enforce=False),
        }

    @app.get("/api/positions", dependencies=reader)
    async def positions() -> dict[str, Any]:
        state = await portfolio()
        rows = []
        for p in sorted(state.positions, key=lambda p: -p.exposure):
            row = _position_dict(p)
            est = bot.estimation.latest(p.market_id)
            market = bot.discovery.get_market(p.market_id) or {}
            row["url"] = market.get("url", "")
            row["price_ts"] = market.get("price_ts")
            if est:
                p_side = est["prob"] if p.side == "YES" else 1 - est["prob"]
                row["estimate"] = {"prob": est["prob"], "p_side": p_side, "sigma": est["sigma"], "ts": est["ts"], "research_tier": est["research_tier"], "edge_remaining": p_side - p.price}
            else:
                row["estimate"] = None
            rows.append(row)
        return {"mode": state.mode, "positions": rows}

    @app.get("/api/positions/closed", dependencies=reader)
    async def closed_positions(limit: int = Query(200, ge=1, le=1000)) -> dict[str, Any]:
        rows = bot.store.query(
            """
            SELECT p.market_id, p.side, p.cost_basis, p.realized_pnl, p.status, p.strategy, p.entry_prob, p.entry_est_prob, p.payout, p.opened_ts, p.closed_ts,
                   m.question, m.url, m.category, m.resolution
            FROM positions p LEFT JOIN markets m ON m.id = p.market_id
            WHERE p.mode = ? AND p.status != 'open' ORDER BY p.closed_ts DESC LIMIT ?
            """,
            (bot.mode(), limit),
        )
        return {"mode": bot.mode(), "positions": rows}

    @app.get("/api/opportunities", dependencies=reader)
    async def opportunities(status: str | None = None, limit: int = Query(200, ge=1, le=1000), latest_only: bool = True) -> dict[str, Any]:
        mode = bot.mode()
        where, params = ["o.mode = ?"], [mode]
        if status:
            where.append("o.status = ?")
            params.append(status)
        if latest_only and not status:
            # One row per market: its most recent evaluation.
            where.append("o.id = (SELECT MAX(o2.id) FROM opportunities o2 WHERE o2.mode = o.mode AND o2.market_id = o.market_id)")
        rows = bot.store.query(
            f"""
            SELECT o.*, m.question, m.url, m.category, m.prob AS current_prob, m.close_time, m.total_liquidity, m.flags, m.price_ts
            FROM opportunities o LEFT JOIN markets m ON m.id = o.market_id
            WHERE {' AND '.join(where)} ORDER BY (o.status = 'pending_approval') DESC, o.ts DESC LIMIT ?
            """,
            (*params, limit),
        )
        _decode(rows, "details", "flags")
        return {"mode": mode, "approval_mode": bot._approval_mode(mode), "opportunities": rows}

    @app.get("/api/orders", dependencies=reader)
    async def orders(limit: int = Query(200, ge=1, le=2000), mode: str | None = None) -> dict[str, Any]:
        rows = bot.store.query(
            """
            SELECT o.id, o.client_key, o.mode, o.market_id, o.side, o.kind, o.amount, o.limit_prob, o.status, o.bet_id, o.filled_amount, o.filled_shares,
                   o.avg_price, o.fees, o.prob_before, o.prob_after, o.expected_avg_price, o.strategy, o.est_prob, o.error, o.created_ts, o.updated_ts,
                   m.question, m.url
            FROM orders o LEFT JOIN markets m ON m.id = o.market_id WHERE o.mode = ? ORDER BY o.created_ts DESC LIMIT ?
            """,
            (mode or bot.mode(), limit),
        )
        return {"orders": rows}

    @app.get("/api/transactions", dependencies=reader)
    async def transactions(limit: int = Query(500, ge=1, le=5000)) -> dict[str, Any]:
        """Ledger: every fill, open holds with mark-to-market net P&L, and fully closed trades with realized net P&L."""
        mode = bot.mode()
        state = await portfolio()
        fills = bot.store.query(
            """
            SELECT o.id, o.market_id, o.side, o.kind, o.status, o.filled_amount, o.filled_shares, o.avg_price, o.fees,
                   o.strategy, o.bet_id, o.created_ts, o.updated_ts, o.error,
                   COALESCE(m.question, o.market_id) AS question, m.url, m.category
            FROM orders o LEFT JOIN markets m ON m.id = o.market_id
            WHERE o.mode = ? AND o.status IN ('filled', 'partial') AND o.filled_amount > 0
            ORDER BY o.created_ts DESC LIMIT ?
            """,
            (mode, limit),
        )
        for row in fills:
            kind = row.get("kind")
            filled = float(row.get("filled_amount") or 0)
            # Buys spend mana; sells return mana. Net cash effect of this fill.
            row["cash_delta"] = -filled if kind == "buy" else filled
            row["action"] = f"{'Buy' if kind == 'buy' else 'Sell'} {row.get('side') or ''}".strip()

        open_holds = []
        for p in sorted(state.positions, key=lambda x: -abs(x.unrealized_pnl)):
            market = bot.discovery.get_market(p.market_id) or {}
            open_holds.append(
                {
                    **_position_dict(p),
                    "url": market.get("url", ""),
                    "status": "open",
                    "net_pnl": p.unrealized_pnl,
                    "net_pnl_kind": "unrealized",
                }
            )

        closed = bot.store.query(
            """
            SELECT p.market_id, p.side, p.shares, p.cost_basis, p.realized_pnl, p.status, p.strategy, p.entry_prob,
                   p.entry_est_prob, p.payout, p.opened_ts, p.closed_ts, p.source,
                   m.question, m.url, m.category, m.resolution
            FROM positions p LEFT JOIN markets m ON m.id = p.market_id
            WHERE p.mode = ? AND p.status != 'open'
            ORDER BY p.closed_ts DESC LIMIT ?
            """,
            (mode, limit),
        )
        for row in closed:
            row["net_pnl"] = float(row.get("realized_pnl") or 0)
            row["net_pnl_kind"] = "realized"

        # Per-market fill totals (helpful when a hold is fully sold across several sells).
        fill_stats = bot.store.query(
            """
            SELECT market_id,
                   COALESCE(SUM(CASE WHEN kind = 'buy' THEN filled_amount ELSE 0 END), 0) AS bought,
                   COALESCE(SUM(CASE WHEN kind = 'sell' THEN filled_amount ELSE 0 END), 0) AS sold,
                   COUNT(*) AS n_fills
            FROM orders
            WHERE mode = ? AND status IN ('filled', 'partial') AND filled_amount > 0
            GROUP BY market_id
            """,
            (mode,),
        )
        by_market = {r["market_id"]: r for r in fill_stats}
        for row in closed:
            stats = by_market.get(row["market_id"]) or {}
            row["bought"] = float(stats.get("bought") or 0)
            row["sold"] = float(stats.get("sold") or 0)
            row["n_fills"] = int(stats.get("n_fills") or 0)
        for row in open_holds:
            stats = by_market.get(row["market_id"]) or {}
            row["bought"] = float(stats.get("bought") or 0)
            row["sold"] = float(stats.get("sold") or 0)
            row["n_fills"] = int(stats.get("n_fills") or 0)

        realized_total = sum(float(r.get("net_pnl") or 0) for r in closed)
        unrealized_total = sum(float(r.get("net_pnl") or 0) for r in open_holds)
        return {
            "mode": mode,
            "fills": fills,
            "open_holds": open_holds,
            "closed_trades": closed,
            "totals": {
                "n_fills": len(fills),
                "n_open": len(open_holds),
                "n_closed": len(closed),
                "realized_pnl": realized_total,
                "unrealized_pnl": unrealized_total,
                "net_pnl": realized_total + unrealized_total,
            },
        }

    @app.get("/api/markets", dependencies=reader)
    async def markets(limit: int = Query(100, ge=1, le=500), eligible: bool = True) -> dict[str, Any]:
        rows = bot.store.query(
            """
            SELECT m.id, m.question, m.url, m.category, m.cluster_id, m.prob, m.total_liquidity, m.volume, m.volume_24h, m.unique_bettors, m.close_time,
                   m.eligible, m.ineligible_reason, m.discovery_score, m.flags, m.price_ts,
                   (SELECT e.prob FROM estimates e WHERE e.market_id = m.id ORDER BY e.ts DESC, e.id DESC LIMIT 1) AS est_prob,
                   (SELECT e.research_tier FROM estimates e WHERE e.market_id = m.id ORDER BY e.ts DESC, e.id DESC LIMIT 1) AS research_tier
            FROM markets m WHERE m.is_resolved = 0 AND m.eligible = ? ORDER BY m.discovery_score DESC LIMIT ?
            """,
            (1 if eligible else 0, limit),
        )
        _decode(rows, "flags")
        counts = bot.store.one("SELECT COUNT(*) AS tracked, COALESCE(SUM(eligible), 0) AS eligible FROM markets WHERE is_resolved = 0") or {}
        reasons = bot.store.query("SELECT ineligible_reason AS reason, COUNT(*) AS n FROM markets WHERE is_resolved = 0 AND eligible = 0 GROUP BY ineligible_reason ORDER BY n DESC LIMIT 12")
        return {"markets": rows, "counts": counts, "ineligible_reasons": reasons}

    @app.get("/api/research/{market_id}", dependencies=reader)
    async def research(market_id: str) -> dict[str, Any]:
        market = bot.discovery.get_market(market_id)
        if not market:
            raise HTTPException(status_code=404, detail="Unknown market.")
        for key in ("group_slugs", "flags"):
            market[key] = loads(market.get(key), [])
        estimates = _decode(bot.store.query("SELECT * FROM estimates WHERE market_id = ? ORDER BY ts DESC, id DESC LIMIT 20", (market_id,)), "components", "drivers", "assumptions")
        history = bot.store.query("SELECT ts, prob FROM market_snapshots WHERE market_id = ? ORDER BY ts DESC LIMIT 500", (market_id,))[::-1]
        return {
            "market": market, "research": bot.research.history(market_id, 10), "estimates": estimates, "price_history": history,
            "orders": bot.store.query("SELECT id, mode, side, kind, status, filled_amount, filled_shares, avg_price, created_ts FROM orders WHERE market_id = ? ORDER BY created_ts DESC LIMIT 50", (market_id,)),
            "resolution": (_decode(bot.store.query("SELECT * FROM resolutions WHERE market_id = ?", (market_id,)), "review") or [None])[0],
        }

    @app.get("/api/research", dependencies=reader)
    async def research_recent(limit: int = Query(60, ge=1, le=300)) -> dict[str, Any]:
        rows = bot.store.query(
            """
            SELECT r.id, r.market_id, r.ts, r.tier, r.model, r.market_prob, r.prob, r.prob_low, r.prob_high, r.evidence_quality, r.injection_suspected,
                   r.summary, r.cost_usd, r.status, r.error, m.question, m.url, m.prob AS current_prob
            FROM research r LEFT JOIN markets m ON m.id = r.market_id ORDER BY r.ts DESC LIMIT ?
            """,
            (limit,),
        )
        return {"research": rows}

    @app.get("/api/performance", dependencies=reader)
    async def performance() -> dict[str, Any]:
        mode = bot.mode()
        usage = bot.store.query(
            """
            SELECT CAST(ts / 86400 AS INTEGER) * 86400 AS day, COUNT(*) AS calls, SUM(cost_usd) AS usd, SUM(tokens_in) AS tokens_in, SUM(tokens_out) AS tokens_out,
                   SUM(CASE WHEN ok = 0 THEN 1 ELSE 0 END) AS failed
            FROM llm_usage GROUP BY day ORDER BY day DESC LIMIT 30
            """
        )
        execution = bot.store.one(
            """
            SELECT COUNT(*) AS n, AVG(avg_price - expected_avg_price) AS avg_slippage, SUM(filled_amount) AS filled,
                   SUM(CASE WHEN status = 'partial' THEN 1 ELSE 0 END) AS partial, SUM(fees) AS fees
            FROM orders WHERE mode = ? AND kind = 'buy' AND filled_amount > 0 AND expected_avg_price IS NOT NULL
            """,
            (mode,),
        )
        return {
            "mode": mode, "trading": bot.learning.trading_report(mode), "forecast": bot.learning.forecast_report(),
            "llm_usage": usage, "llm_total_usd": bot.store.scalar("SELECT COALESCE(SUM(cost_usd), 0) FROM llm_usage", (), 0.0), "execution": execution,
            "resolutions": _decode(
                bot.store.query(
                    "SELECT x.market_id, x.resolution, x.outcome, x.recorded_ts, x.review, m.question, m.url FROM resolutions x LEFT JOIN markets m ON m.id = x.market_id ORDER BY x.recorded_ts DESC LIMIT 100"
                ),
                "review",
            ),
        }

    @app.get("/api/risk", dependencies=reader)
    async def risk() -> dict[str, Any]:
        state = await portfolio()
        return stress_report(state, sims=10_000)

    @app.get("/api/config", dependencies=reader)
    async def get_config() -> dict[str, Any]:
        return {"config": bot.config.public_dict(), "editable": _field_meta(bot.config), "overrides": bot.store.kv_get("config.overrides", {})}

    @app.get("/api/models", dependencies=reader)
    async def models() -> dict[str, Any]:
        version, params = bot.estimation.ensemble_params()
        return {"models": bot.estimation.registry.list(), "active_ensemble": {"version": version, "params": params}}

    @app.get("/api/events", dependencies=reader)
    async def events(limit: int = Query(200, ge=1, le=2000), level: str | None = None) -> dict[str, Any]:
        if level:
            rows = bot.store.query("SELECT * FROM events WHERE level = ? ORDER BY id DESC LIMIT ?", (level, limit))
        else:
            rows = bot.store.query("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,))
        return {"events": _decode(rows, "data")}

    @app.get("/api/audit", dependencies=reader)
    async def audit(limit: int = Query(200, ge=1, le=5000)) -> dict[str, Any]:
        return {"audit": _decode(bot.store.query("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)), "details")}

    @app.get("/api/backtest", dependencies=reader)
    async def backtest() -> dict[str, Any]:
        path = config.data_dir / "backtests" / "study.json"
        if not path.exists():
            return {"available": False}
        try:
            study = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"available": False}
        for row in study.get("strategies", []):
            for period in ("selection", "confirmation"):
                (row.get(period) or {}).pop("equity_curve", None)
        return {"available": True, "study": study}

    # ---- actions (all need the token) -------------------------------------
    @app.post("/api/opportunities/{opportunity_id}/approve", dependencies=writer)
    async def approve(opportunity_id: int) -> dict[str, Any]:
        result = await bot.approve(opportunity_id, ACTOR)
        invalidate()
        return {"executed": result.executed, "status": result.status, "reason": result.reason, "filled_amount": result.filled_amount, "filled_shares": result.filled_shares, "avg_price": result.avg_price, "order_id": result.order_id}

    @app.post("/api/opportunities/{opportunity_id}/reject", dependencies=writer)
    async def reject(opportunity_id: int) -> dict[str, Any]:
        return {"declined": bot.reject(opportunity_id, ACTOR)}

    @app.post("/api/kill", dependencies=writer)
    async def kill(body: Reason) -> dict[str, Any]:
        bot.risk.engage_kill_switch(body.reason or "engaged from the dashboard", ACTOR)
        return bot.risk.kill_switch()

    @app.post("/api/kill/release", dependencies=writer)
    async def kill_release() -> dict[str, Any]:
        bot.risk.release_kill_switch(ACTOR)
        return bot.risk.kill_switch()

    @app.post("/api/pause", dependencies=writer)
    async def pause(body: Reason) -> dict[str, Any]:
        bot.risk.set_pause(True, body.reason or "paused from the dashboard", ACTOR)
        return bot.risk.pause()

    @app.post("/api/pause/release", dependencies=writer)
    async def pause_release() -> dict[str, Any]:
        bot.risk.set_pause(False, "resumed from the dashboard", ACTOR)
        return bot.risk.pause()

    @app.post("/api/risk/reset-peak", dependencies=writer)
    async def reset_peak() -> dict[str, Any]:
        bot.portfolio.reset_peak(bot.mode(), ACTOR)
        invalidate()
        return {"ok": True}

    @app.post("/api/mode", dependencies=writer)
    async def set_mode(body: ModeChange) -> dict[str, Any]:
        try:
            bot.set_mode(body.mode, ACTOR, body.confirmation)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        invalidate()
        return {"mode": bot.mode()}

    @app.put("/api/config", dependencies=writer)
    async def put_config(body: ConfigChange) -> dict[str, Any]:
        try:
            bot.update_config(body.changes, ACTOR)
        except ValueError as exc:  # includes pydantic's ValidationError: unknown field, wrong type, or past a hard bound
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"config": bot.config.public_dict()}

    @app.post("/api/config/reset", dependencies=writer)
    async def reset_config() -> dict[str, Any]:
        bot.reset_config(ACTOR)
        return {"config": bot.config.public_dict()}

    @app.post("/api/cycle", dependencies=writer)
    async def run_cycle() -> dict[str, Any]:
        if bot._lock.locked():
            return {"started": False, "reason": "a cycle is already running"}
        task = asyncio.create_task(bot.run_cycle())
        background.add(task)
        task.add_done_callback(lambda t: (background.discard(t), invalidate(), t.exception() if not t.cancelled() else None))
        return {"started": True}

    @app.post("/api/models/propose", dependencies=writer)
    async def propose() -> dict[str, Any]:
        return bot.learning.propose_ensemble_weights(ACTOR)

    @app.post("/api/models/{version}/activate", dependencies=writer)
    async def activate(version: str) -> dict[str, Any]:
        try:
            bot.estimation.registry.activate(version, ACTOR)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"active": version}

    @app.post("/api/models/{kind}/rollback", dependencies=writer)
    async def rollback(kind: Literal["ensemble", "stat"]) -> dict[str, Any]:
        return {"restored": bot.estimation.registry.rollback(kind, ACTOR)}

    @app.post("/api/models/{kind}/deactivate", dependencies=writer)
    async def deactivate(kind: Literal["ensemble", "stat"]) -> dict[str, Any]:
        bot.estimation.registry.deactivate(kind, ACTOR)
        return {"ok": True}

    # ---- dashboard ---------------------------------------------------------
    @app.get("/", include_in_schema=False)
    async def index() -> Response:
        page = STATIC_DIR / "index.html"
        if not page.exists():
            return CleanJSONResponse({"detail": "Dashboard files are missing; the API is available under /api."}, status_code=404)
        return FileResponse(page)

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.exception_handler(ManifoldAPIError)
    async def _manifold_error(_: Request, exc: ManifoldAPIError) -> Response:
        return CleanJSONResponse({"detail": f"Manifold API error: {exc}"}, status_code=502)

    return app
