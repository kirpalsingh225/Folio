import asyncio

import pytest
from fastapi.testclient import TestClient

from folio.api import create_app
from folio.hosting import modal_settings
from folio.store import now
from tests.conftest import ScriptedModel


@pytest.fixture
def modal_environment(monkeypatch):
    for key, value in {
        "SUPABASE_DATABASE_URL": "postgresql://not-a-real-database",
        "ENCRYPTION_KEY": "not-a-real-key",
        "SUPABASE_URL": "https://example.supabase.co",
        "SUPABASE_PUBLISHABLE_KEY": "test-publishable",
        "OPENROUTER_API_KEY": "test-key",
        "OPENROUTER_MODEL": "example/model:free",
        "APP_BASE_URL": "https://example--folio-web.modal.run",
        "TELEGRAM_BOT_TOKEN": "must-not-be-used",
        "ALLOW_PAID_MODELS": "true",
        "BACKGROUND_JOBS_ENABLED": "true",
        "STARTUP_RECOVERY_ENABLED": "true",
        "AGENT_TIMEOUT_SECONDS": "180",
    }.items():
        monkeypatch.setenv(key, value)


def test_modal_configuration_disables_persistent_host_behaviors(modal_environment):
    settings = modal_settings()
    assert settings.app_env == "production" and settings.auth_provider == "supabase_google"
    assert not settings.background_jobs_enabled and not settings.startup_recovery_enabled
    assert not settings.telegram_bot_token.get_secret_value()
    assert not settings.allow_paid_models and settings.agent_timeout_seconds == 120
    assert settings.model_ready


@pytest.mark.parametrize("origin", ["http://localhost:8000", "https://example.com/callback", "https://example.com?x=1"])
def test_modal_rejects_invalid_callback_origin(modal_environment, monkeypatch, origin):
    monkeypatch.setenv("APP_BASE_URL", origin)
    with pytest.raises(ValueError, match="exact public HTTPS origin"):
        modal_settings()


def test_modal_fails_closed_without_database_or_for_paid_model(modal_environment, monkeypatch):
    monkeypatch.delenv("SUPABASE_DATABASE_URL")
    with pytest.raises(ValueError, match="SUPABASE_DATABASE_URL"):
        modal_settings()
    monkeypatch.setenv("SUPABASE_DATABASE_URL", "postgresql://example")
    monkeypatch.setenv("OPENROUTER_MODEL", "example/paid")
    with pytest.raises(ValueError, match=":free model"):
        modal_settings()


@pytest.mark.parametrize("enabled", [False, True])
def test_startup_preserves_other_hosts_work_when_recovery_disabled(settings, monkeypatch, enabled):
    settings.background_jobs_enabled = enabled
    settings.startup_recovery_enabled = enabled
    app = create_app(settings, ScriptedModel())
    app.state.store.execute(
        "INSERT INTO runs VALUES(?,?,?,?,?,?)", ("other-host", "alice", None, "running", "[]", now())
    )
    calls = []
    original_recover = app.state.telegram.recover

    def recover():
        calls.append("recover")
        original_recover()

    async def poll():
        calls.append("poll")
        await asyncio.Event().wait()

    monkeypatch.setattr(app.state.telegram, "recover", recover)
    monkeypatch.setattr(app.state.telegram, "poll_loop", poll)
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        status = app.state.store.one("SELECT status FROM runs WHERE id=?", ("other-host",))["status"]
        assert status == ("interrupted" if enabled else "running")
    assert ("recover" in calls) is enabled
    assert ("poll" in calls) is enabled
