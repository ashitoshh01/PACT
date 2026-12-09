from functools import lru_cache
from pathlib import Path
from typing import List, Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


ROOT_ENV_FILE = Path(__file__).resolve().parents[3] / ".env"


def normalize_database_url(url: str) -> str:
    """Normalize Railway/Heroku postgres:// or postgresql:// URLs to psycopg v3."""
    trimmed = url.strip()
    if trimmed.startswith("postgres://"):
        return "postgresql+psycopg://" + trimmed[len("postgres://") :]
    if trimmed.startswith("postgresql://") and not trimmed.startswith("postgresql+"):
        return "postgresql+psycopg://" + trimmed[len("postgresql://") :]
    return trimmed


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=(".env", str(ROOT_ENV_FILE)),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_NAME: str = "PACT"
    APP_VERSION: str = "3.0.0"
    APP_ENV: str = "development"
    API_PREFIX: str = "/api/v1"

    DATABASE_URL: str = "postgresql+psycopg://pact:pact_dev_password@localhost:5436/pact"
    SECRET_KEY: str = "local-pact-development-secret-key-at-least-32-chars"
    OAUTH_ENCRYPTION_KEY: str = ""
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 720
    COOKIE_NAME: str = "pact_access_token"
    COOKIE_SECURE: bool = False
    COOKIE_SAMESITE: Literal["lax", "strict", "none"] = "lax"
    FRONTEND_URL: str = "http://localhost:5173"

    # Direct Google OAuth 2.0
    GOOGLE_CLIENT_ID: str = ""
    GOOGLE_CLIENT_SECRET: str = ""
    GOOGLE_LOGIN_REDIRECT_URI: str = "http://localhost:8000/api/v1/auth/google/callback"
    GOOGLE_CONNECT_REDIRECT_URI: str = "http://localhost:8000/api/v1/connectors/google/callback"

    # Multi-provider LLM chain (Gemini primary -> Ollama / OpenAI fallback)
    PRIMARY_LLM_PROVIDER: str = "gemini"
    FALLBACK_LLM_PROVIDER: str = "ollama"
    LLM_PROVIDER: str = ""
    GPT_API_KEY: str = ""
    OPENAI_API_KEY: str = ""
    OPENAI_BASE_URL: str = "https://api.openai.com/v1"
    OPENAI_MODEL: str = "gpt-4o-mini"
    OPENAI_TIMEOUT_SECONDS: float = 30.0
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-3.5-flash-lite"
    GEMINI_TIMEOUT_SECONDS: float = 30.0
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    OLLAMA_MODEL: str = "qwen2.5:3b"
    OLLAMA_TIMEOUT_SECONDS: float = 60.0

    DEMO_STEP_DELAY_SECONDS: float = 0.25
    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"
    RATE_LIMIT_ENABLED: bool = True
    STATIC_FRONTEND_DIR: str = ""
    AUTOMATION_SCHEDULER_ENABLED: bool = True

    # Vector Store & RAG Engine (V3)
    VECTOR_STORE: str = "pgvector"
    PGVECTOR_DIMENSION: int = 1536
    PGVECTOR_HNSW_M: int = 16
    PGVECTOR_HNSW_EF_CONSTRUCTION: int = 64
    QDRANT_URL: str = ""
    QDRANT_API_KEY: str = ""

    # Embeddings (Gemini primary -> Ollama / OpenAI / deterministic fallback)
    EMBEDDING_PROVIDER: str = "gemini"
    GEMINI_EMBEDDING_MODEL: str = "gemini-embedding-001"
    GEMINI_EMBEDDING_DIMENSIONS: int = 1536
    OLLAMA_EMBEDDING_MODEL: str = "nomic-embed-text"
    OPENAI_EMBEDDING_MODEL: str = "text-embedding-3-small"

    # Reranking & Post-Processing
    RERANK_DEFAULT_MODE: str = "weighted_score"
    RERANK_PROVIDER: str = ""
    RERANK_API_KEY: str = ""
    RERANK_MODEL: str = ""
    RAG_REORDER_ENABLED: bool = True

    # Ingestion Storage & Optional Malware Admission Scan
    RAG_STORAGE_BACKEND: str = "local"
    RAG_STORAGE_LOCAL_PATH: str = "/tmp/pact_knowledge"
    RAG_MAX_UPLOAD_MB: int = 25
    ENABLE_FILE_SCAN: bool = False
    FILE_SCAN_PROVIDER: str = ""
    FILE_SCAN_API_URL: str = ""
    FILE_SCAN_API_KEY: str = ""

    @property
    def is_production(self) -> bool:
        return self.APP_ENV.strip().lower() in ("production", "prod")

    def validate_production_security(self) -> None:
        """Fail closed if production is missing dedicated encryption or signing keys."""
        if not self.is_production:
            return
        default_secrets = {
            "",
            "local-pact-development-secret-key-at-least-32-chars",
            "change-me-local-pact-development-secret-key-at-least-32-chars",
        }
        if self.SECRET_KEY.strip() in default_secrets or len(self.SECRET_KEY.strip()) < 32:
            raise RuntimeError("Production requires a dedicated SECRET_KEY of at least 32 characters.")
        if len(self.OAUTH_ENCRYPTION_KEY.strip()) < 32:
            raise RuntimeError("Production requires a dedicated OAUTH_ENCRYPTION_KEY of at least 32 characters.")

    @property
    def effective_primary_llm(self) -> str:
        """Resolve primary LLM provider, honoring legacy LLM_PROVIDER override when set."""
        legacy = self.LLM_PROVIDER.strip().lower()
        if legacy:
            return legacy
        return self.PRIMARY_LLM_PROVIDER.strip().lower() or "gemini"

    @property
    def effective_fallback_llm(self) -> str:
        return self.FALLBACK_LLM_PROVIDER.strip().lower()

    @property
    def effective_openai_api_key(self) -> str:
        """Return whichever OpenAI/GPT API key env var is populated."""
        return (self.GPT_API_KEY or self.OPENAI_API_KEY).strip()

    @property
    def effective_gemini_api_key(self) -> str:
        return self.GEMINI_API_KEY.strip()

    @property
    def google_oauth_configured(self) -> bool:
        return bool(self.GOOGLE_CLIENT_ID.strip() and self.GOOGLE_CLIENT_SECRET.strip())

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def _normalize_db_url(cls, value: str) -> str:
        if isinstance(value, str):
            return normalize_database_url(value)
        return value

    @property
    def cors_origin_list(self) -> List[str]:
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
