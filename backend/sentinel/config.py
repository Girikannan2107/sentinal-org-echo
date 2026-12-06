"""Settings, read once from the environment. Secrets are never logged or returned by the API."""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _flag(name: str, default: bool) -> bool:
    v = _env(name)
    return default if not v else v.lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    database_url: str
    session_secret: str
    app_env: str
    on_vercel: bool
    cookie_secure: bool
    # demo data
    auto_seed: bool
    demo_password: str
    show_demo_logins: bool
    # models (all optional; every model feature has a heuristic fallback)
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    embedding_base_url: str
    embedding_api_key: str
    embedding_model: str
    embedding_dim: int
    rerank_base_url: str
    rerank_api_key: str
    rerank_model: str
    # limits
    max_upload_mb: int
    ingest_budget_s: float
    url_import_allowlist: str

    @property
    def llm_configured(self) -> bool:
        return bool(self.llm_base_url and self.llm_api_key and self.llm_model)

    @property
    def embeddings_configured(self) -> bool:
        return bool(self.embedding_base_url and self.embedding_api_key and self.embedding_model)

    @property
    def rerank_configured(self) -> bool:
        return bool(self.rerank_base_url and self.rerank_api_key and self.rerank_model)


@lru_cache
def get_settings() -> Settings:
    on_vercel = bool(_env("VERCEL"))
    url = _env("DATABASE_URL") or _env("POSTGRES_URL") or _env("POSTGRES_URL_NON_POOLING")
    budget = float(_env("INGEST_BUDGET_S", "0") or 0)
    return Settings(
        database_url=url,
        session_secret=_env("SESSION_SECRET"),
        app_env=_env("APP_ENV", "production" if on_vercel else "development"),
        on_vercel=on_vercel,
        cookie_secure=_flag("COOKIE_SECURE", on_vercel),
        auto_seed=_flag("AUTO_SEED_DEMO", True),
        demo_password=_env("DEMO_PASSWORD", "sentinel2026"),
        show_demo_logins=_flag("SHOW_DEMO_LOGINS", True),
        llm_base_url=_env("LLM_BASE_URL"),
        llm_api_key=_env("LLM_API_KEY"),
        llm_model=_env("LLM_MODEL"),
        embedding_base_url=_env("EMBEDDING_BASE_URL"),
        embedding_api_key=_env("EMBEDDING_API_KEY"),
        embedding_model=_env("EMBEDDING_MODEL"),
        embedding_dim=int(_env("EMBEDDING_DIM", "0") or 0),
        rerank_base_url=_env("RERANK_BASE_URL"),
        rerank_api_key=_env("RERANK_API_KEY"),
        rerank_model=_env("RERANK_MODEL"),
        max_upload_mb=int(_env("MAX_UPLOAD_MB", "8") or 8),
        ingest_budget_s=budget if budget > 0 else (40.0 if on_vercel else 0.0),
        url_import_allowlist=_env("URL_IMPORT_ALLOWLIST"),
    )


def reset_settings() -> None:
    get_settings.cache_clear()
