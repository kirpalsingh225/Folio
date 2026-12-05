import hashlib
import json
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from folio.api import create_app
from folio.integrations import IntegrationError, openalgo_holdings, openalgo_url
from tests.conftest import ScriptedModel
from tests.test_integrations import transport


def register(client, email="alice@example.com"):
    return client.post("/api/auth/register", json={"email": email, "password": "test-password-123"}).json()


async def public_dns(host):
    return ["93.184.216.34"]


def test_openalgo_account_lifecycle_verifies_before_replacing(settings, monkeypatch):
    monkeypatch.setattr("folio.integrations.public_addresses", public_dns)
    fail = False
    requests = []

    def upstream(request):
        requests.append(request)
        assert request.url.host == "93.184.216.34"
        assert request.headers["host"] == "broker.example.com"
        assert request.extensions["sni_hostname"] == "broker.example.com"
        assert json.loads(request.content)["apikey"] == "private-openalgo-key"
        return httpx.Response(
            403 if fail else 200,
            json={
                "status": "success",
                "data": {"holdings": [{"symbol": "INFY", "quantity": 2, "average_price": 100, "ltp": 120}]},
            },
        )

    transport(monkeypatch, upstream)
    app = create_app(settings, ScriptedModel())
    client = TestClient(app, headers={"X-Folio": "1"})
    alice = register(client)
    client.post("/api/portfolio/sample")
    data = {"base_url": "https://broker.example.com", "api_key": "private-openalgo-key"}
    response = client.post("/api/connections/openalgo", json=data)
    assert response.status_code == 200
    assert response.json()["holdings"] == 1
    assert client.get("/api/connections").json()["openalgo"]["connected"]
    assert "private-openalgo-key" not in client.get("/api/connections").text
    assert "private-openalgo-key" not in app.state.store.one("SELECT secret FROM connections")["secret"]
    snapshots = app.state.store.snapshots(alice["id"])
    assert [row["source"] for row in snapshots] == ["openalgo"]
    assert client.post("/api/connections/openalgo/sync").status_code == 200
    saved = app.state.store.snapshots(alice["id"])
    fail = True
    assert client.post("/api/connections/openalgo", json=data).status_code == 422
    assert app.state.store.snapshots(alice["id"]) == saved
    bob = TestClient(app, headers={"X-Folio": "1"})
    register(bob, "bob@example.com")
    assert not bob.get("/api/connections").json()["openalgo"]["connected"]
    assert bob.post("/api/connections/openalgo/sync").status_code == 409
    bob.delete("/api/connections/openalgo")
    assert app.state.store.secret(alice["id"], "openalgo")
    assert client.delete("/api/connections/openalgo").status_code == 200
    assert not app.state.store.snapshots(alice["id"])
    assert app.state.store.secret(alice["id"], "openalgo") is None


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com",
        "https://localhost",
        "https://127.0.0.1",
        "https://169.254.169.254",
        "https://example.com/api",
        "https://user:pass@example.com",
        "https://example.com:5000",
        "https://example.com?key=secret",
    ],
)
def test_user_supplied_openalgo_rejects_unsafe_origins(url):
    with pytest.raises(IntegrationError):
        openalgo_url(url)


async def test_openalgo_rejects_private_dns_and_redirects(settings, monkeypatch):
    from folio.research import ResearchError

    async def private_dns(host):
        raise ResearchError("Private address")

    monkeypatch.setattr("folio.integrations.public_addresses", private_dns)
    with pytest.raises(IntegrationError):
        await openalgo_holdings(settings, {"base_url": "https://broker.example.com", "api_key": "secret"})
    monkeypatch.setattr("folio.integrations.public_addresses", public_dns)
    requests = []

    def upstream(request):
        requests.append(request)
        return httpx.Response(302, headers={"Location": "https://attacker.example/steal"})

    transport(monkeypatch, upstream)
    with pytest.raises(IntegrationError):
        await openalgo_holdings(settings, {"base_url": "https://broker.example.com", "api_key": "secret"})
    assert len(requests) == 1


def test_zerodha_login_imports_and_disconnect_revokes(settings, monkeypatch):
    settings.zerodha_api_key, settings.zerodha_api_secret = "app-key", "app-secret"
    calls = []

    def upstream(request):
        calls.append(request)
        assert request.headers["x-kite-version"] == "3"
        if request.method == "POST":
            body = parse_qs(request.content.decode())
            assert body["checksum"] == [hashlib.sha256(b"app-keyrequest-tokenapp-secret").hexdigest()]
            return httpx.Response(200, json={"status": "success", "data": {"access_token": "access-token"}})
        if request.method == "GET":
            return httpx.Response(200, json={"status": "success", "data": [{"tradingsymbol": "TCS", "quantity": 1}]})
        return httpx.Response(200, json={"status": "success", "data": True})

    transport(monkeypatch, upstream)
    app = create_app(settings, ScriptedModel())
    client = TestClient(app, headers={"X-Folio": "1"})
    alice = register(client)
    url = client.post("/api/connections/zerodha/connect").json()["url"]
    state = parse_qs(parse_qs(urlsplit(url).query)["redirect_params"][0])["state"][0]
    response = client.get(
        "/auth/zerodha/callback", params={"state": state, "request_token": "request-token"}, follow_redirects=False
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/?broker=connected#connections"
    assert app.state.store.snapshots(alice["id"])[0]["holdings"][0]["symbol"] == "TCS"
    assert (
        client.get("/auth/zerodha/callback", params={"state": state, "request_token": "request-token"}).status_code
        == 403
    )
    assert client.delete("/api/connections/zerodha").json()["broker_session_revoked"]
    assert not app.state.store.secret(alice["id"], "zerodha")
    assert [call.method for call in calls] == ["POST", "GET", "DELETE"]


def test_invalid_credentials_are_not_reflected(client, account):
    response = client.post(
        "/api/connections/openalgo", json={"base_url": "https://broker.example.com", "api_key": "s3cr3t"}
    )
    assert response.status_code == 422
    assert '"input"' not in response.text
    assert "s3cr3t" not in response.text
