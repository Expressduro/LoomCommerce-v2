"""Origin-specific, revocable web sessions. API clients retain bearer authentication."""

import hashlib
import secrets
import time

from fastapi import HTTPException, Response
from sqlalchemy import delete, select
from starlette.requests import HTTPConnection

from core.config import get_settings
from core.db.models import BrowserGrant, User


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def portal_for(role):
    if role == "customer":
        return "shopper"
    if role in {"admin", "reviewer", "viewer"}:
        return "staff"
    raise HTTPException(403, "Unsupported account role")


def destination(portal):
    cfg = get_settings()
    return (cfg.web_origin if portal == "shopper" else cfg.admin_origin).rstrip("/")


def browser_portal(conn: HTTPConnection):
    origin = conn.headers.get("origin")
    for portal in ("shopper", "staff"):
        if origin == destination(portal):
            return portal
    raise HTTPException(403, "Use the configured portal address")


def cookie_options():
    cfg = get_settings()
    return dict(
        httponly=True,
        secure=cfg.cookie_secure or cfg.app_env != "local",
        samesite="lax",
        path="/api",
    )


async def issue(session, response: Response, user: User, conn: HTTPConnection):
    portal = portal_for(user.role)
    name = "loom_" + portal
    now = int(time.time())
    ttl = get_settings().jwt_access_ttl_minutes * 60
    await session.execute(delete(BrowserGrant).where(BrowserGrant.expires <= now))
    if old := conn.cookies.get(name):
        await session.execute(
            delete(BrowserGrant).where(
                BrowserGrant.digest == digest(old), BrowserGrant.portal == portal
            )
        )
    value = secrets.token_urlsafe(40)
    session.add(
        BrowserGrant(
            digest=digest(value),
            tenant_id=user.tenant_id,
            user_id=user.id,
            portal=portal,
            expires=now + ttl,
        )
    )
    await session.commit()
    response.set_cookie(name, value, max_age=ttl, **cookie_options())
    return destination(portal)


def staff_prefix():
    # Bind the optional password to this verified administrator and issuer.
    cfg = get_settings()
    return "!auth0:" + digest(cfg.oidc_issuer + "|" + cfg.preview_google_admin_hash) + ":"


def verified_identity(user):
    return user.password_hash == "!auth0" or (
        user.role == "admin"
        and user.email.endswith("@sso.invalid")
        and user.totp_enabled
        and bool(user.totp_secret)
        and user.password_hash.startswith(staff_prefix())
    )


async def browser_user(conn, session):
    portal = browser_portal(conn)
    value = conn.cookies.get("loom_" + portal)
    if not value:
        raise HTTPException(401, "Sign in to continue")
    user = await session.scalar(
        select(User)
        .join(BrowserGrant, BrowserGrant.user_id == User.id)
        .where(
            BrowserGrant.digest == digest(value),
            BrowserGrant.portal == portal,
            BrowserGrant.tenant_id == User.tenant_id,
            BrowserGrant.expires > int(time.time()),
            User.enabled.is_(True),
        )
    )
    if user and portal == "staff" and get_settings().preview_auth0 and not verified_identity(user):
        raise HTTPException(401, "Sign in through Auth0")
    if not user or portal_for(user.role) != portal:
        raise HTTPException(401, "Your session expired. Please sign in again.")
    return user
