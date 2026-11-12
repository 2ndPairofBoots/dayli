# Backtest results: what they show and what they do not

Full tables are in `docs/BACKTEST_RESULTS.generated.md`, produced by the code from
`data/backtests/study.json` (run of 2026-11-12, using the final sizing code). This
page is the interpretation.

**Nothing here shows the system is profitable.** The part of the system that is
supposed to find mispriced markets, LLM research on current news, cannot be
backtested at all. What was tested is the price-only statistical layer and the legacy
rule.

## The study

- 4,866 resolved binary mana markets created October 2025 to August 2026, each with
  its full bet history, downloaded read-only from the Manifold API. Markets with fewer
  than 8 traders were left out.
- 76,047 decision points: each market, every 3 days while it was open, seeing only
  bets placed before that moment.
- Walk-forward: eight test folds from 2026-02-01 to 2026-09-01. Each fold's models are
  trained only on markets that had already resolved before the fold started.
- Trading simulations use the live sizing code, a 10,000 mana bankroll, and pay
  slippage against each market's pool.
- The 18 strategy configurations (17 model-based, plus the legacy rule) were fixed in
  code before the run. The test window is split into a selection period (to
  2026-05-15) and a confirmation period (after).

## Finding 1: the market price is hard to beat with price history alone

Brier score, lower is better, 53,335 out-of-sample decision points on 3,233 markets:

| Forecast | Brier | Difference from market | 95% interval |
|---|---|---|---|
| Market price | 0.1584 | | |
| Platt recalibration | 0.1585 | +0.0001 | -0.0002 to +0.0005 |
| Logistic regression | 0.1603 | +0.0019 | -0.0010 to +0.0045 |
| Logistic, shrunk toward market | 0.1586 | +0.0002 | -0.0002 to +0.0006 |
| Gradient boosting | 0.1606 | +0.0022 | -0.0005 to +0.0047 |
| Gradient boosting, shrunk | 0.1579 | -0.0004 | -0.0011 to +0.0002 |

No model is better than the market: every interval includes zero. The raw models are
worse. The best one improves the score by a quarter of one percent, which is not
distinguishable from nothing, and the same holds on the 1,049 markets liquid enough
for the bot to trade (0.1483 against 0.1488, interval -0.0017 to +0.0007).

The shrinkage chosen inside each fold tells the same story. In five of eight folds
the logistic model's best weight was 0, meaning "ignore the model and use the price".

Manifold prices over this sample are close to calibrated:

| Price | Resolved YES |
|---|---|
| 4.9% | 5.3% |
| 14.5% | 16.7% |
| 24.8% | 23.0% |
| 44.6% | 46.3% |
| 54.8% | 50.0% |
| 75.0% | 76.4% |
| 95.4% | 97.1% |

**Consequence for the design:** the statistical model ships switched off. The market
price is the starting estimate and only sourced research can move it.

## Finding 2: no price-only strategy shows a reliable profit

Return on mana staked, with a 95% interval from resampling trades:

| Strategy | Selection period | Confirmation period |
|---|---|---|
| Gradient boosting, shrunk, 6-point edge | +14.7% (80 trades, -6.9% to +33.9%) | -34.7% (7 trades, -100% to +45.2%) |
| Gradient boosting, raw, 6-point edge | +1.1% (137 trades, -18.3% to +20.5%) | +7.4% (114 trades, -13.4% to +28.3%) |
| Logistic, shrunk, 6-point edge | +29.3% (9 trades, -48.5% to +78.1%) | +5.5% (15 trades, -70.4% to +57.8%) |
| Logistic, raw, 6-point edge | -1.4% (147 trades, -23.8% to +19.8%) | -10.8% (162 trades, -30.2% to +8.6%) |
| Legacy rule (April bot) | -36.3% (108 trades, -72.0% to +6.9%) | -42.9% (108 trades, -70.9% to -5.5%) |

How to read this:

- Every interval for a model-based strategy spans zero. None of these results is
  evidence of an edge.
- The shrunk gradient-boosting strategy looked best in selection (+15%) and lost in
  confirmation on seven trades. That is what picking a winner from noise looks like,
  and it is why the confirmation period exists.
- Raw gradient boosting was positive in both periods in all three of its
  configurations. With 18 configurations tested, intervals this wide, and drawdowns
  of 11% to 16% of the bankroll, that is a reason to keep measuring, not a result.
- The legacy rule is the only strategy with more than one trade whose interval
  excludes zero, and it is negative. The April bot's actual -18.3% points the same way.

## What the backtest cannot tell you

1. **LLM research is untested.** A language model asked today about a market from
   March may already know how it resolved. Any backtest of the research layer would
   leak the answer, so none was run. The only honest test is forward: paper trading
   on markets that have not resolved yet.
2. **Pools are approximated.** Manifold does not publish historical pool sizes. The
   simulator rebuilds each pool from the market's final liquidity and the price at
   the time, so slippage is an estimate. Markets that gained liquidity late look
   deeper early on than they were.
3. **No limit-order book.** Historical resting orders are not available, so fills are
   simulated against the automated market maker alone.
4. **Only resolved markets.** A market created in the window that is still open is
   not in the data. That under-represents long-dated markets, and they may behave
   differently.
5. **Only markets with 8 or more traders at the end.** Selecting on the final trader
   count uses information from after the decision points. It affects which markets
   are in the sample, not what the models see about them.
6. **Thin markets.** The median pool is 100 mana and 39% of markets have 250 or more.
   Median simulated stakes ran from 23 to 101 mana depending on the configuration.
   Even a real edge would be small in absolute terms.
7. **One 7-month window.** Different periods may differ.

## How the system uses these results

- The statistical model is off by default. `manabot train-stat` registers a candidate
  that does nothing until you activate it.
- A market that has only had the cheap screening pass is never traded.
- Whether the research layer adds anything is measured as it runs: `manabot report`
  and the Performance tab compare the bot's forecasts with the market price on the
  same markets, using only markets that have since resolved, and say plainly when
  there are too few to conclude anything.
- Proposed changes to ensemble weights are registered as candidates. They are never
  activated automatically.

## Reproducing

```powershell
manabot history --start 2025-10-01 --end 2026-09-01
manabot backtest --first-test 2026-02-01 --split 2026-05-15 --last-test 2026-09-01 --report docs\BACKTEST_RESULTS.generated.md
```

On the development machine the download took about 15 minutes and the study under
half an hour.
