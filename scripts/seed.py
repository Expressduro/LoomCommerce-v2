"""Seed synthetic demo tenant (`demo-store`) and 200 catalog products."""

import asyncio

from apps.api.main import seed_demo_tenant
from core.db.session import dispose_db, init_db


async def run() -> None:
    await init_db()
    await seed_demo_tenant()
    await dispose_db()
    print("Seeded demo-store with 200 products and role accounts.")


if __name__ == "__main__":
    asyncio.run(run())
