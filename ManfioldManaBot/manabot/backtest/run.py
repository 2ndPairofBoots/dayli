"""Run the backtest study and write its results.

    python -m manabot.backtest.run --first-test 2026-02-01 --split 2026-05-15 --last-test 2026-09-01

Outputs ``data/backtests/study.json`` (full numbers) and, with ``--report``, a
markdown summary. The report is generated from the numbers; nothing in it is
hand-edited.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .data import DEFAULT_PATH, load_markets
from .engine import run_study

DEFAULT_OUT = Path("data") / "backtests" / "study.json"


def _pct(x: float | None, digits: int = 1) -> str:
    return "n/a" if x is None else f"{x * 100:+.{digits}f}%"


def _ci(pair: list[float] | None) -> str:
    return "n/a" if not pair else f"{pair[0] * 100:+.1f}% to {pair[1] * 100:+.1f}%"


def render_report(study: dict[str, Any]) -> str:
    d, w = study["data"], study["window"]
    lines: list[str] = []
    add = lines.append
    add("# Backtest results")
    add("")
    add(f"Generated {study['generated_at']} by `python -m manabot.backtest.run`. Every number below is copied from")
    add("`data/backtests/study.json`; rerun the command to regenerate it.")
    add("")
    add("## Data")
    add("")
    add(f"- {d['markets']:,} resolved binary mana markets created {d['created_from']} to {d['created_to']}, each with its full bet history.")
    add(f"- {d['snapshots']:,} decision points: every market, every {d['step_days']:g} days while it was open.")
    add(f"- Median liquidity pool: {d['median_liquidity']:,.0f} mana. Only {d['share_liquidity_ge_250'] * 100:.0f}% of markets have 250 mana or more.")
    add(f"- Out-of-sample window: {w['first_test']} to {w['last_test']}, in {w['fold_days']}-day folds. Each fold is trained only on markets")
    add("  that had already resolved before the fold began.")
    add("")
    add("## 1. Does a statistical model beat the market price?")
    add("")
    add("Brier score (lower is better) on out-of-sample decision points. The last column is the model's Brier score minus")
    add("the market's, with a 95% interval from resampling whole markets. A model is only better if the whole interval is below zero.")
    add("")
    for key, title in (("all_test_snapshots", "All out-of-sample decision points"), ("tradeable_snapshots", "Only markets the bot would trade (liquidity 250+, 8+ traders, 300+ volume)")):
        scores = study["models"][key]
        first = next(iter(scores.values()))
        add(f"**{title}** ({first['n_snapshots']:,} points, {first['n_markets']:,} markets)")
        add("")
        add("| Model | Brier | Log loss | Brier vs market | 95% interval | Better than market? |")
        add("|---|---|---|---|---|---|")
        for name, s in scores.items():
            verdict = "-" if name == "market" else ("yes" if s["better_than_market"] else "no")
            add(f"| {name} | {s['brier']:.4f} | {s['log_loss']:.4f} | {s['brier_vs_market']:+.4f} | {s['brier_vs_market_ci95'][0]:+.4f} to {s['brier_vs_market_ci95'][1]:+.4f} | {verdict} |")
        add("")
    add("Shrinkage chosen inside each fold's training data (0 means \"ignore the model, use the market price\"):")
    add("")
    add("| Test fold | Training markets | Test markets | Logistic shrink | GBM shrink |")
    add("|---|---|---|---|---|")
    for f in study["folds"]:
        add(f"| {f['test_start']} to {f['test_end']} | {f['train_markets']:,} | {f['test_markets']:,} | {f['shrink_logistic']:g} | {f['shrink_gbm']:g} |")
    add("")
    add("Market price calibration over the same points:")
    add("")
    add("| Price bin | Points | Mean price | Resolved YES |")
    add("|---|---|---|---|")
    for row in study["calibration"]["market"]:
        add(f"| {row['bin']} | {row['n']:,} | {row['mean_pred']:.3f} | {row['observed']:.3f} |")
    add("")
    add("## 2. Simulated trading")
    add("")
    add(f"Starting bankroll 10,000 mana, live sizing code, slippage paid against rebuilt pools, positions held to resolution unless noted.")
    add(f"Configurations were fixed in advance. \"Selection\" is {w['first_test']} to {w['split']}; \"confirmation\" is {w['split']} to {w['last_test']}.")
    add("ROI is profit divided by mana staked; its interval resamples trades.")
    add("")
    add("| Configuration | Period | Trades | Staked | Profit | ROI | ROI 95% interval | Return on bankroll | Max drawdown | Win rate |")
    add("|---|---|---|---|---|---|---|---|---|---|")
    for row in study["strategies"]:
        for label in ("selection", "confirmation"):
            r = row[label]
            if not r["n_trades"]:
                add(f"| {row['name']} | {label} | 0 | 0 | 0 | n/a | n/a | +0.0% | n/a | n/a |")
                continue
            add(
                f"| {row['name']} | {label} | {r['n_trades']} | {r['staked']:,.0f} | {r['profit']:+,.0f} | {_pct(r['roi'])} | {_ci(r.get('roi_ci95'))} "
                f"| {_pct(r['total_return'], 2)} | {_pct(-r['max_drawdown'], 2)} | {r['win_rate'] * 100:.0f}% |"
            )
    add("")
    add("Full-window detail for each configuration (Sharpe is annualised from per-step equity changes and is unstable at these sample sizes):")
    add("")
    add("| Configuration | Trades | Avg stake | Median stake | Avg days held | Avg utilisation | Sharpe | Final equity |")
    add("|---|---|---|---|---|---|---|---|")
    for row in study["strategies"]:
        r = row["full"]
        if not r["n_trades"]:
            add(f"| {row['name']} | 0 | - | - | - | - | - | {r['final_equity']:,.0f} |")
            continue
        sharpe = "n/a" if r["sharpe"] is None else f"{r['sharpe']:.2f}"
        add(f"| {row['name']} | {r['n_trades']} | {r['avg_stake']:.0f} | {r['median_stake']:.0f} | {r['avg_days_held']:.0f} | {r['avg_utilization'] * 100:.1f}% | {sharpe} | {r['final_equity']:,.0f} |")
    add("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Walk-forward backtest study")
    parser.add_argument("--data", type=Path, default=DEFAULT_PATH)
    parser.add_argument("--first-test", required=True)
    parser.add_argument("--split", required=True)
    parser.add_argument("--last-test", required=True)
    parser.add_argument("--step-days", type=float, default=3.0)
    parser.add_argument("--fold-days", type=int, default=30)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--report", type=Path, default=None, help="also write a markdown summary here")
    args = parser.parse_args(argv)

    markets = load_markets(args.data)
    study = run_study(markets, first_test=args.first_test, last_test=args.last_test, split=args.split, step_days=args.step_days, fold_days=args.fold_days)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(study, indent=1), encoding="utf-8")
    report = render_report(study)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(report, encoding="utf-8")
    print(report)


if __name__ == "__main__":
    main()
