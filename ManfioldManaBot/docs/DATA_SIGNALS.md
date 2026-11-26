# Data signals (primary edge source)

ManaBot no longer needs an LLM to trade. Estimates come from external data:

| Source | Needs a key? | What it provides |
|---|---|---|
| **Polymarket** | No | Real-money odds on matching questions |
| **Kalshi** | No | Real-money odds on matching questions |
| **Asset prices** | No | Spot BTC / ETH / S&P / oil / gold (Yahoo, Coinbase) for threshold markets |
| **Sportsbooks** | Yes — `ODDS_API_KEY` from [the-odds-api.com](https://the-odds-api.com) | Consensus H2H odds (overround removed) |
| **Live games (ESPN)** | No | In-play **win probability** from ESPN’s public summary API (~1s refresh) |
| **Live games (Odds API)** | Optional `ODDS_API_KEY` | Sportsbook H2H lines if you want books in addition to ESPN |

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
MANABOT_DATA__LIVE_GAMES_ENABLED=true     # in-play sync + trade loop
MANABOT_DATA__LIVE_GAMES_TRADE=true
MANABOT_SCHEDULE__LIVE_GAMES_SECONDS=300  # how often to poll (uses Odds credits)
MANABOT_STRATEGY__REQUIRE_DATA_SIGNAL=true
MANABOT_STRATEGY__REQUIRE_RESEARCH=false  # LLM off for trading
```

## Live games

Default source is **ESPN win probability** (free, no key). Two loops:

1. **Discover** every `schedule.live_games_seconds` (default 120s): find *new* live
   games and bind Manifold markets once. Already-tracked games are skipped (no re-search).
2. **Win-prob + trade** every `schedule.live_games_winprob_seconds` (default **1s**):
   refresh ESPN winprob for tracked games and trade when it moves by
   `live_games_trade_move` (default 2pts).

In-play probability = latest `winprobability[].homeWinPercentage`. Pre-game (if
`live_games_include_upcoming`) uses DraftKings moneylines from ESPN pickcenter.

Optional Odds API sportsbooks can run alongside. ESPN is unofficial — be polite
with polling; 1s is only on already-tracked live events, not every league scoreboard.

One-shot: `manabot live-games` / `manabot live-games --sync-only`.

LLM research can still be turned on later (`MANABOT_RESEARCH__ENABLED=true` plus provider settings); it is optional and not required for entries.

## Honesty

Cross-market prices are a real signal, but:

- Matching can still be wrong. Polarity and deadline checks reduce that; they do not eliminate it.
- Polymarket/Kalshi are not always more correct than Manifold; they are a different crowd with real money.
- Spot-price thresholds without a venue match are crude.
- Sports coverage depends on The Odds API’s free tier and on Manifold listing sports markets the bot can discover.

Paper-trade and compare the bot’s forecasts to the market price on the Performance tab after resolutions. Do not treat early paper P&L as proof of an edge.
