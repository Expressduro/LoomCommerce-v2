"""Async Learning Service background worker & debounced scheduler (Section 3.1 & 12.2)."""

from __future__ import annotations

import argparse
import asyncio
import json

from core.db.session import get_db_context, init_db
from learning.hygiene import run_compaction_job, run_staleness_sweeper
from learning.offline_judge import score_transcript_sample


async def run_scheduled_maintenance(tenant_id: str = "demo-store") -> dict:
    await init_db()
    async with get_db_context(tenant_id=tenant_id) as session:
        stale = await run_staleness_sweeper(session, tenant_id)
        compact = await run_compaction_job(session, tenant_id)
        judge = await score_transcript_sample(session, tenant_id=tenant_id, limit=20)
        await session.commit()
    return {"staleness": stale, "compaction": compact, "offline_judge": judge}


async def worker_loop(poll_seconds: int = 300) -> None:
    while True:
        await run_scheduled_maintenance()
        await asyncio.sleep(poll_seconds)


def main() -> None:
    parser = argparse.ArgumentParser(description="LoomCommerce Learning Worker")
    parser.add_argument("--once", action="store_true", help="Run scheduled jobs once and exit")
    args = parser.parse_args()
    if args.once:
        res = asyncio.run(run_scheduled_maintenance())
        print(json.dumps(res, indent=2))
    else:
        asyncio.run(worker_loop())


if __name__ == "__main__":
    main()
