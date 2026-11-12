# ManaBot system architecture

How the rebuilt system (the `manabot/` package) is put together and why. For running
it see `docs/OPERATIONS.md`; for the legacy bot see `docs/AUDIT.md`. The March
planning document `docs/ARCHITECTURE.md` describes the old design and is kept as is.

## Design rules

1. **The market price is the starting estimate.** Prices on Manifold are close to
   calibrated and no price-only model beat them out of sample
   (`docs/BACKTEST_RESULTS.md`). The estimate moves away from the price only on
   sourced research, and only partway.
2. **The LLM is an analyst, not a trader.** It reads sources and returns a structured
   analysis and a probability. It has no tools, cannot place orders, and cannot change
   a limit.
3. **Risk limits are enforced in code, after every other decision.** Each limit also
   has a hard ceiling in `manabot/config.py` that no setting can exceed.
4. **Paper trading is the default.** Live orders need two separate authorisations.
5. **Every order is written to disk before it is sent,** and a write is never retried.
6. **Nothing the system learns changes its own behaviour automatically.** Model
   updates are registered as candidates for a person to activate.

## Modules

| Package | Responsibility |
|---|---|
| `manifold/` | API client, response validation, CPMM and limit-book fill maths |
| `discovery/` | Scan markets, apply eligibility filters, categorise, cluster related markets, flag anomalies |
| `research/` | Fetch sources, clean untrusted text, call the LLM, classify evidence, track LLM spend |
| `estimation/` | Combine price, research and (optionally) a statistical model into a probability with an uncertainty; model registry |
| `strategy/` | Expected value, Kelly sizing, entry and exit signals, ranking |
| `risk/` | Kill switch, halts, per-order limit checks |
| `portfolio/` | Positions and cash for paper and live, reconciliation with Manifold, stress tests |
| `execution/` | Paper fills, live orders, write-ahead order log, reconciliation of unknown outcomes |
| `learning/` | Resolution tracking, P&L attribution, calibration, weight proposals |
| `backtest/` | History download, walk-forward study, trading simulator |
| `api/`, `dashboard/` | Local web API and single-page dashboard |
| `db/` | SQLite schema and store |
| `bot.py`, `cli.py` | The cycle that ties it together; command line |

## One trading cycle

Every 15 minutes by default (`schedule.scan_seconds`):

1. **Take the trading lock.** One process per database; a second copy does nothing.
2. **Load the portfolio.** In live mode, first settle any order whose outcome was
   unknown, then compare positions and cash with Manifold.
3. **Check halts.** Kill switch, pause, stale data, API failures, daily loss, drawdown.
4. **Scan.** About 1,000 markets from several search orderings. Eligible means binary,
   mana, CPMM, open, liquid enough, enough traders, and resolved by stated criteria
   rather than the creator's discretion.
5. **Manage held positions.** Refresh research that has gone stale or where the price
   moved, re-estimate, and propose an exit if the edge is gone.
6. **Research candidates** within the day's LLM budget: a cheap screen on the most
   promising markets, then deep research on those where the screen disagrees with the
   price by enough.
7. **Estimate, size and rank.**
8. **Risk-check each proposal,** in rank order, against a per-cycle budget.
9. **Execute or queue.** Paper trades fill automatically. Live trades wait for
   approval in the dashboard unless you change `execution.approval_mode_live`.
10. **Record** the portfolio snapshot and the cycle summary.

Two slower loops refresh prices for held and pending markets, and check tracked
markets for resolutions.

## Research and prompt-injection defence

Market descriptions, comments and news are written by strangers and are treated as
hostile input.

- Text is stripped of markup and invisible characters, truncated, and wrapped in tags
  carrying a random per-request nonce, so content cannot close its own container.
- Instruction-like patterns are detected. A flagged research record gets zero weight
  in the estimate and is shown as flagged in the dashboard.
- Search queries sent to news sources are built from the question and sanitised.
- The model's reply must parse into a fixed schema. Anything else is discarded.
- **The model does not see the market price,** so its estimate is an independent
  signal rather than an echo of the crowd.
- **The model does not decide what counts as fact.** Each evidence item must cite
  source IDs, and code assigns the class: *verified* needs two independent reliable
  domains; a claim with no valid citation is downgraded to *speculation* whatever the
  model called it. Speculation does not raise the research's weight.

