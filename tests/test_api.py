import json

from fastapi.testclient import TestClient

from folio.api import create_app
from tests.conftest import events


def test_auth_session_password_and_logout(client, app):
    assert client.get("/api/portfolio").status_code == 401
    creds = {"email": "Alice@Example.com", "password": "test-password-123"}
    assert client.post("/api/auth/register", json=creds).status_code == 200
    assert "HttpOnly" in client.cookies.get("folio_session", "") or client.cookies.get("folio_session")
    row = app.state.store.one("SELECT * FROM users")
    assert row["email"] == "alice@example.com"
    assert row["password"] != creds["password"]
    assert client.post("/api/auth/register", json=creds).status_code == 409
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/me").status_code == 401
    assert client.post("/api/auth/login", json={**creds, "password": "incorrect-password"}).status_code == 401
    assert client.post("/api/auth/login", json=creds).status_code == 200


def test_response_feedback_persists_switches_clears_and_checks_ownership(client, account, app):
    items = events(client.post("/api/chat", json={"message": "Hello"}))
    identifier = items[-1]["message_id"]
    conversation = items[0]["conversation_id"]
    endpoint = f"/api/messages/{identifier}/feedback"
    for rating in ("up", "up", "down", None):
        assert client.post(endpoint, json={"rating": rating}).json() == {"rating": rating}
        history = client.get(f"/api/conversations/{conversation}").json()
        assert history[-1]["id"] == identifier
        assert history[-1]["feedback"] == rating
    assert client.post(endpoint, json={"rating": "invalid"}).status_code == 422
    user_message = history[0]["id"]
    assert client.post(f"/api/messages/{user_message}/feedback", json={"rating": "up"}).status_code == 404
    with TestClient(app, headers={"X-Folio": "1"}) as bob:
        assert bob.post(endpoint, json={"rating": "up"}).status_code == 401
        bob.post("/api/auth/register", json={"email": "bob@example.com", "password": "test-password-456"})
        assert bob.post(endpoint, json={"rating": "up"}).status_code == 404
    assert client.post(endpoint, json={"rating": "up"}, headers={"Origin": "https://evil.example"}).status_code == 403


def test_csrf_origin_and_security_headers(client, account):
    assert client.post("/api/portfolio/sample", headers={"X-Folio": ""}).status_code == 403
    assert client.post("/api/portfolio/sample", headers={"Origin": "https://evil.example"}).status_code == 403
    response = client.get("/")
    assert response.status_code == 200
    assert "script-src 'self'" in response.headers["content-security-policy"]
    assert response.headers["x-frame-options"] == "DENY"
    assert client.get("/api/portfolio").headers["cache-control"] == "no-store"


def test_sample_demo_and_assets(client):
    assert client.post("/api/auth/demo").status_code == 200
    data = client.get("/api/portfolio").json()
    assert data["sample"] and data["count"] == 6 and data["complete_valuation"]
    for asset in (
        "app.js",
        "style.css",
        "favicon.svg",
        "holdings-template.csv",
        "icons.js",
        "markdown.js",
        "vendor/marked.umd.js",
        "vendor/purify.min.js",
    ):
        assert client.get("/static/" + asset).status_code == 200


def test_connection_sync_timestamps_are_owned_successful_snapshots(client, account, app):
    store = app.state.store
    store.save_snapshot(account["id"], "zerodha", "Zerodha", [])
    store.save_snapshot("another-account", "openalgo", "OpenAlgo", [])
    store.execute("UPDATE snapshots SET created=? WHERE user_id=?", ("2026-12-04T10:00:00+00:00", account["id"]))
    response = client.get("/api/connections").json()
    assert response["zerodha"]["last_sync"] == "2026-12-04T10:00:00+00:00"
    assert response["openalgo"]["last_sync"] is None
    assert client.post("/api/connections/zerodha/sync").status_code == 409
    assert client.get("/api/connections").json()["zerodha"]["last_sync"] == response["zerodha"]["last_sync"]


def test_two_accounts_are_isolated(client, account, app):
    client.post("/api/portfolio/sample")
    response = client.post("/api/chat", json={"message": "Hello"})
    cid = events(response)[0]["conversation_id"]
    alert = client.post("/api/alerts", json={"symbol": "INFY", "condition": "above", "target_price": 1600}).json()
    source = client.get("/api/portfolio").json()["sources"][0]["id"]
    with TestClient(app, headers={"X-Folio": "1"}) as bob:
        bob.post("/api/auth/register", json={"email": "bob@example.com", "password": "test-password-456"})
        assert bob.get("/api/portfolio").json()["count"] == 0
        assert bob.get("/api/conversations/" + cid).status_code == 404
        assert bob.post("/api/chat", json={"message": "Read it", "conversation_id": cid}).status_code == 404
        assert bob.post(f"/api/alerts/{alert['alert_id']}/confirm").status_code == 404
        bob.delete("/api/portfolio/sources/" + source)
        assert bob.get("/api/activity").json() == []
    assert client.get("/api/portfolio").json()["count"] == 6


