"""Run from the repository root with python -m scripts.check_neon. No chat content is printed."""

import asyncio

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from core.config import get_settings
from core.db.session import dispose_db, get_db_context, init_db
from scripts.neon_local import runtime_url


async def check():
    cfg = get_settings()
    cfg.app_env = "local"
    cfg.database_url = runtime_url()
    cfg.use_postgres_rls = True
    cfg.oidc_tenant = "demo-store"
    await init_db()
    async with get_db_context("demo-store") as db:
        summary = (
            (
                await db.execute(
                    text("""
            SELECT current_database() AS database,current_user AS runtime,
            current_setting('neon.branch_id') AS branch,
            (SELECT count(*) FROM users) AS accounts,
            (SELECT count(*) FROM conversations) AS chats,
            (SELECT count(*) FROM turns) AS turns,
            (SELECT count(*) FROM gap_clusters) AS clusters,
            (SELECT count(*) FROM knowledge_entries) AS lessons,
            (SELECT count(*) FROM audit_log) AS audit_events,
            (SELECT count(*) FROM eval_runs) AS evaluations
        """)
                )
            )
            .mappings()
            .one()
        )
        print(dict(summary))
        if not summary["accounts"]:
            raise RuntimeError("Run the development preview first")
        await db.execute(text("SELECT set_config('app.tenant_id','isolation-probe',true)"))
        if await db.scalar(text("SELECT count(*) FROM users")):
            raise RuntimeError("Unexpected tenant visibility")
        try:
            await db.execute(
                text(
                    "INSERT INTO browser_grants(digest,tenant_id,portal,expires) VALUES ('loom-check-denied','isolation-probe','shopper',0)"
                )
            )
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) != "42501" or "row-level security" not in str(
                exc.orig
            ):
                raise
        else:
            raise RuntimeError("Tenant write unexpectedly allowed")
        finally:
            await db.rollback()
        if not await db.scalar(text("SELECT count(*) FROM users")):
            raise RuntimeError("Connection context not restored")
        print("PASS: isolation, rejected cross-tenant write and transaction reset")


async def main():
    try:
        await check()
    finally:
        await dispose_db()


if __name__ == "__main__":
    asyncio.run(main())
