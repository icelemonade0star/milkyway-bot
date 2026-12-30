import asyncio
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.schema import CreateSchema, DropSchema

os.environ.setdefault("CLIENT_SECRET", "test-client-secret")

from app.db import models
from app.features.broadcast_sessions import broadcast_starts
from app.features.chat import service as service_module
from app.features.chat.service import ChatService
from app.features.chat_overlay.overlay_manager import overlay_manager
from app.features.live_state_poller import LiveStatePoller
from app.platforms.base import LiveStatus
from app.redis import redis_service

NOW = datetime(2026, 12, 30, 12, tzinfo=timezone.utc)


@pytest.mark.parametrize("gap,restarted", [
    (timedelta(0), True),
    (timedelta(hours=1), True),
    (timedelta(hours=1, seconds=1), False),
    (timedelta(minutes=-1), True),
    # 이전 종료 시각을 뒤늦게 추정한 기록은 재시작이라고 볼 수 없다.
    (timedelta(hours=-3), False),
])
def test_only_quick_restart_joins_previous_broadcast(gap, restarted):
    previous = NOW - timedelta(hours=8)
    starts = broadcast_starts([(NOW, None), (previous, NOW - gap)])
    assert starts == ([previous] if restarted else [NOW, previous])


def test_repeated_restarts_join_and_unknown_end_stays_separate():
    def at(minutes):
        return NOW + timedelta(minutes=minutes)
    assert broadcast_starts([(at(90), None), (at(40), at(70)), (at(0), at(10))]) == [at(0)]
    assert broadcast_starts([(at(90), None), (at(0), None)]) == [at(90), at(0)]
    assert broadcast_starts([]) == []


@pytest.mark.parametrize("found_by", ["poller", "chat"])
def test_attendance_survives_restart_but_not_missed_broadcast(monkeypatch, found_by):
    url = os.environ.get("TEST_POSTGRES_URL")
    if not url:
        if os.environ.get("CI"):
            pytest.fail("CI에 테스트용 PostgreSQL이 필요합니다.")
        pytest.skip("TEST_POSTGRES_URL 미지정")
    asyncio.run(check_attendance(monkeypatch, url, found_by))


async def check_attendance(monkeypatch, url: str, found_by: str):
    schema = "broadcast_test_" + uuid4().hex
    engine = create_async_engine(url, connect_args={"server_settings": {"search_path": schema}})
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    tables = [models.Base.metadata.tables[name] for name in (
        "v2_channels", "v2_stream_sessions", "v2_channel_live_states", "v2_viewer_attendance",
    )]
    live = SimpleNamespace(get_live_status=AsyncMock())
    monkeypatch.setattr(service_module, "get_live_provider", lambda platform: live)
    monkeypatch.setattr(redis_service, "redis_client", SimpleNamespace(
        get=AsyncMock(return_value=None), set=AsyncMock(),
    ))
    monkeypatch.setattr(overlay_manager, "ensure_raw_client_if_connected", AsyncMock())
    try:
        async with engine.begin() as conn:
            await conn.execute(CreateSchema(schema))
            await conn.run_sync(lambda sync: models.Base.metadata.create_all(sync, tables=tables))
        try:
            async with sessions() as db:
                channel = models.V2Channel(platform="chzzk", platform_channel_id="channel", channel_name="channel")
                db.add(channel)
                await db.commit()

            async def broadcast(opened_at, *viewers):
                status = LiveStatus("chzzk", "channel", "OPEN", opened_at=opened_at)
                live.get_live_status.return_value = status
                async with sessions() as db:
                    if found_by == "poller":
                        await LiveStatePoller(sessions)._mark_open(db, channel, status)
                        await db.commit()
                    results = []
                    for viewer in viewers:
                        result = await ChatService(db).process_attendance("channel", viewer, viewer, "chzzk")
                        assert result is not None
                        results.append((result["status"], result["total"], result["streak"]))
                    return results

            async def last_seen_on_air(at):
                async with sessions() as db:
                    state = (await db.execute(select(models.V2ChannelLiveState))).scalar_one()
                    state.last_checked_at = at
                    await db.commit()

            def at(hours):
                return NOW + timedelta(hours=hours)

            assert await broadcast(at(0), "a", "b") == [("checked", 1, 1)] * 2
            # 폴링이 종료를 보지 못할 만큼 빠르게 다시 켠 방송
            await last_seen_on_air(at(2))
            assert await broadcast(at(2.01), "a", "c") == [("already_checked", 1, 1), ("checked", 1, 1)]
            # 봇이 멈춰 종료를 놓쳤지만 다음 방송은 다음 날 시작했다.
            await last_seen_on_air(at(4))
            assert await broadcast(at(24), "a", "b", "c") == [("checked", 2, 2)] * 3
            await last_seen_on_air(at(26))
            assert await broadcast(at(48), "a") == [("checked", 3, 3)]
            await last_seen_on_air(at(50))
            assert await broadcast(at(72), "a", "b") == [("checked", 4, 4), ("checked", 3, 1)]
        finally:
            async with engine.begin() as conn:
                await conn.execute(DropSchema(schema, cascade=True))
    finally:
        await engine.dispose()