def test_alert_review_confirmation_and_cancellation(client, account):
    result = client.post("/api/alerts", json={"symbol": "INFY", "condition": "above", "target_price": 1600}).json()
    identifier = result["alert_id"]
    assert result["status"] == "confirmation_required"
    assert client.get("/api/alerts").json()[0]["status"] == "pending"
    assert client.post(f"/api/alerts/{identifier}/confirm").json()["status"] == "active"
    assert client.post(f"/api/alerts/{identifier}/confirm").status_code == 409
    assert client.delete(f"/api/alerts/{identifier}").json()["status"] == "cancelled"


def test_rate_limit_auth(client):
    responses = [
        client.post("/api/auth/login", json={"email": "x@example.com", "password": "incorrect-password"})
        for _ in range(13)
    ]
    assert responses[-1].status_code == 429


def test_connection_secrets_never_leak(client, account, app):
    app.state.store.save_secret(account["id"], "zerodha", "super-secret-broker-token")
    response = client.get("/api/connections")
    assert response.json()["zerodha"]["connected"]
    assert "super-secret" not in response.text
    raw = app.state.store.one("SELECT secret FROM connections")["secret"]
    assert "super-secret" not in raw
    assert app.state.store.secret(account["id"], "zerodha") == "super-secret-broker-token"


def test_missing_integration_and_sample_over_real_import(client, account):
    assert client.post("/api/connections/openalgo/sync").status_code == 409
    assert client.post("/api/connections/zerodha/connect").status_code == 409
    assert client.post("/api/connections/telegram/pair").status_code == 409
    client.post("/api/portfolio/import", json={"name": "Groww", "csv": "Symbol,Quantity\nINFY,10"})
    assert client.post("/api/portfolio/sample").status_code == 409


def test_invalid_and_whitespace_messages(client, account):
    assert client.post("/api/chat", json={"message": " "}).status_code == 422
    assert client.post("/api/chat", json={"message": "x" * 6001}).status_code == 422


def test_no_model_canned_fallback(settings):
    settings.llm_provider = "openrouter"
    settings.openrouter_api_key = ""
    app = create_app(settings)
    with TestClient(app, headers={"X-Folio": "1"}) as client:
        client.post("/api/auth/demo")
        result = events(client.post("/api/chat", json={"message": "What is in my portfolio?"}))
        assert any(e["type"] == "error" and "Configure" in e["message"] for e in result)
        assert not any(e["type"] == "delta" for e in result)
        assert result[-1]["status"] == "failed"


def test_sessions_expire(client, account, app):
    app.state.store.execute("UPDATE sessions SET expires=0")
    assert client.get("/api/me").status_code == 401


def test_existing_session_survives_product_rename(client, account):
    from folio.api import LEGACY_SESSION_COOKIE

    token = client.cookies.get("folio_session")
    client.cookies.clear()
    client.cookies.set(LEGACY_SESSION_COOKIE, token)
    assert client.get("/api/me").json()["id"] == account["id"]
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/me").status_code == 401


def test_job_endpoint_requires_bearer_secret(client, app):
    assert client.post("/jobs/sync-portfolios").status_code == 403
    app.state.settings.job_secret = "a" * 32
    assert client.post("/jobs/sync-portfolios", headers={"Authorization": "Bearer " + "a" * 32}).json() == {
        "results": []
    }


def test_large_body_is_rejected(client, account):
    assert client.post("/api/portfolio/import", content="x" * 1_100_001).status_code == 413


def test_test_fixture_routes_are_not_in_product(client):
    assert client.post("/__test_shutdown").status_code == 404
    assert "/__test_shutdown" not in client.get("/openapi.json").json()["paths"]


def test_activity_does_not_contain_raw_tool_results(client, account):
    client.post("/api/chat", json={"message": "Hello"})
    data = client.get("/api/activity").json()
    assert data[0]["status"] == "completed"
    assert "password" not in json.dumps(data)


def test_zero_price_policy(settings):
    settings.llm_provider = "openrouter"
    settings.openrouter_api_key = "test-key"
    settings.openrouter_model = "some/paid-model"
    assert not settings.model_ready
    settings.openrouter_model = "some/model:free"
    assert settings.model_ready
    settings.llm_provider = "ollama"
    settings.ollama_model = "some-model:cloud"
    assert not settings.model_ready
