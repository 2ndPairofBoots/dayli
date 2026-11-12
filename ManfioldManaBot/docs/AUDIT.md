# Audit of the April 2026 bot

What was in the repository before the rebuild, what it did on the real account, and
what happened to each piece. The legacy code is still in `backend/`, `frontend/`,
`config/` and `logs/`; nothing was deleted.

## What it was

| Part | Location | What it did |
|---|---|---|
| Trading loop | `backend/src/core.py` | Polled markets, ran one strategy, sized with Kelly, placed bets |
| Strategy | `backend/src/strategies/base_strategy.py` | `SimpleStrategy`: buy whichever side is priced under 35% |
| API client | `backend/src/api/client.py` | aiohttp client with caching and retries |
| Sizing and limits | `backend/src/risk/kelly.py`, `risk/limits.py` | Fractional Kelly, category and group caps |
| Execution | `backend/src/execution/manager.py` | Market or limit order, JSON file of already-traded keys |
| Logs | `backend/src/logger/` | CSV event logs, optional HTTP upload |
| Dashboard | `frontend/` | Static site published to GitHub Pages |

## Measured result on the real account

Computed from the account's own bet history, fetched read-only from the Manifold API
on 2026-11-11.

| Measure | Value |
|---|---|
| Bets placed through the API | 1,254 |
| Positions held to resolution | 543 |
| Mana staked on those | 38,170 |
| Mana paid out | 31,195 |
| Return on stake | **-18.3%** |
| Win rate | 47.3% |

One caveat on attribution: Manifold marks a bet as API-placed, not which program
placed it. These are all API bets on the account, which is the closest available
proxy for "the bot".

The walk-forward study replays the same rule on 4,866 other markets and gets the same
answer with a larger loss: -36% of stake in the first half of the test window and
-43% in the second, winning 15-17% of its bets (`docs/BACKTEST_RESULTS.md`). The rule
loses money; this is not bad luck.

## Why it lost

**1. The signal contained no information.** `SimpleStrategy` bought any side priced
below 35% and told the sizing code its probability was `max(price, 0.60)`:

```python
if yes_prob < threshold:                      # threshold = 0.35
    return ProposedBet(outcome="YES", p_hat=max(yes_prob, confidence), ...)   # confidence = 0.60
```

So a market at 8% was treated as a 60% proposition. Nothing about the market fed into
that number. Manifold prices in this range are close to calibrated (things priced at
15% happen about 17% of the time), so the bot systematically paid for long shots that
mostly lost.

**2. Bet placement was retried.** `place_bet` went through the same retry loop as
reads: up to three attempts after a timeout or a 5xx. A timeout does not mean the bet
was not placed, so a slow response could produce two or three bets.

**3. Limit orders never expired.** Orders were sent with `limitProb` but without
`expiresMillisAfter`, so any unfilled remainder stayed on the book and could fill days
later at a price that no longer made sense. The limit was also `price +/- 0.02`
unrounded, while the API only accepts whole percentages.

**4. Restart safety was partial.** A JSON file recorded `market:side:strategy` keys
after a successful response. A bet that was placed but whose response was lost was
never recorded. The circuit breaker's daily-loss counter and peak balance lived in
memory, so a restart cleared them.

**5. No exits.** Nothing in the loop sold a position. Every bet was held to resolution.

**6. Limits were incomplete.** There was a category cap, a group cap, and a daily-loss
and drawdown circuit breaker. The creator cap was a placeholder, and there was no
per-event grouping, cash reserve, manual stop or check for stale data.

## Security findings

- The dashboard asked for the Manifold API key in the browser, stored it in
  `localStorage`, and could place bets straight from the page (`frontend/app.js`).
  Any script running on that origin could read the key.
- The Pages workflow copied `backend/logs/*` into the published site, making the full
  bet and decision history public.
- `backend/.venv` (about 10 MB) and two copies of the logs (about 35 MB each) sit in
  the working tree.

The new system keeps keys server-side only, binds its dashboard to loopback, and
publishes nothing.

## What happened to each piece

| Legacy piece | In the new system |
|---|---|
| CPMM fill simulation | Rebuilt in `manabot/manifold/cpmm.py`, extended with the limit-order book and sells, tested against the documented formulas |
| API client | Rebuilt on httpx. Reads retry; writes never do. Read-only unless live trading is authorised |
| Fractional Kelly | Kept as a concept: quarter Kelly on a deliberately pessimistic probability, under hard caps |
| Category and group caps | Kept and extended: per market, per event cluster, per category, plus utilisation, cash reserve and per-cycle limits |
| Idempotency file | Replaced by a write-ahead `orders` table with a unique key, and reconciliation of any order whose outcome is unknown |
| Resolution-risk phrases | Kept as a discovery filter: markets that resolve at the creator's discretion are excluded |
| `SimpleStrategy` | **Not carried over as a trading strategy.** It survives only inside the backtester, as the "legacy rule" baseline |
| Linked-market arbitrage scan | **Not carried over.** It was off by default (`ARB_ENABLED=false`). It treated two markets as the same question when one question's text contained the other's, which also matches the same event with different deadlines |
| Online calibration bins | Replaced by the versioned model registry and the calibration report |
| CSV logs and uploader | Replaced by SQLite plus an append-only audit log; nothing is uploaded |
| GitHub Pages dashboard | Replaced by the local dashboard (`manabot run`). The old site still works on its own and is untouched |
| WebSocket listener | **Not carried over.** The new loop polls; the bot's horizon is days, not seconds |

The three items marked "not carried over" are the only legacy behaviours that no
longer run. The first because it is the measured cause of the losses; the second
because its pairing rule would hedge markets that are not equivalent; the third
because nothing in the new design needs sub-minute data.
