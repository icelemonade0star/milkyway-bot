import asyncio
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.schema import CreateSchema, DropSchema

from app.core import config
from app.core.readiness import load_active_channels
from app.db import models
from app.features.auth.service import AuthService
from app.features.chat.session_manager import SessionManager
from app.features.chat_overlay.service import ChatOverlayService
from app.features.live_state_poller import LiveStatePoller
from app.platforms.chzzk import live


@pytest.mark.parametrize("status_code,body,expected", [
    (200, {"code": 200, "content": None}, ("UNKNOWN", {})),
    (200, {"code": 200, "content": {"status": "CLOSE"}}, ("CLOSE", {"status": "CLOSE"})),
    (200, {"code": 500, "content": None}, None),
    (200, {}, None),
    (503, {"code": 200, "content": None}, None),
])
def test_live_status_separates_empty_content_from_failed_lookup(monkeypatch, status_code, body, expected):
    client = SimpleNamespace(get=AsyncMock(return_value=httpx.Response(status_code, json=body)))
    monkeypatch.setattr(live, "_PUBLIC_CLIENT", client)
    result = asyncio.run(live.ChzzkLiveProvider().get_live_status("channel"))
    assert (result and (result.status, result.raw)) == expected


def test_idle_channels_preserve_data_and_recover(monkeypatch):
    url = os.environ.get("TEST_POSTGRES_URL")
    if not url:
        if os.environ.get("CI"):
            pytest.fail("CI에 테스트용 PostgreSQL이 필요합니다.")
        pytest.skip("TEST_POSTGRES_URL 미지정")
    monkeypatch.setattr(config, "OPERATOR_CHANNEL_IDS", frozenset({"owner"}))
    manager = SessionManager()
    monkeypatch.setattr("app.features.chat.session_manager.session_manager", manager)
    asyncio.run(check_idle_channels(url, manager))


async def check_idle_channels(url: str, manager: SessionManager):
    schema = "idle_test_" + uuid4().hex
    engine = create_async_engine(url, connect_args={"server_settings": {"search_path": schema}})
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    tables = [models.Base.metadata.tables[name] for name in (
        "v2_channels", "v2_channel_configs", "v2_platform_credentials",
        "v2_stream_sessions", "v2_channel_live_states",
    )]
    try:
        async with engine.begin() as conn:
            await conn.execute(CreateSchema(schema))
            await conn.run_sync(lambda sync: models.Base.metadata.create_all(sync, tables=tables))
        try:
            await exercise_idle_policy(sessions, manager)
        finally:
            async with engine.begin() as conn:
                await conn.execute(DropSchema(schema, cascade=True))
    finally:
        await engine.dispose()


async def exercise_idle_policy(sessions, manager: SessionManager):
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=30)
    names = {"idle", "owner", "recent", "new", "open", "unknown", "stale", "empty", "empty_recent"}
    async with sessions() as db:
        for name in names:
            created = now if name == "new" else cutoff
            channel = models.V2Channel(platform="chzzk", platform_channel_id=name, channel_name=name,
                                       created_at=created, updated_at=created)
            db.add(channel)
            await db.flush()
            db.add(models.V2ChannelLiveState(
                channel_id=channel.id, status={"open": "OPEN", "unknown": "UNKNOWN", "empty": "UNKNOWN",
                                             "empty_recent": "UNKNOWN"}.get(name, "CLOSE"),
                raw_status={} if name.startswith("empty") else {"status": "OTHER"},
                last_checked_at=cutoff if name == "stale" else now,
            ))
            if name in {"recent", "empty_recent"}:
                db.add(models.V2StreamSession(channel_id=channel.id, opened_at=cutoff, closed_at=now))
            if name == "idle":
                db.add(models.V2ChannelConfig(channel_id=channel.id, command_prefix="?"))
                db.add(models.V2PlatformCredential(channel_id=channel.id, platform="chzzk", access_token="fixture"))
        await db.commit()

    disconnect = AsyncMock()
    manager.add_session("idle", SimpleNamespace(socket_client=SimpleNamespace(disconnect=disconnect)))
    manager.pending_retries["idle"] = (1, 30)
    poller = LiveStatePoller(sessions)
    await poller._deactivate_idle_channels(now)
    disconnect.assert_awaited_once()
    assert "idle" not in manager.pending_retries and not manager.active_sessions
    async with sessions() as db:
        auth = AuthService(db)
        assert set(await load_active_channels(sessions)) == names - {"idle", "empty"}
        assert await ChatOverlayService(db).get_channel("chzzk", "idle") is None
        assert await auth.get_auth_token_by_id("chzzk", "idle") is None
        assert any(r.access_token == "fixture" for r in await auth.get_auth_list("chzzk"))
        restored = await auth.save_platform_auth(platform="chzzk", platform_channel_id="idle",
                                                 channel_name="idle", access_token="new", refresh_token=None,
                                                 expires_at=None)
        setting = await db.get(models.V2ChannelConfig, restored.id)
        assert setting and setting.command_prefix == "?"
        assert await ChatOverlayService(db).get_channel("chzzk", "idle") is not None
        await db.commit()
    manager.add_session("idle", SimpleNamespace(socket_client=None))
    await poller._deactivate_idle_channels(now)
    await manager.remove_if_inactive("idle", sessions)
    assert manager.get_existing_session("idle") is not None
