"""
Main event loop for Dayli trading bot.

Polling loop that:
1. Fetches markets
2. Evaluates strategies
3. Places bets
4. Updates portfolio
5. Logs events
"""

import asyncio
import contextlib
import logging
import os
import uuid
from dataclasses import asdict
from datetime import datetime
from typing import List, Optional

import aiohttp

from api.client import ManifoldClient
from api.models import Market, StrategyResult, PlaceBetEvent, PortfolioEvent, ErrorEvent, ProposedBet
from strategies.base_strategy import BaseTradingStrategy
from portfolio.manager import PortfolioManager
from portfolio.reconcile import reconcile_portfolio_from_manifold
from risk.kelly import RiskManager, create_risk_manager_from_profile
from risk.limits import CorrelationLimiter, extract_group_slug
from logger.csv_logger import CSVLogger
from logger.data_uploader import DataUploader
from execution.cpmm import build_state_from_market, simulate_cpmm_execution
from execution.manager import ExecutionManager
from analysis.arb_scanner import scan_linked_market_spreads, ArbSignal
from analysis.candidates import select_candidates
from analysis.calibration import OnlineBinnerCalibrator

logger = logging.getLogger(__name__)


class Core:
    """Main event loop for trading bot."""
    
    def __init__(
        self,
        client: ManifoldClient,
        strategies: List[BaseTradingStrategy],
        portfolio: PortfolioManager,
        risk_mgr: RiskManager,
        csv_logger: CSVLogger,
        data_uploader: Optional[DataUploader] = None,
        max_bets_per_cycle: int = 10
    ):
        """
        Initialize core bot logic.
        
        Args:
            client: ManifoldClient instance
            strategies: List of trading strategies
            portfolio: PortfolioManager instance
            risk_mgr: RiskManager instance
            csv_logger: CSVLogger instance
        """
        self.client = client
        self.strategies = strategies
        self.portfolio = portfolio
        self.risk_mgr = risk_mgr
        self.csv_logger = csv_logger
        self.data_uploader = data_uploader
        self.max_bets_per_cycle = max(1, int(max_bets_per_cycle))
        
        self.cycle_count = 0
        self.bets_placed = 0
        self._cycle_bets_taken = 0
        self._cycle_keys = set()
        self._cycle_bet_lock = asyncio.Lock()
        self.paper_trading = True
        self.arb_signals_count = 0
        self._latest_arb_signals: List[ArbSignal] = []

        self.max_category_exposure_ratio = float(os.getenv("MAX_CATEGORY_EXPOSURE_RATIO", "0.15"))
        self.estimated_fee_rate = float(os.getenv("ESTIMATED_FEE_RATE", "0.02"))
        self.slip_cap = float(os.getenv("SLIP_CAP", "0.02"))
        self._exec_mgr = ExecutionManager(
            client=self.client,
            slip_cap=self.slip_cap,
            estimated_fee_rate=self.estimated_fee_rate,
            limit_first_min_size=float(os.getenv("LIMIT_FIRST_MIN_SIZE", "50")),
        )

        self._wake_event = asyncio.Event()
        self._ws_task: Optional[asyncio.Task] = None
        self._prev_prob_by_market = {}
        self._calibrator = OnlineBinnerCalibrator(
            bins=int(os.getenv("CALIBRATION_BINS", "20")),
            path=os.getenv("CALIBRATION_STATE_PATH", "state/calibration_bins.json"),
        )
        self._corr_limiter = CorrelationLimiter(
            portfolio=self.portfolio,
            max_group_exposure_ratio=float(os.getenv("MAX_GROUP_EXPOSURE_RATIO", "0.12")),
            max_creator_exposure_ratio=float(os.getenv("MAX_CREATOR_EXPOSURE_RATIO", "0.08")),
        )
        self._risk_size_multiplier = 1.0
        self._slippage_ema = 0.0
        self._error_ema = 0.0
        self._user_id: Optional[str] = None
        self.run_id = os.getenv("DAYLI_RUN_ID", "").strip() or uuid.uuid4().hex[:12]
    
    async def run(
        self,
        poll_interval: int = 60,
        market_limit: int = 1000,
        paper_trading: bool = True
    ):
        """
        Main event loop.
        
        Args:
            poll_interval: Seconds between polls
            market_limit: Max markets to evaluate per cycle
            paper_trading: If True, simulate trades (no real bets)
        """
        
        logger.info("=" * 60)
        logger.info("DAYLI TRADING BOT STARTING")
        logger.info(f"Paper trading: {paper_trading}")
        logger.info(f"Poll interval: {poll_interval}s")
        logger.info(f"Strategies: {len(self.strategies)}")
        logger.info("=" * 60)

        self.paper_trading = paper_trading
        self._ws_task = asyncio.create_task(self._ws_listener())
        
        await self.portfolio_snapshot()  # Initial snapshot
        
        while True:
            try:
                self.cycle_count += 1
                self._cycle_bets_taken = 0
                self._cycle_keys = set()
                cycle_start = datetime.now()
                
                # Log cycle start
                logger.info(f"\n[Cycle {self.cycle_count}] Starting at {cycle_start.strftime('%H:%M:%S')}")
                
                # Fetch markets
                logger.info(f"Fetching up to {market_limit} markets...")
                markets = await self.client.get_markets(limit=market_limit)
                logger.info(f"✓ Loaded {len(markets)} markets")

                # Candidate selection to keep evaluation/scoring focused.
                candidate_limit = int(os.getenv("CANDIDATE_LIMIT", "200"))
                candidates = select_candidates(
                    markets,
                    prev_prob_by_market=self._prev_prob_by_market,
                    limit=candidate_limit,
                    min_liquidity=float(os.getenv("MIN_MARKET_LIQUIDITY", "50")),
                    min_volume=float(os.getenv("MARKET_VOLUME_THRESHOLD", "250")),
                )
                candidate_markets = [c.market for c in candidates]

                # Refresh probabilities for candidates with batch endpoint (cheap, 1s cache).
                try:
                    probs = await self.client.get_market_probs_batch([m.id for m in candidate_markets])
                    for m in candidate_markets:
                        row = probs.get(m.id) if isinstance(probs, dict) else None
                        if isinstance(row, dict) and "prob" in row and isinstance(row.get("prob"), (int, float)):
                            p = float(row["prob"])
                            m.probability = {"YES": p, "NO": 1.0 - p}
                except Exception:
                    pass

                if self.data_uploader and self.data_uploader.enabled:
                    await self.data_uploader.upload_event(
                        "market_snapshot",
                        {
                            "cycle": self.cycle_count,
                            "marketCount": len(markets),
                            "markets": [m.raw_data or asdict(m) for m in markets],
                        },
                    )
                
                if not markets:
                    logger.warning("No markets loaded, waiting...")
                    await asyncio.sleep(poll_interval)
                    continue
                
                # Evaluate strategies on shortlisted markets
                cycle_bets = await self.evaluate_markets(candidate_markets, paper_trading)
                self._run_arb_scan(candidate_markets)
                await self._maybe_execute_arb(candidate_markets, paper_trading)

                # Update probability cache for next cycle deltas.
                self._prev_prob_by_market = {
                    m.id: float(m.get_answer_probability("YES") or 0.0) for m in markets
                }
                
                # Log cycle summary
                cycle_time = (datetime.now() - cycle_start).total_seconds()
                logger.info(
                    f"✓ Cycle {self.cycle_count} complete: "
                    f"bets placed={cycle_bets}, time={cycle_time:.1f}s"
                )
                
                # Portfolio snapshot every 10 cycles or after placing bets
                if self.cycle_count % 10 == 0 or cycle_bets > 0:
                    await self.portfolio_snapshot()
                
                # Check circuit breaker
                if not self.risk_mgr.check_circuit_breaker():
                    logger.critical("CIRCUIT BREAKER TRIGGERED - STOPPING BOT")
                    break

                # Portfolio-history drawdown circuit breaker (net-worth aware).
                if self._user_id and (self.cycle_count % 10 == 0):
                    if not await self._check_portfolio_history_drawdown(self._user_id):
                        logger.critical("PORTFOLIO HISTORY DRAWDOWN LIMIT TRIGGERED - STOPPING BOT")
                        break
                
                # Wait before next cycle
                logger.info(f"Sleeping {poll_interval}s until next cycle...")
                try:
                    await asyncio.wait_for(self._wake_event.wait(), timeout=poll_interval)
                    self._wake_event.clear()
                    logger.info("Fast trigger event received; running next cycle immediately")
                except asyncio.TimeoutError:
                    pass
            
            except KeyboardInterrupt:
                logger.info("Bot stopped by user (Ctrl+C)")
                break
            
            except Exception as e:
                logger.error(f"Error in main loop: {e}", exc_info=True)
                self._error_ema = 0.95 * self._error_ema + 0.05 * 1.0
                
                # Log error event
                error_event = ErrorEvent(
                    timestamp=datetime.now(),
                    error_type=type(e).__name__,
                    message=str(e),
                    traceback=None,
                    run_id=self.run_id,
                    correlation_id=f"{self.run_id}:cycle:{self.cycle_count}",
                )
                self.csv_logger.log_error(error_event)
                if self.data_uploader and self.data_uploader.enabled:
                    await self.data_uploader.upload_event("error_event", asdict(error_event))
                
                # Continue after error
                await asyncio.sleep(poll_interval)

        if self._ws_task:
            self._ws_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._ws_task

    def _run_arb_scan(self, markets: List[Market]):
        """Phase-2 baseline arbitrage scan on linked binary markets."""
        signals = scan_linked_market_spreads(markets, min_prob_spread=0.15)
        self.arb_signals_count = len(signals)
        self._latest_arb_signals = signals[:10]
        if signals:
            top = signals[0]
            logger.info(
                "Arb scan: %s signals. Top spread %.1f%% between %s and %s",
                len(signals),
                top.spread * 100,
                top.market_a,
                top.market_b,
            )

    async def _maybe_execute_arb(self, markets: List[Market], paper_trading: bool):
        """Execute top arbitrage opportunities as paired hedged trades."""
        if not self._latest_arb_signals:
            return 0
        if os.getenv("ARB_ENABLED", "false").lower() != "true":
            return 0

        by_id = {m.id: m for m in markets}
        max_pairs = int(os.getenv("ARB_MAX_PAIRS_PER_CYCLE", "1"))
        placed_pairs = 0
        for sig in self._latest_arb_signals:
            if placed_pairs >= max_pairs:
                break
            ma = by_id.get(sig.market_a)
            mb = by_id.get(sig.market_b)
            if not ma or not mb:
                continue

            # Buy YES in lower-prob market, buy NO in higher-prob market.
            if sig.prob_a <= sig.prob_b:
                yes_mkt, yes_prob = ma, sig.prob_a
                no_mkt, no_prob_yes = mb, sig.prob_b
            else:
                yes_mkt, yes_prob = mb, sig.prob_b
                no_mkt, no_prob_yes = ma, sig.prob_a

            # Compute a conservative per-leg size.
            default = int(os.getenv("ARB_DEFAULT_LEG_SIZE", "25"))
            p_hat_leg = float(os.getenv("ARB_LEG_P_HAT", "0.75"))
            conf = float(os.getenv("ARB_LEG_CONFIDENCE", "0.85"))

            yes_size = self.risk_mgr.calculate_position_size(
                market_probability=float(yes_prob),
                our_estimate=p_hat_leg,
                current_invested=int(self.portfolio.get_total_invested()),
                confidence=conf,
                slippage_penalty=0.0,
            )
            no_size = self.risk_mgr.calculate_position_size(
                market_probability=float(1.0 - no_prob_yes),
                our_estimate=p_hat_leg,
                current_invested=int(self.portfolio.get_total_invested()),
                confidence=conf,
                slippage_penalty=0.0,
            )
            leg_size = max(1, min(default, yes_size, no_size))
            if leg_size <= 0:
                continue

            # Execute YES leg
            yes_prop = ProposedBet(
                market_id=yes_mkt.id,
                outcome="YES",
                size=leg_size,
                p_hat=p_hat_leg,
                confidence=conf,
                reason=f"ARB: paired with {no_mkt.id} spread={sig.spread:.2f}",
            )
            no_prop = ProposedBet(
                market_id=no_mkt.id,
                outcome="NO",
                size=leg_size,
                p_hat=p_hat_leg,
                confidence=conf,
                reason=f"ARB: paired with {yes_mkt.id} spread={sig.spread:.2f}",
            )

            from time import time as _time
            ts = _time()
            _, yes_decision = await self._exec_mgr.execute(
                market=yes_mkt,
                proposed=yes_prop,
                cycle_key=f"arb:{yes_mkt.id}:{no_mkt.id}:YES",
                paper_trading=paper_trading,
                now_ts=ts,
            )
            _, no_decision = await self._exec_mgr.execute(
                market=no_mkt,
                proposed=no_prop,
                cycle_key=f"arb:{yes_mkt.id}:{no_mkt.id}:NO",
                paper_trading=paper_trading,
                now_ts=ts,
            )

            # Record exposures for concentration logic (notional approx = leg_size).
            self.portfolio.record_group_exposure(extract_group_slug(yes_mkt), float(leg_size))
            self.portfolio.record_group_exposure(extract_group_slug(no_mkt), float(leg_size))

            # Log both legs as bet events (even in paper mode).
            for mkt, prop, dec in ((yes_mkt, yes_prop, yes_decision), (no_mkt, no_prop, no_decision)):
                ev = PlaceBetEvent(
                    timestamp=datetime.now(),
                    market_id=mkt.id,
                    market_question=(mkt.question or "")[:80],
                    outcome=prop.outcome,
                    size=prop.size,
                    probability=mkt.get_answer_probability(prop.outcome),
                    strategy_name="ArbStrategy",
                    reason=prop.reason,
                    actual_cost=float(prop.size) if paper_trading else None,
                    limit_prob=dec.limit_prob,
                    execution_mode="paper" if paper_trading else dec.mode,
                    estimated_avg_price=dec.estimated_avg_price,
                    estimated_slippage=dec.estimated_slippage,
                    run_id=self.run_id,
                    correlation_id=f"arb:{yes_mkt.id}:{no_mkt.id}",
                )
                self.csv_logger.log_place_bet(ev)

            placed_pairs += 1

        return placed_pairs

    async def _ws_listener(self):
        """Websocket listener to trigger fast cycles on high-signal public events."""
        ws_url = os.getenv("MANIFOLD_WS_URL", "wss://api.manifold.markets/ws")
        while True:
            try:
                session = await self.client._ensure_session()
                async with session.ws_connect(ws_url, heartbeat=30) as ws:
                    await ws.send_json(
                        {
                            "type": "subscribe",
                            "txid": 1,
                            "topics": ["global/new-bet", "global/updated-contract"],
                        }
                    )
                    async for msg in ws:
                        if msg.type != aiohttp.WSMsgType.TEXT:
                            continue
                        try:
                            payload = msg.json()
                        except Exception:
                            continue
                        if payload.get("type") == "broadcast":
                            self._wake_event.set()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Websocket listener error: %s", exc)
                await asyncio.sleep(5)

    def _extract_category(self, market: Market) -> str:
        raw = market.raw_data or {}
        slugs = raw.get("groupSlugs")
        if isinstance(slugs, list) and slugs:
            return str(slugs[0])
        q = (market.question or "").lower()
        if "election" in q or "president" in q or "senate" in q:
            return "politics"
        if "match" in q or "game" in q or "vs" in q or "tournament" in q:
            return "sports"
        if "stock" in q or "bitcoin" in q or "price" in q:
            return "finance"
        return "general"
    
    async def evaluate_markets(self, markets: List[Market], paper_trading: bool = True) -> int:
        """
        Evaluate all strategies on all markets.
        
        Args:
            markets: List of markets to evaluate
            paper_trading: If True, simulate trades
        
        Returns:
            Number of bets placed in this cycle
        """
        
        bets_placed_this_cycle = 0
        # Evaluate all strategies concurrently on all markets
        tasks = [
            self.evaluate_and_execute(market, strategy, paper_trading)
            for market in markets
            for strategy in self.strategies
        ]
        
        results = await asyncio.gather(*tasks, return_exceptions=True)
        
        # Count successful bets
        for result in results:
            if isinstance(result, int) and result > 0:
                bets_placed_this_cycle += 1
        
        return bets_placed_this_cycle
    
    async def evaluate_and_execute(
        self,
        market: Market,
        strategy: BaseTradingStrategy,
        paper_trading: bool = True
    ) -> int:
        """
        Evaluate market with strategy and execute bet if proposed.
        
        Args:
            market: Market to evaluate
            strategy: Strategy to use
            paper_trading: If True, simulate trade
        
        Returns:
            Number of bets placed (0 or 1)
        """
        
        try:
            eval_start = datetime.now()
            
            # Evaluate strategy
            result = await strategy.evaluate_and_propose(market)
            
            eval_time = (datetime.now() - eval_start).total_seconds() * 1000
            
            # Log strategy evaluation
            if result.proposed_bets:
                decision = "proposed"
                confidence = result.proposed_bets[0].confidence
            else:
                decision = "qualified" if not result.log_event else "disqualified"
                confidence = 0.0
            
            # Log if placed or disqualified
            if decision in ["proposed", "disqualified"]:
                from api.models import StrategyEvent
                event = StrategyEvent(
                    timestamp=datetime.now(),
                    strategy_name=strategy.name,
                    market_id=market.id,
                    market_question=market.question[:50],
                    decision=decision,
                    confidence=confidence,
                    latency_ms=eval_time,
                    run_id=self.run_id,
                    correlation_id=f"{self.run_id}:{market.id}:{strategy.name}",
                )
                self.csv_logger.log_strategy(event)
                if self.data_uploader and self.data_uploader.enabled:
                    await self.data_uploader.upload_event("strategy_event", asdict(event))
            
            # Execute if bet proposed
            if not result.proposed_bets:
                return 0
            
            proposed = result.proposed_bets[0]
            # Calibrate p_hat before using it for sizing.
            try:
                proposed.p_hat = float(self._calibrator.predict(float(proposed.p_hat)))
            except Exception:
                pass
            cycle_key = f"{market.id}:{proposed.outcome}:{strategy.name}"
            if cycle_key in self._cycle_keys:
                return 0
            category = self._extract_category(market)

            # Slippage-aware pre-trade estimate.
            cpmm_state = build_state_from_market(market)
            exec_estimate = simulate_cpmm_execution(
                cpmm_state,
                proposed.outcome,
                amount=float(proposed.size),
                fee_rate=self.estimated_fee_rate,
            )
            slippage_penalty = min(self.slip_cap, exec_estimate.slippage)
            
            # Apply Kelly sizing
            kelly_size = self.risk_mgr.calculate_position_size(
                market.get_answer_probability(proposed.outcome),
                proposed.p_hat,
                current_invested=int(self.portfolio.get_total_invested()),
                confidence=proposed.confidence,
                slippage_penalty=slippage_penalty,
            )
            
            if kelly_size == 0:
                logger.debug(f"Kelly sizing resulted in 0 size for {market.id}")
                return 0
            
            # Final size (Kelly or proposed, whichever is smaller)
            final_size = min(kelly_size, proposed.size)
            
            if final_size < 1:
                return 0

            if not self.portfolio.can_add_category_exposure(
                category=category,
                additional_notional=float(final_size),
                max_ratio=self.max_category_exposure_ratio,
            ):
                logger.info(
                    "Skipping %s due to category exposure cap (%s)",
                    market.id,
                    category,
                )
                return 0

            corr = self._corr_limiter.check(market, additional_notional=float(final_size))
            if not corr.ok:
                logger.info("Skipping %s due to correlation limit: %s", market.id, corr.reason)
                return 0

            # Regime size adjustment (slippage/error sensitive).
            final_size = int(max(1, float(final_size) * max(0.1, min(1.0, self._risk_size_multiplier))))
            
            # Execute bet
            if not paper_trading:
                async with self._cycle_bet_lock:
                    if self._cycle_bets_taken >= self.max_bets_per_cycle:
                        logger.info(
                            f"Skipping {market.id}: reached per-cycle bet cap "
                            f"({self.max_bets_per_cycle})"
                        )
                        return 0
                    self._cycle_bets_taken += 1
                    self._cycle_keys.add(cycle_key)
            else:
                self._cycle_keys.add(cycle_key)

            logger.info(
                f"Executing bet: {strategy.name} on {market.id} "
                f"{proposed.outcome} {final_size}m"
            )

            # Execute via execution manager (limit-first + idempotency across restarts)
            from time import time as _time
            exec_bet, exec_decision = await self._exec_mgr.execute(
                market=market,
                proposed=ProposedBet(
                    market_id=proposed.market_id,
                    outcome=proposed.outcome,
                    size=int(final_size),
                    p_hat=proposed.p_hat,
                    confidence=proposed.confidence,
                    reason=proposed.reason,
                    uncertainty=proposed.uncertainty,
                ),
                cycle_key=cycle_key,
                paper_trading=paper_trading,
                now_ts=_time(),
            )

            if paper_trading:
                estimated = simulate_cpmm_execution(
                    cpmm_state,
                    proposed.outcome,
                    amount=float(final_size),
                    fee_rate=self.estimated_fee_rate,
                )
                self.portfolio.add_position(
                    market.id,
                    market.question,
                    proposed.outcome,
                    estimated.shares,
                    estimated.avg_price,
                    category=category,
                    fee_paid=(final_size * self.estimated_fee_rate),
                    slippage_paid=estimated.slippage,
                )
                self.portfolio.record_group_exposure(extract_group_slug(market), float(final_size))
                actual_cost = float(final_size)
                execution_mode = "paper"
            else:
                if not exec_bet:
                    logger.error(f"Failed to place bet on {market.id}")
                    return 0
                self.portfolio.add_position(
                    market.id,
                    market.question,
                    proposed.outcome,
                    exec_bet.shares,
                    exec_bet.execution_price,
                    category=category,
                    fee_paid=(final_size * self.estimated_fee_rate),
                    slippage_paid=exec_decision.estimated_slippage,
                )
                self.portfolio.record_group_exposure(extract_group_slug(market), float(final_size))
                actual_cost = float(exec_bet.amount_bet)
                execution_mode = exec_decision.mode
                self._slippage_ema = 0.98 * self._slippage_ema + 0.02 * float(exec_decision.estimated_slippage or 0.0)
                # Tighten risk if slippage spikes.
                if self._slippage_ema > float(os.getenv("SLIPPAGE_EMA_TIGHTEN_THRESHOLD", "0.03")):
                    self._risk_size_multiplier = max(0.25, self._risk_size_multiplier * 0.8)
                else:
                    self._risk_size_multiplier = min(1.0, self._risk_size_multiplier * 1.01)
            
            # Log placed bet
            bet_event = PlaceBetEvent(
                timestamp=datetime.now(),
                market_id=market.id,
                market_question=market.question[:80],
                outcome=proposed.outcome,
                size=final_size,
                probability=market.get_answer_probability(proposed.outcome),
                strategy_name=strategy.name,
                reason=proposed.reason,
                actual_cost=actual_cost,
                limit_prob=exec_decision.limit_prob,
                execution_mode=execution_mode,
                estimated_avg_price=exec_decision.estimated_avg_price,
                estimated_slippage=exec_decision.estimated_slippage,
                run_id=self.run_id,
                correlation_id=cycle_key,
            )
            self.csv_logger.log_place_bet(bet_event)
            if self.data_uploader and self.data_uploader.enabled:
                await self.data_uploader.upload_event("place_bet_event", asdict(bet_event))
            
            self.bets_placed += 1
            return 1
        
        except Exception as e:
            logger.error(f"Error evaluating {strategy.name} on {market.id}: {e}")
            self._error_ema = 0.98 * self._error_ema + 0.02 * 1.0
            if self._error_ema > float(os.getenv("ERROR_EMA_TIGHTEN_THRESHOLD", "0.10")):
                self._risk_size_multiplier = max(0.2, self._risk_size_multiplier * 0.8)
            return 0

    async def _check_portfolio_history_drawdown(self, user_id: str) -> bool:
        """Use Manifold portfolio history endpoint to compute net-worth drawdown."""
        limit_pct = float(os.getenv("PORTFOLIO_HISTORY_DRAWDOWN_LIMIT", "0.20"))
        try:
            rows = await self.client.get_user_portfolio_history(user_id=user_id, period="daily")
            if not rows or not isinstance(rows, list):
                return True
            series = []
            for r in rows[-60:]:
                if not isinstance(r, dict):
                    continue
                bal = float(r.get("balance", 0.0) or 0.0)
                inv = float(r.get("investmentValue", r.get("cashInvestmentValue", 0.0)) or 0.0)
                series.append(bal + inv)
            if len(series) < 5:
                return True
            peak = series[0]
            max_dd = 0.0
            for v in series:
                peak = max(peak, v)
                if peak > 0:
                    dd = (peak - v) / peak
                    max_dd = max(max_dd, dd)
            if max_dd > limit_pct:
                logger.error("Portfolio history drawdown %.1f%% > limit %.1f%%", max_dd * 100, limit_pct * 100)
                return False
            return True
        except Exception:
            return True
    
    async def portfolio_snapshot(self):
        """Log current portfolio metrics."""
        
        # Get latest balance from API
        user = await self.client.get_user()
        if user:
            snapshot_balance = user.cash_balance
            if self.paper_trading and user.total_balance > 0:
                snapshot_balance = user.total_balance
            self.portfolio.balance = snapshot_balance
        
        metrics = self.portfolio.get_metrics()
        
        event = PortfolioEvent(
            timestamp=datetime.now(),
            balance=metrics.balance,
            invested=metrics.invested,
            p_and_l=metrics.profit,
            win_rate=self.portfolio.get_win_rate(),
            fees_paid=self.portfolio.total_fees_paid,
            slippage_paid=self.portfolio.total_slippage_paid,
            trades_count=self.portfolio.trades_count,
            arb_signals_count=self.arb_signals_count,
            run_id=self.run_id,
            correlation_id=f"{self.run_id}:portfolio:{self.cycle_count}",
        )
        
        self.csv_logger.log_portfolio(event)
        if self.data_uploader and self.data_uploader.enabled:
            payload = asdict(event)
            if user:
                payload["user"] = asdict(user)
            await self.data_uploader.upload_event("portfolio_event", payload)
        
        logger.info(
            f"Portfolio: balance={metrics.balance:.0f}, "
            f"invested={metrics.invested:.0f}, "
            f"pnl={metrics.profit:+.0f} ({metrics.profit_percent:+.1f}%), "
            f"positions={len(self.portfolio.positions)}"
        )


