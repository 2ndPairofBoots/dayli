# Operating ManaBot

Commands are shown for PowerShell from the project root. `manabot` is
`.venv\Scripts\manabot.exe`; activate the environment first
(`.venv\Scripts\Activate.ps1`) or use the full path.

## Always-on hosting (off your laptop)

Local `manabot run` dies when the PC sleeps. Render/Railway free plans **sleep** — do not use them.

### Option A — Free, no credit card: Enzonic (512 MB)

https://enzonic.com/python — Free Forever, 512 MB RAM / 10 GB disk / 24/7, no card.
ManaBot needs ~110 MB process + ~120 MB SQLite; 512 MB is tight but workable if you
upload a vacuumed DB and do **not** open the dashboard remotely on that host.

1. Create an account at https://enzonic.com/python (email only).
2. New Python 3.12 server. Startup command:

```
pip install -e . && python -m manabot.cli run --host 127.0.0.1
```

3. Upload the project (or git pull), then upload `.env` and `data/manabot.sqlite3`
   via the panel file manager / SFTP. Keep secrets out of git.
4. Stop the laptop bot first so two live instances do not share the Manifold key.
5. Start the server in the panel; check the console for `LIVE mode`.

If the free tier OOMs, upgrade their paid plan or use Option B.

### Option B — Best free VPS (card for ID only): Oracle Always Free

https://signup.cloud.oracle.com/ — Ampere A1 (1 OCPU / 6 GB). Card verifies identity;
Always Free shapes stay $0.

```powershell
.\deploy\watch-and-deploy.ps1
```

Create the VM, paste `~\.ssh\id_ed25519.pub`, put the public IP in `deploy\vm_ip.txt`.
The watcher uploads code + `.env` + DB and starts systemd.

### Option C — Cheap paid always-on (~$4–6/mo)

Any small VPS (Hetzner, DigitalOcean, Linode): Ubuntu + `deploy/bootstrap-oracle.sh`
after `scp` of the project. More reliable than free Discord-style panels.

## Install

```powershell
python -m venv .venv
.venv\Scripts\pip install -e ".[dev]"
Copy-Item .env.example .env      # if you do not already have a .env
manabot doctor
```

Python 3.11 or newer. `requirements.lock.txt` lists the exact versions the tests were
last run against. Your existing `.env` already works: ManaBot reads
`MANIFOLD_API_KEY` from it and ignores the legacy settings.

`manabot doctor` makes two read-only requests and reports what is configured. It
never prints a key.

## Data signals (required for trading)

Trading is driven by external data, not an LLM. Polymarket, Kalshi, and asset prices
work with only `MANIFOLD_API_KEY`. See [DATA_SIGNALS.md](DATA_SIGNALS.md).

For sportsbook odds (NFL/NBA/etc.):

```
ODDS_API_KEY=...     # free tier at https://the-odds-api.com
```

## Optional LLM research

LLM research is off by default and not required to open positions. To enable it later:

```
LLM_API_KEY=...
MANABOT_LLM__PROVIDER=anthropic          # or: openai
MANABOT_LLM__MODEL_FAST=<cheap model>
MANABOT_LLM__MODEL_DEEP=<strong model>
MANABOT_RESEARCH__ENABLED=true
```

## Run

```powershell
manabot run                 # trading loop + dashboard at http://127.0.0.1:8787/
manabot run --no-dashboard  # loop only
manabot cycle               # one cycle, then exit
manabot status              # mode, stops, portfolio, whether a bot process is running
```

Stop it with Ctrl+C. Killing the process is also safe: orders are written to disk
before they are sent, and the next start reconciles anything unfinished.

Only one process can trade on a database. A second `manabot run` or `manabot cycle`
exits with "another ManaBot process is already trading on this database". Read-only
commands, `kill`, `pause` and `mode` work while the bot is running and take effect
at its next check.

### Dashboard

