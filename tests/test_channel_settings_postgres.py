"""대시보드 설정의 저장 결과와 별칭 충돌을 실제 PostgreSQL에서 검증한다."""

import asyncio
import os
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

os.environ.setdefault("CLIENT_SECRET", "test-client-secret")

from app.db.models import Base, V2Channel, V2ChannelGreeting
from app.features.chat.handling.cmd_greeting import handle_delete_greeting
from app.features.chat.service import ChatService
from app.features.dashboard.service import DashboardService
from test_drawing_postgres import isolated_database, postgres_url  # noqa: F401

ATTENDANCE = '{"checked":"출석","already_checked":"중복"}'


@asynccontextmanager
async def channel_database(url: str):
    async with isolated_database(url) as (sessions, _):
        async with sessions() as db:
            connection = await db.connection()
            await connection.run_sync(Base.metadata.create_all)
            await db.commit()
        yield sessions


async def greetings(sessions):
    async with sessions() as db:
        rows = await ChatService(db).get_channel_greetings("channel", "chzzk")
        return {row.keyword: row.response for row in rows}


def test_inactive_commands_stay_editable_in_dashboard(postgres_url):  # noqa: F811
    async def run():
        async with channel_database(postgres_url) as sessions, sessions() as db:
            service = DashboardService(db)
            for name, response, kind in [("규칙", "내용", "text"), ("출첵", ATTENDANCE, "attendance")]:
                assert await service.save_command("chzzk", "channel", name, response, 5, False, kind) == (True, None)
            channel = (await db.execute(select(V2Channel))).scalar_one()
            data = await service.get_dashboard_data(channel)
            assert [(item.command, item.is_active) for item in data["commands"]] == [("규칙", False)]
            assert data["attendance_command"].command == "출첵"
            # 채팅의 !채널명령어 목록에는 실제로 쓸 수 있는 명령어만 나온다.
            assert await ChatService(db).get_channel_commands("channel", "chzzk") == []
    asyncio.run(run())


def test_greeting_aliases_update_or_reject_overlap(postgres_url):  # noqa: F811
    async def run():
        async with channel_database(postgres_url) as sessions:
            async def add(keyword, response):
                async with sessions() as db:
                    return await ChatService(db).add_greeting("channel", keyword, response, "chzzk")

            assert await add(" 안녕 | Hi | 안녕 | hi ", "처음") == ("created", "안녕|Hi")
            assert await add("hi", "단일 별칭") == ("updated", "안녕|Hi")
            assert await add("Hi|안녕", "순서 변경") == ("updated", "안녕|Hi")
            assert await add("안녕|방가", "겹침") == ("reserved", None)
            assert await add("안녕|", "빈 별칭") == ("empty", None)
            assert await greetings(sessions) == {"안녕|Hi": "순서 변경"}
            async with sessions() as db:
                assert await ChatService(db).delete_greeting("channel", "HI", "chzzk") == "안녕|Hi"
            assert await greetings(sessions) == {}
    asyncio.run(run())


def test_legacy_overlapping_greetings_can_still_be_edited(postgres_url):  # noqa: F811
    async def run():
        async with channel_database(postgres_url) as sessions:
            async with sessions() as db:
                channel = (await db.execute(select(V2Channel))).scalar_one()
                db.add_all(V2ChannelGreeting(channel_id=channel.id, keyword=keyword, response="이전")
                           for keyword in ["안녕", "안녕|하이", "하이|방가"])
                await db.commit()
                service = DashboardService(db)
                service.redis_service.refresh_greetings_cache = AsyncMock()
                for keyword in ["안녕", "안녕|하이"]:
                    assert await service.save_greeting("chzzk", "channel", keyword, "수정") == (True, None)
                assert await service.save_greeting("chzzk", "channel", "하이", "모호함") == (False, "reserved")
                assert not await service.delete_greeting("chzzk", "channel", "하이")
            assert await greetings(sessions) == {"안녕": "수정", "안녕|하이": "수정", "하이|방가": "이전"}
            async with sessions() as db:
                assert await ChatService(db).delete_greeting("channel", "안녕|하이", "chzzk") == "안녕|하이"
            assert await greetings(sessions) == {"안녕": "수정", "하이|방가": "이전"}
    asyncio.run(run())


def test_concurrent_greetings_cannot_create_overlapping_aliases(postgres_url):  # noqa: F811
    async def run():
        async with channel_database(postgres_url) as sessions:
            async def add(keyword):
                async with sessions() as db:
                    return (await ChatService(db).add_greeting("channel", keyword, "응답", "chzzk"))[0]

            results = await asyncio.wait_for(asyncio.gather(add("안녕|하이"), add("하이|방가")), 15)
            assert results in (["created", "reserved"], ["reserved", "created"])
            assert len(await greetings(sessions)) == 1
    asyncio.run(run())


def test_legacy_greetings_with_empty_alias_can_be_deleted(postgres_url):  # noqa: F811
    async def run():
        async with channel_database(postgres_url) as sessions, sessions() as db:
            channel = (await db.execute(select(V2Channel))).scalar_one()
            legacy = ["안녕|", "하이||방가", "|"]
            db.add_all(V2ChannelGreeting(channel_id=channel.id, keyword=keyword, response="이전")
                       for keyword in ["안녕", *legacy])
            await db.commit()
            service = ChatService(db)
            # 등록된 키와 일치하지 않는 빈 별칭은 다른 인사말을 지우지 않는다.
            chat, cache = AsyncMock(), AsyncMock()
            await handle_delete_greeting(chat, service, "channel", ["|안녕"], cache)
            cache.refresh_greetings_cache.assert_not_awaited()
            for keyword in legacy:
                await handle_delete_greeting(chat, service, "channel", [keyword], cache)
            assert await greetings(sessions) == {"안녕": "이전"}
    asyncio.run(run())