Sources today are Google News RSS, Wikipedia and the market's own comments. Comments
count as low-reliability sources.

Cost control: results are cached with a lifetime that depends on how soon the market
closes, the two tiers use different models, and there is a daily dollar budget and
call cap (`research.daily_budget_usd`, `research.max_calls_per_day`). When the budget
is spent, research stops for the day, and a market without current deep research is
not traded.

## Probability estimate

In log-odds:

```
logit(p) = logit(market price)
         + w_llm  * (logit(p_llm)  - logit(market price))
         + w_stat * (logit(p_stat) - logit(market price))      (off by default)
```

`w_llm` starts at 0.15 for a screen and 0.40 for deep research, then is scaled down
for weak evidence, for disagreement between the independent deep samples, and for a
wide stated range. A per-category multiplier can adjust it. It is capped at 0.8.

Each estimate carries an uncertainty `sigma` combining the spread between samples,
evidence quality, and half the size of the shift itself (the weights are guesses, and
the bigger the claimed disagreement with the market, the less it is trusted). The
dashboard shows the components, drivers and assumptions behind every estimate.

## Sizing

For a candidate side at price `q`:

1. Conservative probability: `p_cons = p_side - z * sigma`.
2. The most the side is worth paying: `p_cons / (1 + min_ev_per_mana)`, rounded toward
   the market to a whole percent, because Manifold limit prices are whole percents.
   If that leaves no room above the current price, there is no trade.
3. Kelly fraction at `p_cons`, multiplied by 0.25.
4. Capped by price impact (the order may not move the price more than 4 points, nor
   past the limit from step 2), then by every risk limit.
5. The conservative expected return, annualised over the time to resolution, must
   beat `strategy.hurdle_annual_return` (15%), so capital locked for a year needs a
   larger edge than capital locked for a week.

A market needs deep research (`strategy.min_research_tier = 2`) before it can be
traded. Without an LLM configured the bot scans and monitors and opens nothing.

**Maximum loss.** Only binary CPMM mana markets are traded, bought outright with no
loans. For those the most a position can lose is what was paid for it. The risk
manager refuses anything else ("unsupported market mechanism") instead of assuming
the same holds.

## Risk controls

Checked for every order, in `risk/manager.py`, regardless of what proposed it:

| Control | Default | Hard ceiling |
|---|---|---|
| At risk in one market | 5% of net worth | 10% |
| At risk in one event cluster | 8% | 20% |
| At risk in one category | 25% | 50% |
| Cash that must stay uninvested | 1,000 mana | |
| Total capital at risk | 60% | 90% |
| Open bot positions | 40 | 500 |
| New capital per cycle | 3% | 20% |
| Orders per cycle | 5 | 50 |
| Single order | 250 mana | 5,000 |
| Kelly multiplier | 0.25 | 0.50 |
| Daily loss that halts new entries | 3% | 20% |
| Drawdown that engages the kill switch | 15% | 50% |
| Oldest price an order may use | 120 s | 3,600 s |
| Consecutive API failures that halt entries | 5 | 100 |
| Unexplained balance change that pauses live trading | 2% | 50% |
| Gap between entries in one market | 12 h | |

Also enforced: no order on a resolved, closed, non-binary or non-mana market; no
buying the side opposite to a held position; no second order on a market while an
earlier one is unresolved.

Three levels of stop:

- **Pause** blocks new entries. Positions are still managed and can be exited.
- **Halt** (daily loss, stale data, API failures) is the same, applied automatically.
- **Kill switch** blocks every order, buys and sells. It is engaged by hand or by the
  drawdown limit and stays on until a person releases it.

Positions that were on the account before the bot, or opened by hand, are counted in
every exposure limit and are never sold by the bot.

## Execution

- **Limit orders only.** A buy is sent with a whole-percent limit just past the
  simulated fill price and never past what the side is worth; any unfilled remainder
  expires after 30 seconds, so nothing is left resting on the book.
- **Write-ahead.** The order row is committed, with a unique key, before the request
  is sent.
- **No retries on writes.** A timeout or a 5xx on a write means the outcome is
  unknown. The order is marked `unknown` and the market is locked until
  reconciliation finds the bet on Manifold or establishes that it was never placed.
