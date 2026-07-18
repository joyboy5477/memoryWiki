from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """App configuration. Every value can be overridden via environment variables."""

    database_url: str = "postgresql+psycopg://memory:memory@localhost:5432/memory_wiki"

    s3_endpoint_url: str = "http://localhost:9000"
    s3_access_key: str = "minioadmin"
    s3_secret_key: str = "minioadmin"
    s3_bucket: str = "memories"

    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"

    # Worker tuning
    worker_poll_interval_seconds: float = 1.0
    job_max_attempts: int = 3
    job_backoff_base_seconds: int = 5  # 5s, 25s, 125s...
    job_stale_after_seconds: int = 600  # reclaim 'processing' jobs whose worker died

    # Guardrails.
    # 80k chars ≈ 20k tokens: comfortably inside gpt-4o-mini's 128k context
    # with prompt + output headroom. Longer transcripts would need chunking.
    max_transcript_chars: int = 80_000
    grep_max_files: int = 500

    model_config = {"env_file": ".env", "extra": "ignore"}


settings = Settings()
