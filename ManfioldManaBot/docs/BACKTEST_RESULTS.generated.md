# Backtest results

Generated 2026-11-12T03:58:27+00:00 by `python -m manabot.backtest.run`. Every number below is copied from
`data/backtests/study.json`; rerun the command to regenerate it.

## Data

- 4,866 resolved binary mana markets created 2025-10-01 to 2026-08-31, each with its full bet history.
- 76,047 decision points: every market, every 3 days while it was open.
- Median liquidity pool: 100 mana. Only 39% of markets have 250 mana or more.
- Out-of-sample window: 2026-02-01 to 2026-09-01, in 30-day folds. Each fold is trained only on markets
  that had already resolved before the fold began.

## 1. Does a statistical model beat the market price?

Brier score (lower is better) on out-of-sample decision points. The last column is the model's Brier score minus
the market's, with a 95% interval from resampling whole markets. A model is only better if the whole interval is below zero.

**All out-of-sample decision points** (53,335 points, 3,233 markets)

| Model | Brier | Log loss | Brier vs market | 95% interval | Better than market? |
|---|---|---|---|---|---|
| market | 0.1584 | 0.4788 | +0.0000 | +0.0000 to +0.0000 | - |
| platt | 0.1585 | 0.4792 | +0.0001 | -0.0002 to +0.0005 | no |
| logistic | 0.1603 | 0.4851 | +0.0019 | -0.0010 to +0.0045 | no |
| logistic_shrunk | 0.1586 | 0.4795 | +0.0002 | -0.0002 to +0.0006 | no |
| gbm | 0.1606 | 0.4849 | +0.0022 | -0.0005 to +0.0047 | no |
| gbm_shrunk | 0.1579 | 0.4773 | -0.0004 | -0.0011 to +0.0002 | no |

**Only markets the bot would trade (liquidity 250+, 8+ traders, 300+ volume)** (16,833 points, 1,049 markets)

| Model | Brier | Log loss | Brier vs market | 95% interval | Better than market? |
|---|---|---|---|---|---|
| market | 0.1488 | 0.4550 | +0.0000 | +0.0000 to +0.0000 | - |
| platt | 0.1495 | 0.4568 | +0.0006 | +0.0000 to +0.0013 | no |
| logistic | 0.1498 | 0.4578 | +0.0010 | -0.0036 to +0.0056 | no |
| logistic_shrunk | 0.1488 | 0.4548 | -0.0001 | -0.0007 to +0.0006 | no |
| gbm | 0.1512 | 0.4635 | +0.0024 | -0.0021 to +0.0070 | no |
| gbm_shrunk | 0.1483 | 0.4537 | -0.0005 | -0.0017 to +0.0007 | no |

Shrinkage chosen inside each fold's training data (0 means "ignore the model, use the market price"):

| Test fold | Training markets | Test markets | Logistic shrink | GBM shrink |
|---|---|---|---|---|
| 2026-02-01 to 2026-03-03 | 754 | 1,060 | 0.25 | 0.25 |
| 2026-03-03 to 2026-04-02 | 1,145 | 1,137 | 0.25 | 0.5 |
| 2026-04-02 to 2026-05-02 | 1,518 | 1,116 | 0 | 0.25 |
| 2026-05-02 to 2026-06-01 | 1,901 | 1,096 | 0 | 0 |
| 2026-06-01 to 2026-07-01 | 2,206 | 1,170 | 0 | 0 |
| 2026-07-01 to 2026-07-31 | 2,690 | 882 | 0 | 0.25 |
| 2026-07-31 to 2026-08-30 | 3,116 | 827 | 0 | 0.25 |
| 2026-08-30 to 2026-09-01 | 3,409 | 578 | 0.75 | 0.25 |

Market price calibration over the same points:

| Price bin | Points | Mean price | Resolved YES |
|---|---|---|---|
| 0.0-0.1 | 8,038 | 0.049 | 0.053 |
| 0.1-0.2 | 7,323 | 0.145 | 0.167 |
| 0.2-0.3 | 5,839 | 0.248 | 0.230 |
| 0.3-0.4 | 5,385 | 0.350 | 0.328 |
| 0.4-0.5 | 5,123 | 0.446 | 0.463 |
| 0.5-0.6 | 4,834 | 0.548 | 0.500 |
| 0.6-0.7 | 4,269 | 0.653 | 0.659 |
| 0.7-0.8 | 4,178 | 0.750 | 0.764 |
| 0.8-0.9 | 3,887 | 0.848 | 0.844 |
| 0.9-1.0 | 4,459 | 0.954 | 0.971 |

## 2. Simulated trading