- **The price must still be there.** If the market moved more than 3 points between
  signal and order, or since an approval was requested, the order is dropped.
- **Fills are verified.** After a live order the bet is read back from the account's
  history, so what is recorded is what Manifold filled. Any unfilled remainder is
  cancelled and the order is recorded as partial.
- **Paper fills** are simulated against the live pool and order book at the moment of
  the decision, and kept in a separate ledger from live positions.

### Live trading authorisation

Both are required, and the second cannot be given from the environment alone:

1. `MANABOT_LIVE_ARMED=I_UNDERSTAND_THIS_TRADES_REAL_MANA` in the environment.
2. The phrase `ENABLE LIVE TRADING` typed into the dashboard or `manabot mode live`.

The shared API client refuses writes by construction. A write-capable client is
created only inside the execution engine and only once both keys are present. If the
environment key is removed, the bot drops back to paper mode at the next cycle.

## State and restart

Everything is in one SQLite database (`data/manabot.sqlite3`, WAL mode): markets,
snapshots, research, estimates, opportunities, orders, positions, portfolio
snapshots, LLM usage, model registry, resolutions, events, and an append-only audit
log. After a restart the bot reads back the mode, kill switch, pause, cooldowns,
pending approvals and unresolved orders, and reconciles before sending anything new.

An OS file lock next to the database allows one trading process at a time. The lock
is released by the operating system when the process ends, including after a crash.

## Learning

- Each resolution is recorded with the bot's first estimate, the market price at that
  time, and the outcome.
- Reports give Brier score and log loss for the bot and for the market on the same
  markets (overall, by category and by research tier), calibration by bin, and P&L by
  strategy and category.
- `manabot models propose` fits ensemble weights to resolved markets. It picks the
  smallest change that is not measurably worse than the best fit, shrinks it toward
  the current weights when data is thin, and registers a **candidate**.
- Activation and rollback are manual, versioned and audited. Nothing in the system
  edits code or risk limits.

## Dashboard and API security

- Bound to `127.0.0.1` by default. Every action needs the `X-Manabot-Token` header.
  When bound to any other address, every read needs it too.
- Requests with an unexpected `Host` header are refused, which blocks DNS rebinding.
  No CORS headers are sent.
- Content-Security-Policy `default-src 'self'`; no inline script or style; all
  external text is rendered as text, never HTML; links are limited to http and https.
- API keys never appear in responses, logs or the audit trail. Log lines are filtered
  for anything shaped like a credential.
- Risk settings can be edited from the dashboard within their hard ceilings. Secrets,
  the LLM provider and the server address cannot.

## Verified against Manifold's documentation (November 2026)

Authentication with `Authorization: Key ...`; 500 requests per minute per IP (the
client stays under 300); `POST /v0/bet` with `limitProb` in whole percents from 0.01
to 0.99 and `expiresMillisAfter`; `POST /v0/bet/cancel/[id]`;
`POST /v0/market/[id]/sell`; reads from `/v0/me`, `/v0/get-user-portfolio`,
`/v0/get-user-contract-metrics-with-contracts`, `/v0/search-markets`,
`/v0/market/[id]`, `/v0/market-probs`, `/v0/bets` and `/v0/comments`. Trading fees
are currently zero; the simulator has a fee setting in case that changes.

## Known limitations

- **No evidence of profitability.** See `docs/BACKTEST_RESULTS.md`.
- **Live order paths have only run against a simulated Manifold.** No real order was
  placed during development, by design. The first live orders should be small and
  manually approved.
- **scikit-learn is not used.** This machine's Windows Application Control policy
  blocks its compiled libraries, so logistic regression and gradient boosting are
  implemented with NumPy in `estimation/learners.py` and tested there.
- **Binary markets only.** Multiple-choice, numeric and other market types are
  scanned past.
- **Correlations are assumed, not estimated.** Stress tests use fixed correlations
  for markets in the same cluster (0.80), the same category (0.25) and otherwise
  (0.05). There is not enough history to measure them.
- **Clustering is by text and topic.** Related markets phrased very differently can
  land in different clusters; the category cap is the backstop.
- **News coverage is whatever Google News RSS and Wikipedia return.** There is no
  paid news feed and no full-article reading.
