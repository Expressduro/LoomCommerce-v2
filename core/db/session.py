"""Async SQLAlchemy 2 engine & session management supporting PostgreSQL+pgvector and SQLite."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from core.config import get_settings
from core.db.models import Base

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None
_engine_url: str | None = None


def get_engine() -> AsyncEngine:
    global _engine, _session_factory, _engine_url
    settings = get_settings()
    if _engine is None or _engine_url != settings.database_url:
        connect_args = {"timeout": 15} if settings.database_url.startswith("sqlite") else {}
        if settings.is_postgres and (settings.app_env != "local" or settings.use_postgres_rls):
            connect_args = (
                {"options": "-c search_path=pg_catalog,admin,public"}
                if "+psycopg:" in settings.database_url
                else {"server_settings": {"search_path": "pg_catalog,admin,public"}}
            )
        if settings.is_postgres and settings.app_env == "local" and settings.use_postgres_rls:
            import ssl

            import certifi

            connect_args["ssl"] = ssl.create_default_context(cafile=certifi.where())
            connect_args["timeout"] = 10
        _engine = create_async_engine(
            settings.database_url,
            echo=False,
            pool_pre_ping=True,
            connect_args=connect_args,
        )
        if settings.is_postgres and (settings.app_env != "local" or settings.use_postgres_rls):

            @event.listens_for(_engine.sync_engine, "begin")
            def tenant_context(conn):
                conn.execute(
                    text(
                        "SELECT set_config('search_path','pg_catalog,admin,public',true), set_config('app.tenant_id', :tid, true)"
                    ),
                    {"tid": settings.oidc_tenant},
                )

        if settings.database_url.startswith("sqlite"):

            @event.listens_for(_engine.sync_engine, "connect")
            def _sqlite_pragma(dbapi_conn, _conn_record):
                cur = dbapi_conn.cursor()
                cur.execute("PRAGMA journal_mode=WAL;")
                cur.execute("PRAGMA foreign_keys=ON;")
                cur.close()

        _session_factory = async_sessionmaker(
            bind=_engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )
        _engine_url = settings.database_url
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    get_engine()
    assert _session_factory is not None
    return _session_factory


async def init_db() -> None:
    engine = get_engine()
    settings = get_settings()
    async with engine.begin() as conn:
        if settings.app_env != "local" or (settings.is_postgres and settings.use_postgres_rls):
            settings.validate_public()
            if settings.app_env == "local":
                from scripts.neon_local import BRANCH, ROLE

                actual = (
                    await conn.execute(
                        text("SELECT current_setting('neon.branch_id',true),current_user")
                    )
                ).one()
                if tuple(actual) != (BRANCH, ROLE) or settings.oidc_tenant != "demo-store":
                    raise RuntimeError("Refusing to seed an unexpected Neon branch, role or tenant")
            bypass = await conn.scalar(
                text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname=current_user")
            )
            if bypass:
                raise RuntimeError("Use a restricted application role")
            # Public workers have no DDL privileges and must be subject to row policies.
            names = [table.name for table in Base.metadata.sorted_tables if "tenant_id" in table.c]
            missing = (
                (
                    await conn.execute(
                        text("""
                SELECT name FROM unnest(CAST(:names AS text[])) AS x(name)
                WHERE row_security_active(to_regclass(name)) IS NOT TRUE
            """),
                        {"names": names},
                    )
                )
                .scalars()
                .all()
            )
            if missing:
                raise RuntimeError(f"Row security unavailable for {missing}")
            return
        if settings.is_postgres:
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            await conn.execute(text("CREATE SCHEMA IF NOT EXISTS admin"))
        await conn.run_sync(Base.metadata.create_all)
        if settings.database_url.startswith("sqlite"):
            await conn.execute(
                text("""CREATE INDEX IF NOT EXISTS ix_policy_scope_v2 ON knowledge_entries
                (tenant_id, status, lower(trim(coalesce(json_extract(scope, '$.seller'),''))),
                lower(trim(coalesce(json_extract(scope, '$.category'),''))))""")
            )


async def dispose_db() -> None:
    global _engine, _session_factory, _engine_url
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _session_factory = None
    _engine_url = None


@asynccontextmanager
async def get_db_context(tenant_id: str | None = None) -> AsyncIterator[AsyncSession]:
    factory = get_session_factory()
    async with factory() as session:
        if (
            tenant_id
            and (get_settings().app_env != "local" or get_settings().use_postgres_rls)
            and tenant_id != get_settings().oidc_tenant
        ):
            raise ValueError("Tenant mismatch")
        if tenant_id and get_settings().is_postgres and get_settings().use_postgres_rls:
            await session.execute(
                text(
                    "SELECT set_config('search_path','pg_catalog,admin,public',true), set_config('app.tenant_id', :tid, true)"
                ),
                {"tid": tenant_id},
            )
        yield session


async def get_db() -> AsyncIterator[AsyncSession]:
    async with get_db_context() as session:
        yield session
