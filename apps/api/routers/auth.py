"""Authentication & TOTP MFA endpoints (/api/v1/auth/*)."""

from __future__ import annotations

import asyncio
import re
import secrets
import time

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.deps import AuthUser, get_current_user, rate_limit_guard
from core.browser_auth import (
    browser_portal,
    cookie_options,
    digest,
    issue,
    staff_prefix,
    verified_identity,
)
from core.config import get_settings
from core.db.models import BrowserGrant, User
from core.db.session import get_db
from core.security import (
    create_access_token,
    generate_totp_secret,
    get_rate_limiter,
    hash_password,
    verify_password,
    verify_totp,
)
from providers.catalog.mock_catalog import ensure_tenant_catalog

router = APIRouter(prefix="/api/v1/auth", tags=["auth"], dependencies=[Depends(rate_limit_guard)])


class RegisterRequest(BaseModel):
    tenant_id: str = Field(min_length=2, max_length=48, pattern=r"^[a-z0-9-]+$")
    email: str = Field(min_length=5, max_length=200)
    password: str = Field(min_length=12, max_length=256)
    role: str = Field(default="customer")


class LoginRequest(BaseModel):
    tenant_id: str = Field(min_length=2, max_length=48)
    email: str = Field(min_length=3, max_length=200)
    password: str = Field(min_length=1, max_length=256)
    totp_code: str | None = None


class TotpVerifyRequest(BaseModel):
    code: str = Field(min_length=6, max_length=6)


@router.post("/register")
async def register(
    body: RegisterRequest,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_db),
):
    if (
        get_settings().app_env != "local" or get_settings().preview_auth0
    ) and body.tenant_id.strip().lower() != get_settings().oidc_tenant:
        raise HTTPException(403, "Store unavailable")
    if request.headers.get("origin"):
        if browser_portal(request) == "staff" and get_settings().preview_auth0:
            raise HTTPException(403, "Staff accounts cannot be self-registered")
    ip = request.client.host if request.client else "local"
    if (
        get_settings().app_env != "local" or get_settings().preview_auth0
    ) and not get_rate_limiter().allow(f"identity:{ip}", limit_per_minute=12):
        raise HTTPException(429, "Please wait before trying to sign in again.")
    email = body.email.strip().lower()
    if get_settings().preview_auth0 and (
        email.endswith("@loom.demo") or digest(email) == get_settings().preview_google_admin_hash
    ):
        raise HTTPException(403, "Please use another shopper email or verified Google sign-in")
    if not body.password.strip():
        raise HTTPException(422, "Choose a nonblank password")
    if email.endswith("@sso.invalid"):
        raise HTTPException(400, "Reserved email domain")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise HTTPException(status_code=400, detail="Invalid email format")
    # Self-registration creates customer accounts; only new tenants can bootstrap an initial admin
    existing_tenant_user = (
        await session.execute(select(User.id).where(User.tenant_id == body.tenant_id).limit(1))
    ).scalar_one_or_none()

    role = "customer"
    if (
        body.role == "admin"
        and existing_tenant_user is None
        and not get_settings().preview_auth0
        and get_settings().allow_tenant_bootstrap
        and not request.headers.get("origin")
    ):
        role = "admin"
    elif body.role != "customer":
        raise HTTPException(
            status_code=403, detail="Only customers can self-register in existing stores"
        )

    if existing_tenant_user is None and role == "customer":
        raise HTTPException(403, "Registration requires an existing store")
    dup = (
        await session.execute(
            select(User.id).where(User.tenant_id == body.tenant_id, User.email == email)
        )
    ).scalar_one_or_none()
    if dup is not None:
        raise HTTPException(status_code=409, detail="Account already exists in this store")

    if get_settings().sample_catalog:
        await ensure_tenant_catalog(session, body.tenant_id)
    user = User(
        tenant_id=body.tenant_id,
        email=email,
        password_hash=await asyncio.to_thread(hash_password, body.password),
        role=role,
        enabled=True,
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    if request.headers.get("origin"):
        browser_portal(request)
        target = await issue(session, response, user, request)
        return {
            "destination": target,
            "user": {
                "id": user.id,
                "tenant_id": user.tenant_id,
                "role": user.role,
                "email": user.email,
                "totp_enabled": user.totp_enabled,
            },
        }
    token = create_access_token(user.id, user.tenant_id, user.role, user.email)
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "id": user.id,
            "tenant_id": user.tenant_id,
            "email": user.email,
            "role": user.role,
        },
    }