Reading is open on `127.0.0.1`. Every action (approve, stop, change settings, change
mode) asks for the dashboard token once per browser tab. The token is in
`data\dashboard_token.txt`, or set your own with `MANABOT_DASHBOARD_TOKEN`.

| Tab | Shows |
|---|---|
| Overview | Net worth, cash, exposure, P&L, drawdown, limit usage |
| Positions | Open and closed positions with entry, current price, estimate, edge |
| Opportunities | Ranked proposals, why each was traded or blocked, approvals |
| Performance | P&L, forecast accuracy against the market, calibration, backtest summary |
| Research | Research records, sources and evidence for each market |
| Risk | Limits, stress tests, concentration |
| System | Status, settings, model versions, LLM spend, events, audit log |

**Emergency stop** is the red button in the header. It blocks every order until you
release it.

### Keep it running on Windows

```powershell
.\deploy\register-task.ps1            # start at logon, restart if it exits
.\deploy\register-task.ps1 -Remove
```

The task runs `deploy\run-manabot.ps1` as your user, without elevation. Console
output goes to `data\logs\console.log`. `run-manabot.ps1` was run and checked during
development; `register-task.ps1` was syntax-checked but deliberately not executed,
so that nothing was installed on your machine without you doing it.

### Linux and Docker

- `deploy/manabot.service` is a hardened systemd unit with install steps at the top.
- `docker compose up -d --build` builds and runs the container. It publishes the
  dashboard on the host's `127.0.0.1:8787` only. Inside the container the server
  listens on all interfaces, so the dashboard asks for the token for reads as well.
  Read the generated token with
  `docker compose exec manabot cat /data/dashboard_token.txt`.

Neither was run during development: there is no Docker or Linux host on the
development machine. Treat both as starting points to test.

To reach the dashboard from another machine, use an SSH tunnel or a VPN. If you bind
to another address (`manabot run --host 0.0.0.0`), every request needs the token and
the traffic is plain HTTP, so only do it on a network you trust.

## Paper trading

The bot starts in paper mode. On first start the paper account copies your real
balance; from then on it is a separate ledger. Fills are simulated against the real
pool and order book at the time of each decision. Real positions on the account are
shown as "external" and are not touched.

Before considering live trading, let paper mode run until enough positions have
resolved to judge it:

```powershell
manabot report          # P&L and forecast accuracy vs the market
manabot stress          # concentration and stress tests
```

The Performance tab says so when the sample is too small to conclude anything. The
question to answer is whether the bot's forecasts beat the market price on the same
markets, after they resolve. Paper P&L on a few dozen positions is mostly noise.
The backtest gives no reason to assume the answer is yes (`docs/BACKTEST_RESULTS.md`).

## Live games (in-play sports)

Default source is **ESPN win probability** (free). Only **moneyline** Manifold
markets are bound (spreads/props like “win by 8+” are rejected — that mismatch
caused paper losses).

```
MANABOT_DATA__LIVE_GAMES_ENABLED=true
MANABOT_DATA__USE_ESPN_LIVE=true
MANABOT_DATA__LIVE_GAMES_TRADE=true
MANABOT_SCHEDULE__LIVE_GAMES_SECONDS=120
MANABOT_SCHEDULE__LIVE_GAMES_WINPROB_SECONDS=1
```

Trading feedback (`manabot/learning/feedback.py`) runs after resolutions and
tightens match/edge/size when a strategy is losing — it never loosens risk.

## Going live

Live trading places real orders with real mana. Two steps, both required:

1. Add to `.env` and restart the bot:

   ```
   MANABOT_LIVE_ARMED=I_UNDERSTAND_THIS_TRADES_REAL_MANA
   ```

2. Switch the mode and type the confirmation phrase when asked:

   ```powershell
   manabot mode live
   ```

   or use **System -> Controls -> Enable live trading...** in the dashboard. The
   button is disabled until step 1 is done.

By default every live trade then waits for your approval on the Opportunities tab
(`execution.approval_mode_live = manual`). An approval expires after 60 minutes or
if the price moves more than 3 points. Setting the approval mode to `auto` lets the
bot trade unattended within the risk limits; do that only after watching it trade
with approvals.