Starting bankroll 10,000 mana, live sizing code, slippage paid against rebuilt pools, positions held to resolution unless noted.
Configurations were fixed in advance. "Selection" is 2026-02-01 to 2026-05-15; "confirmation" is 2026-05-15 to 2026-09-01.
ROI is profit divided by mana staked; its interval resamples trades.

| Configuration | Period | Trades | Staked | Profit | ROI | ROI 95% interval | Return on bankroll | Max drawdown | Win rate |
|---|---|---|---|---|---|---|---|---|---|
| logistic_shrunk|edge>=0.03 | selection | 9 | 682 | +200 | +29.3% | -48.5% to +78.1% | +2.00% | -1.41% | 56% |
| logistic_shrunk|edge>=0.03 | confirmation | 18 | 550 | +88 | +16.1% | -54.3% to +67.8% | +0.88% | -1.46% | 44% |
| logistic_shrunk|edge>=0.06 | selection | 9 | 682 | +200 | +29.3% | -48.5% to +78.1% | +2.00% | -1.41% | 56% |
| logistic_shrunk|edge>=0.06 | confirmation | 15 | 507 | +28 | +5.5% | -70.4% to +57.8% | +0.28% | -1.53% | 40% |
| logistic_shrunk|edge>=0.10 | selection | 3 | 295 | +26 | +8.8% | -100.0% to +75.3% | +0.26% | -1.04% | 67% |
| logistic_shrunk|edge>=0.10 | confirmation | 0 | 0 | 0 | n/a | n/a | +0.0% | n/a | n/a |
| logistic|edge>=0.03 | selection | 159 | 11,570 | -60 | -0.5% | -21.3% to +19.9% | -0.60% | -15.21% | 38% |
| logistic|edge>=0.03 | confirmation | 170 | 8,075 | -448 | -5.6% | -24.7% to +14.1% | -4.48% | -11.90% | 42% |
| logistic|edge>=0.06 | selection | 147 | 11,235 | -163 | -1.4% | -23.8% to +19.8% | -1.63% | -17.85% | 39% |
| logistic|edge>=0.06 | confirmation | 162 | 8,615 | -931 | -10.8% | -30.2% to +8.6% | -9.31% | -13.20% | 44% |
| logistic|edge>=0.10 | selection | 119 | 11,120 | +54 | +0.5% | -20.0% to +20.9% | +0.54% | -11.05% | 46% |
| logistic|edge>=0.10 | confirmation | 56 | 4,650 | +803 | +17.3% | -8.7% to +43.4% | +8.03% | -2.95% | 55% |
| gbm_shrunk|edge>=0.03 | selection | 82 | 5,088 | +791 | +15.5% | -5.6% to +35.3% | +7.91% | -2.94% | 60% |
| gbm_shrunk|edge>=0.03 | confirmation | 7 | 144 | -40 | -27.9% | -100.0% to +64.6% | -0.40% | -0.61% | 29% |
| gbm_shrunk|edge>=0.06 | selection | 80 | 5,134 | +754 | +14.7% | -6.9% to +33.9% | +7.54% | -3.30% | 61% |
| gbm_shrunk|edge>=0.06 | confirmation | 7 | 159 | -55 | -34.7% | -100.0% to +45.2% | -0.55% | -0.64% | 29% |
| gbm_shrunk|edge>=0.10 | selection | 22 | 2,687 | +658 | +24.5% | -7.3% to +49.4% | +6.58% | -1.41% | 68% |
| gbm_shrunk|edge>=0.10 | confirmation | 1 | 88 | -88 | -100.0% | -100.0% to -100.0% | -0.88% | -0.88% | 0% |
| gbm|edge>=0.03 | selection | 148 | 12,931 | +397 | +3.1% | -15.9% to +22.9% | +3.97% | -15.68% | 45% |
| gbm|edge>=0.03 | confirmation | 117 | 10,360 | +702 | +6.8% | -14.6% to +27.7% | +7.02% | -16.33% | 50% |
| gbm|edge>=0.06 | selection | 137 | 12,413 | +142 | +1.1% | -18.3% to +20.5% | +1.42% | -15.51% | 46% |
| gbm|edge>=0.06 | confirmation | 114 | 10,275 | +762 | +7.4% | -13.4% to +28.3% | +7.62% | -14.89% | 53% |
| gbm|edge>=0.10 | selection | 129 | 12,423 | +249 | +2.0% | -17.1% to +20.6% | +2.49% | -12.93% | 50% |
| gbm|edge>=0.10 | confirmation | 112 | 11,524 | +1,107 | +9.6% | -9.3% to +29.4% | +11.07% | -11.24% | 62% |
| logistic|edge>=0.06|kelly=0.10 | selection | 155 | 11,388 | -716 | -6.3% | -26.0% to +12.9% | -7.16% | -15.98% | 39% |
| logistic|edge>=0.06|kelly=0.10 | confirmation | 162 | 7,729 | -289 | -3.7% | -22.7% to +14.9% | -2.89% | -8.65% | 44% |
| logistic|edge>=0.06|kelly=0.50 | selection | 146 | 11,558 | +485 | +4.2% | -19.1% to +28.3% | +4.85% | -16.01% | 40% |
| logistic|edge>=0.06|kelly=0.50 | confirmation | 162 | 8,674 | -1,160 | -13.4% | -33.0% to +6.4% | -11.60% | -14.32% | 44% |
| logistic|edge>=0.06|liq>=100 | selection | 237 | 11,740 | -220 | -1.9% | -23.6% to +18.0% | -2.20% | -15.82% | 37% |
| logistic|edge>=0.06|liq>=100 | confirmation | 236 | 9,174 | -1,009 | -11.0% | -29.5% to +8.4% | -10.09% | -14.31% | 44% |
| logistic|edge>=0.06|liq>=1000 | selection | 143 | 11,395 | -64 | -0.6% | -22.0% to +22.0% | -0.64% | -16.91% | 38% |
| logistic|edge>=0.06|liq>=1000 | confirmation | 147 | 8,142 | -753 | -9.2% | -28.9% to +12.7% | -7.53% | -11.60% | 44% |
| logistic|edge>=0.06|exit=edge | selection | 166 | 12,303 | -1,446 | -11.8% | -29.3% to +5.1% | -14.46% | -23.68% | 37% |
| logistic|edge>=0.06|exit=edge | confirmation | 164 | 8,739 | -591 | -6.8% | -25.3% to +12.4% | -5.91% | -10.08% | 45% |
| legacy rule (April bot) | selection | 108 | 10,190 | -3,704 | -36.3% | -72.0% to +6.9% | -37.04% | -42.06% | 15% |
| legacy rule (April bot) | confirmation | 108 | 9,079 | -3,895 | -42.9% | -70.9% to -5.5% | -38.95% | -42.22% | 17% |

