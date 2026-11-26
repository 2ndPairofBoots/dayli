"""Command line entry point: ``manabot <command>`` (or ``python -m manabot.cli``).

Nothing here can place a live order by itself. ``manabot mode live`` goes through the
same two-key check as the dashboard: the environment must be armed and the operator
must type the confirmation phrase.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any

from .bot import LIVE_CONFIRM_PHRASE, Bot
from .config import AppConfig, ServerConfig, load_config
from .instance import BUSY_MESSAGE
from .logging_setup import setup_logging

ACTOR = "cli"


def _print(obj: Any) -> None:
    print(json.dumps(obj, indent=2, default=str, ensure_ascii=False))


def _bot(config: AppConfig) -> Bot:
    return Bot(config)


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------
def with_bind_address(config: AppConfig, host: str | None, port: int | None) -> AppConfig:
    """Fold ``--host``/``--port`` into the config, so the dashboard's access rules
    (token for reads, allowed Host headers) follow the address it is really bound to."""
    if not host and not port:
        return config
    server = ServerConfig(host=host or config.server.host, port=port or config.server.port)
    return config.model_copy(update={"server": server})


async def cmd_run(config: AppConfig, args: argparse.Namespace) -> int:
    config = with_bind_address(config, args.host, args.port)
    bot = _bot(config)
    if not bot.instance.acquire():
        print(f"Not started: {BUSY_MESSAGE.split(';')[0]} ({config.data_dir}). Stop it first.", flush=True)
        await bot.close()
        return 1
    mode = bot._enforce_mode()
    print(f"ManaBot starting in {mode.upper()} mode. Data directory: {config.data_dir}", flush=True)
    data = bot.data_signals.status()
    if data.get("enabled"):
        sources = [name for name in ("polymarket", "kalshi", "asset_prices", "sportsbook") if data.get(name)]
        print(f"Data signals: {', '.join(sources) or 'none'}.", flush=True)
        if config.strategy.require_data_signal and "sportsbook" in sources and not data.get("sportsbook"):
            print("Sportsbook odds are off until ODDS_API_KEY is set; Polymarket/Kalshi/prices still run.", flush=True)
    elif config.strategy.require_data_signal:
        print("Data signals are disabled but required: the bot will not open new positions.", flush=True)
    if bot.research.available:
        print(f"Optional LLM research enabled ({config.llm.provider}).", flush=True)
    if args.no_dashboard:
        try:
            await bot.run_forever()
        finally:
            await bot.close()
        return 0

    import uvicorn

    from .api.app import create_app, resolve_token

    host, port = config.server.host, config.server.port
    resolve_token(config)  # make sure the token file exists before the server starts
    where = "MANABOT_DASHBOARD_TOKEN in your environment" if config.dashboard_token else str(config.data_dir / "dashboard_token.txt")
    print(f"Dashboard: http://{host}:{port}/   (actions need the token from {where})", flush=True)
    if host not in ("127.0.0.1", "localhost", "::1"):
        print("WARNING: the dashboard is bound to a non-loopback address. Every request needs the token; put it behind a firewall or VPN.", flush=True)
    server = uvicorn.Server(uvicorn.Config(create_app(bot, run_loop=True), host=host, port=port, log_level="warning", access_log=False))
    await server.serve()
    return 0


async def cmd_cycle(config: AppConfig, args: argparse.Namespace) -> int:
    bot = _bot(config)
    try:
        summary = await bot.run_cycle()
    finally:
        await bot.close()
    _print(summary)
    return 1 if summary.get("error") else 0


async def cmd_scan(config: AppConfig, args: argparse.Namespace) -> int:
    bot = _bot(config)
    try:
        result = await bot.discovery.scan()
        top = bot.discovery.research_queue(limit=args.top)
    finally:
        await bot.close()
    print(f"fetched {result.fetched}, eligible {result.eligible}, flagged {result.flagged}, new {result.new}")
    for m in top:
        print(f"  {m['prob'] * 100:5.1f}%  liq {m['total_liquidity']:>7.0f}  score {m['discovery_score']:5.2f}  [{m['category']}] {m['question'][:90]}")
    return 0


async def cmd_status(config: AppConfig, args: argparse.Namespace) -> int:
    bot = _bot(config)
    try:
        status = bot.status()
        status["bot_process_running"] = bot.instance.held_elsewhere()
        try:
            state = await bot.portfolio.load(bot.mode(), observe=True)
            status["portfolio"] = {
                "mode": state.mode, "balance": round(state.balance, 2), "net_worth": round(state.net_worth, 2), "at_risk": round(state.at_risk, 2),
                "utilization": round(state.utilization, 4), "drawdown": round(state.drawdown, 4), "positions": len(state.positions), "bot_positions": len(state.bot_positions),
                "unrealized_pnl": round(state.unrealized_pnl, 2), "realized_pnl": round(state.realized_pnl, 2),
            }
        except Exception as exc:  # status must still print when Manifold is unreachable
            status["portfolio"] = {"error": f"{type(exc).__name__}: {exc}"}
    finally:
        await bot.close()
    _print(status)
    return 0


async def cmd_doctor(config: AppConfig, args: argparse.Namespace) -> int:
    """Read-only checks that the installation can do its job."""
    bot = _bot(config)
    ok = True

    def line(passed: bool | None, text: str) -> None:
        nonlocal ok
        if passed is False:
            ok = False
        print(f"  [{'ok' if passed else 'info' if passed is None else 'FAIL'}] {text}")

    try:
        line(True, f"database: {config.db_path}")
        line(config.manifold_api_key is not None, "MANIFOLD_API_KEY is set" if config.manifold_api_key else "MANIFOLD_API_KEY is not set (needed to read your account)")
        if config.manifold_api_key is not None:
            try:
                me = await bot.client.get_me()
                line(True, f"Manifold account reachable: @{me.username}, balance {me.balance:,.0f} mana (read-only request)")
            except Exception as exc:
                line(False, f"Manifold account not reachable: {type(exc).__name__}: {exc}")
        try:
            markets = await bot.client.search_markets(limit=1)
            line(bool(markets), "Manifold public API reachable")
        except Exception as exc:
            line(False, f"Manifold public API not reachable: {type(exc).__name__}: {exc}")
        data = bot.data_signals.status()
        if data.get("enabled"):
            bits = []
            if data.get("polymarket"):
                bits.append("Polymarket")
            if data.get("kalshi"):
                bits.append("Kalshi")
            if data.get("asset_prices"):
                bits.append("asset prices")
            if data.get("sportsbook"):
                bits.append("sportsbooks")
            elif config.data.use_sportsbook:
                bits.append("sportsbooks off (set ODDS_API_KEY)")
            if data.get("live_games"):
                src = []
                if data.get("espn_live"):
                    src.append("ESPN winprob")
                if data.get("sportsbook"):
                    src.append("Odds API")
                bits.append("live games ON (" + ", ".join(src or ["configured"]) + ")")
            elif config.data.live_games_enabled:
                bits.append("live games armed but no source (enable ESPN or ODDS_API_KEY)")
            line(True, "data signals: " + ", ".join(bits))
        else:
            line(False if config.strategy.require_data_signal else None, "data signals disabled")
        if bot.research.available:
            line(True, f"optional LLM research: {config.llm.provider} ({config.llm.model_fast} / {config.llm.model_deep}), daily budget ${config.research.daily_budget_usd:.2f}")
        else:
            line(None, "LLM research off (not required; trading uses Polymarket/Kalshi/prices/sports odds)")
        line(None, f"trading mode: {bot.mode()}; live armed in environment: {'yes' if config.live_is_armed else 'no'}")
        line(None, f"entry rules: require_data_signal={config.strategy.require_data_signal}, require_research={config.strategy.require_research}")
        kill = bot.risk.kill_switch()
        line(None if not kill.get("active") else False, "kill switch: " + ("ENGAGED: " + str(kill.get("reason")) if kill.get("active") else "off"))
        try:
            import fastapi  # noqa: F401
            import uvicorn  # noqa: F401

            line((__import__("manabot.api.app", fromlist=["STATIC_DIR"]).STATIC_DIR / "index.html").exists(), "dashboard files present")
        except ImportError as exc:
            line(False, f"dashboard dependencies missing: {exc}")
    finally:
        await bot.close()
    print("All checks passed." if ok else "Some checks failed.")
    return 0 if ok else 1


async def cmd_mode(config: AppConfig, args: argparse.Namespace) -> int:
    bot = _bot(config)
    try:
        if not args.mode:
            ok, why = bot.execution.live_authorized()
            print(f"mode: {bot.mode()}   live armed: {config.live_is_armed}   live authorised: {ok}{'' if ok else ' (' + why + ')'}")
            return 0
        if args.mode == "paper":
            bot.set_mode("paper", ACTOR)
            print("Paper trading.")
            return 0
        print("This enables LIVE trading: real orders with real mana on your Manifold account.")
        print(f"Type the phrase exactly to confirm: {LIVE_CONFIRM_PHRASE}")
        try:
            phrase = input("> ")
        except EOFError:
            phrase = ""
        try:
            bot.set_mode("live", ACTOR, phrase)
        except PermissionError as exc:
            print(f"Refused: {exc}")
            return 1
        print(f"Live trading enabled. Approval mode for live trades: {config.execution.approval_mode_live}.")
        return 0
    finally:
        await bot.close()


async def cmd_kill(config: AppConfig, args: argparse.Namespace) -> int:
    bot = _bot(config)
    try:
        if args.release:
            bot.risk.release_kill_switch(ACTOR)
            print("Kill switch released.")
        else:
            bot.risk.engage_kill_switch(args.reason or "engaged from the command line", ACTOR)
            print("Kill switch engaged. No orders will be placed until it is released (manabot kill --release).")
    finally:
        await bot.close()
    return 0


async def cmd_pause(config: AppConfig, args: argparse.Namespace) -> int:
    bot = _bot(config)
    try:
        bot.risk.set_pause(not args.release, args.reason or ("resumed" if args.release else "paused") + " from the command line", ACTOR)
        print("New entries resumed." if args.release else "New entries paused. Existing positions are still managed.")
    finally:
        await bot.close()
    return 0


async def cmd_models(config: AppConfig, args: argparse.Namespace) -> int:
    bot = _bot(config)
    try:
        registry = bot.estimation.registry
        if args.action == "list":
            version, _ = bot.estimation.ensemble_params()
            print(f"active ensemble: {version}   active statistical model: {(registry.active('stat') or {}).get('version', 'off')}")
            for m in registry.list():
                print(f"  {m['version']:<34} {m['kind']:<9} {m['status']:<10} {m['notes'][:70]}")
        elif args.action == "activate":
            if not args.target:
                print("usage: manabot models activate VERSION")
                return 2
            registry.activate(args.target, ACTOR)
            print(f"activated {args.target}")
        elif args.action == "rollback":
            print(f"restored: {registry.rollback(args.target or 'ensemble', ACTOR)}")
        elif args.action == "deactivate":
            registry.deactivate(args.target or "stat", ACTOR)
            print(f"{args.target or 'stat'} model turned off")
        elif args.action == "propose":
            _print(bot.learning.propose_ensemble_weights(ACTOR))
    except ValueError as exc:
        print(f"error: {exc}")
        return 1
    finally:
        await bot.close()
    return 0


async def cmd_report(config: AppConfig, args: argparse.Namespace) -> int:
    bot = _bot(config)
    try:
        _print({"trading": bot.learning.trading_report(args.mode or bot.mode()), "forecast": bot.learning.forecast_report()})
    finally:
        await bot.close()
    return 0


async def cmd_live_games(config: AppConfig, args: argparse.Namespace) -> int:
    """One-shot in-play sports sync (and trade if live_games_trade is on)."""
    bot = _bot(config)
    try:
        if not bot.data_signals.live_games_active:
            print("Live games sync is off. Set MANABOT_DATA__LIVE_GAMES_ENABLED=true (ESPN is free by default).")
            return 1
        summary = await bot.run_live_games(sync_only=bool(args.sync_only))
        _print(summary)
        return 0 if not summary.get("error") else 1
    finally:
        await bot.close()



async def cmd_stress(config: AppConfig, args: argparse.Namespace) -> int:
    from .portfolio.stress import stress_report

    bot = _bot(config)
    try:
        _print(stress_report(await bot.portfolio.load(bot.mode(), observe=True)))
    finally:
        await bot.close()
    return 0


async def cmd_resolutions(config: AppConfig, args: argparse.Namespace) -> int:
    bot = _bot(config)
    try:
        if not bot.instance.acquire():  # settling positions changes the ledger; the running bot does this itself
            print(f"Skipped: {BUSY_MESSAGE.split(';')[0]}. It records resolutions on its own schedule.")
            return 1
        print(f"recorded {await bot.learning.check_resolutions(limit=args.limit)} newly resolved markets")
    finally:
        await bot.close()
    return 0


async def cmd_train_stat(config: AppConfig, args: argparse.Namespace) -> int:
    from .backtest.data import load_markets
    from .backtest.engine import fit_final_model

    markets = load_markets(args.data) if args.data else load_markets()
    params, summary = fit_final_model(markets, shrink=args.shrink)
    bot = _bot(config)
    try:
        version = bot.estimation.registry.register(
            "stat", params, summary, actor=ACTOR,
            notes=f"Logistic model on {len(markets)} resolved markets, shrink {args.shrink}. Did not beat the market price out of sample; candidate only.",
        )
    finally:
        await bot.close()
    _print(summary)
    print(f"Registered {version} as a CANDIDATE. It has no effect unless you activate it (manabot models activate {version}).")
    print("In the walk-forward study no statistical model beat the market price out of sample, so activating it is not recommended.")
    return 0


def cmd_config(config: AppConfig, args: argparse.Namespace) -> int:
    _print(config.public_dict())
    return 0


# --------------------------------------------------------------------------
# entry point
# --------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="manabot", description="Research-driven, risk-managed trading system for Manifold Markets.")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="run the trading loop and the dashboard")
    run.add_argument("--no-dashboard", action="store_true")
    run.add_argument("--host")
    run.add_argument("--port", type=int)

    sub.add_parser("cycle", help="run one trading cycle and print its summary")
    scan = sub.add_parser("scan", help="scan markets only (no research, no trading)")
    scan.add_argument("--top", type=int, default=20)
    sub.add_parser("status", help="print system and portfolio status")
    sub.add_parser("doctor", help="check keys, connectivity and installation (read-only)")
    sub.add_parser("config", help="print the effective configuration (never prints secrets)")

    mode = sub.add_parser("mode", help="show or change the trading mode")
    mode.add_argument("mode", nargs="?", choices=["paper", "live"])

    kill = sub.add_parser("kill", help="engage or release the emergency stop")
    kill.add_argument("--release", action="store_true")
    kill.add_argument("--reason", default="")
    pause = sub.add_parser("pause", help="pause or resume new entries (positions are still managed)")
    pause.add_argument("--release", action="store_true")
    pause.add_argument("--reason", default="")

    models = sub.add_parser("models", help="list, activate, roll back or propose model versions")
    models.add_argument("action", choices=["list", "activate", "rollback", "deactivate", "propose"])
    models.add_argument("target", nargs="?", help="version (activate) or kind: ensemble | stat (rollback, deactivate)")

    report = sub.add_parser("report", help="trading results and forecast accuracy")
    report.add_argument("--mode", choices=["paper", "live"])
    live_games = sub.add_parser("live-games", help="sync in-play sportsbook odds to Manifold and optionally trade")
    live_games.add_argument("--sync-only", action="store_true", help="match and record signals without placing trades")
    sub.add_parser("stress", help="concentration and stress-test report for the current portfolio")
    resolutions = sub.add_parser("resolutions", help="check tracked markets for resolutions and settle paper positions")
    resolutions.add_argument("--limit", type=int, default=200)

    train = sub.add_parser("train-stat", help="fit the statistical model on downloaded history and register it as a candidate")
    train.add_argument("--data", default=None)
    train.add_argument("--shrink", type=float, default=0.25)

    sub.add_parser("history", help="download resolved markets for backtesting (pass --start/--end; see --help)", add_help=False)
    sub.add_parser("backtest", help="run the walk-forward study (pass --first-test/--split/--last-test; see --help)", add_help=False)
    return parser


ASYNC_COMMANDS = {
    "run": cmd_run, "cycle": cmd_cycle, "scan": cmd_scan, "status": cmd_status, "doctor": cmd_doctor, "mode": cmd_mode, "kill": cmd_kill, "pause": cmd_pause,
    "models": cmd_models, "report": cmd_report, "live-games": cmd_live_games, "stress": cmd_stress, "resolutions": cmd_resolutions, "train-stat": cmd_train_stat,
}


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")  # market questions contain characters legacy consoles cannot print

    # These two have their own argument parsers; hand the rest of the line straight to them.
    if argv and argv[0] == "history":
        from .backtest.data import main as history_main

        history_main(argv[1:])
        return 0
    if argv and argv[0] == "backtest":
        from .backtest.run import main as backtest_main

        backtest_main(argv[1:])
        return 0

    args = build_parser().parse_args(argv)
    config = load_config()
    if args.command == "config":
        return cmd_config(config, args)
    setup_logging(config.log_level, config.data_dir / "logs" if args.command == "run" else None)
    try:
        return asyncio.run(ASYNC_COMMANDS[args.command](config, args))
    except KeyboardInterrupt:
        print("Stopped.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
