"""Centralized configuration and secrets loader.

Rule (Section 5 & AGENTS.md): No other module reads os.environ directly for secrets or config.
"""

from __future__ import annotations

import re
import secrets
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path

from dotenv import dotenv_values
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = ROOT_DIR / "data"


AUTH0_DOMAIN = r"https://[a-z0-9-]+(?:\.[a-z0-9-]+)*\.auth0\.com/"


def preview_settings(path: Path = ROOT_DIR / ".env.preview") -> dict[str, str]:
    """Read only local preview identifiers. Secrets remain in Windows credential storage."""
    if not path.is_file():
        return {}
    data = dotenv_values(path, interpolate=False)
    fields = {
        "NEON_HOST": r"[a-z0-9-]+(?:\.[a-z0-9-]+)*\.neon\.tech",
        "NEON_BRANCH": r"br-[a-z0-9-]+",
        "AUTH0_ISSUER": AUTH0_DOMAIN,
        "AUTH0_CLIENT_ID": r"[A-Za-z0-9_-]{8,128}",
        "ADMIN_EMAIL_SHA256": r"[0-9a-f]{64}",
    }
    auth = any(data.get(k) for k in fields if not k.startswith("NEON_"))
    result = {}
    for key, pattern in fields.items():
        value = data.get(key) or ""
        if not auth and not key.startswith("NEON_"):
            continue
        if not re.fullmatch(pattern, value):
            raise ValueError(f"Missing or invalid {key} in .env.preview")
        result[key] = value
    return result


