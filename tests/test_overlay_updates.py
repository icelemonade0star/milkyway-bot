import asyncio
from typing import cast
from sqlalchemy.ext.asyncio import AsyncSession
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import WebSocket, WebSocketDisconnect

from app.features.chat_overlay import router
from app.features.chat_overlay.broadcaster import ChatOverlayBroadcaster
from app.features.chat_overlay.schemas import ChatOverlayStyleOptions, TimerOverlayStyleOptions
from app.features.chat_overlay.service import (
    ChatOverlayService, build_overlay_css, build_timer_overlay_css, resolve_overlay_css,
)
from app.features.chat_overlay.timer import OverlayTimerManager, TimerState


class FakeSocket:
    def __init__(self):
        self.messages = []

    async def accept(self):
        pass

    async def send_json(self, payload):
        self.messages.append(payload)

    async def receive_text(self):
        raise WebSocketDisconnect()


def test_timer_connect_sends_state_only_to_new_socket(monkeypatch):
    broadcaster = ChatOverlayBroadcaster()
    manager = OverlayTimerManager()
    manager._states["channel"] = TimerState("timer", 120000, 0, False)
    monkeypatch.setattr(router, "timer_overlay_broadcaster", broadcaster)
    monkeypatch.setattr(router, "overlay_timer_manager", manager)
    existing, new = FakeSocket(), FakeSocket()

    async def run():
        await broadcaster.connect("channel", cast(WebSocket, existing))
        await router.connect_timer_overlay_websocket(cast(WebSocket, new), "channel", TimerOverlayStyleOptions(), "css")

    asyncio.run(run())
    assert existing.messages == []
    assert new.messages[0]["type"] == "overlay-settings"
    assert new.messages[1]["action"] == "sync"
    assert new.messages[1]["timer"]["remaining_ms"] == 0
    assert new not in broadcaster._connections["channel"]


def test_reconnect_clears_timer_deleted_while_offline(monkeypatch):
    monkeypatch.setattr(router, "timer_overlay_broadcaster", ChatOverlayBroadcaster())
    monkeypatch.setattr(router, "overlay_timer_manager", OverlayTimerManager())
    socket = FakeSocket()
    asyncio.run(router.connect_timer_overlay_websocket(cast(WebSocket, socket), "channel", TimerOverlayStyleOptions(), "css"))
    assert socket.messages[-1] == {"type": "timer", "action": "delete", "timer": None}


def test_failed_initial_sync_unregisters_socket(monkeypatch):
    broadcaster = ChatOverlayBroadcaster()
    monkeypatch.setattr(router, "timer_overlay_broadcaster", broadcaster)
    socket = FakeSocket()
    socket.send_json = AsyncMock(side_effect=RuntimeError("closed"))
    with pytest.raises(RuntimeError):
        asyncio.run(router.connect_timer_overlay_websocket(cast(WebSocket, socket), "channel", TimerOverlayStyleOptions(), "css"))
    assert not broadcaster.has_connections("channel")


def test_settings_update_filters_without_changing_preset_connections():
    broadcaster = ChatOverlayBroadcaster()
    default, preset, other = FakeSocket(), FakeSocket(), FakeSocket()

    async def run():
        await broadcaster.connect("channel", cast(WebSocket, default))
        await broadcaster.connect("channel", cast(WebSocket, preset), preset_name="preset")
        await broadcaster.connect("other", cast(WebSocket, other))
        await broadcaster.publish_settings("channel", "css", {"blocked_nicknames": [" blocked "]})
        await broadcaster.publish("channel", {"nickname": "BLOCKED", "message": "hidden"})
        assert len(default.messages) == 1
        assert len(preset.messages) == 1
        assert other.messages == []
        await broadcaster.publish_settings("channel", "preset css", {}, preset_name="preset")
        assert preset.messages[-1]["custom_css"] == "preset css"
        assert len(default.messages) == 1
        await broadcaster.publish_settings("channel", "css", {})
        await broadcaster.publish("channel", {"nickname": "BLOCKED", "message": "visible"})
        assert default.messages[-1]["message"] == "visible"

    asyncio.run(run())


def test_replay_has_new_identity_and_no_absolute_time_fields(monkeypatch):
    from app.features.chat_overlay import timer

    manager = OverlayTimerManager()
    manager.publish_snapshot = AsyncMock()
    monkeypatch.setattr(timer, "_now_ms", lambda: 1000000)

    async def run():
        await manager.set_timer("channel", "timer", 120, False)
        initial = manager.get_snapshot("channel")
        assert initial is not None
        assert initial["remaining_ms"] == 120000
        assert not initial["running"]
        await manager.play("channel")
        snapshot = manager.get_snapshot("channel")
        assert snapshot is not None
        assert snapshot["timer_id"] == initial["timer_id"]
        state = manager._states["channel"]
        assert state is not None
        state.ends_at_ms = 1
        await manager.play("channel")
        replay = manager.get_snapshot("channel")
        assert replay is not None
        assert replay["timer_id"] != initial["timer_id"]
        assert replay["remaining_ms"] == 120000
        assert "ends_at_ms" not in replay
        assert "started_at_ms" not in replay

    asyncio.run(run())


