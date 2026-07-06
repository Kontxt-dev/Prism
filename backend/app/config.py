from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "Prism"
    app_version: str = "0.1.0"
    debug: bool = False
    log_level: str = "INFO"
    log_json: bool = False

    database_url: str = "postgresql+asyncpg://prism:prism@localhost:5432/prism"
    redis_url: str = "redis://localhost:6379/0"
    qdrant_url: str = "http://localhost:6333"

    default_model: str = "gpt-4o-mini"
    judge_model: str = "gpt-4o-mini"
    summarizer_model: str = "gpt-4o-mini"
    frontend_url: str = "http://localhost:3000"
    bridge_download_url: str = "https://prism.app/bridge/download"
    mcp_server_url: str = "http://localhost:8000/mcp"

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
    rate_limit_task_create_max: int = 20
    rate_limit_task_create_window_sec: int = 60
    rate_limit_llm_max: int = 10
    rate_limit_llm_window_sec: int = 60


settings = Settings()
