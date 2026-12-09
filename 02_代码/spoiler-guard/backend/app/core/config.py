from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_host: str = "127.0.0.1"
    app_port: int = 8000
    app_env: str = "development"
    log_level: str = "INFO"

    database_url: str = "sqlite:///./data/spoiler_guard.db"

    # Local service auth (Phase 1/T2): token is stored in a local file, never in env by default.
    local_token_path: str = "./data/.local_service_token"
    # The browser workbench receives this cookie from GET /annotation. It is
    # HttpOnly so the page itself can never read or display the token.
    local_token_cookie_name: str = "sg_local_token"
    local_token_cookie_max_age_seconds: int = 8 * 60 * 60

    llm_enabled: bool = False
    llm_base_url: str = "https://api.openai.com/v1"
    llm_api_key: str = ""
    llm_model: str = "gpt-4o-mini"
    llm_timeout_seconds: int = 15

    cors_allow_origins: str = ""
    max_batch_items: int = 20
    rate_limit_per_minute: int = 60
    log_redact_pii: bool = True

    # Subtitle import limits (T3-A). Uploaded files are untrusted input.
    max_subtitle_file_bytes: int = 2 * 1024 * 1024
    max_subtitle_cues: int = 20_000

    # Story-source import limits (T3-B foundation).
    max_story_source_file_bytes: int = 2 * 1024 * 1024

    # Bilibili danmaku XML dataset directory (relative to the backend cwd).
    danmaku_data_dir: str = "./data/danmaku"

    # 进度感知检测（C 线）：事件库阶段表 + 最低相似度阈值。
    # 路径相对 backend 工作目录；找不到时会自动向上层目录搜索同名文件。
    stage_table_path: str = "../../episode_events_stage.csv"
    stage_min_similarity: float = 0.15

    # Danmaku AI pre-annotation (T4). No call is made unless a configured or
    # injected AI client is explicitly used.
    danmaku_annotation_batch_size: int = 20
    danmaku_annotation_max_attempts: int = 3
    danmaku_annotation_retry_delay_seconds: float = 1.0
    danmaku_annotation_max_text_chars: int = 500
    danmaku_annotation_low_confidence_threshold: float = 0.6
    # Optional pacing between batches. 0 disables the extra sleep.
    danmaku_annotation_min_interval_seconds: float = 0.0


settings = Settings()