Full-window detail for each configuration (Sharpe is annualised from per-step equity changes and is unstable at these sample sizes):

| Configuration | Trades | Avg stake | Median stake | Avg days held | Avg utilisation | Sharpe | Final equity |
|---|---|---|---|---|---|---|---|
| logistic_shrunk|edge>=0.03 | 27 | 46 | 28 | 56 | 1.6% | 1.02 | 10,288 |
| logistic_shrunk|edge>=0.06 | 24 | 50 | 29 | 56 | 1.6% | 0.92 | 10,228 |
| logistic_shrunk|edge>=0.10 | 3 | 98 | 97 | 45 | 0.6% | 0.28 | 10,026 |
| logistic|edge>=0.03 | 288 | 61 | 56 | 63 | 36.8% | -0.59 | 9,122 |
| logistic|edge>=0.06 | 266 | 65 | 58 | 65 | 37.5% | -0.91 | 8,760 |
| logistic|edge>=0.10 | 157 | 91 | 73 | 66 | 36.0% | 0.46 | 10,409 |
| gbm_shrunk|edge>=0.03 | 87 | 60 | 37 | 82 | 14.8% | 1.52 | 10,741 |
| gbm_shrunk|edge>=0.06 | 85 | 62 | 43 | 82 | 15.0% | 1.41 | 10,689 |
| gbm_shrunk|edge>=0.10 | 23 | 121 | 101 | 83 | 9.8% | 1.55 | 10,570 |
| gbm|edge>=0.03 | 214 | 81 | 67 | 80 | 40.0% | 0.13 | 10,208 |
| gbm|edge>=0.06 | 203 | 86 | 70 | 81 | 40.7% | 0.36 | 10,521 |
| gbm|edge>=0.10 | 182 | 96 | 76 | 83 | 41.9% | 0.36 | 10,500 |
| logistic|edge>=0.06|kelly=0.10 | 273 | 61 | 56 | 64 | 36.4% | -0.82 | 8,983 |
| logistic|edge>=0.06|kelly=0.50 | 269 | 66 | 58 | 64 | 36.7% | -0.18 | 9,566 |
| logistic|edge>=0.06|liq>=100 | 418 | 43 | 23 | 60 | 35.3% | -1.03 | 8,676 |
| logistic|edge>=0.06|liq>=1000 | 254 | 68 | 61 | 64 | 36.5% | -0.50 | 9,244 |
| logistic|edge>=0.06|exit=edge | 282 | 64 | 58 | 57 | 37.4% | -1.50 | 8,109 |
| legacy rule (April bot) | 152 | 84 | 66 | 61 | 45.6% | -2.47 | 5,068 |
