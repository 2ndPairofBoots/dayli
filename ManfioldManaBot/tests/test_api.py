import json

import httpx
import pytest

from manabot.api.app import TOKEN_HEADER, clean, create_app, resolve_token
from manabot.bot import LIVE_CONFIRM_PHRASE, Bot

from .conftest import FakeLLM, make_config, news_transport

TOKEN = "test-dashboard-token-0123456789"
AUTH = {TOKEN_HEADER: TOKEN}


def _client(bot: Bot, host: str = "testserver") -> httpx.AsyncClient:
    app = create_app(bot, run_loop=False, token=TOKEN)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=f"http://{host}")


@pytest.fixture
async def api(bot: Bot):
    async with _client(bot) as client:
        yield client


# ---- access control -------------------------------------------------------
async def test_reads_are_open_on_loopback_but_every_action_needs_the_token(api, bot):
    assert (await api.get("/api/health")).json()["ok"] is True
    assert (await api.get("/api/status")).status_code == 200

    actions = [
        ("POST", "/api/kill", {"reason": "x"}), ("POST", "/api/kill/release", None), ("POST", "/api/pause", {"reason": "x"}), ("POST", "/api/pause/release", None),
        ("POST", "/api/mode", {"mode": "paper"}), ("PUT", "/api/config", {"changes": {"risk": {"max_order_mana": 10}}}), ("POST", "/api/config/reset", None),
        ("POST", "/api/cycle", None), ("POST", "/api/opportunities/1/approve", None), ("POST", "/api/opportunities/1/reject", None),
        ("POST", "/api/models/propose", None), ("POST", "/api/models/x/activate", None), ("POST", "/api/models/ensemble/rollback", None),
        ("POST", "/api/models/ensemble/deactivate", None), ("POST", "/api/risk/reset-peak", None),
    ]
    for method, path, body in actions:
        for headers in ({}, {TOKEN_HEADER: "wrong"}, {TOKEN_HEADER: ""}, {"Authorization": f"Bearer {TOKEN}"}):
            response = await api.request(method, path, json=body, headers=headers)
            assert response.status_code == 401, (method, path, headers)
    # None of those attempts changed anything.
    assert bot.risk.kill_switch().get("active", False) is False
    assert bot.config.risk.max_order_mana == 250
    assert bot.store.scalar("SELECT COUNT(*) FROM audit_log WHERE actor = 'dashboard'") == 0


async def test_requests_for_an_unknown_host_are_refused(bot):
    async with _client(bot, host="evil.example") as client:
        assert (await client.get("/api/status")).status_code == 400


async def test_reads_need_the_token_when_bound_beyond_loopback(tmp_path, monkeypatch, manifold):
    config = make_config(tmp_path, monkeypatch, server={"host": "0.0.0.0"})
    bot = Bot(config, manifold_transport=manifold.transport, source_transport=news_transport(), llm_provider=FakeLLM())
    async with _client(bot, host="192.168.1.5") as client:
        assert (await client.get("/api/health")).status_code == 200
        assert (await client.get("/api/status")).status_code == 401
        assert (await client.get("/api/status", headers=AUTH)).status_code == 200
    await bot.close()
    bot.store.close()


async def test_a_command_line_host_override_also_tightens_access(tmp_path, monkeypatch, manifold):
    """`manabot run --host 0.0.0.0` must not leave the app believing it is loopback-only."""
    from manabot.cli import with_bind_address

    base = make_config(tmp_path, monkeypatch)
    assert with_bind_address(base, None, None) is base
    assert with_bind_address(base, None, 9000).server.host == "127.0.0.1"

    config = with_bind_address(base, "0.0.0.0", None)
    assert (config.server.host, config.server.port) == ("0.0.0.0", 8787)
    bot = Bot(config, manifold_transport=manifold.transport, source_transport=news_transport(), llm_provider=FakeLLM())
    assert bot.config.server.host == "0.0.0.0"
    async with _client(bot, host="192.168.1.5") as client:
        assert (await client.get("/api/status")).status_code == 401
        assert (await client.get("/api/status", headers={"Host": "localhost"})).status_code == 401
        assert (await client.get("/api/status", headers=AUTH)).status_code == 200
    await bot.close()
    bot.store.close()


