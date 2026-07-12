from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_DIR = Path(__file__).resolve().parents[1]
_ENV_FILE = _BACKEND_DIR / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(_ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Prism"
    app_version: str = "0.1.0"
    debug: bool = False
    log_level: str = "INFO"
    log_json: bool = False

    database_url: str = "postgresql+asyncpg://prism:prism@localhost:5432/prism"
    redis_url: str = "redis://localhost:6379/0"

    frontend_url: str = "http://localhost:3000"
    api_base_url: str = "http://localhost:8000"

    jwt_secret: str = "change-me"
    jwt_access_expire_minutes: int = 60
    session_refresh_expire_days: int = 30
    api_key_salt: str = "change-me"
    terms_version: str = "2025-06-21"

    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_echo: bool = False

    rate_limit_enabled: bool = True
    rate_limit_register_max: int = 10
    rate_limit_register_window_sec: int = 3600
    rate_limit_auth_read_max: int = 120
    rate_limit_auth_read_window_sec: int = 60
    rate_limit_auth_write_max: int = 30
    rate_limit_auth_write_window_sec: int = 60
    rate_limit_gpt_action_max: int = 60
    rate_limit_gpt_action_window_sec: int = 60

    intelligence_db_path: str = "/data/intelligence.db"
    workspace_mount_path: str = "/workspace"

    qdrant_url: str = "http://qdrant:6333"
    qdrant_api_key: str | None = None
    qdrant_enabled: bool = True

    gemini_api_key: str | None = None
    gemini_model: str = "gemini/gemini-2.0-flash"
    gemini_max_rpm: int = 30
    gemini_summary_daily_cap: int = 500

    github_client_id: str | None = None
    github_client_secret: str | None = None
    github_oauth_scopes: str = "repo read:user"
    github_clone_root: str = "/data/github-clones"

    agent_version: str = "1.0.0"
    agent_releases_path: str = "/data/agent-releases"


settings = Settings()
