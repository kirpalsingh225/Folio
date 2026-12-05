import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from folio.api import create_app
from folio.database import postgres_sql
from folio.settings import Settings
from folio.store import Store
from scripts.migrate_supabase import export, inventory, rows_digest, verify
from tests.conftest import ScriptedModel, events, tool


def test_postgres_parameters_preserve_literals_and_escape_percent():
    assert postgres_sql("SELECT '?' AS literal, ? AS value, '100%' AS percent") == (
        "SELECT '?' AS literal, %s AS value, '100%%' AS percent"
    )


def test_snapshot_export_preserves_data_and_verification_detects_changes(settings, tmp_path):
    import sqlite3

    store = Store(settings.database_path)
    cid = store.conversation("test-user", None, "Unicode and quotes")
    store.message(cid, "assistant", "Quote ' and \\ plus ₹ हिन्दी")
    result = export(settings.database_path, tmp_path / "transfer")
    snapshot = Path(result["snapshot"])
    assert verify(snapshot, store)["verified"]
    sql = (snapshot.parent / "import.sql").read_text(encoding="utf-8")
    assert "convert_from(decode(" in sql
    assert "Quote '" not in sql
    assert "Destination is not empty" in sql
    with sqlite3.connect(snapshot) as connection:
        connection.row_factory = sqlite3.Row
        assert inventory(connection)["messages"]["count"] == 1
    store.message(cid, "assistant", "Changed")
    with pytest.raises(RuntimeError, match="verification failed"):
        verify(snapshot, store)
    assert rows_digest([{"x": 1}, {"x": 2}]) == rows_digest([{"x": 2}, {"x": 1}])


@pytest.fixture
def postgres_settings(tmp_path):
    url = os.environ.get("FOLIO_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Opt-in PostgreSQL integration test; requires the isolated folio_validation schema")
    return Settings(
        _env_file=None,
        database_path=str(tmp_path / "test.db"),
        supabase_database_url=url,
        # Only the disposable validation schema, never the application's folio schema.
        database_schema="folio_validation",
        encryption_key=os.environ["FOLIO_TEST_ENCRYPTION_KEY"],
        llm_provider="ollama",
        search_provider="disabled",
    )


def test_postgres_chat_feedback_auth_alerts_and_snapshot_replacement(postgres_settings):
    from uuid import uuid4

    prefix = uuid4().hex[:12]
    app = create_app(
        postgres_settings,
        ScriptedModel([[tool("get_portfolio", {})], [{"content": "Your illustrative portfolio is available."}]]),
    )
    with TestClient(app, headers={"X-Folio": "1"}) as client:
        credentials = {"email": prefix + "@example.com", "password": "test-password-123"}
        assert client.post("/api/auth/register", json=credentials).status_code == 200
        assert client.post("/api/auth/register", json=credentials).status_code == 409
        assert client.post("/api/portfolio/sample").status_code == 200
        assert client.post("/api/portfolio/sample").status_code == 200
        assert client.get("/api/portfolio").json()["count"] == 6
        response = events(client.post("/api/chat", json={"message": "Read my portfolio"}))
        assert response[-1]["status"] == "completed"
        identifier = response[-1]["message_id"]
        assert isinstance(identifier, int)
        assert client.post(f"/api/messages/{identifier}/feedback", json={"rating": "up"}).status_code == 200
        cid = response[0]["conversation_id"]
        assert client.get(f"/api/conversations/{cid}").json()[-1]["feedback"] == "up"
        proposal = client.post(
            "/api/alerts", json={"symbol": "INFY", "condition": "above", "target_price": 1600}
        ).json()
        assert client.post(f"/api/alerts/{proposal['alert_id']}/confirm").json()["status"] == "active"
        assert client.post(f"/api/alerts/{proposal['alert_id']}/confirm").status_code == 409
        assert client.post("/api/auth/logout").status_code == 200
        assert client.post("/api/auth/login", json=credentials).status_code == 200
        with TestClient(app, headers={"X-Folio": "1"}) as bob:
            bob.post("/api/auth/register", json={"email": prefix + "-bob@example.com", "password": "test-password-456"})
            assert bob.get(f"/api/conversations/{cid}").status_code == 404
            assert bob.post(f"/api/messages/{identifier}/feedback", json={"rating": "down"}).status_code == 404


def test_postgres_rollback_upserts_encryption_and_parameters(postgres_settings):
    store = Store(
        postgres_settings.database_path,
        postgres_settings.supabase_database_url.get_secret_value(),
        postgres_settings.encryption_key.get_secret_value(),
        postgres_settings.database_schema,
    )
    try:
        with pytest.raises(RuntimeError, match="rollback"):
            with store.db() as db:
                db.begin_write()
                db.execute("INSERT INTO watchlist VALUES(?,?,?)", ("rollback-user", "INFY", "NSE"))
                raise RuntimeError("rollback")
        assert not store.one("SELECT * FROM watchlist WHERE user_id=?", ("rollback-user",))
        store.save_secret("encryption-user", "zerodha", "first-token")
        store.save_secret("encryption-user", "zerodha", "replacement-token")
        assert store.secret("encryption-user", "zerodha") == "replacement-token"
        assert len(store.all("SELECT * FROM connections WHERE user_id=?", ("encryption-user",))) == 1
        assert (
            "replacement-token"
            not in store.one("SELECT secret FROM connections WHERE user_id=?", ("encryption-user",))["secret"]
        )
        assert store.one("SELECT '?' AS literal, ? AS supplied", ("quote'\\% हिन्दी",))["supplied"] == "quote'\\% हिन्दी"
        timestamp = float.fromhex("0x1.ac4be300d4c58p+30")
        assert store.one("SELECT ?::double precision AS value", (timestamp,))["value"] == timestamp
        # Backend role can use data, but cannot create arbitrary schema objects.
        from psycopg.errors import InsufficientPrivilege

        with pytest.raises(InsufficientPrivilege):
            store.execute("CREATE TABLE forbidden_runtime_ddl(id integer)")
    finally:
        store.close()
