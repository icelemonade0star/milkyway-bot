"""실제 PostgreSQL에서 독립 연결 간 저장·재생·취소 경쟁을 검증한다.

CI는 전용 PostgreSQL 서비스를 제공한다. 로컬에서는 TEST_POSTGRES_URL을
지정하면 실행되며, 각 테스트가 만든 고유 스키마만 생성·삭제한다.
"""

import asyncio
import os
from contextlib import asynccontextmanager
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.schema import CreateSchema, DropSchema

from app.db.models import Base, V2Channel, V2DonationDrawing, V2DrawingDonationQueue, V2DrawingDonationSetting
from app.features.drawing_donation.schemas import DrawingSaveRequest
from app.features.drawing_donation.service import DrawingDonationService
from test_drawing_donation import save_payload


@pytest.fixture
def postgres_url():
    url = os.environ.get("TEST_POSTGRES_URL")
    if not url:
        if os.environ.get("CI"):
            pytest.fail("CI에는 TEST_POSTGRES_URL과 전용 PostgreSQL 서비스가 필요합니다.")
        pytest.skip("TEST_POSTGRES_URL이 없어 PostgreSQL 통합 테스트를 실행하지 않습니다.")
    return url


@asynccontextmanager
async def isolated_database(url: str):
    schema = "test_drawing_" + uuid4().hex
    admin = create_async_engine(url, connect_args={"timeout": 10})
    engine = create_async_engine(url, connect_args={
        "timeout": 10, "server_settings": {"search_path": schema, "lock_timeout": "5000", "statement_timeout": "10000"},
    })
    created = False
    try:
        async with admin.begin() as connection:
            await connection.execute(CreateSchema(schema))
            created = True
        tables = [Base.metadata.tables[name] for name in [
            "v2_channels", "v2_drawing_donation_settings", "v2_donation_drawings", "v2_drawing_donation_queue",
        ]]
        async with engine.begin() as connection:
            await connection.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables))
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as session:
            session.add(V2Channel(id=uuid4(), platform="chzzk", platform_channel_id="channel", channel_name="test"))
            await session.commit()
            service = DrawingDonationService(session)
            _, setting = await service.setting("channel", create=True)
            setting.options = {**setting.options, "enabled": True}
            await session.commit()
            token = setting.overlay_token
        yield sessions, token
    finally:
        await engine.dispose()
        try:
            if created:
                async with admin.begin() as connection:
                    await connection.execute(DropSchema(schema, cascade=True))
        finally:
            await admin.dispose()


async def race(sessions, *operations):
    # 공유 세션을 쓰지 않고 모든 연결이 준비된 뒤 요청을 함께 시작한다.
    ready = asyncio.Barrier(len(operations))
    async def invoke(operation):
        async with sessions() as session:
            await session.connection()
            await ready.wait()
            return await operation(DrawingDonationService(session))
    async def run_all():
        async with asyncio.TaskGroup() as group:
            tasks = [group.create_task(invoke(operation)) for operation in operations]
        return [task.result() for task in tasks]
    return await asyncio.wait_for(run_all(), 15)


async def wait_for_database_lock(sessions, pid: int, request: asyncio.Task):
    async def waiting():
        async with sessions() as monitor:
            while True:
                if request.done():
                    pytest.fail("다른 연결이 설정 행을 잠근 동안 재생 요청이 완료됐습니다.")
                if await monitor.scalar(select(func.pg_blocking_pids(pid))):
                    return
    await asyncio.wait_for(waiting(), 5)


async def enqueue_two(sessions):
    async with sessions() as session:
        service = DrawingDonationService(session)
        drawing = await service.save_drawing("channel", DrawingSaveRequest.model_validate(save_payload()))
        jobs = [await service.enqueue_donation("channel", {"donationText": drawing.hashtag, "payAmount": "1000"})
                for _ in range(2)]
        assert jobs[0] is not None and jobs[1] is not None
        return jobs[0].id, jobs[1].id


