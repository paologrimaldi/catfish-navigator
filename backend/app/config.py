from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./catfish.db"
    upload_dir: str = "./uploads"

    # "mock" returns canned fixtures for every collector so the full flow
    # runs offline with no API keys. "live" talks to real services.
    collector_mode: str = "live"

    # LLM provider: "auto" (whichever key is set), "anthropic", "openai", or
    # "none" (rule-based fallback, no page extraction).
    llm_provider: str = "auto"
    anthropic_api_key: str | None = None
    anthropic_model: str = "claude-opus-5-5"
    openai_api_key: str | None = None
    openai_model: str = "gpt-6.1-terra"

    brave_search_api_key: str | None = None
    # Photo checks. Either reverse search key works; with both, results are combined.
    tineye_api_key: str | None = None
    serpapi_api_key: str | None = None
    sightengine_api_user: str | None = None
    sightengine_api_secret: str | None = None
    max_photo_pages: int = 10  # pages read per photo

    github_token: str | None = None  # optional: raises GitHub API rate limits
    max_search_results: int = 10
    max_pages_to_read: int = 25

    user_agent: str = "CatfishNavigatorBot/0.1 (+identity verification; respects robots.txt)"
    per_host_delay_seconds: float = 1.0
    request_timeout_seconds: float = 15.0

    retention_days: int = 30
    session_days: int = 30
    allow_signups: bool = True  # turn off once everyone who needs an account has one
    cookie_secure: bool = False  # turn on when served over https
    cors_origins: str = "http://localhost:3000"


@lru_cache
def get_settings() -> Settings:
    return Settings()
