"""The orchestrator: wires the components together and runs the trading cycle.

One cycle:

1. Load the portfolio (and, in live mode, reconcile it against Manifold).
2. Evaluate global halts and the kill switch.
3. Scan markets; refresh eligibility, clusters and anomaly flags.
4. Manage held positions: refresh research where stale, re-estimate, propose exits.
5. Research the best candidates within the LLM budget (cheap screen, then deep).
6. Estimate, size, rank; pass each proposal through the risk manager.
7. Execute (auto mode) or queue for approval (manual mode).
8. Snapshot the portfolio and record what happened.

All state lives in SQLite, so a restart resumes from where the last cycle ended:
positions, pending approvals, cooldowns, the kill switch and unresolved orders are
all read back from disk, and unresolved live orders are reconciled before anything
new is sent.
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import replace
from typing import Any

import httpx

from .config import RUNTIME_EDITABLE, AppConfig
from .data.engine import DataSignalEngine
from .data.models import DataSignal
from .db.store import Store, loads
from .data.sports_match import is_moneyline_compatible
from .discovery.categorize import content_tokens
from .discovery.engine import DiscoveryEngine
from .estimation.ensemble import Estimate, EstimationEngine
from .estimation.features import PriceHistory
from .execution.engine import LIVE_CONFIRM_KEY, ExecutionEngine, OrderResult
from .instance import BUSY_MESSAGE, InstanceLock
from .learning.feedback import apply_trading_feedback
from .learning.performance import LearningEngine
from .manifold.client import ManifoldAPIError, ManifoldClient
from .portfolio.manager import PortfolioManager, trading_mode
from .portfolio.state import PortfolioState
from .research.engine import ResearchEngine
from .research.llm import LLMGateway, LLMProvider, build_provider
from .research.sources import SourceFetcher
from .risk.manager import CycleBudget, OrderIntent, RiskManager
from .strategy.signals import Signal, evaluate_entry, evaluate_exit, rank_signals

log = logging.getLogger(__name__)

LIVE_CONFIRM_PHRASE = "ENABLE LIVE TRADING"
OVERRIDES_KEY = "config.overrides"


class Bot:
    def __init__(
        self,
        config: AppConfig,
        store: Store | None = None,
        *,
        manifold_transport: httpx.AsyncBaseTransport | None = None,
        source_transport: httpx.AsyncBaseTransport | None = None,
        data_transport: httpx.AsyncBaseTransport | None = None,
        llm_provider: LLMProvider | None = None,
    ):
        self.base_config = config
        self.store = store or Store(config.db_path)
        self.config = self._with_stored_overrides(config)
        key = config.manifold_api_key.get_secret_value() if config.manifold_api_key else None
        # The shared client is read-only by construction. A write-enabled client exists
        # only inside the execution engine, and only once live trading is authorised.
        self.client = ManifoldClient(
            key, base_url=config.manifold.base_url, allow_writes=False, requests_per_minute=config.manifold.requests_per_minute,
            timeout=config.manifold.timeout_seconds, transport=manifold_transport,
        )
        self._manifold_transport = manifold_transport
        self.discovery = DiscoveryEngine(self.store, self.client, self.config)
        self.portfolio = PortfolioManager(self.store, self.config, self.client)
        self.risk = RiskManager(self.store, self.config)
        self.gateway = LLMGateway(self.store, self.config, llm_provider or build_provider(config))
        self.fetcher = SourceFetcher(transport=source_transport)
        self.research = ResearchEngine(self.store, self.config, self.client, self.gateway, self.fetcher)
        self.data_signals = DataSignalEngine(self.store, self.config, transport=data_transport or source_transport)
        self.estimation = EstimationEngine(self.store, self.config)
        self.execution = ExecutionEngine(
            self.store, self.config, self.client, self.discovery, self.portfolio, self.risk,
            live_client_factory=self._live_client if manifold_transport is not None else None,
        )
        self.learning = LearningEngine(self.store, self.discovery, self.portfolio)
        # Taken the first time this process is about to change the ledger, held until close().
        self.instance = InstanceLock(self.store.path)
        self._lock = asyncio.Lock()
        self._stop = asyncio.Event()
        self._components = (self.discovery, self.portfolio, self.risk, self.gateway, self.research, self.data_signals, self.estimation, self.execution)

    def _live_client(self) -> ManifoldClient:
        return ManifoldClient(
            self.base_config.manifold_api_key.get_secret_value() if self.base_config.manifold_api_key else None,
            base_url=self.base_config.manifold.base_url, allow_writes=True, transport=self._manifold_transport,
        )

    # ---- configuration -----------------------------------------------------
    def _with_stored_overrides(self, config: AppConfig) -> AppConfig:
        overrides = self.store.kv_get(OVERRIDES_KEY, {})
        if not overrides:
            return config
        try:
            return config.with_overrides(overrides)
        except ValueError as exc:
            # A stored override that no longer validates is dropped rather than half-applied.
            log.error("stored config overrides are invalid and were ignored: %s", exc)
            self.store.event("error", "config", f"stored overrides ignored: {exc}")
            return config

    def update_config(self, changes: dict[str, dict[str, Any]], actor: str) -> AppConfig:
        """Apply validated runtime changes. Raises ValueError on anything out of bounds."""
        stored = self.store.kv_get(OVERRIDES_KEY, {})
        merged = {section: {**stored.get(section, {}), **values} for section, values in changes.items()}
        merged = {**stored, **merged}
        new_config = self.base_config.with_overrides(merged)  # validates sections, fields and hard bounds
        before = {s: getattr(self.config, s).model_dump() for s in changes}
        self.store.kv_set(OVERRIDES_KEY, merged)
        self.config = new_config
        for component in self._components:
            component.config = new_config
        diff = {
            f"{section}.{field}": {"from": before[section].get(field), "to": value}
            for section, values in changes.items() for field, value in values.items() if before[section].get(field) != value
        }
        self.store.audit(actor, "config.changed", changes=diff)
        return new_config

    def reset_config(self, actor: str) -> AppConfig:
        self.store.kv_set(OVERRIDES_KEY, {})
        self.config = self.base_config
        for component in self._components:
            component.config = self.base_config
        self.store.audit(actor, "config.reset")
        return self.config

    # ---- mode --------------------------------------------------------------
    def mode(self) -> str:
        return trading_mode(self.store)

    def set_mode(self, mode: str, actor: str, confirmation: str = "") -> None:
        """Switch ledgers. Going live needs the environment arm phrase *and* a typed confirmation."""
        if mode == "paper":
            self.store.kv_set("trading.mode", "paper")
            self.store.kv_set(LIVE_CONFIRM_KEY, {"confirmed": False})
            self.store.audit(actor, "mode.changed", mode="paper")
            return
        if mode != "live":
            raise ValueError("mode must be 'paper' or 'live'")
        if not self.config.live_is_armed:
            raise PermissionError("Live trading is not armed. Set MANABOT_LIVE_ARMED in the environment and restart.")
        if self.config.manifold_api_key is None:
            raise PermissionError("No Manifold API key is configured.")
        if confirmation.strip() != LIVE_CONFIRM_PHRASE:
            raise PermissionError(f"Type the confirmation phrase exactly: {LIVE_CONFIRM_PHRASE}")
        self.store.kv_set(LIVE_CONFIRM_KEY, {"confirmed": True, "ts": time.time(), "actor": actor})
        self.store.kv_set("trading.mode", "live")
        self.store.audit(actor, "mode.changed", mode="live")
        self.store.event("warning", "bot", "LIVE TRADING ENABLED", actor=actor)

    def _enforce_mode(self) -> str:
        """Fall back to paper if the stored mode is live but live is no longer authorised."""
        mode = self.mode()
        if mode == "live":
            ok, why = self.execution.live_authorized()
            if not ok:
                self.store.kv_set("trading.mode", "paper")
                self.store.audit("system", "mode.changed", mode="paper", reason=why)
                self.store.event("warning", "bot", f"reverted to paper trading: {why}")
                return "paper"
        return mode

    # ---- helpers -----------------------------------------------------------
    async def _history(self, market_id: str) -> PriceHistory | None:
        """Recent bet history for the statistical model (only fetched when one is active)."""
        if self.estimation.stat_model() is None:
            return None
        try:
            bets = await self.client.get_bets_raw(contractId=market_id, limit=1000)
        except ManifoldAPIError:
            return None
        rows, users = [], {}
        for b in bets:
            pb, pa, t = b.get("probBefore"), b.get("probAfter"), b.get("createdTime")
            if b.get("isRedemption") or b.get("answerId") or not isinstance(pb, (int, float)) or not isinstance(pa, (int, float)) or not t:
                continue
            rows.append([t / 1000, float(pb), float(pa), float(b.get("amount") or 0), users.setdefault(str(b.get("userId", "")), len(users))])
        return PriceHistory.from_rows(rows) if rows else None

    async def _estimate(
        self,
        market: dict[str, Any],
        research: dict[str, Any] | None,
        data_signal: DataSignal | dict[str, Any] | None = None,
    ) -> Estimate:
        return self.estimation.estimate(market, research, await self._history(market["id"]), data_signal)

    def _record(self, cycle_id: str, mode: str, market: dict[str, Any], estimate: Estimate, *, signal: Signal | None, status: str, reason: str = "", approved: float = 0.0, expires: float | None = None) -> int:
        side = signal.side if signal else ("YES" if estimate.prob >= estimate.market_prob else "NO")
        data = estimate.components.get("data") or {}
        return self.store.insert(
            "opportunities",
            {
                "cycle_id": cycle_id, "ts": time.time(), "mode": mode, "market_id": market["id"],
                "strategy": signal.strategy if signal else "", "side": side, "kind": signal.kind if signal else "buy",
                "market_prob": estimate.market_prob, "est_prob": estimate.prob, "sigma": estimate.sigma,
                "edge": signal.edge if signal else abs(estimate.prob - estimate.market_prob),
                "ev_per_mana": signal.ev_per_mana if signal else 0.0, "ev_conservative": signal.ev_conservative if signal else 0.0,
                "kelly_fraction": signal.kelly_fraction if signal else 0.0, "proposed_amount": signal.amount if signal else 0.0,
                "approved_amount": approved, "score": signal.score if signal else 0.0, "status": status, "reason": reason[:500],
                "details": {
                    "signal": signal.to_dict() if signal else None,
                    "research_tier": estimate.research_tier,
                    "data_source": data.get("source"),
                    "data_match": data.get("match_score"),
                    "data_prob": data.get("prob"),
                },
                "estimate_id": estimate.id, "expires_ts": expires,
            },
        )

    def _approval_mode(self, mode: str) -> str:
        return self.config.execution.approval_mode_live if mode == "live" else self.config.execution.approval_mode_paper

    # ---- the cycle ---------------------------------------------------------
    async def run_cycle(self) -> dict[str, Any]:
        async with self._lock:
            return await self._run_cycle()

    async def _run_cycle(self) -> dict[str, Any]:
        started = time.time()
        cycle_id = f"{time.strftime('%Y%m%d-%H%M%S', time.gmtime(started))}-{uuid.uuid4().hex[:6]}"
        mode = self._enforce_mode()
        summary: dict[str, Any] = {
            "cycle_id": cycle_id, "mode": mode, "started_ts": started,
            "data_signals": 0, "researched": 0, "signals": 0, "executed": 0, "queued": 0, "blocked": 0, "exits": 0,
        }
        if not self.instance.acquire():
            # Not recorded as this database's last cycle: that belongs to the process doing the trading.
            log.warning("cycle skipped: %s", BUSY_MESSAGE)
            return {**summary, "error": BUSY_MESSAGE, "seconds": 0.0}
        self._expire_approvals()

        try:
            if mode == "live":
                summary["reconciled"] = await self.execution.reconcile_orders()
            state = await self.portfolio.load(mode)
        except (ManifoldAPIError, httpx.HTTPError, ValueError) as exc:
            summary["error"] = f"portfolio load failed: {exc}"
            self.store.event("error", "bot", summary["error"])
            return self._finish(summary)

        halts = self.risk.halts(state, api_failures=self.client.consecutive_failures)
        kill = self.risk.kill_switch().get("active", False)
        summary["halts"], summary["kill_switch"] = halts, kill

        if self.discovery.own_user_id is None:
            self.discovery.own_user_id = self.portfolio.user_id or (await self._try_user())
        try:
            scan = await self.discovery.scan(held_market_ids=[p.market_id for p in state.positions])
            summary["scan"] = {"fetched": scan.fetched, "eligible": scan.eligible, "flagged": scan.flagged, "new": scan.new}
        except (ManifoldAPIError, httpx.HTTPError) as exc:
            summary["error"] = f"scan failed: {exc}"
            self.store.event("error", "bot", summary["error"])
            return self._finish(summary)

        if kill:
            self.portfolio.snapshot(state)
            return self._finish(summary)

        budget = CycleBudget()
        auto = self._approval_mode(mode) == "auto"

        # -- held positions: refresh data signals, propose exits
        for position in state.bot_positions:
            market = await self.discovery.hydrate(position.market_id)
            if not market or market["is_resolved"]:
                continue
            data_signal = self.data_signals.latest(position.market_id)
            if self.data_signals.enabled and not self.data_signals.is_current(data_signal):
                data_signal = await self.data_signals.signal_for(market) or data_signal
                if data_signal:
                    summary["data_signals"] += 1
            research = self.research.latest(position.market_id) if self.research.available else None
            if self.research.available and not self.research.is_current(research, market["prob"]):
                research = await self.research.research(market, max(1, (research or {}).get("tier", 1))) or research
                summary["researched"] += 1
            estimate = await self._estimate(market, research, data_signal)
            exit_signal = evaluate_exit(position, market, estimate, self.config, own_user_id=self.portfolio.user_id)
            if exit_signal is None:
                continue
            summary["exits"] += 1
            await self._act(exit_signal, market, estimate, state, cycle_id, budget, auto, summary)

        # -- new entries
        if halts:
            self.portfolio.snapshot(state)
            return self._finish(summary)

        held = {p.market_id for p in state.positions}
        pending = {r["market_id"] for r in self.store.query("SELECT market_id FROM opportunities WHERE mode = ? AND status = 'pending_approval'", (mode,))}
        queue = [m for m in self.discovery.research_queue(limit=80) if m["id"] not in held and m["id"] not in pending]

        # Primary path: external data signals (Polymarket, Kalshi, prices, sportsbooks).
        evaluated: list[tuple[dict[str, Any], dict[str, Any] | None, DataSignal | dict[str, Any] | None]] = []
        lookup_budget = self.config.data.max_lookups_per_cycle if self.data_signals.enabled else 0
        for market in queue:
            data_signal: DataSignal | dict[str, Any] | None = self.data_signals.latest(market["id"])
            if self.data_signals.is_current(data_signal):
                evaluated.append((market, None, data_signal))
            elif lookup_budget > 0:
                lookup_budget -= 1
                data_signal = await self.data_signals.signal_for(market)
                if data_signal:
                    summary["data_signals"] += 1
                    evaluated.append((market, None, data_signal))
                elif not self.config.strategy.require_data_signal:
                    evaluated.append((market, None, None))
            elif not self.config.strategy.require_data_signal and len(evaluated) < 30:
                evaluated.append((market, None, None))

        # Optional LLM research on top of data signals (off by default).
        cfg = self.config.research
        if self.research.available and cfg.screen_per_cycle > 0:
            screens_left = cfg.screen_per_cycle
            refreshed: list[tuple[dict[str, Any], dict[str, Any] | None, DataSignal | dict[str, Any] | None]] = []
            for market, research, data_signal in evaluated:
                research = self.research.latest(market["id"])
                if self.research.is_current(research, market["prob"]):
                    refreshed.append((market, research, data_signal))
                elif screens_left > 0:
                    screens_left -= 1
                    research = await self.research.research(market, 1)
                    summary["researched"] += 1
                    refreshed.append((market, research, data_signal))
                else:
                    refreshed.append((market, None, data_signal))
            evaluated = refreshed
            if cfg.deep_per_cycle > 0:
                disagreements = sorted(
                    (
                        (abs(r["prob"] - m["prob"]), m, r, d)
                        for m, r, d in evaluated
                        if r and r["tier"] < 2 and r["prob"] is not None and not r["injection_suspected"]
                    ),
                    key=lambda x: -x[0],
                )
                for gap, market, _, data_signal in disagreements[: cfg.deep_per_cycle]:
                    if gap < cfg.deep_min_screen_edge:
                        break
                    deep = await self.research.research(market, 2)
                    summary["researched"] += 1
                    if deep:
                        evaluated = [(m, deep if m["id"] == market["id"] else r, d) for m, r, d in evaluated]

        signals: list[tuple[Signal, dict[str, Any], Estimate]] = []
        for market, research, data_signal in evaluated:
            if data_signal is not None:
                hydrated = await self.discovery.hydrate(market["id"])
                if hydrated:
                    market = hydrated
            estimate = await self._estimate(market, research, data_signal)
            book = await self.execution._book(market["id"]) if data_signal is not None else ()
            signal, reason = evaluate_entry(
                market, estimate, state, self.config, book=book, own_user_id=self.portfolio.user_id,
            )
            if signal is None:
                if data_signal is not None or research is not None or reason not in ("needs_data_signal", "needs_research"):
                    self._record(cycle_id, mode, market, estimate, signal=None, status="rejected", reason=reason)
                continue
            signals.append((signal, market, estimate))
        summary["signals"] = len(signals)

        by_market = {s.market_id: (s, m, e) for s, m, e in signals}
        for signal in rank_signals([s for s, _, _ in signals], state, self.config):
            _, market, estimate = by_market[signal.market_id]
            await self._act(signal, market, estimate, state, cycle_id, budget, auto, summary)

        try:
            state = await self.portfolio.load(mode)
        except (ManifoldAPIError, httpx.HTTPError, ValueError):
            pass
        self.portfolio.snapshot(state)
        summary["net_worth"] = round(state.net_worth, 2)
        return self._finish(summary)

    async def _try_user(self) -> str | None:
        try:
            return await self.portfolio.ensure_user()
        except (ManifoldAPIError, httpx.HTTPError):
            return None

    async def _act(self, signal: Signal, market: dict[str, Any], estimate: Estimate, state: PortfolioState, cycle_id: str, budget: CycleBudget, auto: bool, summary: dict[str, Any]) -> None:
        """Risk-check a proposal, then execute it or queue it for approval."""
        mode = state.mode
        # Always re-hydrate before risk so price_ts is fresh (queue rows can be minutes old).
        fresh = await self.discovery.hydrate(signal.market_id)
        if fresh:
            market = fresh
        intent = OrderIntent(
            market_id=signal.market_id, side=signal.side, kind=signal.kind, amount=signal.amount, shares=signal.shares,
            strategy=signal.strategy, category=signal.category, cluster_id=signal.cluster_id,
        )
        decision = self.risk.check(intent, state, market, budget=budget, api_failures=self.client.consecutive_failures)
        if not decision.allowed and "old" in (decision.reason or "") and "price" in (decision.reason or ""):
            # One retry after a failed/empty hydrate left a stale price_ts.
            retry = await self.discovery.hydrate(signal.market_id)
            if retry:
                market = retry
                decision = self.risk.check(intent, state, market, budget=budget, api_failures=self.client.consecutive_failures)
        if not decision.allowed:
            summary["blocked"] += 1
            self._record(cycle_id, mode, market, estimate, signal=signal, status="blocked", reason=f"risk: {decision.reason}")
            return
        if not auto:
            expires = time.time() + self.config.execution.approval_expiry_minutes * 60
            self._record(cycle_id, mode, market, estimate, signal=signal, status="pending_approval", reason=decision.reason, approved=decision.amount, expires=expires)
            # Reserve the room so later proposals in this cycle are sized as if this one were taken.
            if signal.kind == "buy":
                budget.commit(intent, decision.amount, state.position(signal.market_id) is None)
            summary["queued"] += 1
            return
        opp_id = self._record(cycle_id, mode, market, estimate, signal=signal, status="executing", reason=decision.reason, approved=decision.amount)
        result = await self.execution.execute(signal, state, cycle_id=cycle_id, budget=budget, opportunity_id=opp_id, max_amount=decision.amount)
        self._close_opportunity(opp_id, result)
        summary["executed" if result.executed else "blocked"] += 1

    def _close_opportunity(self, opp_id: int, result: OrderResult) -> None:
        status = "executed" if result.executed else ("failed" if result.status in ("rejected", "unknown", "unfilled") else "blocked")
        self.store.update("opportunities", {"id": opp_id}, {"status": status, "reason": result.reason[:500] if result.reason else result.status})

    def _expire_approvals(self) -> None:
        self.store.execute("UPDATE opportunities SET status = 'expired' WHERE status = 'pending_approval' AND expires_ts IS NOT NULL AND expires_ts < ?", (time.time(),))
        # 'executing' rows left behind by a crash: the order table is the source of truth for what happened.
        self.store.execute("UPDATE opportunities SET status = 'interrupted' WHERE status = 'executing' AND ts < ?", (time.time() - 300,))

    def _finish(self, summary: dict[str, Any]) -> dict[str, Any]:
        summary["seconds"] = round(time.time() - summary["started_ts"], 1)
        summary["llm_spend_today"] = self.gateway.spend_today()
        self.store.kv_set("bot.last_cycle", summary)
        level = "error" if summary.get("error") else "info"
        self.store.event(level, "bot", f"cycle {summary['cycle_id']} finished", **{k: v for k, v in summary.items() if k not in ("cycle_id", "started_ts")})
        log.info(
            "cycle %s [%s]: data=%s researched=%s signals=%s executed=%s queued=%s blocked=%s exits=%s (%.1fs)%s",
            summary["cycle_id"], summary["mode"], summary.get("data_signals", 0), summary["researched"], summary["signals"],
            summary["executed"], summary["queued"], summary["blocked"], summary["exits"], summary["seconds"],
            f" ERROR: {summary['error']}" if summary.get("error") else "",
        )
        return summary

    # ---- approvals ---------------------------------------------------------
    async def approve(self, opportunity_id: int, actor: str) -> OrderResult:
        async with self._lock:
            if not self.instance.acquire():
                return OrderResult(status="blocked", reason=BUSY_MESSAGE)
            row = self.store.one("SELECT * FROM opportunities WHERE id = ?", (opportunity_id,))
            if not row or row["status"] != "pending_approval":
                return OrderResult(status="rejected", reason="opportunity is not awaiting approval")
            if row["expires_ts"] and row["expires_ts"] < time.time():
                self.store.update("opportunities", {"id": opportunity_id}, {"status": "expired"})
                return OrderResult(status="rejected", reason="approval window has expired")
            mode = self._enforce_mode()
            if row["mode"] != mode:
                return OrderResult(status="rejected", reason=f"opportunity was proposed in {row['mode']} mode; the bot is now in {mode} mode")
            payload = (loads(row["details"], {}) or {}).get("signal")
            if not payload:
                return OrderResult(status="rejected", reason="opportunity has no stored signal")
            signal = Signal(**payload)
            self.store.audit(actor, "opportunity.approved", opportunity_id=opportunity_id, market_id=row["market_id"], amount=row["approved_amount"])
            self.store.update("opportunities", {"id": opportunity_id}, {"status": "executing"})
            try:
                state = await self.portfolio.load(mode)
                result = await self.execution.execute(
                    signal, state, cycle_id=f"approval-{opportunity_id}", opportunity_id=opportunity_id, actor=actor,
                    max_amount=row["approved_amount"] if signal.kind == "buy" else None,
                )
            except (ManifoldAPIError, httpx.HTTPError) as exc:
                result = OrderResult(status="blocked", reason=f"could not load portfolio: {exc}")
            self._close_opportunity(opportunity_id, result)
            return result

    def reject(self, opportunity_id: int, actor: str) -> bool:
        changed = self.store.execute("UPDATE opportunities SET status = 'declined' WHERE id = ? AND status = 'pending_approval'", (opportunity_id,)).rowcount
        if changed:
            self.store.audit(actor, "opportunity.declined", opportunity_id=opportunity_id)
        return bool(changed)

    # ---- background loops --------------------------------------------------
    async def refresh_prices(self) -> None:
        ids = [r["market_id"] for r in self.store.query("SELECT DISTINCT market_id FROM positions WHERE status = 'open'")]
        ids += [r["market_id"] for r in self.store.query("SELECT DISTINCT market_id FROM opportunities WHERE status = 'pending_approval'")]
        if ids:
            await self.discovery.refresh_prices(list(dict.fromkeys(ids)))

    async def refresh_live_winprob(self) -> dict[str, Any]:
        """Fast path: refresh ESPN winprob for tracked games, then trade those that moved."""
        if not self.data_signals.live_games_active or not self.config.data.use_espn_live:
            return {"skipped": "off"}
        try:
            summary = await self.data_signals.refresh_tracked_winprobs()
        except Exception as exc:
            log.warning("live winprob refresh failed: %s", exc)
            return {"error": str(exc)}
        trade_ids = list(summary.get("trade_market_ids") or [])
        if summary.get("signals_updated") or trade_ids:
            self.store.kv_set("bot.last_live_winprob", summary)
        if trade_ids and self.config.data.live_games_trade:
            traded = await self.trade_tracked_live(trade_ids)
            summary["trade"] = traded
        return summary

    async def trade_tracked_live(self, market_ids: list[str]) -> dict[str, Any]:
        """Trade already-matched live markets (no Manifold re-search)."""
        async with self._lock:
            if not self.instance.acquire():
                return {"error": BUSY_MESSAGE}
            return await self._trade_tracked_live(market_ids)

    async def _trade_tracked_live(self, market_ids: list[str]) -> dict[str, Any]:
        started = time.time()
        cycle_id = f"livewp-{time.strftime('%Y%m%d-%H%M%S', time.gmtime(started))}-{uuid.uuid4().hex[:6]}"
        summary: dict[str, Any] = {
            "cycle_id": cycle_id, "kind": "live_trade", "started_ts": started,
            "signals": 0, "executed": 0, "queued": 0, "blocked": 0, "exits": 0,
        }
        mode = self._enforce_mode()
        summary["mode"] = mode
        self._expire_approvals()
        try:
            state = await self.portfolio.load(mode)
        except (ManifoldAPIError, httpx.HTTPError, ValueError) as exc:
            return {**summary, "error": f"portfolio load failed: {exc}", "seconds": round(time.time() - started, 1)}
        if self.risk.kill_switch().get("active") or self.risk.halts(state, api_failures=self.client.consecutive_failures):
            return {**summary, "skipped": "halted", "seconds": round(time.time() - started, 1)}

        budget = CycleBudget()
        auto = self._approval_mode(mode) == "auto"
        held = {p.market_id: p for p in state.bot_positions}
        pending = {
            r["market_id"]
            for r in self.store.query("SELECT market_id FROM opportunities WHERE mode = ? AND status = 'pending_approval'", (mode,))
        }
        proposals: list[tuple[Signal, dict[str, Any], Estimate, float]] = []
        for market_id in market_ids:
            data_signal = self.data_signals.latest(market_id)
            if not data_signal or data_signal.get("kind") != "live_sports":
                continue
            hydrated = await self.discovery.hydrate(market_id)
            if not hydrated or hydrated.get("is_resolved"):
                continue
            estimate = await self._estimate(hydrated, None, data_signal)
            yes_prob = float(data_signal["yes_prob"])
            book = await self.execution._book(market_id)
            position = held.get(market_id)
            if position is not None:
                exit_signal = evaluate_exit(
                    position, hydrated, estimate, self.config, book=book, own_user_id=self.portfolio.user_id,
                )
                if exit_signal is not None:
                    summary["exits"] += 1
                    before = summary["executed"]
                    await self._act(exit_signal, hydrated, estimate, state, cycle_id, budget, auto, summary)
                    if summary["executed"] > before:
                        self.data_signals.mark_live_traded(market_id, yes_prob)
                continue
            if market_id in pending:
                continue
            signal, reason = evaluate_entry(
                hydrated, estimate, state, self.config, book=book, own_user_id=self.portfolio.user_id,
            )
            if signal is None:
                self._record(cycle_id, mode, hydrated, estimate, signal=None, status="rejected", reason=reason)
                # Do not mark_live_traded on reject — keep trying as winprob / book updates.
                continue
            signal = replace(signal, strategy="live_sports_edge", details={**(signal.details or {}), "live_games": True})
            proposals.append((signal, hydrated, estimate, yes_prob))

        summary["signals"] = len(proposals)
        by_market = {s.market_id: (s, m, e, yp) for s, m, e, yp in proposals}
        for signal in rank_signals([s for s, _, _, _ in proposals], state, self.config):
            _, market, estimate, yes_prob = by_market[signal.market_id]
            before = summary["executed"]
            await self._act(signal, market, estimate, state, cycle_id, budget, auto, summary)
            if summary["executed"] > before:
                self.data_signals.mark_live_traded(signal.market_id, yes_prob)
        summary["seconds"] = round(time.time() - started, 1)
        return summary

    async def run_live_games(self, *, sync_only: bool = False) -> dict[str, Any]:
        """Discover new live games and bind Manifold markets. Trading happens on the winprob loop."""
        async with self._lock:
            return await self._run_live_games(sync_only=sync_only)

    async def _run_live_games(self, *, sync_only: bool = False) -> dict[str, Any]:
        from .manifold.sports import (
            answer_row_from_game,
            espn_leagues_for_games,
            match_external_to_game,
            schedule_games,
        )

        started = time.time()
        cycle_id = f"live-{time.strftime('%Y%m%d-%H%M%S', time.gmtime(started))}-{uuid.uuid4().hex[:6]}"
        summary: dict[str, Any] = {
            "cycle_id": cycle_id,
            "kind": "live_discover",
            "started_ts": started,
            "events": 0,
            "matched": 0,
            "new_bindings": 0,
            "schedule_games": 0,
            "skipped": "off",
        }
        if not self.data_signals.live_games_active:
            summary["seconds"] = 0.0
            return summary
        summary["skipped"] = None
        if not self.instance.acquire():
            summary["error"] = BUSY_MESSAGE
            summary["seconds"] = 0.0
            return summary

        mode = self._enforce_mode()
        summary["mode"] = mode
        cfg = self.config.data

        # 1) Manifold /sports-schedule — exact ManifoldSports market ids (live drop).
        mf_games: list[dict[str, Any]] = []
        if cfg.use_manifold_sports_schedule:
            try:
                payload = await self.client.sports_schedule(
                    sport="all",
                    days_ahead=cfg.sports_schedule_days_ahead,
                    limit=400,
                    include_related=True,
                )
                mf_games = schedule_games(
                    payload,
                    include_upcoming=True,
                    upcoming_hours=cfg.sports_schedule_upcoming_hours,
                    now=started,
                )
                summary["live_count"] = int(payload.get("liveCount") or 0)
                summary["espn_leagues"] = [f"{s}/{l}" for s, l, _ in espn_leagues_for_games(mf_games)]
            except Exception as exc:
                log.warning("sports-schedule failed: %s", exc)
                self.store.event("warning", "bot", f"sports-schedule failed: {exc}")

        summary["schedule_games"] = len(mf_games)
        # Tip-offs on the Manifold sports board → also pull ESPN pre-game moneylines.
        prev_upcoming = cfg.live_games_include_upcoming
        if mf_games and not prev_upcoming:
            self.config.data.live_games_include_upcoming = True
        try:
            live_books = await self.data_signals.fetch_live_book_markets(schedule_games=mf_games)
        except Exception as exc:
            summary["error"] = f"live odds fetch failed: {exc}"
            self.store.event("error", "bot", summary["error"])
            summary["seconds"] = round(time.time() - started, 1)
            return summary
        finally:
            self.config.data.live_games_include_upcoming = prev_upcoming

        events: dict[str, Any] = {}
        for book in live_books:
            eid = str((book.details or {}).get("event_id") or book.external_id.split(":")[0])
            events.setdefault(eid, book)
        summary["events"] = len(events)

        existing = {str(t.get("event_id")): t for t in self.data_signals.get_live_track() if t.get("event_id")}
        summary["already_tracked"] = len(existing)
        pairs: list[tuple[dict[str, Any], DataSignal]] = []

        # 2) Bind ManifoldSports answers (home/away) to ESPN/Odds events by team names.
        unmatched_schedule = 0
        for game in mf_games:
            matched = match_external_to_game(game, live_books)
            if not matched:
                unmatched_schedule += 1
                continue
            eid = str(matched["event_id"])
            for side, picked in (("home", matched["home"]), ("away", matched["away"])):
                row = answer_row_from_game(game, side, now=started)
                if not row:
                    continue
                # Refresh pools from the parent contract when cheap; schedule probs are enough to start.
                self.discovery.upsert_sports_answer_row(row)
                already = any(
                    str(b.get("market_id")) == str(row["id"])
                    for t in existing.values()
                    for b in (t.get("bindings") or [])
                )
                score = 0.92
                tradeable = bool((picked.details or {}).get("tradeable", True)) and (
                    (picked.details or {}).get("prob_source") != "espn_fixture"
                )
                # Always refresh the API signal for bound games (ESPN/Odds — never LLM).
                signal = None
                if tradeable:
                    prev = self.data_signals.latest(str(row["id"])) if already else None
                    prev_p = float(prev["yes_prob"]) if prev else None
                    signal = self.data_signals.live_signal_for_match(row, picked, match_score=score)
                    signal.details = {
                        **(signal.details or {}),
                        "manifold_contract_id": row.get("parent_contract_id"),
                        "answer_id": row.get("answer_id"),
                        "sports_schedule": True,
                        "sports_status": row.get("sports_status"),
                    }
                    # New binds always trade; re-scans trade when the external API price moved.
                    move = float(cfg.live_games_trade_move)
                    should_trade = (not already) or prev_p is None or abs(float(signal.yes_prob) - prev_p) >= move
                    if should_trade and len(pairs) < cfg.live_games_max_matches:
                        pairs.append((row, signal))
                        summary["signals_refreshed"] = int(summary.get("signals_refreshed") or 0) + 1
                track = existing.setdefault(
                    eid,
                    {
                        "event_id": eid,
                        "sport_path": (picked.details or {}).get("sport_path"),
                        "league_slug": (picked.details or {}).get("league_slug"),
                        "home": (picked.details or {}).get("home"),
                        "away": (picked.details or {}).get("away"),
                        "in_play": bool((picked.details or {}).get("in_play")),
                        "manifold_contract_id": row.get("parent_contract_id"),
                        "manifold_sport": game.get("sport"),
                        "manifold_league": game.get("league"),
                        "bindings": [],
                    },
                )
                track["in_play"] = bool((picked.details or {}).get("in_play"))
                track["home"] = (picked.details or {}).get("home") or track.get("home")
                track["away"] = (picked.details or {}).get("away") or track.get("away")
                track["sport_path"] = (picked.details or {}).get("sport_path") or track.get("sport_path")
                track["league_slug"] = (picked.details or {}).get("league_slug") or track.get("league_slug")
                track["manifold_sport"] = game.get("sport") or track.get("manifold_sport")
                track["manifold_league"] = game.get("league") or track.get("manifold_league")
                bindings = track.setdefault("bindings", [])
                if not any(str(b.get("market_id")) == str(row["id"]) for b in bindings):
                    bindings.append(
                        {
                            "market_id": row["id"],
                            # External team name — winprob refresh matches this to track home/away.
                            "team": (picked.details or {}).get("team") or row.get("sports_team"),
                            "match_score": score,
                            "answer_id": row.get("answer_id"),
                            "manifold_contract_id": row.get("parent_contract_id"),
                            "source": picked.source,
                        }
                    )
                    summary["new_bindings"] += 1

        summary["unmatched_schedule"] = unmatched_schedule
        summary["new_events"] = len({str((s.details or {}).get("event_id")) for _, s in pairs})
        summary["rebind_events"] = 0

        # 3) Fallback: fuzzy BINARY search for community sports markets (legacy path).
        # Skip when the ManifoldSports schedule already covered the board — fuzzy
        # search historically glued unrelated BINARY markets onto ESPN events.
        if len(pairs) < cfg.live_games_max_matches and not mf_games:
            new_event_ids = [eid for eid in events if eid not in existing]
            unbound_ids = [eid for eid in events if eid in existing and not (existing[eid].get("bindings") or [])]
            search_ids = list(dict.fromkeys([*new_event_ids, *unbound_ids]))
            summary["rebind_events"] = len(unbound_ids)
            search_books = [events[eid] for eid in search_ids if eid in events]
            if not existing and not mf_games:
                search_books = list(events.values())

            candidate_rows: dict[str, dict[str, Any]] = {}
            for book in search_books:
                home = str((book.details or {}).get("home") or "")
                away = str((book.details or {}).get("away") or "")
                terms: list[str] = []
                for q in (f"{home} {away}", f"{away} vs {home}", f"{home} vs {away}", f"Will {home} win", f"Will {away} win", home, away):
                    q = q.strip()
                    if q and q not in terms:
                        terms.append(q)
                for term in terms[:5]:
                    try:
                        found = await self.client.search_markets(term, sort="liquidity", filter="open", limit=25)
                    except (ManifoldAPIError, httpx.HTTPError) as exc:
                        log.warning("live games search %r failed: %s", term, exc)
                        continue
                    for market in found:
                        self.discovery.upsert_market(market, time.time(), detailed=False)
                        row = self.discovery.get_market(market.id)
                        if row and not row.get("is_resolved"):
                            candidate_rows[row["id"]] = row

            ranked_books = sorted(
                live_books,
                key=lambda m: (
                    0 if m.source == "espn" and (m.details or {}).get("prob_source") == "espn_win_probability" else
                    1 if m.source == "espn" else 2,
                    -(m.yes_prob or 0),
                ),
            )
            for row in candidate_rows.values():
                question = row.get("question") or ""
                if not is_moneyline_compatible(question):
                    continue
                picked = self.data_signals.sports.match_manifold(question, ranked_books)
                if not picked:
                    continue
                already = any(
                    str(b.get("market_id")) == str(row["id"])
                    for t in existing.values()
                    for b in (t.get("bindings") or [])
                )
                if already:
                    continue
                q_tokens = content_tokens(question)
                shared = len(q_tokens & content_tokens(picked.question))
                score = min(0.95, 0.55 + 0.08 * shared)
                opponent = str((picked.details or {}).get("opponent") or "")
                if opponent and (content_tokens(opponent) & q_tokens):
                    score = min(0.95, score + 0.15)
                signal = self.data_signals.live_signal_for_match(row, picked, match_score=score)
                pairs.append((row, signal))
                details = signal.details or {}
                eid = str(details.get("event_id") or "")
                if eid and signal.source == "espn":
                    track = existing.setdefault(
                        eid,
                        {
                            "event_id": eid,
                            "sport_path": details.get("sport_path"),
                            "league_slug": details.get("league_slug"),
                            "home": details.get("home"),
                            "away": details.get("away"),
                            "in_play": bool(details.get("in_play")),
                            "bindings": [],
                        },
                    )
                    track["in_play"] = track.get("in_play") or bool(details.get("in_play"))
                    bindings = track.setdefault("bindings", [])
                    if not any(str(b.get("market_id")) == str(row["id"]) for b in bindings):
                        bindings.append({"market_id": row["id"], "team": details.get("team"), "match_score": signal.match_score})
                        summary["new_bindings"] += 1
                if len(pairs) >= cfg.live_games_max_matches:
                    break

        # Refresh in_play flags for already-tracked ESPN events.
        live_ids = set(events.keys())
        for eid, track in list(existing.items()):
            if eid in live_ids:
                book = events[eid]
                track["in_play"] = bool((book.details or {}).get("in_play"))
                track["home"] = track.get("home") or (book.details or {}).get("home")
                track["away"] = track.get("away") or (book.details or {}).get("away")
                track["sport_path"] = track.get("sport_path") or (book.details or {}).get("sport_path")
                track["league_slug"] = track.get("league_slug") or (book.details or {}).get("league_slug")

        # Ensure schedule-bound pairs are on the track even when already counted above.
        for row, signal in pairs:
            details = signal.details or {}
            eid = str(details.get("event_id") or "")
            if not eid:
                continue
            if signal.source != "espn" and not details.get("sports_schedule"):
                continue
            track = existing.setdefault(
                eid,
                {
                    "event_id": eid,
                    "sport_path": details.get("sport_path"),
                    "league_slug": details.get("league_slug"),
                    "home": details.get("home"),
                    "away": details.get("away"),
                    "in_play": bool(details.get("in_play")),
                    "bindings": [],
                },
            )
            track["in_play"] = track.get("in_play") or bool(details.get("in_play"))
            bindings = track.setdefault("bindings", [])
            if not any(str(b.get("market_id")) == str(row["id"]) for b in bindings):
                bindings.append(
                    {
                        "market_id": row["id"],
                        "team": details.get("team") or row.get("sports_team"),
                        "match_score": signal.match_score,
                        "answer_id": details.get("answer_id") or row.get("answer_id"),
                        "manifold_contract_id": details.get("manifold_contract_id") or row.get("parent_contract_id"),
                    }
                )
                summary["new_bindings"] += 1

        self.data_signals.set_live_track(list(existing.values()))
        summary["matched"] = len(pairs)
        summary["espn_tracked"] = len(existing)
        summary["seconds"] = round(time.time() - started, 1)
        self.store.kv_set("bot.last_live_games", summary)
        log.info(
            "live discover %s: schedule=%s unmatched=%s espn_events=%s matched=%s refreshed=%s bindings+=%s tracked=%s (%.1fs)",
            cycle_id, summary["schedule_games"], summary.get("unmatched_schedule", 0), summary["events"],
            summary["matched"], summary.get("signals_refreshed", 0), summary["new_bindings"],
            summary["espn_tracked"], summary["seconds"],
        )

        if pairs and self.config.data.live_games_trade and not sync_only:
            trade = await self._trade_tracked_live([m["id"] for m, _ in pairs])
            summary["initial_trade"] = trade
        return summary

    async def _loop(self, name: str, seconds_fn: Any, job: Any, initial_delay: float = 0.0) -> None:
        try:
            await asyncio.wait_for(self._stop.wait(), timeout=initial_delay or 0.01)
            return
        except asyncio.TimeoutError:
            pass
        while not self._stop.is_set():
            try:
                await job()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # a failing loop must not take the others down
                log.exception("%s loop failed", name)
                self.store.event("error", "bot", f"{name} loop failed: {type(exc).__name__}: {exc}")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=seconds_fn())
            except asyncio.TimeoutError:
                continue

    async def _resolution_job(self) -> None:
        async with self._lock:
            if not self.instance.acquire():
                return
            n = await self.learning.check_resolutions()
        if n:
            log.info("recorded %d resolved markets", n)
        try:
            feedback = apply_trading_feedback(self)
            if feedback.get("applied"):
                log.info("feedback tightened config: %s", feedback.get("notes"))
        except Exception as exc:
            log.warning("trading feedback failed: %s", exc)
        self.store.prune(self.config.discovery.snapshot_retention_days)

    async def run_forever(self) -> None:
        if not self.instance.acquire():
            raise RuntimeError(BUSY_MESSAGE)
        self._stop.clear()
        self.store.event("info", "bot", "bot started", mode=self.mode())
        if self.mode() == "live":
            await self.execution.reconcile_orders()
        s = lambda: self.config.schedule  # noqa: E731 - re-read each time so dashboard edits apply
        tasks = [
            asyncio.create_task(self._loop("cycle", lambda: s().scan_seconds, self.run_cycle)),
            asyncio.create_task(self._loop("prices", lambda: s().price_refresh_seconds, self.refresh_prices, initial_delay=60)),
            asyncio.create_task(self._loop("resolutions", lambda: s().resolution_seconds, self._resolution_job, initial_delay=120)),
            asyncio.create_task(self._loop("live_games", lambda: s().live_games_seconds, self.run_live_games, initial_delay=10)),
            asyncio.create_task(
                self._loop("live_winprob", lambda: s().live_games_winprob_seconds, self.refresh_live_winprob, initial_delay=2)
            ),
        ]
        try:
            await self._stop.wait()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self.store.event("info", "bot", "bot stopped")

    def stop(self) -> None:
        self._stop.set()

    async def close(self) -> None:
        self.stop()
        await self.execution.close()
        await self.client.close()
        await self.fetcher.close()
        await self.data_signals.close()
        if self.gateway.provider is not None:
            await self.gateway.provider.close()
        self.instance.release()

    # ---- status ------------------------------------------------------------
    def status(self) -> dict[str, Any]:
        live_ok, live_why = self.execution.live_authorized()
        usd_left, calls_left = self.gateway.budget_left()
        return {
            "mode": self.mode(),
            "live": {"armed": self.config.live_is_armed, "authorized": live_ok, "blocked_by": live_why},
            "approval_mode": self._approval_mode(self.mode()),
            "kill_switch": self.risk.kill_switch(),
            "pause": self.risk.pause(),
            "api": self.client.health(),
            "last_cycle": self.store.kv_get("bot.last_cycle"),
            "last_scan": self.store.kv_get("discovery.last_scan"),
            "data": self.data_signals.status(),
            "last_live_games": self.store.kv_get("bot.last_live_games"),
            "research": {"available": self.research.available, "provider": self.config.llm.provider, "spend_today": self.gateway.spend_today(), "usd_left": usd_left, "calls_left": calls_left},
            "models": {"ensemble": (self.estimation.registry.active("ensemble") or {}).get("version", "ensemble-default"), "stat": (self.estimation.registry.active("stat") or {}).get("version")},
            "editable_sections": list(RUNTIME_EDITABLE),
        }
