"""OIDC Authorization Code with S256 PKCE, a one-time state and nonce."""

import base64
import hashlib
import secrets
import time
from urllib.parse import urlencode

import httpx
import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.deps import rate_limit_guard
from core.browser_auth import (
    browser_portal,
    cookie_options,
    destination,
    digest,
    issue,
    verified_identity,
)
from core.config import get_settings
from core.db.models import BrowserGrant, User
from core.db.session import get_db

router = APIRouter(
    prefix="/api/v1/auth", tags=["identity"], dependencies=[Depends(rate_limit_guard)]
)
CALLBACK = "/api/v1/auth/oidc/callback"


@router.get("/options")
async def options():
    from providers.stt.offline import OfflineEnglish

    cfg = get_settings()
    return {
        "samples": cfg.sample_catalog,
        "stores": [s["host"] for s in cfg.catalog_stores],
        "webSearch": cfg.enable_firecrawl_catalog and not cfg.sample_catalog,
        "onlineAdvice": bool(
            cfg.shopping_openrouter_key
            or cfg.openrouter_api_key
            or cfg.shopping_gemini_key
            or cfg.gemini_api_key
            or cfg.shopping_advice_key
        ),
        "voiceInput": "Deepgram Nova-3"
        if cfg.deepgram_api_key
        else "Groq Whisper"
        if cfg.speech_groq_key or cfg.groq_api_key
        else "Local English",
        "voiceOutput": "Deepgram Aura-2"
        if cfg.deepgram_api_key
        else "Cartesia"
        if cfg.cartesia_api_key
        else "Browser",
        "microphone": bool(
            cfg.deepgram_api_key
            or cfg.speech_groq_key
            or cfg.groq_api_key
            or OfflineEnglish().is_configured()
        ),
        "localEnglish": OfflineEnglish().is_configured()
        and not (cfg.deepgram_api_key or cfg.speech_groq_key or cfg.groq_api_key),
        "shopper": destination("shopper"),
        "staff": destination("staff"),
        "sso": cfg.oidc_ready,
        "demo": cfg.app_env == "local",
        "auth0": cfg.preview_auth0,
    }


@router.post("/logout")
async def logout(request: Request, response: Response, session: AsyncSession = Depends(get_db)):
    portal = browser_portal(request)
    name = "loom_" + portal
    await session.execute(
        delete(BrowserGrant).where(
            BrowserGrant.digest == digest(request.cookies.get(name, "")),
            BrowserGrant.portal == portal,
        )
    )
    await session.commit()
    response.delete_cookie(name, **cookie_options())
    return {"ok": True}


async def discovery(client, cfg):
    r = await client.get(cfg.oidc_issuer.rstrip("/") + "/.well-known/openid-configuration")
    r.raise_for_status()
    meta = r.json()
    if meta["issuer"] != cfg.oidc_issuer or not all(
        meta[k].startswith("https://")
        for k in ("authorization_endpoint", "token_endpoint", "jwks_uri")
    ):
        raise ValueError("Invalid provider metadata")
    return meta


def challenge(verifier):
    return (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    )


@router.get("/oidc/start")
async def start(request: Request, portal: str = "shopper", session: AsyncSession = Depends(get_db)):
    cfg = get_settings()
    if portal not in ("shopper", "staff") or not cfg.oidc_ready:
        raise HTTPException(503, "Single sign-on is not configured")
    try:
        async with httpx.AsyncClient(timeout=7) as client:
            meta = await discovery(client, cfg)
    except (ValueError, KeyError, httpx.HTTPError):
        return RedirectResponse(destination(portal) + "/?auth=unavailable", 303)
    verifier = secrets.token_urlsafe(48)
    state = secrets.token_urlsafe(32)
    session.add(
        BrowserGrant(
            digest=digest(state + verifier),
            tenant_id=cfg.oidc_tenant,
            portal=portal,
            expires=int(time.time()) + 300,
        )
    )
    await session.execute(delete(BrowserGrant).where(BrowserGrant.expires <= int(time.time())))
    await session.commit()
    params = dict(
        client_id=cfg.oidc_client_id,
        response_type="code",
        scope="openid email",
        redirect_uri=cfg.api_public_url.rstrip("/") + CALLBACK,
        state=state,
        nonce=digest("nonce" + verifier),
        code_challenge=challenge(verifier),
        code_challenge_method="S256",
    )
    if cfg.preview_auth0:
        params["prompt"] = "login"
        params["connection"] = "google-oauth2"
    response = RedirectResponse(meta["authorization_endpoint"] + "?" + urlencode(params), 303)
    response.set_cookie("loom_oidc", verifier, max_age=300, **cookie_options())
    return response


