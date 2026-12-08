"""Configuration for a scale-to-zero web host."""

from urllib.parse import urlsplit

from pydantic import SecretStr

from folio.settings import Settings


def modal_settings():
    settings = Settings(_env_file=None)
    missing = [
        key.upper()
        for key in (
            "supabase_database_url",
            "encryption_key",
            "supabase_url",
            "supabase_publishable_key",
            "openrouter_api_key",
        )
        if not (
            getattr(settings, key).get_secret_value()
            if hasattr(getattr(settings, key), "get_secret_value")
            else getattr(settings, key)
        )
    ]
    if missing:
        raise ValueError("Missing Modal secret settings: " + ", ".join(missing))
    origin = urlsplit(settings.app_base_url)
    if (
        origin.scheme != "https"
        or not origin.hostname
        or origin.path not in ("", "/")
        or origin.query
        or origin.fragment
        or origin.username
    ):
        raise ValueError("APP_BASE_URL must be the exact public HTTPS origin")
    settings.app_env = "production"
    settings.auth_provider = "supabase_google"
    settings.background_jobs_enabled = False
    settings.startup_recovery_enabled = False
    settings.sync_interval_seconds = 0
    settings.telegram_bot_token = SecretStr("")
    settings.allow_paid_models = False
    settings.llm_provider = "openrouter"
    settings.agent_timeout_seconds = min(settings.agent_timeout_seconds, 120)
    if not settings.model_ready:
        raise ValueError("Configure an OpenRouter :free model for Modal")
    return settings
