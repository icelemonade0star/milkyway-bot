import asyncio
from unittest.mock import AsyncMock

import httpx
from fastapi import WebSocket, WebSocketDisconnect

from app.features.chat_overlay import router
from app.features.chat_overlay.broadcaster import chat_overlay_broadcaster
from app.features.chat_overlay.overlay_manager import OverlayRawClientManager
from app.redis import redis_service as redis


def test_last_overlay_disconnect_releases_only_its_channel(monkeypatch):
    manager = OverlayRawClientManager()
    monkeypatch.setattr(router, "overlay_manager", manager)

    async def run():
        other = AsyncMock(spec=WebSocket)
        await chat_overlay_broadcaster.connect("a", other)
        socket = AsyncMock(spec=WebSocket)
        socket.receive_text.side_effect = WebSocketDisconnect()
        try:
            await router.connect_overlay_websocket(socket, "a", router.ChatOverlayStyleOptions(), "")
            assert "a" in manager._tasks
            chat_overlay_broadcaster.disconnect("a", other)
            await router.connect_overlay_websocket(socket, "a", router.ChatOverlayStyleOptions(), "")
            assert "a" not in manager._tasks
        finally:
            chat_overlay_broadcaster.disconnect("a", other)
            await manager.close_all()

    asyncio.run(run())


def test_repeated_messages_reuse_settings_but_check_each_cooldown(monkeypatch):
    service = redis.RedisConfigService()
    monkeypatch.setattr(redis.RedisConfigService, "_channel_key_cache", {})
    monkeypatch.setattr(redis.RedisConfigService, "_settings", {})
    now = 10.0
    monkeypatch.setattr(redis, "monotonic", lambda: now)
    prefix = AsyncMock(return_value="!")
    greetings = AsyncMock(return_value={"hello": "hi"})
    monkeypatch.setattr(redis.redis_client, "get", prefix)
    monkeypatch.setattr(redis, "redis_hgetall", greetings)
    monkeypatch.setattr(service, "check_and_set_cooldown", AsyncMock(side_effect=[False, True]))

    async def run():
        nonlocal now
        await service.get_channel_key("channel", "chzzk", "uuid")
        for expected in [("hi", True), (None, True)]:
            assert await service.get_command_prefix("channel", "chzzk") == "!"
            assert await service.get_greeting_response("channel", "hello", "chzzk") == expected
        prefix.assert_awaited_once()
        greetings.assert_awaited_once()
        now += 5
        prefix.return_value = "?"
        greetings.return_value = {"__empty__": "1"}
        assert await service.get_command_prefix("channel", "chzzk") == "?"
        assert await service.get_greeting_response("channel", "hello", "chzzk") == (None, False)
        service.invalidate_channel_key("chzzk", "channel")
        await service.get_channel_key("channel", "chzzk", "uuid")
        prefix.return_value = "#"
        assert await service.get_command_prefix("channel", "chzzk") == "#"

    asyncio.run(run())


def test_shared_http_preserves_channel_referer_and_lifetime(monkeypatch):
    manager = OverlayRawClientManager()
    monkeypatch.setattr(chat_overlay_broadcaster, "has_connections", lambda channel: True)
    requests = []
    both_started = asyncio.Event()

    def respond(request: httpx.Request):
        requests.append(request.headers["referer"])
        if len(requests) == 2:
            both_started.set()
        return httpx.Response(200, json={"content": {}})

    async def run():
        http = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        manager._http = http
        try:
            for channel in ["a", "b"]:
                await manager.ensure_raw_client_if_connected(channel)
            await asyncio.wait_for(both_started.wait(), timeout=2)
            assert sorted(requests) == [f"https://chzzk.naver.com/live/{c}" for c in ("a", "b")]
            await manager.stop_raw_client("a")
            assert not http.is_closed
        finally:
            await manager.close_all()
        assert http.is_closed

    asyncio.run(run())
