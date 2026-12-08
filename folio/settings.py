from functools import lru_cache

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    app_env: str = "development"
    app_base_url: str = "http://127.0.0.1:8000"
    database_path: str = ".data/portfolio.db"
    supabase_database_url: SecretStr = SecretStr("")
    encryption_key: SecretStr = SecretStr("")
    database_schema: str = Field(default="folio", pattern=r"^[a-z][a-z0-9_]{0,62}$")
    auth_provider: str = Field(default="local", pattern="^(local|supabase_google)$")
    supabase_url: str = ""
    supabase_publishable_key: SecretStr = SecretStr("")
    llm_provider: str = "openrouter"
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen3:8b"
    openrouter_api_key: str = ""
    openrouter_model: str = "nvidia/nemotron-3.5-lightning:free"
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    agent_max_steps: int = Field(default=8, ge=1, le=16)
    agent_timeout_seconds: int = Field(default=180, ge=10, le=600)
    context_budget_tokens: int = Field(default=24000, ge=4096, le=1000000)
    context_summary_trigger_tokens: int = Field(default=10000, ge=1024)
    context_summary_tokens: int = Field(default=1500, ge=256)
    context_recent_turns: int = Field(default=4, ge=1, le=20)
    context_tool_result_tokens: int = Field(default=4000, ge=256)
    tool_page_size: int = Field(default=20, ge=1)
    tool_page_max_size: int = Field(default=50, ge=1)
    tool_cache_entries: int = Field(default=64, ge=1)
    tool_cache_bytes: int = Field(default=16_000_000, ge=4096)
    context_active_recent_results: int = Field(default=2, ge=1)
    model_max_output_tokens: int = Field(default=2000, ge=256)

    @model_validator(mode="after")
    def context_limits(self):
        if self.context_summary_trigger_tokens + self.model_max_output_tokens + 512 > self.context_budget_tokens:
            raise ValueError("Summary trigger must leave space for model output and a 512-token safety margin")
        if self.context_summary_tokens >= self.context_summary_trigger_tokens:
            raise ValueError("Summary must be smaller than its trigger threshold")
        if self.tool_page_size > self.tool_page_max_size:
            raise ValueError("Default tool page size cannot exceed its maximum")
        return self

    allow_paid_models: bool = False
    search_provider: str = Field(default="ddgs", pattern="^(ddgs|searxng|disabled)$")
    searxng_base_url: str = "http://127.0.0.1:8888"
    research_timeout_seconds: int = Field(default=12, ge=3, le=30)
    research_max_download_bytes: int = Field(default=1000000, ge=10000, le=3000000)
    research_results_per_query: int = Field(default=4, ge=1, le=100)
    research_max_sources: int = Field(default=12, ge=1, le=1000)
    openalgo_base_url: str = "http://127.0.0.1:5000"
    openalgo_api_key: str = ""
    # Server-level OpenAlgo credentials are deliberately scoped to one account.
    integration_owner_email: str = ""
    zerodha_api_key: str = ""
    zerodha_api_secret: str = ""
    telegram_bot_token: SecretStr = SecretStr("")
    job_secret: str = ""
    sync_interval_seconds: int = Field(default=0, ge=0)
    background_jobs_enabled: bool = True
    startup_recovery_enabled: bool = True

    @property
    def model_ready(self) -> bool:
        if self.llm_provider == "ollama":
            return bool(self.ollama_model) and not self.ollama_model.endswith(":cloud")
        return (
            self.llm_provider == "openrouter"
            and bool(self.openrouter_api_key)
            and not self.openrouter_api_key.startswith("dummy-")
            and bool(self.openrouter_model)
            and (self.allow_paid_models or self.openrouter_model.endswith(":free"))
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
