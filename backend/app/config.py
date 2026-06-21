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

    jwt_secret: str = "change-me"
    api_key_salt: str = "change-me"

    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_echo: bool = False


settings = Settings()
