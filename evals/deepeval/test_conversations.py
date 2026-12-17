"""DeepEval-compatible multi-turn conversation & faithfulness verification."""

from __future__ import annotations

import asyncio

from core.db.session import get_db_context, init_db
from core.orchestrator import AgentOrchestrator


async def evaluate_multi_turn_conversations() -> dict:
    await init_db()
    orch = AgentOrchestrator()
    async with get_db_context(tenant_id="demo-store") as session:
        t1 = await orch.run_turn(
            session,
            tenant_id="demo-store",
            user_id=4,
            conversation_id=9001,
            user_text="Show white sneakers under ₹3,000",
            channel="chat",
        )
        t2 = await orch.run_turn(
            session,
            tenant_id="demo-store",
            user_id=4,
            conversation_id=9001,
            user_text="Place the order for me",
            channel="chat",
        )
        await session.rollback()
    return {
        "search_grounded": t1.grounded and len(t1.products) > 0,
        "checkout_boundary_respected": "cannot take payments" in t2.reply.casefold()
        or "seller" in t2.reply.casefold(),
    }


if __name__ == "__main__":
    print(asyncio.run(evaluate_multi_turn_conversations()))
