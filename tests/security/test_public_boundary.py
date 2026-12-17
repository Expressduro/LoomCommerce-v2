import base64
import secrets

import httpx
import pytest

from apps.api.main import app
from core.config import Settings
from core.evidence import approved_text
from core.security import SlidingWindowRateLimiter


def test_public_startup_rejects_unsafe_configuration():
    cfg = Settings(_env_file=None, app_env="pilot")
    with pytest.raises(ValueError):
        cfg.validate_public()
    cfg.web_origin = "https://shop.store.example"
    cfg.admin_origin = "https://staff.store.example"
    cfg.api_public_url = "https://api.store.example"
    cfg.database_url = "postgresql+asyncpg://database/store"
    cfg.jwt_secret = secrets.token_urlsafe(48)
    cfg.sample_catalog = False
    cfg.cookie_secure = True
    cfg.use_postgres_rls = True
    cfg.oidc_issuer = "https://id.store.example"
    cfg.oidc_client_id = "app"
    cfg.oidc_client_secret = secrets.token_urlsafe()
    cfg.oidc_tenant = "staff-trial"
    cfg.oidc_accounts = {"test-user": 1}
    cfg.validate_public()
    for field, value in (
        ("sample_catalog", True),
        ("cookie_secure", False),
        ("allow_tenant_bootstrap", True),
        ("jwt_secret", "short"),
        ("use_postgres_rls", False),
        ("oidc_accounts", {}),
        ("llm_record_cassette", True),
        ("web_origin", cfg.admin_origin),
    ):
        with pytest.raises(ValueError):
            cfg.model_copy(update={field: value}).validate_public()


def test_approved_copy_preserves_exceptions():
    data = [dict(id=8, statement="Exchange within one week.", exceptions=["Excludes worn items."])]
    assert (
        approved_text(data, [8, 8])
        == "Exchange within one week. Exception: Excludes worn items. [K:8]"
    )
    with pytest.raises(KeyError):
        approved_text(data, [12])


def test_throttle_isolation():
    limiter = SlidingWindowRateLimiter()
    assert limiter.allow("a", 1)
    assert not limiter.allow("a", 1)
    assert limiter.allow("b", 1)


@pytest.mark.asyncio
async def test_data_minimization_and_voice_validation(isolated_db):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        login = "/api/v1/auth/login"
        res = await client.post(login, json={"password": "private-fixture", "tenant_id": ""})
        assert res.status_code == 422 and "private-fixture" not in res.text
        assert (await client.post(login, content=b"x" * 131073)).status_code == 413
        auth = await client.post(
            login,
            json={
                "tenant_id": "demo-store",
                "email": "priya@loom.demo",
                "password": "shopper-demo-pass-2026",
            },
        )
        headers = {"Authorization": "Bearer " + auth.json()["access_token"]}
        for body in (
            {"audio_b64": "!"},
            {"audio_b64": base64.b64encode(b"synthetic text").decode()},
            {"audio_b64": "UklGRg==", "transcript": "test"},
            {"transcript": "  "},
        ):
            reply = await client.post("/api/v1/voice/utterance", json=body, headers=headers)
            assert reply.status_code == 422
        # Valid WAV header with no decodable samples must never become knowledge.
        res = await client.post(
            "/api/v1/voice/utterance", json={"audio_b64": "UklGRgAAAAA="}, headers=headers
        )
        assert res.status_code == 200 and "repeat" in res.json()["reply"]
