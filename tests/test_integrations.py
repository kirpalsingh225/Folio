import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from folio.agent import Model
from folio.api import create_app
from folio.integrations import IntegrationError, openalgo_holdings, zerodha_holdings
from folio.store import Store, token_hash
from folio.tools import Tools
from tests.conftest import ScriptedModel


def transport(monkeypatch, handler):
    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(handler), **kw))


async def test_openalgo_documented_response_keeps_missing_prices_unknown(settings, monkeypatch):
    def handler(request):
        assert request.url.path == "/api/v1/holdings"
        assert json.loads(request.content) == {"apikey": "private-key"}
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {"holdings": [{"symbol": "INFY", "exchange": "NSE", "quantity": 10, "pnl": 100}]},
            },
        )

    settings.openalgo_api_key = "private-key"
    transport(monkeypatch, handler)
    rows = await openalgo_holdings(settings)
    assert rows[0]["last_price"] is None
    assert rows[0]["average_price"] is None


async def test_openalgo_is_scoped_to_configured_owner(settings, monkeypatch):
    settings.openalgo_api_key = "key"
    settings.integration_owner_email = "alice@example.com"

    def handler(request):
        return httpx.Response(200, json={"status": "success", "data": {"holdings": []}})

    transport(monkeypatch, handler)
    store = Store(settings.database_path)
    assert "error" in await Tools(store, settings, "bob", "bob@example.com").sync("openalgo")
    assert (await Tools(store, settings, "alice", "alice@example.com").sync("openalgo"))["status"] == "synced"


async def test_broker_failure_is_sanitized(settings, monkeypatch):
    transport(monkeypatch, lambda request: httpx.Response(403, text="private-token-exposed-by-upstream"))
    with pytest.raises(IntegrationError) as caught:
        await openalgo_holdings(settings)
    assert "private-token" not in str(caught.value)
    with pytest.raises(IntegrationError):
        await zerodha_holdings(settings, "secret")


async def test_zerodha_includes_t1_quantity(settings, monkeypatch):
    transport(
        monkeypatch,
        lambda request: httpx.Response(
            200,
            json={
                "data": [
                    {"tradingsymbol": "INFY", "quantity": 5, "t1_quantity": 2, "average_price": 100, "last_price": 120}
                ]
            },
        ),
    )
    rows = await zerodha_holdings(settings, "token")
    assert rows[0]["quantity"] == 7


async def test_model_stream_uses_real_protocol_and_zero_price_filter(settings, monkeypatch):
    settings.llm_provider = "openrouter"
    settings.openrouter_model = "vendor/model:free"
    settings.openrouter_api_key = "test-key"

    def handler(request):
        data = json.loads(request.content)
        assert data["stream"] is True
        assert {"get_portfolio", "read_tool_result"} <= {entry["function"]["name"] for entry in data["tools"]}
        assert data["provider"]["max_price"] == {"prompt": 0, "completion": 0}
        assert data["provider"]["require_parameters"] is True
        assert data["tool_choice"] == "auto"
        return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"Hello"}}]}\n\ndata: [DONE]\n\n')

    transport(monkeypatch, handler)
    chunks = [chunk async for chunk in Model(settings).stream([{"role": "user", "content": "Hi"}])]
    assert chunks == [{"content": "Hello"}]


async def test_search_preserves_sources_and_marks_external_text(settings, monkeypatch):
    settings.search_provider = "searxng"
    transport(
        monkeypatch,
        lambda request: httpx.Response(
            200,
            json={
                "results": [
                    {"title": "Report", "url": "https://example.com/report", "content": "Untrusted external news"}
                ]
            },
        ),
    )
    result = await Tools(Store(settings.database_path), settings, "a", "a@example.com").call(
        "search_web", {"queries": ["INFY news"], "topic": "news", "recency": "w"}
    )
    assert result["sources"][0]["url"] == "https://example.com/report"
    assert result["untrusted_external_content"]


def test_oauth_state_expiry_binding_and_replay(settings, monkeypatch):
    settings.zerodha_api_key = "key"
    settings.zerodha_api_secret = "secret"
    transport(monkeypatch, lambda request: httpx.Response(200, json={"data": {"access_token": "private-access-token"}}))
    app = create_app(settings, ScriptedModel())
    with TestClient(app, headers={"X-Folio": "1"}) as client:
        user = client.post(
            "/api/auth/register", json={"email": "alice@example.com", "password": "test-password-123"}
        ).json()
        store = app.state.store
        store.execute("INSERT INTO oauth_states VALUES(?,?,?)", (token_hash("state"), user["id"], time.time() + 600))
        response = client.get("/auth/zerodha/callback?request_token=broker-token&state=state", follow_redirects=False)
        assert response.status_code == 303
        assert store.secret(user["id"], "zerodha") == "private-access-token"
        assert client.get("/auth/zerodha/callback?request_token=broker-token&state=state").status_code == 403
        store.execute("INSERT INTO oauth_states VALUES(?,?,?)", (token_hash("expired"), user["id"], 0))
        assert client.get("/auth/zerodha/callback?request_token=broker-token&state=expired").status_code == 403
