"""FastAPI Edge Service entrypoint (Section 3.1 & 10.3)."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import select

from apps.api.routers.admin import router as admin_router
from apps.api.routers.auth import router as auth_router
from apps.api.routers.customer import router as customer_router
from apps.api.routers.identity import router as identity_router
from core.config import get_settings
from core.db.models import User
from core.db.session import dispose_db, get_db_context, init_db
from core.security import hash_password
from providers.catalog.mock_catalog import ensure_tenant_catalog


async def seed_demo_tenant() -> None:
    """Seed synthetic `demo-store` with 200 catalog items and role-separated test accounts."""
    demo_tenant = "demo-store"
    demo_users = [
        ("admin@loom.demo", "admin-demo-pass-2026", "admin"),
        ("reviewer@loom.demo", "reviewer-demo-pass-2026", "reviewer"),
        ("viewer@loom.demo", "viewer-demo-pass-2026", "viewer"),
        ("priya@loom.demo", "shopper-demo-pass-2026", "customer"),
    ]
    async with get_db_context(tenant_id=demo_tenant) as session:
        if get_settings().sample_catalog:
            await ensure_tenant_catalog(session, demo_tenant)
        for email, pwd, role in demo_users:
            exists = (
                await session.execute(
                    select(User.id).where(User.tenant_id == demo_tenant, User.email == email)
                )
            ).scalar_one_or_none()
            if exists is None:
                session.add(
                    User(
                        tenant_id=demo_tenant,
                        email=email,
                        password_hash=hash_password(pwd),
                        role=role,
                        enabled=True,
                    )
                )
        await session.commit()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await init_db()
    if get_settings().app_env == "local":
        await seed_demo_tenant()
    yield
    await dispose_db()


def create_app() -> FastAPI:
    settings = get_settings()
    settings.validate_public()
    local = settings.app_env == "local"
    app = FastAPI(
        docs_url="/docs" if local else None,
        redoc_url="/redoc" if local else None,
        openapi_url="/openapi.json" if local else None,
        title="LoomCommerce v2 API",
        version="2.0.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.middleware("http")
    async def security_headers(request, call_next):
        if not local and request.url.path == "/metrics":
            return Response(status_code=404)
        if request.method in {"POST", "PUT", "PATCH"}:
            size = request.headers.get("content-length", "")
            limit = 6100000 if request.url.path == "/api/v1/voice/utterance" else 131072
            if not size.isdecimal() or len(size) > 10 or "transfer-encoding" in request.headers:
                return Response(status_code=411)
            if int(size) > limit:
                return Response(status_code=413)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
        )
        return response

    from fastapi.exceptions import RequestValidationError
    from fastapi.responses import JSONResponse

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request, exc):
        return JSONResponse({"detail": "Please check the submitted fields."}, status_code=422)

    from providers.catalog.retailer import CatalogUnavailable

    @app.exception_handler(CatalogUnavailable)
    async def seller_unavailable(request, exc):
        return JSONResponse(
            {"detail": "The seller catalog is temporarily unavailable. Please retry."},
            status_code=503,
        )

    app.include_router(auth_router)
    app.include_router(identity_router)
    app.include_router(customer_router)
    app.include_router(admin_router)

    @app.get("/health")
    async def health():
        info = {"status": "ok", "service": "loomcommerce-v2-api"}
        if settings.app_env == "local":
            info["storage"] = "postgresql" if settings.is_postgres else "sqlite"
        return info

    @app.get("/metrics")
    async def metrics():
        return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return app


app = create_app()