async def main(
    api_key: str,
    poll_interval: int = 60,
    risk_profile: str = "moderate",
    paper_trading: bool = True
):
    """
    Main entry point for bot.
    
    Args:
        api_key: Manifold API key
        poll_interval: Seconds between market checks
        risk_profile: Risk profile (conservative, moderate, aggressive)
        paper_trading: If True, simulate trades
    """
    
    # Setup logging
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    )
    
    # Initialize components
    client = ManifoldClient(api_key)
    
    # Check API connection
    is_healthy = await client.health_check()
    if not is_healthy:
        logger.error("Cannot connect to Manifold API - check API key")
        return
    
    # Get user info
    user = await client.get_user()
    if not user:
        logger.error("Failed to get user info")
        return
    
    logger.info(
        f"Connected as: {user.username} "
        f"(cash_balance: {user.cash_balance:.2f} mana, total_balance: {user.total_balance:.2f} mana)"
    )

    if not paper_trading and user.cash_balance <= 0:
        logger.warning(
            "Live mode requested, but cash balance is 0. Switching to paper trading until funded."
        )
        paper_trading = True

    # In paper mode, use total_balance for simulation sizing if available.
    initial_balance = user.cash_balance
    if paper_trading and user.total_balance > 0:
        initial_balance = user.total_balance
    logger.info(f"Using initial balance for this run: {initial_balance:.2f} mana")
    
    # Initialize managers
    portfolio = PortfolioManager(initial_balance=initial_balance)
    risk_mgr = create_risk_manager_from_profile(initial_balance, profile=risk_profile)
    csv_logger = CSVLogger()
    data_uploader = None

    upload_enabled = os.getenv("BOT_UPLOAD_ENABLED", "false").lower() == "true"
    upload_url = os.getenv("BOT_UPLOAD_URL", "").strip()
    if upload_enabled and upload_url:
        data_uploader = DataUploader(
            upload_url=upload_url,
            api_key=os.getenv("BOT_UPLOAD_API_KEY", "").strip() or None,
            source=os.getenv("BOT_UPLOAD_SOURCE", "dayli-bot"),
            timeout_seconds=int(os.getenv("BOT_UPLOAD_TIMEOUT_SECONDS", "15")),
            max_retries=int(os.getenv("BOT_UPLOAD_MAX_RETRIES", "3")),
            enabled=True,
        )
        logger.info("External data upload is enabled")
    elif upload_enabled:
        logger.warning("BOT_UPLOAD_ENABLED=true but BOT_UPLOAD_URL is empty; uploads disabled")
    
    # Initialize strategies
    from strategies.base_strategy import SimpleStrategy
    strategy_config = {
        "min_liquidity": float(os.getenv("MIN_MARKET_LIQUIDITY", "50")),
        "min_volume": float(os.getenv("MARKET_VOLUME_THRESHOLD", "250")),
        "min_age_hours": int(os.getenv("MIN_MARKET_AGE_HOURS", "0")),
        "max_resolution_risk": int(os.getenv("MAX_RESOLUTION_RISK", "2")),
        "underpriced_threshold": float(os.getenv("UNDERPRICED_THRESHOLD", "0.40")),
        "confidence": float(os.getenv("PREDICTION_THRESHOLD", "0.58")),
        "default_size": int(os.getenv("DEFAULT_BET_SIZE", "75")),
    }
    strategies = [
        SimpleStrategy("SimpleStrategy", client, config=strategy_config)
    ]

    # Reconcile holdings from Manifold so restarts are safe.
    # In paper trading mode, we still reconcile for visibility but sizing uses initial_balance.
    try:
        await reconcile_portfolio_from_manifold(client, portfolio, user_id=user.id, limit=250)
    except Exception as exc:
        logger.warning("Reconciliation failed: %s", exc)
    
    # Run bot
    core = Core(
        client,
        strategies,
        portfolio,
        risk_mgr,
        csv_logger,
        data_uploader=data_uploader,
        max_bets_per_cycle=int(os.getenv("MAX_BETS_PER_CYCLE", "10")),
    )
    core._user_id = user.id
    
    try:
        await core.run(
            poll_interval=poll_interval,
            market_limit=1000,
            paper_trading=paper_trading
        )
    finally:
        csv_logger.close()
        if data_uploader:
            await data_uploader.close()
        await client.close()


if __name__ == "__main__":
    import sys
    
    api_key = os.getenv("MANIFOLD_API_KEY")
    if not api_key:
        print("ERROR: MANIFOLD_API_KEY environment variable not set")
        sys.exit(1)
    
    asyncio.run(main(api_key, paper_trading=True))
