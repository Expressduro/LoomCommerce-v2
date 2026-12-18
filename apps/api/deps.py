"""Authentication, RBAC, and Rate-Limiting dependencies for FastAPI."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import HTTPConnection

from core.browser_auth import browser_user
from core.db.models import User
from core.db.session import get_db
from core.security import decode_access_token, get_rate_limiter


@dataclass
class AuthUser:
    id: int
    tenant_id: str
    email: str
    role: str
    totp_enabled: bool = False


async def rate_limit_guard(conn: HTTPConnection) -> None:
    ip = conn.client.host if conn.client else "unknown"
    # Read-only dashboard refreshes must not consume shopper or login
    # capacity on a shared network. Keep the same IP cap and user checks.
    refresh = conn.scope.get("method") == "GET" and conn.scope.get("path") in {
        "/api/admin/v1/review-changes",
        "/api/admin/v1/dashboard",
    }
    bucket = "dashboard" if refresh else "ip"
    if not get_rate_limiter().allow(f"{bucket}:{ip}"):
        raise HTTPException(status_code=429, detail="Rate limit exceeded")


async def get_current_user(
    conn: HTTPConnection,
    authorization: str | None = Header(default=None),
    session: AsyncSession = Depends(get_db),
) -> AuthUser:
    if not authorization and conn.headers.get("origin"):
        row = await browser_user(conn, session)
        if not get_rate_limiter().allow(f"user:{row.tenant_id}:{row.id}", limit_per_minute=180):
            raise HTTPException(429, "Session rate limit exceeded")
        return AuthUser(
            id=row.id,
            tenant_id=row.tenant_id,
            email=row.email,
            role=row.role,
            totp_enabled=row.totp_enabled,
        )
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing bearer token")
    token = authorization.split(" ", 1)[1].strip()
    try:
        payload = decode_access_token(token)
        uid = int(payload["sub"])
        tid = str(payload["tenant_id"])
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token"
        ) from exc

    user = (
        await session.execute(
            select(User).where(User.id == uid, User.tenant_id == tid, User.enabled.is_(True))
        )
    ).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not active")

    from core.config import get_settings

    if get_settings().preview_auth0 and user.role != "customer":
        raise HTTPException(403, "Sign in with Google on the staff portal")
    if not get_rate_limiter().allow(f"user:{user.tenant_id}:{user.id}", limit_per_minute=180):
        raise HTTPException(status_code=429, detail="Session rate limit exceeded")

    return AuthUser(
        id=user.id,
        tenant_id=user.tenant_id,
        email=user.email,
        role=user.role,
        totp_enabled=user.totp_enabled,
    )


async def require_customer(user: AuthUser = Depends(get_current_user)) -> AuthUser:
    if user.role != "customer":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
    return user


async def require_admin_read(user: AuthUser = Depends(get_current_user)) -> AuthUser:
    if user.role not in ("admin", "reviewer", "viewer"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin, reviewer, or viewer role required",
        )
    return user


async def require_admin_write(user: AuthUser = Depends(get_current_user)) -> AuthUser:
    if user.role not in ("admin", "reviewer"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin or reviewer write role required",
        )
    return user


async def require_reviewer(user: AuthUser = Depends(get_current_user)) -> AuthUser:
    if user.role != "reviewer":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Reviewer role required for high-risk approval",
        )
    return user