@router.post("/login")
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_db),
):
    if (
        get_settings().app_env != "local" or get_settings().preview_auth0
    ) and body.tenant_id.strip().lower() != get_settings().oidc_tenant:
        raise HTTPException(403, "Store unavailable")
    portal = browser_portal(request) if request.headers.get("origin") else None
    ip = request.client.host if request.client else "local"
    if (
        get_settings().app_env != "local" or get_settings().preview_auth0
    ) and not get_rate_limiter().allow(f"identity:{ip}", limit_per_minute=12):
        raise HTTPException(429, "Please wait before trying to sign in again.")
    email = body.email.strip().lower()
    cfg = get_settings()
    if cfg.preview_auth0 and portal == "staff":
        check_attempts(request, "staff")
        prefix = staff_prefix()
        user = await session.scalar(
            select(User).where(
                User.tenant_id == cfg.oidc_tenant,
                User.role == "admin",
                User.enabled.is_(True),
                User.password_hash.startswith(prefix),
            )
        )
        if (
            not user
            or not verified_identity(user)
            or not secrets.compare_digest(digest(email), cfg.preview_google_admin_hash)
            or not await asyncio.to_thread(
                verify_password, body.password, user.password_hash[len(prefix) :]
            )
        ):
            raise HTTPException(401, "Check your email, password and authenticator code")
        return await finish_staff(session, request, response, user, body.totp_code or "")
    user = await session.scalar(
        select(User).where(User.tenant_id == body.tenant_id.strip().lower(), User.email == email)
    )
    if (
        not user
        or not user.enabled
        or not await asyncio.to_thread(verify_password, body.password, user.password_hash)
    ):
        raise HTTPException(401, "Invalid credentials")
    if cfg.preview_auth0 and email.endswith("@loom.demo") and user.role == "customer":
        raise HTTPException(403, "Use a personal shopper account")
    if user.role != "customer" and (
        get_settings().app_env != "local" or get_settings().preview_auth0
    ):
        raise HTTPException(403, "Use staff single sign-on")
    if user.totp_enabled and user.totp_secret:
        if not body.totp_code or not verify_totp(user.totp_secret, body.totp_code):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Valid TOTP code required"
            )

    if request.headers.get("origin"):
        browser_portal(request)
        target = await issue(session, response, user, request)
        return {
            "destination": target,
            "user": {
                "id": user.id,
                "tenant_id": user.tenant_id,
                "role": user.role,
                "email": user.email,
                "totp_enabled": user.totp_enabled,
            },
        }
    token = create_access_token(user.id, user.tenant_id, user.role, user.email)
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "id": user.id,
            "tenant_id": user.tenant_id,
            "email": user.email,
            "role": user.role,
            "totp_enabled": user.totp_enabled,
        },
    }


@router.get("/me")
async def me(user: AuthUser = Depends(get_current_user)):
    return {
        "id": user.id,
        "tenant_id": user.tenant_id,
        "email": user.email,
        "role": user.role,
        "totp_enabled": user.totp_enabled,
    }


async def require_recent_staff_login(session: AsyncSession, request: Request, user: AuthUser):
    cfg = get_settings()
    if (
        browser_portal(request) != "staff"
        or user.role != "admin"
        or user.tenant_id != cfg.oidc_tenant
    ):
        raise HTTPException(403, "Verified staff account required")
    grant = await session.scalar(
        select(BrowserGrant).where(
            BrowserGrant.portal == "staff",
            BrowserGrant.user_id == user.id,
            BrowserGrant.digest == digest(request.cookies.get("loom_staff", "")),
            BrowserGrant.tenant_id == user.tenant_id,
        )
    )
    if not grant or grant.expires < time.time() + cfg.jwt_access_ttl_minutes * 60 - 300:
        raise HTTPException(
            403, "Sign out and sign in with Google again, then enroll within five minutes."
        )