async def test_responses_never_contain_secrets(api, bot):
    await bot.run_cycle()
    for path in ("/api/status", "/api/config", "/api/overview", "/api/events", "/api/audit", "/api/positions", "/api/opportunities", "/api/performance", "/api/models"):
        response = await api.get(path)
        assert response.status_code == 200, path
        assert "test-key" not in response.text and "test-llm-key" not in response.text and TOKEN not in response.text, path
    secrets_shown = (await api.get("/api/config")).json()["config"]["secrets"]
    assert secrets_shown == {"manifold_api_key": True, "llm_api_key": True, "odds_api_key": False, "live_armed": False}


async def test_security_headers_are_set(api):
    response = await api.get("/api/health")
    assert response.headers["x-frame-options"] == "DENY" and response.headers["x-content-type-options"] == "nosniff"
    assert "default-src 'self'" in response.headers["content-security-policy"]
    assert "access-control-allow-origin" not in response.headers


def test_token_is_generated_once_and_environment_wins(tmp_path, monkeypatch):
    config = make_config(tmp_path, monkeypatch)
    first = resolve_token(config)
    assert len(first) >= 24 and resolve_token(config) == first
    assert (tmp_path / "dashboard_token.txt").read_text().strip() == first
    monkeypatch.setenv("MANABOT_DASHBOARD_TOKEN", "from-the-environment-0123456789")
    assert resolve_token(make_config(tmp_path, monkeypatch)) == "from-the-environment-0123456789"


def test_non_finite_numbers_become_null():
    import numpy as np

    assert clean({"a": float("nan"), "b": [float("inf"), np.float64(1.5), np.int64(3)], "c": {"d": -float("inf")}}) == {"a": None, "b": [None, 1.5, 3], "c": {"d": None}}


# ---- views ----------------------------------------------------------------
async def test_overview_and_positions_reflect_the_paper_ledger(api, bot):
    await bot.run_cycle()
    overview = (await api.get("/api/overview")).json()
    order = bot.store.one("SELECT * FROM orders")
    assert overview["mode"] == "paper" and overview["positions"] == {"total": 1, "bot": 1, "external": 0}
    assert overview["balance"] == pytest.approx(10_000 - order["filled_amount"])
    assert overview["net_worth"] == pytest.approx(overview["balance"] + overview["position_value"])
    assert overview["limits"]["utilization"]["limit"] == 0.6 and 0 < overview["limits"]["utilization"]["used"] < 1
    assert overview["limits"]["cash_reserve"]["ok"] is True and overview["halts"] == []
    assert len(overview["equity_curve"]) == 1

    positions = (await api.get("/api/positions")).json()["positions"]
    assert len(positions) == 1 and positions[0]["market_id"] == "m-launch" and positions[0]["side"] == "YES"
    assert positions[0]["estimate"]["research_tier"] == 2 and positions[0]["estimate"]["edge_remaining"] > 0

    opportunities = (await api.get("/api/opportunities")).json()["opportunities"]
    assert {o["market_id"]: o["status"] for o in opportunities} == {"m-launch": "executed", "m-ipo": "rejected"}
    assert (await api.get("/api/orders")).json()["orders"][0]["status"] == "filled"
    tx = (await api.get("/api/transactions")).json()
    assert tx["totals"]["n_fills"] >= 1 and tx["totals"]["n_open"] == 1
    assert tx["fills"][0]["kind"] == "buy" and tx["fills"][0]["cash_delta"] < 0
    assert tx["open_holds"][0]["market_id"] == "m-launch" and "net_pnl" in tx["open_holds"][0]
    markets = (await api.get("/api/markets")).json()
    assert {m["id"] for m in markets["markets"]} == {"m-launch", "m-ipo"} and markets["counts"]["eligible"] == 2

    risk = (await api.get("/api/risk")).json()
    assert risk["concentration"]["positions"] == 1 and risk["scenarios"][0]["loss"] == pytest.approx(positions[0]["value"], abs=0.01)


