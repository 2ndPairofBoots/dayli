"""Front-end smoke test: run every dashboard view in Node against real API output.

Builds a populated paper-trading state (an open position, a closed one, a pending approval,
a scored forecast, a candidate model), records what the API returns for every request the
dashboard makes, and feeds that to ``dashboard_smoke.mjs``. Skipped when Node is not installed.
"""
import json
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest

from manabot.api.app import STATIC_DIR, create_app
from manabot.bot import Bot
from manabot.config import PROJECT_ROOT

from .conftest import FakeLLM, FakeManifold, make_config, news_transport

PATHS = [
    "/api/status", "/api/overview", "/api/positions", "/api/positions/closed", "/api/transactions", "/api/opportunities", "/api/opportunities?status=pending_approval",
    "/api/markets?limit=40", "/api/performance", "/api/backtest", "/api/research", "/api/research/m-launch", "/api/risk", "/api/config", "/api/models",
    "/api/events?limit=80", "/api/audit?limit=80",
]


async def _populated_bot(tmp_path, monkeypatch) -> tuple[Bot, FakeManifold]:
    manifold = FakeManifold()
    manifold.add_market("m-launch", "Will the Artemis launch happen before March 2027?", prob=0.40, liquidity=2000)
    manifold.add_market("m-gpt", "Will OpenAI release GPT-6 before June 2027?", prob=0.45, liquidity=3000, groupSlugs=["ai"])
    manifold.add_market("m-ipo", "Will Stripe IPO before July 2027?", prob=0.55, liquidity=1500, groupSlugs=["economics"])
    llm = FakeLLM({"Artemis": 0.75, "GPT-6": 0.78, "Stripe": 0.56, "Anthropic": 0.70})
    config = make_config(tmp_path, monkeypatch, risk={"max_new_capital_per_cycle_frac": 0.1})
    study = PROJECT_ROOT / "data" / "backtests" / "study.json"
    if study.exists():  # exercises the backtest panel too when a study has been generated
        (tmp_path / "backtests").mkdir()
        shutil.copy(study, tmp_path / "backtests" / "study.json")
    bot = Bot(config, manifold_transport=manifold.transport, source_transport=news_transport(), llm_provider=llm)

    first = await bot.run_cycle()
    assert first["executed"] == 2, first
    manifold.resolve("m-gpt", "YES")
    manifold.resolve("m-ipo", "NO")
    assert await bot.learning.check_resolutions() == 2

    bot.update_config({"execution": {"approval_mode_paper": "manual"}}, "tester")
    manifold.add_market("m-anthropic", "Will Anthropic IPO before 2028?", prob=0.35, liquidity=2500, groupSlugs=["economics"])
    second = await bot.run_cycle()
    assert second["queued"] == 1, second
    bot.estimation.registry.register("ensemble", {"w_llm": {"1": 0.1, "2": 0.3}}, {"in_sample": True}, notes="test candidate", actor="tester")
    return bot, manifold


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
async def test_every_dashboard_view_renders_real_api_output(tmp_path, monkeypatch):
    bot, manifold = await _populated_bot(tmp_path, monkeypatch)
    fixtures: dict[str, object] = {"__market_id": "m-launch"}
    app = create_app(bot, run_loop=False, token="smoke-test-token-0123456789")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
        for path in PATHS:
            response = await client.get(path)
            assert response.status_code == 200, (path, response.text[:300])
            fixtures[path] = response.json()
    await bot.close()
    bot.store.close()
    assert manifold.posts == []

    # The state the views are about to render is the one this test set up.
    assert len(fixtures["/api/positions"]["positions"]) == 1
    assert len(fixtures["/api/positions/closed"]["positions"]) == 1
    assert len(fixtures["/api/opportunities?status=pending_approval"]["opportunities"]) == 1
    assert fixtures["/api/performance"]["forecast"]["overall"]["n"] == 2

    fixture_file = tmp_path / "fixtures.json"
    fixture_file.write_text(json.dumps(fixtures), encoding="utf-8")
    result = subprocess.run(
        ["node", str(Path(__file__).with_name("dashboard_smoke.mjs")), str(fixture_file), str(STATIC_DIR / "app.js")],
        capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    print(result.stdout.encode("ascii", "replace").decode())  # legacy consoles cannot print every character
    assert result.returncode == 0, result.stdout + result.stderr


def test_dashboard_source_has_no_unsafe_dom_sinks():
    source = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    code = "\n".join(line for line in source.splitlines() if not line.strip().startswith(("*", "//", "/*")))
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert sink not in code, sink
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert "<script src=\"/static/app.js\" defer></script>" in html and html.count("<script") == 1
    assert " style=" not in html and "javascript:" not in html
