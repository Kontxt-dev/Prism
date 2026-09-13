from pathlib import Path

from pydantic import field_validator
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
    redis_socket_timeout_sec: int = 10

    frontend_url: str = "http://localhost:3000"
    api_base_url: str = "http://localhost:8000"

    jwt_secret: str = "change-me"
    # Separately rotatable encryption secret for OAuth/connector credentials.
    # When empty, token_crypto falls back to jwt_secret for migration compatibility.
    data_encryption_key: str = ""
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

    zoekt_url: str = "http://zoekt-webserver:6070"
    zoekt_enabled: bool = True
    zoekt_timeout_sec: int = 5
    zoekt_num_context_lines: int = 2

    agent_ws_enabled: bool = True
    agent_rpc_timeout_sec: float = 4.0

    # Retrieval hardening (Layers 1–5)
    retrieval_gen_limit: int = 320
    retrieval_dense_gen_limit: int = 120
    retrieval_graph_gen_limit: int = 80
    retrieval_literal_pin_slots: int = 4
    retrieval_definition_budget: int = 8
    retrieval_listwise_enabled: bool = False
    retrieval_listwise_candidates: int = 40
    retrieval_voyage_rerank_enabled: bool = True
    retrieval_voyage_rerank_weight: float = 1.0
    retrieval_answerability_enabled: bool = True
    retrieval_answerability_max_rounds: int = 2
    # Judge must not starve on slow free/paid models; soft-degrade on timeout.
    retrieval_answerability_timeout_sec: int = 30
    retrieval_llm_budget_ms: int = 18000
    retrieval_obligation_loop_enabled: bool = True
    retrieval_obligation_max_searches: int = 12
    retrieval_obligation_reserve_slots: int = 6
    retrieval_doc_demotion: float = 0.55
    # single_user: ACL bypass for personal testing; enterprise: enforce grants.
    authz_mode: str = "single_user"
    # Require published/ready snapshot for search when true.
    retrieval_require_published: bool = False
    retrieval_orchestrator_enabled: bool = True
    retrieval_max_search_calls: int = 12
    retrieval_wall_ms: int = 20000
    # LLM sub-question decomposition for obligations (retrieval model / gpt-4o-mini).
    retrieval_llm_obligations_enabled: bool = True
    retrieval_llm_obligations_timeout_sec: float = 4.0
    opentelemetry_enabled: bool = False
    opentelemetry_service_name: str = "prism-backend"

    # Neural / listwise reranking (optional; off by default for free local path)
    neural_reranker_enabled: bool = False
    neural_reranker_model: str = "jinaai/jina-reranker-v2-base-multilingual"
    listwise_neural_enabled: bool = False
    listwise_neural_model: str = "jinaai/jina-reranker-v3"
    listwise_ambiguity_threshold: float = 0.1
    corpus_idf_enabled: bool = True
    dependency_aware_enabled: bool = True
    retrieval_adaptive_rrf_enabled: bool = True
    retrieval_adaptive_rrf_high_idf: float = 3.0
    retrieval_adaptive_rrf_low_idf: float = 2.0

    enrichment_legacy_sequential_enabled: bool = False

    llm_service_account_file: str | None = None
    llm_gcp_project: str | None = None
    llm_gcp_location: str = "us-central1"
    llm_model: str = "gemini-2.5-flash"
    llm_max_rpm: int = 60
    llm_max_concurrent: int = 6
    llm_retry_max: int = 3
    llm_timeout_sec: int = 90
    llm_summary_batch_size: int = 8
    # Tool rounds stay short; final answers use a larger budget.
    llm_tool_max_tokens: int = 4096
    llm_answer_max_tokens: int = 8192

    retrieval_llm_model: str | None = None

    # -- Gemini token metering / costing -------------------------------
    llm_usage_enabled: bool = True
    llm_usage_flush_interval_sec: float = 2.0
    llm_usage_flush_batch: int = 200
    llm_usage_queue_max: int = 10_000
    llm_usage_retention_days: int = 90
    # JSON object of {model: {input, output, cached_input, ...}} in USD per 1M
    # tokens. Overrides app.infrastructure.llm_pricing defaults at runtime.
    llm_pricing_json: str | None = None
    # Thought tokens bill at the output rate. -1 keeps Gemini's dynamic
    # thinking (current behaviour); >= 0 caps the budget per call.
    llm_answer_thinking_budget: int = -1
    llm_tool_thinking_budget: int = 256

    # First-party chat/enhance backend-first pack.
    chat_prepack_enabled: bool = False
    chat_auto_read_top_n: int = 6
    chat_auto_read_max_chars: int = 48000
    chat_scaffold_seam_reads: int = 3
    chat_post_prepack_max_tool_rounds: int = 8

    # Index-time enrichment LLM pool (isolated semaphore/RPM from chat).
    # Enrichment writes one or two flat descriptive sentences per chunk/symbol
    # with thinking disabled, so it runs on the cheapest text model rather than
    # the chat model: Flash-Lite is 3x cheaper on input and 6.25x on output.
    enrich_llm_model: str | None = "gemini-2.5-flash-lite"

    enrich_llm_max_concurrent: int = 24
    enrich_llm_max_rpm: int = 200
    enrich_llm_rpm_wait_max_sec: float = 30.0
    enrich_llm_429_backoff_base_sec: float = 2.0
    enrich_llm_429_backoff_max_sec: float = 60.0
    enrich_llm_429_max_retries: int = 6
    enrich_llm_quota_cooldown_sec: int = 90

    # Indexing queue configuration
    structural_job_timeout_sec: int = 900
    # Must exceed job timeout so XAUTOCLAIM never steals in-flight work.
    structural_recover_idle_ms: int = 1_000_000
    structural_watchdog_interval_sec: int = 60
    
    enrich_watchdog_interval_sec: int = 30
    enrich_stale_after_sec: int = 180
    enrich_lock_ttl_sec: int = 300
    # Symbols / code-chunks processed per enrichment job (resumable).
    enrich_embedding_chunk_size: int = 32
    # Max texts passed to FastEmbed in one call (limits peak RAM).
    enrich_embed_micro_batch: int = 16
    # Concurrent queue consumers in the dedicated index-worker process.
    enrich_worker_concurrency: int = 4
    embedding_cache_max_entries: int = 250_000
    summary_cache_max_entries: int = 100_000

    run_enrichment_worker: bool = True

    embed_model: str = "jinaai/jina-embeddings-v2-base-code"
    chat_memory_embed_model: str = "BAAI/bge-small-en-v1.5"

    voyage_api_key: str | None = None
    voyage_embed_output_dimension: int = 1024
    voyage_retry_max: int = 3
    voyage_rerank_model: str = "rerank-2.5"
    voyage_rerank_timeout_sec: float = 6.0

    # ── Connector / work-item embeddings (voyage-context-4) ─────
    # Set connector_embed_model=voyage-context-4 to upgrade Jira/Notion/Linear
    # and all future connectors (Sentry, Prometheus, etc.) to context-aware
    # 1024-dim embeddings.  Falls back to Jina 768-dim when unset or when
    # VOYAGE_API_KEY is absent.  Code embeddings (voyage-code-4) are unaffected.
    connector_embed_model: str = "voyage-context-4"
    connector_embed_dimension: int = 1024
    # Chunking parameters forwarded to contextualized_embed() when
    # enable_auto_chunking=False (we pre-chunk; Voyage adds context).
    voyage_context_chunk_size: int = 512
    voyage_context_chunk_overlap: int = 64

    github_client_id: str | None = None
    github_client_secret: str | None = None
    github_oauth_scopes: str = "repo read:user"
    github_clone_root: str = "/data/github-clones"
    agent_mirror_root: str = "/data/agent-mirrors"
    github_webhook_secret: str | None = None

    jira_client_id: str | None = None
    jira_client_secret: str | None = None
    jira_oauth_scopes: str = (
        "read:jira-work read:jira-user read:confluence-content.all offline_access"
    )
    jira_webhook_secret: str | None = None

    notion_client_id: str | None = None
    notion_client_secret: str | None = None
    notion_webhook_secret: str | None = None

    linear_client_id: str | None = None
    linear_client_secret: str | None = None
    linear_oauth_scopes: str = "read"
    linear_webhook_secret: str | None = None

    agent_version: str = "1.0.0"
    agent_releases_path: str = "/data/agent-releases"
    agent_eval_rpc_timeout_sec: float = 180.0

    # Kontxt App Eval (post-change "is this actually done?"). Separate from retrieval eval.
    project_eval_enabled: bool = True
    project_eval_max_suspects: int = 40
    project_eval_max_suspects_full: int = 80
    project_eval_neighbor_cap: int = 30
    project_eval_stage_tool_rounds: int = 4
    project_eval_max_llm_calls: int = 60
    project_eval_max_llm_calls_full: int = 120
    project_eval_job_timeout_sec: int = 600
    project_eval_job_timeout_full_sec: int = 1800
    project_eval_test_timeout_sec: int = 120
    project_eval_http_probe_max_urls: int = 10
    project_eval_schema_probe_max_cases: int = 20
    project_eval_validator_max_findings: int = 25
    project_eval_llm_temperature: float = 0.0
    project_eval_max_mutants: int = 8
    project_eval_mutation_timeout_sec: int = 180
    project_eval_cli_timeout_sec: int = 30
    project_eval_http_timeout_sec: int = 5
    project_eval_collect_timeout_sec: int = 30
    project_eval_fuzz_seconds: int = 20
    project_eval_fuzz_reproduce_n: int = 3
    project_eval_http_parallel_n: int = 8
    project_eval_reproducer_max_bytes: int = 65536

    @field_validator("api_base_url", "frontend_url", "qdrant_url", "redis_url", mode="before")
    @classmethod
    def _strip_urls(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value


settings = Settings()
