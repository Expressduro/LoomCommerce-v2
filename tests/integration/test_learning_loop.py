"""End-to-end Integration Tests for the Learning Loop, RBAC, Voice ASR_ERROR, High-Risk Approval & Rollback."""

from __future__ import annotations

from datetime import date, timedelta

import httpx
import pytest
from httpx import ASGITransport

from apps.api.main import app


async def _login(
    client: httpx.AsyncClient, email: str, password: str, tenant: str = "demo-store"
) -> str:
    resp = await client.post(
        "/api/v1/auth/login",
        json={"tenant_id": tenant, "email": email, "password": password},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


async def _send_chat(
    client: httpx.AsyncClient,
    token: str,
    message: str,
    conv_id: int | None = None,
    product_id: int | None = None,
) -> dict:
    resp = await client.post(
        "/api/v1/chat/stream",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "conversation_id": conv_id,
            "message": message,
            "channel": "chat",
            "selected_product_id": product_id,
        },
    )
    assert resp.status_code == 200
    done_payload = None
    for chunk in resp.text.split("\n\n"):
        line = chunk.strip()
        if line.startswith("data:"):
            ev = httpx.Response(200, text=line[5:].strip()).json()
            if ev.get("type") == "done":
                done_payload = ev["turn"]
    assert done_payload is not None
    return done_payload


