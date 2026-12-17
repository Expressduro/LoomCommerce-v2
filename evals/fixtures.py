"""Standalone offline evaluations use disposable synthetic accounts and products."""

import os
import tempfile
from pathlib import Path

from sqlalchemy import select

from core.config import reset_settings_cache
from core.db.models import User
from core.db.session import dispose_db, init_db


async def shopper_id(session):
    return (
        await session.execute(
            select(User.id).where(
                User.tenant_id == "demo-store",
                User.role == "customer",
                User.email == "priya@loom.demo",
            )
        )
    ).scalar_one()


async def offline_run(evaluate):
    from apps.api.main import seed_demo_tenant
    from gateway.router import reset_gateway_router

    with tempfile.TemporaryDirectory() as folder:
        env = dict(
            APP_ENV="local",
            SAMPLE_CATALOG="true",
            DATA_DIR=folder,
            DATABASE_URL="sqlite+aiosqlite:///" + (Path(folder) / "eval.sqlite").as_posix(),
            EMBEDDING_BACKEND="deterministic",
            ENABLE_FIRECRAWL_CATALOG="false",
            LLM_RECORD_CASSETTE="false",
            RUN_LIVE_EVALS="0",
        )
        for name in ("GROQ", "GEMINI", "OPENROUTER", "DEEPGRAM", "CARTESIA", "FIRECRAWL"):
            env[name + "_API_KEY"] = ""
        for name in (
            "SHOPPING_OPENROUTER_KEY",
            "SHOPPING_GEMINI_KEY",
            "SHOPPING_ADVICE_KEY",
            "SPEECH_GROQ_KEY",
        ):
            env[name] = ""
        previous = {key: os.environ.get(key) for key in env}
        await dispose_db()
        os.environ.update(env)
        reset_settings_cache()
        reset_gateway_router()
        try:
            await init_db()
            await seed_demo_tenant()
            return await evaluate()
        finally:
            await dispose_db()
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
            reset_settings_cache()
            reset_gateway_router()
