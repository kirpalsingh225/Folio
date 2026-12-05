import base64
import hashlib
import json
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from folio.api import create_app
from folio.store import token_hash


@pytest.fixture
def google_client(settings, monkeypatch):
    settings.auth_provider = "supabase_google"
    settings.supabase_url = "https://example.supabase.co"
    settings.supabase_publishable_key = SecretStr("test-publishable-key")
    original = httpx.Client
    requests = []
    state = {"ready": True, "identity": "google-id", "verified": True, "email": "alice@example.com", "fail": False}

    def handler(request):
        requests.append(request)
        if state["fail"]:
            return httpx.Response(503, text="private upstream detail")
        if request.url.path.endswith("/settings"):
            return httpx.Response(200, json={"external": {"google": state["ready"]}})
        if request.url.path.endswith("/token"):
            return httpx.Response(
                200, json={"access_token": "private-access", "refresh_token": "private-refresh", "expires_in": 3600}
            )
        if request.url.path.endswith("/user"):
            return httpx.Response(
                200,
                json={
                    "id": state["identity"],
                    "email": state["email"],
                    "email_confirmed_at": "now" if state["verified"] else None,
                    "identities": [{"provider": "google"}],
                },
            )
        if request.url.path.endswith("/logout"):
            return httpx.Response(204)
        raise AssertionError(request.url)

    monkeypatch.setattr(
        "folio.auth.httpx.Client", lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs)
    )
    app = create_app(settings)
    with TestClient(app, headers={"X-Folio": "1"}) as client:
        yield client, app.state.store, requests, state


def sign_in(client):
    assert client.post("/api/auth/google").status_code == 200
    result = client.get("/auth/google/callback?code=one-time-code", follow_redirects=False)
    assert result.status_code == 303 and result.headers["location"] == "/#overview"
    return result


def test_google_pkce_cookie_binding_one_time_callback_and_encrypted_tokens(google_client):
    client, store, requests, state = google_client
    started = client.post("/api/auth/google")
    query = parse_qs(urlsplit(started.json()["url"]).query)
    cookie = client.cookies["folio_login"]
    saved = store.one("SELECT * FROM auth_flows WHERE token=?", (token_hash(cookie),))
    verifier = store.cipher.decrypt(saved["verifier"].encode()).decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    assert query["code_challenge"] == [challenge]
    assert query["code_challenge_method"] == ["s256"]
    assert query["scopes"] == ["openid email profile"]
    assert "HttpOnly" in started.headers["set-cookie"]
    result = client.get("/auth/google/callback?code=test-code", follow_redirects=False)
    assert result.headers["location"] == "/#overview"
    assert "private-access" not in str(result.headers)
    assert client.get("/api/me").json()["email"] == "alice@example.com"
    exchanged = next(r for r in requests if r.url.path.endswith("/token"))
    assert json.loads(exchanged.content)["code_verifier"] == verifier
    tokens = store.one("SELECT * FROM auth_sessions")
    assert "private-access" not in tokens["access_token"]
    assert "private-refresh" not in tokens["refresh_token"]
    client.cookies.set("folio_login", cookie)
    assert (
        "auth_error" in client.get("/auth/google/callback?code=test-code", follow_redirects=False).headers["location"]
    )
    assert store.one("SELECT COUNT(*) AS count FROM auth_identities")["count"] == 1


def test_missing_cookie_expired_flow_and_unverified_identity_cannot_sign_in(google_client):
    client, store, requests, state = google_client
    assert (
        "auth_error"
        in client.get("/auth/google/callback?code=attacker-code", follow_redirects=False).headers["location"]
    )
    assert not any(r.url.path.endswith("/token") for r in requests)
    client.post("/api/auth/google")
    store.execute("UPDATE auth_flows SET expires=0")
    assert "auth_error" in client.get("/auth/google/callback?code=expired", follow_redirects=False).headers["location"]
    client.post("/api/auth/google")
    state["verified"] = False
    assert (
        "auth_error" in client.get("/auth/google/callback?code=unverified", follow_redirects=False).headers["location"]
    )
    assert store.all("SELECT * FROM sessions") == []


def test_verified_identity_preserves_existing_data_and_reuses_account(google_client):
    client, store, requests, state = google_client
    store.execute("INSERT INTO users VALUES(?,?,?,?)", ("original-user", "alice@example.com", "", "now"))
    cid = store.conversation("original-user", None, "Old portfolio conversation")
    store.message(cid, "assistant", "Existing conversation")
    sign_in(client)
    assert client.get("/api/me").json()["id"] == "original-user"
    assert client.get(f"/api/conversations/{cid}").json()[0]["content"] == "Existing conversation"
    client.post("/api/auth/logout")
    sign_in(client)
    assert store.one("SELECT COUNT(*) AS count FROM users")["count"] == 1


def test_refresh_rotates_server_session_and_logout_clears_local_even_if_provider_fails(google_client):
    client, store, requests, state = google_client
    sign_in(client)
    store.execute("UPDATE auth_sessions SET expires=0")
    assert client.get("/api/me").status_code == 200
    refresh = next(r for r in requests if r.url.params.get("grant_type") == "refresh_token")
    assert json.loads(refresh.content) == {"refresh_token": "private-refresh"}
    state["fail"] = True
    assert client.post("/api/auth/logout").status_code == 200
    assert store.all("SELECT * FROM sessions") == []
    assert store.all("SELECT * FROM auth_sessions") == []
    assert client.get("/api/me").status_code == 401


def test_google_configuration_readiness_and_local_password_routes(google_client):
    client, store, requests, state = google_client
    state["ready"] = False
    assert client.get("/api/auth/config").json() == {"provider": "supabase_google", "google_ready": False}
    assert client.post("/api/auth/google").status_code == 503
    credentials = {"email": "alice@example.com", "password": "test-password-123"}
    assert client.post("/api/auth/register", json=credentials).status_code == 400
    assert client.post("/api/auth/login", json=credentials).status_code == 400
    assert client.post("/api/auth/demo").status_code == 200


def test_changed_provider_identity_is_rejected_without_reassigning_account(google_client):
    client, store, requests, state = google_client
    sign_in(client)
    original = client.get("/api/me").json()["id"]
    state["identity"] = "another-user"
    assert client.get("/api/me").status_code == 401
    assert store.one("SELECT user_id FROM auth_identities")["user_id"] == original
    assert store.one("SELECT COUNT(*) AS count FROM users")["count"] == 1
