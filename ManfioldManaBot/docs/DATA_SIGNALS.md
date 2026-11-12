# Data signals (primary edge source)

ManaBot no longer needs an LLM to trade. Estimates come from external data:

| Source | Needs a key? | What it provides |
|---|---|---|
| **Polymarket** | No | Real-money odds on matching questions |
| **Kalshi** | No | Real-money odds on matching questions |
| **Asset prices** | No | Spot BTC / ETH / S&P / oil / gold (Yahoo, Coinbase) for threshold markets |
| **Sportsbooks** | Yes — `ODDS_API_KEY` from [the-odds-api.com](https://the-odds-api.com) | Consensus H2H odds (overround removed) |

## How a Manifold market gets a probability

1. Search Polymarket (and scan open Kalshi events) for similar questions.
2. Keep a match only if similarity ≥ `data.min_match_score` (default 0.55), deadlines agree, and the claim is not the opposite polarity of the Manifold question.
3. If the market is sports-shaped and `ODDS_API_KEY` is set, try sportsbook consensus.
4. If it looks like “Bitcoin above $X” / “S&P close above Y” and no venue matched, use the spot price (trusted mainly when the threshold is already crossed).
5. The ensemble starts from the Manifold price and moves partway toward the external probability. Match quality and liquidity scale the weight.

No match → no trade (when `strategy.require_data_signal` is true, the default).

## Config

```
ODDS_API_KEY=...                          # optional; enables sportsbooks
MANABOT_DATA__ENABLED=true
MANABOT_DATA__MIN_MATCH_SCORE=0.55
MANABOT_STRATEGY__REQUIRE_DATA_SIGNAL=true
MANABOT_STRATEGY__REQUIRE_RESEARCH=false  # LLM off for trading
```

LLM research can still be turned on later (`MANABOT_RESEARCH__ENABLED=true` plus provider settings); it is optional and not required for entries.

## Honesty

Cross-market prices are a real signal, but:

- Matching can still be wrong. Polarity and deadline checks reduce that; they do not eliminate it.
- Polymarket/Kalshi are not always more correct than Manifold; they are a different crowd with real money.
- Spot-price thresholds without a venue match are crude.
- Sports coverage depends on The Odds API’s free tier and on Manifold listing sports markets the bot can discover.

Paper-trade and compare the bot’s forecasts to the market price on the Performance tab after resolutions. Do not treat early paper P&L as proof of an edge.