@pytest.mark.asyncio
async def test_full_learning_lifecycle(isolated_db):
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        shopper_tok = await _login(client, "priya@loom.demo", "shopper-demo-pass-2026")
        admin_tok = await _login(client, "admin@loom.demo", "admin-demo-pass-2026")
        reviewer_tok = await _login(client, "reviewer@loom.demo", "reviewer-demo-pass-2026")

        # 1. Priya searches white sneakers under ₹3,000
        t1 = await _send_chat(client, shopper_tok, "Show white sneakers under ₹3,000")
        assert len(t1["products"]) >= 2
        northline_shoe = next(p for p in t1["products"] if p["seller"] == "Northline")
        conv_id = t1["conversation_id"]

        # 2. Priya asks exchange & pickup fee -> honest fallback, gap recorded silently
        t2 = await _send_chat(
            client,
            shopper_tok,
            "If the size doesn't fit, can I exchange it, and who pays for pickup?",
            conv_id=conv_id,
            product_id=northline_shoe["id"],
        )
        assert t2["is_fallback"]
        assert "tool_calls" not in t2
        await _send_chat(
            client,
            shopper_tok,
            "If the size doesn't fit, can I exchange it, and who pays for pickup?",
            product_id=northline_shoe["id"],
        )
        assert "gaps_detected" not in t2  # Never exposed to customer!

        # Also test TOOL_MISSING isolation ("place the order for me")
        t_order = await _send_chat(
            client, shopper_tok, "Place the order for me right now", conv_id=conv_id
        )
        assert "cannot take payments" in t_order["reply"].casefold()

        # 3. Admin checks Needs answer queue & Tool requests queue
        clusters_res = await client.get(
            "/api/admin/v1/clusters", headers={"Authorization": f"Bearer {admin_tok}"}
        )
        assert clusters_res.status_code == 200
        clusters = clusters_res.json()["clusters"]
        assert len(clusters) >= 1
        ex_cluster = clusters[0]
        assert ex_cluster["cause_class"] == "KNOWLEDGE_MISSING"
        assert ex_cluster["count"] >= 2
        details = (
            await client.get(
                f"/api/admin/v1/clusters/{ex_cluster['id']}",
                headers={"Authorization": f"Bearer {admin_tok}"},
            )
        ).json()["cluster"]
        assert details["product_name"] == northline_shoe["name"]
        assert any("pickup" in t["text"] for t in details["context"])

        tool_res = await client.get(
            "/api/admin/v1/tool-requests", headers={"Authorization": f"Bearer {admin_tok}"}
        )
        assert len(tool_res.json()["tool_requests"]) >= 1

        # 4. Admin resolves with scope (Northline + Footwear) + expiry -> extracts lesson & generates tests
        exp = (date.today() + timedelta(days=90)).isoformat()
        res_out = await client.post(
            f"/api/admin/v1/clusters/{ex_cluster['id']}/resolve",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={
                "answer_text": "Size exchanges are accepted within 14 days of delivery; pickup is free for Northline Footwear.",
                "lesson_type": "policy",
                "scope_level": "seller_category",
                "seller": "Northline",
                "category": "Footwear",
                "valid_until": exp,
                "source_refs": ["northline-ops-policy"],
            },
        )
        assert res_out.status_code == 200, res_out.text
        entry_id = res_out.json()["knowledge_entry_id"]
        assert res_out.json()["generated_cases_count"] >= 10

        denied = await client.post(
            f"/api/admin/v1/knowledge/{entry_id}/canary",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={"canary_pct": 20},
        )
        assert denied.status_code == 409, denied.text
        # 5. Preview runs all 6 gates
        prev_res = await client.post(
            f"/api/admin/v1/knowledge/{entry_id}/preview",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert prev_res.status_code == 200
        prev_data = prev_res.json()
        assert prev_data["passed"], prev_data["gate_results"]

        # Shadow replay & Canary & Activate
        shadow_res = await client.post(
            f"/api/admin/v1/knowledge/{entry_id}/shadow",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert shadow_res.status_code == 200

        canary_res = await client.post(
            f"/api/admin/v1/knowledge/{entry_id}/canary",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={"canary_pct": 20},
        )
        assert canary_res.status_code == 200

        act_res = await client.post(
            f"/api/admin/v1/knowledge/{entry_id}/activate",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={},
        )
        assert act_res.status_code == 200

        # 6. Shopper asks in Hinglish -> answered with cited knowledge ID!
        t3 = await _send_chat(
            client,
            shopper_tok,
            "Shoe chota nikla toh badal sakte hain? Extra paisa lagega?",
            product_id=northline_shoe["id"],
        )
        assert entry_id in t3["knowledge_ids_used"]
        assert "14 days" in t3["reply"]
        assert "Admin answer" not in t3["reply"] and "Extract a structured" not in t3["reply"]

        # A different shopper can reuse the published policy, but only for the right seller.
        second = await client.post(
            "/api/v1/auth/register",
            json={
                "tenant_id": "demo-store",
                "email": "newperson@example.org",
                "password": "second-demo-pass-2026",
            },
        )
        other_token = second.json()["access_token"]
        again = await _send_chat(
            client, other_token, "Can I exchange these sneakers?", product_id=northline_shoe["id"]
        )
        assert entry_id in again["knowledge_ids_used"]
        pickup = await _send_chat(
            client, other_token, "Who pays for pickup?", conv_id=again["conversation_id"]
        )
        assert entry_id in pickup["knowledge_ids_used"] and "free" in pickup["reply"].lower()
        other_shoe = next(p for p in t1["products"] if p["seller"] == "Daymark")
        other = await _send_chat(
            client,
            other_token,
            "Can I exchange these sneakers?",
            conv_id=again["conversation_id"],
            product_id=other_shoe["id"],
        )
        assert entry_id not in other["knowledge_ids_used"] and "14 days" not in other["reply"]
        mixed = await _send_chat(
            client,
            other_token,
            "What is the price and can I exchange it?",
            product_id=northline_shoe["id"],
        )
        assert (
            entry_id in mixed["knowledge_ids_used"]
            and mixed["products"][0]["price_inr"] == northline_shoe["price_inr"]
        )
        # Negative control: Electronics product (Studio One, id=4) must NOT apply Footwear rule
        t_elec = await _send_chat(
            client,
            shopper_tok,
            "Can I exchange this?",
            product_id=4,
        )
        assert entry_id not in t_elec["knowledge_ids_used"]

        # 7. One-click rollback retires entry and returns affected conversation IDs
        rb_res = await client.post(
            f"/api/admin/v1/knowledge/{entry_id}/rollback",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert rb_res.status_code == 200
        assert t3["conversation_id"] in rb_res.json()["affected_conversation_ids"]

        denied = await client.post(
            f"/api/admin/v1/knowledge/{entry_id}/canary",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={"canary_pct": 20},
        )
        assert denied.status_code == 409, denied.text
        # Re-asking after rollback returns honest fallback again
        t4 = await _send_chat(
            client,
            shopper_tok,
            "Can I exchange these shoes?",
            product_id=northline_shoe["id"],
        )
        assert entry_id not in t4["knowledge_ids_used"]
        assert t4["is_fallback"]
        # Even the original chat must stop using retired facts.
        retired = await _send_chat(
            client,
            shopper_tok,
            "Can I exchange these shoes?",
            conv_id=t3["conversation_id"],
            product_id=northline_shoe["id"],
        )
        assert entry_id not in retired["knowledge_ids_used"]
        assert retired["is_fallback"] and "14 days" not in retired["reply"]

        # 8. High-risk topic requires Reviewer second approval
        hr_cluster_id = clusters[0]["id"]
        hr_res = await client.post(
            f"/api/admin/v1/clusters/{hr_cluster_id}/resolve",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={
                "answer_text": "Refunds for defective Northline Footwear are processed within 5 days.",
                "lesson_type": "policy",
                "scope_level": "seller_category",
                "seller": "Northline",
                "category": "Footwear",
                "risk_level": "high",
                "valid_until": exp,
            },
        )
        hr_id = hr_res.json()["knowledge_entry_id"]
        hr_preview = await client.post(
            f"/api/admin/v1/knowledge/{hr_id}/preview",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert hr_preview.json()["passed"], str(hr_preview.json()["gate_results"])
        denied = await client.post(
            f"/api/admin/v1/knowledge/{hr_id}/canary",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={"canary_pct": 20},
        )
        assert denied.status_code == 409, denied.text
        # Admin alone gets 403 pending reviewer approval
        block_res = await client.post(
            f"/api/admin/v1/knowledge/{hr_id}/activate",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={},
        )
        assert block_res.status_code == 403
        # Second reviewer approves
        ok_res = await client.post(
            f"/api/admin/v1/knowledge/{hr_id}/approve",
            headers={"Authorization": f"Bearer {reviewer_tok}"},
            json={},
        )
        assert ok_res.status_code == 200
        assert ok_res.json()["status"] == "active"


@pytest.mark.asyncio
async def test_voice_low_asr_routes_to_audio_issues_and_hygiene_jobs(isolated_db):
    from apps.voice_worker.worker import process_voice_utterance
    from core.db.session import get_db_context

    async with get_db_context(tenant_id="demo-store") as session:
        v_res = await process_voice_utterance(
            session,
            tenant_id="demo-store",
            user_id=4,
            conversation_id=950,
            transcript="muffled noise",
            asr_confidence=0.35,
        )
        await session.commit()
    assert "repeat" in v_res.reply.casefold()

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        admin_tok = await _login(client, "admin@loom.demo", "admin-demo-pass-2026")
        audio = await client.get(
            "/api/admin/v1/audio-issues", headers={"Authorization": f"Bearer {admin_tok}"}
        )
        assert audio.status_code == 200
        assert len(audio.json()["audio_clusters"]) >= 1

        comp = await client.post(
            "/api/admin/v1/hygiene/compact", headers={"Authorization": f"Bearer {admin_tok}"}
        )
        assert comp.status_code == 200
        assert comp.json()["within_budget"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kind,field", [("example", "examples"), ("behavior_rule", "behavior_rules")]
)
async def test_typed_lesson_release(isolated_db, kind, field):
    from core.db.session import get_db_context
    from core.retriever import retrieve_context

    question = "If the size doesn't fit, can I exchange it, and who pays for pickup?"
    async with httpx.AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        shopper = await _login(client, "priya@loom.demo", "shopper-demo-pass-2026")
        admin = await _login(client, "admin@loom.demo", "admin-demo-pass-2026")
        await _send_chat(client, shopper, question, product_id=1)
        headers = {"Authorization": f"Bearer {admin}"}
        cluster = (await client.get("/api/admin/v1/clusters", headers=headers)).json()["clusters"][
            0
        ]
        draft = await client.post(
            f"/api/admin/v1/clusters/{cluster['id']}/resolve",
            headers=headers,
            json=dict(
                lesson_type=kind,
                scope_level="seller_category",
                seller="Northline",
                category="Footwear",
                answer_text="Size exchanges are accepted within 14 days of delivery. Pickup is free for Northline Footwear.",
            ),
        )
        entry = draft.json()["knowledge_entry_id"]
        url = f"/api/admin/v1/knowledge/{entry}"

        async def visible():
            async with get_db_context("demo-store") as session:
                bundle = await retrieve_context(
                    session,
                    tenant_id="demo-store",
                    query=question,
                    seller="Northline",
                    category="Footwear",
                    conversation_id=100,
                )
                return any(item.get("release_id") == entry for item in getattr(bundle, field))

        assert not await visible()
        preview = (await client.post(url + "/preview", headers=headers)).json()
        assert preview["passed"], str(preview["gate_results"])["gate_results"]
        assert (await client.post(url + "/activate", headers=headers, json={})).is_success
        assert await visible()
        assert (await client.post(url + "/rollback", headers=headers, json={})).is_success
        assert not await visible()


@pytest.mark.asyncio
async def test_no_click_review_routing(isolated_db):
    async with httpx.AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        customer = await _login(client, "priya@loom.demo", "shopper-demo-pass-2026")
        admin = await _login(client, "admin@loom.demo", "admin-demo-pass-2026")

        async def dashboard():
            response = await client.get(
                "/api/admin/v1/dashboard", headers={"Authorization": f"Bearer {admin}"}
            )
            response.raise_for_status()
            return response.json()

        start = await dashboard()
        for q in (
            "Hi",
            "more options",
            "what am I shopping for now?",
            "build a website for me",
            "pay for this with my card",
            "order this for me",
            "show sneakers under 1",
        ):
            turn = await _send_chat(client, customer, q)
            rating = await client.post(
                f"/api/v1/turns/{turn['turn_id']}/feedback",
                headers={"Authorization": f"Bearer {customer}"},
                json={"rating": "down"},
            )
            assert rating.status_code == 200
        current = await dashboard()
        assert (
            current["stats"]["kpis"]["unanswered_turns"]
            == start["stats"]["kpis"]["unanswered_turns"]
        )
        question = "Does the store offer complimentary monogramming?"
        for _ in range(2):
            reply = await _send_chat(client, customer, question)
            assert "passed it to our team" in reply["reply"]
        final = await dashboard()
        matches = [
            c for c in final["questions"]["clusters"] if c["representative_question"] == question
        ]
        assert len(matches) == 1 and matches[0]["count"] == 2
        assert final["stats"]["support"] == start["stats"]["support"]
        assert (
            final["stats"]["kpis"]["unanswered_turns"]
            == start["stats"]["kpis"]["unanswered_turns"] + 2
        )


@pytest.mark.asyncio
async def test_selected_spec_and_voice_review(isolated_db):
    async with httpx.AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        customer = await _login(client, "priya@loom.demo", "shopper-demo-pass-2026")
        admin = await _login(client, "admin@loom.demo", "admin-demo-pass-2026")
        search = await _send_chat(client, customer, "show me white sneakers under 3000")
        item = search["products"][0]["id"]
        question = "What is the weight of this item?"
        reply = await _send_chat(client, customer, question, search["conversation_id"], item)
        assert "passed it to our team" in reply["reply"]
        for score in [0.3, 0.95]:
            result = await client.post(
                "/api/v1/chat/stream",
                headers={"Authorization": f"Bearer {customer}"},
                json=dict(
                    message="Does the store offer gift wrapping for weddings?",
                    channel="voice",
                    asr_confidence=score,
                ),
            )
            assert result.status_code == 200
        data = (
            await client.get(
                "/api/admin/v1/dashboard", headers={"Authorization": f"Bearer {admin}"}
            )
        ).json()
        clusters = data["questions"]["clusters"]
        assert any(
            c["representative_question"] == question and c["product_id"] == item for c in clusters
        )
        assert sum(c["count"] for c in clusters if "weddings" in c["representative_question"]) == 1
        assert data["stats"]["by_cause"]["ASR_ERROR"] >= 1


@pytest.mark.asyncio
async def test_scope_review(isolated_db):
    async with httpx.AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        shopper = await _login(client, "priya@loom.demo", "shopper-demo-pass-2026")
        admin = await _login(client, "admin@loom.demo", "admin-demo-pass-2026")
        h = {"Authorization": f"Bearer {admin}"}
        question = "Can you build a website for me?"
        answer = "I can help compare storefront software for your shop. Which features do you need?"
        await _send_chat(client, shopper, question)
        queue = (await client.get("/api/admin/v1/clusters", headers=h)).json()["clusters"]
        item = next(c for c in queue if c["cause_class"] == "OUT_OF_SCOPE")
        url = f"/api/admin/v1/clusters/{item['id']}/resolve"
        body = {"lesson_type": "policy", "scope_level": "global", "answer_text": answer}
        assert (
            await client.post(url, headers=h, json={**body, "answer_text": "Payment successful"})
        ).status_code == 422
        res = await client.post(url, headers=h, json=body)
        assert res.status_code == 200, res.text
        path = f"/api/admin/v1/knowledge/{res.json()['knowledge_entry_id']}"
        assert answer not in (await _send_chat(client, shopper, question))["reply"]
        preview = (await client.post(path + "/preview", headers=h)).json()
        assert preview["passed"], str(preview["gate_results"])
        active = await client.post(path + "/activate", headers=h, json={})
        assert active.status_code == 200, active.text
        assert answer in (await _send_chat(client, shopper, question.upper()))["reply"]
        for other in [
            "pay for this with my card",
            "What is your exchange policy?",
            "Can you build a website for me tomorrow?",
        ]:
            assert answer not in (await _send_chat(client, shopper, other))["reply"]
        undo = await client.post(path + "/rollback", headers=h, json={"reason": "test rollback"})
        assert undo.status_code == 200, undo.text
        assert answer not in (await _send_chat(client, shopper, question))["reply"]


@pytest.mark.asyncio
async def test_contextual_reply_and_review_notification(isolated_db):
    import asyncio

    async with httpx.AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        shopper = await _login(client, "priya@loom.demo", "shopper-demo-pass-2026")
        admin = await _login(client, "admin@loom.demo", "admin-demo-pass-2026")
        h = {"Authorization": f"Bearer {admin}"}
        path = "/api/admin/v1/review-changes"
        assert (
            await client.get(path, headers={"Authorization": f"Bearer {shopper}"})
        ).status_code == 403
        first = await _send_chat(client, shopper, "can you buy me a pizza ?")
        assert not first["products"] and "place orders" in first["reply"]
        rev = (await client.get(path, headers=h)).json()["revision"]
        waiter = asyncio.create_task(client.get(path, params={"since": rev}, headers=h))
        follow = await _send_chat(client, shopper, "can you make one ?", first["conversation_id"])
        assert not follow["products"] and "passed" in follow["reply"]
        assert (await asyncio.wait_for(waiter, 2)).json()["revision"] != rev
        queue = (await client.get("/api/admin/v1/clusters", headers=h)).json()["clusters"]
        item = next(c for c in queue if c["cause_class"] == "OUT_OF_SCOPE")
        assert "pizza" in item["representative_question"]
        await _send_chat(client, shopper, "Are you able to prepare pizzas for us?")
        queue = (await client.get("/api/admin/v1/clusters", headers=h)).json()["clusters"]
        assert next(c for c in queue if c["id"] == item["id"])["count"] == 2
        answer = "I can help compare local menus, but a restaurant prepares your meal."
        res = await client.post(
            f"/api/admin/v1/clusters/{item['id']}/resolve",
            headers=h,
            json={"lesson_type": "policy", "scope_level": "global", "answer_text": answer},
        )
        path = f"/api/admin/v1/knowledge/{res.json()['knowledge_entry_id']}"
        assert (await client.post(path + "/preview", headers=h)).json()["passed"]
        assert (await client.post(path + "/activate", headers=h, json={})).status_code == 200
        prior = await _send_chat(
            client, shopper, "Can you get me a sneaker shoe under 4,000 but above 2,000?"
        )
        cid = prior["conversation_id"]
        learned = await _send_chat(client, shopper, "can you cook a pizza for me ?", cid)
        assert (
            answer in learned["reply"]
            and learned["knowledge_ids_used"]
            and "[K:" not in learned["reply"]
        )
        followup = await _send_chat(client, shopper, "so get me some", cid)
        assert (
            "pizza" in followup["reply"].lower() and "sneaker" not in followup["reply"].lower()
        ), followup
        assert "3,999" not in followup["reply"] and "2,001" not in followup["reply"]
        for q in (
            "can you make a pizza ?",
            "could u make it for me?",
            "can you make one ?",
            "please bake some pizzas for us",
        ):
            reply = await _send_chat(client, shopper, q, first["conversation_id"])
            assert answer in reply["reply"] and not reply["products"], reply
        for q in (
            "can you make one ?",
            "can you buy me a pizza ?",
            "can you make a cake?",
            "make a payment",
        ):
            assert answer not in (await _send_chat(client, shopper, q))["reply"]


@pytest.mark.asyncio
async def test_refresh_does_not_starve_chat(monkeypatch):
    from fastapi import HTTPException
    from starlette.requests import HTTPConnection

    from apps.api import deps
    from core.security import SlidingWindowRateLimiter

    limiter = SlidingWindowRateLimiter()
    monkeypatch.setattr(deps, "get_rate_limiter", lambda: limiter)

    def request(path):
        return HTTPConnection(
            {"type": "http", "method": "GET", "path": path, "client": ("127.0.0.1", 1234)}
        )

    from core.config import get_settings

    monkeypatch.setattr(get_settings(), "rate_limit_per_minute", 1)
    await deps.rate_limit_guard(request("/api/admin/v1/dashboard"))
    with pytest.raises(HTTPException) as exc:
        await deps.rate_limit_guard(request("/api/admin/v1/review-changes"))
    assert exc.value.status_code == 429
    await deps.rate_limit_guard(request("/api/v1/chat/stream"))
    with pytest.raises(HTTPException):
        await deps.rate_limit_guard(request("/api/v1/chat/stream"))


@pytest.mark.asyncio
async def test_checkout_is_private_and_visible_in_dashboard(isolated_db, monkeypatch):
    import json

    from gateway.router import ModelGatewayRouter

    def forbidden(*args, **kwargs):
        raise AssertionError("Checkout must not send internal tool results to model synthesis")

    monkeypatch.setattr(ModelGatewayRouter, "stream", forbidden)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        shopper = await _login(client, "priya@loom.demo", "shopper-demo-pass-2026")
        admin = await _login(client, "admin@loom.demo", "admin-demo-pass-2026")
        first = await _send_chat(client, shopper, "Show white sneakers under 3000")
        pid = first["products"][0]["id"]
        question = "can you order this shoe for me ?"
        for count in (1, 2):
            response = await client.post(
                "/api/v1/chat/stream",
                headers={"Authorization": f"Bearer {shopper}"},
                json={
                    "message": question,
                    "conversation_id": first["conversation_id"],
                    "selected_product_id": pid,
                    "channel": "chat",
                },
            )
            assert response.status_code == 200
            assert "report_gap" not in response.text and "TOOL_MISSING" not in response.text
            events = [
                json.loads(line[5:])
                for line in response.text.splitlines()
                if line.startswith("data:")
            ]
            turn = events[-1]["turn"]
            reply = "".join(e["delta"] for e in events if e["type"] == "token")
            assert reply == turn["reply"] and "No order was placed" in reply and "http" not in reply
            assert turn["products"][0]["id"] == pid
            dash = await client.get(
                "/api/admin/v1/dashboard", headers={"Authorization": f"Bearer {admin}"}
            )
            row = dash.json()["tools"]["tool_requests"][0]
            assert (
                row["latest_question"] == question
                and row["count"] == count
                and row["status"] == "open"
            )


@pytest.mark.asyncio
async def test_return_window_lifecycle(isolated_db):
    async with httpx.AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        token = await _login(client, "priya@loom.demo", "shopper-demo-pass-2026")
        admin = await _login(client, "admin@loom.demo", "admin-demo-pass-2026")
        h = {"Authorization": f"Bearer {admin}"}
        items = (await _send_chat(client, token, "Show white sneakers under 3000"))["products"]
        shoe = next(x for x in items if x["seller"] == "Northline")
        other = next(x for x in items if x["seller"] != "Northline")

        async def ask(q, item=shoe):
            return await _send_chat(client, token, q, product_id=item["id"])

        question = "How long do I have to return this item?"
        assert (await ask(question))["is_fallback"]
        gap = (await client.get("/api/admin/v1/clusters", headers=h)).json()["clusters"][0]
        path = f"/api/admin/v1/clusters/{gap['id']}/resolve"
        answer = (
            "Returns are accepted within 14 days of delivery for unworn items in the original box."
        )
        spec = dict(
            answer_text=answer,
            lesson_type="policy",
            seller=shoe["seller"],
            category=shoe["category"],
            scope_level="seller_category",
            calculate_return_window=True,
        )
        for change in (
            dict(scope_level="global"),
            dict(answer_text="It depends on the condition."),
            dict(seller=other["seller"]),
        ):
            assert (await client.post(path, headers=h, json={**spec, **change})).status_code == 422
        response = await client.post(path, headers=h, json=spec)
        assert response.is_success, response.text
        key = response.json()["knowledge_entry_id"]
        url = f"/api/admin/v1/knowledge/{key}"
        preview = (await client.post(url + "/preview", headers=h)).json()
        assert preview["passed"], preview["gate_results"]
        assert (await client.post(url + "/activate", headers=h, json={})).is_success
        for days, expected in [(5, "inside"), (14, "cutoff"), (21, "outside")]:
            result = await ask(f"Can I return this? It was delivered {days} days ago.")
            assert expected in result["reply"] and "unworn" in result["reply"], result["reply"]
        q = "Can I return it 18 days after delivery?"
        assert "outside" not in (await ask(q, other))["reply"]
        assert (await client.post(url + "/rollback", headers=h, json={})).is_success
        assert "outside" not in (await ask(q))["reply"]
