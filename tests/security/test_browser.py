"""Portal isolation and OIDC protocol checks with a local signing key."""

import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from apps.api.main import app
from apps.api.routers import identity
from providers.stt.adapters import LocalFallbackSTTProvider

LOGIN = "/api/v1/auth/login"
ME = "/api/v1/auth/me"
ADMIN = dict(tenant_id="demo-store", email="admin@loom.demo", password="admin-demo-pass-2026")
SHOP = dict(tenant_id="demo-store", email="priya@loom.demo", password="shopper-demo-pass-2026")


@pytest.mark.asyncio
async def test_sessions_and_ownership(isolated_db):
    shopper = {"origin": isolated_db.web_origin}
    staff = {"origin": isolated_db.admin_origin}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        r = await c.post(LOGIN, json=ADMIN, headers=shopper)
        assert r.json()["destination"] == staff["origin"] and "access_token" not in r.json()
        assert "HttpOnly" in r.headers["set-cookie"]
        assert (await c.get(ME, headers=shopper)).status_code == 401
        assert (await c.get("/api/v1/products", headers=staff)).status_code == 403
        assert (await c.get(ME, headers={"origin": "https://other.invalid"})).status_code == 403
        assert (
            await c.post(
                "/api/v1/auth/register", json={**SHOP, "tenant_id": "other-store", "role": "admin"}
            )
        ).status_code == 403
        r = await c.post(LOGIN, json=SHOP, headers=staff)
        assert r.json()["destination"] == shopper["origin"]
        voice = await c.post(
            "/api/v1/voice/utterance", headers=shopper, json={"transcript": "Show sneakers"}
        )
        cid = voice.json()["conversation_id"]
        history = (await c.get("/api/v1/conversations", headers=shopper)).json()["conversations"]
        assert (
            history[0]["id"] == cid
            and history[0]["messages"] == 2
            and "sneaker" in history[0]["summary"].lower()
        )
        assert "session_state" not in history[0]
        from core.db.models import Conversation
        from core.db.session import get_db_context

        async with get_db_context(tenant_id="demo-store") as db:
            row = await db.get(Conversation, cid)
            row.session_state = {"last_query": "black shoes up to 2999"}
            await db.commit()
        legacy = (await c.get("/api/v1/conversations", headers=shopper)).json()
        assert legacy["conversations"][0]["summary"] == "black shoes up to 2999"
        assert (await c.get("/api/v1/conversations", headers=staff)).status_code == 403
        r = await c.post(
            "/api/v1/auth/register", headers=shopper, json={**SHOP, "email": "second@example.org"}
        )
        assert r.is_success
        assert not (await c.get("/api/v1/conversations", headers=shopper)).json()["conversations"]
        assert (
            await c.get(f"/api/v1/conversations/{cid}/turns", headers=shopper)
        ).status_code == 404
        for url, payload in [
            ("voice/utterance", {"transcript": "hello"}),
            ("handoff", {"reason": "help"}),
            (f"voice/token?conversation_id={cid}", {}),
        ]:
            denied = await c.post(
                "/api/v1/" + url, json={"conversation_id": cid, **payload}, headers=shopper
            )
            assert denied.status_code == 404
        cookie = c.cookies.get("loom_staff")
        assert (await c.post("/api/v1/auth/logout", headers=staff)).is_success
        assert (
            await c.get(ME, headers={**staff, "cookie": "loom_staff=" + cookie})
        ).status_code == 401
        assert (await c.get(ME, headers=shopper)).is_success
        await c.post(LOGIN, json=SHOP, headers=shopper)
        erased = await c.delete("/api/v1/privacy/me", headers=shopper)
        assert erased.json()["deleted_conversations"] == 1
        assert (
            await c.get(f"/api/v1/conversations/{cid}/turns", headers=shopper)
        ).status_code == 404
        audio = await LocalFallbackSTTProvider().transcribe(bytes([255]) * 500)
        assert not audio.text and audio.confidence == 0


@pytest.mark.asyncio
async def test_oidc_code_binding(isolated_db, monkeypatch):
    cfg = isolated_db
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key = jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key(), as_dict=True)
    issuer = "https://identity.example"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        uid = (await c.post(LOGIN, json=ADMIN)).json()["user"]["id"]
        for name, value in dict(
            oidc_issuer=issuer,
            oidc_accounts={"mapped": uid},
            oidc_client_id="loom",
            oidc_client_secret="fake",
        ).items():
            monkeypatch.setattr(cfg, name, value)

        def provider(req):
            if req.url.path.endswith("openid-configuration"):
                return httpx.Response(
                    200,
                    json=dict(
                        issuer=issuer,
                        authorization_endpoint=issuer + "/authorize",
                        token_endpoint=issuer + "/token",
                        jwks_uri=issuer + "/keys",
                    ),
                )
            if req.url.path == "/keys":
                return httpx.Response(200, json={"keys": [dict(key, kid="key")]})
            params = parse_qs(req.content.decode())
            assert identity.challenge(params["code_verifier"][0]) == query["code_challenge"][0]
            now = int(time.time())
            token = jwt.encode(
                dict(
                    iss=issuer,
                    sub="mapped",
                    aud="loom",
                    iat=now,
                    exp=now + 60,
                    nonce="wrong" if params["code"] == ["bad"] else query["nonce"][0],
                ),
                private,
                algorithm="RS256",
                headers={"kid": "key"},
            )
            return httpx.Response(200, json={"id_token": token})

        monkeypatch.setattr(
            identity,
            "httpx",
            SimpleNamespace(
                AsyncClient=lambda **kw: httpx.AsyncClient(
                    transport=httpx.MockTransport(provider), **kw
                ),
                HTTPError=httpx.HTTPError,
            ),
        )
        for code in ("bad", "good"):
            start = await c.get("/api/v1/auth/oidc/start?portal=shopper")
            query = parse_qs(urlparse(start.headers["location"]).query)
            assert query["code_challenge_method"] == ["S256"]
            cookie = c.cookies.get("loom_oidc")
            args = dict(state=query["state"][0], code=code)
            r = await c.get(identity.CALLBACK, params=args)
            assert r.headers["location"] == (
                cfg.web_origin + "/?auth=denied" if code == "bad" else cfg.admin_origin
            )
            assert ("loom_staff" in c.cookies) == (code == "good")
            assert (
                await c.get(
                    identity.CALLBACK, params=args, headers={"cookie": "loom_oidc=" + cookie}
                )
            ).status_code == 400


@pytest.mark.asyncio
async def test_staff_mfa_and_viewer(isolated_db):
    from core.security import compute_totp

    staff = {"origin": isolated_db.admin_origin}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test", headers=staff
    ) as c:
        await c.post(LOGIN, json=ADMIN)
        secret = (await c.post("/api/v1/auth/totp/setup")).json()["secret"]
        code = compute_totp(secret)
        assert (await c.post("/api/v1/auth/totp/verify", json={"code": code})).is_success
        assert (await c.post("/api/v1/auth/totp/setup")).status_code == 409
        await c.post("/api/v1/auth/logout")
        assert (await c.post(LOGIN, json=ADMIN)).status_code == 401
        assert (await c.post(LOGIN, json={**ADMIN, "totp_code": compute_totp(secret)})).is_success
        await c.post(
            LOGIN, json={**ADMIN, "email": "viewer@loom.demo", "password": "viewer-demo-pass-2026"}
        )
        assert (await c.get("/api/admin/v1/clusters")).is_success
        assert (await c.post("/api/admin/v1/knowledge/1/preview")).status_code == 403
