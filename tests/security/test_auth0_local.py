from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from apps.api.main import app
from apps.api.routers import identity


@pytest.mark.asyncio
async def test_verified_google_boundary(isolated_db, monkeypatch):
    cfg = isolated_db
    for k, v in dict(
        oidc_issuer="https://tenant-test.us.auth0.com/",
        api_public_url="http://localhost:8460",
        oidc_client_id="client",
        oidc_client_secret="fake",
        preview_google_admin_hash=identity.digest("staff@example.org"),
    ).items():
        monkeypatch.setattr(cfg, k, v)

    async def discovery(*args):
        return {"authorization_endpoint": "https://example.org/authorize"}

    async def subject(code, *args):
        return dict(
            sub=code,
            email="staff@example.org" if code != "google-oauth2|2" else "test@example.org",
            email_verified=code != "google-oauth2|3",
        )

    monkeypatch.setattr(identity, "discovery", discovery)
    monkeypatch.setattr(identity, "verified_subject", subject)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        body = dict(
            tenant_id="demo-store", email="admin@loom.demo", password="admin-demo-pass-2026"
        )
        assert (await c.post("/api/v1/auth/login", json=body)).status_code == 403
        for sub, expected in [
            ("google-oauth2|3", cfg.admin_origin + "/?auth=denied"),
            ("auth0|1", cfg.admin_origin + "/?auth=denied"),
            ("google-oauth2|2", cfg.admin_origin + "/?auth=denied"),
            ("google-oauth2|1", cfg.admin_origin),
            ("google-oauth2|1", cfg.admin_origin),
        ]:
            r = await c.get("/api/v1/auth/oidc/start?portal=staff")
            assert parse_qs(urlparse(r.headers["location"]).query)["connection"] == [
                "google-oauth2"
            ]
            state = parse_qs(urlparse(r.headers["location"]).query)["state"][0]
            result = await c.get(identity.CALLBACK, params=dict(state=state, code=sub))
            assert result.headers["location"] == expected

        for sub in ["google-oauth2|2", "google-oauth2|1"]:
            r = await c.get("/api/v1/auth/oidc/start?portal=shopper")
            state = parse_qs(urlparse(r.headers["location"]).query)["state"][0]
            result = await c.get(identity.CALLBACK, params=dict(state=state, code=sub))
            assert result.headers["location"] == cfg.web_origin
        client_headers = {"Origin": cfg.web_origin}
        reg = await c.post(
            "/api/v1/auth/register",
            headers=client_headers,
            json={**body, "email": "new@example.org", "role": "customer"},
        )
        assert reg.status_code in {200, 201} and reg.json()["user"]["role"] == "customer"
        assert (
            await c.post(
                "/api/v1/auth/register", headers=client_headers, json={**body, "role": "admin"}
            )
        ).status_code == 403

        import time

        from core import security
        from core.security import compute_totp

        now = int(time.time())
        staff = {"Origin": cfg.admin_origin}
        url = "/api/v1/auth/"
        form = dict(email="staff@example.org", password="synthetic-staff-password", code="000000")
        assert (
            await c.post(url + "staff/enroll", json=form, headers=client_headers)
        ).status_code == 403
        assert (await c.post(url + "login", json=body, headers=staff)).status_code == 401
        with monkeypatch.context() as stale:
            stale.setattr(time, "time", lambda: now + 310)
            assert (await c.post(url + "totp/setup", headers=staff)).status_code == 403
        setup = await c.post(url + "totp/setup", headers=staff)
        secret = setup.json()["secret"]
        assert setup.headers["cache-control"] == "no-store"
        assert (await c.post(url + "totp/setup", headers=staff)).json()["secret"] == secret
        assert not (await c.get(url + "me", headers=staff)).json()["totp_enabled"]
        form["code"] = compute_totp(secret)
        assert (
            await c.post(
                url + "staff/enroll", json={**form, "email": "wrong@example.org"}, headers=staff
            )
        ).status_code == 400
        enrolled = await c.post(url + "staff/enroll", json=form, headers=staff)
        assert enrolled.is_success, enrolled.text
        assert (await c.get(url + "me", headers=staff)).json()["totp_enabled"]
        assert (await c.post(url + "totp/setup", headers=staff)).status_code == 409
        assert (await c.post(url + "logout", headers=staff)).is_success
        login = dict(
            tenant_id="demo-store",
            email=form["email"],
            password=form["password"],
            totp_code=form["code"],
        )
        assert (await c.post(url + "login", json=login, headers=staff)).status_code == 401
        assert (await c.post(url + "login", json=login, headers=client_headers)).status_code == 401
        monkeypatch.setattr(security.time, "time", lambda: now + 32)
        login["totp_code"] = compute_totp(secret)
        assert (
            await c.post(url + "login", json={**login, "password": "wrong"}, headers=staff)
        ).status_code == 401
        assert (await c.post(url + "login", json=login, headers=staff)).is_success
        assert (await c.get("/api/admin/v1/dashboard", headers=staff)).is_success
        await c.post(url + "logout", headers=staff)
        start = await c.get(url + "oidc/start?portal=staff")
        state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
        result = await c.get(identity.CALLBACK, params=dict(state=state, code="google-oauth2|1"))
        assert result.headers["location"].endswith("?auth=verify")
        assert (await c.get(url + "me", headers=staff)).status_code == 401
        monkeypatch.setattr(security.time, "time", lambda: now + 65)
        assert (
            await c.post(url + "staff/verify", headers=staff, json={"code": compute_totp(secret)})
        ).is_success
        assert (await c.get(url + "me", headers=staff)).json()["role"] == "admin"