def test_concurrent_obs_connections_share_one_playback(postgres_url):
    async def run():
        async with isolated_database(postgres_url) as (sessions, token):
            first, second = await enqueue_two(sessions)
            async with sessions() as one, sessions() as two:
                service = DrawingDonationService(one)
                await service.overlay_setting(token, lock=True)
                pid = await two.scalar(select(func.pg_backend_pid()))
                assert isinstance(pid, int)
                pending = asyncio.create_task(DrawingDonationService(two).next_playback(token))
                try:
                    await wait_for_database_lock(sessions, pid, pending)
                    result = await service.next_playback(token)
                    repeated = await asyncio.wait_for(pending, 5)
                    assert result["current_id"] == repeated["current_id"] == str(first)
                finally:
                    if not pending.done():
                        pending.cancel()
                        with pytest.raises(asyncio.CancelledError):
                            await pending
            async with sessions() as session:
                rows = (await session.execute(select(V2DrawingDonationQueue.id, V2DrawingDonationQueue.status))).all()
                states = {identity: status for identity, status in rows}
                assert states == {first: "playing", second: "queued"}
    asyncio.run(run())


def test_concurrent_saves_with_same_key_persist_one_drawing(postgres_url, monkeypatch):
    async def run():
        async with isolated_database(postgres_url) as (sessions, _):
            payload = DrawingSaveRequest.model_validate(save_payload())
            reads = asyncio.Barrier(2)

            async def save(service):
                execute = service.db.execute
                checked = False
                async def execute_after_both_reads(statement):
                    nonlocal checked
                    result = await execute(statement)
                    if not checked and statement.column_descriptions[0].get("entity") is V2DonationDrawing:
                        checked = True
                        # 둘 다 없는 저장 키를 읽은 뒤 실제 INSERT를 경쟁시킨다.
                        await reads.wait()
                    return result
                monkeypatch.setattr(service.db, "execute", execute_after_both_reads)
                return await service.save_drawing("channel", payload)

            results = await race(sessions, save, save)
            assert len({drawing.id for drawing in results}) == 1
            assert len({drawing.hashtag for drawing in results}) == 1
            async with sessions() as session:
                assert await session.scalar(select(func.count()).select_from(V2DonationDrawing)) == 1
    asyncio.run(run())


def test_concurrent_first_settings_requests_return_one_usable_setting(postgres_url, monkeypatch):
    async def run():
        async with isolated_database(postgres_url) as (sessions, _):
            async with sessions() as session:
                await session.execute(delete(V2DrawingDonationSetting))
                await session.commit()
            reads = asyncio.Barrier(2)

            async def create(service):
                get = service.db.get
                async def get_after_both_reads(model, key):
                    result = await get(model, key)
                    if model is V2DrawingDonationSetting and result is None:
                        await reads.wait()
                    return result
                monkeypatch.setattr(service.db, "get", get_after_both_reads)
                channel, setting = await service.setting("channel", create=True)
                assert channel.id == setting.channel_id
                return setting.overlay_token

            tokens = await race(sessions, create, create)
            assert tokens[0] == tokens[1]
            async with sessions() as session:
                assert await session.scalar(select(func.count()).select_from(V2DrawingDonationSetting)) == 1
    asyncio.run(run())


def test_cancellation_racing_with_obs_never_restarts_cancelled_item(postgres_url):
    async def run():
        async with isolated_database(postgres_url) as (sessions, token):
            first, second = await enqueue_two(sessions)
            cancelled, _ = await race(sessions, lambda service: service.cancel_queue("channel", first),
                                      lambda service: service.next_playback(token))
            assert cancelled["id"] == str(first)
            async with sessions() as session:
                assert await session.get(V2DrawingDonationQueue, first) is None
                service = DrawingDonationService(session)
                for _ in range(2):
                    assert (await service.next_playback(token))["current_id"] == str(second)
                assert await session.scalar(select(func.count()).select_from(V2DrawingDonationQueue).where(
                    V2DrawingDonationQueue.status == "playing")) == 1
    asyncio.run(run())