async def test_research_view_shows_sources_evidence_classes_and_reasoning(api, bot):
    await bot.run_cycle()
    body = (await api.get("/api/research/m-launch")).json()
    deep = next(r for r in body["research"] if r["tier"] == 2)
    assert deep["sources"] and deep["evidence"] and 0 < deep["prob"] < 1
    assert {e["class"] for e in deep["evidence"]} >= {"speculation"}  # the model's own guess is labelled as such
    assert body["estimates"][0]["components"] and body["market"]["question"].startswith("Will the Artemis")
    assert (await api.get("/api/research/nope")).status_code == 404
    assert len((await api.get("/api/research")).json()["research"]) >= 3


async def test_viewing_the_dashboard_never_trips_or_clears_a_safety_control(api, bot):
    await bot.run_cycle()
    bot.store.kv_set("paper.peak_net_worth", 50_000.0)  # pretend net worth has fallen 80% from its peak
    overview = (await api.get("/api/overview")).json()
    assert any("drawdown" in h for h in overview["halts"])
    assert bot.risk.kill_switch().get("active", False) is False  # reported, not acted on, by a page load
    await bot.run_cycle()  # the trading loop is what acts on it
    assert bot.risk.kill_switch()["active"] is True


# ---- actions --------------------------------------------------------------
async def test_emergency_stop_and_release(api, bot):
    response = await api.post("/api/kill", json={"reason": "something looks wrong"}, headers=AUTH)
    assert response.status_code == 200 and response.json()["active"] is True
    assert (await api.get("/api/status")).json()["kill_switch"]["reason"] == "something looks wrong"
    summary = await bot.run_cycle()
    assert summary["kill_switch"] is True and summary["executed"] == 0
    assert (await api.post("/api/kill/release", headers=AUTH)).json()["active"] is False
    actions = [r["action"] for r in bot.store.query("SELECT action FROM audit_log WHERE actor = 'dashboard' ORDER BY id")]
    assert actions == ["kill_switch.engaged", "kill_switch.released"]


async def test_manual_approval_through_the_api(tmp_path, monkeypatch, manifold):
    config = make_config(tmp_path, monkeypatch, execution={"approval_mode_paper": "manual"})
    bot = Bot(config, manifold_transport=manifold.transport, source_transport=news_transport(), llm_provider=FakeLLM({"Artemis": 0.75, "Stripe": 0.56}))
    async with _client(bot) as api:
        await bot.run_cycle()
        pending = (await api.get("/api/opportunities", params={"status": "pending_approval"})).json()
        assert pending["approval_mode"] == "manual" and len(pending["opportunities"]) == 1
        opp = pending["opportunities"][0]
        assert opp["details"]["signal"]["market_id"] == "m-launch" and opp["approved_amount"] > 0
        assert (await api.get("/api/status")).json()["pending_approvals"] == 1

        result = (await api.post(f"/api/opportunities/{opp['id']}/approve", headers=AUTH)).json()
        assert result["executed"] is True and 0 < result["filled_amount"] <= opp["approved_amount"] + 1e-6
        again = (await api.post(f"/api/opportunities/{opp['id']}/approve", headers=AUTH)).json()
        assert again["executed"] is False
        assert bot.store.scalar("SELECT COUNT(*) FROM orders") == 1 and manifold.posts == []
    await bot.close()
    bot.store.close()


