# ManaBot

A data-driven, risk-managed trading system for
[Manifold Markets](https://manifold.markets). It scans markets, pulls probabilities
from Polymarket, Kalshi, asset prices, and (optionally) sportsbooks, sizes positions
with fractional Kelly under hard limits, and trades on paper by default.

> **Status: paper trading on data signals.** The April 2026 bot it replaces returned
> −18.3% on mana staked. Statistical models alone did not beat the market price in
> backtests. The current edge hypothesis is **cross-venue mispricing** (and sportsbook
> / spot thresholds), not an LLM. That has not been proven profitable; paper trading
> forward is the test.

## Quick start

```powershell
python -m venv .venv
.venv\Scripts\pip install -e ".[dev]"
.venv\Scripts\manabot doctor      # checks keys and connectivity, read-only
.venv\Scripts\manabot run         # trading loop + dashboard, paper mode
```

Then open <http://127.0.0.1:8787/>. Actions ask for the token in
`data\dashboard_token.txt`.

To run **24/7 off this laptop for free**, use Oracle Cloud Always Free — steps in
[`docs/OPERATIONS.md`](docs/OPERATIONS.md#free-always-on-hosting-off-your-laptop)
and `deploy/bootstrap-oracle.sh`.

Your existing `.env` works with `MANIFOLD_API_KEY`. Polymarket, Kalshi, and asset
prices need no extra keys. For sportsbook odds, add a free `ODDS_API_KEY` from
[the-odds-api.com](https://the-odds-api.com) — see `.env.example`.

## What it does

| | |
|---|---|
| **Discovery** | Scans ~1,000 markets per cycle; filters for liquidity, traders, clear resolution criteria |
| **Data signals** | Matches Manifold questions to Polymarket / Kalshi; spot prices for thresholds; sportsbooks when keyed; optional live in-play games sync |
| **Estimation** | Market price as prior, shifted toward external odds by match quality; every estimate shows its sources |
| **Sizing** | Quarter Kelly on a conservative probability, after slippage against the real pool |
| **Risk** | Per-market / event / category caps, cash reserve, daily loss and drawdown limits, kill switch |
| **Execution** | Expiring limit orders; write-ahead log; writes never retried; one process per database |
| **Learning** | Tracks forecasts vs outcomes and vs the market price |
| **Dashboard** | Portfolio, positions, opportunities, performance, risk, system |
| **Backtesting** | Walk-forward study on downloaded history (price models only; LLM/data matching not backtested) |

Optional LLM research still exists but is **off by default** and not required to trade.

## Safety

- **Paper trading is the default.** Live trading needs an environment arm phrase *and*
  a typed confirmation; live trades then wait for approval unless you change that.
- **Risk limits are enforced in code** after every other decision.
- **External text is untrusted** for any optional LLM path; data matching is deterministic.
- **No live orders were placed while building this.** Paper fills are simulated only.

## Documentation

| | |
|---|---|
| [docs/OPERATIONS.md](docs/OPERATIONS.md) | Install, run, going live, stops, recovery |
| [docs/DATA_SIGNALS.md](docs/DATA_SIGNALS.md) | Polymarket / Kalshi / prices / sportsbooks |
| [docs/SYSTEM_ARCHITECTURE.md](docs/SYSTEM_ARCHITECTURE.md) | Design and risk controls |
| [docs/BACKTEST_RESULTS.md](docs/BACKTEST_RESULTS.md) | Historical study (price models) |
| [docs/AUDIT.md](docs/AUDIT.md) | Why the April bot lost |

## Commands

```
manabot run | cycle | scan | status | doctor | config
manabot mode [paper|live]        manabot kill [--release]      manabot pause [--release]
manabot report | stress | resolutions
manabot models list|propose|activate|rollback|deactivate
manabot history ... | backtest ... | train-stat
```

## Tests

```powershell
.venv\Scripts\python -m pytest
```
