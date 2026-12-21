import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.pool import QueuePool

from app.core import config, metrics
from app.features.admin import router
from app.features.chat.clients import chat_client
from app.redis import redis_service


def test_traffic_window_and_failure(monkeypatch):
    traffic = metrics.Traffic()
    clock = Mock()
    monkeypatch.setattr(metrics, "time", clock)
    clock.monotonic_ns.side_effect = [0, 1_000_000, 1_000_000_000, 1_003_000_000]
    with traffic.measure():
        assert traffic.in_flight == 1
    with pytest.raises(ValueError):
        with traffic.measure():
            raise ValueError
    clock.monotonic.return_value = 59
    assert traffic.snapshot() == {
        "total": 2, "in_flight": 0, "completed_60s": 2, "errors_60s": 1,
        "mean_ms_60s": 2, "max_ms_60s": 3,
    }
    clock.monotonic.return_value = 60
    assert traffic.snapshot()["mean_ms_60s"] == 3
    clock.monotonic.return_value = 61
    assert traffic.snapshot()["completed_60s"] == 0
    assert traffic.snapshot()["mean_ms_60s"] is None


def test_admin_metrics_only_expose_aggregates(monkeypatch):
    app = FastAPI()
    app.include_router(router.admin_router)
    app.state.db_pool = QueuePool(Mock(side_effect=AssertionError("unexpected DB connection")), pool_size=3)
    monkeypatch.setattr(config, "ADMIN_TOKEN", "test-only")
    monkeypatch.setattr(chat_client, "get_channel_logger", lambda name: Mock())
    monkeypatch.setattr(chat_client.handler, "on_message", AsyncMock())
    client = chat_client.ChzzkChatClient("private-name", "channel")
    monkeypatch.setattr(router.session_manager, "active_sessions", {"channel": SimpleNamespace(socket_client=client)})

    async def receive():
        events = client.socketio.handlers["/"]
        await events["SYSTEM"]({"type": "connected", "data": {"sessionKey": "first-key"}})
        await events["disconnect"]()
        assert client.metrics.connected_at is None
        await events["SYSTEM"]({"type": "connected", "data": {"sessionKey": "private-key"}})
        payload = {"content": "private-body", "profile": {"nickname": "private-viewer"}}
        await events["CHAT"]({**payload, "channelId": "other"})
        await events["CHAT"](payload)

    asyncio.run(receive())
    with TestClient(app) as http:
        assert http.get("/admin/metrics").status_code == 401
        response = http.get("/admin/metrics", headers={"X-Admin-Token": "test-only"})
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert "private-" not in response.text
        data = response.json()
        assert data["runtime"]["rss_mib"] > 0
        assert data["runtime"]["db_pool"] == {"checked_out": 0, "idle": 0, "size": 3, "overflow": 0}
        channel = data["channels"]["channel"]
        assert channel["reconnects"] == 1
        assert channel["chat"]["completed_60s"] == 1


def test_redis_direct_calls_are_counted_without_swallowing_errors(monkeypatch):
    traffic = metrics.Traffic()
    monkeypatch.setattr(redis_service, "redis_commands", traffic)
    monkeypatch.setattr(redis_service.redis.Redis, "execute_command", AsyncMock(side_effect=["ok", TimeoutError()]))

    async def run():
        assert await redis_service.redis_client.get("key") == "ok"
        with pytest.raises(TimeoutError):
            await redis_service.redis_client.get("key")

    asyncio.run(run())
    assert traffic.snapshot()["completed_60s"] == 2
    assert traffic.snapshot()["errors_60s"] == 1


def test_admin_greetings_accepts_redis_byte_keys(monkeypatch):
    key = "v2:greetings:chzzk:channel:uuid"
    client = Mock(keys=AsyncMock(return_value=[key.encode()]), ttl=AsyncMock(return_value=60))
    read = AsyncMock(return_value={"hello": "welcome"})
    monkeypatch.setattr(router, "redis_client", client)
    monkeypatch.setattr(router, "redis_hgetall", read)
    result = asyncio.run(router.get_all_greeting_cache())
    assert result["channels"][0]["platform_channel_id"] == "channel"
    read.assert_awaited_once_with(key)


def test_loopback_load_completes_without_credentials():
    result = subprocess.run(
        [sys.executable, "-B", "-m", "scripts.load_chat", "--channels", "2", "--rate", "10", "--seconds", "1"],
        cwd=Path(__file__).resolve().parents[1], capture_output=True, timeout=40, check=True,
        env={**os.environ, "SSH_PORT": "invalid", "REDIS_PORT": "invalid"},
    )
    report = json.loads(result.stdout)
    assert report["connected"] == 2
    assert report["completed"] == report["processed"] == report["expected"] == 10
    assert report["errors"] == 0
    assert report["p95_ms"] >= 0
