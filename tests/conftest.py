"""Shared pytest fixtures: isolated temporary SQLite database per test module."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

from core.config import get_settings, reset_settings_cache
from core.db.session import dispose_db, init_db
from gateway.router import reset_gateway_router

_EXTERNAL_KEY_VARS = (
    "SHOPPING_OPENROUTER_KEY",
    "SHOPPING_GEMINI_KEY",
    "SHOPPING_ADVICE_KEY",
    "SPEECH_GROQ_KEY",
    "GROQ_API_KEY",
    "GEMINI_API_KEY",
    "OPENROUTER_API_KEY",
    "DEEPGRAM_API_KEY",
    "CARTESIA_API_KEY",
    "FIRECRAWL_API_KEY",
    "LANGFUSE_PUBLIC_KEY",
    "LANGFUSE_SECRET_KEY",
)


@pytest.fixture(autouse=True)
def _isolate_external_providers(request, monkeypatch):
    is_live_e2e = os.environ.get("RUN_LIVE_E2E") == "1" and "e2e" in str(request.node.fspath)
    if not is_live_e2e:
        monkeypatch.setenv("APP_ENV", "local")
        monkeypatch.setenv("SAMPLE_CATALOG", "true")
        monkeypatch.setenv(
            "LOCAL_SPEECH_MODEL", str(Path(tempfile.gettempdir()) / "loom-no-model-for-tests")
        )
        monkeypatch.setenv("LLM_RECORD_CASSETTE", "false")
        monkeypatch.setenv("LLM_REPLAY_CASSETTE", "false")
        for var in _EXTERNAL_KEY_VARS:
            monkeypatch.setenv(var, "")
        monkeypatch.setenv("EMBEDDING_BACKEND", "deterministic")
        reset_settings_cache()
        reset_gateway_router()
    yield
    if not is_live_e2e:
        reset_settings_cache()
        reset_gateway_router()


@pytest.fixture()
async def isolated_db(monkeypatch):
    from core import security

    monkeypatch.setattr(security, "_rate_limiter", security.SlidingWindowRateLimiter())
    with tempfile.TemporaryDirectory() as tmp:
        db_file = Path(tmp) / "test.sqlite"
        monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
        monkeypatch.setenv("DATA_DIR", tmp)
        monkeypatch.setenv("JWT_SECRET", "test-only-super-secret-jwt-key-123456")
        reset_settings_cache()
        reset_gateway_router()
        await dispose_db()
        await init_db()
        from apps.api.main import seed_demo_tenant

        await seed_demo_tenant()
        yield get_settings()
        await dispose_db()
        reset_settings_cache()
        reset_gateway_router()