async def verified_subject(code, verifier, cfg):
    async with httpx.AsyncClient(timeout=8) as client:
        meta = await discovery(client, cfg)
        r = await client.post(
            meta["token_endpoint"],
            data=dict(
                code=code,
                client_id=cfg.oidc_client_id,
                client_secret=cfg.oidc_client_secret,
                redirect_uri=cfg.api_public_url.rstrip("/") + CALLBACK,
                code_verifier=verifier,
                grant_type="authorization_code",
            ),
        )
        r.raise_for_status()
        token = r.json()["id_token"]
        header = jwt.get_unverified_header(token)
        keys = await client.get(meta["jwks_uri"])
        keys.raise_for_status()
        jwk = next(
            (
                k
                for k in keys.json()["keys"]
                if k.get("kid") == header["kid"]
                and k.get("use", "sig") == "sig"
                and k.get("kty") == "RSA"
            ),
            None,
        )
        if not jwk:
            raise ValueError("Unknown signing key")
        claims = jwt.decode(
            token,
            jwt.PyJWK.from_dict(jwk).key,
            algorithms=["RS256"],
            audience=cfg.oidc_client_id,
            issuer=cfg.oidc_issuer,
            options={"require": ["exp", "iat", "sub", "nonce", "iss", "aud"]},
        )
        if (
            claims["nonce"] != digest("nonce" + verifier)
            or claims.get("azp", cfg.oidc_client_id) != cfg.oidc_client_id
            or (
                isinstance(claims["aud"], list) and len(claims["aud"]) > 1 and not claims.get("azp")
            )
        ):
            raise ValueError("Identity mismatch")
        if cfg.app_env != "local" and (
            not isinstance(claims.get("amr"), list) or "mfa" not in claims["amr"]
        ):
            raise ValueError("Identity provider must attest MFA")
        return claims


async def preview_account(session, cfg, claims, portal):
    """Bind to issuer + subject. Never link a password account by matching email."""
    from sqlalchemy.exc import IntegrityError

    sub = claims["sub"]
    email = claims.get("email")
    if (
        not cfg.preview_auth0
        or claims.get("email_verified") is not True
        or not isinstance(email, str)
        or "@" not in email
        or not isinstance(sub, str)
        or not sub.startswith("google-oauth2|")
        or not sub.split("|", 1)[1]
    ):
        return None
    admin = sub.startswith("google-oauth2|") and secrets.compare_digest(
        digest(email.strip().lower()), cfg.preview_google_admin_hash
    )
    if portal == "staff" and not admin:
        return None
    role = "admin" if admin and portal == "staff" else "customer"
    if admin and role == "customer":
        # A separate shopper identity never inherits the owner's staff privileges.
        sub = "shopper:" + sub
    alias = digest(cfg.oidc_issuer + "|" + sub) + "@sso.invalid"
    lookup = select(User).where(User.tenant_id == cfg.oidc_tenant, User.email == alias)
    user = await session.scalar(lookup)
    if user is None:
        user = User(
            tenant_id=cfg.oidc_tenant, email=alias, password_hash="!auth0", role=role, enabled=True
        )
        session.add(user)
        try:
            await session.flush()
        except IntegrityError:
            await session.rollback()
            user = await session.scalar(lookup)
    if not user or not user.enabled or not verified_identity(user) or user.role != role:
        return None
    return user


@router.get("/oidc/callback")
async def callback(
    request: Request, state: str = "", code: str = "", session: AsyncSession = Depends(get_db)
):
    cfg = get_settings()
    verifier = request.cookies.get("loom_oidc", "")
    if not cfg.oidc_ready or not state or not verifier:
        raise HTTPException(400, "Restart sign-in from the portal")
    portal = await session.scalar(
        delete(BrowserGrant)
        .where(
            BrowserGrant.digest == digest(state + verifier),
            BrowserGrant.user_id.is_(None),
            BrowserGrant.tenant_id == cfg.oidc_tenant,
            BrowserGrant.expires > int(time.time()),
        )
        .returning(BrowserGrant.portal)
    )
    await session.commit()
    if not portal:
        raise HTTPException(400, "Sign-in expired or already used")
    response = RedirectResponse(destination(portal) + "/?auth=denied", 303)
    response.delete_cookie("loom_oidc", **cookie_options())
    try:
        if not code:
            return response
        claims = await verified_subject(code, verifier, cfg)
        if cfg.preview_auth0:
            user = await preview_account(session, cfg, claims, portal)
        else:
            account_id = cfg.oidc_accounts.get(claims["sub"])
            if not account_id:
                return response
            user = await session.scalar(
                select(User).where(
                    User.tenant_id == cfg.oidc_tenant, User.id == account_id, User.enabled.is_(True)
                )
            )
        if not user:
            return response
        if cfg.preview_auth0 and portal == "staff" and user.totp_enabled:
            # One-use pending challenge, never a staff session until MFA succeeds.
            pending = secrets.token_urlsafe(40)
            session.add(
                BrowserGrant(
                    digest=digest(pending),
                    tenant_id=user.tenant_id,
                    user_id=user.id,
                    portal="staff_mfa",
                    expires=int(time.time()) + 180,
                )
            )
            await session.commit()
            response.set_cookie("loom_pending", pending, max_age=180, **cookie_options())
            response.headers["location"] = destination(portal) + "/?auth=verify"
            return response
        if user.totp_enabled and cfg.app_env == "local":
            response.headers["location"] = destination(portal) + "/?auth=mfa"
            return response
        response.headers["location"] = await issue(session, response, user, request)
    except (httpx.HTTPError, jwt.PyJWTError, ValueError, KeyError, TypeError):
        return response
    return response