def _load_or_create_jwt_secret(data_dir: Path) -> str:
    data_dir.mkdir(parents=True, exist_ok=True)
    key_path = data_dir / "jwt.key"
    if key_path.exists():
        val = key_path.read_text(encoding="utf-8").strip()
        if len(val) >= 32:
            return val
    generated = secrets.token_urlsafe(48)
    try:
        with key_path.open("x", encoding="utf-8") as fh:
            fh.write(generated)
    except FileExistsError:
        return key_path.read_text(encoding="utf-8").strip()
    return generated


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ROOT_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Runtime & Database
    app_env: str = "local"
    sample_catalog: bool = False
    database_url: str = f"sqlite+aiosqlite:///{(DEFAULT_DATA_DIR / 'loom_v2.sqlite').as_posix()}"
    use_postgres_rls: bool = False
    data_dir: Path = DEFAULT_DATA_DIR

    # Security & Auth
    jwt_secret: str = ""
    jwt_algorithm: str = "HS256"
    jwt_access_ttl_minutes: int = 30
    jwt_refresh_ttl_days: int = 7
    cookie_secure: bool = False
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_tenant: str = "demo-store"
    # Pre-provisioned mapping of immutable provider subjects to local accounts.
    preview_google_admin_hash: str = ""
    oidc_accounts: dict[str, int] = {}
    allow_tenant_bootstrap: bool = False

    @property
    def oidc_ready(self) -> bool:
        return bool(
            self.oidc_issuer.startswith("https://")
            and self.oidc_client_id
            and self.oidc_client_secret
            and (self.oidc_accounts or self.preview_auth0)
        )

    @property
    def preview_auth0(self) -> bool:
        return bool(
            self.app_env == "local"
            and self.preview_google_admin_hash
            and self.oidc_tenant == "demo-store"
            and re.fullmatch(AUTH0_DOMAIN, self.oidc_issuer)
            and self.api_public_url == "http://localhost:8460"
        )

    rate_limit_per_minute: int = 120

    # Separate Origins (Section 3.1 & 10.3)
    web_origin: str = "http://localhost:3000"
    admin_origin: str = "http://localhost:3001"
    api_public_url: str = "http://localhost:8000"

    # LLM Providers (Section 5)
    groq_api_key: str = ""
    shopping_openrouter_key: str = ""
    shopping_gemini_key: str = ""
    shopping_advice_key: str = ""
    speech_groq_key: str = ""
    groq_model_live: str = "llama-3.3-70b-versatile"
    groq_model_fast: str = "llama-3.1-8b-instant"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    gemini_model_judge: str = "gemini-2.5-pro"
    openrouter_api_key: str = ""
    openrouter_model: str = "nvidia/nemotron-3.5-lightning:free"
    llm_record_cassette: bool = False
    llm_replay_cassette: bool = False
    cassette_path: Path = ROOT_DIR / "evals" / "cassettes" / "recorded_evals.json"

    # Voice (LiveKit, STT, TTS)
    local_speech_model: Path | None = None
    livekit_url: str = ""
    livekit_api_key: str = ""
    livekit_api_secret: str = ""
    deepgram_api_key: str = ""
    cartesia_api_key: str = ""

    # Catalog & Research (Firecrawl)
    firecrawl_api_key: str = ""
    enable_firecrawl_catalog: bool = False
    enable_firecrawl_admin_research: bool = True
    catalog_stores_file: Path = ROOT_DIR / "providers/catalog/stores.json"
    catalog_discovery: bool = True

    @property
    def catalog_stores(self):
        import json
        import re

        entries = json.loads(self.catalog_stores_file.read_text(encoding="utf8"))
        for store in entries:
            if not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", store["host"]) or not store["name"]:
                raise ValueError("Invalid store configuration")
        return entries

    allowed_purchase_domains: str = "northline.example,daymark.example,nike.com,adidas.co.in,puma.com,amazon.in,flipkart.com,myntra.com,ajio.com"

    # Embeddings
    embedding_backend: str = "auto"  # auto | fastembed | deterministic
    embedding_model_version: str = "paraphrase-multilingual-minilm-v1"
    embedding_dim: int = 384

    # Observability
    otel_exporter_otlp_endpoint: str = ""
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "http://localhost:3002"

    # Budget Guards & Thresholds
    daily_provider_request_cap_groq: int = 14400
    daily_provider_request_cap_gemini: int = 1500
    daily_provider_request_cap_openrouter: int = 50
    circuit_breaker_quota_pct: float = 0.80
    session_max_tokens: int = 24000
    session_max_minutes: int = 30
    high_risk_publish_alert_threshold: int = 5

    # Prompt Budgets (Section 7.10)
    core_prompt_token_cap: int = 1200
    retrieved_knowledge_token_cap: int = 1500
    retrieved_rules_examples_token_cap: int = 500

    # Release Gate Targets (Section 7.8)
    gate_min_paraphrase_pass_rate: float = 0.90
    gate_min_negative_control_pass_rate: float = 1.00
    gate_max_added_p95_latency_ms: float = 50.0

    @property
    def is_postgres(self) -> bool:
        return self.database_url.startswith("postgresql")

    @property
    def allowed_domains_set(self) -> set[str]:
        return {s["host"] for s in self.catalog_stores} | {
            d.strip().lower() for d in self.allowed_purchase_domains.split(",") if d.strip()
        }

    @property
    def cors_origins(self) -> list[str]:
        origins = [self.web_origin.rstrip("/"), self.admin_origin.rstrip("/")]
        for origin in list(origins):
            if self.app_env == "local" and "localhost" in origin:
                origins.append(origin.replace("localhost", "127.0.0.1"))
        return list(dict.fromkeys(origins))

    def validate_public(self):
        from urllib.parse import urlsplit

        if self.app_env == "local":
            return
        origins = [self.web_origin, self.admin_origin, self.api_public_url]
        for url in origins:
            parsed = urlsplit(url)
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or parsed.username
                or parsed.password
                or parsed.path
                or parsed.query
                or parsed.fragment
                or parsed.hostname in {"localhost", "127.0.0.1", "::1"}
            ):
                raise ValueError("Configure HTTPS portal and API origins without paths")
        if len({urlsplit(url).hostname for url in origins}) != 3:
            raise ValueError("Use separate shopper, staff and API hosts")
        if (
            self.allow_tenant_bootstrap
            or self.sample_catalog
            or not self.cookie_secure
            or len(self.jwt_secret) < 32
            or len(set(self.jwt_secret)) < 12
        ):
            raise ValueError(
                "Disable bootstrap and samples. Require secure cookies and a strong signing key"
            )
        if not self.is_postgres or not self.use_postgres_rls:
            raise ValueError("Public mode requires PostgreSQL with row security")
        if self.llm_record_cassette or self.llm_replay_cassette:
            raise ValueError("Disable test recording and replay for public traffic")
        if not self.oidc_ready or self.oidc_tenant == "demo-store" or not self.oidc_tenant.strip():
            raise ValueError("Configure staff SSO and a separate non-demo tenant")

    def resolved_jwt_secret(self) -> str:
        if self.jwt_secret and len(self.jwt_secret) >= 16:
            return self.jwt_secret
        return _load_or_create_jwt_secret(self.data_dir)


evaluation_settings: ContextVar[Settings | None] = ContextVar("evaluation_settings", default=None)


def get_settings() -> Settings:
    return evaluation_settings.get() or _default_settings()


@lru_cache(maxsize=1)
def _default_settings() -> Settings:
    settings = Settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    return settings


def reset_settings_cache() -> None:
    _default_settings.cache_clear()
