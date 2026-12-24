import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    app_env: str = os.getenv("APP_ENV", "development")
    database_url: str = os.getenv(
        "DATABASE_URL",
        "postgresql+psycopg://postgres:postgres@postgres:5432/counselling",
    )
    # Migrations run as the table owner. The app connects as the restricted `app_user` role, which cannot bypass
    # row-level security. Unset means "same as DATABASE_URL" (development and tests, where one superuser does both).
    owner_database_url: str = (os.getenv("OWNER_DATABASE_URL") or os.getenv("DATABASE_URL")
                               or "postgresql+psycopg://postgres:postgres@postgres:5432/counselling")
    # Empty disables Redis; callers must degrade (rate limits per process, budgets fail closed for AI only).
    redis_url: str = os.getenv("REDIS_URL", "")
    jwt_secret: str = os.getenv("JWT_SECRET", "dev-secret")
    jwt_algorithm: str = os.getenv("JWT_ALGORITHM", "HS256")
    jwt_expire_minutes: int = int(os.getenv("JWT_EXPIRE_MINUTES", "60"))
    session_max_hours: float = float(os.getenv("SESSION_MAX_HOURS", "12"))
    model_fast: str = os.getenv("MODEL_FAST", "claude-haiku-5-5")
    model_smart: str = os.getenv("MODEL_SMART", "claude-sonnet-5-5")
    embedding_model: str = os.getenv("EMBEDDING_MODEL", "intfloat/multilingual-e5-small")
    embedding_threads: int = int(os.getenv("EMBEDDING_THREADS", "2"))
    fastembed_cache: str = os.getenv("FASTEMBED_CACHE_PATH", "/opt/fastembed")
    kb_dir: str = os.getenv("KB_DIR", "kb")
    kb_min_similarity: float = float(os.getenv("KB_MIN_SIMILARITY", "0.826"))


settings = Settings()
