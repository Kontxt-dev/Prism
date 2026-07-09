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
    qdrant_url: str = "http://qdrant:6333"

    # Workspace path mapping (host ↔ container)
    workspace_host_path: str = ""
    workspace_container_path: str = "/workspace"

    # LLM / Gemini via LiteLLM
    google_api_key: str = ""
    summarizer_model: str = "gemini/gemini-2.0-flash"        # Flash — locator simple tasks
    locator_pro_model: str = "gemini/gemini-2.0-pro-exp"    # Pro — locator complex tasks
    embedding_model: str = "gemini/gemini-embedding-001"
    embedding_dimension: int = 3072

    default_model: str = "gpt-4o-mini"
    judge_model: str = "gpt-4o-mini"
    frontend_url: str = "http://localhost:3000"
    api_base_url: str = "http://localhost:8000"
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
    rate_limit_llm_max: int = 30
    rate_limit_llm_window_sec: int = 60

    # Indexer tunables
    indexer_max_file_size_bytes: int = 512 * 1024  # 512 KB
    indexer_chunk_size_chars: int = 2000
    indexer_chunk_overlap_chars: int = 200
    indexer_summary_batch_size: int = 8
    indexer_max_concurrent_llm: int = 8
    indexer_embedding_concurrency: int = 20
    indexer_embedding_batch_size: int = 5
    indexer_qdrant_upsert_batch: int = 100


settings = Settings()
