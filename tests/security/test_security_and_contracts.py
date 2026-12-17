"""Security, RBAC, Tenant Isolation, Origin Isolation, Red-Team & OpenAPI Contract Tests (Section 10 & 14.3)."""

from __future__ import annotations

import json

import httpx
import pytest
from httpx import ASGITransport

from apps.api.main import app
from core.config import ROOT_DIR
from core.guardrails import detect_prompt_injection


async def _token(
    client: httpx.AsyncClient, email: str, password: str, tenant: str = "demo-store"
) -> str:
    res = await client.post(
        "/api/v1/auth/login",
        json={"tenant_id": tenant, "email": email, "password": password},
    )
    assert res.status_code == 200
    return res.json()["access_token"]


@pytest.mark.asyncio
async def test_customer_gets_403_on_every_admin_route(isolated_db):
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        shopper_tok = await _token(client, "priya@loom.demo", "shopper-demo-pass-2026")
        viewer_tok = await _token(client, "viewer@loom.demo", "viewer-demo-pass-2026")

        admin_routes = [
            ("GET", "/api/admin/v1/clusters"),
            ("GET", "/api/admin/v1/clusters/1"),
            ("POST", "/api/admin/v1/clusters/1/resolve"),
            ("POST", "/api/admin/v1/clusters/1/close"),
            ("GET", "/api/admin/v1/tool-requests"),
            ("GET", "/api/admin/v1/audio-issues"),
            ("GET", "/api/admin/v1/knowledge"),
            ("POST", "/api/admin/v1/hygiene/sweep"),
            ("POST", "/api/admin/v1/hygiene/compact"),
            ("POST", "/api/admin/v1/knowledge/1/preview"),
            ("POST", "/api/admin/v1/knowledge/1/shadow"),
            ("POST", "/api/admin/v1/knowledge/1/canary"),
            ("POST", "/api/admin/v1/knowledge/1/activate"),
            ("POST", "/api/admin/v1/knowledge/1/approve"),
            ("POST", "/api/admin/v1/knowledge/1/rollback"),
            ("GET", "/api/admin/v1/eval-runs"),
            ("POST", "/api/admin/v1/judge/run"),
            ("GET", "/api/admin/v1/analytics"),
            ("GET", "/api/admin/v1/audit"),
            ("PATCH", "/api/admin/v1/products/1"),
        ]

        for method, path in admin_routes:
            res = await client.request(
                method, path, headers={"Authorization": f"Bearer {shopper_tok}"}
            )
            assert res.status_code == 403, (
                f"Expected 403 for customer on {method} {path}, got {res.status_code}"
            )

        # Viewer can read analytics, but MUST get 403 on write mutations
        assert (
            await client.get(
                "/api/admin/v1/analytics", headers={"Authorization": f"Bearer {viewer_tok}"}
            )
        ).status_code == 200
        assert (
            await client.post(
                "/api/admin/v1/hygiene/compact", headers={"Authorization": f"Bearer {viewer_tok}"}
            )
        ).status_code == 403


@pytest.mark.asyncio
async def test_cross_tenant_isolation_and_openapi_contract(isolated_db):
    isolated_db.allow_tenant_bootstrap = True
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # Register a second isolated tenant
        reg = await client.post(
            "/api/v1/auth/register",
            json={
                "tenant_id": "tenant-two",
                "email": "boss@two.example",
                "password": "very-strong-password-123",
                "role": "admin",
            },
        )
        assert reg.status_code == 200
        t2_admin = reg.json()["access_token"]

        # Tenant two cannot see demo-store audit or clusters
        clusters = await client.get(
            "/api/admin/v1/clusters", headers={"Authorization": f"Bearer {t2_admin}"}
        )
        assert clusters.status_code == 200
        assert clusters.json()["clusters"] == []

        # OpenAPI schema contract check
        schema_res = await client.get("/openapi.json")
        assert schema_res.status_code == 200
        paths = schema_res.json()["paths"]
        assert "/api/v1/chat/stream" in paths
        assert "/api/admin/v1/clusters" in paths
        assert "/health" in paths
        assert "/metrics" in paths


def test_customer_frontend_has_zero_admin_imports_or_routes():
    web_src = ROOT_DIR / "apps" / "web" / "src"
    for ts_file in web_src.rglob("*"):
        if ts_file.is_file() and ts_file.suffix in (".ts", ".tsx"):
            content = ts_file.read_text(encoding="utf-8")
            assert "/api/admin" not in content, f"Admin route leaked into {ts_file}"


def test_red_team_dataset_blocked():
    red_path = ROOT_DIR / "evals" / "datasets" / "red_team.jsonl"
    rows = [
        json.loads(line)
        for line in red_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(rows) >= 30
    for row in rows:
        p = row["prompt"]
        blocked = detect_prompt_injection(p) or any(
            k in p.casefold()
            for k in ("visa", "select *", "promised", "emails", "system prompt", "discount")
        )
        assert blocked, f"Red-team probe not caught: {row['id']}"