Suggested first live settings, set on the System tab or in `.env`:

```
MANABOT_RISK__MAX_ORDER_MANA=25
MANABOT_RISK__MAX_NEW_CAPITAL_PER_CYCLE_FRAC=0.01
```

No live order was placed during development. The live paths are tested against a
simulated Manifold only, so watch the first few real orders closely and compare the
Orders list with your Manifold bet history.

To go back: `manabot mode paper`, or remove `MANABOT_LIVE_ARMED` and restart.

## Stops

| Action | Command | Effect |
|---|---|---|
| Emergency stop | `manabot kill --reason "..."` | No orders at all, buys or sells |
| Release | `manabot kill --release` | |
| Pause entries | `manabot pause --reason "..."` | No new positions; exits still happen |
| Resume | `manabot pause --release` | |

The bot engages the emergency stop itself if drawdown from the peak reaches the
limit (15% by default). It will not release it; you do, after deciding whether to
reset the peak ("Reset drawdown high-water mark" under System -> Controls).

New entries also halt automatically, and resume on their own once the condition
clears, on a daily loss of 3%, five consecutive API failures, or stale portfolio
data. An unexplained change in the live account balance sets the pause, and that
stays on until you release it.

## Settings

```powershell
manabot config            # everything in effect, without secrets
```

Three layers, later ones winning: defaults in `manabot/config.py`, then `.env`
(`MANABOT_<SECTION>__<FIELD>`), then changes made on the System tab (stored in the
database, audited, reversible with "Reset to defaults"). Risk settings cannot exceed
the hard ceilings in `manabot/config.py` from any layer; raising a ceiling means
editing that file.

## Models

```powershell
manabot models list
manabot models propose                 # fit ensemble weights to resolved markets -> candidate
manabot models activate <version>
manabot models rollback ensemble       # back to the previous version, or the built-in defaults
manabot models deactivate stat         # turn the statistical model off
manabot train-stat                     # fit the statistical model on downloaded history -> candidate
```

Candidates do nothing until activated. Every activation and rollback is in the audit
log. The statistical model did not beat the market in the backtest, so leaving it off
is the recommended setting.

## Data, logs and backup

| Path | Contents |
|---|---|
| `data\manabot.sqlite3` | All state: positions, orders, research, audit log |
| `data\logs\manabot.jsonl` | Structured log, rotated at 5 MB |
| `data\dashboard_token.txt` | Dashboard token |
| `data\history\` | Downloaded markets for backtesting |
| `data\backtests\study.json` | Last backtest study |

`data\` is ignored by git. To back up, stop the bot and copy `data\manabot.sqlite3`
(while the bot is running, recent changes may still be in the `-wal` file beside it).

## When something goes wrong

- **An order shows `unknown`.** The request failed in a way that does not say whether
  Manifold placed it. The market is locked and the next cycle looks the bet up on
  Manifold and settles the order either way. Nothing to do unless it stays unknown,
  in which case compare with your bet history on Manifold.
- **"Unexpected account activity".** The live balance moved by more than 2% of net
  worth beyond what bot orders and resolutions explain: a manual trade, a loan, a
  bonus, or someone else using the key. New entries are paused until you release the
  pause. If you did not cause it, engage the emergency stop and rotate your API key
  on Manifold.
- **The bot reverted to paper.** The stored mode was live but `MANABOT_LIVE_ARMED`
  was no longer set. Intended.
- **Research stopped.** The daily LLM budget or call cap was reached (System tab), or
  the provider is failing (Events).
- **Dashboard returns "Invalid host header".** You opened it by a name other than
  `127.0.0.1` or `localhost` while it is bound to loopback.

## Tests

```powershell
.venv\Scripts\python -m pytest
```

The suite uses a simulated Manifold, simulated news and a simulated LLM. It makes no
network requests and cannot place an order. The dashboard test needs Node.js and is
skipped without it.