def setup_digest(request, user):
    identity = request.cookies.get("loom_staff") or request.headers.get("Authorization", "")
    return digest(f"enroll|{user.tenant_id}|{user.id}|{identity}")


async def check_setup(session, request, user):
    pending = await session.scalar(
        select(BrowserGrant).where(
            BrowserGrant.portal == "totp_setup",
            BrowserGrant.user_id == user.id,
            BrowserGrant.tenant_id == user.tenant_id,
            BrowserGrant.digest == setup_digest(request, user),
            BrowserGrant.expires > int(time.time()),
        )
    )
    if not pending:
        raise HTTPException(
            403, "Setup expired. Open MFA setup again and scan the current QR code."
        )
    await session.delete(pending)


@router.post("/totp/setup")
async def totp_setup(
    request: Request,
    response: Response,
    user: AuthUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    if user.role not in ("admin", "reviewer"):
        raise HTTPException(status_code=403, detail="TOTP MFA is for admin/reviewer accounts")
    from urllib.parse import quote

    response.headers["Cache-Control"] = "no-store"
    check_attempts(request, "totp_setup")
    row = (
        await session.execute(
            select(User)
            .where(User.id == user.id, User.tenant_id == user.tenant_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    if get_settings().preview_auth0:
        await require_recent_staff_login(session, request, user)
    if row.totp_enabled:
        raise HTTPException(409, "Two-factor authentication is already enabled")
    # Bind pending setup to the same authenticated session. Reopening the
    # panel cannot invalidate the QR code while the user is pairing a device.
    key = setup_digest(request, user)
    pending = await session.scalar(
        select(BrowserGrant).where(
            BrowserGrant.portal == "totp_setup",
            BrowserGrant.user_id == user.id,
            BrowserGrant.tenant_id == user.tenant_id,
            BrowserGrant.digest == key,
            BrowserGrant.expires > int(time.time()),
        )
    )
    if not pending or not row.totp_secret:
        await session.execute(
            delete(BrowserGrant).where(
                BrowserGrant.portal == "totp_setup",
                BrowserGrant.user_id == user.id,
                BrowserGrant.tenant_id == user.tenant_id,
            )
        )
        row.totp_secret = generate_totp_secret()
        session.add(
            BrowserGrant(
                digest=key,
                portal="totp_setup",
                user_id=user.id,
                tenant_id=user.tenant_id,
                expires=int(time.time()) + 300,
            )
        )
    secret = row.totp_secret
    await session.commit()
    label = "Staff" if user.email.endswith("@sso.invalid") else user.email
    otpauth = f"otpauth://totp/LoomCommerce:{quote(label, safe='')}?secret={secret}&issuer=LoomCommerce&algorithm=SHA1&digits=6&period=30"
    return {"secret": secret, "otpauth_url": otpauth}


@router.post("/totp/verify")
async def totp_verify(
    request: Request,
    body: TotpVerifyRequest,
    user: AuthUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    if get_settings().preview_auth0:
        raise HTTPException(403, "Use staff password enrollment")
    row = (await session.execute(select(User).where(User.id == user.id))).scalar_one()
    check_attempts(request, "verify_setup")
    if row.totp_enabled or user.role not in ("admin", "reviewer"):
        raise HTTPException(403, "Staff setup required")
    if not row.totp_secret or not verify_totp(row.totp_secret, body.code):
        raise HTTPException(status_code=400, detail="Invalid TOTP code")
    await check_setup(session, request, user)
    row.totp_enabled = True
    await session.commit()
    return {"totp_enabled": True}


def check_attempts(request, action):
    ip = request.client.host if request.client else "local"
    if not get_rate_limiter().allow(f"{action}:{ip}", limit_per_minute=8):
        raise HTTPException(429, "Please wait a minute before trying again")


async def finish_staff(session, request, response, user, code):
    from sqlalchemy.exc import IntegrityError

    if not user.totp_enabled or not user.totp_secret or not verify_totp(user.totp_secret, code):
        raise HTTPException(
            401,
            "Check your email, password and authenticator code. Use the latest LoomCommerce code and automatic time on your phone.",
        )
    # Reject replay of a code even across simultaneous sign-ins.
    nonce = digest(f"staff-code|{user.id}|{user.totp_secret}|{code.strip()}")
    await session.execute(
        delete(BrowserGrant).where(
            BrowserGrant.digest == nonce, BrowserGrant.expires <= int(time.time())
        )
    )
    session.add(
        BrowserGrant(
            digest=nonce,
            portal="used_totp",
            user_id=user.id,
            tenant_id=user.tenant_id,
            expires=int(time.time()) + 95,
        )
    )
    try:
        target = await issue(session, response, user, request)
    except IntegrityError:
        await session.rollback()
        raise HTTPException(401, "Use a fresh authenticator code") from None
    return {
        "destination": target,
        "user": {
            "id": user.id,
            "tenant_id": user.tenant_id,
            "role": user.role,
            "email": user.email,
            "totp_enabled": True,
        },
    }


@router.post("/staff/verify")
async def pending_google(
    body: TotpVerifyRequest,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_db),
):
    cfg = get_settings()
    if not cfg.preview_auth0 or browser_portal(request) != "staff":
        raise HTTPException(403, "Staff sign-in required")
    check_attempts(request, "staff")
    uid = await session.scalar(
        delete(BrowserGrant)
        .where(
            BrowserGrant.portal == "staff_mfa",
            BrowserGrant.tenant_id == cfg.oidc_tenant,
            BrowserGrant.digest == digest(request.cookies.get("loom_pending", "")),
            BrowserGrant.expires > int(time.time()),
        )
        .returning(BrowserGrant.user_id)
    )
    row = await session.scalar(
        select(User).where(
            User.id == uid,
            User.tenant_id == cfg.oidc_tenant,
            User.role == "admin",
            User.enabled.is_(True),
        )
    )
    if not row or not verified_identity(row):
        raise HTTPException(401, "Restart Google sign-in")
    response.delete_cookie("loom_pending", **cookie_options())
    return await finish_staff(session, request, response, row, body.code)


class Enrollment(TotpVerifyRequest):
    email: str = Field(min_length=5, max_length=200)
    password: str = Field(min_length=15, max_length=256)


@router.post("/staff/enroll")
async def enroll(
    body: Enrollment,
    request: Request,
    response: Response,
    user: AuthUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    cfg = get_settings()
    if (
        not cfg.preview_auth0
        or browser_portal(request) != "staff"
        or user.role != "admin"
        or user.tenant_id != cfg.oidc_tenant
    ):
        raise HTTPException(403, "Verified staff account required")
    check_attempts(request, "enroll")
    row = await session.scalar(
        select(User).where(User.id == user.id, User.tenant_id == user.tenant_id).with_for_update()
    )
    await require_recent_staff_login(session, request, user)
    if not row or row.password_hash != "!auth0" or row.totp_enabled:
        raise HTTPException(409, "Password enrollment is already complete")
    if (
        not secrets.compare_digest(
            digest(body.email.strip().lower()), cfg.preview_google_admin_hash
        )
        or not row.totp_secret
        or not verify_totp(row.totp_secret, body.code)
    ):
        raise HTTPException(400, "Check the verified staff email and authenticator code")
    if len(body.password.strip()) < 15:
        raise HTTPException(422, "Choose a password with at least 15 characters")
    await check_setup(session, request, user)
    row.password_hash = staff_prefix() + await asyncio.to_thread(hash_password, body.password)
    row.totp_enabled = True
    await session.execute(
        delete(BrowserGrant).where(
            BrowserGrant.tenant_id == user.tenant_id, BrowserGrant.user_id == user.id
        )
    )
    return await finish_staff(session, request, response, row, body.code)