async def test_config_edits_respect_hard_bounds(api, bot):
    meta = (await api.get("/api/config")).json()["editable"]
    kelly = next(f for f in meta["risk"] if f["name"] == "kelly_multiplier")
    assert kelly["bounds"] == {"gt": 0, "le": 1.0} and kelly["value"] == 0.25 and kelly["kind"] == "number"
    assert next(f for f in meta["execution"] if f["name"] == "approval_mode_live")["choices"] == ["manual", "auto"]
    assert "llm" not in meta and "server" not in meta and "manifold" not in meta

    ok = await api.put("/api/config", json={"changes": {"risk": {"max_order_mana": 80, "kelly_multiplier": 0.1}}}, headers=AUTH)
    assert ok.status_code == 200 and bot.config.risk.max_order_mana == 80 and bot.config.risk.kelly_multiplier == 0.1

    for bad in (
        {"risk": {"kelly_multiplier": 1.1}},  # above the hard ceiling
        {"risk": {"max_position_frac": 1.1}},
        {"risk": {"no_such_setting": 1}},
        {"risk": {"max_order_mana": "lots"}},
        {"server": {"host": "0.0.0.0"}},  # not editable at runtime
        {"llm": {"provider": "none"}},
    ):
        response = await api.put("/api/config", json={"changes": bad}, headers=AUTH)
        assert response.status_code == 422, bad
    assert bot.config.risk.kelly_multiplier == 0.1 and bot.config.risk.max_position_frac == 0.05

    assert (await api.post("/api/config/reset", headers=AUTH)).status_code == 200
    assert bot.config.risk.max_order_mana == 250


async def test_live_mode_cannot_be_enabled_from_the_dashboard_alone(api, bot):
    # Correct phrase, valid token, but the environment is not armed.
    response = await api.post("/api/mode", json={"mode": "live", "confirmation": LIVE_CONFIRM_PHRASE}, headers=AUTH)
    assert response.status_code == 403 and "not armed" in response.json()["detail"]
    assert bot.mode() == "paper"
    assert (await api.get("/api/status")).json()["live"] == {"armed": False, "authorized": False, "blocked_by": (await api.get("/api/status")).json()["live"]["blocked_by"]}


async def test_live_mode_needs_the_typed_phrase_even_when_armed(tmp_path, monkeypatch, manifold):
    config = make_config(tmp_path, monkeypatch, armed=True)
    bot = Bot(config, manifold_transport=manifold.transport, source_transport=news_transport(), llm_provider=FakeLLM())
    async with _client(bot) as api:
        wrong = await api.post("/api/mode", json={"mode": "live", "confirmation": "enable live trading"}, headers=AUTH)
        assert wrong.status_code == 403 and bot.mode() == "paper"
        right = await api.post("/api/mode", json={"mode": "live", "confirmation": LIVE_CONFIRM_PHRASE}, headers=AUTH)
        assert right.status_code == 200 and right.json() == {"mode": "live"}
        assert (await api.get("/api/status")).json()["approval_mode"] == "manual"  # live trades still wait for approval
        assert (await api.post("/api/mode", json={"mode": "paper"}, headers=AUTH)).json() == {"mode": "paper"}
    assert manifold.posts == []
    await bot.close()
    bot.store.close()


async def test_model_versions_can_be_activated_and_rolled_back(api, bot):
    version = bot.estimation.registry.register("ensemble", {"w_llm": {"1": 0.1, "2": 0.3}}, {"note": "test"}, actor="tester")
    listing = (await api.get("/api/models")).json()
    assert listing["active_ensemble"]["version"] == "ensemble-default" and listing["models"][0]["status"] == "candidate"
    assert (await api.post("/api/models/does-not-exist/activate", headers=AUTH)).status_code == 404
    assert (await api.post(f"/api/models/{version}/activate", headers=AUTH)).status_code == 200
    assert (await api.get("/api/models")).json()["active_ensemble"]["params"]["w_llm"]["2"] == 0.3
    assert (await api.post("/api/models/ensemble/rollback", headers=AUTH)).json() == {"restored": "built-in defaults"}
    assert (await api.get("/api/models")).json()["active_ensemble"]["version"] == "ensemble-default"
    assert (await api.post("/api/models/propose", headers=AUTH)).json()["proposed"] is False


async def test_dashboard_page_is_served(api):
    response = await api.get("/")
    assert response.status_code == 200 and "text/html" in response.headers["content-type"]
    assert "<script src=\"/static/app.js\"" in response.text
    assert "onclick=" not in response.text  # no inline handlers: the content security policy forbids them
    assert (await api.get("/static/app.js")).status_code == 200