def test_missing_or_deleted_preset_follows_defaults_until_recreated():
    broadcaster = ChatOverlayBroadcaster()
    socket = FakeSocket()

    async def run():
        await broadcaster.connect("channel", cast(WebSocket, socket), preset_name="preset", uses_default_settings=True)
        await broadcaster.publish_settings("channel", "default css", {})
        assert socket.messages[-1]["custom_css"] == "default css"
        await broadcaster.publish_settings("channel", "preset css", {}, preset_name="preset")
        await broadcaster.publish_settings("channel", "new default css", {})
        assert socket.messages[-1]["custom_css"] == "preset css"
        await broadcaster.publish_settings("channel", "fallback css", {}, preset_name="preset", uses_default_settings=True)
        await broadcaster.publish_settings("channel", "latest default css", {})
        assert socket.messages[-1]["custom_css"] == "latest default css"

    asyncio.run(run())


@pytest.mark.parametrize("kind,options", [("chat", ChatOverlayStyleOptions()), ("timer", TimerOverlayStyleOptions())])
def test_save_publishes_committed_settings(kind, options):
    db = SimpleNamespace(commit=AsyncMock(), refresh=AsyncMock())
    service = ChatOverlayService(cast(AsyncSession, db))
    channel = SimpleNamespace(platform_channel_id="channel")
    setting = SimpleNamespace(overlay_kind=kind)
    service.get_or_create_setting = AsyncMock(return_value=(channel, setting))

    async def check_publish(*args):
        db.commit.assert_awaited_once()
        assert setting.style_options == options.model_dump()

    service._publish_settings = AsyncMock(side_effect=check_publish)
    asyncio.run(service.update_setting("chzzk", "channel", kind, "", True, style_options=options))
    service._publish_settings.assert_awaited_once_with(channel, setting)


@pytest.mark.parametrize("kind,options,build", [
    ("chat", ChatOverlayStyleOptions(name_mode="separate"), build_overlay_css),
    ("timer", TimerOverlayStyleOptions(), build_timer_overlay_css),
])
def test_options_mode_rebuilds_css_instead_of_stale_saved_css(kind, options, build):
    setting = SimpleNamespace(
        overlay_kind=kind, style_mode="options", style_options=options.model_dump(), custom_css="stale css",
    )
    assert resolve_overlay_css(setting) == build(options)


def test_custom_mode_keeps_saved_css():
    setting = SimpleNamespace(
        overlay_kind="chat", style_mode="custom", style_options={}, custom_css=".chat-text { color: red; }",
    )
    assert resolve_overlay_css(setting) == ".chat-text { color: red; }"


def test_invalid_options_fall_back_to_default_css():
    setting = SimpleNamespace(
        overlay_kind="chat", style_mode="options", style_options={"font_size": 999}, custom_css="stale css",
    )
    assert resolve_overlay_css(setting) == build_overlay_css(ChatOverlayStyleOptions())


def test_preset_websocket_sends_rebuilt_css(monkeypatch):
    options = ChatOverlayStyleOptions(name_mode="separate")
    channel = SimpleNamespace(platform_channel_id="channel")
    setting = SimpleNamespace(overlay_kind="chat", style_mode="options", style_options={}, custom_css="default css")
    preset = SimpleNamespace(
        overlay_kind="chat", style_mode="options", style_options=options.model_dump(), custom_css="stale preset css",
    )

    class FakeService:
        def __init__(self, db):
            pass

        async def get_setting_by_channel(self, *args):
            return channel, setting

        async def get_preset_by_name(self, *args):
            return preset

    class FakeSessionFactory:
        async def __aenter__(self):
            return None

        async def __aexit__(self, *args):
            return False

    connect = AsyncMock()
    monkeypatch.setattr(router, "ChatOverlayService", FakeService)
    monkeypatch.setattr(router, "connect_overlay_websocket", connect)
    websocket = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(SessionLocal=FakeSessionFactory)))
    asyncio.run(router.chat_overlay_ws_by_channel(cast(WebSocket, websocket), "channel", preset="preset"))
    assert connect.await_args is not None
    assert connect.await_args.args[3] == build_overlay_css(options)
