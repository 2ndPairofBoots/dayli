import httpx
import pytest
from pydantic import ValidationError

from manabot.config import LIVE_ARM_PHRASE, RiskConfig, load_config
from manabot.manifold.client import AmbiguousWriteError, ManifoldAPIError, ManifoldClient, WritesDisabledError
from manabot.manifold.models import Market

from .conftest import FakeManifold, make_config


# ---- client ---------------------------------------------------------------
async def test_read_only_client_refuses_writes_without_sending_anything(manifold: FakeManifold):
    client = ManifoldClient("test-key", transport=manifold.transport)
    with pytest.raises(WritesDisabledError):
        await client.place_bet("m-launch", "YES", 10, limit_prob=0.5)
    with pytest.raises(WritesDisabledError):
        await client.sell_shares("m-launch", "YES", 5)
    with pytest.raises(WritesDisabledError):
        await client.cancel_bet("bet-1")
    assert manifold.requests == []
    await client.close()


@pytest.mark.parametrize("failure", ["500", "timeout"])
async def test_writes_are_never_retried(manifold: FakeManifold, failure: str):
    manifold.post_failure = failure
    client = ManifoldClient("test-key", allow_writes=True, transport=manifold.transport)
    with pytest.raises(AmbiguousWriteError):
        await client.place_bet("m-launch", "YES", 10, limit_prob=0.5)
    assert manifold.posts == ["/v0/bet"]  # exactly one attempt
    await client.close()


async def test_rejected_write_is_a_definite_failure(manifold: FakeManifold):
    manifold.post_failure = "400"
    client = ManifoldClient("test-key", allow_writes=True, transport=manifold.transport)
    with pytest.raises(ManifoldAPIError) as err:
        await client.place_bet("m-launch", "YES", 10, limit_prob=0.5)
    assert err.value.status == 400
    assert not isinstance(err.value, AmbiguousWriteError)
    await client.close()


async def test_reads_are_retried_then_succeed(manifold: FakeManifold, monkeypatch: pytest.MonkeyPatch):
    async def no_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr("manabot.manifold.client.asyncio.sleep", no_sleep)
    manifold.get_failures = 2
    client = ManifoldClient("test-key", transport=manifold.transport)
    market = await client.get_market("m-launch")
    assert market.id == "m-launch"
    assert client.consecutive_failures == 0
    assert len(manifold.requests) == 3
    await client.close()


async def test_limit_price_is_sent_as_a_whole_percent(manifold: FakeManifold):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        seen.update(json.loads(request.content))
        return manifold.handler(request)

    client = ManifoldClient("test-key", allow_writes=True, transport=httpx.MockTransport(handler))
    await client.place_bet("m-launch", "YES", 10, limit_prob=0.4567, expires_millis_after=30_000)
    assert seen["limitProb"] == 0.46
    assert seen["expiresMillisAfter"] == 30_000
    with pytest.raises(ValueError):
        await client.place_bet("m-launch", "YES", 10, limit_prob=0.999)
    with pytest.raises(ValueError):
        await client.place_bet("m-launch", "MAYBE", 10)
    await client.close()


async def test_api_key_is_only_sent_where_needed(manifold: FakeManifold):
    headers = []

    def handler(request: httpx.Request) -> httpx.Response:
        headers.append((request.url.path, request.headers.get("Authorization")))
        return manifold.handler(request)

    client = ManifoldClient("test-key", transport=httpx.MockTransport(handler))
    await client.get_market("m-launch")
    await client.search_markets("launch")
    await client.get_me()
    assert headers[0][1] is None and headers[1][1] is None
    assert headers[2] == ("/v0/me", "Key test-key")
    await client.close()


def test_malformed_market_payloads_are_rejected_or_neutralised():
    with pytest.raises(ValidationError):
        Market.model_validate({"question": "no id"})
    m = Market.model_validate({"id": "x", "probability": 7, "pool": {"YES": -5, "NO": 3}, "p": "nan", "closeTime": 1_800_000_000_000, "question": 12})
    assert m.probability is None and m.pool is None and m.p is None
    assert m.close_time == 1_800_000_000 and m.question == ""
    assert not m.has_pool


# ---- config ---------------------------------------------------------------
def test_defaults_are_paper_safe(tmp_path, monkeypatch):
    cfg = make_config(tmp_path, monkeypatch)
    assert not cfg.live_is_armed
    assert cfg.execution.approval_mode_live == "manual"
    assert cfg.risk.max_position_frac == 0.05
    assert cfg.risk.min_cash_reserve == 1000
    assert cfg.server.host == "127.0.0.1"


@pytest.mark.parametrize("field,value", [("max_position_frac", 0.11), ("kelly_multiplier", 0.51), ("max_utilization_frac", 0.95), ("max_drawdown_frac", 0.6)])
def test_risk_ceilings_cannot_be_exceeded(field, value):
    with pytest.raises(ValidationError):
        RiskConfig(**{field: value})


def test_runtime_overrides_are_validated_and_scoped(tmp_path, monkeypatch):
    cfg = make_config(tmp_path, monkeypatch)
    assert cfg.with_overrides({"risk": {"max_position_frac": 0.03}}).risk.max_position_frac == 0.03
    with pytest.raises(ValueError):
        cfg.with_overrides({"risk": {"max_position_frac": 0.5}})
    with pytest.raises(ValueError):
        cfg.with_overrides({"risk": {"no_such_limit": 1}})
    for locked in ("server", "llm", "manifold"):
        with pytest.raises(ValueError):
            cfg.with_overrides({locked: {}})


def test_environment_cannot_raise_a_ceiling(tmp_path, monkeypatch):
    monkeypatch.setenv("MANABOT_RISK__KELLY_MULTIPLIER", "0.9")
    with pytest.raises(ValidationError):
        make_config(tmp_path, monkeypatch)


def test_live_arming_needs_the_exact_phrase(tmp_path, monkeypatch):
    monkeypatch.setenv("MANABOT_LIVE_ARMED", "true")
    assert not load_config(env_file="").live_is_armed
    monkeypatch.setenv("MANABOT_LIVE_ARMED", LIVE_ARM_PHRASE)
    assert load_config(env_file="").live_is_armed


def test_public_config_never_contains_secret_values(tmp_path, monkeypatch):
    cfg = make_config(tmp_path, monkeypatch)
    dumped = str(cfg.public_dict()) + repr(cfg)
    assert "test-key" not in dumped and "test-llm-key" not in dumped
    assert cfg.public_dict()["secrets"]["manifold_api_key"] is True


def test_llm_models_must_be_named_when_a_provider_is_set(tmp_path, monkeypatch):
    with pytest.raises(ValidationError):
        make_config(tmp_path, monkeypatch, llm={"provider": "anthropic"})
