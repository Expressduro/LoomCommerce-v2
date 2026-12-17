import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.engine import make_url

from core.retriever import retrieve_context
from scripts import neon_local


@pytest.mark.skipif(sys.platform != "win32", reason="Windows credential store")
def test_private_storage(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(neon_local, "HOST", "example.neon.tech")
    monkeypatch.setattr(neon_local, "BRANCH", "br-test")
    sample = b"test-only@/%:password"
    locked = neon_local.crypt(sample, True)
    assert sample not in locked
    path = neon_local.credential()
    path.parent.mkdir()
    path.write_bytes(locked)
    url = make_url(neon_local.runtime_url())
    assert url.password == sample.decode()
    assert url.username == "loom_runtime" and url.host == neon_local.HOST
    assert url.database == "neondb" and url.drivername == "postgresql+asyncpg"


@pytest.mark.asyncio
async def test_published_scope_cache_is_transaction_local():
    transaction = object()
    session = SimpleNamespace(
        sync_session=SimpleNamespace(get_transaction=lambda: transaction),
        info={},
        get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="postgresql")),
        execute=AsyncMock(return_value=SimpleNamespace(one=lambda: (None, None, None))),
        get=AsyncMock(return_value=SimpleNamespace(tenant_id="other")),
    )

    async def lookup(tenant="demo-store", seller="first", draft=None):
        return await retrieve_context(
            session,
            tenant_id=tenant,
            conversation_id=1,
            query="return policy",
            seller=seller,
            include_shadow_ids=draft,
        )

    await lookup()
    assert not (await lookup(draft={1})).knowledge
    assert session.execute.await_count == 1
    await lookup(seller="second")
    await lookup(tenant="other", seller="second")
    assert session.execute.await_count == 3
    transaction = object()
    await lookup(tenant="other", seller="second")
    assert session.execute.await_count == 4
