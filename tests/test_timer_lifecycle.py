import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fakeredis.aioredis import FakeRedis
from redis.exceptions import ConnectionError as RedisConnectionError

from app.features.chat.handling import cmd_timer
from app.features.chat_overlay import timer
from app.features.chat_overlay.schemas import TimerOverlayStyleOptions


@pytest.mark.parametrize("text,expected", [
    ("2:00", 120), ("01:02:03", 3723), ("2", 120), ("120s", 120),
    ("24h", 86400), ("24:00:01", None), ("00:00", None), ("1:60", None),
    ("-2", None), ("text", None), ("1h30m", 5400),
])
def test_duration_parsing(text, expected):
    assert timer.parse_timer_duration(text) == expected


def test_pause_resume_replay_delete_and_channel_isolation(monkeypatch):
    now = 1000000
    monkeypatch.setattr(timer, "_now_ms", lambda: now)
    manager = timer.OverlayTimerManager()
    manager.publish_snapshot = AsyncMock()
    monkeypatch.setattr(timer.timer_overlay_broadcaster, "publish", AsyncMock())

    async def run():
        nonlocal now
        await manager.set_timer("one", "first", 120, True)
        await manager.set_timer("two", "second", 60, False)
        now += 20000
        snapshot = manager.get_snapshot("one")
        assert snapshot is not None
        assert snapshot["remaining_ms"] == 100000
        assert await manager.pause("one")
        now += 30000
        snapshot = manager.get_snapshot("one")
        assert snapshot is not None
        assert snapshot["remaining_ms"] == 100000
        assert await manager.play("one")
        now += 100000
        snapshot = manager.get_snapshot("one")
        assert snapshot is not None
        assert snapshot["remaining_ms"] == 0
        assert not snapshot["running"]
        assert await manager.play("one")
        snapshot = manager.get_snapshot("one")
        assert snapshot is not None
        assert snapshot["remaining_ms"] == 120000
        assert await manager.clear("one")
        assert manager.get_snapshot("one") is None
        assert not await manager.play("one")
        assert not await manager.pause("one")
        snapshot = manager.get_snapshot("two")
        assert snapshot is not None
        assert snapshot["remaining_ms"] == 60000
        assert not snapshot["running"]

    asyncio.run(run())


def test_restart_keeps_timer_and_does_not_revive_deleted_one(monkeypatch):
    now = 1000000
    monkeypatch.setattr(timer, "_now_ms", lambda: now)
    monkeypatch.setattr(timer.timer_overlay_broadcaster, "publish", AsyncMock())

    async def run():
        nonlocal now
        redis = FakeRedis(decode_responses=True)

        async def restarted(channel_id):
            manager = timer.OverlayTimerManager(redis)
            await manager.restore(channel_id)
            return manager, manager.get_snapshot(channel_id)

        before = timer.OverlayTimerManager(redis)
        await before.set_timer("one", "벌칙", 120, True)
        await before.set_timer("two", "대기", 60, False)
        initial = before.get_snapshot("one")
        assert initial is not None

        now += 30000
        after, snapshot = await restarted("one")
        assert snapshot == {**initial, "remaining_ms": 90000}
        assert await after.pause("one")
        now += 30000
        after, snapshot = await restarted("one")
        assert snapshot == {**initial, "remaining_ms": 90000, "running": False}

        # 오버레이가 접속하기 전에 채팅 명령이 먼저 와도 이어진다.
        after = timer.OverlayTimerManager(redis)
        assert await after.play("one")
        assert await after.clear("one")
        assert (await restarted("one"))[1] is None
        two = (await restarted("two"))[1]
        assert two is not None and two["remaining_ms"] == 60000
        assert 0 < await redis.ttl("v2:overlay_timer:chzzk:two") <= 48 * 3600

    asyncio.run(run())


def test_timer_works_while_redis_is_unavailable(monkeypatch):
    monkeypatch.setattr(timer.timer_overlay_broadcaster, "publish", AsyncMock())
    failure = AsyncMock(side_effect=RedisConnectionError())
    manager = timer.OverlayTimerManager(SimpleNamespace(get=failure, set=failure, delete=failure))

    async def run():
        await manager.restore("channel")
        await manager.set_timer("channel", "timer", 120, True)
        assert await manager.pause("channel")
        assert await manager.play("channel")
        assert await manager.clear("channel")
        assert not await manager.play("channel")

    asyncio.run(run())


@pytest.mark.parametrize("autoplay", [True, False])
@pytest.mark.parametrize("args,title", [(["2:00"], "Default"), (["Penalty", "2:00"], "Penalty"), (["Daily", "Penalty", "2:00"], "Daily Penalty")])
def test_create_command_title_and_autoplay(monkeypatch, autoplay, args, title):
    options = TimerOverlayStyleOptions(timer_autoplay=autoplay, timer_title_text="Default")
    monkeypatch.setattr(cmd_timer, "_get_timer_options", AsyncMock(return_value=options))
    manager = SimpleNamespace(set_timer=AsyncMock())
    monkeypatch.setattr(cmd_timer, "overlay_timer_manager", manager)
    session = SimpleNamespace(send_chat=AsyncMock())
    asyncio.run(cmd_timer.handle_timer_command(session, object(), "channel", args))
    manager.set_timer.assert_awaited_once_with("channel", title, 120, autoplay)
