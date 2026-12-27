import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI

from app.core import readiness
from app.features.chat.session_manager import SessionManager


@pytest.mark.parametrize("ids", [[], ["one", "two"]])
def test_startup_retries_failed_query_and_accepts_empty_list(monkeypatch, ids):
    factory = MagicMock()
    db = factory.return_value.__aenter__.return_value
    db.scalars = AsyncMock(side_effect=[
        ConnectionRefusedError(), TimeoutError(), SimpleNamespace(all=lambda: ids),
    ])
    delay = AsyncMock()
    monkeypatch.setattr(readiness.asyncio, "sleep", delay)
    manager = SessionManager()
    connect = AsyncMock()
    monkeypatch.setattr(manager, "get_or_create_session", connect)

    async def run():
        channels = await readiness.load_active_channels(factory)
        await manager.restore_sessions(channels)

    asyncio.run(run())
    assert factory.call_count == 3 and delay.await_count == 2
    assert [call.args[0] for call in connect.await_args_list] == ids


@pytest.mark.parametrize("db_ok,redis_ok,expected", [(True, True, 200), (False, True, 503), (True, False, 503)])
def test_health_reports_dependency_failure_without_details(monkeypatch, db_ok, redis_ok, expected):
    app = FastAPI()
    app.include_router(readiness.router)
    app.state.SessionLocal = MagicMock()
    db = app.state.SessionLocal.return_value.__aenter__.return_value
    db.scalar = AsyncMock(return_value=1, side_effect=None if db_ok else ConnectionError("private-db"))
    ping = AsyncMock(return_value=True, side_effect=None if redis_ok else TimeoutError("private-redis"))
    monkeypatch.setattr(readiness.redis_client, "execute_command", ping)

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/health")
            assert response.status_code == expected
            assert "private" not in response.text
            if db_ok:
                ping.assert_awaited_once_with("PING")

    asyncio.run(run())
