"""Configuration.

Three layers, in increasing priority:

1. Defaults defined here.
2. Environment / ``.env`` (``MANABOT_<SECTION>__<FIELD>``; secrets use their plain names).
3. Runtime overrides stored in the database and edited from the dashboard or CLI.

Every layer is validated by the same pydantic models, so the ``le=``/``ge=`` bounds
below are hard ceilings: no environment value, dashboard edit, or model output can
push a risk limit past them. Changing a ceiling requires editing this file.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# The exact phrase that must be present in the environment before live trading can be
# switched on. It is deliberately long so it cannot be set by accident.
LIVE_ARM_PHRASE = "I_UNDERSTAND_THIS_TRADES_REAL_MANA"


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class RiskConfig(_Section):
    """Hard risk limits. Fractions are of net worth (balance + positions - loans)."""

    max_position_frac: float = Field(0.05, gt=0, le=1.0, description="Max capital at risk in one market")
    max_event_frac: float = Field(0.08, gt=0, le=1.0, description="Max at risk across one correlated event cluster")
    max_category_frac: float = Field(0.25, gt=0, le=1.0, description="Max at risk in one category")
    min_cash_reserve: float = Field(1000.0, ge=0, description="Mana that must stay uninvested")
    max_utilization_frac: float = Field(0.60, gt=0, le=1.0, description="Max total capital at risk")
    max_open_positions: int = Field(40, ge=1, le=5000, description="Max simultaneous bot-managed positions")
    max_new_capital_per_cycle_frac: float = Field(0.03, gt=0, le=1.0)
    max_orders_per_cycle: int = Field(5, ge=1, le=500)
    max_daily_loss_frac: float = Field(0.03, gt=0, le=1.0, description="Halts new entries for the day")
    max_drawdown_frac: float = Field(0.15, gt=0, le=1.0, description="Engages the kill switch")
    kelly_multiplier: float = Field(0.25, gt=0, le=1.0, description="Fraction of full Kelly")
    max_order_mana: float = Field(250.0, gt=0, le=1_000_000)
    min_order_mana: float = Field(5.0, ge=1)
    max_data_age_seconds: int = Field(300, ge=5, le=3600, description="Reject orders priced on older data")
    max_consecutive_api_failures: int = Field(5, ge=1, le=100)
    unexpected_balance_change_frac: float = Field(
        0.10,
        gt=0,
        le=0.5,
        description="Unexplained *loss* (fraction of NW) that pauses new entries; gains never pause",
    )
    market_cooldown_hours: float = Field(12.0, ge=0, description="Minimum gap between entries in one market")
    market_cooldown_hours_live_sports: float = Field(
        0.25,
        ge=0,
        description="Cooldownoldown for live_sports_edge entries (hours); in-play edges are short-lived",
    )


class StrategyConfig(_Section):
    min_edge: float = Field(0.06, ge=0.01, le=0.5, description="Minimum |estimate - execution price|")
    uncertainty_z: float = Field(1.0, ge=0, le=3, description="Edge must exceed z * sigma")
    min_ev_per_mana: float = Field(0.05, ge=0, description="Minimum conservative EV per mana staked")
    hurdle_annual_return: float = Field(0.15, ge=0, description="Opportunity cost of locked capital")
    min_horizon_hours: float = Field(12.0, ge=0)
    max_horizon_days: float = Field(30.0, gt=0, description="Skip slow-resolving markets; capital stays locked too long")
    sports_min_horizon_hours: float = Field(0.5, ge=0, description="Sports can enter closer to tip-off / resolution")
    sports_max_horizon_days: float = Field(14.0, gt=0, description="Ignore sports markets that resolve too far out")
    data_max_horizon_days: float = Field(30.0, gt=0, description="Data matches do not get a longer horizon than the base ceiling")
    min_price: float = Field(0.03, gt=0, lt=0.5, description="Never buy a side priced below this")
    max_price: float = Field(0.97, gt=0.5, lt=1, description="Never buy a side priced above this")
    max_price_impact: float = Field(0.05, gt=0, le=0.25, description="Max probability move caused by our order")
    require_research: bool = Field(False, description="Only trade markets with a current LLM research record")
    require_data_signal: bool = Field(True, description="Only trade markets with a current external data signal")
    min_research_tier: int = Field(0, ge=0, le=2)
    exit_edge: float = Field(0.0, description="Sell a losing position once the sale price is within this of our estimate")
    take_profit_edge: float = Field(0.015, ge=0, description="Sell a winning position once remaining edge is below this")
    adverse_move_recheck: float = Field(0.10, gt=0, description="Adverse price move that forces a fresh data lookup")
    # Research-backed controls (fractional Kelly / ε-contamination / inventory policy).
    contamination_epsilon: float = Field(
        0.25, ge=0, le=0.9,
        description="Shrink estimate toward market price (Bayes ε-contamination; scales Kelly by ~1-ε)",
    )
    no_trade_band: float = Field(
        0.02, ge=0, le=0.2,
        description="Extra edge required beyond min_edge (fee/impact/adverse-selection band)",
    )
    match_size_power: float = Field(
        2.0, ge=0, le=4,
        description="Kelly scale *= match_score**power for cross-venue matches",
    )
    min_match_for_entry: float = Field(
        0.70, ge=0.2, le=0.95,
        description="Reject cross_market entries below this match quality (live sports exempt)",
    )
    high_risk_categories: list[str] = Field(
        default_factory=lambda: ["world_events", "politics", "personal"],
        description="Categories with creator/resolution risk; sized smaller",
    )
    high_risk_kelly_scale: float = Field(0.35, gt=0, le=1.0, description="Extra Kelly haircut in high-risk categories")
    force_exit_policy_violations: bool = Field(
        True,
        description="Sell bot positions that violate current horizon/size policy (inventory risk control)",
    )
    oversized_exit_multiple: float = Field(
        1.25, ge=1.0, le=10.0,
        description="Force-exit bot positions whose cost exceeds max_order_mana * this",
    )
    enabled: list[str] = Field(default_factory=lambda: ["data_edge", "ensemble_edge"])


class DataConfig(_Section):
    """External probability feeds: other prediction markets, asset prices, sportsbooks."""

    enabled: bool = True
    use_polymarket: bool = True
    use_kalshi: bool = True
    use_asset_prices: bool = True
    use_sportsbook: bool = True
    min_match_score: float = Field(0.55, ge=0.2, le=0.95, description="Minimum question similarity to accept a cross-market match")
    signal_ttl_seconds: int = Field(900, ge=60, le=86400, description="How long a fetched signal stays current")
    max_lookups_per_cycle: int = Field(40, ge=1, le=500)
    min_external_liquidity: float = Field(0.0, ge=0, description="Optional floor on Polymarket/Kalshi liquidity")
    # Live / in-play games. ESPN win probability is free (no key); Odds API is optional.
    live_games_enabled: bool = Field(
        True,
        description="Sync in-play game probs (ESPN win probability and/or Odds API) to Manifold",
    )
    use_espn_live: bool = Field(True, description="Use ESPN public win probability / moneylines (free, no key)")
    use_manifold_sports_schedule: bool = Field(
        True,
        description="Pull live/upcoming ManifoldSports markets from /sports-schedule (exact ids, no fuzzy search)",
    )
    sports_schedule_upcoming_hours: float = Field(
        48.0,
        ge=0.0,
        le=72.0,
        description="Include upcoming ManifoldSports tip-offs within this many hours (catch the live drop)",
    )
    sports_schedule_days_ahead: int = Field(3, ge=1, le=14, description="sports-schedule daysAhead window")
    live_games_trade: bool = Field(True, description="Place trades from live-game signals when sync is on")
    live_games_include_upcoming: bool = Field(
        True,
        description="Also match tip-offs that have not started yet (still uses the live sync loop)",
    )
    live_games_fetch_scores: bool = Field(
        False,
        description="Fetch Odds API scores for live events (extra credits per sport)",
    )
    live_games_ttl_seconds: int = Field(3, ge=1, le=900, description="How long a live-game signal stays current")
    live_games_min_horizon_hours: float = Field(
        0.05,
        ge=0,
        description="Allow entries this close to resolution for live_sports signals (~3 minutes)",
    )
    live_games_sports: list[str] = Field(
        default_factory=lambda: ["upcoming"],
        description="Odds API sport keys to poll when ODDS_API_KEY is set; 'upcoming' = live + near tip-offs (1 credit)",
    )
    live_games_max_matches: int = Field(250, ge=1, le=500, description="Max Manifold answer markets to bind/trade per live sync")
    live_games_trade_move: float = Field(
        0.01,
        ge=0.0,
        le=0.5,
        description="Min win-prob move since last trade eval before re-trading a live market",
    )


class DiscoveryConfig(_Section):
    min_liquidity: float = Field(250.0, ge=0, description="Minimum subsidy pool (totalLiquidity)")
    min_unique_bettors: int = Field(8, ge=0)
    min_volume: float = Field(300.0, ge=0)
    max_candidates: int = Field(1500, ge=10)
    page_size: int = Field(200, ge=10, le=1000)
    sorts: list[str] = Field(default_factory=lambda: ["score", "24-hour-vol", "liquidity", "last-updated", "newest"])
    closing_filters: list[str] = Field(default_factory=lambda: ["closing-week", "closing-month"])
    priority_terms: list[str] = Field(
        default_factory=lambda: [
            "NFL", "NBA", "MLB", "NHL", "UFC", "Premier League", "Champions League", "Super Bowl",
            "Bitcoin", "BTC", "Ethereum", "S&P", "oil", "Fed", "recession",
            "AI", "OpenAI", "Anthropic", "GPT", "Nvidia", "IPO", "election", "SpaceX",
        ]
    )
    excluded_group_slugs: list[str] = Field(
        # Slugs observed on live markets (2026-11). An entry also matches "<entry>-...",
        # so "dailycoinflip" covers "dailycoinflip-2026" and similar.
        default_factory=lambda: ["nonpredictive", "gambling", "fairlyrandom", "dailycoinflip"],
        description="Topics never traded: games of chance and non-predictive markets",
    )
    excluded_creators: list[str] = Field(default_factory=list)
    snapshot_retention_days: int = Field(45, ge=1)


class ResearchConfig(_Section):
    """Optional LLM research. Off by default for trading; data signals are the primary edge."""

    enabled: bool = False
    screen_per_cycle: int = Field(12, ge=0, le=200, description="Tier-1 (cheap) analyses per cycle")
    deep_per_cycle: int = Field(3, ge=0, le=50, description="Tier-2 (deep) analyses per cycle")
    deep_min_screen_edge: float = Field(0.07, ge=0, description="Screen edge needed to justify deep research")
    deep_samples: int = Field(3, ge=1, le=7, description="Independent deep estimates to pool")
    ttl_hours_short: float = Field(12.0, gt=0, description="Research lifetime, markets closing within a week")
    ttl_hours_long: float = Field(72.0, gt=0, description="Research lifetime, longer markets")
    refresh_price_move: float = Field(0.08, gt=0, description="Price move that invalidates research")
    news_items: int = Field(12, ge=0, le=40)
    max_comments: int = Field(15, ge=0, le=100)
    daily_budget_usd: float = Field(2.0, ge=0, description="Hard daily LLM spend cap")
    max_calls_per_day: int = Field(400, ge=0)


class LLMConfig(_Section):
    provider: Literal["none", "anthropic", "openai"] = "none"
    base_url: str = ""
    model_fast: str = ""
    model_deep: str = ""
    # USD per million tokens. Used only for budget accounting; set to your provider's prices.
    fast_price_in: float = Field(1.0, ge=0)
    fast_price_out: float = Field(5.0, ge=0)
    deep_price_in: float = Field(5.0, ge=0)
    deep_price_out: float = Field(25.0, ge=0)
    max_output_tokens: int = Field(1500, ge=100, le=8000)
    timeout_seconds: float = Field(90.0, gt=0)

    @model_validator(mode="after")
    def _models_required(self) -> "LLMConfig":
        if self.provider != "none" and not (self.model_fast and self.model_deep):
            raise ValueError("llm.model_fast and llm.model_deep must be set when llm.provider is enabled")
        return self


class ExecutionConfig(_Section):
    approval_mode_live: Literal["manual", "auto"] = Field(
        "manual", description="Live trades: manual = each one needs dashboard approval"
    )
    approval_mode_paper: Literal["manual", "auto"] = Field(
        "auto", description="Paper trades: auto lets the forward test run unattended"
    )
    limit_slippage: float = Field(0.02, ge=0.01, le=0.10, description="How far past the simulated fill price a limit may sit")
    live_limit_slippage: float = Field(
        0.04, ge=0.01, le=0.15, description="Limit slippage for live_sports_edge (markets move every second)"
    )
    order_expiry_seconds: int = Field(30, ge=1, le=86400, description="Lifetime of the unfilled remainder")
    approval_expiry_minutes: float = Field(60.0, gt=0)
    approval_price_tolerance: float = Field(0.03, gt=0, description="Price drift that voids a pending approval")
    live_approval_price_tolerance: float = Field(
        0.06, gt=0, le=0.25, description="Price-drift tolerance for live_sports_edge signals"
    )
    paper_initial_balance: float | None = Field(None, description="None = mirror the real balance at first start")
    paper_fee_rate: float = Field(0.0, ge=0, le=0.2, description="Simulated taker fee; Manifold currently charges 0")


class ScheduleConfig(_Section):
    scan_seconds: int = Field(900, ge=60)
    price_refresh_seconds: int = Field(180, ge=30)
    reconcile_seconds: int = Field(300, ge=30)
    resolution_seconds: int = Field(3600, ge=300)
    snapshot_seconds: int = Field(900, ge=60)
    live_games_seconds: int = Field(
        30,
        ge=5,
        le=7200,
        description="How often to re-scan ManifoldSports schedule + ESPN/Odds APIs against the live track",
    )
    live_games_winprob_seconds: float = Field(
        1.0,
        ge=0.5,
        le=60.0,
        description="How often to refresh ESPN win probability for tracked in-play games",
    )


class ServerConfig(_Section):
    host: str = "127.0.0.1"
    port: int = Field(8787, ge=1, le=65535)


class ManifoldConfig(_Section):
    base_url: str = "https://api.manifold.markets"
    requests_per_minute: int = Field(300, ge=1, le=450, description="Documented limit is 500/min per IP")
    timeout_seconds: float = Field(20.0, gt=0)


# Sections that may be changed at runtime from the dashboard. Secrets, the LLM
# provider wiring, and server binding are deliberately not in this set.
RUNTIME_EDITABLE = ("risk", "strategy", "discovery", "research", "data", "execution", "schedule")


class AppConfig(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="MANABOT_",
        env_nested_delimiter="__",
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    manifold_api_key: SecretStr | None = Field(None, validation_alias=AliasChoices("MANIFOLD_API_KEY"))
    llm_api_key: SecretStr | None = Field(None, validation_alias=AliasChoices("LLM_API_KEY", "MANABOT_LLM_API_KEY"))
    odds_api_key: SecretStr | None = Field(None, validation_alias=AliasChoices("ODDS_API_KEY", "MANABOT_ODDS_API_KEY"))
    live_armed: str = Field("", validation_alias=AliasChoices("MANABOT_LIVE_ARMED"))
    dashboard_token: SecretStr | None = Field(None, validation_alias=AliasChoices("MANABOT_DASHBOARD_TOKEN"))
    data_dir: Path = Field(PROJECT_ROOT / "data", validation_alias=AliasChoices("MANABOT_DATA_DIR"))
    log_level: str = Field("INFO", validation_alias=AliasChoices("MANABOT_LOG_LEVEL"))

    manifold: ManifoldConfig = Field(default_factory=ManifoldConfig)
    risk: RiskConfig = Field(default_factory=RiskConfig)
    strategy: StrategyConfig = Field(default_factory=StrategyConfig)
    discovery: DiscoveryConfig = Field(default_factory=DiscoveryConfig)
    research: ResearchConfig = Field(default_factory=ResearchConfig)
    data: DataConfig = Field(default_factory=DataConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    execution: ExecutionConfig = Field(default_factory=ExecutionConfig)
    schedule: ScheduleConfig = Field(default_factory=ScheduleConfig)
    server: ServerConfig = Field(default_factory=ServerConfig)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "manabot.sqlite3"

    @property
    def live_is_armed(self) -> bool:
        """First of two keys for live trading: the environment must carry the arm phrase."""
        return self.live_armed.strip() == LIVE_ARM_PHRASE

    def public_dict(self) -> dict[str, Any]:
        """Config for display. Never includes secret values."""
        out: dict[str, Any] = {name: getattr(self, name).model_dump() for name in _SECTIONS}
        out["secrets"] = {
            "manifold_api_key": self.manifold_api_key is not None,
            "llm_api_key": self.llm_api_key is not None,
            "odds_api_key": self.odds_api_key is not None,
            "live_armed": self.live_is_armed,
        }
        return out

    def with_overrides(self, overrides: dict[str, dict[str, Any]]) -> "AppConfig":
        """Return a copy with runtime overrides applied and re-validated.

        Raises ``ValueError`` if an override names a non-editable section or an
        unknown field, or violates a bound.
        """
        updates: dict[str, Any] = {}
        for section, values in (overrides or {}).items():
            if section not in RUNTIME_EDITABLE:
                raise ValueError(f"config section '{section}' cannot be changed at runtime")
            if not isinstance(values, dict):
                raise ValueError(f"override for '{section}' must be an object")
            current = getattr(self, section)
            merged = {**current.model_dump(), **values}
            updates[section] = type(current).model_validate(merged)
        return self.model_copy(update=updates)


_SECTIONS = ("manifold", "risk", "strategy", "discovery", "research", "data", "llm", "execution", "schedule", "server")


def load_config(env_file: str | os.PathLike[str] | None = None, **overrides: Any) -> AppConfig:
    """Load configuration from the environment. ``env_file=""`` disables .env loading (tests)."""
    kwargs: dict[str, Any] = dict(overrides)
    if env_file is not None:
        kwargs["_env_file"] = env_file or None
    return AppConfig(**kwargs)
